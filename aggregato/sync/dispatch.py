"""Turn a provider that is due into a run: a queued job first, else a request, else a sync."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from aggregato.config import Config
from aggregato.domain.clock import SYSTEM_CLOCK, Clock
from aggregato.domain.enums import FetchMode, ProviderStatus, RunStatus
from aggregato.domain.models import Cursor
from aggregato.sync.jobs import (
    ImportLease,
    ReplayLease,
    claim_import,
    claim_replay,
    fail_import,
    fail_replay,
    finish_import,
    finish_replay,
)
from aggregato.sync.lifecycle import RunPlan
from aggregato.sync.run import run_once
from aggregato.sync.runner import RunOutcome
from aggregato.sync.scheduler import DueProvider

log = logging.getLogger(__name__)


def build_dispatch(
    engine: AsyncEngine,
    config: Config,
    *,
    clock: Clock = SYSTEM_CLOCK,
) -> Callable[[DueProvider], Awaitable[None]]:
    """Build the callable the scheduler invokes for one due provider.

    A closure rather than a class: it captures three things and has one method, and a class here
    would be an object with no state of its own.
    """

    async def dispatch(due: DueProvider) -> None:
        now = clock.now()
        job = await claim_import(engine, due.provider_id, now=now) or await claim_replay(
            engine, due.provider_id, now=now
        )
        try:
            outcome = await run_once(engine, config, _plan(due, job), clock=clock)
        except Exception as exc:
            await _fail(engine, job, exc, now=clock.now())
            raise
        await _settle(engine, job, outcome, now=clock.now())

    return dispatch


def _plan(due: DueProvider, job: ImportLease | ReplayLease | None) -> RunPlan:
    sync = RunPlan(
        provider_id=due.provider_id,
        mode=FetchMode.INCREMENTAL,
        interval_seconds=due.interval_seconds,
        retry_step=due.retry_step,
        consecutive_failures=due.consecutive_failures,
    )
    # A job has its own lineage and leaves a waiting request alone.
    if isinstance(job, ImportLease):
        return replace(sync, mode=FetchMode.IMPORT, lineage_id=job.lineage_id, import_path=job.path)
    if isinstance(job, ReplayLease):
        return replace(
            sync, mode=FetchMode.REPLAY, lineage_id=job.lineage_id, replay_record=job.record
        )
    # The lineage comes from a request, or from the failed attempt that this run repeats.
    sync = replace(sync, lineage_id=due.requested_lineage_id, requested_mode=due.requested_mode)
    if due.requested_mode == str(FetchMode.CHECK):
        status = due.status if due.enabled else ProviderStatus.IDLE
        return replace(sync, mode=FetchMode.CHECK, status_after_check=status)
    if due.requested_mode == str(FetchMode.FULL):
        sync = replace(sync, mode=FetchMode.FULL)
    return replace(sync, cursor=Cursor(state=due.cursor) if due.cursor else None)


async def _settle(
    engine: AsyncEngine,
    job: ImportLease | ReplayLease | None,
    outcome: RunOutcome,
    *,
    now: datetime,
) -> None:
    """Finish the job the run was for, or mark it failed when the run did not fully succeed."""
    succeeded = outcome.status is RunStatus.SUCCESS
    if isinstance(job, ImportLease) and succeeded:
        if await finish_import(engine, job, now=now):
            await _remove_import_file(job.path)
    elif isinstance(job, ReplayLease) and succeeded and not outcome.failures:
        await finish_replay(engine, job, now=now)
    else:
        error = RuntimeError(outcome.error_message or "the run did not complete")
        await _fail(engine, job, error, now=now)


async def _fail(
    engine: AsyncEngine,
    job: ImportLease | ReplayLease | None,
    error: Exception,
    *,
    now: datetime,
) -> None:
    if isinstance(job, ImportLease):
        await fail_import(engine, job, error=error, now=now)
    elif isinstance(job, ReplayLease):
        await fail_replay(engine, job, error=error, now=now)


async def _remove_import_file(path: Path) -> None:
    try:
        await asyncio.to_thread(path.unlink, missing_ok=True)
    except OSError:
        log.warning("could not remove completed import file %s", path, exc_info=True)
