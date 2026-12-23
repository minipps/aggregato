"""Write what a child produced: the only place where a run changes the archive."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from itertools import batched
from typing import Final
from weakref import WeakKeyDictionary

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from aggregato.db.engine import write_transaction
from aggregato.db.schema import provider_state
from aggregato.domain.enums import Capability, ErrorClass, FetchMode, IngestStage, RunStatus
from aggregato.ingest.failures import capture_failure
from aggregato.ingest.writer import WriteContext, ensure_rating_scales, infer_deletes, write_batches
from aggregato.providers.registry import ProviderInfo
from aggregato.sync.lifecycle import OpenRun, RunResult
from aggregato.sync.runner import RunOutcome
from aggregato.sync.sanity import assess_window

INGEST_BATCH_RECORDS: Final = 200
"""How many records one transaction writes: about a second's work on a small server."""

_SQLITE_WRITE_GAP_SECONDS: Final = 0.1
"""How long to leave the database free between batches.

A waiting SQLite writer does not queue; it checks again at most every tenth of a second.
"""

_ingest_turns: WeakKeyDictionary[AsyncEngine, asyncio.Lock] = WeakKeyDictionary()


async def ingest_outcome(
    engine: AsyncEngine,
    provider: ProviderInfo,
    run: OpenRun,
    outcome: RunOutcome,
    *,
    on_commit: Callable[[int, int], Awaitable[None]],
    replace_existing: bool = False,
) -> tuple[int, int]:
    """Write what the child produced, and return how many records were written and rejected.

    Called even when the run failed: records that arrived and validated are real, and throwing them
    away would turn a mid-run failure into data loss rather than a partial success.

    Each batch commits on its own, so a long import never locks the operator out of a SQLite
    database, and one interrupted halfway keeps what it wrote. That is safe because the cursor only
    advances afterwards: the next run reads the same records again, and writing them twice changes
    nothing. ``on_commit`` is told the totals so far after each transaction.
    """
    provider_id, now = run.plan.provider_id, run.started_at
    scales = list(provider.rating_scales)
    context = WriteContext(
        provider_id=provider_id,
        sync_run_id=run.id,
        schema_version=provider.schema_version,
        now=now,
        rating_scales={scale.id: scale for scale in scales},
    )
    written = 0
    failed = len(outcome.failures)
    on_sqlite = engine.dialect.name == "sqlite"
    async with _ingest_turn(engine) if on_sqlite else nullcontext():
        async with write_transaction(engine) as conn:
            await ensure_rating_scales(conn, scales)
            # Records the CHILD could not normalize, stored with their payloads so a fixed provider
            # can replay them. Distinct from records the writer rejected, which write_batches
            # captures.
            for failure in outcome.failures:
                await capture_failure(
                    conn,
                    provider_id=provider_id,
                    sync_run_id=run.id,
                    stage=IngestStage.NORMALIZE,
                    error=failure.error,
                    raw_payload=dict(failure.payload),
                    now=now,
                    native_id=failure.native_id,
                )
        await on_commit(written, failed)
        for number, records in enumerate(
            batched(outcome.records, INGEST_BATCH_RECORDS, strict=False)
        ):
            if number and on_sqlite:
                await asyncio.sleep(_SQLITE_WRITE_GAP_SECONDS)
            async with write_transaction(engine) as conn:
                counts = await write_batches(
                    conn, context, records, replace_existing=replace_existing
                )
            written += counts.written
            failed += counts.failed
            await on_commit(written, failed)
    return written, failed


def _ingest_turn(engine: AsyncEngine) -> asyncio.Lock:
    """The lock that makes runs on one SQLite database write one after the other, in order.

    SQLite would make them wait anyway, but by retrying, which can leave one waiting until it fails.
    """
    return _ingest_turns.setdefault(engine, asyncio.Lock())


async def apply_full_window(
    engine: AsyncEngine,
    provider: ProviderInfo,
    run: OpenRun,
    result: RunResult,
    *,
    item_count: int,
    infer: bool,
) -> None:
    """After a successful full run, check its size and tombstone what the platform no longer has.

    A window much smaller than the last one means that something went wrong, not that the operator
    deleted most of an archive. It turns the run into a ``partial`` one, and nothing is removed.

    Args:
        engine: The database engine.
        provider: The provider's declaration.
        run: The run.
        result: How it went so far. Its outcome is changed when the window is implausible.
        item_count: How many records the platform returned.
        infer: Whether the operator allowed deletes to be inferred for this provider.
    """
    provider_id, outcome = run.plan.provider_id, result.outcome
    if run.plan.mode is not FetchMode.FULL or outcome.status is not RunStatus.SUCCESS:
        return
    this_provider = provider_state.c.provider_id == provider_id
    async with write_transaction(engine) as conn:
        last_count = await conn.scalar(
            select(provider_state.c.last_window_item_count).where(this_provider)
        )
        window = assess_window(item_count, last_count)
        if not window.passed:
            await conn.execute(
                update(provider_state)
                .where(this_provider)
                .values(last_failed_window_item_count=item_count)
            )
            outcome.status = RunStatus.PARTIAL
            outcome.error_class = ErrorClass.PARSE
            outcome.error_message = (
                f"full fetch returned {item_count} items, below the sanity threshold "
                f"of {window.minimum_count} from the prior window"
            )
            return
        # Commit the observation as the new comparison point only after every sanity guard has
        # passed. A rejected 100 -> 1 window must not make the next 1-item truncation look healthy.
        await conn.execute(
            update(provider_state).where(this_provider).values(last_window_item_count=item_count)
        )
        reports_deletes = Capability.REPORTS_DELETES.value in provider.capabilities
        everything_read = result.failed == 0 and not outcome.failures
        if infer and everything_read and not reports_deletes:
            await infer_deletes(conn, provider_id=provider_id, seen_since=run.started_at)
