"""SQLAlchemy Core table definitions.

Writers and readers use set-based statements over explicit connections; this schema has no ORM
models or relationship loading. Dialect-specific types live in ``types.py``. Enum columns use text
with ``CHECK`` constraints generated from their vocabularies. The application is single-user and
there is no ``user_id`` column.

Timestamps have no database or Python default. The caller passes them from the injected clock, so
tests control time and a row's ``ingested_at`` cannot silently
disagree with the run that wrote it.
"""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    false,
    text,
    true,
)

from aggregato.db.types import AUTO_FK, AUTO_PK, DECIMAL, JSON_COL, TIMESTAMP, UUID_PK
from aggregato.domain.enums import (
    Acquisition,
    AliasKind,
    Confidence,
    CreatorKind,
    EntryKind,
    ErrorClass,
    IngestStage,
    LoggedPrecision,
    MediaType,
    ProviderStatus,
    ResolutionDecision,
    ResolutionSubject,
    ReviewFormat,
    Role,
    RunPhase,
    RunStatus,
    ScaleKind,
    check_constraint,
)

# Predictable constraint and index names, which is what makes Alembic's SQLite batch mode able to
# rebuild a table and put everything back.
metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

# Global, operator-controlled switches.  Provider configuration stays on ``providers.config``;
# these are deliberately separate because they affect host-owned retention rather than a plugin.
settings = Table(
    "settings",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("value", JSON_COL, nullable=False),
    Column("updated_at", TIMESTAMP, nullable=False),
)


# --- Works and logs ---------------------------------------------------------------------------

works = Table(
    "works",
    metadata,
    Column("id", UUID_PK, primary_key=True),
    Column("media_type", String(32), nullable=False),
    Column("title", Text, nullable=False),
    # Derived: article-stripped and casefolded. Stored rather than computed because it is both the
    # sort key and half of the name-matching index, and neither dialect can index an expression
    # identically.
    Column("sort_title", Text, nullable=False),
    Column("original_title", Text),
    Column("release_year", Integer),
    # season -> series, track -> album. Self-referential; the writer rejects cycles.
    Column("parent_work_id", UUID_PK, ForeignKey("works.id", ondelete="SET NULL")),
    Column("sequence_number", Integer),
    # Platform payload only, never a URL we invented.
    Column("image_url", Text),
    Column("metadata", JSON_COL, nullable=False, server_default=text("'{}'")),
    # The provider item whose resync may correct the title, year, and other canonical fields above;
    # every other item only fills blanks. Not a foreign key: provider_items already references
    # works, and an item that is gone simply corrects nothing.
    Column("canonical_item_id", AUTO_FK),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("updated_at", TIMESTAMP, nullable=False),
    check_constraint("media_type", MediaType),
    # The name-matching lookup: media type scopes it, sort_title selects,
    # release_year disambiguates.
    Index(
        "ix_works_media_type_sort_title_release_year", "media_type", "sort_title", "release_year"
    ),
    Index("ix_works_parent_work_id", "parent_work_id"),
)

external_ids = Table(
    "external_ids",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("work_id", UUID_PK, ForeignKey("works.id", ondelete="CASCADE"), nullable=False),
    # tmdb, imdb, tvdb, isbn13, olid, mal, anilist, mbid_recording, ... Extended by core, never by
    # a plugin.
    Column("namespace", String(64), nullable=False),
    Column("value", Text, nullable=False),
    Column("source", String(64), nullable=False),
    Column("confidence", String(16), nullable=False),
    Column("created_at", TIMESTAMP, nullable=False),
    UniqueConstraint("namespace", "value", "work_id", name="uq_external_ids_namespace_value_work"),
    check_constraint("confidence", Confidence),
    # The resolution lookup  — the cheapest and most reliable way two providers agree.
    Index("ix_external_ids_namespace_value", "namespace", "value"),
    # One platform identifier names one work. A conflict is an identity error, not a reason to
    # let the same asserted key silently point at two rows.
    Index("uq_external_ids_namespace_value_global", "namespace", "value", unique=True),
    Index("ix_external_ids_work_id", "work_id"),
)

provider_items = Table(
    "provider_items",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("provider_id", String(64), nullable=False),
    Column("native_id", Text, nullable=False),
    Column("work_id", UUID_PK, ForeignKey("works.id", ondelete="SET NULL")),
    Column("title_as_given", Text, nullable=False),
    # Verbatim. This is the replay source: because normalize is pure, a corrected plugin
    # re-derives everything from here with no network.
    Column("raw_payload", JSON_COL, nullable=False),
    Column("schema_version", Integer, nullable=False),
    Column("first_seen_at", TIMESTAMP, nullable=False),
    Column("last_seen_at", TIMESTAMP, nullable=False),
    # The record these facts were written from. NULL: write them again, even if it did not change.
    Column("written_hash", String(64)),
    # The idempotency key. A resync writes nothing new because of this one constraint.
    UniqueConstraint("provider_id", "native_id", name="uq_provider_items_provider_id_native_id"),
    # Selects retained payloads that need normalization replay.
    Index("ix_provider_items_provider_id_schema_version", "provider_id", "schema_version"),
    Index("ix_provider_items_work_id", "work_id"),
)

_LIVE_WHOLE_WORK = text("deleted_at IS NULL AND subject_ref IS NULL")

entries = Table(
    "entries",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("work_id", UUID_PK, ForeignKey("works.id", ondelete="CASCADE"), nullable=False),
    Column("provider_id", String(64), nullable=False),
    Column(
        "provider_item_id",
        AUTO_FK,
        ForeignKey("provider_items.id", ondelete="CASCADE"),
        nullable=False,
    ),
    # Null where the platform gives the event no id of its own. Those are deduplicated by the
    # writer on (provider_item_id, kind, logged_at, subject_ref) instead.
    Column("native_id", Text),
    Column("kind", String(16), nullable=False),
    Column("logged_at", TIMESTAMP, nullable=False),
    # Required, no default: a default would silently fabricate exactness.
    Column("logged_precision", String(16), nullable=False),
    Column("subject_ref", JSON_COL),
    # How far through — deliberately distinct from subject_ref, which says *which* sub-unit.
    Column("progress_value", DECIMAL),
    Column("progress_unit", String(32)),
    # Canonical JSON for the physical no-native-id uniqueness key. The JSON column itself is not a
    # portable conflict target across SQLite and PostgreSQL.
    Column("subject_ref_key", Text),
    Column("metadata", JSON_COL, nullable=False, server_default=text("'{}'")),
    Column("ingested_at", TIMESTAMP, nullable=False),
    # Soft delete. Tombstoned rows are never hard-deleted.
    Column("deleted_at", TIMESTAMP),
    # The operator deleted this fact. Unlike an inferred tombstone, a resync or replay that sees
    # the record again must not revive it: the writer's upsert leaves such rows untouched.
    Column("deleted_by_operator", Boolean, nullable=False, server_default=false()),
    check_constraint("kind", EntryKind),
    check_constraint("logged_precision", LoggedPrecision),
    # "40" of what? A progress value without its unit is unreadable, so the pairing is a database
    # constraint rather than a writer convention.
    CheckConstraint(
        "(progress_value IS NULL) = (progress_unit IS NULL)",
        name="progress_value_needs_unit",
    ),
    # The idempotency key for events the platform *does* identify. Partial, because a null
    # native_id must not collide with another null — both dialects support this.
    Index(
        "uq_entries_provider_id_native_id",
        "provider_id",
        "native_id",
        unique=True,
        sqlite_where=text("native_id IS NOT NULL"),
        postgresql_where=text("native_id IS NOT NULL"),
    ),
    Index(
        "uq_entries_no_native_event",
        "provider_item_id",
        "kind",
        "logged_at",
        "subject_ref_key",
        unique=True,
        sqlite_where=text("native_id IS NULL AND subject_ref_key IS NOT NULL"),
        postgresql_where=text("native_id IS NULL AND subject_ref_key IS NOT NULL"),
    ),
    # The default keyset order. id breaks ties so the order is total, and no row
    # is skipped or repeated when timestamps collide — which they will, in bulk-imported history.
    Index("ix_entries_logged_at_id", text("logged_at DESC"), text("id DESC")),
    # A work's own history, its latest entry, and the search for the same event from another
    # provider, which would otherwise read every entry of an often-played track.
    Index("ix_entries_work_id_logged_at", "work_id", "logged_at"),
    Index("ix_entries_provider_id", "provider_id"),
    Index("ix_entries_provider_item_id", "provider_item_id"),
    Index("ix_entries_ingested_at_id", text("ingested_at DESC"), text("id DESC")),
    # The common log path excludes tombstones and sub-units before applying either keyset sort.
    # These keep that predicate and each permitted entry sort on one index walk. The predicate is
    # the indexes' own condition, not leading columns: SQLite would take those for the best match
    # of any query over live entries, and read the whole archive to count one work's.
    Index(
        "ix_entries_active_logged_at_id",
        text("logged_at DESC"),
        text("id DESC"),
        sqlite_where=_LIVE_WHOLE_WORK,
        postgresql_where=_LIVE_WHOLE_WORK,
    ),
    Index(
        "ix_entries_active_ingested_at_id",
        text("ingested_at DESC"),
        text("id DESC"),
        sqlite_where=_LIVE_WHOLE_WORK,
        postgresql_where=_LIVE_WHOLE_WORK,
    ),
)

opinions = Table(
    "opinions",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("work_id", UUID_PK, ForeignKey("works.id", ondelete="CASCADE"), nullable=False),
    Column("provider_id", String(64), nullable=False),
    Column(
        "provider_item_id",
        AUTO_FK,
        ForeignKey("provider_items.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("rating_raw", DECIMAL),
    Column("rating_scale_id", String(64), ForeignKey("rating_scales.id")),
    # Derived from rating_raw and the scale. Recomputable, so a corrected scale
    # definition is repaired by replay rather than by re-syncing every platform.
    Column("rating_normalized", Integer),
    Column("subject_ref", JSON_COL),
    Column("is_liked", Boolean),
    Column("review_text", Text),
    Column("review_format", String(16)),
    Column("contains_spoilers", Boolean),
    Column("authored_at", TIMESTAMP),
    Column("updated_at", TIMESTAMP, nullable=False),
    Column("deleted_at", TIMESTAMP),
    # See ``entries.deleted_by_operator``.
    Column("deleted_by_operator", Boolean, nullable=False, server_default=false()),
    # Per-sub-unit ratings arrive as distinct provider_items, so they do not collide here.
    UniqueConstraint(
        "provider_id", "provider_item_id", name="uq_opinions_provider_id_provider_item_id"
    ),
    check_constraint("review_format", ReviewFormat),
    # A raw rating means nothing without the scale it came from.
    CheckConstraint(
        "rating_raw IS NULL OR rating_scale_id IS NOT NULL",
        name="rating_needs_scale",
    ),
    CheckConstraint(
        "review_text IS NULL OR review_format IS NOT NULL",
        name="review_needs_format",
    ),
    CheckConstraint(
        "rating_normalized IS NULL OR (rating_normalized BETWEEN 0 AND 100)",
        name="rating_normalized_range",
    ),
    Index("ix_opinions_rating_normalized", "rating_normalized"),
    Index("ix_opinions_work_id", "work_id"),
    # ``opinion_facts`` groups a live provider item before entries can sort by its score.
    Index(
        "ix_opinions_active_provider_item_rating",
        "provider_item_id",
        text("rating_normalized DESC"),
        sqlite_where=text("deleted_at IS NULL"),
        postgresql_where=text("deleted_at IS NULL"),
    ),
)

rating_scales = Table(
    "rating_scales",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("min_value", DECIMAL, nullable=False),
    Column("max_value", DECIMAL, nullable=False),
    Column("step", DECIMAL, nullable=False),
    Column("kind", String(16), nullable=False),
    # The explicit value -> normalized map. Required when kind is ordinal, because interpolating
    # between labels invents precision the platform never had.
    Column("labels", JSON_COL),
    check_constraint("kind", ScaleKind),
)


# --- Creators and credits ---------------------------------------------------------------------

creators = Table(
    "creators",
    metadata,
    Column("id", UUID_PK, primary_key=True),
    Column("kind", String(16), nullable=False),
    Column("name", Text, nullable=False),
    Column("sort_name", Text, nullable=False),
    Column("image_url", Text),
    Column("metadata", JSON_COL, nullable=False, server_default=text("'{}'")),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("updated_at", TIMESTAMP, nullable=False),
    check_constraint("kind", CreatorKind),
    Index("ix_creators_sort_name", "sort_name"),
)

creator_aliases = Table(
    "creator_aliases",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("creator_id", UUID_PK, ForeignKey("creators.id", ondelete="CASCADE"), nullable=False),
    Column("name", Text, nullable=False),
    Column("normalized", Text, nullable=False),
    # The scope this name form is trusted in. A creator can hold aliases in several media families
    # after a cross-family merge.
    Column("media_family", String(16), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("source", String(64), nullable=False),
    UniqueConstraint(
        "creator_id", "normalized", "media_family", name="uq_creator_aliases_creator_normalized"
    ),
    check_constraint("kind", AliasKind),
    # One batched lookup per run avoids a query for every credit.
    Index("ix_creator_aliases_normalized_media_family", "normalized", "media_family"),
)

creator_external_ids = Table(
    "creator_external_ids",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("creator_id", UUID_PK, ForeignKey("creators.id", ondelete="CASCADE"), nullable=False),
    Column("namespace", String(64), nullable=False),
    Column("value", Text, nullable=False),
    Column("source", String(64), nullable=False),
    Column("confidence", String(16), nullable=False),
    UniqueConstraint("namespace", "value", name="uq_creator_external_ids_namespace_value"),
    check_constraint("confidence", Confidence),
    # Deliberately **unscoped by family**, unlike aliases: an asserted identifier identifies the
    # same creator across media families.
    Index("ix_creator_external_ids_namespace_value", "namespace", "value"),
)

work_credits = Table(
    "work_credits",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("work_id", UUID_PK, ForeignKey("works.id", ondelete="CASCADE"), nullable=False),
    Column("creator_id", UUID_PK, ForeignKey("creators.id", ondelete="CASCADE"), nullable=False),
    Column("role", String(32), nullable=False),
    # The platform's own term, verbatim, always — even when `role` maps cleanly. This is
    # what replay re-derives from when the role vocabulary widens.
    Column("role_raw", Text),
    Column("credited_as", Text),
    # 0 = first-billed; payload order where the platform does not express billing.
    Column("position", Integer, nullable=False),
    Column("source", String(64), nullable=False),
    # How this creator's identity was established. A split needs this to show which credits were
    # joined by name rather than by an asserted identifier.
    Column("link_confidence", String(16), nullable=False),
    # Set by a manual split. It intentionally has no FK: the source identity may later be merged
    # or deleted, and active merge-log links resolve that historical ID during ingestion.
    Column("manual_from_creator_id", UUID_PK),
    UniqueConstraint(
        "work_id", "creator_id", "role", "source", name="uq_work_credits_work_creator_role_source"
    ),
    check_constraint("role", Role),
    check_constraint("link_confidence", Confidence),
    Index("ix_work_credits_creator_id_role", "creator_id", "role"),
    Index("ix_work_credits_work_id", "work_id"),
)


# --- Resolution ------------------------------------------------------------------------------

resolution_queue = Table(
    "resolution_queue",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("subject", String(16), nullable=False),
    Column("provider_id", String(64), nullable=False),
    Column("payload_ref", AUTO_FK, ForeignKey("provider_items.id", ondelete="CASCADE")),
    # Ranked candidates, each carrying **the reason it was proposed** — shown in the UI, because a
    # candidate list without reasons is not a decision an operator can make.
    Column("candidates", JSON_COL, nullable=False, server_default=text("'[]'")),
    Column("proposed", JSON_COL, nullable=False, server_default=text("'{}'")),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("decided_at", TIMESTAMP),
    Column("decision", String(16)),
    # Distinguishes a genuine ambiguity from a proactive cross-family creator suggestion.
    # The two must not be counted together, or queue depth stops being a risk signal.
    Column("suggestion_kind", String(32)),
    check_constraint("subject", ResolutionSubject),
    check_constraint("decision", ResolutionDecision),
    # The open-queue query is WHERE decided_at IS NULL.
    Index("ix_resolution_queue_decided_at", "decided_at"),
)

merge_log = Table(
    "merge_log",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("subject", String(16), nullable=False),
    Column("operation", String(16), nullable=False),
    Column("winner_id", UUID_PK, nullable=False),
    Column("loser_ids", JSON_COL, nullable=False),
    Column("moved_credit_ids", JSON_COL),
    Column("performed_at", TIMESTAMP, nullable=False),
    Column("undone_at", TIMESTAMP),
    # The pre-operation row state. This is what makes undo possible without event-sourcing
    # the whole database.
    Column("snapshot", JSON_COL, nullable=False),
    check_constraint("subject", ResolutionSubject),
    Index("ix_merge_log_performed_at", text("performed_at DESC")),
)


# --- Providers, sync, and failures -------------------------------------------------------------

providers = Table(
    "providers",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("enabled", Boolean, nullable=False, server_default=false()),
    Column("status", String(16), nullable=False),
    Column("acquisition", String(16), nullable=False),
    Column("schema_version", Integer, nullable=False),
    # False for drop-in development providers, which the UI labels `unreviewed`.
    Column("reviewed", Boolean, nullable=False, server_default=true()),
    # Database overrides only. File values are not copied here, so the API can report them as
    # file-pinned.
    Column("config", JSON_COL, nullable=False, server_default=text("'{}'")),
    Column("last_error", JSON_COL),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("updated_at", TIMESTAMP, nullable=False),
    check_constraint("status", ProviderStatus),
    check_constraint("acquisition", Acquisition),
)

provider_state = Table(
    "provider_state",
    metadata,
    Column(
        "provider_id", String(64), ForeignKey("providers.id", ondelete="CASCADE"), primary_key=True
    ),
    # Opaque and provider-owned. The host persists it and never interprets it.
    Column("cursor", JSON_COL),
    # The next scheduled run time; NULL means the provider is unscheduled.
    Column("next_run_at", TIMESTAMP),
    Column("effective_interval_seconds", Integer, nullable=False),
    Column("consecutive_failures", Integer, nullable=False, server_default=text("0")),
    Column("retry_step", Integer, nullable=False, server_default=text("0")),
    Column("last_success_at", TIMESTAMP),
    # Set when an operator asks for a specific mode, read and cleared by the next dispatch. The
    # schedule itself has no mode: a scheduled run is always incremental, so "full" is a one-shot
    # request that has to outlive the request that made it. The worker consumes and clears it when
    # dispatching the run.
    Column("requested_mode", String(16)),
    # The API response points at this durable lineage; dispatch consumes it atomically with mode.
    Column("requested_lineage_id", UUID_PK),
    # Previous run's item count for the same window, used as the sanity baseline.
    # This is the guard that makes a broken scraper look like a broken scraper rather than like an
    # emptied history.
    Column("last_window_item_count", Integer),
    # Diagnostic only. A rejected observation must never become the next baseline.
    Column("last_failed_window_item_count", Integer),
    # Latest parent-validated now-playing item. This state is transient: no playback history is
    # retained, and the monitor owns its independent schedule below.
    Column("now_playing_item", JSON_COL),
    Column("now_playing_changed_at", TIMESTAMP),
    Column("now_playing_checked_at", TIMESTAMP),
    Column("now_playing_next_poll_at", TIMESTAMP),
    Column("now_playing_failures", Integer, nullable=False, server_default=text("0")),
    Column("now_playing_config_fingerprint", String(64)),
    # Reserved for host-managed mappings. ProviderContext.state mutations are not written back.
    Column("kv", JSON_COL, nullable=False, server_default=text("'{}'")),
    # The only thing the scheduler selects on.
    Index("ix_provider_state_next_run_at", "next_run_at"),
)

# Uploads are host-owned jobs, separate from the reserved host mapping in ``provider_state.kv``.
# Keeping the file path and lifecycle here lets the API accept an export without ever
# importing the sync machinery, while the worker remains the only process that executes plugins.
import_jobs = Table(
    "import_jobs",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column(
        "provider_id", String(64), ForeignKey("providers.id", ondelete="CASCADE"), nullable=False
    ),
    Column("path", Text, nullable=False),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("lineage_id", UUID_PK),
    Column("started_at", TIMESTAMP),
    Column("finished_at", TIMESTAMP),
    Column("error", Text),
    Column("lease_owner", String(64)),
    Column("lease_expires_at", TIMESTAMP),
    Column("failed_at", TIMESTAMP),
    Column("error_class", String(32)),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Index("ix_import_jobs_provider_pending", "provider_id", "started_at", "id"),
)

sync_runs = Table(
    "sync_runs",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("provider_id", String(64), nullable=False),
    # Groups retries of one logical piece of work, so the UI can show attempts as
    # one failing sync rather than four unrelated failures.
    Column("lineage_id", UUID_PK, nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("mode", String(16), nullable=False),
    Column("status", String(16), nullable=False),
    Column("phase", String(16), nullable=False, server_default=text("'starting'")),
    Column("started_at", TIMESTAMP, nullable=False),
    Column("finished_at", TIMESTAMP),
    # ``items_seen`` is updated while the child is still running.  A provider may not know its
    # total up front, so ``progress_total`` is intentionally nullable and the UI renders an
    # indeterminate progress bar in that case.
    Column("items_seen", Integer, nullable=False, server_default=text("0")),
    Column("items_written", Integer, nullable=False, server_default=text("0")),
    Column("items_failed", Integer, nullable=False, server_default=text("0")),
    Column("progress_total", Integer),
    Column("checkpoint_count", Integer, nullable=False, server_default=text("0")),
    Column("last_checkpoint_at", TIMESTAMP),
    Column("updated_at", TIMESTAMP),
    Column("progress_revision", Integer, nullable=False, server_default=text("0")),
    Column("error_class", String(32)),
    Column("error_message", Text),
    # Application logs, not user log data — the spec is explicit about the naming collision.
    Column("log_excerpt", Text),
    Column("log", Text),
    Column("raw_responses", JSON_COL),
    Column("cursor_before", JSON_COL),
    Column("cursor_after", JSON_COL),
    check_constraint("status", RunStatus),
    check_constraint("phase", RunPhase),
    check_constraint("error_class", ErrorClass),
    Index("ix_sync_runs_provider_id_started_at", "provider_id", text("started_at DESC")),
    Index("ix_sync_runs_started_at_id", text("started_at DESC"), text("id DESC")),
    Index("ix_sync_runs_lineage_id", "lineage_id"),
)

ingest_failures = Table(
    "ingest_failures",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column("provider_id", String(64), nullable=False),
    Column("sync_run_id", AUTO_FK, ForeignKey("sync_runs.id", ondelete="CASCADE"), nullable=False),
    # Captured separately from the raw payload so replay never guesses identity from provider
    # fields such as ``id`` (which may be nested, renamed, or absent).
    Column("native_id", Text),
    # Stored so a fixed plugin can replay it. Without the payload, "one bad record" is an
    # unreproducible bug report.
    Column("raw_payload", JSON_COL, nullable=False),
    Column("error", Text, nullable=False),
    Column("stage", String(16), nullable=False),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("resolved_at", TIMESTAMP),
    check_constraint("stage", IngestStage),
    Index("ix_ingest_failures_provider_id_created_at", "provider_id", text("created_at DESC")),
    Index("ix_ingest_failures_resolved_at", "resolved_at"),
)

replay_jobs = Table(
    "replay_jobs",
    metadata,
    Column("id", AUTO_PK, primary_key=True, autoincrement=True),
    Column(
        "failure_id",
        AUTO_FK,
        ForeignKey("ingest_failures.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "provider_id", String(64), ForeignKey("providers.id", ondelete="CASCADE"), nullable=False
    ),
    Column("lineage_id", UUID_PK, nullable=False),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("claimed_at", TIMESTAMP),
    Column("lease_expires_at", TIMESTAMP),
    Column("finished_at", TIMESTAMP),
    Column("failed_at", TIMESTAMP),
    Column("error", Text),
    Column("lease_owner", String(64)),
    Index("ix_replay_jobs_provider_pending", "provider_id", "finished_at", "failed_at", "id"),
)

sessions = Table(
    "sessions",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("expires_at", TIMESTAMP, nullable=False),
    # The fingerprint ties each session to the token used to issue it, so token rotation invalidates
    # existing sessions.
    Column("token_fingerprint", String(64), nullable=False),
    Index("ix_sessions_expires_at", "expires_at"),
)

image_cache = Table(
    "image_cache",
    metadata,
    # sha256 of the source URL: keying the endpoint this way avoids leaking source URLs into the UI.
    Column("url_hash", String(64), primary_key=True),
    Column("source_url", Text, nullable=False),
    # sha256 of the *bytes*, which deduplicates the same artwork arriving from several providers.
    Column("bytes_sha256", String(64)),
    Column("content_type", String(128)),
    Column("size_bytes", Integer),
    Column("fetched_at", TIMESTAMP),
    Column("failed_at", TIMESTAMP),
    Column("failure_count", Integer, nullable=False, server_default=text("0")),
    Index("ix_image_cache_bytes_sha256", "bytes_sha256"),
)
