"""Creator list and detail resources."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import ColumnElement, Row, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.requests import Request

from aggregato.api.errors import ProblemError
from aggregato.api.pagination import clamp_limit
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
)
from aggregato.domain.enums import CreatorKind, MediaFamily, Role
from aggregato.ingest.titles import normalize_title

router = APIRouter(tags=["identity"])


@router.get("/creators", response_model=PageResponse[Creator])
async def list_creators(
    request: Request,
    kind: CreatorKind | None = None,
    role: Role | None = None,
    q: str | None = None,
    media_family: Annotated[list[MediaFamily] | None, Query()] = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> PageResponse[Creator]:
    """List creators with their credit and whole-work logged counts.

    ``q`` matches part of any name a creator is credited under, ignoring case, accents, and a
    leading article.
    """
    conditions: list[ColumnElement[bool]] = []
    if kind is not None:
        conditions.append(creators.c.kind == str(kind))
    if q:
        conditions.append(_name_condition(q))
    stmt = select(creators)
    if role is not None or media_family:
        stmt = stmt.join(work_credits, work_credits.c.creator_id == creators.c.id)
        if role is not None:
            conditions.append(work_credits.c.role == str(role))
        if media_family:
            stmt = stmt.join(creator_aliases, creator_aliases.c.creator_id == creators.c.id)
            conditions.append(
                creator_aliases.c.media_family.in_([str(value) for value in media_family])
            )
        stmt = stmt.distinct()
    async with transaction(request.app.state.engine) as conn:
        page = await fetch_page(
            conn,
            stmt.where(*conditions),
            sort_col=creators.c.created_at,
            id_col=creators.c.id,
            sort="created_at",
            order="desc",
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
                select(work_credits, creators.c.name.label("creator_name"))
                .select_from(work_credits.join(creators))
                .where(work_credits.c.creator_id == creator_id)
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


async def _creators(conn: AsyncConnection, rows: Sequence[Row[Any]]) -> list[Creator]:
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
        .where(
            work_credits.c.creator_id.in_(ids),
            *aggregate_filters(
                entries.c.subject_ref,
                entries.c.deleted_at,
                include_subunits=False,
                include_deleted=False,
            ),
            not_a_cross_provider_echo(),
        )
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
