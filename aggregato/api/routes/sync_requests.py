"""Queue work on a provider for the worker: a sync or a check.

The API cannot start a run itself, because import-linter forbids it from importing
``aggregato.sync``. It records the request, and the scheduler picks it up within a poll interval.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from starlette.requests import Request

from aggregato.api.clock import now as request_now
from aggregato.api.errors import ProblemError, error_type
from aggregato.api.provider_store import (
    installed_provider,
    missing_state,
    require_ready,
    save_provider,
)
from aggregato.config import Config
from aggregato.db.engine import write_transaction
from aggregato.db.schema import provider_state, providers, sync_runs
from aggregato.domain.enums import FetchMode, ProviderStatus, RunStatus
from aggregato.providers.settings import validate_settings

router = APIRouter(tags=["providers"])


class SyncQueued(BaseModel):
    """What ``POST /providers/{id}/sync`` returns: the lineage the attempts will share."""

    lineage_id: uuid.UUID


class SyncRequest(BaseModel):
    """Validated body for a queued sync request."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["incremental", "full"] = "incremental"


@router.post("/providers/{id}/sync", status_code=202, response_model=SyncQueued)
async def sync_now(
    request: Request,
    id: str,
    # Annotated rather than `= Body(...)`: a call in a default is ruff's B008, and this is
    # FastAPI's own current recommendation anyway.
    body: Annotated[SyncRequest | None, Body()] = None,
) -> SyncQueued:
    """Make the provider due now. Returns 202 because the run is queued, not performed.

    Args:
        request: The request.
        id: Provider id.
        body: Optional ``{"mode": "incremental" | "full"}``. The mode is recorded so that the
            dispatch runs it as asked, not as the scheduler's incremental default. The guards on a
            full run depend on that.

    Returns:
        The ``lineage_id`` the run and its retries share, so a caller follows the attempts as one
        piece of work.

    Failure modes: 404 if not installed; 409 if disabled, misconfigured or already syncing, because
    two runs of one provider would race on its cursor.
    """
    installed_provider(request, id)
    mode = (body or SyncRequest()).mode
    now = request_now(request)
    lineage = uuid.uuid4()
    before = "triggering a sync"

    async with write_transaction(request.app.state.engine) as conn:
        await require_ready(conn, id, before=before, lock=True)
        values: dict[str, Any] = {
            "next_run_at": now,
            "requested_mode": mode,
            "requested_lineage_id": lineage,
        }
        if mode == "full":
            # A "full" run that resumed from a cursor would not be full.
            values["cursor"] = None
        state = await conn.execute(
            update(provider_state).where(provider_state.c.provider_id == id).values(values)
        )
        if state.rowcount != 1:
            raise missing_state(before)
        # The operator has presumably fixed whatever a degraded provider was complaining about.
        await conn.execute(
            update(providers)
            .where(providers.c.id == id)
            .values(status=str(ProviderStatus.IDLE), updated_at=now)
        )
    return SyncQueued(lineage_id=lineage)


@router.post("/providers/{id}/check", status_code=202, response_model=SyncQueued)
async def check_provider(request: Request, id: str) -> SyncQueued:
    """Queue an isolated provider diagnostic without enabling or rescheduling it.

    Failure modes: 404 if not installed; 409 while another operation is pending or running; 422
    when the provider's settings are invalid.
    """
    config: Config = request.app.state.config
    info = installed_provider(request, id)
    lineage = uuid.uuid4()

    async with write_transaction(request.app.state.engine) as conn:
        row = (
            await conn.execute(
                select(providers.c.status, providers.c.config, provider_state.c.requested_mode)
                .select_from(providers.outerjoin(provider_state))
                .where(providers.c.id == id)
                # PostgreSQL cannot lock the side of an outer join that may be missing.
                .with_for_update(of=providers)
            )
        ).first()
        configured = config.providers.get(id)
        settings = config.settings_in_force(id, None if row is None else row.config)
        error = (configured.error if configured is not None else None) or "; ".join(
            validate_settings(info.config_schema, settings)
        )
        if error:
            raise ProblemError(
                status=422,
                title="Provider configuration is invalid",
                detail=error,
                type=error_type("provider-config-invalid"),
            )
        running = select(sync_runs.c.id).where(
            sync_runs.c.provider_id == id, sync_runs.c.status == str(RunStatus.RUNNING)
        )
        if (
            row is not None
            and (row.status == str(ProviderStatus.SYNCING) or row.requested_mode is not None)
        ) or (await conn.execute(running.limit(1))).first() is not None:
            raise ProblemError(
                status=409,
                title="A provider operation is already pending",
                detail=f"{id} is already syncing or has an explicit request pending",
                type=error_type("provider-operation-in-flight"),
            )
        await save_provider(
            conn,
            info,
            now=request_now(request),
            provider={},
            # The request makes this due by itself, so the ordinary schedule stays as it is.
            state={"requested_mode": str(FetchMode.CHECK), "requested_lineage_id": lineage},
        )
    return SyncQueued(lineage_id=lineage)
