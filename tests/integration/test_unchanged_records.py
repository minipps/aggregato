"""A record the archive already holds is skipped, but not when that would lose something."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.engine import create_engine, write_transaction
from aggregato.db.schema import (
    entries,
    metadata,
    opinions,
    provider_items,
    sync_runs,
    work_credits,
    works,
)
from aggregato.db.search import create_search_index
from aggregato.domain.enums import (
    Confidence,
    CreatorKind,
    EntryKind,
    LoggedPrecision,
    MediaType,
    Role,
    ScaleKind,
)
from aggregato.domain.models import (
    NormalizedBatch,
    NormalizedCredit,
    NormalizedEntry,
    NormalizedExternalId,
    NormalizedOpinion,
    NormalizedWork,
    RawRecord,
)
from aggregato.domain.ratings import RatingScale
from aggregato.ingest.merge import merge_creators, merge_works
from aggregato.ingest.undo import undo_operation
from aggregato.ingest.writer import (
    WriteContext,
    WriteCounts,
    ensure_rating_scales,
    infer_deletes,
    write_batches,
)

NOW = datetime(2026, 9, 1, 12, tzinfo=UTC)
STARS = RatingScale(
    id="test-stars",
    kind=ScaleKind.LINEAR,
    min_value=Decimal(1),
    max_value=Decimal(5),
    step=Decimal(1),
)
Record = tuple[RawRecord, NormalizedBatch]


@pytest.fixture
async def conn(tmp_path: Path) -> AsyncIterator[AsyncConnection]:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'aggregato.db'}")
    try:
        async with write_transaction(engine) as connection:
            await connection.run_sync(metadata.create_all)
            await create_search_index(connection)
            await ensure_rating_scales(connection, [STARS])
            await connection.execute(
                sync_runs.insert().values(
                    id=1,
                    provider_id="fixture",
                    lineage_id=uuid.uuid4(),
                    attempt=1,
                    mode="full",
                    status="running",
                    started_at=NOW,
                )
            )
            yield connection
    finally:
        await engine.dispose()


async def _sync(
    conn: AsyncConnection,
    *records: Record,
    day: int = 0,
    provider_id: str = "fixture",
    schema_version: int = 1,
) -> WriteCounts:
    """Write one run's records, ``day`` days after the first."""
    return await write_batches(
        conn,
        WriteContext(
            provider_id=provider_id,
            sync_run_id=1,
            schema_version=schema_version,
            now=NOW + timedelta(days=day),
            rating_scales={STARS.id: STARS},
        ),
        records,
    )


def _record(
    item: str = "a",
    *,
    title: str = "Solaris",
    event: str | None = None,
    payload: dict[str, Any] | None = None,
    rating: int = 4,
    year: int | None = None,
    director: str | None = None,
    imdb: str | None = None,
) -> Record:
    return (
        RawRecord(native_id=item, payload=payload or {"title": title, "rating": rating}),
        NormalizedBatch(
            work=NormalizedWork(media_type=MediaType.FILM, title=title, release_year=year),
            entries=[
                NormalizedEntry(
                    kind=EntryKind.WATCH,
                    logged_at=NOW,
                    logged_precision=LoggedPrecision.EXACT,
                    native_id=event or f"event-{item}",
                )
            ],
            opinions=[NormalizedOpinion(rating_raw=Decimal(rating), rating_scale_id=STARS.id)],
            credits=[
                NormalizedCredit(
                    creator_name=director,
                    creator_kind=CreatorKind.PERSON,
                    role=Role.DIRECTOR,
                    role_raw="Director",
                    position=0,
                )
            ]
            if director
            else [],
            external_ids=[
                NormalizedExternalId(
                    namespace="imdb", value=imdb or f"tt-{item}", confidence=Confidence.ASSERTED
                )
            ],
        ),
    )


async def _rows(conn: AsyncConnection) -> dict[str, list[dict[str, Any]]]:
    return {
        table.name: [
            dict(row._mapping) for row in await conn.execute(select(table).order_by(table.c.id))
        ]
        for table in (works, provider_items, entries, opinions, work_credits)
    }


async def _event_owner(conn: AsyncConnection, event: str) -> str:
    return (
        await conn.execute(
            select(provider_items.c.native_id)
            .select_from(entries.join(provider_items))
            .where(entries.c.native_id == event, entries.c.deleted_at.is_(None))
        )
    ).scalar_one()


async def test_an_unchanged_record_only_updates_when_it_was_last_seen(
    conn: AsyncConnection,
) -> None:
    await _sync(conn, _record(director="Andrei Tarkovsky"))
    before = await _rows(conn)

    counts = await _sync(conn, _record(director="Andrei Tarkovsky"), day=1)

    assert (counts.seen, counts.written, counts.unchanged, counts.failed) == (1, 0, 1, 0)
    [item] = before["provider_items"]
    item["last_seen_at"] += timedelta(days=1)
    assert await _rows(conn) == before


async def test_the_order_of_a_payloads_keys_is_not_a_change(conn: AsyncConnection) -> None:
    await _sync(conn, _record(payload={"id": 1, "film": {"name": "Solaris", "year": 1972}}))
    counts = await _sync(
        conn, _record(payload={"film": {"year": 1972, "name": "Solaris"}, "id": 1}), day=1
    )
    assert counts.unchanged == 1


@pytest.mark.parametrize(
    "change",
    [
        {"payload": {"title": "Solaris", "rating": 4, "url": "new"}},
        {"payload": {"title": "Solaris", "rating": 4}, "rating": 5},
        {"schema_version": 2},
    ],
    ids=["payload", "normalized", "schema version"],
)
async def test_any_difference_is_written(conn: AsyncConnection, change: dict[str, Any]) -> None:
    await _sync(conn, _record())
    schema_version = change.pop("schema_version", 1)

    counts = await _sync(conn, _record(**change), day=1, schema_version=schema_version)

    assert (counts.written, counts.unchanged) == (1, 0)
    [item] = (await _rows(conn))["provider_items"]
    assert item["schema_version"] == schema_version
    assert item["raw_payload"] == change.get("payload", {"title": "Solaris", "rating": 4})


async def test_a_record_that_failed_since_is_still_recognized(conn: AsyncConnection) -> None:
    await _sync(conn, _record(rating=4))
    raw, batch = _record(rating=5)
    batch.opinions[0].rating_scale_id = "undeclared"
    assert (await _sync(conn, (raw, batch), day=1)).failed == 1

    assert (await _sync(conn, _record(rating=4), day=2)).unchanged == 1


async def test_a_record_reported_again_after_an_inferred_delete_comes_back(
    conn: AsyncConnection,
) -> None:
    await _sync(conn, _record("a"), _record("b", title="Stalker"))
    await _sync(conn, _record("b", title="Stalker"), day=1)
    await infer_deletes(conn, provider_id="fixture", seen_since=NOW + timedelta(days=1))
    assert [row["deleted_at"] is None for row in (await _rows(conn))["entries"]] == [False, True]

    counts = await _sync(conn, _record("a"), _record("b", title="Stalker"), day=2)

    assert (counts.written, counts.unchanged) == (1, 1)
    rows = await _rows(conn)
    assert all(row["deleted_at"] is None for row in rows["entries"] + rows["opinions"])


async def test_an_event_that_moves_to_another_item_and_back_ends_where_it_belongs(
    conn: AsyncConnection,
) -> None:
    await _sync(conn, _record("a", event="diary-1"))
    await _sync(conn, _record("b", title="Stalker", event="diary-1"), day=1)
    assert await _event_owner(conn, "diary-1") == "b"

    await _sync(conn, _record("a", event="diary-1"), day=2)

    assert await _event_owner(conn, "diary-1") == "a"


async def test_an_event_moved_and_returned_within_one_run_ends_where_it_belongs(
    conn: AsyncConnection,
) -> None:
    await _sync(conn, _record("a", event="diary-1"))

    counts = await _sync(
        conn,
        _record("b", title="Stalker", event="diary-1"),
        _record("a", event="diary-1"),
        day=1,
    )

    assert counts.written == 2
    assert await _event_owner(conn, "diary-1") == "a"


async def test_an_item_reported_twice_in_a_run_ends_as_last_reported(
    conn: AsyncConnection,
) -> None:
    for day in range(2):
        await _sync(conn, _record(rating=3), _record(rating=5), _record(rating=5), day=day)
        [opinion] = (await _rows(conn))["opinions"]
        assert opinion["rating_raw"] == 5


async def test_a_merged_item_fills_what_the_kept_work_leaves_blank(conn: AsyncConnection) -> None:
    await _sync(conn, _record("a"))
    await _sync(conn, _record("b", title="Solyaris", year=1972), provider_id="other")
    kept, retired = (row["work_id"] for row in (await _rows(conn))["provider_items"])
    log = await merge_works(conn, winner_id=kept, loser_ids=[retired], now=NOW)

    await _sync(conn, _record("b", title="Solyaris", year=1972), provider_id="other", day=1)
    [work] = (await _rows(conn))["works"]
    assert (work["title"], work["release_year"]) == ("Solaris", 1972)

    # Undoing the merge takes the year back; the item that states it now has its own work again.
    await undo_operation(conn, log.id, now=NOW)
    await _sync(conn, _record("a"), day=2)
    await _sync(conn, _record("b", title="Solyaris", year=1972), provider_id="other", day=2)
    assert {row["title"]: row["release_year"] for row in (await _rows(conn))["works"]} == {
        "Solaris": None,
        "Solyaris": 1972,
    }


async def test_items_are_written_again_after_a_creator_merge_is_undone(
    conn: AsyncConnection,
) -> None:
    records = (
        _record("a", director="Andrei Tarkovsky"),
        _record("b", title="Stalker", director="A. Tarkovsky"),
        _record("c", title="Persona", director="Ingmar Bergman"),
    )
    await _sync(conn, *records)
    first, second, _ = (row["creator_id"] for row in (await _rows(conn))["work_credits"])
    log = await merge_creators(conn, winner_id=first, loser_ids=[second], now=NOW)
    await _sync(conn, *records, day=1)
    await undo_operation(conn, log.id, now=NOW)
    # Whatever the undo could not put back, the next sync has to.
    await conn.execute(update(work_credits).values(role_raw="lost"))

    counts = await _sync(conn, *records, day=2)

    assert (counts.written, counts.unchanged) == (2, 1)
    assert [row["role_raw"] for row in (await _rows(conn))["work_credits"]] == [
        "Director",
        "Director",
        "lost",
    ]
