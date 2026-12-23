"""A stored time names one instant, whatever its offset and whichever database holds it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import Column, MetaData, Table, func, insert, select
from sqlalchemy.exc import StatementError
from sqlalchemy.ext.asyncio import AsyncEngine

from aggregato.db.engine import create_engine, transaction
from aggregato.db.types import TIMESTAMP

metadata = MetaData()
moments = Table("moments", metadata, Column("at", TIMESTAMP))

AUCKLAND = timezone(timedelta(hours=13))
MORNING = datetime(2026, 3, 2, 9, 30, 15, 250, tzinfo=AUCKLAND)


@pytest.fixture
async def stored(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'moments.db'}")
    async with transaction(engine) as conn:
        await conn.run_sync(metadata.create_all)
        await conn.execute(insert(moments).values(at=MORNING))
    yield engine
    await engine.dispose()


async def test_the_offset_is_converted_rather_than_dropped(stored: AsyncEngine) -> None:
    async with transaction(stored) as conn:
        at = (await conn.execute(select(moments.c.at))).scalar_one()
        latest = (await conn.execute(select(func.max(moments.c.at)))).scalar_one()
    assert at == latest == MORNING
    assert at.tzinfo is UTC
    assert at.isoformat() == "2026-03-01T20:30:15.000250+00:00"


async def test_a_comparison_uses_the_instant_not_the_clock_reading(stored: AsyncEngine) -> None:
    # The same clock reading in UTC is thirteen hours later.
    later = MORNING.replace(tzinfo=UTC)
    async with transaction(stored) as conn:
        count = select(func.count()).select_from(moments)
        assert (await conn.execute(count.where(moments.c.at == MORNING))).scalar_one() == 1
        assert (await conn.execute(count.where(moments.c.at < later))).scalar_one() == 1
        assert (await conn.execute(count.where(moments.c.at >= later))).scalar_one() == 0


async def test_nothing_stays_nothing(stored: AsyncEngine) -> None:
    async with transaction(stored) as conn:
        await conn.execute(insert(moments).values(at=None))
        query = select(moments.c.at).where(moments.c.at.is_(None))
        assert (await conn.execute(query)).scalar_one() is None


async def test_a_time_without_an_offset_is_refused(stored: AsyncEngine) -> None:
    async with transaction(stored) as conn:
        with pytest.raises(StatementError, match="needs an offset"):
            await conn.execute(insert(moments).values(at=MORNING.replace(tzinfo=None)))
