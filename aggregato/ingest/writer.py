"""Validate provider output and persist it through SQLAlchemy Core.

Each record is written in a savepoint. Validation and database failures roll back that record,
capture an ingest failure, and allow later records to continue. During schema replay, retirement of
old entries, opinions, and review search documents shares the savepoint with the replacement, so a
rejected record keeps its last valid facts and item version.
"""

from __future__ import annotations

import json
import uuid
from collections import ChainMap
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.schema import (
    entries,
    external_ids,
    opinions,
    provider_items,
    work_credits,
    works,
)
from aggregato.db.search import (
    SearchKind,
    index_document,
    rebuild_work_document,
    unindex_reviews,
)
from aggregato.db.upsert import upsert_stmt
from aggregato.domain.enums import Confidence, IngestStage
from aggregato.domain.families import family_of
from aggregato.domain.identifiers import canonicalize_identifier
from aggregato.domain.models import NormalizedBatch, NormalizedWork, RawRecord
from aggregato.domain.ratings import RatingScale, normalize_rating
from aggregato.domain.subject_ref import SubjectRef, validate_subject_ref
from aggregato.images.cache import register_source_on_connection
from aggregato.ingest.failures import capture_failure
from aggregato.ingest.resolve_creator import CreatorResolutionMemo, resolve_creators
from aggregato.ingest.resolve_queue import (
    queue_cross_family_creator_suggestions,
    queue_work_ambiguity,
)
from aggregato.ingest.resolve_work import WorkResolution, resolve_work
from aggregato.ingest.titles import normalize_title
from aggregato.ingest.unchanged import mark_seen, record_hash, write_again, written_hashes


@dataclass
class WriteCounts:
    """What one run actually did, for the ``sync_runs`` row and the operator's history."""

    seen: int = 0
    written: int = 0
    """Records that were new or had changed."""
    unchanged: int = 0
    """Records the archive already held exactly as reported, and which were only marked as seen."""
    failed: int = 0
    entries_written: int = 0
    entries_retracted: int = 0
    """Rows tombstoned because the record that produced them now logs nothing (see
    :func:`_retract_entries`). Counted separately from ``entries_written``: an operator reading a
    run's history should see a withdrawal as its own event, not as a write that did not happen."""
    opinions_written: int = 0
    failure_ids: list[int] = field(default_factory=list)


class ValidationRejection(ValueError):
    """A record violated the ingest contract. Becomes an ``ingest_failure``, not a write."""


@dataclass(frozen=True)
class WriteContext:
    """What the writer needs that is not in the batch itself."""

    provider_id: str
    sync_run_id: int
    schema_version: int
    now: datetime
    #: Scales the provider declared, by id. A rating naming a scale outside this set is a provider
    #: bug: the normalized value would be uncomputable and silently null.
    rating_scales: dict[str, RatingScale] = field(default_factory=dict)


async def infer_deletes(
    conn: AsyncConnection,
    *,
    provider_id: str,
    seen_since: datetime,
) -> int:
    """Tombstone facts from provider items not seen since a full run began.

    Dispatch is responsible for checking full mode, provider capability, operator opt-in, window
    sanity, and record failures before calling this function; this function does not enforce those
    conditions itself.
    """
    stale_items = select(provider_items.c.id).where(
        provider_items.c.provider_id == provider_id,
        provider_items.c.last_seen_at < seen_since,
    )
    result = await conn.execute(
        update(entries)
        .where(entries.c.provider_item_id.in_(stale_items), entries.c.deleted_at.is_(None))
        .values(deleted_at=seen_since)
    )
    await conn.execute(
        update(opinions)
        .where(opinions.c.provider_item_id.in_(stale_items), opinions.c.deleted_at.is_(None))
        .values(deleted_at=seen_since)
    )
    # Should the source report one of them again, unchanged, its facts have to come back.
    await write_again(
        conn,
        provider_items.c.provider_id == provider_id,
        provider_items.c.last_seen_at < seen_since,
    )
    return result.rowcount


async def operator_delete_entry(conn: AsyncConnection, entry_id: int, *, now: datetime) -> bool:
    """Tombstone one entry because the operator deleted it, so that no resync revives it.

    The use is a record the source has since dropped, or never should have reported: a feed only
    shows its newest items, so Aggregato cannot tell a deletion there from age. When this was the
    provider item's last live entry, that item's opinions go too: a rating without the log it was
    attached to is not something the operator kept.

    The row stays, as every tombstone does; ``deleted_by_operator`` is what makes the writer's
    upserts leave it alone. Deleting an already deleted entry is a no-op that still succeeds.

    Returns ``False`` when no entry has this id.
    """
    item_id = (
        await conn.execute(
            update(entries)
            .where(entries.c.id == entry_id)
            .values(deleted_at=func.coalesce(entries.c.deleted_at, now), deleted_by_operator=True)
            .returning(entries.c.provider_item_id)
        )
    ).scalar_one_or_none()
    if item_id is None:
        return False
    live_siblings = select(entries.c.id).where(
        entries.c.provider_item_id == item_id, entries.c.deleted_at.is_(None)
    )
    await conn.execute(
        update(opinions)
        .where(opinions.c.provider_item_id == item_id, ~live_siblings.exists())
        .values(deleted_at=func.coalesce(opinions.c.deleted_at, now), deleted_by_operator=True)
    )
    return True


async def write_batches(
    conn: AsyncConnection,
    ctx: WriteContext,
    records: Sequence[tuple[RawRecord, NormalizedBatch]],
    *,
    replace_existing: bool = False,
) -> WriteCounts:
    """Write every batch, capturing the ones that fail without stopping.

    A record that says exactly what its item was last written from is only marked as seen.

    Args:
        conn: Connection inside the caller's transaction. Accepted records remain pending for the
            caller to commit; a rejected record is rolled back to its savepoint and gets a failure
            row in the surrounding transaction.
        ctx: Provider, run, and clock context.
        records: Pairs of the raw record and what ``normalize`` made of it. The raw record is needed
            because ``provider_items.raw_payload`` stores it as the replay source.
        replace_existing: Retire each item's old facts first, and write it even when unchanged.

    Returns:
        Counts for the run row.
    """
    counts = WriteCounts()
    creator_memo: CreatorResolutionMemo = {}
    stored = (
        {}
        if replace_existing
        else await written_hashes(conn, ctx.provider_id, {raw.native_id for raw, _ in records})
    )
    unchanged: list[str] = []
    for raw, batch in records:
        counts.seen += 1
        content_hash = record_hash(ctx.schema_version, raw, batch)
        if stored.get(raw.native_id) == content_hash:
            counts.unchanged += 1
            unchanged.append(raw.native_id)
            continue
        # Resolution creates rows as it goes and caches the result for the rest of the batch. Keep
        # both effects record-local until the savepoint commits: a later rating/index failure must
        # not leave either a rolled-back creator id in the memo or a partial relational graph.
        record_memo: CreatorResolutionMemo = {}
        record_counts = (
            counts.entries_written,
            counts.entries_retracted,
            counts.opinions_written,
        )
        savepoint = await conn.begin_nested()
        failure_stage = IngestStage.VALIDATE
        failure_error: BaseException | None = None
        try:
            outdated = await _write_one(
                conn,
                ctx,
                raw,
                batch,
                counts,
                ChainMap(record_memo, creator_memo),
                content_hash=content_hash,
                replace_existing=replace_existing,
            )
        except (ValidationRejection, ValueError) as exc:
            failure_error = exc
            await savepoint.rollback()
        except SQLAlchemyError as exc:
            # A database/index failure belongs to this record. Rolling back the nested transaction
            # keeps the caller's batch transaction usable for later records and for the failure row.
            failure_error = exc
            failure_stage = IngestStage.WRITE
            await savepoint.rollback()
        else:
            await savepoint.commit()
            creator_memo.update(record_memo)
            counts.written += 1
            stored[raw.native_id] = content_hash
            for native_id in outdated:
                stored.pop(native_id, None)
            continue

        # One poisoned record must never cost the operator the rest of the run. The savepoint is
        # already rolled back, so this insert survives while all record side effects disappear.
        assert failure_error is not None
        (
            counts.entries_written,
            counts.entries_retracted,
            counts.opinions_written,
        ) = record_counts
        counts.failed += 1
        failure_id = await capture_failure(
            conn,
            provider_id=ctx.provider_id,
            sync_run_id=ctx.sync_run_id,
            stage=failure_stage,
            error=failure_error,
            raw_payload=raw.payload,
            now=ctx.now,
            native_id=raw.native_id,
        )
        counts.failure_ids.append(failure_id)
    await mark_seen(conn, ctx.provider_id, unchanged, now=ctx.now)
    return counts


async def _write_one(
    conn: AsyncConnection,
    ctx: WriteContext,
    raw: RawRecord,
    batch: NormalizedBatch,
    counts: WriteCounts,
    creator_memo: CreatorResolutionMemo,
    *,
    content_hash: str,
    replace_existing: bool = False,
) -> list[str]:
    """Write one normalized batch. Raises rather than half-writing.

    Returns the native ids of other items this one took an event from: what is stored for those no
    longer is what their record says.
    """
    batch = _canonicalize_batch_identifiers(batch)
    _validate(ctx, batch)
    retired_work_ids = (
        await _retire_replay_derivatives(conn, ctx, raw.native_id)
        if replace_existing and raw.native_id is not None
        else set()
    )

    # A manual queue decision changes the provider item's durable work link.  Honor it before
    # reevaluating automatic evidence on resync: otherwise a cautious operator correction would be
    # overwritten by the exact heuristic it was made to correct.
    existing_work_id = (
        await conn.execute(
            select(provider_items.c.work_id).where(
                provider_items.c.provider_id == ctx.provider_id,
                provider_items.c.native_id == raw.native_id,
            )
        )
    ).scalar_one_or_none()
    resolution = (
        WorkResolution(existing_work_id, Confidence.MANUAL)
        if existing_work_id is not None
        else await resolve_work(conn, batch, now=ctx.now)
    )
    work_id = resolution.work_id
    item_id = await _upsert_provider_item(conn, ctx, raw, batch, work_id, content_hash)
    if resolution.created:
        await conn.execute(
            update(works).where(works.c.id == work_id).values(canonical_item_id=item_id)
        )
    else:
        await _update_canonical_fields(conn, ctx, work_id, item_id, batch.work)
    if batch.work.image_url:
        await register_source_on_connection(conn, batch.work.image_url)
    await queue_work_ambiguity(
        conn,
        provider_id=ctx.provider_id,
        provider_item_id=item_id,
        batch=batch,
        candidates=resolution.ambiguous_candidates,
        now=ctx.now,
    )

    for external in batch.external_ids:
        await _upsert_external_id(
            conn, ctx, work_id, external.namespace, external.value, external.confidence
        )

    creators = await resolve_creators(
        conn,
        batch,
        family_of(batch.work.media_type),
        source=ctx.provider_id,
        now=ctx.now,
        memo=creator_memo,
        work_id=work_id,
    )
    await queue_cross_family_creator_suggestions(
        conn,
        provider_id=ctx.provider_id,
        provider_item_id=item_id,
        batch=batch,
        resolutions=creators,
        family=family_of(batch.work.media_type),
        now=ctx.now,
    )
    for credit, creator in zip(batch.credits, creators, strict=True):
        await conn.execute(
            upsert_stmt(
                conn,
                work_credits,
                [
                    {
                        "work_id": work_id,
                        "creator_id": creator.creator_id,
                        "role": str(credit.role),
                        "role_raw": credit.role_raw,
                        "credited_as": credit.credited_as,
                        "position": credit.position,
                        "source": ctx.provider_id,
                        "link_confidence": str(creator.confidence),
                    }
                ],
                constraint="uq_work_credits_work_creator_role_source",
                update_columns=["role_raw", "credited_as", "position", "link_confidence"],
            )
        )

    event_ids = [entry.native_id for entry in batch.entries if entry.native_id is not None]
    outdated = (
        await write_again(
            conn,
            provider_items.c.id.in_(
                select(entries.c.provider_item_id).where(
                    entries.c.provider_id == ctx.provider_id,
                    entries.c.native_id.in_(event_ids),
                    entries.c.provider_item_id != item_id,
                )
            ),
        )
        if event_ids
        else []
    )
    for entry in batch.entries:
        if await _upsert_entry(conn, ctx, work_id, item_id, entry):
            counts.entries_written += 1
    if batch.retracts_entries:
        counts.entries_retracted += await _retract_entries(conn, item_id, now=ctx.now)

    for opinion in batch.opinions:
        await _upsert_opinion(conn, ctx, work_id, item_id, opinion)
        counts.opinions_written += 1

    # Keep the search index in the same transaction as the rows it describes.
    await rebuild_work_document(conn, work_id)
    for retired_work_id in retired_work_ids - {work_id}:
        await rebuild_work_document(conn, retired_work_id)
    for position, opinion in enumerate(batch.opinions):
        if opinion.review_text:
            await index_document(
                conn,
                SearchKind.REVIEW_TEXT,
                f"{item_id}:{position}",
                opinion.review_text,
            )
    return outdated


#: The canonical fields an item may leave unstated, and which another item may then fill.
OPTIONAL_WORK_FIELDS = (
    "original_title",
    "release_year",
    "sequence_number",
    "image_url",
    "metadata",
)


async def _update_canonical_fields(
    conn: AsyncConnection,
    ctx: WriteContext,
    work_id: uuid.UUID,
    item_id: int,
    stated: NormalizedWork,
) -> None:
    """Apply what one item says about a work, without letting items overwrite each other.

    The item that created the work corrects any field it states. Every other item, from whichever
    provider, only fills a blank: otherwise two sources sharing a work take turns renaming it on
    each resync, and one the operator merged in replaces the title they kept. The other items' own
    wording stays on ``provider_items.title_as_given``. A work that already agrees is not written.
    """
    row = (await conn.execute(select(works).where(works.c.id == work_id))).one()
    owns = row.canonical_item_id == item_id
    changes: dict[str, object] = {}
    if owns and row.title != stated.title:
        changes["title"] = stated.title
        changes["sort_title"] = sort_title_for(stated.title)
    for name in OPTIONAL_WORK_FIELDS:
        value = getattr(stated, name)
        current = getattr(row, name)
        # An empty mapping is as unstated as None: metadata is NOT NULL and defaults to ``{}``.
        if value in (None, {}) or value == current:
            continue
        if owns or current in (None, {}):
            changes[name] = value
    if changes:
        await conn.execute(
            update(works).where(works.c.id == work_id).values(**changes, updated_at=ctx.now)
        )


async def _retire_replay_derivatives(
    conn: AsyncConnection, ctx: WriteContext, native_id: str
) -> set[uuid.UUID]:
    """Retire one item's old facts inside the same savepoint as its replacement."""
    row = (
        await conn.execute(
            select(provider_items.c.id, provider_items.c.work_id).where(
                provider_items.c.provider_id == ctx.provider_id,
                provider_items.c.native_id == native_id,
            )
        )
    ).first()
    if row is None:
        return set()

    item_id = int(row.id)
    await conn.execute(
        update(entries)
        .where(entries.c.provider_item_id == item_id, entries.c.deleted_at.is_(None))
        .values(deleted_at=ctx.now)
    )
    await conn.execute(
        update(opinions)
        .where(opinions.c.provider_item_id == item_id, opinions.c.deleted_at.is_(None))
        .values(deleted_at=ctx.now)
    )
    await unindex_reviews(conn, item_id)
    return {row.work_id} if row.work_id is not None else set()


def _validate(ctx: WriteContext, batch: NormalizedBatch) -> None:
    """Re-validate what the child sent, at the boundary, before anything is written.

    The child process runs plugin code. Repeat validation in the parent before accepting values
    into the database, including a ``subject_ref`` check that rejects empty objects.
    """
    for entry in batch.entries:
        # validate_subject_ref, not the model's own type: the parent-side check is the one that
        # counts, and it rejects an empty object rather than treating it as "the whole work".
        validate_subject_ref(entry.subject_ref.as_dict() if entry.subject_ref else None)

    for opinion in batch.opinions:
        validate_subject_ref(opinion.subject_ref.as_dict() if opinion.subject_ref else None)
        if opinion.rating_raw is None:
            continue
        scale_id = opinion.rating_scale_id
        if scale_id is None:  # pragma: no cover - the model already forbids this
            raise ValidationRejection("rating_raw without rating_scale_id")
        if scale_id not in ctx.rating_scales:
            raise ValidationRejection(
                f"opinion names rating scale {scale_id!r}, which provider "
                f"{ctx.provider_id!r} does not declare; the normalized value would be uncomputable"
            )


def _canonicalize_batch_identifiers(batch: NormalizedBatch) -> NormalizedBatch:
    """Canonicalize identifiers before resolution so lookup and storage share one key."""
    external_ids = [
        identifier.model_copy(
            update=dict(
                zip(
                    ("namespace", "value"),
                    canonicalize_identifier(identifier.namespace, identifier.value),
                    strict=True,
                )
            )
        )
        for identifier in batch.external_ids
    ]
    creator_external_ids = [
        identifier.model_copy(
            update=dict(
                zip(
                    ("namespace", "value"),
                    canonicalize_identifier(identifier.namespace, identifier.value),
                    strict=True,
                )
            )
        )
        for identifier in batch.creator_external_ids
    ]
    return batch.model_copy(
        update={"external_ids": external_ids, "creator_external_ids": creator_external_ids}
    )


def _normalized_rating(ctx: WriteContext, opinion: Any) -> int | None:
    """Derive the 0–100 value.

    Recomputable from stored raw values and their scale id, so a corrected scale can be replayed.
    """
    if opinion.rating_raw is None:
        return None
    return normalize_rating(opinion.rating_raw, ctx.rating_scales[opinion.rating_scale_id])


def sort_title_for(title: str) -> str:
    """Casefold and strip a leading article, for the sort and name-matching index.

    Deliberately English-only and deliberately dumb. A real multilingual article list is a research
    project, and this value is a sort key rather than an identity: getting it wrong reorders a list,
    it does not merge two works.  replaces it with the normalizer resolution shares.
    """
    return normalize_title(title)


async def _upsert_provider_item(
    conn: AsyncConnection,
    ctx: WriteContext,
    raw: RawRecord,
    batch: NormalizedBatch,
    work_id: uuid.UUID,
    content_hash: str,
) -> int:
    """Insert or refresh the provider item. ``(provider_id, native_id)`` is the idempotency key."""
    await conn.execute(
        upsert_stmt(
            conn,
            provider_items,
            [
                {
                    "provider_id": ctx.provider_id,
                    "native_id": raw.native_id,
                    "work_id": work_id,
                    "title_as_given": batch.work.title,
                    "raw_payload": raw.payload,
                    "schema_version": ctx.schema_version,
                    "first_seen_at": ctx.now,
                    "last_seen_at": ctx.now,
                    "written_hash": content_hash,
                }
            ],
            constraint="uq_provider_items_provider_id_native_id",
            # first_seen_at is NOT updated: it is the earliest sighting, and overwriting it on every
            # resync would quietly erase when the archive first learned of the item.
            update_columns=[
                "work_id",
                "title_as_given",
                "raw_payload",
                "schema_version",
                "last_seen_at",
                "written_hash",
            ],
        )
    )
    result = await conn.execute(
        select(provider_items.c.id).where(
            and_(
                provider_items.c.provider_id == ctx.provider_id,
                provider_items.c.native_id == raw.native_id,
            )
        )
    )
    return int(result.scalar_one())


async def _upsert_external_id(
    conn: AsyncConnection,
    ctx: WriteContext,
    work_id: uuid.UUID,
    namespace: str,
    value: str,
    confidence: Confidence,
) -> None:
    """Record an identifier. Every one the payload carried, including ones we have no use for."""
    await conn.execute(
        upsert_stmt(
            conn,
            external_ids,
            [
                {
                    "work_id": work_id,
                    "namespace": namespace,
                    "value": value.strip(),
                    "source": ctx.provider_id,
                    "confidence": str(confidence),
                    "created_at": ctx.now,
                }
            ],
            index_elements=["namespace", "value"],
            # Nothing to update: an identifier is a fact, and re-asserting it should not rewrite who
            # said it first.
            update_columns=None,
        )
    )


async def _retract_entries(conn: AsyncConnection, item_id: int, *, now: datetime) -> int:
    """Tombstone what this provider item logged, because the provider says it was withdrawn.

    Reached only from ``NormalizedBatch.retracts_entries`` — never inferred from an empty
    ``entries`` list, which is ambiguous (see that field). A platform whose records are mutable
    *state* rather than immutable *events* can take back what it once said: an AniList list entry
    moved to ``PLANNING`` states that the account has watched none of it, so the watch a previous
    sync recorded from that same item is no longer attested. The upsert path covers every status
    that still yields an entry — it rewrites ``kind``, ``logged_at`` and the progress columns on the
    same ``(provider_id, native_id)`` row — but a withdrawal writes nothing, and the stale row would
    otherwise survive forever.

    Narrower than :func:`infer_deletes` in the two ways that let it run without those guards: the
    provider states the withdrawal for a specific record instead of the host deducing it from
    absence, and the scope is one ``provider_item_id`` rather than every item a run did not see.
    Another platform's entry for the same work is untouched.

    A tombstone, never a delete : the row keeps its history, drops out of the log and
    ``entry_count`` by default, and the next sync that does yield an entry clears ``deleted_at``
    again through the upsert's update columns.
    """
    result = await conn.execute(
        update(entries)
        .where(entries.c.provider_item_id == item_id, entries.c.deleted_at.is_(None))
        .values(deleted_at=now)
    )
    return int(result.rowcount)


async def _upsert_entry(
    conn: AsyncConnection,
    ctx: WriteContext,
    work_id: uuid.UUID,
    item_id: int,
    entry: Any,
) -> bool:
    """Write one logged event idempotently. Returns whether a row was created.

    Two paths, because platforms differ in whether they identify their own events:

    * ``native_id`` present — the partial unique index does the work, and ``ON CONFLICT`` updates.
    * ``native_id`` absent — there is no key to conflict on, so the writer looks for an existing row
      matching ``(provider_item_id, kind, logged_at, subject_ref)`` and skips if it finds one. This
      is the fallback key; without it a feed with no event ids duplicates its
      whole history on every resync.
    """
    subject = entry.subject_ref.as_dict() if entry.subject_ref else None
    values = {
        "work_id": work_id,
        "provider_id": ctx.provider_id,
        "provider_item_id": item_id,
        "native_id": entry.native_id,
        "kind": str(entry.kind),
        "logged_at": entry.logged_at,
        "logged_precision": str(entry.logged_precision),
        "subject_ref": subject,
        "progress_value": entry.progress_value,
        "progress_unit": entry.progress_unit,
        "subject_ref_key": _subject_ref_key(subject) if entry.native_id is None else None,
        "metadata": entry.metadata,
        "ingested_at": ctx.now,
        "deleted_at": None,
    }

    if entry.native_id is not None:
        await conn.execute(
            upsert_stmt(
                conn,
                entries,
                [values],
                index_elements=["provider_id", "native_id"],
                # The index is PARTIAL, and both dialects require the target to repeat that
                # predicate. Omitting it fails with "ON CONFLICT clause does not match any
                # PRIMARY KEY or UNIQUE constraint" even though the index is right there.
                index_where=entries.c.native_id.isnot(None),
                update_columns=[
                    "work_id",
                    "provider_item_id",
                    "kind",
                    "logged_at",
                    "logged_precision",
                    "subject_ref",
                    "progress_value",
                    "progress_unit",
                    "metadata",
                    "deleted_at",
                ],
                update_where=entries.c.deleted_by_operator.is_(False),
            )
        )
        return True

    await conn.execute(
        upsert_stmt(
            conn,
            entries,
            [values],
            index_elements=["provider_item_id", "kind", "logged_at", "subject_ref_key"],
            index_where=and_(entries.c.native_id.is_(None), entries.c.subject_ref_key.is_not(None)),
            update_columns=[
                "work_id",
                "provider_id",
                "subject_ref",
                "progress_value",
                "progress_unit",
                "metadata",
                "logged_precision",
                "deleted_at",
                "ingested_at",
            ],
            update_where=entries.c.deleted_by_operator.is_(False),
        )
    )
    return True


def _subject_ref_key(subject: dict[str, int] | None) -> str:
    """Return one deterministic, portable representation for an optional subject reference."""
    return json.dumps(subject, sort_keys=True, separators=(",", ":")) if subject else "{}"


async def _upsert_opinion(
    conn: AsyncConnection,
    ctx: WriteContext,
    work_id: uuid.UUID,
    item_id: int,
    opinion: Any,
) -> None:
    """Write a rating, like, or review. ``(provider_id, provider_item_id)`` is the key.

    Per-sub-unit ratings arrive as distinct ``provider_items``, so they do not collide on that key —
    which is why an episode rating and a series rating can coexist.
    """
    await conn.execute(
        upsert_stmt(
            conn,
            opinions,
            [
                {
                    "work_id": work_id,
                    "provider_id": ctx.provider_id,
                    "provider_item_id": item_id,
                    "rating_raw": opinion.rating_raw,
                    "rating_scale_id": opinion.rating_scale_id,
                    "rating_normalized": _normalized_rating(ctx, opinion),
                    "subject_ref": opinion.subject_ref.as_dict() if opinion.subject_ref else None,
                    "is_liked": opinion.is_liked,
                    "review_text": opinion.review_text,
                    "review_format": (
                        str(opinion.review_format) if opinion.review_format else None
                    ),
                    "contains_spoilers": opinion.contains_spoilers,
                    "authored_at": opinion.authored_at,
                    "updated_at": ctx.now,
                    "deleted_at": None,
                }
            ],
            constraint="uq_opinions_provider_id_provider_item_id",
            update_columns=[
                "work_id",
                "rating_raw",
                "rating_scale_id",
                "rating_normalized",
                "subject_ref",
                "is_liked",
                "review_text",
                "review_format",
                "contains_spoilers",
                "authored_at",
                "updated_at",
                "deleted_at",
            ],
            update_where=opinions.c.deleted_by_operator.is_(False),
        )
    )


async def ensure_rating_scales(conn: AsyncConnection, scales: Sequence[RatingScale]) -> None:
    """Store the scales a provider declares, so ``rating_normalized`` stays recomputable.

    Retaining scale definitions lets normalization replay repair derived values without fetching
    provider history again.
    """
    from aggregato.db.schema import rating_scales

    for scale in scales:
        values = {
            "id": scale.id,
            "min_value": scale.min_value,
            "max_value": scale.max_value,
            "step": scale.step,
            "kind": str(scale.kind),
            "labels": scale.labels,
        }
        row = (
            await conn.execute(select(rating_scales).where(rating_scales.c.id == scale.id))
        ).first()
        if row is None:
            await conn.execute(rating_scales.insert().values(values))
            continue
        if any(
            getattr(row, name) != values[name]
            for name in ("min_value", "max_value", "step", "kind", "labels")
        ):
            raise ValueError(
                f"rating scale {scale.id!r} is immutable and its stored definition conflicts"
            )


__all__ = [
    "SubjectRef",
    "ValidationRejection",
    "WriteContext",
    "WriteCounts",
    "ensure_rating_scales",
    "sort_title_for",
    "write_batches",
]
