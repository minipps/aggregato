"""Undo a merge, a split, or a queue decision, keeping whatever was ingested since.

Restoring the rows recorded before the operation would erase every sync, deletion, and rating that
came after it. Undo separates the identities again instead. Rows that belonged to a retired identity
go back to it with the values they have now; rows added since go to the identity they fit, or stay
where they are when that cannot be told.

It is refused only when the identity the operation produced has itself been merged away or merged
into, because then a later operation has to be undone first.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from typing import Any, Final

from sqlalchemy import Table, delete, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.schema import (
    creator_aliases,
    creator_external_ids,
    creators,
    entries,
    external_ids,
    merge_log,
    opinions,
    provider_items,
    resolution_queue,
    work_credits,
    works,
)
from aggregato.db.search import rebuild_work_document
from aggregato.db.types import AnyRow
from aggregato.db.upsert import upsert_stmt
from aggregato.domain.enums import Confidence, MediaType, ResolutionSubject
from aggregato.domain.families import family_of
from aggregato.ingest.identity import follow_merges, merge_successors
from aggregato.ingest.merge import ensure_acyclic_parents
from aggregato.ingest.resolve_queue import close_settled_questions
from aggregato.ingest.titles import normalize_title
from aggregato.ingest.unchanged import write_again
from aggregato.ingest.writer import OPTIONAL_WORK_FIELDS

#: Bound parameters per statement, comfortably under SQLite's historical limit of 999.
_IN_CHUNK: Final = 500


class UndoConflict(ValueError):
    """The operation cannot be undone now. The message says why, for the operator to read."""


@dataclass(frozen=True, slots=True)
class _Merge:
    """A merge being undone."""

    winner: uuid.UUID
    losers: list[uuid.UUID]
    #: The rows of each table before the merge, by table name.
    before: Mapping[str, list[dict[str, Any]]]
    #: The same for every later merge into the same winner that is still in force.
    later: Sequence[Mapping[str, list[dict[str, Any]]]]


@dataclass(frozen=True, slots=True)
class _Owned:
    """A table whose rows belong to a merged identity."""

    table: Table
    #: The column naming that identity.
    owner: str
    #: Columns an identity may hold only once, so that a merge drops the loser's duplicate, and the
    #: constraint enforcing it. Empty where the merge never drops a row.
    key: tuple[str, ...] = ()
    constraint: str = ""


_WORK_ITEMS = _Owned(provider_items, "work_id")
_WORK_IDS = _Owned(external_ids, "work_id")
_WORK_CREDITS = _Owned(
    work_credits,
    "work_id",
    ("creator_id", "role", "source"),
    "uq_work_credits_work_creator_role_source",
)
_CREATOR_ALIASES = _Owned(
    creator_aliases,
    "creator_id",
    ("normalized", "media_family"),
    "uq_creator_aliases_creator_normalized",
)
_CREATOR_IDS = _Owned(creator_external_ids, "creator_id")
_CREATOR_CREDITS = _Owned(
    work_credits,
    "creator_id",
    ("work_id", "role", "source"),
    "uq_work_credits_work_creator_role_source",
)


async def undo_operation(conn: AsyncConnection, log_id: int, *, now: datetime) -> None:
    """Undo one merge-log entry inside the caller's transaction.

    Raises:
        LookupError: No entry has this id.
        UndoConflict: The entry was already undone, or a later operation must be undone first. The
            caller must roll back.
    """
    log = (
        await conn.execute(select(merge_log).where(merge_log.c.id == log_id).with_for_update())
    ).first()
    if log is None:
        raise LookupError(f"No merge-log entry with id {log_id}.")
    if log.undone_at is not None:
        raise UndoConflict("This operation has already been undone.")
    # First, so that following merges below no longer goes through this one.
    await conn.execute(update(merge_log).where(merge_log.c.id == log_id).values(undone_at=now))

    # A decision to keep two identities apart is logged too, but it moved nothing.
    if log.loser_ids:
        table = works if log.subject == str(ResolutionSubject.WORK) else creators
        await _require_present(conn, log, table)
        if log.operation == "split":
            await _undo_split(conn, log)
        elif table is works:
            await _undo_work_merge(conn, await _merge(conn, log), now=now)
        else:
            await _undo_creator_merge(conn, await _merge(conn, log))

    await _reopen_questions(conn, log, now=now)


async def _reopen_questions(conn: AsyncConnection, log: AnyRow, *, now: datetime) -> None:
    """Ask again what the operation answered, and what a sync closed because of it."""
    for question in log.snapshot.get("resolution_queue", []):
        await conn.execute(
            update(resolution_queue)
            .where(resolution_queue.c.id == question["id"])
            .values(decided_at=None, decision=None)
        )
    if log.operation == "merge" and log.loser_ids:
        await conn.execute(
            update(resolution_queue)
            .where(
                resolution_queue.c.subject == log.subject,
                resolution_queue.c.decision.is_(None),
                resolution_queue.c.decided_at >= log.performed_at,
            )
            .values(decided_at=None)
        )
        # Some of those were settled for another reason, which still holds.
        await close_settled_questions(conn, now=now)


async def _require_present(conn: AsyncConnection, log: AnyRow, table: Table) -> None:
    """Lock the identity the operation produced, refusing when a later merge retired it."""
    row = await conn.execute(
        select(table.c.id).where(table.c.id == log.winner_id).with_for_update()
    )
    if row.first() is None:
        raise UndoConflict(
            f"The {log.subject} this produced has since been merged into another one. "
            "Undo that merge first."
        )


async def _later_merges(conn: AsyncConnection, log: AnyRow) -> list[dict[str, Any]]:
    """Snapshots of the merges into the same identity that came after ``log`` and still stand."""
    rows = await conn.execute(
        select(merge_log.c.loser_ids, merge_log.c.snapshot)
        .where(
            merge_log.c.subject == log.subject,
            merge_log.c.operation == "merge",
            merge_log.c.winner_id == log.winner_id,
            merge_log.c.undone_at.is_(None),
            merge_log.c.id > log.id,
        )
        .order_by(merge_log.c.id)
    )
    return [row.snapshot for row in rows if row.loser_ids]


async def _merge(conn: AsyncConnection, log: AnyRow) -> _Merge:
    return _Merge(
        winner=log.winner_id,
        losers=[uuid.UUID(str(item)) for item in log.loser_ids],
        before=log.snapshot,
        later=await _later_merges(conn, log),
    )


# --- Works --------------------------------------------------------------------------------------


async def _undo_work_merge(conn: AsyncConnection, merge: _Merge, *, now: datetime) -> None:
    before = {uuid.UUID(work["id"]): work for work in merge.before["works"]}
    for loser in merge.losers:
        await conn.execute(
            works.insert().values(
                **{
                    **_decoded(works, before[loser]),
                    "parent_work_id": None,
                    "canonical_item_id": _canonical_item(merge, before[loser]),
                }
            )
        )
    await _restore_parents(conn, merge)

    await _separate(conn, merge, _WORK_ITEMS, _item_side(merge))
    for table in (entries, opinions):
        for loser in merge.losers:
            await conn.execute(
                update(table)
                .where(
                    table.c.work_id == merge.winner,
                    table.c.provider_item_id.in_(
                        select(provider_items.c.id).where(provider_items.c.work_id == loser)
                    ),
                )
                .values(work_id=loser)
            )

    # An identifier or credit does not say which item stated it, only which provider did.
    by_provider: dict[Hashable, set[uuid.UUID]] = defaultdict(set)
    for row in await conn.execute(
        select(provider_items.c.provider_id, provider_items.c.work_id)
        .where(provider_items.c.work_id.in_([merge.winner, *merge.losers]))
        .distinct()
    ):
        by_provider[row.provider_id].add(row.work_id)
    for owned in (_WORK_IDS, _WORK_CREDITS):
        await _separate(conn, merge, owned, lambda row: _only(by_provider[row.source]))

    await _blank_borrowed_fields(conn, merge, before, now=now)
    for work_id in (merge.winner, *merge.losers):
        await rebuild_work_document(conn, work_id)
    await write_again(conn, provider_items.c.work_id.in_([merge.winner, *merge.losers]))


def _canonical_item(merge: _Merge, work: Mapping[str, Any]) -> int | None:
    """The item that owned a retired work's fields; its first item where that was not recorded."""
    if "canonical_item_id" in work:
        return work["canonical_item_id"]
    items = [item for item in merge.before["provider_items"] if item["work_id"] == work["id"]]
    first = min(items, key=lambda item: (item["first_seen_at"], item["id"]), default=None)
    return first["id"] if first else None


def _item_side(merge: _Merge) -> Callable[[AnyRow], uuid.UUID | None]:
    """Place an item added since the merge with the work whose other items it is named like.

    Every play of a track is a new item, so this is the usual case and not a corner. The same
    provider's exact wording is the best evidence; any provider's normalized title comes second.
    """
    exact: dict[Hashable, set[uuid.UUID]] = defaultdict(set)
    similar: dict[Hashable, set[uuid.UUID]] = defaultdict(set)
    for item in merge.before["provider_items"]:
        work_id = uuid.UUID(item["work_id"])
        exact[item["provider_id"], item["title_as_given"]].add(work_id)
        similar[normalize_title(item["title_as_given"])].add(work_id)
    for work in merge.before["works"]:
        similar[normalize_title(work["title"])].add(uuid.UUID(work["id"]))
    return lambda row: (
        _only(exact[row.provider_id, row.title_as_given])
        or _only(similar[normalize_title(row.title_as_given)])
    )


async def _restore_parents(conn: AsyncConnection, merge: _Merge) -> None:
    """Give the retired works their parents and children back, where those still exist."""
    successors = await merge_successors(conn, ResolutionSubject.WORK)
    for work in merge.before["works"]:
        if uuid.UUID(work["id"]) in merge.losers and work["parent_work_id"] is not None:
            parent = await _survivor(conn, works, [uuid.UUID(work["parent_work_id"])], successors)
            await conn.execute(
                update(works)
                .where(works.c.id == uuid.UUID(work["id"]))
                .values(parent_work_id=parent)
            )
    for child in merge.before["parent_works"]:
        if uuid.UUID(child["parent_work_id"]) in merge.losers:
            await conn.execute(
                update(works)
                .where(works.c.id == uuid.UUID(child["id"]), works.c.parent_work_id == merge.winner)
                .values(parent_work_id=uuid.UUID(child["parent_work_id"]))
            )
    for loser in merge.losers:
        try:
            await ensure_acyclic_parents(conn, loser)
        except ValueError as exc:
            raise UndoConflict(
                "A later merge changed how these works are nested. Undo that merge first."
            ) from exc


async def _blank_borrowed_fields(
    conn: AsyncConnection,
    merge: _Merge,
    before: Mapping[uuid.UUID, Mapping[str, Any]],
    *,
    now: datetime,
) -> None:
    """Empty the winner's fields that were blank until a retired work's item filled them."""
    row = (await conn.execute(select(works).where(works.c.id == merge.winner))).one()
    borrowed = {
        name: before[merge.winner].get(name)
        for name in OPTIONAL_WORK_FIELDS
        if before[merge.winner].get(name) in (None, {})
        and getattr(row, name) not in (None, {})
        and any(getattr(row, name) == before[loser].get(name) for loser in merge.losers)
    }
    if borrowed:
        await conn.execute(
            update(works).where(works.c.id == merge.winner).values(**borrowed, updated_at=now)
        )


# --- Creators -----------------------------------------------------------------------------------


async def _undo_creator_merge(conn: AsyncConnection, merge: _Merge) -> None:
    for creator in merge.before["creators"]:
        if uuid.UUID(creator["id"]) in merge.losers:
            await conn.execute(creators.insert().values(**_decoded(creators, creator)))

    by_family: dict[Hashable, set[uuid.UUID]] = defaultdict(set)
    for alias in merge.before["creator_aliases"]:
        by_family[alias["media_family"]].add(uuid.UUID(alias["creator_id"]))
    by_source: dict[Hashable, set[uuid.UUID]] = defaultdict(set)
    for credit in merge.before["work_credits"]:
        by_source[credit["source"]].add(uuid.UUID(credit["creator_id"]))
    # A name is only trusted within its media family, so that is what a new credit was matched on.
    family_of_credit = {
        row.id: str(family_of(MediaType(row.media_type)))
        for row in await conn.execute(
            select(work_credits.c.id, works.c.media_type)
            .select_from(work_credits.join(works, works.c.id == work_credits.c.work_id))
            .where(work_credits.c.creator_id == merge.winner)
        )
    }
    await _separate(conn, merge, _CREATOR_ALIASES, lambda row: _only(by_family[row.media_family]))
    await _separate(conn, merge, _CREATOR_IDS, lambda row: _only(by_source[row.source]))
    await _separate(
        conn, merge, _CREATOR_CREDITS, lambda row: _only(by_family[family_of_credit[row.id]])
    )

    # A credit split off the merged creator since then stays split off, but the creator its source
    # will keep naming is the one that is back.
    for loser in merge.losers:
        moved = [
            credit["id"]
            for credit in merge.before["work_credits"]
            if uuid.UUID(credit["creator_id"]) == loser
        ]
        for chunk in batched(moved, _IN_CHUNK, strict=False):
            await conn.execute(
                update(work_credits)
                .where(
                    work_credits.c.id.in_(chunk),
                    work_credits.c.creator_id != loser,
                    work_credits.c.manual_from_creator_id == merge.winner,
                )
                .values(manual_from_creator_id=loser)
            )
    credited = select(work_credits.c.work_id).where(
        work_credits.c.creator_id.in_([merge.winner, *merge.losers])
    )
    await write_again(conn, provider_items.c.work_id.in_(credited))


async def _undo_split(conn: AsyncConnection, log: AnyRow) -> None:
    """Return every credit of the creator a split made, then remove that creator."""
    if await _later_merges(conn, log):
        raise UndoConflict(
            "Another creator has since been merged into the one this split made. "
            "Undo that merge first."
        )
    origin = uuid.UUID(str(log.loser_ids[0]))
    before = {credit["id"]: credit for credit in log.snapshot["work_credits"]}
    successors = await merge_successors(conn, ResolutionSubject.CREATOR)
    split_off = work_credits.c.creator_id == log.winner_id
    await write_again(
        conn, provider_items.c.work_id.in_(select(work_credits.c.work_id).where(split_off))
    )
    credits = await conn.execute(select(work_credits).where(split_off))
    for credit in credits.all():
        earlier = before.get(credit.id, {})
        # Set when the credit had already been split off once before this split.
        first_origin = _uuid(earlier.get("manual_from_creator_id"))
        stated = _uuid(credit.manual_from_creator_id)
        candidates = [origin, stated] if first_origin is not None else [stated, origin]
        target = await _survivor(
            conn, creators, [item for item in candidates if item is not None], successors
        )
        if target is None:
            raise UndoConflict("The creator these credits were split from no longer exists.")
        still_split = first_origin is not None and follow_merges(first_origin, successors) != target
        taken = await conn.execute(
            select(work_credits.c.id).where(
                work_credits.c.work_id == credit.work_id,
                work_credits.c.creator_id == target,
                work_credits.c.role == credit.role,
                work_credits.c.source == credit.source,
            )
        )
        if taken.first() is not None:
            await conn.execute(delete(work_credits).where(work_credits.c.id == credit.id))
            continue
        await conn.execute(
            update(work_credits)
            .where(work_credits.c.id == credit.id)
            .values(
                creator_id=target,
                manual_from_creator_id=first_origin if still_split else None,
                link_confidence=(
                    str(Confidence.MANUAL)
                    if still_split
                    else earlier.get("link_confidence", str(Confidence.MATCHED))
                ),
            )
        )
    await conn.execute(delete(creators).where(creators.c.id == log.winner_id))


# --- Shared -------------------------------------------------------------------------------------


async def _separate(
    conn: AsyncConnection,
    merge: _Merge,
    owned: _Owned,
    place: Callable[[AnyRow], uuid.UUID | None],
) -> None:
    """Divide the winner's rows of one table between it and the identities coming back.

    A row present before the merge returns to its owner. One a later merge brought in stays.
    ``place`` decides about any other; ``None`` leaves it with the winner. Rows that merges dropped
    as duplicates are written back, unless the same fact has been recorded again.
    """
    name, owner = owned.table.name, owned.table.c[owned.owner]
    dropped = _dropped(merge.before[name], owned, merge.winner, merge.losers)
    dropped_ids = {row["id"] for row in dropped}
    # A dropped row's id may since have been reused for an unrelated new row.
    known = {
        row["id"]: uuid.UUID(row[owned.owner])
        for row in merge.before[name]
        if row["id"] not in dropped_ids
    }
    for snapshot in merge.later:
        for row in snapshot[name]:
            if uuid.UUID(row[owned.owner]) != merge.winner:
                known.setdefault(row["id"], merge.winner)

    moves: dict[uuid.UUID, list[int]] = defaultdict(list)
    for row in await conn.execute(select(owned.table).where(owner == merge.winner)):
        moves[known.get(row.id) or place(row) or merge.winner].append(row.id)
    for loser in merge.losers:
        for chunk in batched(moves[loser], _IN_CHUNK, strict=False):
            await conn.execute(
                update(owned.table).where(owned.table.c.id.in_(chunk)).values({owned.owner: loser})
            )

    if not owned.key:
        return
    await _write_back(conn, owned, dropped)
    # A later merge may have dropped its row as a duplicate of one that has just left.
    for snapshot in merge.later:
        later_ids = _identities(snapshot, owned)
        await _write_back(
            conn,
            owned,
            [
                {**row, owned.owner: str(merge.winner)}
                for row in _dropped(
                    snapshot[name],
                    owned,
                    merge.winner,
                    [item for item in later_ids if item != merge.winner],
                )
            ],
        )


def _identities(snapshot: Mapping[str, list[dict[str, Any]]], owned: _Owned) -> list[uuid.UUID]:
    table = works if owned.owner == "work_id" else creators
    return [uuid.UUID(row["id"]) for row in snapshot[table.name]]


def _dropped(
    rows: Iterable[dict[str, Any]],
    owned: _Owned,
    winner: uuid.UUID,
    losers: Iterable[uuid.UUID],
) -> list[dict[str, Any]]:
    """The losers' rows a merge removed because the winner already held the same key."""
    if not owned.key:
        return []
    by_owner: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_owner[uuid.UUID(row[owned.owner])].append(row)
    held = {tuple(row[column] for column in owned.key) for row in by_owner[winner]}
    dropped: list[dict[str, Any]] = []
    for loser in losers:
        for row in by_owner[loser]:
            key = tuple(row[column] for column in owned.key)
            if key in held:
                dropped.append(row)
            held.add(key)
    return dropped


async def _write_back(
    conn: AsyncConnection, owned: _Owned, rows: Iterable[Mapping[str, Any]]
) -> None:
    """Insert recorded rows again, skipping one already there or whose other side is gone.

    The other side is the creator of a work's credit, or the work of a creator's.
    """
    rows = list(rows)
    other = next((name for name in owned.key if name in ("work_id", "creator_id")), None)
    table, subject = (
        (works, ResolutionSubject.WORK)
        if other == "work_id"
        else (creators, ResolutionSubject.CREATOR)
    )
    successors = await merge_successors(conn, subject) if rows and other else {}
    for row in rows:
        values = _decoded(owned.table, row)
        if other is not None:
            values[other] = await _survivor(conn, table, [values[other]], successors)
            if values[other] is None:
                continue
        reused = await conn.execute(
            select(owned.table.c.id).where(owned.table.c.id == values["id"])
        )
        if reused.first() is not None:
            del values["id"]
        await conn.execute(upsert_stmt(conn, owned.table, [values], constraint=owned.constraint))


async def _survivor(
    conn: AsyncConnection,
    table: Table,
    candidates: Iterable[uuid.UUID],
    successors: Mapping[uuid.UUID, uuid.UUID],
) -> uuid.UUID | None:
    """The first candidate that still exists, under the id later merges gave it."""
    for candidate in candidates:
        current = follow_merges(candidate, successors)
        found = await conn.execute(select(table.c.id).where(table.c.id == current))
        if found.first() is not None:
            return current
    return None


def _only(sides: set[uuid.UUID]) -> uuid.UUID | None:
    """The one side there is evidence for, or ``None`` when there is none or several."""
    return next(iter(sides)) if len(sides) == 1 else None


def _uuid(value: Any) -> uuid.UUID | None:
    return None if value is None else uuid.UUID(str(value))


def _decoded(table: Table, row: Mapping[str, Any]) -> dict[str, Any]:
    """Turn a JSON snapshot row back into values for ``table``.

    Columns added since the snapshot was taken are left to their defaults.
    """
    values: dict[str, Any] = {}
    for column in table.columns:
        if column.name not in row:
            continue
        value = row[column.name]
        kind = column.type.python_type
        if isinstance(value, str) and kind is uuid.UUID:
            value = uuid.UUID(value)
        elif isinstance(value, str) and kind is datetime:
            value = datetime.fromisoformat(value)
            # Snapshots taken on SQLite used to leave the offset out. They were UTC all the same.
            value = value.replace(tzinfo=UTC) if value.tzinfo is None else value
        values[column.name] = value
    return values
