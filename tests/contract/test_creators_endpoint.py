"""Creator search and counts over the HTTP contract."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import event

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

TOKEN = "creators-contract-token"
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
            transport=httpx2.ASGITransport(app=app), base_url="http://test"
        ) as value,
    ):
        value.headers["Authorization"] = f"Bearer {TOKEN}"
        yield value


async def _log(app: FastAPI, provider: str, work: str, *credits: tuple[str, Role]) -> None:
    """One provider logs one watch of ``work`` at the same moment as every other provider."""
    batch = NormalizedBatch(
        work=NormalizedWork(media_type=MediaType.FILM, title=work),
        entries=[
            NormalizedEntry(
                kind=EntryKind.WATCH,
                logged_at=NOW,
                logged_precision=LoggedPrecision.DAY,
                native_id=work,
            )
        ],
        credits=[
            NormalizedCredit(
                creator_name=name,
                creator_kind=CreatorKind.PERSON,
                role=role,
                role_raw=str(role),
                position=position,
            )
            for position, (name, role) in enumerate(credits)
        ],
        external_ids=[
            NormalizedExternalId(namespace="imdb", value=work, confidence=Confidence.ASSERTED)
        ],
    )
    async with app.state.engine.begin() as conn:
        counts = await write_batches(
            conn,
            WriteContext(provider_id=provider, sync_run_id=1, schema_version=1, now=NOW),
            [(RawRecord(native_id=work, payload={}), batch)],
        )
    assert counts.failed == 0


async def _names(client: httpx2.AsyncClient, q: str) -> list[str]:
    response = await client.get("/api/v1/creators", params={"q": q})
    assert response.status_code == 200
    return sorted(item["name"] for item in response.json()["items"])


@pytest.mark.parametrize("q", ["Björk", "bjork", "BJÖ", "björk"])
async def test_search_ignores_accents_and_case(
    app: FastAPI, client: httpx2.AsyncClient, q: str
) -> None:
    await _log(app, "a", "tt1", ("Björk", Role.WRITER), ("Lars von Trier", Role.DIRECTOR))
    assert await _names(client, q) == ["Björk"]


@pytest.mark.parametrize("q", ["The Beatles", "beatles", "the beat", "The"])
async def test_search_matches_with_or_without_a_leading_article(
    app: FastAPI, client: httpx2.AsyncClient, q: str
) -> None:
    await _log(app, "a", "tt1", ("The Beatles", Role.PERFORMER), ("Portishead", Role.PERFORMER))
    assert await _names(client, q) == ["The Beatles"]


@pytest.mark.parametrize("q", ["%", "_", "..."])
async def test_punctuation_is_searched_for_rather_than_matching_everyone(
    app: FastAPI, client: httpx2.AsyncClient, q: str
) -> None:
    await _log(app, "a", "tt1", ("Portishead", Role.PERFORMER))
    assert await _names(client, q) == []


async def test_a_merged_creator_is_found_under_either_name(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _log(app, "a", "tt1", ("Prince", Role.PERFORMER), ("The Artist", Role.WRITER))
    ids = {
        item["name"]: item["id"] for item in (await client.get("/api/v1/creators")).json()["items"]
    }
    merged = await client.post(
        f"/api/v1/creators/{ids['Prince']}/merge", json={"loser_ids": [ids["The Artist"]]}
    )
    assert merged.status_code == 200

    assert await _names(client, "the artist") == ["Prince"]


async def test_one_logged_event_counts_once_for_each_creator(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    """Two roles and two providers describe one viewing, so it is one, not four."""
    credits = (("Agnès Varda", Role.DIRECTOR), ("Agnès Varda", Role.WRITER))
    await _log(app, "a", "tt1", *credits)
    await _log(app, "b", "tt1", *credits)
    await _log(app, "a", "tt2", ("Agnès Varda", Role.DIRECTOR))

    listed = (await client.get("/api/v1/creators")).json()["items"]
    detail = (await client.get(f"/api/v1/creators/{listed[0]['id']}")).json()
    top = (await client.get("/api/v1/stats/top", params={"group": "creator"})).json()["items"]

    assert [item["logged_count"] for item in listed] == [2]
    assert detail["logged_count"] == 2
    assert [item["count"] for item in top] == [2]


async def test_listing_creators_does_not_query_once_per_creator(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    statements: list[str] = []
    event.listen(
        app.state.engine.sync_engine,
        "before_cursor_execute",
        lambda _conn, _cursor, statement, *_: statements.append(statement),
    )
    await _log(app, "a", "tt1", ("One", Role.DIRECTOR))
    statements.clear()
    await client.get("/api/v1/creators")
    for_one = len(statements)
    await _log(app, "a", "tt2", *[(f"Person {n}", Role.OTHER) for n in range(20)])
    statements.clear()
    page = await client.get("/api/v1/creators")

    assert len(page.json()["items"]) == 21
    assert len(statements) == for_one
