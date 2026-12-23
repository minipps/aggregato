# Data model

[db/schema.py](../aggregato/db/schema.py) is authoritative for tables, columns, constraints, and indexes. Portable SQLAlchemy types are in [db/types.py](../aggregato/db/types.py); enum vocabularies are in [domain/enums.py](../aggregato/domain/enums.py). This guide records relationships and archive rules rather than duplicating the full schema.

The database is single-user and has no `user_id` column. Storage uses SQLAlchemy Core connections,
SQLite with WAL by default, or PostgreSQL. UUIDs, JSON and timestamps use the shared portable types.

Every timestamp column uses `TIMESTAMP`. It converts a time to UTC when writing or comparing, always
returns one in UTC, and refuses a time without an offset. Code that reads a row must not repair it.

## Schema overview

| Area | Tables | Relationships |
|---|---|---|
| Catalog | works, external_ids, provider_items | Works may have parent works. External IDs belong to one work. Each provider item stores its raw payload and may link to a work. |
| History | entries, opinions, rating_scales | Entries and opinions link to both a work and a provider item. Opinions may reference a rating scale. |
| Credits | creators, creator_aliases, creator_external_ids, work_credits | Credits join creators to works and retain the source role and identity confidence. |
| Resolution | resolution_queue, merge_log | Queue items may point to provider items; merge-log snapshots let undo tell the identities apart again. |
| Sync | providers, provider_state, sync_runs, import_jobs, replay_jobs, ingest_failures | Provider state owns the ordinary schedule and cursor. Runs and queued jobs belong to the worker; failures retain rejected payloads. |
| Host data | settings, sessions, image_cache, search_index, search_documents (SQLite only) | Operator settings, login sessions, cached images, and the dialect-specific search projection. |

## Archive rules

- Provider and domain vocabularies are closed. Enum values are text columns with CHECK constraints. Parent-side subject-reference validation allows only positive season, episode, track, disc, chapter, and volume numbers; unknown keys and empty objects become ingest failures, while null means a whole-work record.
- A provider item is unique by provider and native item id. Entries with a platform event id are unique by provider and event id. Entries without one use the fallback key of provider item, kind, logged time, and canonical subject reference. Writers use unique constraints with upserts, never a read-before-write deduplication check.
- provider_items.raw_payload is the source for normalization replay. Bump schema_version when normalization changes retained payload mapping. The worker replays stale items in count- and byte-bounded batches before fetching; an incomplete replay blocks fetch. A rejected replacement preserves the previous facts and item version.
- A record that says exactly what its item was last written from, by `provider_items.written_hash`, only updates `last_seen_at`. Code that changes an item's stored facts by any other route clears that hash, so that the next sync writes the item again; so does inferring a delete, merging or undoing. Raise the writer's version in [unchanged.py](../aggregato/ingest/unchanged.py) when the writer starts to store something else for the same record.
- The parent validates each record in a savepoint. A rejected record becomes an ingest failure while later records continue. The cursor advances only to a checkpoint flushed by the child; partial runs retain accepted records and resume from the last committed cursor. A run commits its records in short batches, so an interrupted one keeps the batches it finished, and other writers never wait for a whole import. On SQLite, runs download at the same time but write one after the other.
- Log facts use deleted_at tombstones. Inferred tombstones require a successful full run, the operator's infer_deletes opt-in, a provider without reports_deletes, a passing window sanity check, and no record failures.
- The operator can tombstone one entry (`DELETE /entries/{id}`); its provider item's opinions follow once that item has no live entry. These rows carry `deleted_by_operator`, and the writer's upserts leave them untouched, so neither a resync nor a normalization replay revives them. Other tombstones are cleared when the source reports the record again.
- Work external IDs are globally unique by namespace and value. ISBNs are stored only as `isbn13`: `isbn` and `isbn10` assertions are converted on write, so sources that label one book differently resolve to one work. Work resolution prefers asserted IDs; title matching is used only when it has one candidate, while ambiguity is retained for review. Creator aliases are scoped by media family; asserted creator IDs are global. Keep role_raw and credit identity confidence so normalization and manual splits can survive resyncs.
- One provider item owns a work's canonical fields (title, year, original title, sequence number, artwork, metadata): the item that created it, in `works.canonical_item_id`. Its resyncs may correct them; every other item only fills blanks, and its own wording stays in `provider_items.title_as_given`. A merge keeps the surviving work's owner, so items merged in never rename it.
- A resolution item stays open until the operator decides it or it stops being a question: its identities were merged, one no longer exists, or the same pair is already open or answered. Items closed for those reasons have `decided_at` but a null `decision`. Each pair of creators is asked about once, and an answered pair is not asked again.
- Merge and split operations retain snapshots of the rows they change. Undo keeps everything ingested since: it separates the current rows instead of restoring the old ones. A row that belonged to a retired identity returns to it with its current values. A row added since goes to the identity it fits (an item by provider and title, an identifier or credit by provider, a creator's credit by media family), or stays with the surviving identity when that is unclear. Undo is refused only while a later merge or split result stands in the way: the surviving identity was itself merged away, or another creator was merged into the one a split made.
- Undoing a queue decision reopens its question, and undoing a merge also reopens questions a sync closed because of it.
- Ingestion must preserve explicit manual creator decisions.
- Ratings retain the raw value and immutable scale definition; the normalized 0–100 value is derived. Ordinal scales require an explicit map, and normalized values are comparable within a scale only.
- Aggregate log queries exclude sub-unit records and tombstones by default. Include sub-units explicitly. Paged reads use keyset cursors containing the sort value and id; never use OFFSET. Invalid cursors are a 400, and null sort values come last in either direction.
- Search documents are updated in the same transaction as their source rows. SQLite uses FTS5, with `search_documents` recording which FTS5 row holds each document so that no write scans the index; PostgreSQL uses tsvector with a GIN index. A search finds the documents that have, for each word typed, a word starting with it.

Manual creator splits retain a historical creator UUID without a foreign key: the original creator
may later be merged and removed. The scoped credit override and merge snapshots must survive
source/target merges, undo, and resync. Work-row locks serialize PostgreSQL ingestion against splits.

## Scheduling state

`provider_state.next_run_at = NULL` means unscheduled. Enablement and manual sync make a provider
due; a valid configuration change reactivates an enabled, degraded provider with a suspended
schedule. Schema changes alone do not reactivate ordinary history syncs.

Recoverable failures use the 1-minute, 5-minute, 15-minute, and 1-hour retry ladder. Authentication,
blocking, and structural failures suspend automatic retries. Explicit checks and queued import or
replay jobs can run while a provider is disabled. Checks do not automatically retry or change
ordinary sync health. Disabling during a run prevents future scheduled fetches while the active
operation finishes. Run closure and cursor/retry updates share a transaction; stale completion
cannot overwrite a closed run's schedule.

Current playback is separate transient state, at most one item per provider. An idle or failed
attempt clears it; auth, blocked, and structural failures suspend its polling until configuration,
schema, or enablement changes. It never creates history or participates in identity resolution.

## Migrations

Alembic is the only migration history. API and worker startup apply pending revisions and back up an
existing on-disk SQLite database before migrating. Revisions are forward-only: never delete,
renumber, or edit an applied revision; make a new revision instead.

A migration that changes stored rows needs a survival test that seeds data at the previous revision, upgrades to the new revision, and checks that data remains. SQLite batch table rebuilds can fire foreign-key cascades when dropping the original table. When rebuilding a referenced table, disable foreign keys outside the transaction with Alembic's autocommit block, then restore them; deferred checks do not prevent cascade actions.
