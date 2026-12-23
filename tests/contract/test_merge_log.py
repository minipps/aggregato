"""The history of identity decisions, and undoing them, over the HTTP contract."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from aggregato.config import load_config
from aggregato.db.schema import metadata, resolution_queue
from aggregato.db.search import sync_create_search_index
from aggregato.domain.enums import CreatorKind, EntryKind, LoggedPrecision, MediaType, Role
from aggregato.domain.models import (
    NormalizedBatch,
    NormalizedCredit,
    NormalizedEntry,
    NormalizedWork,
    RawRecord,
)
from aggregato.ingest.writer import WriteContext, write_batches
from aggregato.main import create_app

TOKEN = "merge-log-token"
READONLY = "merge-log-readonly"
NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)


@pytest.fixture
async def app(tmp_path: Path) -> FastAPI:
    data = tmp_path / "data"
    data.mkdir()
    config = load_config(
        {
            "AGGREGATO_TOKEN": TOKEN,
            "AGGREGATO_READONLY_TOKEN": READONLY,
            "AGGREGATO_DATA": str(data),
        }
    )
    app = create_app(config, run_migrations=False)
    async with app.state.engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        await connection.run_sync(sync_create_search_index)
    return app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx2.AsyncClient]:
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://test/api/v1"
        ) as value,
    ):
        value.headers["Authorization"] = f"Bearer {TOKEN}"
        yield value


async def _sync(app: FastAPI, *titles: str, days: int = 0) -> None:
    """A provider reports one play of each title, by an artist of the same name."""
    now = NOW + timedelta(days=days)
    records = [
        (
            RawRecord(native_id=title, payload={}),
            NormalizedBatch(
                work=NormalizedWork(media_type=MediaType.TRACK, title=title),
                entries=[
                    NormalizedEntry(
                        kind=EntryKind.LISTEN,
                        logged_at=NOW,
                        logged_precision=LoggedPrecision.EXACT,
                        native_id=title,
                    )
                ],
                credits=[
                    NormalizedCredit(
                        creator_name=f"{title} Band",
                        creator_kind=CreatorKind.GROUP,
                        role=Role.PERFORMER,
                        role_raw="artist",
                        position=0,
                    )
                ],
            ),
        )
        for title in titles
    ]
    async with app.state.engine.begin() as conn:
        counts = await write_batches(
            conn,
            WriteContext(provider_id="a", sync_run_id=1, schema_version=1, now=now),
            records,
        )
    assert counts.failed == 0


async def _ids(client: httpx2.AsyncClient, kind: str) -> dict[str, str]:
    label = "title" if kind == "works" else "name"
    return {item[label]: item["id"] for item in (await client.get(f"/{kind}")).json()["items"]}


async def _merge(client: httpx2.AsyncClient, kind: str, winner: str, loser: str) -> dict[str, Any]:
    ids = await _ids(client, kind)
    response = await client.post(f"/{kind}/{ids[winner]}/merge", json={"loser_ids": [ids[loser]]})
    assert response.status_code == 200, response.text
    return response.json()


async def _ask(app: FastAPI, client: httpx2.AsyncClient, source: str, candidate: str) -> int:
    ids = await _ids(client, "creators")
    async with app.state.engine.begin() as conn:
        return (
            await conn.execute(
                resolution_queue.insert()
                .values(
                    subject="creator",
                    provider_id="a",
                    candidates=[{"id": ids[candidate], "reason": "same name"}],
                    proposed={"creator_id": ids[source], "name": source},
                    created_at=NOW,
                )
                .returning(resolution_queue.c.id)
            )
        ).scalar_one()


@pytest.mark.parametrize(("kind", "suffix"), [("works", ""), ("creators", " Band")])
async def test_a_merge_can_be_undone_after_the_next_sync(
    app: FastAPI, client: httpx2.AsyncClient, kind: str, suffix: str
) -> None:
    await _sync(app, "One", "Two")
    before = await _ids(client, kind)
    log = await _merge(client, kind, f"One{suffix}", f"Two{suffix}")
    await _sync(app, "One", "Two", days=1)

    undone = await client.post(log["undo_url"].removeprefix("/api/v1"))

    assert undone.status_code == 200, undone.text
    assert await _ids(client, kind) == before


@pytest.mark.parametrize("decision", ["ignored", "created", "split"])
async def test_a_decision_to_keep_creators_apart_can_be_undone(
    app: FastAPI, client: httpx2.AsyncClient, decision: str
) -> None:
    await _sync(app, "One", "Two")
    question = await _ask(app, client, "One Band", "Two Band")
    log = (
        await client.post(f"/resolution-queue/{question}/decide", json={"decision": decision})
    ).json()
    assert (await client.get("/resolution-queue")).json()["items"] == []

    undone = await client.post(f"/merge-log/{log['id']}/undo")

    assert undone.status_code == 200, undone.text
    assert [item["id"] for item in (await client.get("/resolution-queue")).json()["items"]] == [
        question
    ]


async def test_a_refused_undo_says_why_and_changes_nothing(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _sync(app, "One", "Two", "Three")
    first = await _merge(client, "works", "One", "Two")
    second = await _merge(client, "works", "Three", "One")

    refused = await client.post(f"/merge-log/{first['id']}/undo")
    assert refused.status_code == 409
    assert "Undo that merge first" in refused.json()["detail"]
    assert (await client.get("/merge-log")).json()["items"][1]["undone_at"] is None

    for log in (second, first):
        assert (await client.post(f"/merge-log/{log['id']}/undo")).status_code == 200
    repeated = await client.post(f"/merge-log/{first['id']}/undo")
    assert repeated.status_code == 409
    assert "already" in repeated.json()["detail"]
    assert (await client.post("/merge-log/999/undo")).status_code == 404


async def test_the_history_names_each_operation_and_what_became_of_it(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _sync(app, "One", "Two")
    merge = await _merge(client, "works", "One", "Two")
    assert (merge["winner_name"], merge["other_names"]) == ("One", ["Two"])
    ids = await _ids(client, "creators")
    credits = (await client.get(f"/creators/{ids['One Band']}")).json()["credits_by_role"]
    split = await client.post(
        f"/creators/{ids['One Band']}/split",
        json={"credit_ids": [credits["performer"][0]["id"]], "new_name": "Solo"},
    )
    assert split.status_code == 200, split.text
    question = await _ask(app, client, "One Band", "Two Band")
    await client.post(f"/resolution-queue/{question}/decide", json={"decision": "ignored"})
    await client.post(f"/merge-log/{merge['id']}/undo")

    history = (await client.get("/merge-log")).json()["items"]

    assert [
        (item["subject"], item["operation"], item["winner_name"], item["other_names"])
        for item in history
    ] == [
        ("creator", "merge", "One Band", ["Two Band"]),
        ("creator", "split", "Solo", ["One Band"]),
        ("work", "merge", "One", ["Two"]),
    ]
    assert [item["decision"] for item in history] == ["ignored", None, None]
    assert [item["undone_at"] is not None for item in history] == [False, False, True]
    assert all(
        datetime.fromisoformat(value).tzinfo is not None
        for item in history
        for value in (item["performed_at"], item["undone_at"])
        if value
    )
    works_only = (await client.get("/merge-log", params={"subject": "work"})).json()["items"]
    assert [item["id"] for item in works_only] == [merge["id"]]


async def test_the_history_pages_without_gaps_and_is_readable_read_only(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _sync(app, *"ABCDE")
    done = [(await _merge(client, "works", "A", loser))["id"] for loser in "BCDE"]
    headers = {"Authorization": f"Bearer {READONLY}"}
    seen: list[int] = []
    params: dict[str, Any] = {"limit": 3}
    while True:
        page = (await client.get("/merge-log", params=params, headers=headers)).json()
        seen += [item["id"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        params["cursor"] = page["next_cursor"]

    assert seen == done[::-1]
    assert (await client.post(f"/merge-log/{done[-1]}/undo", headers=headers)).status_code == 403
