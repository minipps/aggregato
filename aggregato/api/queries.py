"""Shared query helpers for the read routes.

Three endpoints read the log, and two of their filters are defaults that must not be re-decided per
endpoint:

* ``include_subunits`` defaults **false** — a record with a non-null ``subject_ref`` is a sub-unit
  (an episode or track) and is excluded from work-level results unless requested. The default is
  decided once in :func:`aggregate_filters` so routes use the same filter.
* ``include_deleted`` defaults **false** — tombstoned rows are excluded unless requested.

Everything else here exists to keep the routes free of N+1 queries: :func:`work_aggregates` and
:func:`credits_for` take a whole page of ids and answer in one statement each.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import (
    Boolean,
    ColumnElement,
    and_,
    case,
    exists,
    false,
    func,
    nulls_last,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.api.errors import ProblemError, error_type
from aggregato.api.pagination import (
    Cursor,
    CursorKey,
    CursorValue,
    InvalidCursor,
    Page,
    SortOrder,
    decode_cursor,
    encode_cursor,
    keyset_where,
)
from aggregato.db.schema import (
    creators,
    entries,
    opinions,
    provider_items,
    providers,
    rating_scales,
    work_credits,
    works,
)
from aggregato.db.search import review_condition, work_title_condition
from aggregato.db.types import AnyRow, AnySelect
from aggregato.domain.enums import MediaFamily, MediaType, Role
from aggregato.domain.families import types_in_families
from aggregato.domain.main_roles import main_roles

_BAD_REQUEST: Final = 400

#: How many names introduce a work in a list. A compilation can credit dozens of performers.
_MAIN_CREATORS: Final = 3

# Labels the keyset machinery adds to every paged statement. Named rather than positional so a route
# can select whatever columns it likes without knowing where these land.
_CURSOR_SORT: Final = "cursor_sort"
_CURSOR_ID: Final = "cursor_id"


def aggregate_filters(
    subject_ref_col: ColumnElement[Any],
    deleted_at_col: ColumnElement[Any],
    *,
    include_subunits: bool,
    include_deleted: bool,
) -> list[ColumnElement[bool]]:
    """The two defaults every log query shares, in the one place they are decided.

    Args:
        subject_ref_col: The table's ``subject_ref`` column.
        deleted_at_col: The table's ``deleted_at`` column.
        include_subunits: When false — the default — sub-unit records are excluded.
        include_deleted: When false — the default — tombstoned rows are excluded.

    Returns:
        Conditions to AND into the query, possibly empty when the caller asked for everything.
    """
    conditions: list[ColumnElement[bool]] = []
    if not include_subunits:
        conditions.append(subject_ref_col.is_(None))
    if not include_deleted:
        conditions.append(deleted_at_col.is_(None))
    return conditions


def logged_between(start: datetime | None, end: datetime | None) -> list[ColumnElement[bool]]:
    """Restrict entries to an inclusive span of ``logged_at``.

    A bound without an offset is read as UTC. Every stored timestamp is UTC, and the alternative is
    refusing ``from=2026-01-01``.
    """
    conditions: list[ColumnElement[bool]] = []
    if start is not None:
        conditions.append(entries.c.logged_at >= _utc(start))
    if end is not None:
        conditions.append(entries.c.logged_at <= _utc(end))
    return conditions


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def not_a_cross_provider_echo(
    providers: Sequence[str] | None = None,
) -> ColumnElement[bool]:
    """Hide an entry when another provider already logged the same event.

    Moving between platforms, or syncing two that import from each other, leaves one reading with
    one entry per source: same work, kind and ``logged_at``. Both rows stay stored, because each is
    that provider's fact; reads keep one live copy as the event's representative, preferring an
    enabled provider (the one still syncing, so the one whose data stays current) and then the
    earliest written (lowest ``id``). A reread on another day is a different event and is never
    collapsed.

    It is a ``WHERE`` predicate, not a ``GROUP BY``, so keyset pagination is unaffected.

    Args:
        providers: The caller's ``provider`` filter, if any. A twin outside that set cannot stand in
            for the entry, or filtering to one provider would hide its own entries.

    Returns:
        A ``NOT EXISTS`` condition over ``entries``.
    """
    twin = entries.alias("twin")
    twin_enabled, entry_enabled = (
        _provider_enabled(column) for column in (twin.c.provider_id, entries.c.provider_id)
    )
    conditions = [
        # Known limit: whole-work entries only. subject_ref is JSON (no portable equality) and
        # subject_ref_key is only written for entries without a native id; compare the canonical
        # key once sub-unit entries from two providers need collapsing too.
        entries.c.subject_ref.is_(None),
        twin.c.subject_ref.is_(None),
        twin.c.work_id == entries.c.work_id,
        twin.c.kind == entries.c.kind,
        twin.c.logged_at == entries.c.logged_at,
        twin.c.provider_id != entries.c.provider_id,
        twin.c.deleted_at.is_(None),
        # The twin hides this entry only if it is the better representative.
        or_(
            and_(twin_enabled, ~entry_enabled),
            and_(twin_enabled == entry_enabled, twin.c.id < entries.c.id),
        ),
    ]
    if providers:
        conditions.append(twin.c.provider_id.in_(providers))
    return ~exists().where(*conditions)


def _provider_enabled(provider_id: ColumnElement[str]) -> ColumnElement[bool]:
    """Whether a provider is enabled; one with no ``providers`` row (removed) counts as disabled."""
    # correlate_except: nested inside the EXISTS, auto-correlation looks only one level up and
    # would otherwise pull ``entries`` into this subquery's FROM, comparing against every entry.
    enabled = (
        select(providers.c.enabled)
        .where(providers.c.id == provider_id)
        .correlate_except(providers)
        .scalar_subquery()
    )
    return func.coalesce(enabled, false(), type_=Boolean)


def media_type_values(
    media_type: Sequence[MediaType] | None,
    media_family: Sequence[MediaFamily] | None,
) -> list[str] | None:
    """Resolve the ``media_type`` and ``media_family`` parameters to one list of type values.

    A ``media_family`` expands to its member types so individual types stay separately
    addressable. When both parameters are provided, this returns their union.

    Returns:
        The type values to filter on, or ``None`` when neither parameter was given.
    """
    if not media_type and not media_family:
        return None
    selected: set[MediaType] = set(media_type or ())
    selected |= types_in_families(media_family or ())
    return [str(value) for value in sorted(selected)]


def credit_filter(
    work_id_col: ColumnElement[Any],
    creator: uuid.UUID | None,
    role: Role | None,
) -> ColumnElement[bool] | None:
    """Restrict to works credited to ``creator``, in ``role``, or both.

    An ``EXISTS`` rather than a join, because a work with three matching credits must still appear
    once — a join would multiply the row.

    Returns:
        The condition, or ``None`` when neither parameter was given.
    """
    if creator is None and role is None:
        return None
    conditions = [work_credits.c.work_id == work_id_col]
    if creator is not None:
        conditions.append(work_credits.c.creator_id == creator)
    if role is not None:
        conditions.append(work_credits.c.role == str(role))
    return exists(select(work_credits.c.id).where(and_(*conditions)))


def provider_filter(
    work_id_col: ColumnElement[Any], provider: Sequence[str] | None
) -> ColumnElement[bool] | None:
    """Restrict to works some listed provider has an item for.

    ``provider_items`` rather than ``entries``, so a work known only through a rating still matches
    the platform that supplied it.
    """
    if not provider:
        return None
    return exists(
        select(provider_items.c.id).where(
            and_(
                provider_items.c.work_id == work_id_col,
                provider_items.c.provider_id.in_(list(provider)),
            )
        )
    )


async def fetch_page(
    conn: AsyncConnection,
    statement: AnySelect,
    *,
    sort_col: ColumnElement[Any],
    id_col: ColumnElement[Any],
    sort: CursorKey,
    order: SortOrder,
    cursor: str | None,
    limit: int,
) -> Page[AnyRow]:
    """Run one keyset page of ``statement`` and mint the cursor for the next.

    Ordering is ``(sort_col nulls last, id_col)`` in the requested direction, matching the null
    convention :func:`~aggregato.api.pagination.keyset_where` builds against. ``limit + 1`` rows are
    read: the extra row is what distinguishes "more to come" from "exactly a full last page", so
    ``next_cursor`` is never a cursor onto nothing.

    Args:
        conn: Connection to read on.
        statement: The filtered select, without ORDER BY or LIMIT.
        sort_col: The column named by the endpoint's sort key.
        id_col: The primary key, the tiebreaker that makes the order total.
        sort: The cursor key, carried in the cursor so it cannot be replayed elsewhere.
        order: ``asc`` or ``desc``.
        cursor: The client's ``cursor`` parameter, or ``None`` for the first page.
        limit: Already-clamped page size.

    Returns:
        A :class:`~aggregato.api.pagination.Page` of raw rows.

    Raises:
        ProblemError: 400 when ``cursor`` is not a cursor this API issued. Never a silent restart
            from the beginning, which would re-serve page one forever.
    """
    direction: Callable[[ColumnElement[Any]], ColumnElement[Any]] = (
        (lambda column: column.asc()) if order == "asc" else (lambda column: column.desc())
    )
    try:
        if cursor is not None:
            statement = statement.where(
                keyset_where(sort_col, id_col, order, decode_cursor(cursor, sort))
            )
    except InvalidCursor as exc:
        raise ProblemError(
            status=_BAD_REQUEST,
            title="Bad Request",
            detail=f"{exc} Request the first page without a cursor.",
            type=error_type("invalid-cursor"),
        ) from exc

    statement = (
        statement.add_columns(sort_col.label(_CURSOR_SORT), id_col.label(_CURSOR_ID))
        .order_by(nulls_last(direction(sort_col)), direction(id_col))
        .limit(limit + 1)
    )
    rows = (await conn.execute(statement)).all()
    window = list(rows[:limit])
    next_cursor: str | None = None
    if len(rows) > limit and window:
        last = window[-1]._mapping
        next_cursor = encode_cursor(
            Cursor(sort=sort, value=_cursor_value(last[_CURSOR_SORT]), id=str(last[_CURSOR_ID]))
        )
    return Page(items=window, next_cursor=next_cursor)


def _cursor_value(value: Any) -> CursorValue:
    """Coerce a sort column's value into what the cursor codec accepts."""
    if isinstance(value, datetime):
        return value
    if value is None or isinstance(value, int | str):
        return value
    raise TypeError(f"sort column returned {type(value).__name__}, which no cursor can carry")


@dataclass(frozen=True, slots=True)
class MainCreator:
    """A creator named beside a work's title."""

    id: uuid.UUID
    name: str


@dataclass(frozen=True, slots=True)
class WorkAggregate:
    """What the ``Work`` schema carries beyond its own row, computed for a whole page at once.

    Attributes:
        entry_count: Entries against the work, under the caller's sub-unit and tombstone defaults.
        providers: Every provider that has an item for this work, sorted.
        creators: Who the work is by, in billing order; see :func:`_main_creators`.
        rating: The opinion row with the best live rating of the work itself, or ``None``.
    """

    entry_count: int = 0
    providers: list[str] = field(default_factory=list)
    creators: list[MainCreator] = field(default_factory=list)
    rating: AnyRow | None = None


async def work_aggregates(
    conn: AsyncConnection,
    work_ids: Sequence[uuid.UUID],
    *,
    include_subunits: bool = False,
    include_deleted: bool = False,
) -> dict[uuid.UUID, WorkAggregate]:
    """Counts, providers, main creators, and best rating for a page of works, one statement each.

    ``entry_count`` is a work-level aggregate, so it obeys the sub-unit default: by default an
    18-episode season counts as the entries logged against the season itself, not against episodes.

    Args:
        conn: Connection to read on.
        work_ids: The page's work ids. An empty sequence issues no query.
        include_subunits: Whether sub-unit entries count toward ``entry_count``.
        include_deleted: Whether tombstoned entries count.

    Returns:
        Aggregates by work id. Works with no entries and no items are absent; callers substitute an
        empty :class:`WorkAggregate` rather than treating the gap as an error.
    """
    ids = list(dict.fromkeys(work_ids))
    if not ids:
        return {}

    counts = await conn.execute(
        select(entries.c.work_id, func.count().label("n"))
        .where(
            entries.c.work_id.in_(ids),
            *aggregate_filters(
                entries.c.subject_ref,
                entries.c.deleted_at,
                include_subunits=include_subunits,
                include_deleted=include_deleted,
            ),
            not_a_cross_provider_echo(),
        )
        .group_by(entries.c.work_id)
    )
    by_work = {row.work_id: int(row.n) for row in counts}

    items = await conn.execute(
        select(provider_items.c.work_id, provider_items.c.provider_id)
        .where(provider_items.c.work_id.in_(ids))
        .distinct()
        .order_by(provider_items.c.provider_id)
    )
    providers: dict[uuid.UUID, list[str]] = {}
    for row in items:
        providers.setdefault(row.work_id, []).append(row.provider_id)

    named = await _main_creators(conn, ids)
    ratings: dict[uuid.UUID, AnyRow] = {}
    for row in await conn.execute(
        opinions_with_scale()
        .where(
            opinions.c.work_id.in_(ids),
            opinions.c.rating_normalized.is_not(None),
            opinions.c.subject_ref.is_(None),
            opinions.c.deleted_at.is_(None),
        )
        .order_by(opinions.c.rating_normalized.desc(), opinions.c.id)
    ):
        ratings.setdefault(row.work_id, row)

    return {
        work_id: WorkAggregate(
            entry_count=by_work.get(work_id, 0),
            providers=providers.get(work_id, []),
            creators=named.get(work_id, []),
            rating=ratings.get(work_id),
        )
        for work_id in {*by_work, *providers, *named, *ratings}
    }


async def _main_creators(
    conn: AsyncConnection, work_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[MainCreator]]:
    """Who each work is by: the creators in the best role it has credits for, first-billed first."""
    ranked = [
        (and_(works.c.media_type == str(media_type), work_credits.c.role == str(role)), rank)
        for media_type in MediaType
        for rank, role in enumerate(main_roles(media_type))
    ]
    rank = case(*ranked)
    rows = await conn.execute(
        select(work_credits.c.work_id, creators.c.id, creators.c.name, rank.label("rank"))
        .select_from(
            work_credits.join(works, works.c.id == work_credits.c.work_id).join(
                creators, creators.c.id == work_credits.c.creator_id
            )
        )
        .where(work_credits.c.work_id.in_(work_ids), rank.is_not(None))
        .order_by(work_credits.c.work_id, rank, work_credits.c.position, work_credits.c.id)
    )
    best: dict[uuid.UUID, int] = {}
    named: dict[uuid.UUID, list[MainCreator]] = {}
    for row in rows:
        makers = named.setdefault(row.work_id, [])
        creator = MainCreator(id=row.id, name=row.name)
        # Two providers crediting the same person are one name.
        if (
            row.rank == best.setdefault(row.work_id, row.rank)
            and creator not in makers
            and len(makers) < _MAIN_CREATORS
        ):
            makers.append(creator)
    return named


async def work_rows(
    conn: AsyncConnection, work_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, AnyRow]:
    """Every listed work, in one statement, keyed by id.

    This is what keeps an embedded work off the N+1 path: a page of 200 entries fetches its works
    once, not once per row.
    """
    ids = list(dict.fromkeys(work_ids))
    if not ids:
        return {}
    rows = await conn.execute(select(works).where(works.c.id.in_(ids)))
    return {row.id: row for row in rows}


async def credits_for(
    conn: AsyncConnection, work_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[AnyRow]]:
    """Credits with their creator's name, for several works in one statement.

    Ordered by ``position``, which is billing order where the platform expressed one.
    """
    ids = list(dict.fromkeys(work_ids))
    if not ids:
        return {}
    rows = await conn.execute(
        select(
            work_credits.c.id,
            work_credits.c.work_id,
            works.c.title.label("work_title"),
            work_credits.c.creator_id,
            creators.c.name.label("creator_name"),
            work_credits.c.role,
            work_credits.c.role_raw,
            work_credits.c.credited_as,
            work_credits.c.position,
            work_credits.c.source,
            work_credits.c.link_confidence,
        )
        .select_from(
            work_credits.join(creators, creators.c.id == work_credits.c.creator_id).join(
                works, works.c.id == work_credits.c.work_id
            )
        )
        .where(work_credits.c.work_id.in_(ids))
        .order_by(work_credits.c.work_id, work_credits.c.position, work_credits.c.id)
    )
    grouped: dict[uuid.UUID, list[AnyRow]] = {}
    for row in rows:
        grouped.setdefault(row.work_id, []).append(row)
    return grouped


def title_matches(dialect: str, work_id: ColumnElement[Any], term: str) -> ColumnElement[bool]:
    """Restrict rows to indexed title matches without loading work IDs into Python."""
    return work_title_condition(dialect, work_id, term)


def review_matches(dialect: str, term: str) -> ColumnElement[bool]:
    """Restrict entries to provider items with matching indexed review text."""
    return review_condition(dialect, entries.c.provider_item_id, term)


def opinions_with_scale() -> AnySelect:
    """Opinions with the top of their rating scale, without which a raw rating says little."""
    return select(opinions, rating_scales.c.max_value.label("rating_scale_max")).outerjoin(
        rating_scales, rating_scales.c.id == opinions.c.rating_scale_id
    )


async def item_opinions(
    conn: AsyncConnection, provider_item_ids: Sequence[int], *, include_deleted: bool = False
) -> dict[int, AnyRow]:
    """The opinion each listed provider item holds, by item id. An item holds at most one."""
    ids = list(dict.fromkeys(provider_item_ids))
    if not ids:
        return {}
    statement = opinions_with_scale().where(opinions.c.provider_item_id.in_(ids))
    if not include_deleted:
        statement = statement.where(opinions.c.deleted_at.is_(None))
    return {row.provider_item_id: row for row in await conn.execute(statement)}


def opinion_facts(*, include_deleted: bool) -> Any:
    """The per-provider-item rating and review facts an entry is scored and filtered by.

    An entry has no score of its own: the score belongs to an opinion. This joins the two on
    ``provider_item_id`` — the same platform record the ingest writer created both from. This
    keeps a series rating from being attributed to an episode watch.

    Returns:
        A subquery with ``provider_item_id``, ``score`` and ``reviewed`` columns.
    """
    statement = select(
        opinions.c.provider_item_id.label("provider_item_id"),
        func.max(opinions.c.rating_normalized).label("score"),
        func.max(case((opinions.c.review_text.is_not(None), 1), else_=0)).label("reviewed"),
    ).group_by(opinions.c.provider_item_id)
    if not include_deleted:
        statement = statement.where(opinions.c.deleted_at.is_(None))
    return statement.subquery("opinion_facts")
