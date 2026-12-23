"""Browsing works and creators: order, who a work is by, its rating, and activity in a span."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from aggregato.api.pagination import Cursor, encode_cursor
from aggregato.config import load_config
from aggregato.db.schema import metadata
from aggregato.db.search import sync_create_search_index
from aggregato.domain.enums import (
    CreatorKind,
    EntryKind,
    LoggedPrecision,
    MediaType,
    ReviewFormat,
    Role,
    ScaleKind,
)
from aggregato.domain.models import (
    NormalizedBatch,
    NormalizedCredit,
    NormalizedEntry,
    NormalizedOpinion,
    NormalizedWork,
    RawRecord,
)
from aggregato.domain.ratings import RatingScale
from aggregato.ingest.writer import WriteContext, ensure_rating_scales, write_batches
from aggregato.main import create_app

TOKEN = "browse-contract-token"
NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)
STARS = RatingScale(
    id="stars",
    kind=ScaleKind.LINEAR,
    min_value=Decimal("0.5"),
    max_value=Decimal(5),
    step=Decimal("0.5"),
)


@pytest.fixture
async def app(tmp_path: Path) -> FastAPI:
    data = tmp_path / "data"
    data.mkdir()
    config = load_config({"AGGREGATO_TOKEN": TOKEN, "AGGREGATO_DATA": str(data)})
    app = create_app(config, run_migrations=False)
    async with app.state.engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        await connection.run_sync(sync_create_search_index)
        await ensure_rating_scales(connection, [STARS])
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
    title: str,
    *,
    year: int | None = None,
    days_ago: Sequence[int] = (),
    stars: str | None = None,
    review: str | None = None,
    media_type: MediaType = MediaType.FILM,
    credits: Sequence[tuple[str, Role]] = (),
    provider: str = "a",
) -> None:
    """One provider's record of a work, with one entry for each of ``days_ago``."""
    rated = stars is not None or review is not None
    batch = NormalizedBatch(
        work=NormalizedWork(media_type=media_type, title=title, release_year=year),
        entries=[
            NormalizedEntry(
                kind=EntryKind.WATCH,
                logged_at=NOW - timedelta(days=days),
                logged_precision=LoggedPrecision.DAY,
                native_id=f"{title}-{days}",
            )
            for days in days_ago
        ],
        opinions=[
            NormalizedOpinion(
                rating_raw=None if stars is None else Decimal(stars),
                rating_scale_id=None if stars is None else STARS.id,
                review_text=review,
                review_format=None if review is None else ReviewFormat.PLAIN,
                is_liked=True,
            )
        ]
        if rated
        else [],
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
    )
    context = WriteContext(
        provider_id=provider,
        sync_run_id=1,
        schema_version=1,
        now=NOW,
        rating_scales={STARS.id: STARS},
    )
    async with app.state.engine.begin() as conn:
        counts = await write_batches(
            conn, context, [(RawRecord(native_id=title, payload={}), batch)]
        )
    assert counts.failed == 0


async def _walk(client: httpx2.AsyncClient, path: str, **params: Any) -> list[dict[str, Any]]:
    """Every item, read two to a page so each order also proves its cursor."""
    items: list[dict[str, Any]] = []
    cursor: dict[str, str] = {}
    for _ in range(20):
        response = await client.get(path, params={**params, "limit": 2, **cursor})
        assert response.status_code == 200, response.text
        page = response.json()
        items += page["items"]
        if page["next_cursor"] is None:
            return items
        cursor = {"cursor": page["next_cursor"]}
    raise AssertionError("paging never ended")


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"sort": "title"}, ["Alien", "The Birds", "Cure", "Dune", "Éden"]),
        ({"sort": "title", "order": "desc"}, ["Éden", "Dune", "Cure", "The Birds", "Alien"]),
        ({"sort": "release_year"}, ["Dune", "Cure", "Alien", "The Birds", "Éden"]),
        (
            {"sort": "release_year", "order": "asc"},
            ["The Birds", "Alien", "Cure", "Dune", "Éden"],
        ),
        ({"sort": "last_logged_at"}, ["Cure", "Éden", "Alien", "Dune", "The Birds"]),
        ({"sort": "score"}, ["The Birds", "Alien", "Cure"]),
    ],
)
async def test_works_come_in_the_requested_order(
    app: FastAPI, client: httpx2.AsyncClient, params: dict[str, str], expected: list[str]
) -> None:
    """Works without the value come last whichever way the rest is sorted."""
    await _log(app, "Dune", year=2021, days_ago=[30])
    await _log(app, "The Birds", year=1963, stars="5")
    await _log(app, "Alien", year=1979, days_ago=[400, 9], stars="4.5")
    await _log(app, "Éden", days_ago=[3])
    await _log(app, "Cure", year=1997, days_ago=[1], stars="2")

    titles = [work["title"] for work in await _walk(client, "/works", **params)]

    assert titles[: len(expected)] == expected
    assert sorted(titles) == sorted(["Dune", "The Birds", "Alien", "Éden", "Cure"])


@pytest.mark.parametrize(
    "cursor",
    [
        encode_cursor(Cursor(sort="created_at", value=NOW, id="0" * 32)),
        encode_cursor(Cursor(sort="title", value="a\0b", id="0" * 32)),
        encode_cursor(Cursor(sort="title", value="a", id="not-a-uuid")),
    ],
)
async def test_a_cursor_that_does_not_fit_the_order_is_refused(
    client: httpx2.AsyncClient, cursor: str
) -> None:
    response = await client.get("/works", params={"sort": "title", "cursor": cursor})
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"


async def test_a_work_names_its_makers_and_not_its_cast(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _log(
        app,
        "Pierrot",
        credits=[
            ("Star", Role.PERFORMER),
            ("First", Role.DIRECTOR),
            ("Second", Role.DIRECTOR),
            ("Third", Role.DIRECTOR),
            ("Fourth", Role.DIRECTOR),
            ("Writer", Role.WRITER),
        ],
    )
    # The same credit from another provider is the same name.
    await _log(app, "Pierrot", provider="b", credits=[("First", Role.DIRECTOR)])
    await _log(app, "Cast only", credits=[("Star", Role.PERFORMER)])

    works = {work["title"]: work for work in await _walk(client, "/works")}

    assert [c["name"] for c in works["Pierrot"]["creators"]] == ["First", "Second", "Third"]
    assert works["Cast only"]["creators"] == []
    creator = await client.get(f"/creators/{works['Pierrot']['creators'][0]['id']}")
    assert creator.json()["name"] == "First"


async def test_ratings_travel_with_the_top_of_their_scale(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _log(app, "Rated", days_ago=[1], stars="4.5", review="Good.")
    await _log(app, "Liked", days_ago=[2], review="No stars.")
    await _log(app, "Bare", days_ago=[3])

    entries = {entry["work"]["title"]: entry for entry in await _walk(client, "/entries")}
    rating = {"raw": 4.5, "scale_id": "stars", "scale_max": 5.0, "normalized": 89}

    assert entries["Rated"]["rating"] == rating
    assert entries["Rated"]["work"]["rating"] == rating
    assert (entries["Rated"]["is_liked"], entries["Rated"]["has_review"]) == (True, True)
    assert (entries["Liked"]["rating"], entries["Liked"]["has_review"]) == (None, True)
    assert (entries["Bare"]["rating"], entries["Bare"]["is_liked"]) == (None, None)
    assert entries["Bare"]["has_review"] is False
    detail = (await client.get(f"/works/{entries['Rated']['work_id']}")).json()
    assert detail["entries"][0]["rating"] == rating
    assert detail["opinions"][0]["rating"] == rating


async def test_a_creators_works_can_be_listed_by_role(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _log(app, "Acted", credits=[("Orson", Role.PERFORMER), ("Carol", Role.DIRECTOR)])
    await _log(app, "Directed", credits=[("Orson", Role.DIRECTOR)])
    [orson] = (await client.get("/creators", params={"q": "orson"})).json()["items"]

    async def titles(**params: str) -> list[str]:
        works = await _walk(client, "/works", creator=orson["id"], sort="title", **params)
        return [work["title"] for work in works]

    assert await titles() == ["Acted", "Directed"]
    # Carol directed "Acted", which must not make it one of Orson's.
    assert await titles(role="director") == ["Directed"]
    detail = (await client.get(f"/creators/{orson['id']}")).json()
    [credit] = detail["credits_by_role"]["performer"]
    assert credit["work_title"] == "Acted"
    assert (await client.get(f"/works/{credit['work_id']}")).json()["title"] == "Acted"


async def test_creators_come_in_the_requested_order(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    varda = ("Agnès Varda", Role.DIRECTOR)
    await _log(app, "One", days_ago=[1, 2], credits=[varda, ("Agnès Varda", Role.WRITER)])
    await _log(app, "Two", days_ago=[3], credits=[varda, ("Zoe", Role.PERFORMER)])
    await _log(app, "Song", days_ago=[4, 5], credits=[("The Band", Role.PERFORMER)])
    await _log(app, "Unseen", credits=[("Nobody", Role.DIRECTOR)])

    async def listed(**params: str) -> list[tuple[str, int]]:
        found = await _walk(client, "/creators", **params)
        return [(creator["name"], creator["logged_count"]) for creator in found]

    assert await listed(sort="logged_count") == [
        ("Agnès Varda", 3),
        ("The Band", 2),
        ("Zoe", 1),
        ("Nobody", 0),
    ]
    assert [name for name, _ in await listed(sort="name")] == [
        "Agnès Varda",
        "The Band",
        "Nobody",
        "Zoe",
    ]


async def test_creators_can_be_filtered_by_what_they_made(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _log(app, "Film", credits=[("Ann", Role.DIRECTOR), ("Bo", Role.PERFORMER)])
    await _log(app, "Book", media_type=MediaType.BOOK, credits=[("Bo", Role.AUTHOR)])

    async def names(**params: str) -> list[str]:
        return [creator["name"] for creator in await _walk(client, "/creators", **params)]

    assert await names(media_type="film", sort="name") == ["Ann", "Bo"]
    assert await names(media_type="book") == ["Bo"]
    assert await names(media_type="film", role="author") == []
    assert await names(media_family="print", role="author") == ["Bo"]


async def test_statistics_can_cover_a_span_of_time(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    await _log(app, "Film", days_ago=[1, 2, 40], credits=[("Ann", Role.DIRECTOR)])
    await _log(app, "Book", days_ago=[2], media_type=MediaType.BOOK, provider="b")
    span = {"from": "2026-02-22T00:00:00Z", "to": "2026-03-01T00:00:00Z"}

    everything = (await client.get("/stats/summary", params={"period": "month"})).json()
    week = (await client.get("/stats/summary", params={"period": "day", **span})).json()
    top = (await client.get("/stats/top", params={"group": "work", **span})).json()["items"]
    makers = (await client.get("/stats/top", params={"group": "creator", **span})).json()["items"]

    assert everything["total_entries"] == 4
    assert everything["by_media_type"] == {"book": 1, "film": 3}
    assert everything["by_provider"] == {"a": 3, "b": 1}
    assert everything["by_period"] == [
        {"period": "2026-01", "count": 1},
        {"period": "2026-02", "count": 3},
    ]
    assert week["total_entries"] == 3
    assert week["by_period"] == [
        {"period": "2026-02-27", "count": 2},
        {"period": "2026-02-28", "count": 1},
    ]
    assert [(item["label"], item["count"]) for item in top] == [("Film", 2), ("Book", 1)]
    assert [(item["label"], item["count"]) for item in makers] == [("Ann", 2)]
