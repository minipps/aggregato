"""Provider discovery, settings, checks, enablement, and sync requests.

Discovery reads static manifests. Check and sync requests are queued for the worker; the API does
not import provider code or run a provider operation in the request process. Fetching starts only
after explicit enablement, and checks run only after an operator requests them.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Body, Depends, File, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from starlette.requests import Request

from aggregato.api.clock import now as request_now
from aggregato.api.deps import AuthContext, require_auth
from aggregato.api.errors import ProblemError, error_type
from aggregato.config import Config
from aggregato.db.engine import transaction
from aggregato.db.schema import import_jobs, provider_state, providers, sync_runs
from aggregato.domain.enums import (
    Acquisition,
    Capability,
    ErrorClass,
    FetchMode,
    MediaType,
    ProviderStatus,
    RunStatus,
)
from aggregato.providers.registry import ProviderInfo, discover_providers
from aggregato.providers.settings import (
    UnsupportedProviderSchema,
    public_settings,
    validate_settings,
    withheld_settings,
)

router = APIRouter(tags=["providers"])


class LastError(BaseModel):
    """The last failure, and what the operator should do about it.

    ``action_required`` is the whole point : a failure that only says "sync failed" costs an
    operator a debugging session, so every error class carries its own instruction ( fills these
    in per class).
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


class SyncQueued(BaseModel):
    """What ``POST /providers/{id}/sync`` returns: the lineage the attempts will share."""

    lineage_id: uuid.UUID


class SyncRequest(BaseModel):
    """Validated body for a queued sync request."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["incremental", "full"] = "incremental"


MAX_IMPORT_BYTES = 50 * 1024 * 1024
_IMPORT_QUOTA_LOCK_KEY: Final = 482901736
"""PostgreSQL transaction-lock key shared by every API process admitting an import."""


@dataclass(frozen=True, slots=True)
class StoredImport:
    """A staged upload and the durable path it will receive after admission."""

    path: Path
    temporary: Path
    size: int


class LastRunView(BaseModel):
    """The latest recorded run, without claiming that the API checked credentials."""

    status: RunStatus | None = None
    error_class: ErrorClass | None = None
    detail: str | None = None


@router.get("/providers", response_model=list[ProviderView])
async def list_providers(
    request: Request, auth: Annotated[AuthContext, Depends(require_auth)]
) -> list[ProviderView]:
    """Every discovered provider, enabled or not, with its provenance and health.

    Inputs: none beyond authentication.

    Returns: one entry per provider found in bundled or drop-in manifests. Discovery reads
    declarations only and never runs provider code, so listing a provider cannot cause a request to
    a platform.
    A provider with no database row yet reports as ``disabled`` with zero failures, which is what a
    fresh install looks like.
    """
    config: Config = request.app.state.config
    engine: AsyncEngine = request.app.state.engine
    rows = await _provider_rows(engine)
    checks = await _check_rows(engine)

    return [
        _view(info, rows.get(info.id), config, checks.get(info.id), readonly=auth.readonly)
        for info in sorted(discover_providers(config.provider_dir), key=lambda i: i.id)
        if info.api_visible
    ]


@router.post("/providers/{id}/enable", response_model=ProviderView)
async def enable_provider(request: Request, id: str) -> ProviderView:
    """Enable a provider and make it due immediately.

    This is an explicit operator action; providers are disabled by default.

    Failure modes: 404 problem+json if no such provider is installed; 422 if its configuration is
    invalid, in which case it is marked ``misconfigured`` rather than enabled — a broken provider
    never blocks the service or another provider.
    """
    return await _set_enabled(request, id, enabled=True)


@router.post("/providers/{id}/disable", response_model=ProviderView)
async def disable_provider(request: Request, id: str) -> ProviderView:
    """Disable a provider. It keeps its archive and its cursor; it simply stops being due.

    Disabling preserves the provider's archive and cursor; it stops future scheduled fetches.
    """
    return await _set_enabled(request, id, enabled=False)


@router.get("/providers/{id}/config-schema", response_model=dict[str, Any])
async def provider_config_schema(request: Request, id: str) -> dict[str, Any]:
    """Return the provider's declarative settings schema, never its configured values.

    Pydantic produces the schema from the provider's own ``config_model``.  This keeps the API and
    the schema-driven UI independent of provider-specific fields; ``SecretStr`` fields and explicit
    ``writeOnly`` extras survive in the resulting JSON Schema without a host-maintained secret list.
    """
    config: Config = request.app.state.config
    info = _require_installed(id, config.provider_dir)
    return deepcopy(info.config_schema)


@router.put("/providers/{id}/config", response_model=ProviderView)
async def update_provider_config(
    request: Request,
    id: str,
    body: Annotated[dict[str, Any], Body()],
) -> ProviderView:
    """Replace one provider's whole configuration without enabling it.

    A setting missing from ``body`` is forgotten, credentials included. Use ``PATCH`` to change some
    settings and keep the rest.
    """
    return await _save_provider_config(request, id, lambda _stored: body)


@router.patch("/providers/{id}/config", response_model=ProviderView)
async def change_provider_config(
    request: Request,
    id: str,
    body: Annotated[dict[str, Any], Body()],
) -> ProviderView:
    """Change the settings named in ``body`` and keep every other one, as JSON Merge Patch does.

    ``null`` removes a stored setting, returning it to the provider's default. The merged result is
    validated as a whole, so a required setting cannot be removed.
    """

    def merge(stored: dict[str, Any]) -> dict[str, Any]:
        merged = {**stored, **body}
        return {name: value for name, value in merged.items() if value is not None}

    return await _save_provider_config(request, id, merge)


async def _save_provider_config(
    request: Request, id: str, build: Callable[[dict[str, Any]], dict[str, Any]]
) -> ProviderView:
    """Validate and persist the settings ``build`` makes from the stored ones.

    The opaque settings stay in the local database. Responses include only the subset declared
    safe to render by the provider schema; credentials never leave the API. The scheduler reads
    this row for its next run. A valid change to an enabled provider suspended after a never-retry
    failure makes it due immediately; other schedules stay unchanged.

    Failure modes: 404 for an unavailable provider; 409 when its settings are pinned by the YAML
    file; 422 when the result does not satisfy the provider's own configuration model.
    """
    config: Config = request.app.state.config
    engine: AsyncEngine = request.app.state.engine
    info = _require_installed(id, config.provider_dir)
    pinned_prefix = f"providers.{id}."
    if any(path.startswith(pinned_prefix) for path in config.file_pinned):
        raise ProblemError(
            status=409,
            title="Provider configuration is file-pinned",
            detail=f"{id} is configured by the mounted YAML file and cannot be changed on the web.",
            type=error_type("provider-config-file-pinned"),
        )

    now = request_now(request)
    async with transaction(engine) as conn:
        exists = (
            await conn.execute(
                select(providers.c.id, providers.c.enabled, providers.c.status, providers.c.config)
                .where(providers.c.id == id)
                .with_for_update()
            )
        ).first()
        stored = exists.config if exists is not None else None
        settings = build(stored if isinstance(stored, dict) else {})
        errors = validate_settings(info.config_schema, settings)
        if errors:
            raise ProblemError(
                status=422,
                title="Provider configuration is invalid",
                detail="; ".join(errors),
                type=error_type("provider-config-invalid"),
            )
        if exists is not None and exists.status == str(ProviderStatus.SYNCING):
            raise ProblemError(
                status=409,
                title="Provider operation is in flight",
                detail=f"wait for {id}'s current operation to finish before changing its settings",
                type=error_type("provider-operation-in-flight"),
            )
        if exists is None:
            # Saving settings must not start network activity. Enable is a separate, deliberate
            # operation, preserving the fresh-install silence guarantee.
            await conn.execute(
                providers.insert().values(
                    id=id,
                    enabled=False,
                    status=str(ProviderStatus.DISABLED),
                    acquisition=info.acquisition,
                    schema_version=info.schema_version,
                    reviewed=info.reviewed,
                    config=settings,
                    created_at=now,
                    updated_at=now,
                )
            )
            await conn.execute(
                provider_state.insert().values(
                    provider_id=id,
                    effective_interval_seconds=int(info.default_poll_interval.total_seconds()),
                    consecutive_failures=0,
                    retry_step=0,
                    **_now_playing_state_values(info, enabled=False, now=now, fingerprint=None),
                    kv={},
                )
            )
        else:
            await conn.execute(
                update(providers)
                .where(providers.c.id == id)
                .values(config=settings, updated_at=now)
            )
            state_exists = (
                await conn.execute(
                    select(provider_state.c.provider_id, provider_state.c.next_run_at).where(
                        provider_state.c.provider_id == id
                    )
                )
            ).first()
            if state_exists is None:
                state_values = _now_playing_state_values(
                    info, enabled=bool(exists.enabled), now=now, fingerprint=None
                )
                if exists.enabled and exists.status == str(ProviderStatus.DEGRADED):
                    state_values["next_run_at"] = now
                await conn.execute(
                    provider_state.insert().values(
                        provider_id=id,
                        effective_interval_seconds=int(info.default_poll_interval.total_seconds()),
                        consecutive_failures=0,
                        retry_step=0,
                        **state_values,
                        kv={},
                    )
                )
            else:
                state_values = _now_playing_state_values(
                    info, enabled=bool(exists.enabled), now=now, fingerprint=None
                )
                if (
                    exists.enabled
                    and exists.status == str(ProviderStatus.DEGRADED)
                    and state_exists.next_run_at is None
                ):
                    state_values["next_run_at"] = now
                await conn.execute(
                    update(provider_state)
                    .where(provider_state.c.provider_id == id)
                    .values(**state_values)
                )

    rows = await _provider_rows(engine)
    checks = await _check_rows(engine)
    return _view(info, rows.get(id), config, checks.get(id))


@router.post("/providers/{id}/sync", status_code=202, response_model=SyncQueued)
async def sync_now(
    request: Request,
    id: str,
    # Annotated rather than `= Body(...)`: a call in a default is ruff's B008, and this is
    # FastAPI's own current recommendation anyway.
    body: Annotated[SyncRequest | None, Body()] = None,
) -> SyncQueued:
    """Queue a run now by making the provider due.

    The API cannot spawn a run itself because import-linter forbids it from importing
    ``aggregato.sync``. It sets ``next_run_at`` to now so the scheduler dispatches the provider
    within a poll interval. Returns 202 because the run has been
    *queued*, not performed.

    Args:
        request: The request.
        id: Provider id.
        body: Optional ``{"mode": "incremental" | "full"}``. A ``full`` request clears the cursor,
            because that is what "full" means and a full run that resumed from a cursor would not be
            one, and records the mode on ``provider_state.requested_mode`` so the dispatch that
            picks the provider up runs it as ``full`` rather than as the scheduler's incremental
            default — the run's recorded mode and the full-run guards both depend on that.

    Returns:
        The ``lineage_id`` the run and its retries share, so a caller follows the attempts as one
        piece of work.

    Failure modes: 404 if not installed; 409 if a run is already in flight — two concurrent runs of
    one provider would race on its cursor.
    """
    engine: AsyncEngine = request.app.state.engine
    config: Config = request.app.state.config
    _require_installed(id, config.provider_dir)
    mode = (body or SyncRequest()).mode

    now = request_now(request)
    lineage = uuid.uuid4()

    async with transaction(engine) as conn:
        row = (
            await conn.execute(
                select(providers.c.status, providers.c.enabled).where(providers.c.id == id)
            )
        ).first()
        if row is None or not row.enabled:
            raise ProblemError(
                status=409,
                title="Provider is not enabled",
                detail=f"enable {id} before triggering a sync",
                type=error_type("provider-not-enabled"),
            )
        if row.status == str(ProviderStatus.SYNCING):
            raise ProblemError(
                status=409,
                title="A sync is already running",
                detail=f"{id} is already syncing; two runs would race on its cursor",
                type=error_type("sync-in-flight"),
            )
        if row.status == str(ProviderStatus.MISCONFIGURED):
            raise ProblemError(
                status=409,
                title="Provider configuration is invalid",
                detail=f"fix {id}'s configuration before triggering a sync",
                type=error_type("provider-misconfigured"),
            )

        values: dict[str, Any] = {
            "next_run_at": now,
            "requested_mode": mode,
            "requested_lineage_id": lineage,
        }
        if mode == "full":
            # A "full" run that resumed from a cursor would not be full.
            values["cursor"] = None
        state_result = await conn.execute(
            update(provider_state).where(provider_state.c.provider_id == id).values(values)
        )
        if state_result.rowcount != 1:
            raise ProblemError(
                status=503,
                title="Provider state is incomplete",
                detail="the provider has no scheduling state; repair it before syncing",
                type=error_type("provider-state-missing"),
            )
        # A degraded provider asked to sync gets its ladder reset: the operator has presumably fixed
        # whatever it was complaining about, and refusing to try would be unhelpful.
        provider_result = await conn.execute(
            update(providers)
            .where(
                providers.c.id == id,
                providers.c.enabled.is_(True),
                providers.c.status.in_((str(ProviderStatus.IDLE), str(ProviderStatus.DEGRADED))),
            )
            .values(status=str(ProviderStatus.IDLE), updated_at=now)
        )
        if provider_result.rowcount != 1:
            raise ProblemError(
                status=409,
                title="A sync is already running",
                detail=f"{id} changed state while it was being queued",
                type=error_type("sync-in-flight"),
            )

    return SyncQueued(lineage_id=lineage)


@router.get("/providers/{id}/last-run", response_model=LastRunView)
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
    config: Config = request.app.state.config
    _require_installed(id, config.provider_dir)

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


@router.post("/providers/{id}/check", status_code=202, response_model=SyncQueued)
async def check_provider(request: Request, id: str) -> SyncQueued:
    """Queue an isolated provider diagnostic without enabling or rescheduling it."""
    config: Config = request.app.state.config
    engine: AsyncEngine = request.app.state.engine
    info = _require_installed(id, config.provider_dir)
    configured = config.providers.get(id)
    now = request_now(request)
    lineage = uuid.uuid4()

    async with transaction(engine) as conn:
        row = (
            await conn.execute(
                select(
                    providers.c.enabled,
                    providers.c.status,
                    providers.c.config,
                    provider_state.c.requested_mode,
                )
                .select_from(
                    providers.outerjoin(
                        provider_state, provider_state.c.provider_id == providers.c.id
                    )
                )
                .where(providers.c.id == id)
                .with_for_update()
            )
        ).first()
        stored_settings = (
            row.config
            if row is not None and isinstance(row.config, dict) and row.config
            else configured.settings
            if configured is not None
            else {}
        )
        validation_errors = validate_settings(info.config_schema, stored_settings)
        config_error = configured.error if configured is not None else None
        if config_error is not None or validation_errors:
            raise ProblemError(
                status=422,
                title="Provider configuration is invalid",
                detail=config_error or "; ".join(validation_errors),
                type=error_type("provider-config-invalid"),
            )
        if row is not None and (
            row.status == str(ProviderStatus.SYNCING) or row.requested_mode is not None
        ):
            raise ProblemError(
                status=409,
                title="A provider operation is already pending",
                detail=f"{id} is already syncing or has an explicit request pending",
                type=error_type("provider-operation-in-flight"),
            )
        active = (
            await conn.execute(
                select(sync_runs.c.id)
                .where(
                    sync_runs.c.provider_id == id,
                    sync_runs.c.status == str(RunStatus.RUNNING),
                )
                .limit(1)
            )
        ).first()
        if active is not None:
            raise ProblemError(
                status=409,
                title="A provider operation is already running",
                detail=f"{id} already has a running operation",
                type=error_type("provider-operation-in-flight"),
            )

        if row is None:
            await conn.execute(
                providers.insert().values(
                    id=id,
                    enabled=False,
                    status=str(ProviderStatus.DISABLED),
                    acquisition=info.acquisition,
                    schema_version=info.schema_version,
                    reviewed=info.reviewed,
                    config={},
                    created_at=now,
                    updated_at=now,
                )
            )
            await conn.execute(
                provider_state.insert().values(
                    provider_id=id,
                    effective_interval_seconds=int(info.default_poll_interval.total_seconds()),
                    consecutive_failures=0,
                    retry_step=0,
                    # The request predicate makes this due without changing the ordinary schedule.
                    next_run_at=None,
                    requested_mode=str(FetchMode.CHECK),
                    requested_lineage_id=lineage,
                    kv={},
                )
            )
        else:
            state_result = await conn.execute(
                update(provider_state)
                .where(provider_state.c.provider_id == id)
                .values(
                    requested_mode=str(FetchMode.CHECK),
                    requested_lineage_id=lineage,
                )
            )
            if state_result.rowcount != 1:
                await conn.execute(
                    provider_state.insert().values(
                        provider_id=id,
                        effective_interval_seconds=int(info.default_poll_interval.total_seconds()),
                        consecutive_failures=0,
                        retry_step=0,
                        next_run_at=None,
                        requested_mode=str(FetchMode.CHECK),
                        requested_lineage_id=lineage,
                        kv={},
                    )
                )

    return SyncQueued(lineage_id=lineage)


@router.post("/providers/{id}/import", status_code=202, response_model=SyncQueued)
async def import_file(
    request: Request,
    id: str,
    file: Annotated[UploadFile, File(description="A personal export file for this provider")],
) -> SyncQueued:
    """Persist one operator-supplied export and queue it for the worker.

    The upload is validated before it receives a durable job row, so rejected files leave both the
    archive and queue unchanged.  The API stores opaque bytes; provider-specific structural checks
    happen in the isolated child during the import run.
    """
    config: Config = request.app.state.config
    engine: AsyncEngine = request.app.state.engine
    info = _require_installed(id, config.provider_dir)
    if Capability.FILE_IMPORT.value not in info.capabilities:
        raise ProblemError(
            status=422,
            title="Provider does not accept export files",
            detail=f"{id} does not declare the file_import capability",
            type=error_type("import-not-supported"),
        )
    if not file.filename:
        raise ProblemError(
            status=422,
            title="Missing export file",
            detail="choose a non-empty export file before uploading",
            type=error_type("missing-import-file"),
        )

    async with transaction(engine) as conn:
        row = (
            await conn.execute(
                select(providers.c.enabled, providers.c.status, provider_state.c.provider_id)
                .join(provider_state, provider_state.c.provider_id == providers.c.id)
                .where(providers.c.id == id)
            )
        ).first()
    if row is None or not row.enabled:
        raise ProblemError(
            status=409,
            title="Provider is not enabled",
            detail=f"enable {id} before importing an export",
            type=error_type("provider-not-enabled"),
        )
    if row.status == str(ProviderStatus.SYNCING):
        raise ProblemError(
            status=409,
            title="A sync is already running",
            detail=f"{id} is already syncing; upload will be accepted after it finishes",
            type=error_type("sync-in-flight"),
        )
    if row.status == str(ProviderStatus.MISCONFIGURED):
        raise ProblemError(
            status=409,
            title="Provider configuration is invalid",
            detail=f"fix {id}'s configuration before importing an export",
            type=error_type("provider-misconfigured"),
        )

    stored = await _store_import(config.data_dir, id, file)
    try:
        lineage = uuid.uuid4()
        now = request_now(request)
        async with transaction(engine) as conn:
            # The first admission read above is only an early rejection. Lock and recheck the
            # provider while claiming the upload, so a scheduler claim that starts between the two
            # reads cannot be overwritten by this import's next_run_at update. PostgreSQL waits
            # for the active claim; SQLite's writer lock gives the same serialize-or-retry shape.
            locked = (
                await conn.execute(
                    select(providers.c.enabled, providers.c.status, provider_state.c.provider_id)
                    .join(provider_state, provider_state.c.provider_id == providers.c.id)
                    .where(providers.c.id == id)
                    .with_for_update()
                )
            ).first()
            if locked is None or not locked.enabled:
                raise ProblemError(
                    status=409,
                    title="Provider is not enabled",
                    detail=f"enable {id} before importing an export",
                    type=error_type("provider-not-enabled"),
                )
            if locked.status == str(ProviderStatus.SYNCING):
                raise ProblemError(
                    status=409,
                    title="A sync is already running",
                    detail=f"{id} is already syncing; upload will be accepted after it finishes",
                    type=error_type("sync-in-flight"),
                )
            if locked.status == str(ProviderStatus.MISCONFIGURED):
                raise ProblemError(
                    status=409,
                    title="Provider configuration is invalid",
                    detail=f"fix {id}'s configuration before importing an export",
                    type=error_type("provider-misconfigured"),
                )
            # This update is both the durable admission claim and the SQLite writer lock. It keeps
            # two uploads for one provider from checking the filesystem quota at the same time;
            # PostgreSQL holds the row lock until this transaction commits, while SQLite serializes
            # the write transaction. The staged .uploading file is deliberately excluded from the
            # usage scan, so add this request's actual byte count explicitly.
            state_update = await conn.execute(
                update(provider_state)
                .where(provider_state.c.provider_id == id)
                .values(next_run_at=now)
            )
            if state_update.rowcount != 1:
                raise ProblemError(
                    status=503,
                    title="Provider state is incomplete",
                    detail="the provider has no scheduling state; repair it before importing",
                    type=error_type("provider-state-missing"),
                )
            await _lock_import_quota(conn)
            used_bytes = await asyncio.to_thread(_import_usage, stored.path.parent)
            provider_total_bytes = used_bytes + stored.size
            if provider_total_bytes > config.api.import_quota_bytes:
                raise ProblemError(
                    status=413,
                    title="Import storage quota exceeded",
                    detail=(
                        f"imports for {id} would use {provider_total_bytes} bytes including this "
                        "upload; "
                        f"the configured quota is {config.api.import_quota_bytes} bytes"
                    ),
                    type=error_type("import-quota-exceeded"),
                )
            total_used_bytes = await asyncio.to_thread(_import_usage, config.data_dir / "imports")
            total_bytes = total_used_bytes + stored.size
            if total_bytes > config.api.import_total_quota_bytes:
                raise ProblemError(
                    status=413,
                    title="Total import storage quota exceeded",
                    detail=(
                        f"imports would use {total_bytes} bytes including this upload; the "
                        f"configured total quota is {config.api.import_total_quota_bytes} bytes"
                    ),
                    type=error_type("import-total-quota-exceeded"),
                )
            await asyncio.to_thread(stored.temporary.replace, stored.path)
            await conn.execute(
                import_jobs.insert().values(
                    provider_id=id,
                    path=str(stored.path),
                    lineage_id=lineage,
                    created_at=now,
                    attempts=0,
                )
            )
    except Exception:
        # The file has no owner until the import_jobs row commits. Do not leave a private orphan
        # behind when the second, race-safe admission check rejects it.
        await asyncio.to_thread(stored.path.unlink, missing_ok=True)
        await asyncio.to_thread(stored.temporary.unlink, missing_ok=True)
        raise
    return SyncQueued(lineage_id=lineage)


async def _store_import(data_dir: Path, provider_id: str, upload: UploadFile) -> StoredImport:
    """Save an upload privately, bounded in size, without trusting its filename as a path."""
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in {".csv", ".rss", ".xml"}:
        raise ProblemError(
            status=422,
            title="Unsupported export file",
            detail="export files must use a .csv, .rss, or .xml extension",
            type=error_type("invalid-import-file"),
        )
    directory = data_dir / "imports" / provider_id
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{uuid.uuid4()}{suffix}"
    temporary = target.with_suffix(f"{suffix}.uploading")
    total = 0
    try:
        with open(temporary, "xb", buffering=0) as output:  # noqa: ASYNC230
            os.chmod(temporary, 0o600)
            while chunk := await upload.read(64 * 1024):
                total += len(chunk)
                if total > MAX_IMPORT_BYTES:
                    raise ProblemError(
                        status=413,
                        title="Export file is too large",
                        detail=(
                            f"export files may not exceed {MAX_IMPORT_BYTES // (1024 * 1024)} MiB"
                        ),
                        type=error_type("import-too-large"),
                    )
                await asyncio.to_thread(output.write, chunk)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()
    return StoredImport(path=target, temporary=temporary, size=total)


def _import_usage(directory: Path) -> int:
    """Return the private import bytes currently on disk, ignoring temporary uploads."""
    if not directory.is_dir():
        return 0
    total = 0
    for path in directory.rglob("*"):
        if path.is_file() and not path.name.endswith(".uploading"):
            try:
                total += path.stat().st_size
            except OSError:
                continue
    return total


async def _lock_import_quota(conn: AsyncConnection) -> None:
    """Serialize total-quota checks across PostgreSQL API processes.

    SQLite already holds its database-wide writer lock from the provider-state ``UPDATE`` in the
    admission transaction. PostgreSQL needs an explicit transaction advisory lock because imports
    for different providers update different state rows.
    """
    if conn.dialect.name == "postgresql":
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": _IMPORT_QUOTA_LOCK_KEY},
        )


# --- internals ---------------------------------------------------------------------------------


def _require_installed(provider_id: str, drop_in_dir: Path | None = None) -> ProviderInfo:
    """The provider's declaration, or a 404. Installed is a property of the tree, not the DB."""
    for info in discover_providers(drop_in_dir):
        if info.id == provider_id:
            return info
    raise ProblemError(
        status=404,
        title="No such provider",
        detail=f"{provider_id!r} is not installed",
        type=error_type("provider-not-found"),
    )


async def _provider_rows(engine: AsyncEngine) -> dict[str, Any]:
    """Database state per provider id, for providers that have any."""
    async with transaction(engine) as conn:
        result = await conn.execute(
            select(
                providers.c.id,
                providers.c.enabled,
                providers.c.status,
                providers.c.last_error,
                provider_state.c.next_run_at,
                provider_state.c.last_success_at,
                provider_state.c.consecutive_failures,
                provider_state.c.effective_interval_seconds,
                provider_state.c.requested_mode,
                provider_state.c.requested_lineage_id,
                providers.c.config,
            ).join(
                provider_state,
                provider_state.c.provider_id == providers.c.id,
                isouter=True,
            )
        )
        return {row.id: row for row in result}


async def _check_rows(engine: AsyncEngine) -> dict[str, Any]:
    """Return the newest diagnostic row per provider without mixing it into sync history."""
    async with transaction(engine) as conn:
        result = await conn.execute(
            select(
                sync_runs.c.provider_id,
                sync_runs.c.lineage_id,
                sync_runs.c.status,
                sync_runs.c.started_at,
                sync_runs.c.finished_at,
                sync_runs.c.error_class,
                sync_runs.c.error_message,
            )
            .where(sync_runs.c.mode == str(FetchMode.CHECK))
            .order_by(sync_runs.c.started_at.desc(), sync_runs.c.id.desc())
        )
        rows: dict[str, Any] = {}
        for row in result:
            rows.setdefault(row.provider_id, row)
        return rows


def _view(
    info: ProviderInfo,
    row: Any | None,
    config: Config,
    check_row: Any | None = None,
    *,
    readonly: bool = False,
) -> ProviderView:
    """Merge a provider's declaration with its database state into the contract's shape."""
    pinned = sorted(p for p in config.file_pinned if p.startswith(f"providers.{info.id}."))
    interval = int(info.default_poll_interval.total_seconds())
    stored_settings = getattr(row, "config", None) if row is not None else None
    settings = stored_settings if isinstance(stored_settings, dict) and stored_settings else None
    if settings is None:
        fallback = config.providers.get(info.id)
        settings = fallback.settings if fallback is not None else {}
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
        next_run_at=_aware(row.next_run_at),
        last_success_at=_aware(row.last_success_at),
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
    provider_row: Any | None, check_row: Any | None, *, readonly: bool = False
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
        requested_at=_aware(check_row.started_at),
        completed_at=_aware(check_row.finished_at),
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


def _aware(value: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; stored timestamps are UTC."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _now_playing_state_values(
    info: ProviderInfo,
    *,
    enabled: bool,
    now: datetime,
    fingerprint: str | None,
) -> dict[str, object]:
    """Reset transient presence atomically with a provider lifecycle write."""
    return {
        "now_playing_item": None,
        "now_playing_changed_at": None,
        "now_playing_checked_at": None,
        "now_playing_next_poll_at": now
        if enabled and Capability.NOW_PLAYING.value in info.capabilities
        else None,
        "now_playing_failures": 0,
        "now_playing_config_fingerprint": fingerprint,
    }


async def _set_enabled(request: Request, provider_id: str, *, enabled: bool) -> ProviderView:
    """Enable or disable, creating the provider's rows on first enable."""
    config: Config = request.app.state.config
    engine: AsyncEngine = request.app.state.engine
    info = _require_installed(provider_id, config.provider_dir)

    provider_config = config.providers.get(provider_id)
    now = request_now(request)

    async with transaction(engine) as conn:
        existing = (
            await conn.execute(
                select(providers.c.id, providers.c.config).where(providers.c.id == provider_id)
            )
        ).first()
        stored_settings = (
            existing.config
            if existing is not None and isinstance(existing.config, dict) and existing.config
            else provider_config.settings
            if provider_config is not None
            else {}
        )
        validation_errors = (
            validate_settings(info.config_schema, stored_settings) if enabled else []
        )
        config_error = provider_config.error if provider_config is not None else None
        misconfigured = enabled and (config_error is not None or bool(validation_errors))
        status = (
            ProviderStatus.MISCONFIGURED
            if misconfigured
            else (ProviderStatus.IDLE if enabled else ProviderStatus.DISABLED)
        )
        stored_enabled = enabled and not misconfigured
        error_message = config_error or "; ".join(validation_errors)
        if existing is None:
            await conn.execute(
                providers.insert().values(
                    id=provider_id,
                    enabled=stored_enabled,
                    status=str(status),
                    acquisition=info.acquisition,
                    schema_version=info.schema_version,
                    reviewed=info.reviewed,
                    config={},
                    last_error=(
                        {
                            "error_class": str(ErrorClass.INTERNAL),
                            "message": error_message or "provider configuration is invalid",
                            "action_required": "fix this provider's configuration and enable again",
                        }
                        if misconfigured
                        else None
                    ),
                    created_at=now,
                    updated_at=now,
                )
            )
            await conn.execute(
                provider_state.insert().values(
                    provider_id=provider_id,
                    effective_interval_seconds=int(info.default_poll_interval.total_seconds()),
                    consecutive_failures=0,
                    retry_step=0,
                    # Due immediately on first enable, so an operator who just enabled a platform
                    # sees something happen rather than waiting out an interval.
                    next_run_at=(
                        now
                        if enabled
                        and not misconfigured
                        and Capability.POLL.value in info.capabilities
                        else None
                    ),
                    **_now_playing_state_values(
                        info,
                        enabled=stored_enabled,
                        now=now,
                        fingerprint=None,
                    ),
                    kv={},
                )
            )
        else:
            values: dict[str, object] = {
                "enabled": stored_enabled,
                "status": case(
                    (
                        providers.c.status == str(ProviderStatus.SYNCING),
                        str(ProviderStatus.SYNCING),
                    ),
                    else_=str(status),
                ),
                "updated_at": now,
            }
            if enabled:
                values["last_error"] = (
                    {
                        "error_class": str(ErrorClass.INTERNAL),
                        "message": error_message or "provider configuration is invalid",
                        "action_required": "fix this provider's configuration and enable again",
                    }
                    if misconfigured
                    else None
                )
            await conn.execute(
                update(providers).where(providers.c.id == provider_id).values(values)
            )
            state_result = await conn.execute(
                update(provider_state)
                .where(provider_state.c.provider_id == provider_id)
                .values(
                    next_run_at=(
                        now
                        if enabled
                        and not misconfigured
                        and Capability.POLL.value in info.capabilities
                        else None
                    ),
                    **_now_playing_state_values(
                        info,
                        enabled=stored_enabled,
                        now=now,
                        fingerprint=None,
                    ),
                )
            )
            if state_result.rowcount != 1:
                await conn.execute(
                    provider_state.insert().values(
                        provider_id=provider_id,
                        effective_interval_seconds=int(info.default_poll_interval.total_seconds()),
                        consecutive_failures=0,
                        retry_step=0,
                        next_run_at=(
                            now
                            if enabled
                            and not misconfigured
                            and Capability.POLL.value in info.capabilities
                            else None
                        ),
                        **_now_playing_state_values(
                            info,
                            enabled=stored_enabled,
                            now=now,
                            fingerprint=None,
                        ),
                        kv={},
                    )
                )

    if misconfigured:
        raise ProblemError(
            status=422,
            title="Provider configuration is invalid",
            detail=(
                f"{provider_id} is marked misconfigured and was not enabled: "
                f"{error_message or 'unknown error'}"
            ),
            type=error_type("provider-misconfigured"),
        )

    rows = await _provider_rows(engine)
    checks = await _check_rows(engine)
    return _view(info, rows.get(provider_id), config, checks.get(provider_id))
