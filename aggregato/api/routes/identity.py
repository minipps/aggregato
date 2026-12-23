"""Manual identity correction and reversible merge-log operations."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Final, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.requests import Request

from aggregato.api.clock import now as request_now
from aggregato.api.errors import ProblemError
from aggregato.api.pagination import clamp_limit
from aggregato.api.queries import fetch_page
from aggregato.api.schemas import PageResponse
from aggregato.db.engine import transaction, write_transaction
from aggregato.db.schema import creators, merge_log, resolution_queue, works
from aggregato.db.types import AnyRow
from aggregato.domain.enums import ResolutionDecision, ResolutionSubject
from aggregato.ingest.merge import merge_creators, merge_works
from aggregato.ingest.split import split_creator
from aggregato.ingest.undo import UndoConflict, undo_operation

router = APIRouter(tags=["identity"])


class MergeRequest(BaseModel):
    loser_ids: list[uuid.UUID] = Field(min_length=1)


class SplitRequest(BaseModel):
    credit_ids: list[int] = Field(min_length=1)
    new_name: str | None = None


class MergeLogEntry(BaseModel):
    """One merge, split, or queue decision, as the history shows it."""

    id: int
    subject: ResolutionSubject
    operation: Literal["merge", "split"]
    winner_id: uuid.UUID
    loser_ids: list[str]
    #: The name of ``winner_id`` before the operation, or its current one if the operation made it.
    winner_name: str | None
    #: The names of ``loser_ids``. For a decision that moved nothing, of the candidates turned down.
    other_names: list[str]
    #: What was decided, when this came from the resolution queue and still stands.
    decision: ResolutionDecision | None
    performed_at: datetime
    undone_at: datetime | None
    undo_url: str


@router.post("/works/{id}/merge", response_model=MergeLogEntry)
async def merge_work(request: Request, id: uuid.UUID, body: MergeRequest) -> MergeLogEntry:
    try:
        async with write_transaction(request.app.state.engine) as conn:
            row = await merge_works(
                conn, winner_id=id, loser_ids=body.loser_ids, now=request_now(request)
            )
            return await merge_log_entry(conn, row.id)
    except (ValueError, LookupError) as exc:
        raise ProblemError(409, "Conflict", str(exc)) from exc


@router.post("/creators/{id}/merge", response_model=MergeLogEntry)
async def merge_creator(request: Request, id: uuid.UUID, body: MergeRequest) -> MergeLogEntry:
    try:
        async with write_transaction(request.app.state.engine) as conn:
            row = await merge_creators(
                conn, winner_id=id, loser_ids=body.loser_ids, now=request_now(request)
            )
            return await merge_log_entry(conn, row.id)
    except (ValueError, LookupError) as exc:
        raise ProblemError(409, "Conflict", str(exc)) from exc


@router.post("/creators/{id}/split", response_model=MergeLogEntry)
async def split_creator_route(request: Request, id: uuid.UUID, body: SplitRequest) -> MergeLogEntry:
    try:
        async with write_transaction(request.app.state.engine) as conn:
            row = await split_creator(
                conn,
                creator_id=id,
                credit_ids=body.credit_ids,
                new_name=body.new_name,
                now=request_now(request),
            )
            return await merge_log_entry(conn, row.id)
    except (ValueError, LookupError) as exc:
        raise ProblemError(409, "Conflict", str(exc)) from exc


@router.get("/merge-log", response_model=PageResponse[MergeLogEntry])
async def list_operations(
    request: Request,
    subject: ResolutionSubject | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> PageResponse[MergeLogEntry]:
    """List merges, splits, and queue decisions, newest first, including the undone ones."""
    query = _OPERATIONS
    if subject is not None:
        query = query.where(merge_log.c.subject == str(subject))
    async with transaction(request.app.state.engine) as conn:
        page = await fetch_page(
            conn,
            query,
            sort_col=merge_log.c.performed_at,
            id_col=merge_log.c.id,
            sort="performed_at",
            order="desc",
            cursor=cursor,
            limit=clamp_limit(limit),
        )
        return PageResponse(items=await _present(conn, page.items), next_cursor=page.next_cursor)


@router.post("/merge-log/{id}/undo")
async def undo(request: Request, id: int) -> dict[str, bool]:
    """Undo one operation, keeping everything ingested since.

    Failure modes: 404 for an unknown entry; 409, with the reason, when it was already undone or a
    later operation has to be undone first.
    """
    try:
        async with write_transaction(request.app.state.engine) as conn:
            await undo_operation(conn, id, now=request_now(request))
    except LookupError as exc:
        raise ProblemError(404, "Not Found", str(exc)) from exc
    except UndoConflict as exc:
        raise ProblemError(409, "Conflict", str(exc)) from exc
    return {"undone": True}


#: What the history shows of an operation. The rest of a snapshot can hold every raw payload of a
#: work, so it stays in the database.
_OPERATIONS: Final = select(
    *(column for column in merge_log.c if column.name != "snapshot"),
    merge_log.c.snapshot["works"].label("works"),
    merge_log.c.snapshot["creators"].label("creators"),
    merge_log.c.snapshot["resolution_queue"].label("questions"),
)


async def merge_log_entry(conn: AsyncConnection, id: int) -> MergeLogEntry:
    """Present one operation that was just recorded."""
    row = (await conn.execute(_OPERATIONS.where(merge_log.c.id == id))).one()
    return (await _present(conn, [row]))[0]


async def _present(conn: AsyncConnection, rows: Sequence[AnyRow]) -> list[MergeLogEntry]:
    """Name both sides of each operation, by the names they had when it was performed."""
    others = {row.id: _other_ids(row) for row in rows}
    names: dict[uuid.UUID, str] = {}
    for subject, table, label in (
        (ResolutionSubject.WORK, works, works.c.title),
        (ResolutionSubject.CREATOR, creators, creators.c.name),
    ):
        ids = {
            item
            for row in rows
            if row.subject == str(subject)
            for item in (row.winner_id, *others[row.id])
        }
        for found in await conn.execute(select(table.c.id, label).where(table.c.id.in_(ids))):
            names[found[0]] = found[1]
    questions = {row.id: row.questions[0]["id"] for row in rows if row.questions}
    decisions = {
        found.id: found.decision
        for found in await conn.execute(
            select(resolution_queue.c.id, resolution_queue.c.decision).where(
                resolution_queue.c.id.in_(set(questions.values()))
            )
        )
    }

    entries: list[MergeLogEntry] = []
    for row in rows:
        then = names | {
            uuid.UUID(item["id"]): item.get("title") or item["name"]
            for item in (row.works or row.creators or [])
        }
        entries.append(
            MergeLogEntry(
                id=row.id,
                subject=ResolutionSubject(row.subject),
                operation=row.operation,
                winner_id=row.winner_id,
                loser_ids=[str(item) for item in row.loser_ids],
                winner_name=then.get(row.winner_id),
                other_names=[then[item] for item in others[row.id] if item in then],
                decision=decisions.get(questions.get(row.id)),
                performed_at=row.performed_at,
                undone_at=row.undone_at,
                undo_url=f"/api/v1/merge-log/{row.id}/undo",
            )
        )
    return entries


def _other_ids(row: AnyRow) -> list[uuid.UUID]:
    """The identities retired or split from, or for a decision to do neither, the candidates."""
    if row.loser_ids or not row.questions:
        return [uuid.UUID(str(item)) for item in row.loser_ids]
    return [uuid.UUID(str(item["id"])) for item in row.questions[0]["candidates"]]
