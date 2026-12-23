"""The database side of one run: open it, close it, and schedule its provider's next one."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import case, exists, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from aggregato.db.engine import transaction
from aggregato.db.schema import provider_state, providers, sync_runs
from aggregato.domain.clock import Clock
from aggregato.domain.enums import ErrorClass, FetchMode, ProviderStatus, RunPhase, RunStatus
from aggregato.domain.models import Cursor, RawRecord
from aggregato.sync.errors import action_required
from aggregato.sync.retry import RetryDecision, plan_after_failure, plan_after_success
from aggregato.sync.runner import RunOutcome


@dataclass(frozen=True, slots=True)
class RunPlan:
    """What one run should do, and where its provider stands beforehand."""

    provider_id: str
    mode: FetchMode
    #: How often the provider normally runs.
    interval_seconds: int
    #: Where to resume.
    cursor: Cursor | None = None
    #: The provider's position on the retry ladder and its failure streak.
    retry_step: int = 0
    consecutive_failures: int = 0
    #: What the attempts at one piece of work have in common. ``None`` starts a new one.
    lineage_id: uuid.UUID | None = None
    #: The operator's waiting request that this run answers. Opening the run consumes it.
    requested_mode: str | None = None
    #: The uploaded file, for an ``import``.
    import_path: Path | None = None
    #: The retained payload to normalize again, for a ``replay``.
    replay_record: RawRecord | None = None
    #: The status an enabled provider returns to after a ``check``.
    status_after_check: ProviderStatus = ProviderStatus.IDLE

    def __post_init__(self) -> None:
        if (self.mode is FetchMode.REPLAY) != (self.replay_record is not None):
            raise ValueError("a replay needs a record, and nothing else may have one")

    @property
    def is_job(self) -> bool:
        """Whether this is a queued import or replay, which must not disturb an ordinary sync."""
        return self.mode in (FetchMode.IMPORT, FetchMode.REPLAY)


@dataclass(frozen=True, slots=True)
class OpenRun:
    """A run that has its row in ``sync_runs``."""

    id: int
    plan: RunPlan
    lineage_id: uuid.UUID
    started_at: datetime


@dataclass(frozen=True, slots=True)
class RunResult:
    """How a run ended, and how many records it saw, wrote and rejected."""

    run_id: int
    outcome: RunOutcome
    seen: int = 0
    written: int = 0
    failed: int = 0


async def open_run(engine: AsyncEngine, plan: RunPlan, *, now: datetime) -> OpenRun:
    """Record the run, consume the request it answers, and lock the provider, all or nothing.

    Raises:
        RuntimeError: The request changed, the provider already runs, or it may not run at all.
    """
    provider_id = plan.provider_id
    lineage_id = plan.lineage_id or uuid.uuid4()
    async with transaction(engine) as conn:
        result = await conn.execute(
            sync_runs.insert().values(
                provider_id=provider_id,
                lineage_id=lineage_id,
                attempt=plan.retry_step + 1,
                mode=str(plan.mode),
                status=str(RunStatus.RUNNING),
                phase=str(RunPhase.STARTING),
                started_at=now,
                updated_at=now,
                cursor_before=plan.cursor.state if plan.cursor else None,
            )
        )
        primary_key = result.inserted_primary_key
        assert primary_key is not None
        run_id = int(primary_key[0])
        if plan.requested_mode is not None:
            consumed = await conn.execute(
                update(provider_state)
                .where(
                    provider_state.c.provider_id == provider_id,
                    provider_state.c.requested_mode == plan.requested_mode,
                    provider_state.c.requested_lineage_id == plan.lineage_id,
                )
                .values(requested_mode=None, requested_lineage_id=None)
            )
            if consumed.rowcount != 1:
                raise RuntimeError(
                    f"requested sync for provider {provider_id!r} changed before run creation"
                )
        await _lock_provider(conn, plan, run_id, now=now)
    return OpenRun(id=run_id, plan=plan, lineage_id=lineage_id, started_at=now)


async def _lock_provider(
    conn: AsyncConnection, plan: RunPlan, run_id: int, *, now: datetime
) -> None:
    """Mark the provider as syncing, or refuse.

    The scheduler's claim normally did that already. Callers that run a provider directly did not
    pass through it, so the same lock is taken here.
    """
    provider_id = plan.provider_id
    is_check = plan.mode is FetchMode.CHECK
    admitted = providers.c.enabled.is_(True) & providers.c.status.in_(
        (str(ProviderStatus.IDLE), str(ProviderStatus.DEGRADED))
    )
    if is_check:
        admitted = admitted | (
            providers.c.enabled.is_(False)
            & providers.c.status.in_(
                (str(ProviderStatus.DISABLED), str(ProviderStatus.MISCONFIGURED))
            )
        )
    locked = await conn.execute(
        update(providers)
        .where(providers.c.id == provider_id, admitted)
        .values(status=str(ProviderStatus.SYNCING), updated_at=now)
    )
    elsewhere = select(sync_runs.c.id).where(_running(provider_id), sync_runs.c.id != run_id)
    if (await conn.execute(elsewhere.limit(1))).first() is not None:
        raise RuntimeError(f"provider {provider_id!r} already has a running sync")
    if locked.rowcount == 1:
        return
    row = (
        await conn.execute(
            select(providers.c.enabled, providers.c.status).where(providers.c.id == provider_id)
        )
    ).first()
    claimed = row is not None and row.status == str(ProviderStatus.SYNCING)
    if not claimed or not (row.enabled or is_check or plan.is_job):
        raise RuntimeError(f"provider {provider_id!r} was not admitted for a sync")


async def close_run(engine: AsyncEngine, run: OpenRun, result: RunResult, *, clock: Clock) -> None:
    """Record how a run ended, advance the cursor, and schedule the next run."""
    plan, outcome = run.plan, result.outcome
    normal = timedelta(seconds=plan.interval_seconds)
    if outcome.status is RunStatus.SUCCESS:
        await release(
            engine,
            plan.provider_id,
            plan_after_success(clock=clock, normal_interval=normal),
            now=clock.now(),
            result=result,
            last_success_at=clock.now(),
            keep_lineage=plan.is_job,
        )
        return
    error_class = outcome.error_class or ErrorClass.INTERNAL
    slowed_down = error_class is ErrorClass.RATE_LIMIT and outcome.retry_after is not None
    await release(
        engine,
        plan.provider_id,
        plan_after_failure(
            clock=clock,
            error_class=error_class,
            retry_step=plan.retry_step,
            consecutive_failures=plan.consecutive_failures,
            normal_interval=normal,
            lineage_id=run.lineage_id,
            retry_after=outcome.retry_after,
        ),
        now=clock.now(),
        result=result,
        last_error=_last_error(error_class, outcome.error_message or "sync did not complete"),
        effective_interval_seconds=(
            max(plan.interval_seconds, int(outcome.retry_after.total_seconds()))
            if slowed_down and outcome.retry_after is not None
            else None
        ),
        keep_lineage=plan.is_job,
    )


async def close_check(
    engine: AsyncEngine, run: OpenRun, outcome: RunOutcome, *, now: datetime
) -> None:
    """Close a diagnostic run without changing sync health, cursor, or schedule."""
    async with transaction(engine) as conn:
        if await _close_row(conn, RunResult(run.id, outcome), now=now, cursor_after=None):
            await _unlock_provider(conn, run.plan.provider_id, run.plan.status_after_check, now=now)


async def close_broken_run(
    engine: AsyncEngine, run: OpenRun, error: BaseException, *, clock: Clock
) -> RunOutcome:
    """Close a run that the host itself failed or was told to stop, and let it be retried.

    What the run already committed stays, and so do the counts that progress reporting wrote. A
    cancelled run that wrote something is therefore ``partial``.
    """
    plan, now = run.plan, clock.now()
    cancelled = isinstance(error, asyncio.CancelledError)
    outcome = RunOutcome(
        status=RunStatus.FAILED,
        error_class=ErrorClass.INTERNAL,
        error_message=(
            "the worker stopped this run"
            if cancelled
            else f"{type(error).__name__}: {str(error)[:1000]}"
        ),
    )
    if plan.mode is FetchMode.CHECK:
        await close_check(engine, run, outcome, now=now)
        return outcome

    decision = plan_after_failure(
        clock=clock,
        error_class=ErrorClass.INTERNAL,
        retry_step=plan.retry_step,
        consecutive_failures=plan.consecutive_failures,
        normal_interval=timedelta(seconds=plan.interval_seconds),
        lineage_id=run.lineage_id,
    )
    async with transaction(engine) as conn:
        written = await conn.scalar(
            select(sync_runs.c.items_written).where(sync_runs.c.id == run.id)
        )
        if cancelled and written:
            outcome.status = RunStatus.PARTIAL
        values: dict[str, Any] = {
            "error_class": str(ErrorClass.INTERNAL),
            "error_message": outcome.error_message,
        }
        if cancelled:
            # Checkpoints describe child output; they are safe only after its records commit.
            values["cursor_after"] = None
        if not await _close_values(conn, run.id, outcome.status, values, now=now):
            return outcome
        await _unlock_provider(
            conn,
            plan.provider_id,
            decision.status,
            now=now,
            last_error=_last_error(ErrorClass.INTERNAL, outcome.error_message or ""),
        )
        state = await conn.execute(
            update(provider_state)
            .where(provider_state.c.provider_id == plan.provider_id)
            .values(_schedule(decision, keep_lineage=plan.is_job))
        )
        if state.rowcount != 1:
            raise RuntimeError(f"provider {plan.provider_id!r} has no scheduling state")
    return outcome


async def release(
    engine: AsyncEngine,
    provider_id: str,
    decision: RetryDecision,
    *,
    now: datetime,
    result: RunResult | None = None,
    last_success_at: datetime | None = None,
    last_error: dict[str, str] | None = None,
    effective_interval_seconds: int | None = None,
    keep_lineage: bool = False,
) -> None:
    """Unlock a provider and apply the retry ladder's decision, closing its run if there is one.

    Args:
        engine: The database engine.
        provider_id: The provider.
        decision: When it runs next, and its failure streak.
        now: The current time.
        result: How the run ended. ``None`` when no run was opened.
        last_success_at: Set after a success.
        last_error: What to show the operator. A provider that is healthy again forgets the old one.
        effective_interval_seconds: A slower interval the platform asked for.
        keep_lineage: This was no attempt at the provider's own sync, so a sync that is being
            retried goes on under its lineage.

    Raises:
        RuntimeError: Another run of the provider is open. Nothing is changed.
    """
    async with transaction(engine) as conn:
        if result is not None:
            cursor = result.outcome.cursor_after
            state = cursor.state if cursor else None
            if not await _close_row(conn, result, now=now, cursor_after=state):
                # Recovery or a newer owner already closed this attempt. Its late completion has
                # no authority to update provider state or replace the newer owner's schedule.
                return
        healthy = decision.status is ProviderStatus.IDLE
        error = {"last_error": last_error} if last_error is not None or healthy else {}
        await _unlock_provider(conn, provider_id, decision.status, now=now, **error)

        values = _schedule(decision, keep_lineage=keep_lineage)
        if last_success_at is not None:
            values["last_success_at"] = last_success_at
        if effective_interval_seconds is not None:
            values["effective_interval_seconds"] = effective_interval_seconds
        if result is not None and result.outcome.cursor_after is not None:
            values["cursor"] = result.outcome.cursor_after.state
        released = await conn.execute(
            update(provider_state)
            .where(
                provider_state.c.provider_id == provider_id,
                ~exists(select(1).select_from(sync_runs).where(_running(provider_id))),
            )
            .values(values)
        )
        if released.rowcount != 1:
            raise RuntimeError(f"release found another running sync for provider {provider_id!r}")


async def record_schema_version(
    engine: AsyncEngine, provider_id: str, schema_version: int, *, now: datetime
) -> None:
    """Remember that every retained payload was normalized by this version."""
    async with transaction(engine) as conn:
        await conn.execute(
            update(providers)
            .where(providers.c.id == provider_id)
            .values(schema_version=schema_version, updated_at=now)
        )


def _running(provider_id: str) -> Any:
    return (sync_runs.c.provider_id == provider_id) & (sync_runs.c.status == str(RunStatus.RUNNING))


def _schedule(decision: RetryDecision, *, keep_lineage: bool) -> dict[str, Any]:
    values: dict[str, Any] = {
        "next_run_at": decision.next_run_at,
        "retry_step": decision.retry_step,
        "consecutive_failures": decision.consecutive_failures,
    }
    if not keep_lineage:
        # A request that is still waiting has its own lineage, which the operator is following.
        values["requested_lineage_id"] = case(
            (provider_state.c.requested_mode.is_(None), decision.lineage_id),
            else_=provider_state.c.requested_lineage_id,
        )
    return values


async def _close_row(
    conn: AsyncConnection, result: RunResult, *, now: datetime, cursor_after: Any
) -> bool:
    outcome = result.outcome
    values = {
        "items_seen": result.seen,
        "items_written": result.written,
        "items_failed": result.failed,
        "error_class": str(outcome.error_class) if outcome.error_class else None,
        "error_message": outcome.error_message,
        "log_excerpt": outcome.log_excerpt,
        "log": outcome.log,
        "raw_responses": outcome.raw_responses,
        "cursor_after": cursor_after,
    }
    return await _close_values(conn, result.run_id, outcome.status, values, now=now)


async def _close_values(
    conn: AsyncConnection, run_id: int, status: RunStatus, values: dict[str, Any], *, now: datetime
) -> bool:
    """Write a run's final state. Returns whether it was still open."""
    phase = RunPhase.FAILED if status is RunStatus.FAILED else RunPhase.FINISHED
    closed = await conn.execute(
        update(sync_runs)
        .where(sync_runs.c.id == run_id, sync_runs.c.status == str(RunStatus.RUNNING))
        .values(
            **values,
            status=str(status),
            phase=str(phase),
            finished_at=now,
            updated_at=now,
            progress_revision=sync_runs.c.progress_revision + 1,
        )
    )
    return closed.rowcount == 1


async def _unlock_provider(
    conn: AsyncConnection, provider_id: str, status: ProviderStatus, *, now: datetime, **values: Any
) -> None:
    """End the syncing status, unless an operator already changed it. Disabled stays disabled."""
    await conn.execute(
        update(providers)
        .where(
            providers.c.id == provider_id,
            providers.c.status == str(ProviderStatus.SYNCING),
        )
        .values(
            status=case(
                (providers.c.enabled.is_(True), str(status)),
                else_=str(ProviderStatus.DISABLED),
            ),
            updated_at=now,
            **values,
        )
    )


def _last_error(error_class: ErrorClass, message: str) -> dict[str, str]:
    return {
        "error_class": str(error_class),
        "message": message,
        "action_required": action_required(error_class),
    }
