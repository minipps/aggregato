"""Contract smoke tests for the  log resources ."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from aggregato.config import load_config
from aggregato.db.schema import metadata
from aggregato.db.search import sync_create_search_index
from aggregato.domain.enums import EntryKind, LoggedPrecision, MediaType
from aggregato.domain.models import NormalizedBatch, NormalizedEntry, NormalizedWork, RawRecord
from aggregato.ingest.writer import WriteContext, write_batches
from aggregato.main import create_app

TOKEN = "log-contract-token"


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


@pytest.mark.parametrize("path", ["/entries", "/works", "/opinions"])
async def test_log_collections_have_the_contract_page_shape(
    client: httpx2.AsyncClient, path: str
) -> None:
    response = await client.get(f"/api/v1{path}")
    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None}


async def test_log_resources_require_authentication(client: httpx2.AsyncClient) -> None:
    response = await client.get("/api/v1/entries", headers={"Authorization": ""})
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"


async def test_unknown_work_is_a_problem_detail(client: httpx2.AsyncClient) -> None:
    response = await client.get("/api/v1/works/not-a-uuid")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


async def test_deleting_an_entry_removes_it_from_the_log(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    record = RawRecord(native_id="diary-1", payload={"id": "diary-1"})
    batch = NormalizedBatch(
        work=NormalizedWork(media_type=MediaType.FILM, title="Out of Time"),
        entries=[
            NormalizedEntry(
                kind=EntryKind.WATCH,
                logged_at=datetime(2026, 12, 6, tzinfo=UTC),
                logged_precision=LoggedPrecision.DAY,
                native_id="diary-1",
            )
        ],
    )
    async with app.state.engine.begin() as conn:
        context = WriteContext(
            provider_id="fixture", sync_run_id=1, schema_version=1, now=datetime.now(UTC)
        )
        await write_batches(conn, context, [(record, batch)])
    [entry] = (await client.get("/api/v1/entries")).json()["items"]

    assert (await client.delete(f"/api/v1/entries/{entry['id']}")).status_code == 204
    assert (await client.get("/api/v1/entries")).json()["items"] == []
    missing = await client.delete("/api/v1/entries/999999")
    assert missing.status_code == 404
    assert missing.headers["content-type"] == "application/problem+json"


@pytest.mark.parametrize("path", ["/entries", "/works/not-a-uuid", "/auth/session"])
async def test_api_responses_are_never_stored_by_a_shared_cache(
    client: httpx2.AsyncClient, path: str
) -> None:
    # Success, problem, and unauthenticated answers alike: a CDN in front of the instance must not
    # replay one credential's response to another requester.
    assert (await client.get(f"/api/v1{path}")).headers["cache-control"] == "no-store"
    unauthenticated = await client.get(f"/api/v1{path}", headers={"Authorization": ""})
    assert unauthenticated.headers["cache-control"] == "no-store"


async def test_cached_images_keep_their_own_cache_policy(client: httpx2.AsyncClient) -> None:
    response = await client.get(f"/api/v1/media/image/{'0' * 64}")
    assert response.headers["cache-control"] == "no-store"  # the placeholder is never cached
