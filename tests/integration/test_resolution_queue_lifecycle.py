"""An open identity question stays open until it is answered or stops being a question."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from aggregato.config import Config, load_config
from aggregato.db.engine import create_engine
from aggregato.db.schema import (
    metadata,
    provider_items,
    provider_state,
    providers,
    resolution_queue,
)
from aggregato.db.search import create_search_index
from aggregato.domain.enums import FetchMode
from aggregato.ingest.merge import merge_works
from aggregato.sync.lifecycle import RunPlan
from aggregato.sync.run import run_once
from tests.conftest import FrozenClock

NOW = datetime(2026, 3, 1, tzinfo=UTC)
FIXTURE = (Path(__file__).parent.parent / "fixtures/fixture/log-two-pages.jsonl").resolve()


@pytest.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'queue.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
        await create_search_index(conn)
        await conn.execute(
            providers.insert().values(
                id="fixture",
                enabled=True,
                status="idle",
                acquisition="export",
                schema_version=1,
                reviewed=True,
                config={},
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await conn.execute(
            provider_state.insert().values(
                provider_id="fixture",
                effective_interval_seconds=3600,
                consecutive_failures=0,
                retry_step=0,
                kv={},
            )
        )
    try:
        yield engine
    finally:
        await engine.dispose()


def _config() -> Config:
    return load_config(
        {"AGGREGATO_TOKEN": "queue", "AGGREGATO_DATA": "./data"},
        db_overrides={"providers": {"fixture": {"path": str(FIXTURE)}}},
    )


async def _sync(engine: AsyncEngine, clock: FrozenClock, mode: FetchMode = FetchMode.FULL) -> None:
    await run_once(
        engine,
        _config(),
        RunPlan(
            provider_id="fixture",
            mode=mode,
            cursor=None,
            retry_step=0,
            consecutive_failures=0,
            interval_seconds=3600,
        ),
        clock=clock,
    )
    clock.advance(timedelta(hours=1))


async def _ask(engine: AsyncEngine, payload_ref: int, candidate: uuid.UUID, **values: Any) -> int:
    async with engine.begin() as conn:
        return (
            await conn.execute(
                resolution_queue.insert()
                .values(
                    subject="work",
                    provider_id="fixture",
                    payload_ref=payload_ref,
                    candidates=[{"id": str(candidate), "reason": "same title and year"}],
                    proposed={},
                    created_at=NOW,
                    suggestion_kind="ambiguous_title_year",
                    **values,
                )
                .returning(resolution_queue.c.id)
            )
        ).scalar_one()


async def _queue(engine: AsyncEngine) -> dict[int, tuple[bool, str | None]]:
    """Whether each row is still open, and the decision recorded on it."""
    async with engine.connect() as conn:
        rows = await conn.execute(select(resolution_queue))
        return {row.id: (row.decided_at is None, row.decision) for row in rows}


async def _two_items(engine: AsyncEngine) -> list[Any]:
    """Two of the fixture's provider items that belong to different works."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            select(provider_items.c.id, provider_items.c.work_id).order_by(provider_items.c.id)
        )
        by_work = {row.work_id: row for row in rows}
    return list(by_work.values())[:2]


@pytest.mark.parametrize("mode", [FetchMode.FULL, FetchMode.INCREMENTAL])
async def test_a_resync_leaves_an_unanswered_question_open(
    engine: AsyncEngine, mode: FetchMode
) -> None:
    clock = FrozenClock(NOW)
    await _sync(engine, clock)
    first, second = await _two_items(engine)
    question = await _ask(engine, first.id, second.work_id)

    await _sync(engine, clock, mode)
    await _sync(engine, clock, mode)

    assert await _queue(engine) == {question: (True, None)}


async def test_a_question_about_works_since_merged_is_closed_without_a_decision(
    engine: AsyncEngine,
) -> None:
    clock = FrozenClock(NOW)
    await _sync(engine, clock)
    first, second = await _two_items(engine)
    question = await _ask(engine, first.id, second.work_id)
    async with engine.begin() as conn:
        await merge_works(
            conn, winner_id=second.work_id, loser_ids=[first.work_id], now=clock.now()
        )

    await _sync(engine, clock)

    # Closed, but not recorded as something the operator decided.
    assert await _queue(engine) == {question: (False, None)}


async def test_a_question_whose_candidate_no_longer_exists_is_closed(engine: AsyncEngine) -> None:
    clock = FrozenClock(NOW)
    await _sync(engine, clock)
    first, second = await _two_items(engine)
    gone = await _ask(engine, first.id, uuid.uuid4())
    kept = await _ask(engine, first.id, second.work_id)

    await _sync(engine, clock)

    assert await _queue(engine) == {gone: (False, None), kept: (True, None)}


async def test_the_same_question_is_kept_once_whichever_side_asked_it(engine: AsyncEngine) -> None:
    clock = FrozenClock(NOW)
    await _sync(engine, clock)
    first, second = await _two_items(engine)
    original = await _ask(engine, first.id, second.work_id)
    repeated = await _ask(engine, first.id, second.work_id)
    mirrored = await _ask(engine, second.id, first.work_id)

    await _sync(engine, clock)

    assert await _queue(engine) == {
        original: (True, None),
        repeated: (False, None),
        mirrored: (False, None),
    }


async def test_a_question_the_operator_already_answered_is_not_left_open(
    engine: AsyncEngine,
) -> None:
    clock = FrozenClock(NOW)
    await _sync(engine, clock)
    first, second = await _two_items(engine)
    answered = await _ask(
        engine, first.id, second.work_id, decision="created", decided_at=clock.now()
    )
    asked_again = await _ask(engine, first.id, second.work_id)

    await _sync(engine, clock)

    assert await _queue(engine) == {answered: (False, "created"), asked_again: (False, None)}


async def test_a_closed_question_without_a_decision_does_not_answer_a_new_one(
    engine: AsyncEngine,
) -> None:
    clock = FrozenClock(NOW)
    await _sync(engine, clock)
    first, second = await _two_items(engine)
    retired = await _ask(engine, first.id, second.work_id, decided_at=clock.now())
    question = await _ask(engine, first.id, second.work_id)

    await _sync(engine, clock)

    assert await _queue(engine) == {retired: (False, None), question: (True, None)}
