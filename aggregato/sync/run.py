"""Run one provider from start to finish.

The parent opens the run row, supervises the child, ingests the records it returns, and closes the
run. Records produced before a child failure are still ingested, while the cursor advances only to
a checkpoint the child flushed.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from dataclasses import dataclass, replace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from aggregato.config import Config
from aggregato.db.engine import transaction, write_transaction
from aggregato.db.schema import providers
from aggregato.domain.clock import SYSTEM_CLOCK, Clock
from aggregato.domain.enums import ErrorClass, FetchMode, RunPhase, RunStatus
from aggregato.domain.models import RawRecord
from aggregato.ingest.normalize_replay import records_needing_replay
from aggregato.ingest.resolve_queue import close_settled_questions
from aggregato.providers.registry import ProviderInfo, find_provider
from aggregato.providers.settings import split_settings
from aggregato.sync.lifecycle import (
    OpenRun,
    RunPlan,
    RunResult,
    close_broken_run,
    close_check,
    close_run,
    open_run,
    record_schema_version,
)
from aggregato.sync.progress import RunProgress
from aggregato.sync.runner import (
    MAX_PAYLOAD_BYTES,
    MAX_REPLAY_RECORDS,
    RunOutcome,
    RunRequest,
    execute_run,
)
from aggregato.sync.write import apply_full_window, ingest_outcome

log = logging.getLogger(__name__)

# Keep each replay child well below its protocol caps so a large archive spans committed batches.
_REPLAY_BATCH_RECORDS = min(1_000, MAX_REPLAY_RECORDS)


async def run_once(
    engine: AsyncEngine, config: Config, plan: RunPlan, *, clock: Clock = SYSTEM_CLOCK
) -> RunOutcome:
    """Execute and record one run.

    Args:
        engine: The database engine. The child never sees it.
        config: For the provider's settings and credentials.
        plan: What to run.
        clock: Time source.

    Returns:
        The run's outcome, already persisted. A failure of the host itself is an outcome too.

    Raises:
        RuntimeError: The run could not be opened, so nothing was recorded.
    """
    run = await open_run(engine, plan, now=clock.now())
    try:
        return await _run_opened(engine, config, run, clock)
    except asyncio.CancelledError as exc:
        try:
            await close_broken_run(engine, run, exc, clock=clock)
        except Exception:
            log.exception("could not finalize cancelled sync run %s", run.id)
        raise
    except Exception as exc:
        return await close_broken_run(engine, run, exc, clock=clock)


async def _run_opened(
    engine: AsyncEngine, config: Config, run: OpenRun, clock: Clock
) -> RunOutcome:
    plan = run.plan
    provider = find_provider(plan.provider_id, config.provider_dir)
    if provider is None:
        raise LookupError(f"no provider with id {plan.provider_id!r} is installed")
    # Read just before the child starts, so an edit on the web applies without a worker restart.
    async with transaction(engine) as conn:
        saved = await conn.scalar(
            select(providers.c.config).where(providers.c.id == plan.provider_id)
        )
    settings = config.settings_in_force(plan.provider_id, saved)
    plain, credentials = split_settings(provider.config_schema, settings)
    request = RunRequest(
        provider_id=plan.provider_id,
        mode=plan.mode,
        config=plain,
        secrets=credentials,
        provider_dir=config.provider_dir,
        host_state_dir=config.data_dir / "http-host-state",
    )
    progress = RunProgress(engine=engine, run_id=run.id, clock=clock)

    if plan.mode is FetchMode.CHECK:
        await progress.set_phase(RunPhase.CHECKING)
        outcome = _checked(await execute_run(request, on_message=progress.observe))
        await close_check(engine, run, outcome, now=clock.now())
        return outcome

    replay = _Replay(engine, provider, run, request, progress)
    if plan.replay_record is not None:
        await progress.set_phase(RunPhase.REPLAYING, total=1)
        await replay.normalize([plan.replay_record])
    else:
        await progress.set_phase(RunPhase.REPLAYING)
        await replay.normalize_outdated()

    problem = replay.problem
    fetches = plan.replay_record is None and problem is None
    if problem is not None:
        # A rejected mapping leaves its old schema version and facts in place. Do not fetch or
        # advance the provider version until every stale payload has a committed replacement.
        outcome = problem
    elif fetches:
        await progress.set_phase(RunPhase.FETCHING)
        outcome = await execute_run(
            replace(request, cursor=plan.cursor, import_path=plan.import_path),
            on_message=progress.observe,
        )
    else:
        outcome = RunOutcome(status=RunStatus.SUCCESS)

    fetched = len(outcome.records) + len(outcome.failures)
    await progress.set_phase(RunPhase.INGESTING, total=progress.progress_total)
    written, failed = await ingest_outcome(
        engine,
        provider,
        run,
        outcome,
        on_commit=lambda written, failed: progress.record_ingest(
            items_written=replay.written + written, items_failed=replay.rejected + failed
        ),
    )
    if fetches:
        await record_schema_version(
            engine, plan.provider_id, provider.schema_version, now=run.started_at
        )
    await progress.set_phase(RunPhase.FINALIZING, total=progress.progress_total)
    result = RunResult(
        run.id,
        outcome,
        seen=replay.seen + replay.skipped + fetched,
        written=replay.written + written,
        failed=replay.rejected + failed,
    )
    await apply_full_window(
        engine,
        provider,
        run,
        result,
        item_count=fetched,
        infer=bool(settings.get("infer_deletes", False)),
    )
    async with write_transaction(engine) as conn:
        await close_settled_questions(conn, now=run.started_at)
    await close_run(engine, run, result, clock=clock)
    return outcome


@dataclass
class _Replay:
    """Normalize payloads the archive already has once more, before fetching anything new."""

    engine: AsyncEngine
    provider: ProviderInfo
    run: OpenRun
    request: RunRequest
    progress: RunProgress
    seen: int = 0
    written: int = 0
    refused: int = 0
    #: Payloads too large to send to the child.
    skipped: int = 0
    #: How the child failed, if it did. No more records are sent after that.
    stopped: RunOutcome | None = None

    @property
    def rejected(self) -> int:
        """Every record that still has its old facts."""
        return self.refused + self.skipped

    @property
    def problem(self) -> RunOutcome | None:
        """Why the run must not go on to fetch, if anything went wrong. It carries no records."""
        if self.stopped is not None:
            return self.stopped
        if self.refused:
            message = f"normalization replay rejected {self.refused} record(s)"
        elif self.skipped:
            message = (
                f"normalization replay skipped {self.skipped} payload(s) over the child "
                "request byte limit"
            )
        else:
            return None
        return RunOutcome(
            status=RunStatus.PARTIAL, error_class=ErrorClass.PARSE, error_message=message
        )

    async def normalize(self, records: list[RawRecord]) -> None:
        """Send records through the child and write what comes back."""
        outcome = await execute_run(
            replace(self.request, replay_records=records), on_message=self.progress.observe
        )
        expected: Counter[str | None] = Counter(record.native_id for record in records)
        observed: Counter[str | None] = Counter(record.native_id for record, _ in outcome.records)
        observed.update(failure.native_id for failure in outcome.failures)
        succeeded = outcome.status is RunStatus.SUCCESS
        if observed - expected or (succeeded and observed != expected):
            self.stopped = RunOutcome(
                status=RunStatus.FAILED,
                error_class=ErrorClass.INTERNAL,
                error_message="replay child did not return one result for each requested record",
            )
            return

        written_before, refused_before = self.written, self.refused
        written, refused = await ingest_outcome(
            self.engine,
            self.provider,
            self.run,
            outcome,
            replace_existing=True,
            on_commit=lambda written, refused: self.progress.record_ingest(
                items_written=written_before + written, items_failed=refused_before + refused
            ),
        )
        self.seen += observed.total()
        self.written += written
        self.refused += refused
        if not succeeded:
            self.stopped = RunOutcome(
                status=outcome.status,
                error_class=outcome.error_class or ErrorClass.PARSE,
                error_message=outcome.error_message or "normalization replay did not finish",
                log_excerpt=outcome.log_excerpt,
                log=outcome.log,
                raw_responses=outcome.raw_responses,
            )

    async def normalize_outdated(self) -> None:
        """Bring every payload stored under an older schema version up to date, in batches."""
        fixed_request_bytes = len(self.request.payload().encode())
        after_item_id: int | None = None
        while self.stopped is None:
            records, next_item_id, oversized = await records_needing_replay(
                self.engine,
                provider_id=self.run.plan.provider_id,
                schema_version=self.provider.schema_version,
                after_item_id=after_item_id,
                limit=_REPLAY_BATCH_RECORDS,
                max_record_bytes=max(0, MAX_PAYLOAD_BYTES - fixed_request_bytes - 64),
            )
            self.skipped += oversized
            if records:
                await self.normalize(records)
            if next_item_id is None or next_item_id == after_item_id:
                break
            after_item_id = next_item_id


def _checked(outcome: RunOutcome) -> RunOutcome:
    """Turn a supervised child result into the diagnostic run classification."""
    if outcome.error_class is not None:
        return outcome
    result = outcome.check_result
    problem: str | None = None
    error_class = ErrorClass.INTERNAL
    if outcome.records or outcome.failures or outcome.cursor_after is not None:
        problem = "credential check emitted non-diagnostic protocol messages"
    elif result is None:
        problem = "credential check emitted no result"
    elif result.ok and result.error_class is not None:
        problem = "credential check returned an invalid successful result"
    elif not result.ok:
        problem = result.detail or "provider credential check failed"
        error_class = result.error_class or ErrorClass.INTERNAL
    if problem is not None:
        outcome.status = RunStatus.FAILED
        outcome.error_class = error_class
        outcome.error_message = problem
    elif result is not None:
        outcome.status = RunStatus.SUCCESS
        outcome.error_message = result.detail
    return outcome
