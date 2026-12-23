"""Index migrations preserve what was stored and enable the lookups they were made for."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.dialects import sqlite

from aggregato.db import migrate
from aggregato.db.engine import create_engine, transaction
from aggregato.db.schema import entries
from aggregato.db.search import SearchKind, index_document, review_condition


def test_0020_indexes_existing_entries_without_losing_them(tmp_path: Path) -> None:
    database = tmp_path / "aggregato.db"
    config = Config()
    config.set_main_option("script_location", str(migrate._SCRIPT_LOCATION))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{database}")
    command.upgrade(config, "0019")

    with closing(sqlite3.connect(database)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            "INSERT INTO works (id, media_type, title, sort_title, created_at, updated_at) "
            "VALUES ('w', 'film', 'Work', 'work', '2026-01-01', '2026-01-01')"
        )
        conn.executemany(
            "INSERT INTO provider_items (id, provider_id, native_id, work_id, title_as_given, "
            "raw_payload, schema_version, first_seen_at, last_seen_at) "
            "VALUES (?, 'fixture', ?, 'w', 'Work', '{}', 1, '2026-01-01', '2026-01-01')",
            [(number, f"item-{number}") for number in range(1, 101)],
        )
        conn.executemany(
            "INSERT INTO entries (work_id, provider_id, provider_item_id, native_id, kind, "
            "logged_at, logged_precision, ingested_at) "
            "VALUES ('w', 'fixture', ?, ?, 'watch', '2026-01-01 12:00:00', 'exact', "
            "'2026-01-01 12:00:00')",
            [
                (provider_item_id, f"event-{provider_item_id}-{event}")
                for provider_item_id in range(1, 101)
                for event in range(10)
            ],
        )
        conn.commit()

    command.upgrade(config, "head")

    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT count(*) FROM entries").fetchone() == (1_000,)
        assert conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='index' "
            "AND name='ix_entries_provider_item_id'"
        ).fetchone() == (1,)
        conn.execute(
            "INSERT INTO search_index (kind, ref_id, content) "
            "VALUES ('review_text', '1:0', 'needle')"
        )
        conn.execute("ANALYZE")
        plan = conn.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM entries WHERE provider_item_id=1"
        ).fetchall()
        review_sql = (
            select(entries.c.id)
            .where(review_condition("sqlite", entries.c.provider_item_id, "needle"))
            .compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True})
        )
        review_plan = conn.execute(f"EXPLAIN QUERY PLAN {review_sql}").fetchall()
    assert any("ix_entries_provider_item_id" in row[3] for row in plan)
    assert any("ix_entries_provider_item_id" in row[3] for row in review_plan)


def test_0025_keeps_every_document_searchable_and_replaceable(tmp_path: Path) -> None:
    database = tmp_path / "aggregato.db"
    config = Config()
    config.set_main_option("script_location", str(migrate._SCRIPT_LOCATION))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{database}")
    command.upgrade(config, "0024")

    with closing(sqlite3.connect(database)) as conn:
        # Revision 0001 now also creates the new table; an archive made before this one lacks it.
        conn.execute("DROP TABLE search_documents")
        conn.executemany(
            "INSERT INTO search_index (kind, ref_id, content) VALUES (?, ?, ?)",
            [
                ("work_title", "a", "Stalker"),
                ("work_title", "b", "Working title"),
                ("review_text", "1:0", "Slow and wonderful"),
                ("work_title", "b", "Solaris"),
            ],
        )
        conn.commit()

    command.upgrade(config, "head")

    async def replace() -> None:
        engine = create_engine(f"sqlite+aiosqlite:///{database}")
        try:
            async with transaction(engine) as conn:
                await index_document(conn, SearchKind.WORK_TITLE, "a", "The Mirror")
        finally:
            await engine.dispose()

    asyncio.run(replace())
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute(
            "SELECT kind, ref_id, content FROM search_index ORDER BY kind, ref_id"
        ).fetchall() == [
            ("review_text", "1:0", "Slow and wonderful"),
            ("work_title", "a", "The Mirror"),
            ("work_title", "b", "Solaris"),
        ]
