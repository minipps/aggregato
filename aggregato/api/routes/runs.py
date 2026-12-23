"""Operational history: sync attempts and retained poison records."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, Query, WebSocket
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.requests import Request

from aggregato.api.clock import now as request_now
from aggregato.api.deps import AuthContext, require_auth, require_operator, require_websocket_auth
from aggregato.api.errors import ProblemError, error_type
from aggregato.api.pagination import clamp_limit
from aggregato.api.provider_store import installed_provider
from aggregato.api.queries import fetch_page
from aggregato.api.schemas import PageResponse
from aggregato.db.engine import transaction
from aggregato.db.schema import ingest_failures, provider_state, providers, replay_jobs, sync_runs
from aggregato.domain.enums import (
    ErrorClass,
    FetchMode,
    IngestStage,
    ProviderStatus,
    RunPhase,
    RunStatus,
)

router = APIRouter(tags=["operations"])

#: A run without its log and captured responses, which can be large and are read one at a time.
_SUMMARY = [column for column in sync_runs.c if column.name not in {"log", "raw_responses"}]


class SyncRun(BaseModel):
    id: int
    provider_id: str
    lineage_id: uuid.UUID
    attempt: int
    mode: FetchMode
    status: RunStatus
    phase: RunPhase
    started_at: datetime
    finished_at: datetime | None = None
    updated_at: datetime
    items_seen: int
    items_written: int
    items_failed: int
    progress_total: int | None = None
    progress_percent: int | None = None
    checkpoint_count: int
    last_checkpoint_at: datetime | None = None
    cursor_before: dict[str, object] | None = None
    cursor_after: dict[str, object] | None = None
    error_class: ErrorClass | None = None
    error_message: str | None = None
    next_retry_at: datetime | None = None
    log_excerpt: str | None = None


class RunHttpResponseMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: str = Field(max_length=32)
    url: str = Field(max_length=2048)
    status: int


class SyncRunDiagnostics(BaseModel):
    run_id: int
    raw_responses: list[RunHttpResponseMetadata]
    log: str | None = None


class SyncProviderState(BaseModel):
    """The scheduler-facing state needed to distinguish queued from running work."""

    id: str
    enabled: bool
    status: ProviderStatus
    requested_mode: FetchMode | None = None
    requested_lineage_id: uuid.UUID | None = None
    next_run_at: datetime | None = None


class SyncSnapshot(BaseModel):
    """The latest durable sync state, shared by HTTP and websocket consumers."""

    type: Literal["snapshot"] = "snapshot"
    generated_at: datetime
    providers: list[SyncProviderState]
    runs: list[SyncRun]


class IngestFailure(BaseModel):
    id: int
    provider_id: str
    sync_run_id: int
    native_id: str | None = None
    stage: IngestStage
    error: str
    raw_payload: dict[str, object]
    created_at: datetime
    resolved_at: datetime | None = None


class LastRunView(BaseModel):
    """The latest recorded run, without claiming that the API checked credentials."""

    status: RunStatus | None = None
    error_class: ErrorClass | None = None
    detail: str | None = None


class ReplayResult(BaseModel):
    replayed: bool = False
    queued: bool = False
    job_id: int | None = None


@router.get("/sync/status", response_model=SyncSnapshot)
async def sync_status(
    request: Request,
    auth: Annotated[AuthContext, Depends(require_auth)],
    provider_id: str | None = None,
    lineage_id: uuid.UUID | None = None,
) -> SyncSnapshot:
    """Return the current queue and latest non-diagnostic run for each provider."""
    return await _snapshot(
        request.app.state.engine,
        generated_at=request_now(request),
        provider_id=provider_id,
        lineage_id=lineage_id,
        readonly=auth.readonly,
    )


@router.websocket("/ws/sync")
async def sync_socket(
    websocket: WebSocket,
    provider_id: str | None = None,
    lineage_id: uuid.UUID | None = None,
) -> None:
    """Stream database-backed sync snapshots to a browser or another authenticated client."""
    try:
        auth = await require_websocket_auth(websocket)
    except ProblemError:
        # WebSocket routes do not pass through the HTTP problem-detail handlers.  A policy close is
        # the interoperable way to reject an unauthenticated handshake without putting credentials
        # in a URL or sending a JSON error before the connection is accepted.
        await websocket.close(code=1008, reason="authentication required")
        return

    app = websocket.app
    await app.state.live.stream(
        websocket,
        ("sync", provider_id, lineage_id, auth.readonly),
        lambda: _snapshot(
            app.state.engine,
            generated_at=app.state.clock.now(),
            provider_id=provider_id,
            lineage_id=lineage_id,
            readonly=auth.readonly,
        ),
    )


@router.get("/sync/runs", response_model=PageResponse[SyncRun])
async def list_runs(
    request: Request,
    auth: Annotated[AuthContext, Depends(require_auth)],
    provider: str | None = None,
    status: Annotated[list[RunStatus] | None, Query()] = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> PageResponse[SyncRun]:
    """Return the attempts of every provider, newest first; ``lineage_id`` groups retries.

    Connection checks are left out: they sync nothing, and ``Provider.last_check`` has the latest.
    """
    return await _runs(
        request, auth, provider=provider, statuses=status, limit=limit, cursor=cursor
    )


@router.get("/providers/{id}/runs", response_model=PageResponse[SyncRun])
async def provider_runs(
    request: Request,
    id: str,
    auth: Annotated[AuthContext, Depends(require_auth)],
    status: RunStatus | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> PageResponse[SyncRun]:
    """Return one provider's attempts, as :func:`list_runs` does."""
    statuses = None if status is None else [status]
    return await _runs(request, auth, provider=id, statuses=statuses, limit=limit, cursor=cursor)


async def _runs(
    request: Request,
    auth: AuthContext,
    *,
    provider: str | None,
    statuses: list[RunStatus] | None,
    limit: int | None,
    cursor: str | None,
) -> PageResponse[SyncRun]:
    query = select(*_SUMMARY).where(sync_runs.c.mode != str(FetchMode.CHECK))
    if provider is not None:
        query = query.where(sync_runs.c.provider_id == provider)
    if statuses:
        query = query.where(sync_runs.c.status.in_([str(status) for status in statuses]))
    async with transaction(request.app.state.engine) as conn:
        page = await fetch_page(
            conn,
            query,
            sort_col=sync_runs.c.started_at,
            id_col=sync_runs.c.id,
            sort="started_at",
            order="desc",
            cursor=cursor,
            limit=clamp_limit(limit),
        )
    return PageResponse(
        items=[_run(row, readonly=auth.readonly) for row in page.items],
        next_cursor=page.next_cursor,
    )


@router.get("/providers/{id}/last-run", response_model=LastRunView, tags=["providers"])
async def latest_provider_run(
    request: Request,
    id: str,
    auth: Annotated[AuthContext, Depends(require_auth)],
) -> LastRunView:
    """Report the provider's latest recorded run without contacting the platform.

    A provider that has never run returns a null status with a "not yet known" detail. An actual
    credential check, when needed, belongs in a durable worker request and is intentionally not
    hidden behind this read endpoint.
    """
    engine: AsyncEngine = request.app.state.engine
    installed_provider(request, id)

    async with transaction(engine) as conn:
        row = (
            await conn.execute(
                select(sync_runs.c.status, sync_runs.c.error_class, sync_runs.c.error_message)
                .where(
                    sync_runs.c.provider_id == id,
                    sync_runs.c.mode != str(FetchMode.CHECK),
                )
                .order_by(sync_runs.c.started_at.desc(), sync_runs.c.id.desc())
                .limit(1)
            )
        ).first()

    if row is None:
        return LastRunView(detail="this provider has not run yet")
    status = RunStatus(row.status)
    detail = row.error_message
    if detail is None and status is RunStatus.SUCCESS:
        detail = "last run completed without an error"
    return LastRunView(
        status=status,
        error_class=ErrorClass(row.error_class) if row.error_class else None,
        detail=None if auth.readonly else detail,
    )


@router.get(
    "/providers/{id}/runs/{run_id}/diagnostics",
    response_model=SyncRunDiagnostics,
    dependencies=[Depends(require_operator)],
)
async def run_diagnostics(request: Request, id: str, run_id: int) -> SyncRunDiagnostics:
    """Return retained child logs and host HTTP response snapshots for one attempt."""
    async with transaction(request.app.state.engine) as conn:
        row = (
            await conn.execute(
                select(sync_runs).where(
                    sync_runs.c.id == run_id,
                    sync_runs.c.provider_id == id,
                )
            )
        ).first()
    if row is None:
        raise ProblemError(status=404, title="Sync run not found", type=error_type("run-not-found"))
    return SyncRunDiagnostics(
        run_id=run_id,
        log=row.log,
        raw_responses=_response_metadata(row.raw_responses),
    )


@router.get(
    "/ingest-failures",
    response_model=PageResponse[IngestFailure],
    dependencies=[Depends(require_operator)],
)
async def list_ingest_failures(
    request: Request,
    provider: str | None = None,
    resolved: bool = False,
    limit: int | None = None,
    cursor: str | None = None,
) -> PageResponse[IngestFailure]:
    """List retained failed records, including their replay payloads."""
    query = select(ingest_failures).where(
        ingest_failures.c.resolved_at.is_not(None)
        if resolved
        else ingest_failures.c.resolved_at.is_(None)
    )
    if provider is not None:
        query = query.where(ingest_failures.c.provider_id == provider)
    async with transaction(request.app.state.engine) as conn:
        page = await fetch_page(
            conn,
            query,
            sort_col=ingest_failures.c.created_at,
            id_col=ingest_failures.c.id,
            sort="created_at",
            order="desc",
            cursor=cursor,
            limit=clamp_limit(limit),
        )
    return PageResponse(items=[_failure(row) for row in page.items], next_cursor=page.next_cursor)


@router.post("/ingest-failures/{id}/replay", status_code=202, response_model=ReplayResult)
async def replay_ingest_failure(request: Request, id: int) -> ReplayResult:
    """Queue a replay; normalization and writing stay in the worker child/parent boundary."""
    now = request_now(request)
    async with transaction(request.app.state.engine) as conn:
        row = (
            await conn.execute(
                select(ingest_failures.c.provider_id, ingest_failures.c.native_id).where(
                    ingest_failures.c.id == id,
                    ingest_failures.c.resolved_at.is_(None),
                )
            )
        ).first()
        if row is None:
            return ReplayResult()
        if row.native_id is None:
            raise ProblemError(
                status=409,
                title="Failure has no replay identity",
                detail=(
                    "legacy failures without a captured provider identity cannot be replayed safely"
                ),
                type=error_type("replay-identity-missing"),
            )

        active = (
            await conn.execute(
                select(providers.c.enabled, providers.c.status).where(
                    providers.c.id == row.provider_id
                )
            )
        ).first()
        if active is None or not active.enabled:
            raise ProblemError(
                status=409,
                title="Provider is not enabled",
                detail=f"enable {row.provider_id} before replaying a failure",
                type=error_type("provider-not-enabled"),
            )
        if active.status == "syncing":
            raise ProblemError(
                status=409,
                title="A sync is already running",
                detail=f"{row.provider_id} is already syncing; replay will be retried later",
                type=error_type("sync-in-flight"),
            )

        existing = (
            await conn.execute(
                select(replay_jobs.c.id)
                .where(
                    replay_jobs.c.failure_id == id,
                    replay_jobs.c.finished_at.is_(None),
                    replay_jobs.c.failed_at.is_(None),
                )
                .order_by(replay_jobs.c.id.desc())
                .limit(1)
            )
        ).first()
        if existing is not None:
            return ReplayResult(queued=True, job_id=int(existing.id))

        lineage = uuid.uuid4()
        result = await conn.execute(
            replay_jobs.insert().values(
                failure_id=id,
                provider_id=row.provider_id,
                lineage_id=lineage,
                created_at=now,
            )
        )
        primary_key = result.inserted_primary_key
        assert primary_key is not None
        state_update = await conn.execute(
            update(provider_state)
            .where(provider_state.c.provider_id == row.provider_id)
            .values(next_run_at=now)
        )
        if state_update.rowcount != 1:
            raise ProblemError(
                status=503,
                title="Provider state is incomplete",
                detail="the provider has no scheduling state; repair it before queueing replay",
                type=error_type("provider-state-missing"),
            )
    return ReplayResult(queued=True, job_id=int(primary_key[0]))


async def _snapshot(
    engine: AsyncEngine,
    *,
    generated_at: datetime,
    provider_id: str | None,
    lineage_id: uuid.UUID | None,
    readonly: bool,
) -> SyncSnapshot:
    """Read a complete sync snapshot in one transaction for HTTP and websocket callers."""
    provider_query = select(
        providers.c.id,
        providers.c.enabled,
        providers.c.status,
        provider_state.c.requested_mode,
        provider_state.c.requested_lineage_id,
        provider_state.c.next_run_at,
    ).select_from(
        providers.outerjoin(provider_state, provider_state.c.provider_id == providers.c.id)
    )
    latest_query = select(func.max(sync_runs.c.id).label("id")).where(
        sync_runs.c.mode != str(FetchMode.CHECK)
    )
    if provider_id is not None:
        provider_query = provider_query.where(providers.c.id == provider_id)
        latest_query = latest_query.where(sync_runs.c.provider_id == provider_id)
    if lineage_id is not None:
        latest_query = latest_query.where(sync_runs.c.lineage_id == lineage_id)
    latest_ids = latest_query.group_by(sync_runs.c.provider_id).subquery()
    run_query = select(sync_runs).where(sync_runs.c.id.in_(select(latest_ids.c.id)))
    if provider_id is not None:
        run_query = run_query.where(sync_runs.c.provider_id == provider_id)
    if lineage_id is not None:
        run_query = run_query.where(sync_runs.c.lineage_id == lineage_id)
    run_query = run_query.order_by(sync_runs.c.started_at.desc(), sync_runs.c.id.desc())

    async with transaction(engine) as conn:
        provider_rows = list(await conn.execute(provider_query))
        run_rows = list(await conn.execute(run_query))
    return SyncSnapshot(
        generated_at=generated_at,
        providers=[
            SyncProviderState(
                id=row.id,
                enabled=bool(row.enabled),
                status=ProviderStatus(row.status),
                requested_mode=row.requested_mode,
                requested_lineage_id=row.requested_lineage_id,
                next_run_at=row.next_run_at,
            )
            for row in provider_rows
        ],
        runs=[_run(row, readonly=readonly) for row in run_rows],
    )


def _run(row: Any, *, readonly: bool = False) -> SyncRun:
    total = getattr(row, "progress_total", None)
    seen = int(row.items_seen or 0)
    percent = None if total is None else 100 if total == 0 else min(100, round(seen * 100 / total))
    updated_at = getattr(row, "updated_at", None)
    if updated_at is None:
        updated_at = row.started_at
    return SyncRun(
        id=row.id,
        provider_id=row.provider_id,
        lineage_id=row.lineage_id,
        attempt=row.attempt,
        mode=row.mode,
        status=RunStatus(row.status),
        phase=RunPhase(getattr(row, "phase", RunPhase.STARTING)),
        started_at=row.started_at,
        finished_at=row.finished_at,
        updated_at=updated_at,
        items_seen=seen,
        items_written=row.items_written,
        items_failed=row.items_failed,
        progress_total=total,
        progress_percent=percent,
        checkpoint_count=int(getattr(row, "checkpoint_count", 0) or 0),
        last_checkpoint_at=getattr(row, "last_checkpoint_at", None),
        cursor_before=None if readonly else getattr(row, "cursor_before", None),
        cursor_after=None if readonly else getattr(row, "cursor_after", None),
        error_class=ErrorClass(row.error_class) if row.error_class else None,
        error_message=None if readonly else row.error_message,
        next_retry_at=getattr(row, "next_retry_at", None),
        log_excerpt=None if readonly else row.log_excerpt,
    )


def _failure(row: Any) -> IngestFailure:
    return IngestFailure(
        id=row.id,
        provider_id=row.provider_id,
        sync_run_id=row.sync_run_id,
        native_id=row.native_id,
        stage=IngestStage(row.stage),
        error=row.error,
        raw_payload=row.raw_payload,
        created_at=row.created_at,
        resolved_at=row.resolved_at,
    )


def _response_metadata(value: object) -> list[RunHttpResponseMetadata]:
    if not isinstance(value, list):
        return []
    return [
        RunHttpResponseMetadata(
            method=method[:32], url=_safe_diagnostic_url(item.get("url")), status=status
        )
        for item in value
        if isinstance(item, dict)
        and isinstance((method := item.get("method")), str)
        and type(status := item.get("status")) is int
    ]


def _safe_diagnostic_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    authority = parts.netloc.rsplit("@", 1)[-1]
    if parts.scheme not in {"http", "https"} or not authority:
        return ""
    return urlunsplit((parts.scheme, authority, parts.path, "", ""))[:2048]
