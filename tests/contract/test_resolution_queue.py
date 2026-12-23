"""Open match questions describe what they ask about, over the HTTP contract."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from aggregato.config import load_config
from aggregato.db.schema import metadata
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
    NormalizedWork,
    RawRecord,
)
from aggregato.ingest.writer import WriteContext, write_batches
from aggregato.main import create_app

TOKEN = "resolution-queue-token"
NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)


@pytest.fixture
async def app(tmp_path: Path) -> FastAPI:
    data = tmp_path / "data"
    data.mkdir()
    config = load_config({"AGGREGATO_TOKEN": TOKEN, "AGGREGATO_DATA": str(data)})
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


async def _log(
    app: FastAPI,
    provider: str,
    media_type: MediaType,
    title: str,
    creator: str,
    *,
    year: int | None = None,
    tmdb: str | None = None,
) -> None:
    """Have ``provider`` report one work, as a sync does."""
    role = Role.DIRECTOR if media_type is MediaType.FILM else Role.PERFORMER
    native_id = f"{title}-{creator}"
    record = RawRecord(native_id=native_id, payload={})
    batch = NormalizedBatch(
        work=NormalizedWork(
            media_type=media_type,
            title=title,
            release_year=year,
            image_url=f"https://covers.test/{provider}/{creator}.jpg",
        ),
        external_ids=[
            NormalizedExternalId(namespace="tmdb", value=tmdb, confidence=Confidence.ASSERTED)
        ]
        if tmdb
        else [],
        entries=[
            NormalizedEntry(
                kind=EntryKind.WATCH if media_type is MediaType.FILM else EntryKind.LISTEN,
                logged_at=NOW,
                logged_precision=LoggedPrecision.EXACT,
                native_id=native_id,
            )
        ],
        credits=[
            NormalizedCredit(
                creator_name=creator,
                creator_kind=CreatorKind.PERSON,
                role=role,
                role_raw=str(role),
                position=0,
            )
        ],
    )
    async with app.state.engine.begin() as conn:
        counts = await write_batches(
            conn,
            WriteContext(provider_id=provider, sync_run_id=1, schema_version=1, now=NOW),
            [(record, batch)],
        )
    assert counts.failed == 0


async def _questions(client: httpx2.AsyncClient, subject: str) -> list[dict[str, Any]]:
    response = await client.get("/resolution-queue", params={"subject": subject})
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _two_films_of_one_name(app: FastAPI) -> None:
    await _log(app, "a", MediaType.FILM, "Crash", "Cronenberg", year=1996, tmdb="1")
    await _log(app, "a", MediaType.FILM, "Crash", "Someone Else", year=1996, tmdb="2")
    await _log(app, "b", MediaType.FILM, "Crash", "D. Cronenberg", year=1996)


async def test_a_question_about_a_work_describes_it_and_every_candidate(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _two_films_of_one_name(app)

    [question] = await _questions(client, "work")

    assert question["provider_id"] == "b"
    assert question["proposed"]["label"] == "Crash"
    assert [maker["name"] for maker in question["proposed"]["creators"]] == ["D. Cronenberg"]
    assert {
        (item["label"], item["media_type"], item["release_year"], item["creators"][0]["name"])
        for item in question["candidates"]
    } == {("Crash", "film", 1996, "Cronenberg"), ("Crash", "film", 1996, "Someone Else")}
    assert all(item["image"].startswith("") for item in question["candidates"])
    assert all(item["reason"] for item in question["candidates"])
    # Nothing about where a picture came from leaves the server.
    assert "covers.test" not in str(question)


async def test_candidates_merged_since_are_offered_once(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _two_films_of_one_name(app)
    [question] = await _questions(client, "work")
    first, second = (item["id"] for item in question["candidates"])
    merged = await client.post(f"/works/{first}/merge", json={"loser_ids": [second]})
    assert merged.status_code == 200, merged.text

    [question] = await _questions(client, "work")

    assert [item["id"] for item in question["candidates"]] == [first]


async def test_a_question_about_a_creator_says_what_each_is_known_for(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _log(app, "a", MediaType.FILM, "Drive", "Cliff Martinez", year=2011)
    for title in ("Rubber Head", "I Drive", "Bride of Deluxe", "On the Beach"):
        await _log(app, "b", MediaType.TRACK, title, "Cliff Martinez")

    [question] = await _questions(client, "creator")

    assert question["suggestion_kind"] == "cross_family_name"
    assert question["proposed"]["families"] == ["audio"]
    assert question["proposed"]["works"] == ["Rubber Head", "I Drive", "Bride of Deluxe"]
    [candidate] = question["candidates"]
    assert (candidate["label"], candidate["families"], candidate["works"]) == (
        "Cliff Martinez",
        ["screen"],
        ["Drive"],
    )
