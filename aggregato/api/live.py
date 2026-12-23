"""Push database-backed snapshots to websockets, reading each one once however many are open.

The API and the worker are separate processes, so a snapshot comes from polling the durable rows
rather than from an in-memory event bus. That way a reconnect always gets the complete current
state, and a worker restart cannot strand a page in an invented one.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Hashable

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel

POLL_INTERVAL_SECONDS = 0.5


class LiveSnapshots:
    """The snapshots somebody is watching, each polled by one task while it has a watcher."""

    def __init__(self, *, interval_seconds: float = POLL_INTERVAL_SECONDS) -> None:
        self._interval = interval_seconds
        self._feeds: dict[Hashable, _Feed] = {}

    async def stream(
        self, websocket: WebSocket, key: Hashable, read: Callable[[], Awaitable[BaseModel]]
    ) -> None:
        """Accept an authenticated socket and send it the snapshot, then again on every change.

        Args:
            websocket: The socket. The caller has already authenticated it.
            key: What is being watched. Sockets with equal keys share one poll, so the key must
                name everything ``read`` depends on, including what the viewer may see.
            read: Reads the current snapshot. A change of ``generated_at`` alone is not a change.

        Returns when the client disconnects. An error from ``read`` ends every socket sharing it;
        clients reconnect, which starts over.
        """
        await websocket.accept()
        feed = self._feeds.get(key)
        if feed is None:
            feed = self._feeds[key] = _Feed()
            feed.poll = asyncio.create_task(self._poll(key, feed, read))
        feed.watchers += 1
        closed = asyncio.create_task(_until_closed(websocket))
        sent = 0
        try:
            while True:
                changed = asyncio.create_task(feed.after(sent))
                await asyncio.wait({closed, changed}, return_when=asyncio.FIRST_COMPLETED)
                if closed.done():
                    changed.cancel()
                    await asyncio.gather(changed, return_exceptions=True)
                    return
                sent, text = changed.result()
                await websocket.send_text(text)
        except (WebSocketDisconnect, RuntimeError, ConnectionError):
            return
        finally:
            closed.cancel()
            feed.watchers -= 1
            if feed.watchers == 0:
                self._forget(key, feed)
                feed.poll.cancel()

    async def _poll(
        self, key: Hashable, feed: _Feed, read: Callable[[], Awaitable[BaseModel]]
    ) -> None:
        previous: str | None = None
        while True:
            try:
                snapshot = await read()
            except Exception as exc:
                # Whoever connects from now on gets a new attempt, not this error.
                self._forget(key, feed)
                await feed.fail(exc)
                return
            state = _json(snapshot, exclude={"generated_at"})
            if state != previous:
                previous = state
                await feed.publish(_json(snapshot))
            await asyncio.sleep(self._interval)

    def _forget(self, key: Hashable, feed: _Feed) -> None:
        if self._feeds.get(key) is feed:
            del self._feeds[key]


class _Feed:
    """The latest version of one snapshot, and a way to wait for the next."""

    poll: asyncio.Task[None]

    def __init__(self) -> None:
        self.watchers = 0
        self._version = 0
        self._text = ""
        self._error: Exception | None = None
        self._changed = asyncio.Condition()

    async def publish(self, text: str) -> None:
        async with self._changed:
            self._version += 1
            self._text = text
            self._changed.notify_all()

    async def fail(self, error: Exception) -> None:
        async with self._changed:
            self._error = error
            self._changed.notify_all()

    async def after(self, version: int) -> tuple[int, str]:
        """Wait for a version newer than ``version``. A slow reader skips to the latest one."""
        async with self._changed:
            await self._changed.wait_for(lambda: self._version > version or self._error is not None)
            if self._error is not None:
                raise self._error
            return self._version, self._text


async def _until_closed(websocket: WebSocket) -> None:
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


def _json(snapshot: BaseModel, *, exclude: set[str] | None = None) -> str:
    return json.dumps(
        snapshot.model_dump(mode="json", exclude=exclude), separators=(",", ":"), sort_keys=True
    )
