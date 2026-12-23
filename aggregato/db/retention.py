"""Retention settings and cleanup for locally retained operational data."""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final, TypedDict, cast

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from aggregato.db.engine import transaction
from aggregato.db.schema import image_cache, import_jobs, ingest_failures, settings, sync_runs
from aggregato.db.upsert import upsert_stmt
from aggregato.domain.clock import SYSTEM_CLOCK, Clock

RAW_PAYLOAD_RETENTION_DAYS: Final = 90
SUCCESS_RUN_RETENTION_DAYS: Final = 30
FAILURE_RUN_RETENTION_DAYS: Final = 180
IMAGE_CACHE_ENABLED: Final = True


class RetentionSettings(TypedDict):
    raw_payload_retention_days: int
    success_run_retention_days: int
    failure_run_retention_days: int
    image_cache_enabled: bool


_DEFAULTS: Final[RetentionSettings] = {
    "raw_payload_retention_days": RAW_PAYLOAD_RETENTION_DAYS,
    "success_run_retention_days": SUCCESS_RUN_RETENTION_DAYS,
    "failure_run_retention_days": FAILURE_RUN_RETENTION_DAYS,
    "image_cache_enabled": IMAGE_CACHE_ENABLED,
}


async def get_settings(engine: AsyncEngine) -> RetentionSettings:
    async with transaction(engine) as conn:
        return await get_settings_on_connection(conn)


async def get_settings_on_connection(conn: AsyncConnection) -> RetentionSettings:
    result = await conn.execute(select(settings.c.key, settings.c.value))
    values = dict(_DEFAULTS)
    for row in result:
        if row.key in values:
            values[row.key] = row.value
    return RetentionSettings(
        raw_payload_retention_days=cast(int, values["raw_payload_retention_days"]),
        success_run_retention_days=cast(int, values["success_run_retention_days"]),
        failure_run_retention_days=cast(int, values["failure_run_retention_days"]),
        image_cache_enabled=bool(values["image_cache_enabled"]),
    )


async def update_settings(
    engine: AsyncEngine,
    values: dict[str, int | bool],
    *,
    now: datetime | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> RetentionSettings:
    unknown = set(values) - set(_DEFAULTS)
    if unknown:
        raise ValueError(f"unknown settings: {sorted(unknown)}")
    _validate(values)
    now = now or clock.now()
    async with transaction(engine) as conn:
        if values:
            await conn.execute(
                upsert_stmt(
                    conn,
                    settings,
                    [
                        {"key": key, "value": value, "updated_at": now}
                        for key, value in values.items()
                    ],
                    index_elements=["key"],
                    update_columns=["value", "updated_at"],
                )
            )
        return await get_settings_on_connection(conn)


def _validate(values: dict[str, int | bool]) -> None:
    for key, value in values.items():
        if key.endswith("_days") and (type(value) is not int or value < 0):
            raise ValueError(f"{key} must be a non-negative whole number of days")
        if key == "image_cache_enabled" and not isinstance(value, bool):
            raise ValueError("image_cache_enabled must be true or false")


async def cleanup(
    engine: AsyncEngine,
    data_dir: Path,
    *,
    now: datetime | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    """Remove expired operational records and disabled-cache files.

    Failed runs are retained six times longer than successful ones by default. The raw-payload
    window applies to resolved failures; provider-item payloads remain available for replay.
    """
    now = now or clock.now()
    values = await get_settings(engine)
    active_import_paths: set[Path] = set()
    async with transaction(engine) as conn:
        active_import_paths = {
            Path(str(row.path))
            for row in await conn.execute(
                select(import_jobs.c.path).where(
                    import_jobs.c.finished_at.is_(None), import_jobs.c.failed_at.is_(None)
                )
            )
        }
        await conn.execute(
            delete(sync_runs).where(
                sync_runs.c.status == "success",
                sync_runs.c.finished_at
                < now - timedelta(days=int(values["success_run_retention_days"])),
            )
        )
        await conn.execute(
            delete(sync_runs).where(
                sync_runs.c.status.in_(("failed", "partial")),
                sync_runs.c.finished_at
                < now - timedelta(days=int(values["failure_run_retention_days"])),
            )
        )
        await conn.execute(
            delete(ingest_failures).where(
                ingest_failures.c.created_at
                < now - timedelta(days=int(values["raw_payload_retention_days"])),
                ingest_failures.c.resolved_at.is_not(None),
            )
        )
        if not values["image_cache_enabled"]:
            # The rows stay: they say where each image comes from, and an unchanged record would
            # not register its image again.
            await conn.execute(
                update(image_cache)
                .where(
                    or_(
                        image_cache.c.bytes_sha256.is_not(None),
                        image_cache.c.failed_at.is_not(None),
                    )
                )
                .values(
                    bytes_sha256=None,
                    content_type=None,
                    size_bytes=None,
                    fetched_at=None,
                    failed_at=None,
                    failure_count=0,
                )
            )
    if not values["image_cache_enabled"]:
        for image_root in (data_dir / "images", data_dir / "thumbnails"):
            if not image_root.exists():
                continue
            for path in sorted(image_root.rglob("*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
    _cleanup_import_files(data_dir / "imports", active_import_paths, now=now)


def _cleanup_import_files(import_root: Path, active_paths: set[Path], *, now: datetime) -> None:
    """Remove orphaned completed uploads while preserving every queued/leased job."""
    if not import_root.is_dir():
        return
    active_paths = {path.resolve() for path in active_paths}
    stale_uploading_before = now.timestamp() - 24 * 60 * 60
    for path in sorted(import_root.rglob("*"), reverse=True):
        if path.is_file():
            resolved = path.resolve()
            if resolved in active_paths:
                continue
            if path.name.endswith(".uploading"):
                try:
                    if path.stat().st_mtime >= stale_uploading_before:
                        continue
                except OSError:
                    continue
            try:
                path.unlink()
            except OSError:
                continue
        elif path.is_dir():
            with suppress(OSError):
                path.rmdir()
