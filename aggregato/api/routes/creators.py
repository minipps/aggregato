"""Creator list and detail resources."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import BigInteger, ColumnElement, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.selectable import Subquery
from starlette.requests import Request

from aggregato.api.errors import ProblemError
from aggregato.api.pagination import CreatorSortKey, SortOrder, clamp_limit
from aggregato.api.queries import aggregate_filters, fetch_page, not_a_cross_provider_echo
from aggregato.api.schemas import (
    Creator,
    CreatorAlias,
    CreatorDetail,
    Credit,
    ExternalId,
    PageResponse,
    credit_from_row,
)
from aggregato.db.engine import transaction
from aggregato.db.schema import (
    creator_aliases,
    creator_external_ids,
    creators,
    entries,
    work_credits,
    works,
)
from aggregato.db.types import AnyRow
from aggregato.domain.enums import CreatorKind, MediaFamily, MediaType, Role
from aggregato.ingest.titles import normalize_title

router = APIRouter(tags=["identity"])


@router.get("/creators", response_model=PageResponse[Creator])
async def list_creators(
    request: Request,
    kind: CreatorKind | None = None,
    role: Role | None = None,
    q: str | None = None,
    media_type: Annotated[list[MediaType] | None, Query()] = None,
    media_family: Annotated[list[MediaFamily] | None, Query()] = None,
    sort: CreatorSortKey = "created_at",
    order: SortOrder | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> PageResponse[Creator]:
    """List creators with their credit and whole-work logged counts, newest first by default.

    ``q`` matches part of any name a creator is credited under, ignoring case, accents, and a
    leading article. ``role`` and ``media_type`` together ask for one credit with both. ``order``
    defaults to ascending for names and descending for the rest.
    """
    conditions: list[ColumnElement[bool]] = []
    if kind is not None:
        conditions.append(creators.c.kind == str(kind))
    if q:
        conditions.append(_name_condition(q))
    if role is not None or media_type:
        credited = select(work_credits.c.creator_id)
        if role is not None:
            credited = credited.where(work_credits.c.role == str(role))
        if media_type:
            credited = credited.join(works, works.c.id == work_credits.c.work_id).where(
                works.c.media_type.in_([str(value) for value in media_type])
            )
        conditions.append(creators.c.id.in_(credited))
    if media_family:
        conditions.append(
            creators.c.id.in_(
                select(creator_aliases.c.creator_id).where(
                    creator_aliases.c.media_family.in_([str(value) for value in media_family])
                )
            )
        )
    stmt = select(creators)
    sort_col: ColumnElement[Any] = creators.c.created_at
    if sort == "name":
        sort_col = creators.c.sort_name
    elif sort == "logged_count":
        logged = _logged_totals()
        stmt = stmt.outerjoin(logged, logged.c.creator_id == creators.c.id)
        sort_col = func.coalesce(logged.c.total, 0)
    async with transaction(request.app.state.engine) as conn:
        page = await fetch_page(
            conn,
            stmt.where(*conditions),
            sort_col=sort_col,
            id_col=creators.c.id,
            sort=sort,
            order=order or ("asc" if sort == "name" else "desc"),
            cursor=cursor,
            limit=clamp_limit(limit),
        )
        return PageResponse(items=await _creators(conn, page.items), next_cursor=page.next_cursor)


@router.get("/creators/{id}", response_model=CreatorDetail)
async def get_creator(request: Request, id: str) -> CreatorDetail:
    """Return aliases, asserted IDs, and credits grouped by their closed role vocabulary."""
    try:
        creator_id = uuid.UUID(id)
    except ValueError as exc:
        raise ProblemError(
            status=404, title="Not Found", detail=f"No creator with id {id!r}."
        ) from exc
    async with transaction(request.app.state.engine) as conn:
        row = (await conn.execute(select(creators).where(creators.c.id == creator_id))).first()
        if row is None:
            raise ProblemError(status=404, title="Not Found", detail=f"No creator with id {id!r}.")
        base = (await _creators(conn, [row]))[0]
        aliases = list(
            await conn.execute(
                select(creator_aliases).where(creator_aliases.c.creator_id == creator_id)
            )
        )
        ids = list(
            await conn.execute(
                select(creator_external_ids).where(creator_external_ids.c.creator_id == creator_id)
            )
        )
        credits = list(
            await conn.execute(
                select(
                    work_credits,
                    creators.c.name.label("creator_name"),
                    works.c.title.label("work_title"),
                )
                .select_from(work_credits.join(creators).join(works))
                .where(work_credits.c.creator_id == creator_id)
                .order_by(works.c.sort_title, work_credits.c.id)
            )
        )
    grouped: dict[str, list[Credit]] = defaultdict(list)
    for credit in credits:
        grouped[credit.role].append(credit_from_row(credit))
    return CreatorDetail(
        **base.model_dump(),
        aliases=[
            CreatorAlias(name=row.name, media_family=MediaFamily(row.media_family), kind=row.kind)
            for row in aliases
        ],
        external_ids=[
            ExternalId(
                namespace=row.namespace,
                value=row.value,
                source=row.source,
                confidence=row.confidence,
            )
            for row in ids
        ],
        credits_by_role=dict(grouped),
    )


def _name_condition(q: str) -> ColumnElement[bool]:
    """Match ``q`` against stored names in the normalized form those names are stored in."""
    key = normalize_title(q)
    if not key:
        # Only an article or punctuation: nothing is left of it in the normalized names, and an
        # empty key would match every creator.
        return func.lower(creators.c.name).contains(q.strip().lower(), autoescape=True)
    return or_(
        creators.c.sort_name.contains(key, autoescape=True),
        creators.c.id.in_(
            select(creator_aliases.c.creator_id).where(
                creator_aliases.c.normalized.contains(key, autoescape=True)
            )
        ),
    )


def _logged_totals() -> Subquery:
    """Logged events per creator over the whole archive, for sorting by them.

    The same number as ``logged_count`` in :func:`_creators`. An entry belongs to one work, so
    counting per work first and adding up each creator's works never touches an entry twice.
    """
    per_work = (
        select(entries.c.work_id, func.count().label("n"))
        .where(*_counted())
        .group_by(entries.c.work_id)
        .subquery("per_work")
    )
    credited = (
        select(work_credits.c.creator_id, work_credits.c.work_id).distinct().subquery("credited")
    )
    return (
        # PostgreSQL adds whole numbers up to a decimal, which a cursor cannot carry.
        select(credited.c.creator_id, cast(func.sum(per_work.c.n), BigInteger).label("total"))
        .join(per_work, per_work.c.work_id == credited.c.work_id)
        .group_by(credited.c.creator_id)
        .subquery("logged_totals")
    )


def _counted() -> list[ColumnElement[bool]]:
    """The entries a creator's count is made of: live, whole-work, and each event once."""
    return [
        *aggregate_filters(
            entries.c.subject_ref,
            entries.c.deleted_at,
            include_subunits=False,
            include_deleted=False,
        ),
        not_a_cross_provider_echo(),
    ]


async def _creators(conn: AsyncConnection, rows: Sequence[AnyRow]) -> list[Creator]:
    """Present a page of creators, reading the counts and families of all of them at once.

    ``logged_count`` counts each logged event once, as ``/stats/top`` does: several roles on one
    work, or several providers reporting the same credit or the same event, are still one.
    """
    ids = [row.id for row in rows]
    credit_counts = await conn.execute(
        select(work_credits.c.creator_id, func.count().label("n"))
        .where(work_credits.c.creator_id.in_(ids))
        .group_by(work_credits.c.creator_id)
    )
    credited = {row.creator_id: int(row.n) for row in credit_counts}
    logged_counts = await conn.execute(
        select(work_credits.c.creator_id, func.count(func.distinct(entries.c.id)).label("n"))
        .select_from(entries.join(work_credits, entries.c.work_id == work_credits.c.work_id))
        .where(work_credits.c.creator_id.in_(ids), *_counted())
        .group_by(work_credits.c.creator_id)
    )
    logged = {row.creator_id: int(row.n) for row in logged_counts}
    families: dict[uuid.UUID, list[MediaFamily]] = defaultdict(list)
    for row in await conn.execute(
        select(creator_aliases.c.creator_id, creator_aliases.c.media_family)
        .where(creator_aliases.c.creator_id.in_(ids))
        .distinct()
        .order_by(creator_aliases.c.media_family)
    ):
        families[row.creator_id].append(MediaFamily(row.media_family))
    return [
        Creator(
            id=row.id,
            kind=CreatorKind(row.kind),
            name=row.name,
            image=None,
            families=families.get(row.id, []),
            credit_count=credited.get(row.id, 0),
            logged_count=logged.get(row.id, 0),
        )
        for row in rows
    ]
