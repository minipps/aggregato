"""Follow work and creator ids through the operator merges that retired them."""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.schema import merge_log
from aggregato.domain.enums import ResolutionSubject


async def merge_successors(
    conn: AsyncConnection, subject: ResolutionSubject
) -> dict[uuid.UUID, uuid.UUID]:
    """Map each identity retired by a merge still in force to the one that replaced it.

    An undone merge is left out: the identity it retired is live again.
    """
    rows = await conn.execute(
        select(merge_log.c.winner_id, merge_log.c.loser_ids).where(
            merge_log.c.subject == str(subject),
            merge_log.c.operation == "merge",
            merge_log.c.undone_at.is_(None),
        )
    )
    return {
        uuid.UUID(str(loser_id)): row.winner_id for row in rows for loser_id in row.loser_ids or []
    }


def follow_merges(identity_id: uuid.UUID, successors: Mapping[uuid.UUID, uuid.UUID]) -> uuid.UUID:
    """Return the identity that ``identity_id`` is known by now, failing closed on a cycle."""
    seen: set[uuid.UUID] = set()
    while identity_id in successors and identity_id not in seen:
        seen.add(identity_id)
        identity_id = successors[identity_id]
    return identity_id
