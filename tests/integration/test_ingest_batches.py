"""A run writes in short transactions, so it neither blocks other writers nor loses its progress."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from aggregato.db.engine import create_engine, transaction, write_transaction
from aggregato.db.schema import metadata, settings, sync_runs, works
from aggregato.db.search import create_search_index
from aggregato.domain.enums import FetchMode, MediaType, RunStatus
from aggregato.domain.models import NormalizedBatch, NormalizedWork, RawRecord
from aggregato.providers.registry import discover_providers
from aggregato.sync import write
from aggregato.sync.lifecycle import OpenRun, RunPlan
from aggregato.sync.runner import RunOutcome

NOW = datetime(2026, 9, 1, 12, tzinfo=UTC)
PROVIDER = next(item for item in discover_providers() if item.id == "fixture")


@pytest.fixture
async def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncEngine]:
    monkeypatch.setattr(write, "INGEST_BATCH_RECORDS", 2)
    monkeypatch.setattr(write, "_SQLITE_WRITE_GAP_SECONDS", 0)
    value = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'aggregato.db'}")
    async with value.begin() as conn:
        await conn.run_sync(metadata.create_all)
        await create_search_index(conn)
        for run_id in (1, 2):
            await conn.execute(
                sync_runs.insert().values(
                    id=run_id,
                    provider_id="fixture",
                    lineage_id=uuid.uuid4(),
                    attempt=1,
                    mode=str(FetchMode.FULL),
                    status=str(RunStatus.RUNNING),
                    started_at=NOW,
                )
            )
    try:
        yield value
    finally:
        await value.dispose()


def _outcome(prefix: str, count: int) -> RunOutcome:
    return RunOutcome(
        status=RunStatus.SUCCESS,
        records=[
            (
                RawRecord(native_id=f"{prefix}-{number}", payload={"id": number}),
                NormalizedBatch(
                    work=NormalizedWork(media_type=MediaType.FILM, title=f"{prefix} {number}")
                ),
            )
            for number in range(count)
        ],
    )


def _run(run_id: int) -> OpenRun:
    plan = RunPlan(provider_id="fixture", mode=FetchMode.FULL, interval_seconds=3600)
    return OpenRun(id=run_id, plan=plan, lineage_id=uuid.uuid4(), started_at=NOW)


async def _ignore(_written: int, _failed: int) -> None:
    return None


async def _works(engine: AsyncEngine) -> int:
    async with transaction(engine) as conn:
        return int(await conn.scalar(select(func.count()).select_from(works)) or 0)


async def test_an_interrupted_run_keeps_its_finished_batches(engine: AsyncEngine) -> None:
    totals: list[tuple[int, int]] = []

    async def stop_after_the_second(written: int, failed: int) -> None:
        totals.append((written, failed))
        if len(totals) == 3:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await write.ingest_outcome(
            engine, PROVIDER, _run(1), _outcome("Film", 7), on_commit=stop_after_the_second
        )

    assert totals == [(0, 0), (2, 0), (4, 0)]
    assert await _works(engine) == 4
    # The next run reads the same records again, because the cursor never advanced. It only has to
    # write those that are missing.
    assert await write.ingest_outcome(
        engine, PROVIDER, _run(2), _outcome("Film", 7), on_commit=_ignore
    ) == (3, 0)
    assert await _works(engine) == 7


async def test_others_can_write_between_two_batches(engine: AsyncEngine) -> None:
    async def save_a_setting(written: int, _failed: int) -> None:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("PRAGMA busy_timeout=0")
            await conn.execute(
                settings.insert().values(key=f"after-{written}", value=1, updated_at=NOW)
            )
            await conn.commit()

    await write.ingest_outcome(
        engine, PROVIDER, _run(1), _outcome("Film", 5), on_commit=save_a_setting
    )

    async with transaction(engine) as conn:
        saved = set(await conn.scalars(select(settings.c.key)))
    assert saved == {"after-0", "after-2", "after-4", "after-5"}


async def test_runs_that_finish_downloading_together_write_in_turn(engine: AsyncEngine) -> None:
    order: list[str] = []

    async def run(name: str, run_id: int) -> None:
        async def note(_written: int, _failed: int) -> None:
            order.append(name)
            await asyncio.sleep(0)

        await write.ingest_outcome(
            engine, PROVIDER, _run(run_id), _outcome(name, 6), on_commit=note
        )

    await asyncio.gather(run("First", 1), run("Second", 2))

    assert order == ["First"] * 4 + ["Second"] * 4
    assert await _works(engine) == 12


async def test_a_write_transaction_is_one_transaction_despite_savepoints(
    engine: AsyncEngine,
) -> None:
    async def write_then_fail() -> None:
        async with write_transaction(engine) as conn:
            savepoint = await conn.begin_nested()
            await conn.execute(settings.insert().values(key="draft", value=1, updated_at=NOW))
            await savepoint.commit()
            async with engine.connect() as other:
                await other.exec_driver_sql("PRAGMA busy_timeout=0")
                with pytest.raises(OperationalError, match="locked"):
                    await other.execute(
                        settings.insert().values(key="other", value=1, updated_at=NOW)
                    )
            raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        await write_then_fail()

    async with transaction(engine) as conn:
        assert (await conn.execute(select(settings.c.key))).all() == []
