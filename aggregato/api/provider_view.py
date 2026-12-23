"""How a provider is shown: its declaration merged with what the database knows about it."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from aggregato.api.errors import ProblemError, error_type
from aggregato.config import Config
from aggregato.db.engine import transaction
from aggregato.db.schema import provider_state, providers, sync_runs
from aggregato.domain.enums import (
    Acquisition,
    Capability,
    ErrorClass,
    FetchMode,
    MediaType,
    ProviderStatus,
    RunStatus,
)
from aggregato.providers.registry import ProviderInfo
from aggregato.providers.settings import (
    UnsupportedProviderSchema,
    public_settings,
    withheld_settings,
)


class LastError(BaseModel):
    """The last failure, and what the operator should do about it.

    A failure that only says "sync failed" costs the operator a debugging session, so each error
    class comes with its own instruction in ``action_required``.
    """

    error_class: ErrorClass
    message: str
    action_required: str | None = None


class LastCheck(BaseModel):
    """The latest explicitly requested provider diagnostic, separate from sync health."""

    status: Literal["pending", "success", "failure"]
    lineage_id: uuid.UUID
    requested_at: datetime | None = None
    completed_at: datetime | None = None
    detail: str | None = None
    error_class: ErrorClass | None = None


class ProviderView(BaseModel):
    """One provider, exactly the object ``contracts/openapi.yaml`` declares."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    enabled: bool
    status: ProviderStatus
    acquisition: Acquisition
    #: False for drop-in development providers, which the UI must label ``unreviewed``.
    reviewed: bool
    capabilities: list[Capability]
    media_types: list[MediaType]
    poll_interval_seconds: int
    next_run_at: datetime | None = None
    last_success_at: datetime | None = None
    consecutive_failures: int = 0
    last_error: LastError | None = None
    #: Settings fixed by the config file, which the UI shows as uneditable.
    file_pinned_settings: list[str] = Field(default_factory=list)
    #: Configured values that are safe to render.  Write-only and secret fields never leave the API.
    current_settings: dict[str, Any] = Field(default_factory=dict)
    #: Names of configured settings withheld from ``current_settings``. Empty for read-only clients.
    saved_secret_settings: list[str] = Field(default_factory=list)
    last_check: LastCheck | None = None


async def provider_views(
    engine: AsyncEngine, config: Config, infos: Sequence[ProviderInfo], *, readonly: bool = False
) -> list[ProviderView]:
    """Show the given providers, in the given order.

    A provider without a database row was never enabled, which is how a fresh install looks.
    A read-only viewer gets no error details and is not told which credentials are saved.
    """
    ids = [info.id for info in infos]
    newest_checks = (
        select(func.max(sync_runs.c.id))
        .where(sync_runs.c.mode == str(FetchMode.CHECK), sync_runs.c.provider_id.in_(ids))
        .group_by(sync_runs.c.provider_id)
    )
    async with transaction(engine) as conn:
        found = await conn.execute(
            select(
                providers,
                provider_state.c.next_run_at,
                provider_state.c.last_success_at,
                provider_state.c.consecutive_failures,
                provider_state.c.effective_interval_seconds,
                provider_state.c.requested_mode,
                provider_state.c.requested_lineage_id,
            )
            .select_from(providers.outerjoin(provider_state))
            .where(providers.c.id.in_(ids))
        )
        rows = {row.id: row for row in found}
        found = await conn.execute(select(sync_runs).where(sync_runs.c.id.in_(newest_checks)))
        checks = {row.provider_id: row for row in found}
    return [
        _view(info, rows.get(info.id), config, checks.get(info.id), readonly=readonly)
        for info in infos
    ]


def _view(
    info: ProviderInfo,
    row: Any | None,
    config: Config,
    check_row: Any | None,
    *,
    readonly: bool,
) -> ProviderView:
    """Merge a provider's declaration with its database state into the contract's shape."""
    pinned = sorted(p for p in config.file_pinned if p.startswith(f"providers.{info.id}."))
    interval = int(info.default_poll_interval.total_seconds())
    settings = config.settings_in_force(info.id, None if row is None else row.config)
    current_settings = _public_settings(info.config_schema, settings)
    # The schema was accepted just above, so this cannot fail where that did not.
    saved_secrets = [] if readonly else withheld_settings(info.config_schema, settings)
    last_check = _last_check(row, check_row, readonly=readonly)

    if row is None:
        # Discovered but never enabled: the fresh-install state, and not an error.
        return ProviderView(
            id=info.id,
            name=info.name,
            enabled=False,
            status=ProviderStatus.DISABLED,
            acquisition=Acquisition(info.acquisition),
            reviewed=info.reviewed,
            capabilities=[Capability(c) for c in sorted(info.capabilities)],
            media_types=[MediaType(m) for m in sorted(info.media_types)],
            poll_interval_seconds=interval,
            file_pinned_settings=pinned,
            current_settings=current_settings,
            saved_secret_settings=saved_secrets,
            last_check=last_check,
        )

    return ProviderView(
        id=info.id,
        name=info.name,
        enabled=bool(row.enabled),
        status=ProviderStatus(row.status),
        acquisition=Acquisition(info.acquisition),
        reviewed=info.reviewed,
        capabilities=[Capability(c) for c in sorted(info.capabilities)],
        media_types=[MediaType(m) for m in sorted(info.media_types)],
        poll_interval_seconds=int(row.effective_interval_seconds or interval),
        next_run_at=row.next_run_at,
        last_success_at=row.last_success_at,
        consecutive_failures=int(row.consecutive_failures or 0),
        last_error=(
            LastError(
                error_class=ErrorClass(row.last_error["error_class"]),
                message="Provider error details are available to the operator.",
            )
            if readonly and row.last_error
            else LastError.model_validate(row.last_error)
            if row.last_error
            else None
        ),
        file_pinned_settings=pinned,
        current_settings=current_settings,
        saved_secret_settings=saved_secrets,
        last_check=last_check,
    )


def _last_check(
    provider_row: Any | None, check_row: Any | None, *, readonly: bool
) -> LastCheck | None:
    """Project a pending request or the latest completed check into the provider view."""
    if provider_row is not None and provider_row.requested_mode == str(FetchMode.CHECK):
        lineage = provider_row.requested_lineage_id
        if lineage is not None:
            return LastCheck(
                status="pending",
                lineage_id=lineage,
            )
    if check_row is None:
        return None
    status: Literal["pending", "success", "failure"] = (
        "pending"
        if check_row.status == str(RunStatus.RUNNING)
        else ("success" if check_row.status == str(RunStatus.SUCCESS) else "failure")
    )
    return LastCheck(
        status=status,
        lineage_id=check_row.lineage_id,
        requested_at=check_row.started_at,
        completed_at=check_row.finished_at,
        detail=None if readonly else check_row.error_message,
        error_class=ErrorClass(check_row.error_class) if check_row.error_class else None,
    )


def _public_settings(schema: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """Project settings through the shared schema policy, reporting invalid manifests."""
    try:
        return public_settings(schema, settings)
    except UnsupportedProviderSchema as exc:
        raise ProblemError(
            status=500,
            title="Provider configuration schema is unsupported",
            detail=str(exc),
            type=error_type("provider-schema-unsupported"),
        ) from exc
