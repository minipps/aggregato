"""The sync history of all providers, over the HTTP contract."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest

from aggregato.config import load_config
from aggregato.db.schema import metadata, sync_runs
from aggregato.main import create_app

TOKEN = "sync-runs-token"
READONLY = "sync-runs-readonly"
NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)

#: Newest last: provider, mode, status.
RUNS = [
    ("a", "full", "success"),
    ("b", "incremental", "failed"),
    ("a", "check", "failed"),
    ("a", "incremental", "partial"),
    ("b", "import", "success"),
]


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx2.AsyncClient]:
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
    async with app.state.engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
        await conn.execute(
            sync_runs.insert(),
            [
                {
                    "id": index,
                    "provider_id": provider,
                    "lineage_id": uuid.uuid4(),
                    "attempt": 1,
                    "mode": mode,
                    "status": status,
                    "phase": "finished",
                    "started_at": NOW + timedelta(minutes=index),
                    "error_message": "private detail",
                    "log": "private log",
                }
                for index, (provider, mode, status) in enumerate(RUNS, start=1)
            ],
        )
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://test/api/v1"
        ) as value,
    ):
        value.headers["Authorization"] = f"Bearer {TOKEN}"
        yield value


@pytest.mark.parametrize(
    ("params", "ids"),
    [
        ({}, [5, 4, 2, 1]),
        ({"provider": "a"}, [4, 1]),
        ({"status": ["failed", "partial"]}, [4, 2]),
        ({"provider": "b", "status": "failed"}, [2]),
    ],
)
async def test_runs_are_listed_newest_first_without_checks(
    client: httpx2.AsyncClient, params: dict[str, Any], ids: list[int]
) -> None:
    response = await client.get("/sync/runs", params=params)
    assert response.status_code == 200, response.text
    assert [run["id"] for run in response.json()["items"]] == ids


async def test_runs_page_without_gaps_and_hide_details_from_a_reader(
    client: httpx2.AsyncClient,
) -> None:
    seen: list[int] = []
    params: dict[str, Any] = {"limit": 3}
    while True:
        response = await client.get(
            "/sync/runs", params=params, headers={"Authorization": f"Bearer {READONLY}"}
        )
        assert "private" not in response.text
        page = response.json()
        seen += [run["id"] for run in page["items"]]
        if page["next_cursor"] is None:
            break
        params["cursor"] = page["next_cursor"]
    assert seen == [5, 4, 2, 1]

    detailed = await client.get("/sync/runs", params={"limit": 1})
    assert detailed.json()["items"][0]["error_message"] == "private detail"
    # The log is only read one run at a time.
    assert "private log" not in detailed.text
