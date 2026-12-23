"""Provider discovery, enablement and settings.

Discovery reads static manifests. The API never imports provider code or contacts a platform, and
fetching starts only after an operator enables a provider.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy import select
from starlette.requests import Request

from aggregato.api.clock import now as request_now
from aggregato.api.deps import AuthContext, require_auth
from aggregato.api.errors import ProblemError, error_type
from aggregato.api.provider_store import (
    installed_provider,
    restarted_now_playing,
    save_provider,
)
from aggregato.api.provider_view import ProviderView, provider_views
from aggregato.config import Config
from aggregato.db.engine import write_transaction
from aggregato.db.schema import provider_state, providers
from aggregato.domain.enums import Capability, ErrorClass, ProviderStatus
from aggregato.providers.registry import ProviderInfo, discover_providers
from aggregato.providers.settings import validate_settings

router = APIRouter(tags=["providers"])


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
    installed = sorted(discover_providers(config.provider_dir), key=lambda info: info.id)
    return await provider_views(
        request.app.state.engine,
        config,
        [info for info in installed if info.api_visible],
        readonly=auth.readonly,
    )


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
    return deepcopy(installed_provider(request, id).config_schema)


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
    file or it is busy; 422 when the result does not satisfy the provider's own configuration model.
    """
    config: Config = request.app.state.config
    info = installed_provider(request, id)
    if any(path.startswith(f"providers.{id}.") for path in config.file_pinned):
        raise ProblemError(
            status=409,
            title="Provider configuration is file-pinned",
            detail=f"{id} is configured by the mounted YAML file and cannot be changed on the web.",
            type=error_type("provider-config-file-pinned"),
        )

    now = request_now(request)
    async with write_transaction(request.app.state.engine) as conn:
        row = (
            await conn.execute(
                select(
                    providers.c.enabled,
                    providers.c.status,
                    providers.c.config,
                    provider_state.c.next_run_at,
                )
                .select_from(providers.outerjoin(provider_state))
                .where(providers.c.id == id)
                .with_for_update(of=providers)
            )
        ).first()
        settings = build(row.config if row is not None and isinstance(row.config, dict) else {})
        errors = validate_settings(info.config_schema, settings)
        if errors:
            raise ProblemError(
                status=422,
                title="Provider configuration is invalid",
                detail="; ".join(errors),
                type=error_type("provider-config-invalid"),
            )
        if row is not None and row.status == str(ProviderStatus.SYNCING):
            raise ProblemError(
                status=409,
                title="Provider operation is in flight",
                detail=f"wait for {id}'s current operation to finish before changing its settings",
                type=error_type("provider-operation-in-flight"),
            )
        enabled = row is not None and bool(row.enabled)
        state = restarted_now_playing(info, enabled=enabled, now=now)
        if (
            row is not None
            and enabled
            and row.status == str(ProviderStatus.DEGRADED)
            and row.next_run_at is None
        ):
            state["next_run_at"] = now
        await save_provider(conn, info, now=now, provider={"config": settings}, state=state)
    return await _shown(request, info)


async def _set_enabled(request: Request, provider_id: str, *, enabled: bool) -> ProviderView:
    """Enable or disable, creating the provider's rows on first enable."""
    config: Config = request.app.state.config
    info = installed_provider(request, provider_id)
    now = request_now(request)

    async with write_transaction(request.app.state.engine) as conn:
        row = (
            await conn.execute(
                select(providers.c.status, providers.c.config)
                .where(providers.c.id == provider_id)
                .with_for_update()
            )
        ).first()
        changes: dict[str, Any] = {}
        status = ProviderStatus.DISABLED
        if enabled:
            error = _configuration_error(config, info, None if row is None else row.config)
            enabled = error is None
            status = ProviderStatus.IDLE if enabled else ProviderStatus.MISCONFIGURED
            changes["last_error"] = error and {
                "error_class": str(ErrorClass.INTERNAL),
                "message": error,
                "action_required": "fix this provider's configuration and enable again",
            }
        if row is not None and row.status == str(ProviderStatus.SYNCING):
            # The run in progress sets the status when it ends.
            status = ProviderStatus.SYNCING
        polls = enabled and Capability.POLL.value in info.capabilities
        await save_provider(
            conn,
            info,
            now=now,
            provider={**changes, "enabled": enabled, "status": str(status)},
            state={
                # Due at once, so an operator who just enabled a platform sees something happen.
                "next_run_at": now if polls else None,
                **restarted_now_playing(info, enabled=enabled, now=now),
            },
        )
    return await _shown(request, info)


def _configuration_error(config: Config, info: ProviderInfo, saved: object) -> str | None:
    """What is wrong with the settings the provider would run with, if anything."""
    configured = config.providers.get(info.id)
    if configured is not None and configured.error is not None:
        return configured.error or "provider configuration is invalid"
    errors = validate_settings(info.config_schema, config.settings_in_force(info.id, saved))
    return "; ".join(errors) or None


async def _shown(request: Request, info: ProviderInfo) -> ProviderView:
    state = request.app.state
    [view] = await provider_views(state.engine, state.config, [info])
    return view
