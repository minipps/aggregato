"""Accept a personal export file and queue it for the worker."""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Final

from fastapi import APIRouter, File, UploadFile
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from starlette.requests import Request

from aggregato.api.clock import now as request_now
from aggregato.api.errors import ProblemError, error_type
from aggregato.api.provider_store import installed_provider, missing_state, require_ready
from aggregato.api.routes.sync_requests import SyncQueued
from aggregato.config import Config
from aggregato.db.engine import transaction, write_transaction
from aggregato.db.schema import import_jobs, provider_state
from aggregato.domain.enums import Capability

router = APIRouter(tags=["providers"])

MAX_IMPORT_BYTES = 50 * 1024 * 1024
_IMPORT_QUOTA_LOCK_KEY: Final = 482901736
"""PostgreSQL transaction-lock key shared by every API process admitting an import."""

_BEFORE: Final = "importing an export"


@dataclass(frozen=True, slots=True)
class StoredImport:
    """A staged upload and the durable path it will receive after admission."""

    path: Path
    temporary: Path
    size: int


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
    info = installed_provider(request, id)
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

    # Refuse early, before receiving up to 50 MB for nothing. What counts is the check below.
    async with transaction(engine) as conn:
        await require_ready(conn, id, before=_BEFORE)
    stored = await _store_import(config.data_dir, id, file)
    try:
        lineage = uuid.uuid4()
        now = request_now(request)
        async with write_transaction(engine) as conn:
            await require_ready(conn, id, before=_BEFORE, lock=True)
            state = await conn.execute(
                update(provider_state)
                .where(provider_state.c.provider_id == id)
                .values(next_run_at=now)
            )
            if state.rowcount != 1:
                raise missing_state(_BEFORE)
            await _lock_import_quota(conn)
            await _require_space(
                stored.path.parent,
                config.api.import_quota_bytes,
                stored,
                title="Import storage quota exceeded",
                kind="import-quota-exceeded",
            )
            await _require_space(
                config.data_dir / "imports",
                config.api.import_total_quota_bytes,
                stored,
                title="Total import storage quota exceeded",
                kind="import-total-quota-exceeded",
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


async def _require_space(
    directory: Path, quota: int, stored: StoredImport, *, title: str, kind: str
) -> None:
    """Refuse with a 413 when this upload would take ``directory`` past ``quota`` bytes."""
    # The usage leaves the staged file out, so its size is added here.
    needed = await asyncio.to_thread(_import_usage, directory) + stored.size
    if needed > quota:
        raise ProblemError(
            status=413,
            title=title,
            detail=(
                f"imports would use {needed} bytes including this upload; "
                f"the configured quota is {quota} bytes"
            ),
            type=error_type(kind),
        )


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

    On SQLite the admission transaction is the only writer in the database. PostgreSQL needs an
    explicit advisory lock because imports for different providers update different state rows.
    """
    if conn.dialect.name == "postgresql":
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": _IMPORT_QUOTA_LOCK_KEY},
        )
