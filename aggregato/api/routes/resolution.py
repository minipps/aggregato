"""The operator's open identity-resolution queue."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Sequence
from typing import Any, cast

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.requests import Request

from aggregato.api.clock import now as request_now
from aggregato.api.errors import ProblemError
from aggregato.api.pagination import clamp_limit
from aggregato.api.queries import WorkAggregate, fetch_page, work_aggregates, work_rows
from aggregato.api.routes.identity import MergeLogEntry, merge_log_entry
from aggregato.api.schemas import PageResponse, image_path
from aggregato.db.engine import transaction, write_transaction
from aggregato.db.schema import (
    creator_aliases,
    creators,
    merge_log,
    provider_items,
    resolution_queue,
    work_credits,
    works,
)
from aggregato.domain.enums import ResolutionDecision, ResolutionSubject
from aggregato.ingest.identity import follow_merges, merge_successors
from aggregato.ingest.merge import json_row, merge_creators, merge_works

router = APIRouter(tags=["identity"])

#: Enough of a creator's works to tell them from a namesake.
_KNOWN_FOR = 3


class ResolutionItem(BaseModel):
    """One open question.

    ``candidates`` and ``proposed`` hold what ingestion recorded, plus what is known about each of
    them now: a ``label``, and for a work its ``media_type``, ``release_year``, ``image`` and
    ``creators``, for a creator its ``families`` and some of its ``works``.
    """

    id: int
    subject: ResolutionSubject
    provider_id: str
    payload_ref: int | None
    candidates: list[dict[str, Any]]
    proposed: dict[str, Any]
    suggestion_kind: str | None
    created_at: Any


class DecisionRequest(BaseModel):
    decision: ResolutionDecision
    target_id: uuid.UUID | None = None


@router.get("/resolution-queue", response_model=PageResponse[ResolutionItem])
async def list_resolution_queue(
    request: Request,
    subject: ResolutionSubject | None = None,
    suggestion_kind: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> PageResponse[ResolutionItem]:
    query = select(resolution_queue).where(resolution_queue.c.decided_at.is_(None))
    if subject is not None:
        query = query.where(resolution_queue.c.subject == str(subject))
    if suggestion_kind is not None:
        query = query.where(resolution_queue.c.suggestion_kind == suggestion_kind)
    async with transaction(request.app.state.engine) as conn:
        page = await fetch_page(
            conn,
            query,
            sort_col=resolution_queue.c.created_at,
            id_col=resolution_queue.c.id,
            sort="created_at",
            order="asc",
            cursor=cursor,
            limit=clamp_limit(limit),
        )
        items = await _present(conn, page.items)
    return PageResponse(items=items, next_cursor=page.next_cursor)


async def _present(conn: AsyncConnection, rows: Sequence[Any]) -> list[ResolutionItem]:
    """Build the page's questions, in the order they were asked."""
    items: dict[int, ResolutionItem] = {}
    for subject in ResolutionSubject:
        asked = [row for row in rows if row.subject == str(subject)]
        if asked:
            items.update(await _present_subject(conn, subject, asked))
    return [items[row.id] for row in rows]


async def _present_subject(
    conn: AsyncConnection, subject: ResolutionSubject, rows: Sequence[Any]
) -> dict[int, ResolutionItem]:
    """Build the questions about works, or those about creators, reading what they mention once."""
    successors = await merge_successors(conn, subject)

    def now(identity: object) -> uuid.UUID:
        return follow_merges(uuid.UUID(str(identity)), successors)

    sources = {
        row_id: now(source) for row_id, source in (await _sources(conn, subject, rows)).items()
    }
    mentioned = {now(option["id"]) for row in rows for option in row.candidates} | {
        *sources.values()
    }
    describe = _works if subject is ResolutionSubject.WORK else _creators
    known = await describe(conn, mentioned)

    items: dict[int, ResolutionItem] = {}
    for row in rows:
        source = sources.get(row.id)
        # Two candidates that were merged since are one, and one merged into the item is none.
        candidates: dict[uuid.UUID, dict[str, Any]] = {}
        for option in row.candidates:
            current = now(option["id"])
            if current in known and current != source:
                candidates.setdefault(current, {**option, **known[current]})
        items[row.id] = ResolutionItem(
            id=row.id,
            subject=subject,
            provider_id=row.provider_id,
            payload_ref=row.payload_ref,
            candidates=list(candidates.values()),
            proposed={**row.proposed, **(known.get(source, {}) if source else {})},
            suggestion_kind=row.suggestion_kind,
            created_at=row.created_at,
        )
    return items


async def _sources(
    conn: AsyncConnection, subject: ResolutionSubject, rows: Iterable[Any]
) -> dict[int, object]:
    """The identity each question was raised for, by question. One that is gone is left out."""
    if subject is ResolutionSubject.CREATOR:
        return {row.id: row.proposed["creator_id"] for row in rows if "creator_id" in row.proposed}
    refs = {row.payload_ref: row.id for row in rows if row.payload_ref is not None}
    found = await conn.execute(
        select(provider_items.c.id, provider_items.c.work_id).where(provider_items.c.id.in_(refs))
    )
    linked = {item.id: item.work_id for item in found}
    return {
        row.id: linked[row.payload_ref] for row in rows if linked.get(row.payload_ref) is not None
    }


async def _works(
    conn: AsyncConnection, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    rows = await work_rows(conn, list(ids))
    aggregates = await work_aggregates(conn, list(rows))
    return {
        work_id: {
            "id": str(work_id),
            "label": row.title,
            "media_type": row.media_type,
            "release_year": row.release_year,
            "image": image_path(row.image_url),
            "creators": [
                {"id": str(creator.id), "name": creator.name}
                for creator in aggregates.get(work_id, WorkAggregate()).creators
            ],
        }
        for work_id, row in rows.items()
    }


async def _creators(
    conn: AsyncConnection, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    names = await conn.execute(select(creators.c.id, creators.c.name).where(creators.c.id.in_(ids)))
    described: dict[uuid.UUID, dict[str, Any]] = {
        row.id: {"id": str(row.id), "label": row.name, "families": [], "works": []} for row in names
    }
    for row in await conn.execute(
        select(creator_aliases.c.creator_id, creator_aliases.c.media_family)
        .where(creator_aliases.c.creator_id.in_(ids))
        .distinct()
        .order_by(creator_aliases.c.media_family)
    ):
        described[row.creator_id]["families"].append(row.media_family)
    credited = (
        select(
            work_credits.c.creator_id,
            works.c.title,
            func.row_number()
            .over(partition_by=work_credits.c.creator_id, order_by=func.min(work_credits.c.id))
            .label("place"),
        )
        .select_from(work_credits.join(works, works.c.id == work_credits.c.work_id))
        .where(work_credits.c.creator_id.in_(ids))
        .group_by(work_credits.c.creator_id, works.c.id, works.c.title)
        .subquery()
    )
    for row in await conn.execute(
        select(credited.c.creator_id, credited.c.title)
        .where(credited.c.place <= _KNOWN_FOR)
        .order_by(credited.c.creator_id, credited.c.place)
    ):
        described[row.creator_id]["works"].append(row.title)
    return described


@router.post("/resolution-queue/{id}/decide", response_model=MergeLogEntry)
async def decide(request: Request, id: int, body: DecisionRequest) -> MergeLogEntry:
    """Apply a durable manual decision; linked provider items stay linked after resync."""
    if body.decision == ResolutionDecision.LINKED and body.target_id is None:
        raise ProblemError(409, "Conflict", "target_id is required for a linked decision.")
    if body.decision != ResolutionDecision.LINKED and body.target_id is not None:
        raise ProblemError(409, "Conflict", "target_id is only valid for a linked decision.")
    async with write_transaction(request.app.state.engine) as conn:
        item = (
            await conn.execute(select(resolution_queue).where(resolution_queue.c.id == id))
        ).first()
        if item is None:
            raise ProblemError(404, "Not Found", f"No resolution item with id {id}.")
        if item.decided_at is not None:
            raise ProblemError(409, "Conflict", "This resolution item was already decided.")
        now = request_now(request)
        queue_snapshot = {"resolution_queue": [json_row(item)]}
        try:
            # A queued candidate may have been merged away since; the decision applies to whatever
            # it became.
            successors = await merge_successors(conn, ResolutionSubject(item.subject))
            source_id = follow_merges(await _source_id(conn, item), successors)
            if body.decision == ResolutionDecision.LINKED:
                assert body.target_id is not None
                target_id = follow_merges(body.target_id, successors)
                log = (
                    await (
                        merge_works(conn, winner_id=target_id, loser_ids=[source_id], now=now)
                        if item.subject == str(ResolutionSubject.WORK)
                        else merge_creators(
                            conn, winner_id=target_id, loser_ids=[source_id], now=now
                        )
                    )
                    if target_id != source_id
                    else await _queue_decision_log(
                        conn, item.subject, source_id, queue_snapshot, now
                    )
                )
            else:
                log = await _queue_decision_log(
                    conn,
                    item.subject,
                    source_id,
                    queue_snapshot,
                    now,
                    operation="split" if body.decision == ResolutionDecision.SPLIT else "merge",
                )
        except (LookupError, ValueError) as exc:
            raise ProblemError(409, "Conflict", str(exc)) from exc
        snapshot = dict(log.snapshot)
        snapshot.update(queue_snapshot)
        await conn.execute(
            update(merge_log).where(merge_log.c.id == log.id).values(snapshot=snapshot)
        )
        await conn.execute(
            update(resolution_queue)
            .where(resolution_queue.c.id == id)
            .values(decided_at=now, decision=str(body.decision))
        )
        return await merge_log_entry(conn, log.id)


async def _source_id(conn: Any, item: Any) -> uuid.UUID:
    if item.subject == str(ResolutionSubject.CREATOR):
        value = item.proposed.get("creator_id") if isinstance(item.proposed, dict) else None
        if value is None:
            raise ValueError("resolution item has no proposed creator")
        return uuid.UUID(str(value))
    if item.payload_ref is None:
        raise ValueError("resolution item has no provider item")
    value = (
        await conn.execute(
            select(provider_items.c.work_id).where(provider_items.c.id == item.payload_ref)
        )
    ).scalar_one_or_none()
    if value is None:
        raise ValueError("resolution item has no proposed work")
    return cast(uuid.UUID, value)


async def _queue_decision_log(
    conn: Any,
    subject: str,
    source_id: uuid.UUID,
    snapshot: dict[str, Any],
    now: Any,
    *,
    operation: str = "merge",
) -> Any:
    """Record a queue-only decision, including an already-satisfied historical link."""
    return (
        await conn.execute(
            merge_log.insert()
            .values(
                subject=subject,
                operation=operation,
                winner_id=source_id,
                loser_ids=[],
                moved_credit_ids=None,
                performed_at=now,
                snapshot=snapshot,
            )
            .returning(merge_log)
        )
    ).one()
