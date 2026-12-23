"""Recognize records that say exactly what the archive already holds.

Most of a resync is history that has not changed. Each provider item keeps a hash of the record its
facts were written from, and a record with the same hash is only marked as seen.

That is safe while the facts still are what the record produced. Whatever changes them by another
route, such as undoing a merge, must call :func:`write_again` for the items it touched.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from datetime import datetime
from hashlib import sha256
from itertools import batched
from typing import Final

from sqlalchemy import ColumnElement, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.schema import provider_items
from aggregato.domain.models import NormalizedBatch, RawRecord

_WRITER_VERSION: Final = 1
"""Raise this when the writer starts to store something else for the same record.

Every item is then written once more, the next time its source reports it.
"""

#: Bound parameters per statement, comfortably under SQLite's historical limit of 999.
_IN_CHUNK: Final = 500


def record_hash(schema_version: int, raw: RawRecord, batch: NormalizedBatch) -> str:
    """Hash everything the stored facts depend on: the payload, its normalized form, and versions.

    The order of keys does not count, because a platform may change it between two answers.
    """
    content = [_WRITER_VERSION, schema_version, raw.payload, batch.model_dump(mode="json")]
    return sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()


async def written_hashes(
    conn: AsyncConnection, provider_id: str, native_ids: Collection[str]
) -> dict[str, str]:
    """The hash each of these items was written from, without those that must be written again."""
    found: dict[str, str] = {}
    for chunk in batched(native_ids, _IN_CHUNK, strict=False):
        rows = await conn.execute(
            select(provider_items.c.native_id, provider_items.c.written_hash).where(
                provider_items.c.provider_id == provider_id,
                provider_items.c.native_id.in_(chunk),
                provider_items.c.written_hash.is_not(None),
                provider_items.c.work_id.is_not(None),
            )
        )
        found.update((row.native_id, row.written_hash) for row in rows)
    return found


async def mark_seen(
    conn: AsyncConnection, provider_id: str, native_ids: Collection[str], *, now: datetime
) -> None:
    """Record that the source still reports these items; delete inference depends on it."""
    for chunk in batched(native_ids, _IN_CHUNK, strict=False):
        await conn.execute(
            update(provider_items)
            .where(
                provider_items.c.provider_id == provider_id, provider_items.c.native_id.in_(chunk)
            )
            .values(last_seen_at=now)
        )


async def write_again(conn: AsyncConnection, *conditions: ColumnElement[bool]) -> list[str]:
    """Have the matching items written in full when next reported, even if they did not change.

    Returns their native ids.
    """
    rows = await conn.execute(
        update(provider_items)
        .where(provider_items.c.written_hash.is_not(None), *conditions)
        .values(written_hash=None)
        .returning(provider_items.c.native_id)
    )
    return list(rows.scalars())
