"""Creator resolution keeps asserted identity global and name matching family-scoped ."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from aggregato.db.schema import (
    creator_aliases,
    creator_external_ids,
    creators,
    metadata,
    resolution_queue,
)
from aggregato.domain.enums import AliasKind, Confidence, CreatorKind, MediaFamily, Role
from aggregato.domain.models import (
    NormalizedBatch,
    NormalizedCreatorId,
    NormalizedCredit,
    NormalizedWork,
)
from aggregato.ingest.resolve_creator import CreatorResolutionMemo, resolve_creators
from aggregato.ingest.resolve_queue import (
    queue_cross_family_creator_suggestions,
)
from aggregato.ingest.titles import normalize_title
from tests.unit._sync_connection import SyncConnectionAdapter

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path) -> AsyncIterator[SyncConnectionAdapter]:
    engine = create_engine(f"sqlite:///{tmp_path / 'creators.db'}")
    with engine.begin() as connection:
        metadata.create_all(connection)
        yield SyncConnectionAdapter(connection)
    engine.dispose()


def batch(
    name: str = "Alex Example", ids: list[NormalizedCreatorId] | None = None
) -> NormalizedBatch:
    return NormalizedBatch(
        work=NormalizedWork(media_type="film", title="Fixture"),
        credits=[
            NormalizedCredit(
                creator_name=name,
                creator_kind=CreatorKind.PERSON,
                role=Role.DIRECTOR,
                role_raw="Director",
                position=0,
            )
        ],
        creator_external_ids=ids or [],
    )


async def add_creator(conn: SyncConnectionAdapter, name: str, family: MediaFamily) -> uuid.UUID:
    creator_id = uuid.uuid4()
    await conn.execute(
        creators.insert().values(
            id=creator_id,
            kind="person",
            name=name,
            sort_name=normalize_title(name),
            metadata={},
            created_at=NOW,
            updated_at=NOW,
        )
    )
    await conn.execute(
        creator_aliases.insert().values(
            creator_id=creator_id,
            name=name,
            normalized=normalize_title(name),
            media_family=str(family),
            kind=str(AliasKind.PRIMARY),
            source="seed",
        )
    )
    return creator_id


async def test_asserted_identifier_matches_across_families(conn: SyncConnectionAdapter) -> None:
    existing = await add_creator(conn, "Alex Example", MediaFamily.PRINT)
    await conn.execute(
        creator_external_ids.insert().values(
            creator_id=existing,
            namespace="anilist",
            value="7",
            source="seed",
            confidence="asserted",
        )
    )
    result = await resolve_creators(
        conn,
        batch(
            ids=[
                NormalizedCreatorId(
                    creator_name="Alex Example",
                    namespace="anilist",
                    value="7",
                    confidence=Confidence.ASSERTED,
                )
            ]
        ),
        MediaFamily.SCREEN,
        source="test",
        now=NOW,
    )
    assert result[0].creator_id == existing
    assert result[0].confidence is Confidence.ASSERTED


async def test_name_match_stays_in_its_media_family(conn: SyncConnectionAdapter) -> None:
    print_creator = await add_creator(conn, "Alex Example", MediaFamily.PRINT)
    result = await resolve_creators(conn, batch(), MediaFamily.SCREEN, source="test", now=NOW)
    assert result[0].creator_id != print_creator


async def test_cross_family_name_is_suggested_not_auto_linked(conn: SyncConnectionAdapter) -> None:
    print_creator = await add_creator(conn, "Alex Example", MediaFamily.PRINT)
    result = await resolve_creators(conn, batch(), MediaFamily.SCREEN, source="test", now=NOW)

    await queue_cross_family_creator_suggestions(
        conn,
        provider_id="test",
        provider_item_id=None,
        batch=batch(),
        resolutions=result,
        family=MediaFamily.SCREEN,
        now=NOW,
    )

    row = (await conn.execute(resolution_queue.select())).one()
    assert row.subject == "creator"
    assert row.suggestion_kind == "cross_family_name"
    assert row.proposed["creator_id"] == str(result[0].creator_id)
    assert row.candidates == [
        {
            "id": str(print_creator),
            "reason": "same normalized name in another media family",
            "name": "Alex Example",
            "media_family": "print",
        }
    ]


async def test_unique_name_match_is_marked_matched(conn: SyncConnectionAdapter) -> None:
    existing = await add_creator(conn, "Alex Example", MediaFamily.SCREEN)
    result = await resolve_creators(conn, batch(), MediaFamily.SCREEN, source="test", now=NOW)
    assert result[0].creator_id == existing
    assert result[0].confidence is Confidence.MATCHED


async def test_resolution_memo_reuses_a_repeated_credit_set(conn: SyncConnectionAdapter) -> None:
    memo: CreatorResolutionMemo = {}
    first = await resolve_creators(
        conn, batch(), MediaFamily.SCREEN, source="test", now=NOW, memo=memo
    )
    second = await resolve_creators(
        conn, batch(), MediaFamily.SCREEN, source="test", now=NOW, memo=memo
    )

    assert second == first
    assert len(memo) == 1


async def test_repeated_credit_in_one_batch_creates_one_creator(
    conn: SyncConnectionAdapter,
) -> None:
    repeated = batch()
    repeated.credits.append(repeated.credits[0].model_copy(update={"position": 1}))

    result = await resolve_creators(conn, repeated, MediaFamily.SCREEN, source="test", now=NOW)

    assert result[0].creator_id == result[1].creator_id
    assert (await conn.execute(creators.select())).fetchall().__len__() == 1


async def _suggest(conn: SyncConnectionAdapter, item_id: int | None, family: MediaFamily) -> None:
    """Ingest one more credit for the same name, as a new play or a new film would."""
    resolutions = await resolve_creators(conn, batch(), family, source="test", now=NOW)
    await queue_cross_family_creator_suggestions(
        conn,
        provider_id="test",
        provider_item_id=item_id,
        batch=batch(),
        resolutions=resolutions,
        family=family,
        now=NOW,
    )


async def test_one_name_in_two_families_is_asked_about_once(conn: SyncConnectionAdapter) -> None:
    """Every play is a new provider item, so asking per item would fill the queue."""
    await add_creator(conn, "Alex Example", MediaFamily.PRINT)
    for item_id in (1, 2, 3):
        await _suggest(conn, item_id, MediaFamily.SCREEN)
    # The other side of the pair is the same question.
    await _suggest(conn, 4, MediaFamily.PRINT)

    assert len((await conn.execute(resolution_queue.select())).fetchall()) == 1


@pytest.mark.parametrize("decision", ["ignored", "created"])
async def test_an_answered_suggestion_is_not_asked_again(
    conn: SyncConnectionAdapter, decision: str
) -> None:
    await add_creator(conn, "Alex Example", MediaFamily.PRINT)
    await _suggest(conn, 1, MediaFamily.SCREEN)
    await conn.execute(resolution_queue.update().values(decided_at=NOW, decision=decision))

    await _suggest(conn, 1, MediaFamily.SCREEN)
    await _suggest(conn, 2, MediaFamily.SCREEN)

    assert len((await conn.execute(resolution_queue.select())).fetchall()) == 1


async def test_a_new_candidate_is_asked_about_without_repeating_the_old_one(
    conn: SyncConnectionAdapter,
) -> None:
    await add_creator(conn, "Alex Example", MediaFamily.PRINT)
    await _suggest(conn, 1, MediaFamily.SCREEN)
    gaming = await add_creator(conn, "Alex Example", MediaFamily.INTERACTIVE)

    await _suggest(conn, 1, MediaFamily.SCREEN)

    rows = (await conn.execute(resolution_queue.select())).fetchall()
    assert [[item["id"] for item in row.candidates] for row in rows][1:] == [[str(gaming)]]
