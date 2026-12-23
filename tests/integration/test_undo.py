"""Undo separates two identities again without losing what was ingested since they were joined."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import Table, create_engine, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.schema import (
    creators,
    entries,
    external_ids,
    merge_log,
    metadata,
    opinions,
    provider_items,
    resolution_queue,
    work_credits,
    works,
)
from aggregato.db.search import sync_create_search_index
from aggregato.domain.enums import (
    Confidence,
    CreatorKind,
    EntryKind,
    LoggedPrecision,
    MediaType,
    Role,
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
from aggregato.ingest.merge import merge_creators, merge_works
from aggregato.ingest.resolve_queue import close_settled_questions
from aggregato.ingest.split import split_creator
from aggregato.ingest.undo import UndoConflict, undo_operation
from aggregato.ingest.writer import WriteContext, operator_delete_entry, write_batches
from tests.unit._sync_connection import SyncConnectionAdapter

NOW = datetime(2026, 1, 1, tzinfo=UTC)
LATER = NOW + timedelta(days=1)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[AsyncConnection]:
    engine = create_engine(f"sqlite:///{tmp_path / 'undo.db'}")
    with engine.begin() as connection:
        metadata.create_all(connection)
        sync_create_search_index(connection)
        yield cast(AsyncConnection, SyncConnectionAdapter(connection))
    engine.dispose()


async def _sync(
    conn: AsyncConnection,
    title: str,
    *,
    provider: str = "a",
    native_id: str | None = None,
    media_type: MediaType = MediaType.FILM,
    year: int | None = None,
    artist: str | None = None,
    imdb: str | None = None,
    at: datetime = NOW,
) -> None:
    """One provider reports one play, with a like, of a work it calls ``title``."""
    native_id = native_id or title
    batch = NormalizedBatch(
        work=NormalizedWork(media_type=media_type, title=title, release_year=year),
        entries=[
            NormalizedEntry(
                kind=EntryKind.WATCH if media_type is MediaType.FILM else EntryKind.LISTEN,
                logged_at=at,
                logged_precision=LoggedPrecision.EXACT,
                native_id=native_id,
            )
        ],
        opinions=[NormalizedOpinion(is_liked=True)],
        credits=[
            NormalizedCredit(
                creator_name=artist,
                creator_kind=CreatorKind.PERSON,
                role=Role.PERFORMER,
                role_raw="artist",
                position=0,
            )
        ]
        if artist
        else [],
        external_ids=[
            NormalizedExternalId(namespace="imdb", value=imdb, confidence=Confidence.ASSERTED)
        ]
        if imdb
        else [],
    )
    counts = await write_batches(
        conn,
        WriteContext(provider_id=provider, sync_run_id=1, schema_version=1, now=at),
        [(RawRecord(native_id=native_id, payload={"id": native_id}), batch)],
    )
    assert counts.failed == 0


async def _id(conn: AsyncConnection, table: Table, name: str) -> uuid.UUID:
    label = works.c.title if table is works else creators.c.name
    return (await conn.execute(select(table.c.id).where(label == name))).scalar_one()


async def _titles(conn: AsyncConnection, table: Table, value: Any) -> dict[str, set[Any]]:
    """What each work holds in one of the tables that belong to works."""
    rows = await conn.execute(
        select(works.c.title, value).join(table, table.c.work_id == works.c.id)
    )
    held: dict[str, set[Any]] = {}
    for title, item in rows:
        held.setdefault(title, set()).add(item)
    return held


async def _credited(conn: AsyncConnection) -> set[tuple[str, str]]:
    rows = await conn.execute(
        select(works.c.title, creators.c.name)
        .select_from(work_credits)
        .join(works, works.c.id == work_credits.c.work_id)
        .join(creators, creators.c.id == work_credits.c.creator_id)
    )
    return {(row.title, row.name) for row in rows}


async def _merge_works(conn: AsyncConnection, winner: str, *losers: str) -> int:
    log = await merge_works(
        conn,
        winner_id=await _id(conn, works, winner),
        loser_ids=[await _id(conn, works, loser) for loser in losers],
        now=NOW,
    )
    return log.id


async def _merge_creators(conn: AsyncConnection, winner: str, loser: str) -> int:
    log = await merge_creators(
        conn,
        winner_id=await _id(conn, creators, winner),
        loser_ids=[await _id(conn, creators, loser)],
        now=NOW,
    )
    return log.id


# --- Works --------------------------------------------------------------------------------------


async def test_what_was_logged_since_goes_to_the_work_it_is_named_like(
    conn: AsyncConnection,
) -> None:
    await _sync(conn, "Dune", native_id="1984")
    await _sync(conn, "Dune: Part One", native_id="2021")
    merge = await _merge_works(conn, "Dune", "Dune: Part One")
    winner = await _id(conn, works, "Dune")
    for native_id, title, provider in (
        ("1984", "Dune", "a"),
        ("2021", "Dune: Part One", "a"),
        ("again", "Dune: Part One", "a"),
    ):
        await _sync(conn, title, native_id=native_id, provider=provider, at=LATER)
    # Another provider, and a title that fits neither, joined by the operator's own link.
    for native_id, title in (("other", "DUNE - Part One"), ("unclear", "Dune saga")):
        await _sync(conn, f"{title} {native_id}", native_id=native_id, provider="b", at=LATER)
        await conn.execute(
            update(provider_items)
            .where(provider_items.c.native_id == native_id)
            .values(work_id=winner, title_as_given=title)
        )
        for table in (entries, opinions):
            await conn.execute(
                update(table)
                .where(
                    table.c.provider_item_id
                    == select(provider_items.c.id)
                    .where(provider_items.c.native_id == native_id)
                    .scalar_subquery()
                )
                .values(work_id=winner)
            )

    await undo_operation(conn, merge, now=LATER)

    expected = {"Dune": {"1984", "unclear"}, "Dune: Part One": {"2021", "again", "other"}}
    assert await _titles(conn, provider_items, provider_items.c.native_id) == expected
    assert await _titles(conn, entries, entries.c.native_id) == expected
    liked = await _titles(conn, opinions, opinions.c.provider_item_id)
    assert {title: len(held) for title, held in liked.items()} == {"Dune": 2, "Dune: Part One": 3}


async def test_a_merge_logged_before_times_kept_their_offset_can_be_undone(
    conn: AsyncConnection,
) -> None:
    await _sync(conn, "One")
    await _sync(conn, "Two", at=LATER)
    merge = await _merge_works(conn, "One", "Two")
    snapshot = (await conn.execute(select(merge_log.c.snapshot))).scalar_one()
    text = json.dumps(snapshot)
    assert "+00:00" in text
    await conn.execute(update(merge_log).values(snapshot=json.loads(text.replace("+00:00", ""))))

    await undo_operation(conn, merge, now=LATER)

    created = select(works.c.title, works.c.created_at)
    assert {row.title: row.created_at for row in await conn.execute(created)} == {
        "One": NOW,
        "Two": LATER,
    }


async def test_a_deletion_made_since_is_kept(conn: AsyncConnection) -> None:
    await _sync(conn, "One")
    await _sync(conn, "Two")
    merge = await _merge_works(conn, "One", "Two")
    entry = (
        await conn.execute(select(entries.c.id).where(entries.c.native_id == "Two"))
    ).scalar_one()
    await operator_delete_entry(conn, entry, now=LATER)

    await undo_operation(conn, merge, now=LATER)

    row = (await conn.execute(select(entries).where(entries.c.id == entry))).one()
    assert row.deleted_by_operator
    assert row.work_id == await _id(conn, works, "Two")


async def test_a_resync_after_undo_changes_nothing(conn: AsyncConnection) -> None:
    """Both works are whole again: their own title, credits, and identifiers, and one of each."""

    async def sync_both(at: datetime) -> None:
        await _sync(conn, "One", artist="Shared", imdb="tt1", year=1990, at=at)
        await _sync(conn, "Two", artist="Shared", imdb="tt2", year=2020, provider="b", at=at)

    await sync_both(NOW)
    merge = await _merge_works(conn, "One", "Two")
    await sync_both(LATER)
    await undo_operation(conn, merge, now=LATER)

    for _ in range(2):
        assert await _titles(conn, external_ids, external_ids.c.value) == {
            "One": {"tt1"},
            "Two": {"tt2"},
        }
        assert await _credited(conn) == {("One", "Shared"), ("Two", "Shared")}
        years = await conn.execute(select(works.c.title, works.c.release_year))
        assert {row.title: row.release_year for row in years} == {"One": 1990, "Two": 2020}
        await sync_both(LATER)


async def test_identifiers_and_credits_added_since_follow_their_provider(
    conn: AsyncConnection,
) -> None:
    await _sync(conn, "One", provider="a")
    await _sync(conn, "Two", provider="b")
    merge = await _merge_works(conn, "One", "Two")
    await _sync(conn, "Two", provider="b", artist="Late", imdb="tt2", at=LATER)

    await undo_operation(conn, merge, now=LATER)

    assert await _credited(conn) == {("Two", "Late")}
    assert await _titles(conn, external_ids, external_ids.c.value) == {"Two": {"tt2"}}


async def test_a_year_borrowed_from_the_other_work_is_given_up(conn: AsyncConnection) -> None:
    await _sync(conn, "Dune")
    await _sync(conn, "Dune: Part One", year=2021)
    merge = await _merge_works(conn, "Dune", "Dune: Part One")
    await _sync(conn, "Dune: Part One", year=2021, at=LATER)
    dune = select(works.c.release_year).where(works.c.title == "Dune")
    assert (await conn.execute(dune)).scalar_one() == 2021

    await undo_operation(conn, merge, now=LATER)

    assert (await conn.execute(dune)).scalar_one() is None


async def test_a_credit_the_merge_dropped_as_a_duplicate_comes_back(conn: AsyncConnection) -> None:
    """Even when its creator was merged since, and even when its row id was used again."""
    await _sync(conn, "One", artist="Shared")
    await _sync(conn, "Two", artist="Shared")
    merge = await _merge_works(conn, "One", "Two")
    await _sync(conn, "Three", artist="Someone")
    assert await _credited(conn) == {("One", "Shared"), ("Three", "Someone")}
    await _merge_creators(conn, "Someone", "Shared")

    await undo_operation(conn, merge, now=LATER)

    assert await _credited(conn) == {
        ("One", "Someone"),
        ("Two", "Someone"),
        ("Three", "Someone"),
    }


async def test_merges_into_one_work_can_be_undone_in_any_order(conn: AsyncConnection) -> None:
    for title in ("One", "Two", "Three"):
        await _sync(conn, title, artist="Shared")
    first = await _merge_works(conn, "One", "Two")
    second = await _merge_works(conn, "One", "Three")

    await undo_operation(conn, first, now=LATER)
    assert await _titles(conn, entries, entries.c.native_id) == {
        "One": {"One", "Three"},
        "Two": {"Two"},
    }
    assert await _credited(conn) == {("One", "Shared"), ("Two", "Shared")}

    await undo_operation(conn, second, now=LATER)
    assert await _titles(conn, entries, entries.c.native_id) == {
        "One": {"One"},
        "Two": {"Two"},
        "Three": {"Three"},
    }
    assert await _credited(conn) == {
        ("One", "Shared"),
        ("Two", "Shared"),
        ("Three", "Shared"),
    }


async def test_a_merge_whose_result_was_merged_away_waits_for_the_later_one(
    conn: AsyncConnection,
) -> None:
    for title in ("One", "Two", "Three"):
        await _sync(conn, title)
    first = await _merge_works(conn, "One", "Two")
    second = await _merge_works(conn, "Three", "One")

    with pytest.raises(UndoConflict, match="Undo that merge first"):
        await undo_operation(conn, first, now=LATER)
    # The caller rolls back; the adapter shares one transaction, so do it by hand.
    await conn.execute(update(merge_log).where(merge_log.c.id == first).values(undone_at=None))

    await undo_operation(conn, second, now=LATER)
    await undo_operation(conn, first, now=LATER)
    assert len(await _titles(conn, entries, entries.c.native_id)) == 3
    with pytest.raises(UndoConflict, match="already been undone"):
        await undo_operation(conn, first, now=LATER)


async def test_nesting_is_restored(conn: AsyncConnection) -> None:
    for title in ("Series", "Copy", "Season", "Universe"):
        await _sync(conn, title)
    ids = {title: await _id(conn, works, title) for title in ("Series", "Copy", "Universe")}
    for child, parent in (("Season", "Copy"), ("Copy", "Universe")):
        await conn.execute(
            update(works).where(works.c.title == child).values(parent_work_id=ids[parent])
        )
    merge = await _merge_works(conn, "Series", "Copy")

    await undo_operation(conn, merge, now=LATER)

    rows = await conn.execute(select(works.c.title, works.c.parent_work_id))
    assert {row.title: row.parent_work_id for row in rows} == {
        "Series": None,
        "Copy": ids["Universe"],
        "Season": ids["Copy"],
        "Universe": None,
    }


async def test_undo_asks_a_question_again_that_a_sync_closed_because_of_the_merge(
    conn: AsyncConnection,
) -> None:
    for title in ("One", "Two", "Three"):
        await _sync(conn, title)
    item = select(provider_items.c.id).where(provider_items.c.native_id == "Two")
    for other in ("One", "Three"):
        await conn.execute(
            resolution_queue.insert().values(
                subject="work",
                provider_id="a",
                payload_ref=(await conn.execute(item)).scalar_one(),
                candidates=[{"id": str(await _id(conn, works, other)), "reason": "same title"}],
                proposed={},
                created_at=NOW,
            )
        )
    merge = await _merge_works(conn, "One", "Two")
    unrelated = await _merge_works(conn, "One", "Three")
    assert await close_settled_questions(conn, now=LATER) == 2

    await undo_operation(conn, merge, now=LATER)

    # Three is still part of One, so asking about Two and Three would be the same question twice.
    open_items = await conn.execute(
        select(resolution_queue.c.id).where(resolution_queue.c.decided_at.is_(None))
    )
    assert len(open_items.all()) == 1
    await undo_operation(conn, unrelated, now=LATER)
    open_items = await conn.execute(
        select(resolution_queue.c.id).where(resolution_queue.c.decided_at.is_(None))
    )
    assert len(open_items.all()) == 2


# --- Creators -----------------------------------------------------------------------------------


async def test_credits_added_since_a_creator_merge_go_by_media_family(
    conn: AsyncConnection,
) -> None:
    await _sync(conn, "Film", artist="David Lynch")
    await _sync(conn, "Song", artist="David Lynch", media_type=MediaType.TRACK)
    rows = await conn.execute(
        select(works.c.title, work_credits.c.creator_id).join(
            work_credits, work_credits.c.work_id == works.c.id
        )
    )
    by_work = {row.title: row.creator_id for row in rows}
    merge = await merge_creators(
        conn, winner_id=by_work["Film"], loser_ids=[by_work["Song"]], now=NOW
    )

    async def sync_all() -> None:
        for title in ("Film", "Film 2"):
            await _sync(conn, title, artist="David Lynch", at=LATER)
        for title in ("Song", "Song 2"):
            await _sync(conn, title, artist="David Lynch", media_type=MediaType.TRACK, at=LATER)

    await sync_all()
    await undo_operation(conn, merge.id, now=LATER)

    for _ in range(2):
        rows = await conn.execute(
            select(works.c.title, work_credits.c.creator_id).join(
                work_credits, work_credits.c.work_id == works.c.id
            )
        )
        assert sorted((row.title, row.creator_id) for row in rows) == [
            ("Film", by_work["Film"]),
            ("Film 2", by_work["Film"]),
            ("Song", by_work["Song"]),
            ("Song 2", by_work["Song"]),
        ]
        await sync_all()


async def test_a_split_made_after_a_creator_merge_outlives_its_undo(conn: AsyncConnection) -> None:
    await _sync(conn, "One", artist="Kept")
    await _sync(conn, "Two", artist="Retired")
    merge = await _merge_creators(conn, "Kept", "Retired")
    credit = (
        await conn.execute(
            select(work_credits.c.id).where(work_credits.c.work_id == await _id(conn, works, "Two"))
        )
    ).scalar_one()
    split = await split_creator(
        conn,
        creator_id=await _id(conn, creators, "Kept"),
        credit_ids=[credit],
        new_name="Separate",
        now=NOW,
    )

    await undo_operation(conn, merge, now=LATER)
    await _sync(conn, "Two", artist="Retired", at=LATER)
    assert await _credited(conn) == {("One", "Kept"), ("Two", "Separate")}

    await undo_operation(conn, split.id, now=LATER)
    await _sync(conn, "Two", artist="Retired", at=LATER)
    assert await _credited(conn) == {("One", "Kept"), ("Two", "Retired")}


async def test_a_split_can_be_undone_after_its_source_was_merged(conn: AsyncConnection) -> None:
    await _sync(conn, "One", artist="Source")
    await _sync(conn, "Two", artist="Source")
    await _sync(conn, "Three", artist="Target")
    credit = (
        await conn.execute(
            select(work_credits.c.id).where(work_credits.c.work_id == await _id(conn, works, "Two"))
        )
    ).scalar_one()
    split = await split_creator(
        conn,
        creator_id=await _id(conn, creators, "Source"),
        credit_ids=[credit],
        new_name="Separate",
        now=NOW,
    )
    await _merge_creators(conn, "Target", "Source")

    await undo_operation(conn, split.id, now=LATER)

    assert await _credited(conn) == {("One", "Target"), ("Two", "Target"), ("Three", "Target")}
    row = (await conn.execute(select(work_credits).where(work_credits.c.id == credit))).one()
    assert (row.manual_from_creator_id, row.link_confidence) == (None, "matched")


async def test_a_split_of_a_split_can_be_undone_in_either_order(conn: AsyncConnection) -> None:
    await _sync(conn, "One", artist="Source")
    credit = (await conn.execute(select(work_credits.c.id))).scalar_one()

    async def split(name: str, new_name: str) -> int:
        log = await split_creator(
            conn,
            creator_id=await _id(conn, creators, name),
            credit_ids=[credit],
            new_name=new_name,
            now=NOW,
        )
        return log.id

    outer, inner = await split("Source", "First"), await split("First", "Second")
    await undo_operation(conn, inner, now=LATER)
    await _sync(conn, "One", artist="Source", at=LATER)
    assert await _credited(conn) == {("One", "First")}

    inner = await split("First", "Third")
    await undo_operation(conn, outer, now=LATER)
    assert await _credited(conn) == {("One", "Third")}
    await undo_operation(conn, inner, now=LATER)
    await _sync(conn, "One", artist="Source", at=LATER)
    assert await _credited(conn) == {("One", "Source")}
