"""Archive statistics.

The statistics surface deliberately consumes the same :func:`aggregate_filters` helper as every
other aggregate.  That keeps an episode or track from quietly becoming a whole-work count simply
because a new route chose the default again.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import ColumnElement, Integer, cast, func, select
from sqlalchemy.sql.sqltypes import String
from starlette.requests import Request

from aggregato.api.queries import aggregate_filters, logged_between, not_a_cross_provider_echo
from aggregato.api.schemas import image_path
from aggregato.db.engine import transaction
from aggregato.db.schema import creators, entries, work_credits, works
from aggregato.domain.enums import MediaType, Role

router = APIRouter(tags=["log"])

Period = Literal["all", "year", "month", "week", "day"]
TopGroup = Literal["work", "creator"]


class PeriodCount(BaseModel):
    """A labelled time bucket in the requested calendar granularity."""

    period: str
    count: int


class StatsSummary(BaseModel):
    """Counts from active archive entries, grouped for the Stats view."""

    period: Period
    total_entries: int
    by_media_type: dict[str, int]
    by_provider: dict[str, int]
    by_period: list[PeriodCount]


class TopItem(BaseModel):
    """One ranked work or creator, with only stable presentation data."""

    id: str
    label: str
    count: int
    media_type: MediaType | None = None
    image: str | None = None


class TopResults(BaseModel):
    """Ranked archive activity for a work or creator grouping."""

    group: TopGroup
    items: list[TopItem]


def _entry_conditions(
    start: datetime | None, end: datetime | None, *, include_subunits: bool
) -> list[ColumnElement[bool]]:
    """Return the canonical active-entry predicate for every stats query.

    One event logged by several providers counts once, credited to the provider that logged it
    first, so ``by_provider`` still sums to the total.
    """
    return [
        *aggregate_filters(
            entries.c.subject_ref,
            entries.c.deleted_at,
            include_subunits=include_subunits,
            include_deleted=False,
        ),
        *logged_between(start, end),
        not_a_cross_provider_echo(),
    ]


def _bucket(period: Period, dialect_name: str) -> ColumnElement[str]:
    """Produce a portable, sortable calendar label for a timestamp.

    SQLite and Postgres expose different formatting functions, so the tiny dialect boundary stays
    here instead of leaking into every aggregate statement.  ``all`` is a literal single bucket.
    """
    if period == "all":
        return cast("all", String)
    if period == "week" and dialect_name == "sqlite":
        thursday = func.date(entries.c.logged_at, "-3 days", "weekday 4")
        week = (cast(func.strftime("%j", thursday), Integer) - 1) / 7 + 1
        return cast(func.printf("%s-W%02d", func.strftime("%Y", thursday), week), String)
    sqlite_patterns = {"year": "%Y", "month": "%Y-%m", "day": "%Y-%m-%d"}
    postgres_patterns = {
        "year": "YYYY",
        "month": "YYYY-MM",
        "week": 'IYYY-"W"IW',
        "day": "YYYY-MM-DD",
    }
    if dialect_name == "postgresql":
        return func.to_char(entries.c.logged_at, postgres_patterns[period])
    return func.strftime(sqlite_patterns[period], entries.c.logged_at)


@router.get("/stats/summary", response_model=StatsSummary)
async def summary(
    request: Request,
    period: Period = "all",
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    include_subunits: bool = False,
) -> StatsSummary:
    """Count active entries by type, provider, and calendar bucket, optionally in a span of time."""
    async with transaction(request.app.state.engine) as conn:
        bucket = _bucket(period, conn.dialect.name)
        # One walk over the archive for all three groupings, which are added up from its cells.
        rows = (
            await conn.execute(
                select(
                    works.c.media_type,
                    entries.c.provider_id,
                    bucket.label("period"),
                    func.count(entries.c.id).label("n"),
                )
                .select_from(entries.join(works, entries.c.work_id == works.c.id))
                .where(*_entry_conditions(from_, to, include_subunits=include_subunits))
                .group_by(works.c.media_type, entries.c.provider_id, bucket)
            )
        ).all()
    by_media_type: Counter[str] = Counter()
    by_provider: Counter[str] = Counter()
    by_period: Counter[str] = Counter()
    for row in rows:
        by_media_type[row.media_type] += row.n
        by_provider[row.provider_id] += row.n
        by_period[str(row.period)] += row.n
    return StatsSummary(
        period=period,
        total_entries=by_period.total(),
        by_media_type=dict(sorted(by_media_type.items())),
        by_provider=dict(sorted(by_provider.items())),
        by_period=[PeriodCount(period=key, count=n) for key, n in sorted(by_period.items())],
    )


@router.get("/stats/top", response_model=TopResults)
async def top(
    request: Request,
    group: TopGroup,
    role: Role | None = None,
    media_type: MediaType | None = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    include_subunits: bool = False,
) -> TopResults:
    """Rank works or creators by active logged entries, of all time or of an inclusive span.

    A creator's count is distinct on entry id: multiple credits on one work must not multiply one
    logged event into several statistics.
    """
    conditions = _entry_conditions(from_, to, include_subunits=include_subunits)
    if media_type is not None:
        conditions.append(works.c.media_type == str(media_type))
    async with transaction(request.app.state.engine) as conn:
        if group == "work":
            rows = await conn.execute(
                select(
                    works.c.id,
                    works.c.title.label("label"),
                    works.c.media_type,
                    works.c.image_url,
                    func.count(entries.c.id).label("count"),
                )
                .select_from(entries.join(works, entries.c.work_id == works.c.id))
                .where(*conditions)
                .group_by(works.c.id, works.c.title, works.c.media_type, works.c.image_url)
                .order_by(func.count(entries.c.id).desc(), works.c.title, works.c.id)
                .limit(10)
            )
            items = [
                TopItem(
                    id=str(row.id),
                    label=str(row.label),
                    count=int(row._mapping["count"]),
                    media_type=row.media_type,
                    image=image_path(row.image_url),
                )
                for row in rows
            ]
        else:
            if role is not None:
                conditions.append(work_credits.c.role == str(role))
            rows = await conn.execute(
                select(
                    creators.c.id,
                    creators.c.name.label("label"),
                    func.count(func.distinct(entries.c.id)).label("count"),
                )
                .select_from(
                    entries.join(works, entries.c.work_id == works.c.id)
                    .join(work_credits, work_credits.c.work_id == works.c.id)
                    .join(creators, creators.c.id == work_credits.c.creator_id)
                )
                .where(*conditions)
                .group_by(creators.c.id, creators.c.name)
                .order_by(
                    func.count(func.distinct(entries.c.id)).desc(), creators.c.name, creators.c.id
                )
                .limit(10)
            )
            items = [
                TopItem(id=str(row.id), label=str(row.label), count=int(row._mapping["count"]))
                for row in rows
            ]
    return TopResults(group=group, items=items)
