"""Create and change a provider's rows, and the checks every operation on one shares."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.requests import Request

from aggregato.api.errors import ProblemError, error_type
from aggregato.db.schema import provider_state, providers
from aggregato.domain.enums import Capability, ProviderStatus
from aggregato.providers.registry import ProviderInfo, find_provider


def installed_provider(request: Request, provider_id: str) -> ProviderInfo:
    """The provider's declaration, or a 404. Installed means on disk, not in the database."""
    info = find_provider(provider_id, request.app.state.config.provider_dir)
    if info is None:
        raise ProblemError(
            status=404,
            title="No such provider",
            detail=f"{provider_id!r} is not installed",
            type=error_type("provider-not-found"),
        )
    return info


async def save_provider(
    conn: AsyncConnection,
    info: ProviderInfo,
    *,
    now: datetime,
    provider: Mapping[str, Any],
    state: Mapping[str, Any],
) -> None:
    """Change the named columns of a provider's two rows, creating either row if it is missing.

    A new provider starts out disabled and unscheduled unless the given values say otherwise, so
    saving settings or running a check never starts network activity by itself.
    """
    changed = await conn.execute(
        update(providers).where(providers.c.id == info.id).values(**provider, updated_at=now)
    )
    if changed.rowcount == 0:
        new_provider = {
            "id": info.id,
            "enabled": False,
            "status": str(ProviderStatus.DISABLED),
            "acquisition": info.acquisition,
            "schema_version": info.schema_version,
            "reviewed": info.reviewed,
            "config": {},
            "created_at": now,
            "updated_at": now,
        }
        await conn.execute(providers.insert().values({**new_provider, **provider}))
    changed = await conn.execute(
        update(provider_state).where(provider_state.c.provider_id == info.id).values(**state)
    )
    if changed.rowcount == 0:
        new_state = {
            "provider_id": info.id,
            "effective_interval_seconds": int(info.default_poll_interval.total_seconds()),
            "consecutive_failures": 0,
            "retry_step": 0,
            "kv": {},
        }
        await conn.execute(provider_state.insert().values({**new_state, **state}))


def restarted_now_playing(info: ProviderInfo, *, enabled: bool, now: datetime) -> dict[str, Any]:
    """State columns that forget what is playing and, for an enabled provider, ask again."""
    asks = enabled and Capability.NOW_PLAYING.value in info.capabilities
    return {
        "now_playing_item": None,
        "now_playing_changed_at": None,
        "now_playing_checked_at": None,
        "now_playing_next_poll_at": now if asks else None,
        "now_playing_failures": 0,
        "now_playing_config_fingerprint": None,
    }


async def require_ready(
    conn: AsyncConnection, provider_id: str, *, before: str, lock: bool = False
) -> None:
    """Refuse with a 409 unless the provider is enabled, configured and not syncing.

    Args:
        conn: The open transaction.
        provider_id: The provider.
        before: What was asked for, to complete "fix the configuration before ...".
        lock: Keep the worker from claiming the provider until the transaction ends. On SQLite the
            caller's write transaction already does that.
    """
    query = select(providers.c.enabled, providers.c.status).where(providers.c.id == provider_id)
    row = (await conn.execute(query.with_for_update() if lock else query)).first()
    if row is None or not row.enabled:
        raise ProblemError(
            status=409,
            title="Provider is not enabled",
            detail=f"enable {provider_id} before {before}",
            type=error_type("provider-not-enabled"),
        )
    if row.status == str(ProviderStatus.SYNCING):
        raise ProblemError(
            status=409,
            title="A sync is already running",
            detail=f"{provider_id} is already syncing; wait for it to finish before {before}",
            type=error_type("sync-in-flight"),
        )
    if row.status == str(ProviderStatus.MISCONFIGURED):
        raise ProblemError(
            status=409,
            title="Provider configuration is invalid",
            detail=f"fix {provider_id}'s configuration before {before}",
            type=error_type("provider-misconfigured"),
        )


def missing_state(before: str) -> ProblemError:
    """The error for a provider that has lost its scheduling row."""
    return ProblemError(
        status=503,
        title="Provider state is incomplete",
        detail=f"the provider has no scheduling state; repair it before {before}",
        type=error_type("provider-state-missing"),
    )
