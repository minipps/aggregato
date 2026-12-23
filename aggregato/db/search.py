"""Free-text search over titles and review text.

Two real implementations behind one interface, which is the one place in the codebase where that is
justified: SQLite uses an FTS5 virtual table, Postgres a ``tsvector`` column with a GIN index.
The index is maintained by the ingest writer **inside the same transaction as the row it
describes**, not by database triggers. That keeps one implementation of *when* to index, and avoids
writing trigger DDL twice, once per dialect.

The schema differs between dialects — a virtual table on one, a real table with a generated column
on the other — so this index cannot live in ``schema.py``'s ``MetaData``.
:func:`create_search_index` emits the right DDL, and the Alembic revision calls it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Connection,
    Text,
    and_,
    bindparam,
    case,
    cast,
    column,
    func,
    literal_column,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.schema import provider_items, works


class SearchKind(StrEnum):
    """What a search row describes, so one index serves both without them colliding."""

    WORK_TITLE = "work_title"
    REVIEW_TEXT = "review_text"


_SQLITE_DDL = (
    # kind and ref_id are UNINDEXED: they are filters and join keys, never search terms. Indexing
    # them would put "work_title" itself into the vocabulary and match every row.
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
        kind UNINDEXED,
        ref_id UNINDEXED,
        content,
        tokenize = 'unicode61 remove_diacritics 2'
    )
    """,
    # FTS5 can only look a row up by rowid or by its words. Without this table, finding the row of
    # one document to replace it reads the whole index, on every write.
    """
    CREATE TABLE IF NOT EXISTS search_documents (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        ref_id TEXT NOT NULL,
        UNIQUE (kind, ref_id)
    )
    """,
)

_POSTGRES_DDL = (
    """
    CREATE TABLE IF NOT EXISTS search_index (
        id bigserial PRIMARY KEY,
        kind text NOT NULL,
        ref_id text NOT NULL,
        content text NOT NULL,
        tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_search_index_tsv ON search_index USING gin (tsv)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_search_index_kind_ref ON search_index (kind, ref_id)",
)


async def create_search_index(conn: AsyncConnection) -> None:
    """Create the dialect's search index if it does not exist.

    Called from an Alembic revision so the DDL runs under migration control.

    Raises:
        ValueError: The dialect is neither SQLite nor Postgres.
    """
    for statement in _ddl_for(conn.dialect.name):
        await conn.execute(text(statement))


def _ddl_for(dialect: str) -> tuple[str, ...]:
    if dialect == "sqlite":
        return _SQLITE_DDL
    if dialect == "postgresql":
        return _POSTGRES_DDL
    raise ValueError(f"unsupported dialect {dialect!r}; expected sqlite or postgresql")


async def index_document(
    conn: AsyncConnection,
    kind: SearchKind,
    ref_id: str,
    content: str,
) -> None:
    """Insert or replace one searchable document.

    Call this in the same transaction as the row it describes, so a rolled-back write cannot leave a
    searchable ghost behind.

    Args:
        conn: The connection already inside the writer's transaction.
        kind: Which sort of row this describes.
        ref_id: The row's identifier, as text — works are UUIDs and opinions are integers, and one
            column holding both beats two nullable ones.
        content: The text to index. For a work this is every title form joined together, so a search
            for an original-language title finds the work its operator logged under a translation.
    """
    dialect = conn.dialect.name
    if dialect == "sqlite":
        # The update changes nothing; it is there because DO NOTHING would not return the id.
        inserted = await conn.execute(
            text(
                "INSERT INTO search_documents (kind, ref_id) VALUES (:kind, :ref_id) "
                "ON CONFLICT (kind, ref_id) DO UPDATE SET ref_id = excluded.ref_id RETURNING id"
            ),
            {"kind": str(kind), "ref_id": ref_id},
        )
        row_id = inserted.scalar_one()
        await conn.execute(
            text(
                "INSERT OR REPLACE INTO search_index (rowid, kind, ref_id, content) "
                "VALUES (:row_id, :kind, :ref_id, :content)"
            ),
            {"row_id": row_id, "kind": str(kind), "ref_id": ref_id, "content": content},
        )
        return
    if dialect == "postgresql":
        await conn.execute(
            text(
                "INSERT INTO search_index (kind, ref_id, content) "
                "VALUES (:kind, :ref_id, :content) "
                "ON CONFLICT (kind, ref_id) DO UPDATE SET content = EXCLUDED.content"
            ),
            {"kind": str(kind), "ref_id": ref_id, "content": content},
        )
        return
    raise ValueError(f"unsupported dialect {dialect!r}; expected sqlite or postgresql")


async def unindex_document(conn: AsyncConnection, kind: SearchKind, ref_id: str) -> None:
    """Remove a document from the index, for a merge that retires the losing row's id."""
    await _delete_documents(
        conn, "kind = :kind AND ref_id = :ref_id", {"kind": str(kind), "ref_id": ref_id}
    )


async def unindex_reviews(conn: AsyncConnection, provider_item_id: int) -> None:
    """Remove every review of one provider item, for a replay that writes them again."""
    # A range, because it can use the unique index on SQLite: ";" is the character after ":".
    matches = (
        "ref_id >= :item || ':' AND ref_id < :item || ';'"
        if conn.dialect.name == "sqlite"
        else "ref_id LIKE :item || ':%'"
    )
    await _delete_documents(
        conn,
        f"kind = :kind AND {matches}",
        {"kind": str(SearchKind.REVIEW_TEXT), "item": str(provider_item_id)},
    )


async def _delete_documents(conn: AsyncConnection, where: str, params: dict[str, str]) -> None:
    """Delete the documents matching ``where``, a condition this module wrote."""
    if conn.dialect.name == "sqlite":
        await conn.execute(
            text(
                "DELETE FROM search_index WHERE rowid IN "  # noqa: S608 - no outside text
                f"(SELECT id FROM search_documents WHERE {where})"
            ),
            params,
        )
        await conn.execute(
            text(f"DELETE FROM search_documents WHERE {where}"),  # noqa: S608 - no outside text
            params,
        )
        return
    await conn.execute(
        text(f"DELETE FROM search_index WHERE {where}"),  # noqa: S608 - no outside text
        params,
    )


async def rebuild_work_document(conn: AsyncConnection, work_id: object) -> None:
    """Rebuild one work's title projection from the row and every provider title."""
    rows = await conn.execute(
        select(works.c.title, works.c.original_title, provider_items.c.title_as_given)
        .select_from(works.outerjoin(provider_items, provider_items.c.work_id == works.c.id))
        .where(works.c.id == work_id)
    )
    found = False
    forms: list[str] = []
    for row in rows:
        found = True
        for value in (row.title, row.original_title, row.title_as_given):
            if isinstance(value, str) and value and value not in forms:
                forms.append(value)
    if not found:
        await unindex_document(conn, SearchKind.WORK_TITLE, str(work_id))
        return
    await index_document(conn, SearchKind.WORK_TITLE, str(work_id), " ".join(forms))


def search_condition(
    dialect: str,
    target: ColumnElement[str],
    kind: SearchKind,
    term: str,
) -> ColumnElement[bool]:
    """Build the ``WHERE`` fragment restricting ``target`` to rows matching ``term``.

    Expressed as an ``IN (SELECT ref_id …)`` subquery rather than materializing matches in Python.

    Args:
        dialect: ``"sqlite"`` or ``"postgresql"``.
        target: An id column with the same text representation as the indexed ``ref_id``.
        kind: Which documents to search.
        term: Raw operator input. **Not** a query language — see :func:`_fts5_query`; a user
            typing ``AND`` or a stray quote gets a search for those characters, not a syntax error
            and not an injection.

    Returns:
        A boolean SQL expression.

    Raises:
        ValueError: Unsupported dialect.
    """
    matches = _matching_refs(dialect, kind, term).subquery()
    return target.in_(select(matches.c.ref_id))


def work_title_condition(
    dialect: str, target: ColumnElement[object], term: str
) -> ColumnElement[bool]:
    """Match UUID work ids across SQLite's hex and Postgres's dashed text forms."""
    matches = _matching_refs(dialect, SearchKind.WORK_TITLE, term).subquery()
    if dialect == "sqlite":
        matching_ids = select(func.replace(matches.c.ref_id, "-", ""))
    else:
        valid_uuid = matches.c.ref_id.op("~*")(
            r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
        )
        matching_ids = select(case((valid_uuid, cast(matches.c.ref_id, target.type)), else_=None))
    return target.in_(matching_ids)


def review_condition(dialect: str, target: ColumnElement[object], term: str) -> ColumnElement[bool]:
    """Match review documents by their ``provider_item_id:position`` key prefix."""
    matches = _matching_refs(dialect, SearchKind.REVIEW_TEXT, term).subquery()
    colon: ColumnElement[Any] = literal_column("':'")
    one: ColumnElement[Any] = literal_column("1")
    if dialect == "sqlite":
        prefix = func.substr(matches.c.ref_id, one, func.instr(matches.c.ref_id, colon) - one)
        valid_prefix = and_(prefix != "", ~prefix.op("GLOB")("*[^0-9]*"))
        matching_ids = select(cast(prefix, target.type)).where(valid_prefix)
    else:
        prefix = func.split_part(matches.c.ref_id, colon, one)
        number = case((prefix.op("~")(r"^[0-9]+$"), cast(prefix, target.type)), else_=None)
        matching_ids = select(number)
    return target.in_(matching_ids)


def _matching_refs(dialect: str, kind: SearchKind, term: str) -> Any:
    """The dialect-specific FTS query, named for composing its result in SQLAlchemy."""
    if dialect == "sqlite":
        query = text(
            "SELECT ref_id FROM search_index WHERE kind = :search_kind "
            "AND search_index MATCH :search_term"
        ).bindparams(
            bindparam("search_kind", str(kind), unique=True),
            bindparam("search_term", _fts5_query(term), unique=True),
        )
    elif dialect == "postgresql":
        query = text(
            "SELECT ref_id FROM search_index WHERE kind = :search_kind "
            "AND tsv @@ to_tsquery('simple', :search_term)"
        ).bindparams(
            bindparam("search_kind", str(kind), unique=True),
            bindparam("search_term", _postgres_query(term), unique=True),
        )
    else:
        raise ValueError(f"unsupported dialect {dialect!r}; expected sqlite or postgresql")
    return query.columns(column("ref_id", Text))


async def matching_ref_ids(
    conn: AsyncConnection, kind: SearchKind, term: str, *, limit: int | None = None
) -> list[str]:
    """The ``ref_id``s matching ``term``, as text.

    This materializing helper is for small diagnostic and test results. Use
    :func:`work_title_condition` or :func:`review_condition` to filter rows in SQL without building
    a Python list of matches.

    Args:
        conn: Any connection.
        kind: Which documents to search.
        term: Raw operator input; sanitized the same way as in :func:`search_condition`.
        limit: Optional maximum ids to return. ``None`` returns every match.

    Returns:
        Matching ``ref_id`` values, as stored.

    Raises:
        ValueError: Unsupported dialect.
    """
    dialect = conn.dialect.name
    matches = _matching_refs(dialect, kind, term).subquery()
    statement = select(matches.c.ref_id)
    if limit is not None:
        statement = statement.limit(limit)
    result = await conn.execute(statement)
    return [row[0] for row in result]


def _fts5_query(term: str) -> str:
    """Turn operator input into an FTS5 query for documents with a word starting with each word.

    Matching beginnings is what makes search usable while still typing: "danc que" finds *Dancing
    Queen*.

    FTS5's MATCH grammar treats bare ``AND``, ``OR``, ``NOT``, ``NEAR``, ``*``, ``(`` and ``:`` as
    operators, and raises a syntax error on unbalanced quotes. Someone searching for *Alien vs.
    Predator* or a title containing an apostrophe should get results, not a 500 — so each whitespace
    -separated token becomes a quoted phrase, with embedded quotes doubled per FTS5's escaping rule.

    The cost is that this deliberately supports no query syntax at all. That is the right trade for
    one user searching their own log; a query language is not a feature anyone asked for.
    """
    # An empty MATCH is a syntax error in FTS5. A term without words should match nothing, and an
    # empty phrase does.
    return " ".join(f'"{_double(token, chr(34))}"*' for token in term.split()) or '""'


def _postgres_query(term: str) -> str:
    """The same query as :func:`_fts5_query`, in the grammar of ``to_tsquery``.

    Inside its single quotes only the quote and the backslash are special.
    """
    return " & ".join(f"'{_double(_double(token, chr(92)), chr(39))}':*" for token in term.split())


def _double(value: str, character: str) -> str:
    """Escape ``character`` the way both query grammars do, by writing it twice."""
    return value.replace(character, character * 2)


def sync_create_search_index(conn: Connection) -> None:
    """Synchronous form, for Alembic's migration context, which runs on a sync connection."""
    for statement in _ddl_for(conn.dialect.name):
        conn.execute(text(statement))
