"""One reading logged by two providers is one event in the log, not two.

Regression: after moving a library from Goodreads to Hardcover and merging the duplicate works,
``GET /entries`` listed every book twice — the same read, once per provider.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from aggregato.config import load_config
from aggregato.db.schema import entries, metadata, provider_items, providers, works
from aggregato.main import create_app

TOKEN = "cross-provider-token"
NOW = datetime(2026, 12, 14, tzinfo=UTC)
SHARED = datetime(2026, 7, 9, tzinfo=UTC)

# id → (provider, logged_at). 1 and 3 are one reading seen by both sources; 2 and 4 are rereads
# only one source knows about, on days of their own.
ENTRIES = {
    1: ("goodreads", SHARED),
    2: ("goodreads", datetime(2025, 1, 1, tzinfo=UTC)),
    3: ("hardcover", SHARED),
    4: ("hardcover", datetime(2024, 5, 5, tzinfo=UTC)),
}


@pytest.fixture
async def app(tmp_path: Path) -> FastAPI:
    data = tmp_path / "data"
    data.mkdir()
    app = create_app(
        load_config({"AGGREGATO_TOKEN": TOKEN, "AGGREGATO_DATA": str(data)}), run_migrations=False
    )
    work_id = uuid.uuid4()
    async with app.state.engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
        await conn.execute(
            works.insert(),
            {
                "id": work_id,
                "media_type": "book",
                "title": "Siddhartha",
                "sort_title": "siddhartha",
                "created_at": NOW,
                "updated_at": NOW,
            },
        )
        await conn.execute(
            provider_items.insert(),
            [
                {
                    "id": item_id,
                    "provider_id": provider,
                    "native_id": "book",
                    "work_id": work_id,
                    "title_as_given": "Siddhartha",
                    "raw_payload": {},
                    "schema_version": 1,
                    "first_seen_at": NOW,
                    "last_seen_at": NOW,
                }
                for item_id, provider in ((1, "goodreads"), (2, "hardcover"))
            ],
        )
        await conn.execute(
            entries.insert(),
            [
                {
                    "id": entry_id,
                    "work_id": work_id,
                    "provider_id": provider,
                    "provider_item_id": 1 if provider == "goodreads" else 2,
                    "native_id": f"read-{entry_id}",
                    "kind": "read",
                    "logged_at": logged_at,
                    "logged_precision": "day",
                    "subject_ref": None,
                    "ingested_at": NOW,
                }
                for entry_id, (provider, logged_at) in ENTRIES.items()
            ],
        )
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


async def _ids(client: httpx2.AsyncClient, query: str = "") -> set[int]:
    response = await client.get(f"/api/v1/entries?{query}")
    assert response.status_code == 200
    return {item["id"] for item in response.json()["items"]}


async def test_the_same_reading_from_two_providers_is_listed_once(
    client: httpx2.AsyncClient,
) -> None:
    # Neither provider is enabled, so the first-written copy represents the event; rereads on
    # other days are untouched.
    assert await _ids(client) == {1, 2, 4}


async def test_an_enabled_providers_copy_is_preferred_over_a_disabled_ones(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    """After moving off Goodreads, the provider still syncing should represent the event."""
    async with app.state.engine.begin() as conn:
        await conn.execute(
            providers.insert(),
            [
                {
                    "id": provider,
                    "enabled": provider == "hardcover",
                    "status": "idle",
                    "acquisition": "api",
                    "schema_version": 1,
                    "created_at": NOW,
                    "updated_at": NOW,
                }
                for provider in ("goodreads", "hardcover")
            ],
        )

    assert await _ids(client) == {2, 3, 4}
    summary = (await client.get("/api/v1/stats/summary")).json()
    assert summary["by_provider"] == {"goodreads": 1, "hardcover": 2}


async def test_include_duplicates_lists_every_providers_copy(client: httpx2.AsyncClient) -> None:
    assert await _ids(client, "include_duplicates=true") == {1, 2, 3, 4}


async def test_filtering_to_one_provider_keeps_that_providers_copy(
    client: httpx2.AsyncClient,
) -> None:
    """A twin the filter excludes cannot stand in for the entry, or the event would vanish."""
    assert await _ids(client, "provider=hardcover") == {3, 4}


async def test_a_deleted_twin_does_not_hide_the_live_copy(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    async with app.state.engine.begin() as conn:
        await conn.execute(entries.update().where(entries.c.id == 1).values(deleted_at=NOW))

    assert await _ids(client) == {2, 3, 4}


async def test_counts_treat_the_shared_reading_as_one_event(client: httpx2.AsyncClient) -> None:
    summary = (await client.get("/api/v1/stats/summary")).json()
    listed = (await client.get("/api/v1/entries")).json()["items"]

    assert summary["total_entries"] == 3
    # Credited to the provider that logged it first, so the per-provider split still sums up.
    assert summary["by_provider"] == {"goodreads": 2, "hardcover": 1}
    assert {item["work"]["entry_count"] for item in listed} == {3}
