"""Persist conservative identity ambiguities for an operator to decide."""

from __future__ import annotations

import uuid
from datetime import datetime
from itertools import batched
from typing import Any, Final

from sqlalchemy import ColumnElement, Table, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.schema import (
    creator_aliases,
    creators,
    provider_items,
    resolution_queue,
    works,
)
from aggregato.domain.enums import MediaFamily, ResolutionSubject
from aggregato.domain.models import NormalizedBatch
from aggregato.ingest.identity import follow_merges, merge_successors
from aggregato.ingest.resolve_creator import CreatorResolution
from aggregato.ingest.titles import normalize_title

_Pair = frozenset[uuid.UUID]
"""Two identities a question is about. Unordered: either side may be the one that raised it."""

#: Bound parameters per statement, comfortably under SQLite's historical limit of 999.
_IN_CHUNK: Final = 500


async def close_settled_questions(conn: AsyncConnection, *, now: datetime) -> int:
    """Close open items that no longer ask anything, and return how many were closed.

    An item asks whether its proposed identity is the same as each of its candidates. It is settled
    once every such pair has been merged, lost one side, been answered by the operator, or is
    already asked by an earlier open item. Anything else stays open however many syncs pass: a
    provider does not raise a question again for an item it has already linked, so closing an
    unanswered one would lose it.

    Settled items get ``decided_at`` but no ``decision``. Only the operator decides, and a
    suggestion closed here may be raised again.
    """
    rows = list(
        await conn.execute(
            select(resolution_queue)
            .where(
                or_(
                    resolution_queue.c.decided_at.is_(None),
                    resolution_queue.c.decision.is_not(None),
                )
            )
            .order_by(resolution_queue.c.id)
        )
    )
    still_open = [row for row in rows if row.decided_at is None]
    if not still_open:
        return 0

    item_works = {
        row.id: row.work_id
        for row in await _rows_by_id(
            conn,
            provider_items,
            {
                row.payload_ref
                for row in rows
                if row.subject == ResolutionSubject.WORK and row.payload_ref is not None
            },
            provider_items.c.id,
            provider_items.c.work_id,
        )
    }
    pairs: dict[int, set[_Pair]] = {}
    for subject, table in ((ResolutionSubject.WORK, works), (ResolutionSubject.CREATOR, creators)):
        successors = await merge_successors(conn, subject)
        asked: dict[int, tuple[uuid.UUID, set[uuid.UUID]]] = {}
        for row in rows:
            if row.subject != subject:
                continue
            source = (
                item_works.get(row.payload_ref)
                if subject is ResolutionSubject.WORK
                else _proposed_creator(row.proposed)
            )
            if source is not None:
                asked[row.id] = (
                    follow_merges(source, successors),
                    {follow_merges(item, successors) for item in _candidate_ids(row.candidates)},
                )
        mentioned = {source for source, _ in asked.values()}.union(
            *(candidates for _, candidates in asked.values())
        )
        live = {row.id for row in await _rows_by_id(conn, table, mentioned, table.c.id)}
        for row_id, (source, candidates) in asked.items():
            if source in live:
                pairs[row_id] = {
                    frozenset((source, candidate))
                    for candidate in candidates & live
                    if candidate != source
                }

    covered: set[_Pair] = set()
    for row in rows:
        if row.decided_at is not None:
            covered |= pairs.get(row.id, set())
    settled: list[int] = []
    for row in still_open:
        remaining = pairs.get(row.id, set()) - covered
        if remaining:
            covered |= remaining
        else:
            settled.append(row.id)
    for chunk in batched(settled, _IN_CHUNK, strict=False):
        await conn.execute(
            update(resolution_queue).where(resolution_queue.c.id.in_(chunk)).values(decided_at=now)
        )
    return len(settled)


async def _rows_by_id(
    conn: AsyncConnection, table: Table, ids: set[Any], *columns: ColumnElement[Any]
) -> list[Any]:
    """Select ``columns`` for the given primary keys, a bounded number of parameters at a time."""
    found: list[Any] = []
    for chunk in batched(ids, _IN_CHUNK, strict=False):
        found.extend(await conn.execute(select(*columns).where(table.c.id.in_(chunk))))
    return found


def _candidate_ids(candidates: Any) -> set[uuid.UUID]:
    return {uuid.UUID(str(item["id"])) for item in candidates or []}


def _proposed_creator(proposed: Any) -> uuid.UUID | None:
    value = proposed.get("creator_id") if isinstance(proposed, dict) else None
    return uuid.UUID(str(value)) if value is not None else None


async def queue_work_ambiguity(
    conn: AsyncConnection,
    *,
    provider_id: str,
    provider_item_id: int,
    batch: NormalizedBatch,
    candidates: tuple[uuid.UUID, ...],
    now: datetime,
) -> None:
    """Store a title/year collision, reasons, and the separate work proposed by ingestion."""
    if not candidates:
        return
    await conn.execute(
        resolution_queue.insert().values(
            subject=str(ResolutionSubject.WORK),
            provider_id=provider_id,
            payload_ref=provider_item_id,
            candidates=[
                {"id": str(candidate), "reason": "same media type, normalized title, and year"}
                for candidate in candidates
            ],
            proposed={
                "title": batch.work.title,
                "media_type": str(batch.work.media_type),
                "release_year": batch.work.release_year,
            },
            created_at=now,
            suggestion_kind="ambiguous_title_year",
        )
    )


async def queue_cross_family_creator_suggestions(
    conn: AsyncConnection,
    *,
    provider_id: str,
    provider_item_id: int | None,
    batch: NormalizedBatch,
    resolutions: list[CreatorResolution],
    family: MediaFamily,
    now: datetime,
) -> None:
    """Surface same-name creators in another family without joining them.

    A family-local lookup in :func:`resolve_creators` intentionally creates a separate creator.
    This records the potentially useful cross-family relationship for operator review, preserving
    the candidate's alias and family as the reason it was suggested.

    Each pair of creators is asked about once, whichever of the two is being ingested and whichever
    item raised it: every play of a track is a new item, so asking per item would refill the queue
    with a question that is already open, or that the operator already answered.
    """
    names = {normalize_title(credit.creator_name) for credit in batch.credits}
    if not names:
        return
    rows = await conn.execute(
        select(
            creator_aliases.c.normalized,
            creator_aliases.c.creator_id,
            creator_aliases.c.name,
            creator_aliases.c.media_family,
            creators.c.name.label("creator_name"),
        )
        .select_from(creator_aliases.join(creators))
        .where(
            creator_aliases.c.normalized.in_(names),
            creator_aliases.c.media_family != str(family),
        )
    )
    by_name: dict[str, dict[uuid.UUID, Any]] = {}
    for row in rows:
        by_name.setdefault(row.normalized, {})[row.creator_id] = row

    if not by_name:
        return
    involved = {str(creator_id) for matches in by_name.values() for creator_id in matches}
    involved.update(str(resolution.creator_id) for resolution in resolutions)
    asked: set[_Pair] = set()
    for row in await conn.execute(
        select(resolution_queue.c.proposed, resolution_queue.c.candidates).where(
            resolution_queue.c.subject == str(ResolutionSubject.CREATOR),
            resolution_queue.c.proposed["creator_id"].as_string().in_(involved),
            # Closed without a decision means the question went away, not that it was answered.
            or_(
                resolution_queue.c.decided_at.is_(None),
                resolution_queue.c.decision.is_not(None),
            ),
        )
    ):
        source = _proposed_creator(row.proposed)
        if source is not None:
            asked |= {frozenset((source, item)) for item in _candidate_ids(row.candidates)}

    for credit, resolution in zip(batch.credits, resolutions, strict=True):
        candidates = [
            row
            for creator_id, row in by_name.get(normalize_title(credit.creator_name), {}).items()
            if creator_id != resolution.creator_id
            and frozenset((creator_id, resolution.creator_id)) not in asked
        ]
        if not candidates:
            continue
        asked |= {frozenset((row.creator_id, resolution.creator_id)) for row in candidates}
        await conn.execute(
            resolution_queue.insert().values(
                subject=str(ResolutionSubject.CREATOR),
                provider_id=provider_id,
                payload_ref=provider_item_id,
                candidates=[
                    {
                        "id": str(row.creator_id),
                        "reason": "same normalized name in another media family",
                        "name": row.creator_name,
                        "media_family": row.media_family,
                    }
                    for row in candidates
                ],
                proposed={
                    "creator_id": str(resolution.creator_id),
                    "name": credit.creator_name,
                    "media_family": str(family),
                },
                created_at=now,
                suggestion_kind="cross_family_name",
            )
        )
