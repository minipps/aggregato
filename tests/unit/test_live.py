"""Every open page watches the same rows, so they share the reading, but not each other's fate."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from pydantic import BaseModel

from aggregato.api.live import LiveSnapshots


class Snapshot(BaseModel):
    generated_at: int = 0
    value: str


class FakeSocket:
    """Records what is sent, and disconnects when told to."""

    def __init__(self) -> None:
        self.sent: asyncio.Queue[str] = asyncio.Queue()
        self.closed = asyncio.Event()

    async def accept(self) -> None:
        return None

    async def receive(self) -> dict[str, Any]:
        await self.closed.wait()
        return {"type": "websocket.disconnect"}

    async def send_text(self, text: str) -> None:
        self.sent.put_nowait(json.loads(text)["value"])


class Source:
    """A database whose every read waits for the test to say what is in it."""

    def __init__(self) -> None:
        self.states: asyncio.Queue[Snapshot | Exception] = asyncio.Queue()
        self.reads = 0

    async def read(self) -> Snapshot:
        self.reads += 1
        state = await self.states.get()
        if isinstance(state, Exception):
            raise state
        return state


def _open(
    live: LiveSnapshots, source: Source, key: str = "sync"
) -> tuple[FakeSocket, asyncio.Task[None]]:
    socket = FakeSocket()
    return socket, asyncio.create_task(live.stream(socket, key, source.read))


async def test_pages_watching_the_same_thing_share_one_read() -> None:
    live, source = LiveSnapshots(interval_seconds=0), Source()
    watchers = [_open(live, source) for _ in range(3)]
    source.states.put_nowait(Snapshot(value="first"))
    assert [await socket.sent.get() for socket, _ in watchers] == ["first"] * 3

    source.states.put_nowait(Snapshot(value="second"))
    assert [await socket.sent.get() for socket, _ in watchers] == ["second"] * 3

    # Two that were answered and at most one that is waiting, not three times as many.
    assert source.reads <= 3
    for socket, task in watchers:
        socket.closed.set()
        await task


async def test_a_page_opened_later_gets_the_current_state_at_once() -> None:
    live, source = LiveSnapshots(interval_seconds=0), Source()
    early, early_task = _open(live, source)
    source.states.put_nowait(Snapshot(value="current"))
    assert await early.sent.get() == "current"

    late, late_task = _open(live, source)
    assert await late.sent.get() == "current"

    early.closed.set()
    await early_task
    source.states.put_nowait(Snapshot(value="next"))
    assert await late.sent.get() == "next"
    late.closed.set()
    await late_task


async def test_only_a_real_change_is_sent() -> None:
    live, source = LiveSnapshots(interval_seconds=0), Source()
    socket, task = _open(live, source)
    for number, value in enumerate(("same", "same", "different")):
        source.states.put_nowait(Snapshot(generated_at=number, value=value))
    assert [await socket.sent.get(), await socket.sent.get()] == ["same", "different"]
    socket.closed.set()
    await task


async def test_reading_stops_with_the_last_page() -> None:
    live, source = LiveSnapshots(interval_seconds=0), Source()
    socket, task = _open(live, source)
    source.states.put_nowait(Snapshot(value="first"))
    await socket.sent.get()
    socket.closed.set()
    await task
    reads = source.reads

    source.states.put_nowait(Snapshot(value="nobody reads this"))
    for _ in range(5):
        await asyncio.sleep(0)

    assert source.reads == reads
    assert source.states.qsize() == 1


async def test_different_viewers_never_share_a_snapshot() -> None:
    live, operator, guest = LiveSnapshots(interval_seconds=0), Source(), Source()
    first, first_task = _open(live, operator, "operator")
    second, second_task = _open(live, guest, "guest")
    operator.states.put_nowait(Snapshot(value="private"))
    guest.states.put_nowait(Snapshot(value="public"))
    assert (await first.sent.get(), await second.sent.get()) == ("private", "public")
    for socket, task in ((first, first_task), (second, second_task)):
        socket.closed.set()
        await task


async def test_a_failed_read_ends_the_sockets_and_the_next_one_starts_over() -> None:
    live, source = LiveSnapshots(interval_seconds=0), Source()
    watchers = [_open(live, source) for _ in range(2)]
    source.states.put_nowait(ValueError("database is locked"))
    for _, task in watchers:
        with pytest.raises(ValueError, match="locked"):
            await task

    socket, task = _open(live, source)
    source.states.put_nowait(Snapshot(value="recovered"))
    assert await socket.sent.get() == "recovered"
    socket.closed.set()
    await task
