"""SQLite plan assertions for every cursor sort available on ``GET /entries``."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, func, select, text

from aggregato.api.pagination import Cursor, keyset_where
from aggregato.api.queries import aggregate_filters, not_a_cross_provider_echo, opinion_facts
from aggregato.db.schema import entries, metadata, work_credits

pytestmark = pytest.mark.bench


def _plan_for(connection: object, statement: object) -> str:
    """Compile a statement literally and return SQLite's concise planner explanation."""
    compiled = statement.compile(  # type: ignore[union-attr]
        dialect=connection.dialect,  # type: ignore[union-attr]
        compile_kwargs={"literal_binds": True},
    )
    return "\n".join(
        row[3]
        for row in connection.execute(text(f"EXPLAIN QUERY PLAN {compiled}"))  # type: ignore[union-attr]
    )


def test_live_entry_keyset_sorts_use_composite_indexes() -> None:
    """The first and deep-page forms retain an index-backed path for both entry timestamps."""
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            metadata.create_all(conn)
            for sort, column, index in (
                ("logged_at", entries.c.logged_at, "ix_entries_active_logged_at_id"),
                ("ingested_at", entries.c.ingested_at, "ix_entries_active_ingested_at_id"),
            ):
                statement = (
                    select(entries.c.id)
                    .where(
                        entries.c.deleted_at.is_(None),
                        entries.c.subject_ref.is_(None),
                        keyset_where(
                            column,
                            entries.c.id,
                            "desc",
                            Cursor(sort, datetime(2026, 1, 1, tzinfo=UTC), "1000000"),
                        ),
                    )
                    .order_by(column.desc(), entries.c.id.desc())
                    .limit(51)
                )
                plan = _plan_for(conn, statement)
                assert index in plan
                assert f"{column.name}<?" in plan
    finally:
        engine.dispose()


def test_counting_some_works_or_creators_reads_only_their_entries() -> None:
    """SQLite once chose the feed index here, and read the whole archive for each page of works."""
    engine = create_engine("sqlite://")
    counted = [
        *aggregate_filters(
            entries.c.subject_ref,
            entries.c.deleted_at,
            include_subunits=False,
            include_deleted=False,
        ),
        not_a_cross_provider_echo(),
    ]
    ids = [uuid.UUID(int=n) for n in range(50)]
    try:
        with engine.begin() as conn:
            metadata.create_all(conn)
            for statement in (
                select(entries.c.work_id, func.count())
                .where(entries.c.work_id.in_(ids), *counted)
                .group_by(entries.c.work_id),
                select(func.count())
                .select_from(
                    entries.join(work_credits, entries.c.work_id == work_credits.c.work_id)
                )
                .where(work_credits.c.creator_id.in_(ids), *counted),
            ):
                plan = _plan_for(conn, statement)
                assert "SEARCH entries USING INDEX ix_entries_work_id_logged_at (work_id=?)" in plan
                # The same event from another provider is looked up by its moment.
                assert "ix_entries_work_id_logged_at (work_id=? AND logged_at=?)" in plan
    finally:
        engine.dispose()


def test_live_score_facts_use_provider_item_composite_index() -> None:
    """The aggregation underpinning ``sort=score`` reads live opinions by provider item."""
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            metadata.create_all(conn)
            statement = select(opinion_facts(include_deleted=False))
            assert "ix_opinions_active_provider_item_rating" in _plan_for(conn, statement)
    finally:
        engine.dispose()
