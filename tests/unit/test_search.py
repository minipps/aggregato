"""Search runs against both dialects .

The SQLite path is exercised for real, because FTS5's MATCH grammar is where the interesting
failures live: a title containing ``AND`` or an apostrophe is a syntax error waiting to happen, and
"operator gets a 500 for searching Alien vs. Predator" is exactly the class of bug this file exists
to prevent. The Postgres path is compile-checked, since a server is not available here and
forbids one.
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import Table, event, func, literal, or_, select, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.api.queries import title_matches
from aggregato.db.engine import create_engine, transaction
from aggregato.db.schema import works
from aggregato.db.search import (
    SearchKind,
    _fts5_query,
    _postgres_query,
    create_search_index,
    index_document,
    review_condition,
    search_condition,
    unindex_document,
    unindex_reviews,
    work_title_condition,
)


def _fts5_available() -> bool:
    """Ask this SQLite build directly. ``sqlite3.compile_options`` does not exist."""
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    except sqlite3.OperationalError:
        return False
    finally:
        connection.close()
    return True


FTS5_AVAILABLE = _fts5_available()

requires_fts5 = pytest.mark.skipif(
    not FTS5_AVAILABLE, reason="this SQLite build has no FTS5; the Postgres path is unaffected"
)


@pytest.fixture
async def conn(tmp_path: Path) -> AsyncIterator[AsyncConnection]:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'search.db'}")
    try:
        async with transaction(engine) as connection:
            await create_search_index(connection)
            yield connection
    finally:
        await engine.dispose()


# --- Sanitizing operator input ----------------------------------------------------------------
# Pure-function tests, so they run whether or not this build has FTS5.


@pytest.mark.parametrize(
    ("raw", "fts5", "postgres"),
    [
        ("dune", '"dune"*', "'dune':*"),
        ("blade run", '"blade"* "run"*', "'blade':* & 'run':*"),
        # Boolean words are operators in both grammars. Quoted, they are just words to look for.
        ("this OR that", '"this"* "OR"* "that"*', "'this':* & 'OR':* & 'that':*"),
        # An unbalanced quote is a syntax error in both.
        ('the "quote', '"the"* """quote"*', "'the':* & '\"quote':*"),
        ("it's", '"it\'s"*', "'it''s':*"),
        ("back\\", '"back\\"*', "'back\\\\':*"),
        ("  spaced   out  ", '"spaced"* "out"*', "'spaced':* & 'out':*"),
        # An empty MATCH is an FTS5 syntax error; an empty phrase matches nothing.
        ("   ", '""', ""),
    ],
)
def test_operator_input_becomes_the_words_to_look_for(raw: str, fts5: str, postgres: str) -> None:
    assert _fts5_query(raw) == fts5
    assert _postgres_query(raw) == postgres


# --- The SQLite implementation ----------------------------------------------------------------


@requires_fts5
async def test_a_document_is_findable_after_indexing(conn: AsyncConnection) -> None:
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Dune Part Two")
    assert await _matching(conn, SearchKind.WORK_TITLE, "dune") == ["work-1"]


@requires_fts5
async def test_search_is_case_insensitive(conn: AsyncConnection) -> None:
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Dune Part Two")
    assert await _matching(conn, SearchKind.WORK_TITLE, "DUNE") == ["work-1"]


@requires_fts5
async def test_search_ignores_diacritics(conn: AsyncConnection) -> None:
    # An operator who logged "Amélie" should find it typing "amelie" — the tokenizer is configured
    # with remove_diacritics for exactly this.
    await index_document(
        conn, SearchKind.WORK_TITLE, "work-1", "Le Fabuleux Destin d'Amélie Poulain"
    )
    assert await _matching(conn, SearchKind.WORK_TITLE, "amelie") == ["work-1"]


@requires_fts5
@pytest.mark.parametrize(
    ("typed", "title"),
    [
        ("danc", "Dancing Queen"),
        ("danc que", "Dancing Queen"),
        ("que danc", "Dancing Queen"),
        ("bjo", "Björk: Volumen"),
        ("spider-m", "Spider-Man"),
        ("進撃", "進撃の巨人"),
        ("alien - pred", "Alien vs. Predator"),
    ],
)
async def test_the_beginning_of_each_word_is_enough(
    conn: AsyncConnection, typed: str, title: str
) -> None:
    await index_document(conn, SearchKind.WORK_TITLE, "wanted", title)
    await index_document(conn, SearchKind.WORK_TITLE, "other", "Abundance of Queues")
    assert await _matching(conn, SearchKind.WORK_TITLE, typed) == ["wanted"]


@requires_fts5
async def test_kinds_do_not_collide(conn: AsyncConnection) -> None:
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Solaris")
    await index_document(
        conn, SearchKind.REVIEW_TEXT, "opinion-9", "Solaris was slow and wonderful"
    )

    assert await _matching(conn, SearchKind.WORK_TITLE, "solaris") == ["work-1"]
    assert await _matching(conn, SearchKind.REVIEW_TEXT, "solaris") == ["opinion-9"]


@requires_fts5
async def test_the_kind_column_is_not_itself_searchable(conn: AsyncConnection) -> None:
    """kind and ref_id are UNINDEXED, so "work_title" is not in the vocabulary.

    Without that, searching for the kind name would match every row in the index.
    """
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Solaris")
    assert await _matching(conn, SearchKind.WORK_TITLE, "work_title") == []


@requires_fts5
async def test_reindexing_replaces_rather_than_duplicates(conn: AsyncConnection) -> None:
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Working Title")
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Actual Title")

    assert await _matching(conn, SearchKind.WORK_TITLE, "actual") == ["work-1"]
    # The old text must be gone, or a corrected title stays findable under its mistake forever.
    assert await _matching(conn, SearchKind.WORK_TITLE, "working") == []


@requires_fts5
async def test_unindexing_removes_the_document(conn: AsyncConnection) -> None:
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Stalker")
    await unindex_document(conn, SearchKind.WORK_TITLE, "work-1")
    assert await _matching(conn, SearchKind.WORK_TITLE, "stalker") == []


@requires_fts5
async def test_unindexing_an_items_reviews_leaves_other_items_alone(conn: AsyncConnection) -> None:
    for ref_id in ("17:0", "17:1", "1:7", "170:0", "7:17"):
        await index_document(conn, SearchKind.REVIEW_TEXT, ref_id, "Stalker again")
    await index_document(conn, SearchKind.WORK_TITLE, "17:0", "Stalker")

    await unindex_reviews(conn, 17)

    assert await _matching(conn, SearchKind.REVIEW_TEXT, "stalker") == ["1:7", "170:0", "7:17"]
    assert await _matching(conn, SearchKind.WORK_TITLE, "stalker") == ["17:0"]
    await index_document(conn, SearchKind.REVIEW_TEXT, "17:0", "Seen a third time")
    assert await _matching(conn, SearchKind.REVIEW_TEXT, "third") == ["17:0"]


@requires_fts5
async def test_no_write_reads_the_whole_index(conn: AsyncConnection) -> None:
    """A write that scans the index makes every sync slower as the archive grows."""
    statements: list[tuple[str, tuple[object, ...]]] = []

    def record(
        _conn: object, _cursor: object, sql: str, parameters: tuple[object, ...], *_: object
    ) -> None:
        statements.append((sql, parameters))

    event.listen(conn.sync_connection, "before_cursor_execute", record)
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Stalker")
    await unindex_document(conn, SearchKind.WORK_TITLE, "work-1")
    await unindex_reviews(conn, 17)
    event.remove(conn.sync_connection, "before_cursor_execute", record)

    assert len(statements) == 6
    for sql, parameters in statements:
        plan = (await conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {sql}", parameters)).all()
        for step in (row[3] for row in plan):
            # FTS5 calls every access a scan, and marks a lookup by rowid with "=".
            assert "SCAN" not in step or step.endswith("VIRTUAL TABLE INDEX 0:="), (sql, step)


@requires_fts5
@pytest.mark.parametrize(
    "hostile",
    [
        "alien AND predator",
        'unbalanced " quote',
        "star*",
        "NEAR(a b)",
        "colon:term",
        "(parenthesis",
        "-minus",
        "^caret",
        "'; DROP TABLE search_index; --",
    ],
)
async def test_hostile_input_returns_a_result_set_rather_than_an_error(
    conn: AsyncConnection, hostile: str
) -> None:
    """Every one of these is an FTS5 syntax error or an injection attempt if passed through raw."""
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Alien vs. Predator")
    result = await _matching(conn, SearchKind.WORK_TITLE, hostile)
    assert isinstance(result, list)
    # And the table is still there, which the next assertion would fail on if it were not.
    await index_document(conn, SearchKind.WORK_TITLE, "work-2", "Still Working")


@requires_fts5
async def test_a_title_containing_a_boolean_word_is_findable(conn: AsyncConnection) -> None:
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Alien vs. Predator")
    assert await _matching(conn, SearchKind.WORK_TITLE, "alien predator") == ["work-1"]


@requires_fts5
async def test_multiple_terms_narrow_rather_than_widen(conn: AsyncConnection) -> None:
    await index_document(conn, SearchKind.WORK_TITLE, "work-1", "Blade Runner 2049")
    await index_document(conn, SearchKind.WORK_TITLE, "work-2", "Blade")

    assert await _matching(conn, SearchKind.WORK_TITLE, "blade runner") == ["work-1"]


@requires_fts5
async def test_title_search_keeps_large_match_sets_in_the_database(conn: AsyncConnection) -> None:
    """A result larger than old SQLite bind limits remains one bounded-parameter query."""
    import uuid
    from datetime import UTC, datetime

    await conn.run_sync(lambda sync: works.create(sync))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    ids = [uuid.uuid4() for _ in range(1_100)]
    await conn.execute(
        works.insert(),
        [
            {
                "id": work_id,
                "media_type": "film",
                "title": "Dune",
                "sort_title": "dune",
                "created_at": now,
                "updated_at": now,
            }
            for work_id in ids
        ],
    )
    await conn.execute(
        text("INSERT INTO search_index (kind, ref_id, content) VALUES (:kind, :ref_id, :content)"),
        [
            {
                "kind": str(SearchKind.WORK_TITLE),
                "ref_id": str(work_id),
                "content": "Dune Needle" if work_id == ids[0] else "Dune",
            }
            for work_id in ids
        ],
    )

    statement = (
        select(func.count()).select_from(works).where(title_matches("sqlite", works.c.id, "dune"))
    )
    assert await conn.scalar(statement) == len(ids)
    assert len(statement.compile().params) <= 4

    rare = select(works.c.id).where(title_matches("sqlite", works.c.id, "needle"))
    sql = rare.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True})
    plan = await conn.execute(text(f"EXPLAIN QUERY PLAN {sql}"))
    assert any("SEARCH works" in row[3] for row in plan)


@requires_fts5
async def test_review_search_matches_provider_item_prefix(conn: AsyncConnection) -> None:
    await index_document(conn, SearchKind.REVIEW_TEXT, "17:0", "Dune was excellent")
    await index_document(conn, SearchKind.REVIEW_TEXT, "17:1", "A second Dune review")

    assert (
        await conn.scalar(
            select(literal(17)).where(review_condition("sqlite", literal(17), "dune"))
        )
        == 17
    )
    assert (
        await conn.scalar(
            select(literal(18)).where(review_condition("sqlite", literal(18), "dune"))
        )
        is None
    )


# --- The Postgres implementation --------------------------------------------------------------


def test_postgres_condition_compiles_to_a_tsquery_of_prefixes() -> None:
    from aggregato.db.schema import works

    condition = search_condition("postgresql", _as_text(works), SearchKind.WORK_TITLE, "dune")
    sql = str(condition.compile(dialect=postgresql.dialect()))

    # websearch_to_tsquery and plainto_tsquery cannot match the beginning of a word.
    assert "tsv @@ to_tsquery('simple'" in sql
    assert "'dune':*" in condition.compile(dialect=postgresql.dialect()).params.values()


def test_postgres_title_condition_normalizes_uuid_text() -> None:
    from aggregato.db.schema import works

    condition = work_title_condition("postgresql", works.c.id, "dune")
    sql = str(condition.compile(dialect=postgresql.dialect()))

    assert "works.id IN" in sql
    assert "CASE WHEN (anon_2.ref_id ~*" in sql
    assert "CAST(anon_2.ref_id AS UUID)" in sql
    assert "replace(CAST(works.id" not in sql


def test_postgres_review_condition_uses_portable_item_prefix() -> None:
    from aggregato.db.schema import entries

    condition = review_condition("postgresql", entries.c.provider_item_id, "dune")
    sql = str(condition.compile(dialect=postgresql.dialect()))

    assert "entries.provider_item_id IN" in sql
    assert "CASE WHEN (split_part(anon_2.ref_id, ':', 1) ~" in sql
    assert "CAST(split_part(anon_2.ref_id, ':', 1) AS BIGINT)" in sql
    assert "CAST(entries.provider_item_id" not in sql


def test_postgres_combined_search_conditions_keep_independent_binds() -> None:
    from aggregato.api.queries import review_matches
    from aggregato.db.schema import entries

    statement = select(entries.c.id).where(
        or_(
            title_matches("postgresql", entries.c.work_id, "echo"),
            review_matches("postgresql", "echo"),
        )
    )
    params = statement.compile(dialect=postgresql.dialect()).params

    kinds = [value for name, value in params.items() if "search_kind" in name]
    terms = [name for name in params if "search_term" in name]
    assert set(kinds) == {str(SearchKind.WORK_TITLE), str(SearchKind.REVIEW_TEXT)}
    assert len(terms) == 2


def test_an_unsupported_dialect_is_rejected_rather_than_silently_degraded() -> None:
    from aggregato.db.schema import works

    with pytest.raises(ValueError, match="unsupported dialect"):
        search_condition("mysql", _as_text(works), SearchKind.WORK_TITLE, "dune")


# --- helpers ----------------------------------------------------------------------------------


def _as_text(table: Table) -> object:
    """The id column as text, which is how ref_id is stored for both UUID and integer keys."""
    from sqlalchemy import cast
    from sqlalchemy.types import Text

    return cast(table.c.id, Text)


async def _matching(conn: AsyncConnection, kind: SearchKind, term: str) -> list[str]:
    """Run the real subquery and return the ref_ids it selects, in insertion order."""
    from sqlalchemy import column, literal_column, table

    index = table("search_index", column("kind"), column("ref_id"))
    condition = search_condition("sqlite", literal_column("ref_id"), kind, term)
    result = await conn.execute(
        select(index.c.ref_id).where(index.c.kind == str(kind)).where(condition)
    )
    return [row[0] for row in result]
