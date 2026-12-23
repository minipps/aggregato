"""The cost of a sync must not grow with the archive, nor with what has not changed."""

from __future__ import annotations

import statistics
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from aggregato.db.engine import create_engine, transaction
from aggregato.db.schema import entries, metadata, provider_items, works
from aggregato.db.search import SearchKind, sync_create_search_index
from aggregato.domain.enums import CreatorKind, EntryKind, LoggedPrecision, MediaType, Role
from aggregato.domain.models import (
    NormalizedBatch,
    NormalizedCredit,
    NormalizedEntry,
    NormalizedWork,
    RawRecord,
)
from aggregato.ingest.writer import WriteContext, write_batches

pytestmark = pytest.mark.bench

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
RECORDS = 200
ROUNDS = 5


def _records(first: int) -> list[tuple[RawRecord, NormalizedBatch]]:
    return [
        (
            RawRecord(native_id=f"new-{number}", payload={"id": number}),
            NormalizedBatch(
                work=NormalizedWork(media_type=MediaType.FILM, title=f"New title {number}"),
                entries=[
                    NormalizedEntry(
                        kind=EntryKind.WATCH,
                        logged_at=NOW,
                        logged_precision=LoggedPrecision.EXACT,
                        native_id=f"new-event-{number}",
                    )
                ],
                credits=[
                    NormalizedCredit(
                        creator_name=f"Director {number % 50}",
                        creator_kind=CreatorKind.PERSON,
                        role=Role.DIRECTOR,
                        role_raw="Director",
                        position=0,
                    )
                ],
            ),
        )
        for number in range(first, first + RECORDS)
    ]


async def _milliseconds_per_record(database: Path, archived: int) -> float:
    """The median cost of writing new records to an archive of ``archived`` works."""
    engine = create_engine(f"sqlite+aiosqlite:///{database}")
    ids = [uuid.uuid4() for _ in range(archived)]
    try:
        async with transaction(engine) as conn:
            await conn.run_sync(metadata.create_all)
            await conn.run_sync(sync_create_search_index)
            await conn.execute(
                works.insert(),
                [
                    {
                        "id": work_id,
                        "media_type": "film",
                        "title": f"Archived title {number}",
                        "sort_title": f"archived title {number}",
                        "metadata": {},
                        "created_at": NOW,
                        "updated_at": NOW,
                    }
                    for number, work_id in enumerate(ids)
                ],
            )
            await conn.execute(
                provider_items.insert(),
                [
                    {
                        "id": number + 1,
                        "provider_id": "benchmark",
                        "native_id": f"archived-{number}",
                        "work_id": work_id,
                        "title_as_given": f"Archived title {number}",
                        "raw_payload": {},
                        "schema_version": 1,
                        "first_seen_at": NOW,
                        "last_seen_at": NOW,
                    }
                    for number, work_id in enumerate(ids)
                ],
            )
            await conn.execute(
                entries.insert(),
                [
                    {
                        "work_id": work_id,
                        "provider_id": "benchmark",
                        "provider_item_id": number + 1,
                        "native_id": f"archived-event-{number}",
                        "kind": "watch",
                        "logged_at": NOW,
                        "logged_precision": "exact",
                        "metadata": {},
                        "ingested_at": NOW,
                    }
                    for number, work_id in enumerate(ids)
                ],
            )
            rows = [
                {
                    "id": number + 1,
                    "kind": str(SearchKind.WORK_TITLE),
                    "ref_id": str(work_id),
                    "content": f"Archived title {number}",
                }
                for number, work_id in enumerate(ids)
            ]
            await conn.execute(
                text(
                    "INSERT INTO search_documents (id, kind, ref_id) VALUES (:id, :kind, :ref_id)"
                ),
                rows,
            )
            await conn.execute(
                text(
                    "INSERT INTO search_index (rowid, kind, ref_id, content) "
                    "VALUES (:id, :kind, :ref_id, :content)"
                ),
                rows,
            )
        context = WriteContext(
            # Only a rejected record refers to its run, and none is rejected here.
            provider_id="benchmark",
            schema_version=1,
            now=NOW,
            sync_run_id=0,
        )
        costs = []
        for round_number in range(ROUNDS):
            records = _records(round_number * RECORDS)
            started = time.perf_counter()
            async with transaction(engine) as conn:
                counts = await write_batches(conn, context, records)
            costs.append((time.perf_counter() - started) * 1_000 / RECORDS)
            assert counts.written == RECORDS and counts.failed == 0
    finally:
        await engine.dispose()
    return statistics.median(costs)


async def test_writing_costs_the_same_in_a_large_archive(tmp_path: Path) -> None:
    """Fifty times the works may add at most half to the cost of a record."""
    small = await _milliseconds_per_record(tmp_path / "small.db", 1_000)
    large = await _milliseconds_per_record(tmp_path / "large.db", 50_000)
    assert large <= small * 1.5, f"{small:.2f} ms at 1,000 works, {large:.2f} ms at 50,000"


async def test_an_unchanged_record_costs_a_fraction_of_a_new_one(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'resync.db'}")
    context = WriteContext(provider_id="benchmark", schema_version=1, now=NOW, sync_run_id=0)
    costs = []
    try:
        async with transaction(engine) as conn:
            await conn.run_sync(metadata.create_all)
            await conn.run_sync(sync_create_search_index)
        for _ in range(2):
            started = time.perf_counter()
            async with transaction(engine) as conn:
                counts = await write_batches(conn, context, _records(0))
            costs.append(time.perf_counter() - started)
        assert counts.unchanged == RECORDS
    finally:
        await engine.dispose()
    first, again = costs
    assert again * 5 <= first, f"{first * 1_000:.0f} ms to write, {again * 1_000:.0f} ms again"
