# Changelog

## [1.3.1](https://github.com/minipps/aggregato/releases/tag/v1.3.1) — 2026-12-27 UTC

- Add [rootless Podman units](docs/operations.md#rootless-podman) that run the release images as
  systemd user services, with dropped capabilities and a read-only root filesystem.
- List Backloggd and YouTube Music among the platforms in the README, describe how a provider is
  connected since 1.3.0, and correct the YAML examples for Hardcover, Backloggd, and YouTube Music,
  which the configuration loader refused.
- Give the app a cat as its mark: *gato* is Spanish for cat. The four tiles of the old one are still
  there, now with ears.
- Soften the interface in both themes: rounded headings, round controls, and flat cards without
  outlines. Entries of a day share one card, the themes in Settings are one switch, and a cat sleeps
  on pages that have nothing to show.

## [1.3.0](https://github.com/minipps/aggregato/releases/tag/v1.3.0) — 2026-12-23 UTC

### Interface

- Follow the light or dark theme of the device, or a choice made in Settings.
- Open on what is playing, the last seven days, and the works logged last. Browse the library as a
  grid of covers, the log by day, and creators by how often they were logged. Statistics cover one
  year or all of them, and each number leads to its entries.
- Connect a provider in one step: its settings are saved and tried, and it is turned on only when
  they work. Move the upkeep pages under **Manage**, with a count of what waits for you.
- List the sync history of all providers at once. Show names, covers, and creators in match
  questions, and find duplicates by searching for them instead of pasting ids.
- Add a **Sign out** button that ends the session on the server.

### Fixes

- Stop providers that share a work from renaming it on every resync, and keep match questions open
  until they are answered.
- Undo merges and decisions even after later syncs.
- Keep saved credentials when other settings of a provider change.
- Limit wrong tokens for each client, so that a stranger or an old tab cannot lock the operator out.
- Convert stored times with an offset to UTC on SQLite. The next sync corrects those already stored
  if their source still reports them.
- Find creators as typed, with accents or a leading article, and count each logged event once.
- Accept imports of up to 50 MiB through the bundled frontend, which refused more than 1 MB.
- Make provider checks work on PostgreSQL.

### Performance

- Skip records that have not changed, write in batches, and let downloads of different providers
  overlap on SQLite.
- Serve small copies of covers in lists, and wait before asking again for one that failed.
- Keep search writes fast in large archives, and match words by their beginning.

### Upgrade

Migrations 0023 to 0028 run at startup. SQLite is copied first; take a native backup of PostgreSQL
yourself. With your own copy of `docker/compose.yml`, add `AGGREGATO_FORWARDED_ALLOW_IPS` as
described [in the operations guide](docs/operations.md#behind-a-reverse-proxy), or all clients share
one limit for wrong tokens.

## [1.2.4](https://github.com/minipps/aggregato/releases/tag/v1.2.4) — 2026-12-14 UTC

- Send every API response with `Cache-Control: no-store`. A CDN that caches everything could store
  private responses and serve them without credentials; see
  [the operations guide](docs/operations.md#behind-a-cdn-or-caching-proxy).
- Store every ISBN as ISBN-13, so that the same book from Goodreads and Hardcover becomes one work.
  Migration 0022 rewrites stored identifiers and asks about conflicts instead of merging them.
- List a reading that several providers logged once in the log and the statistics.
- Add a favicon, and fix cover proportions and uneven filter rows.

## [1.2.3](https://github.com/minipps/aggregato/releases/tag/v1.2.3) — 2026-12-14 UTC

- Build the web interface without emulation, which had stopped the 1.2.2 frontend image.

## [1.2.2](https://github.com/minipps/aggregato/releases/tag/v1.2.2) — 2026-12-14 UTC

- Let the operator delete a log entry. Migration 0021 records it, so that no resync or replay brings
  the entry back.
- No frontend image was published for this version; use 1.2.3.

## [1.2.1](https://github.com/minipps/aggregato/releases/tag/v1.2.1) — 2026-12-04 UTC

- Add a Hardcover provider for books, read dates, progress, ratings, and reviews, using its official
  GraphQL API.

## [1.2.0](https://github.com/minipps/aggregato/releases/tag/v1.2.0) — 2026-11-20 UTC

- Refine the interface: aligned tiles, shared status badges, a full-width heatmap, ranked lists with
  bars, and readable sizes. Serve its typeface, Instrument Sans, from the instance itself.

## [1.1.2](https://github.com/minipps/aggregato/releases/tag/v1.1.2) — 2026-11-19 UTC

- Return the backend image to Python 3.14, because it could not be built on 3.15.
- No images were published for this version; use 1.2.0.

## [1.1.1](https://github.com/minipps/aggregato/releases/tag/v1.1.1) — 2026-11-14 UTC

- Fix syncs that timed out after the host was restarted.
- No backend image was published for this version; use 1.2.0.

## [1.1.0](https://github.com/minipps/aggregato/releases/tag/v1.1.0) — 2026-10-26 UTC

- Add providers for Serializd TV diaries, Backloggd reviews, and YouTube Music history. Serializd and
  YouTube Music use unofficial routes; see
  [the acquisition notes](docs/provider-acquisition-roadmap.md) for their limits.
- Isolate CI permissions and require an approval to publish a release.

## [1.0.0](https://github.com/minipps/aggregato/releases/tag/v1.0.0) — 2026-10-01 UTC

- Add a Spotify recently-played provider and a Media view for browsing works.
- Restrict archives and operational diagnostics to operators. Read-only run summaries hide logs,
  detailed errors, and cursors; response diagnostics retain only the method, sanitized endpoint,
  and status.
- Preserve valid data when normalization replay encounters a bad record or is interrupted, and
  retain manual creator splits through resync and merge/undo operations. Failed full runs cannot
  infer deletions.
- Enforce one scheduler worker per database and bound shutdown while provider children are cleaned
  up. Suspended history syncs resume only after an explicit enable, sync, or valid configuration
  change; checks and queued imports or replays remain available while disabled.
- Apply title and review search before pagination, preserve indexed keyset bounds for deep pages,
  and calculate weekly statistics by ISO week.
- Improve correction feedback, undo state, provider-check polling, settings, and session-aware live
  updates. Show when instance configuration locks image caching while preserving its saved
  preference, and report payload estimates and SQLite file size.
- Support WebSocket upgrades through the production proxy, release idle handlers on disconnect,
  contain backend static-file paths, and include the PostgreSQL driver in the backend image.
- License the project under AGPLv3 and add private vulnerability reporting; update provider,
  operations, and release guidance and remove stale specifications.

### Upgrade and data handling

The API applies pending migrations automatically at startup. This release adds forward-only
migrations [0019](aggregato/db/migrations/versions/0019_durable_creator_splits.py), which preserves
provenance for existing manual creator splits, and [0020](aggregato/db/migrations/versions/0020_entry_provider_item_index.py),
which indexes entry lookups by provider item. SQLite creates a pre-migration backup when an upgrade
is pending; PostgreSQL does not, so take a native backup before upgrading.

The portable archive is available only for on-disk SQLite. It omits configured credentials, sessions, queued
jobs, failure payloads, diagnostics, and cursor state, but still contains personal history and
retained provider payloads. Keep archives private. Full database backups can also contain
credentials and sessions and should remain private. Feed and recently-played sources expose limited
windows; a full resync cannot recover history the source no longer supplies. See the
[provider table](README.md#platforms) and [operations guide](docs/operations.md) for details.

## [0.2.5](https://github.com/minipps/aggregato/releases/tag/v0.2.5) — 2026-08-24 UTC

- Add provider now-playing updates over WebSockets.
- Add public read-only frontend access and improve sync history diagnostics.

## [0.2.4](https://github.com/minipps/aggregato/releases/tag/v0.2.4) — 2026-08-18 UTC

- Expose live sync progress and WebSocket status.

## [0.2.3](https://github.com/minipps/aggregato/releases/tag/v0.2.3) — 2026-08-10 UTC

- Refactor sync and provider surfaces.

## [0.2.2](https://github.com/minipps/aggregato/releases/tag/v0.2.2) — 2026-08-08 UTC

- Simplify image-cache validation.

## [0.2.1](https://github.com/minipps/aggregato/releases/tag/v0.2.1) — 2026-08-08 UTC

- Run the frontend in the production Docker stack and make the release script transactional.

## [0.2.0](https://github.com/minipps/aggregato/releases/tag/v0.2.0) — 2026-08-07 UTC

- Fix SQLite scheduler claim admission and retire unsupported podcast media types.
- Complete the adversarial review remediation backlog and update release examples automatically.

## [0.1.5](https://github.com/minipps/aggregato/releases/tag/v0.1.5) — 2026-08-04 UTC

- Update the frontend toolchain, fix blank provider settings and creator identifier resolution, and
  replace the over-time statistic with a daily activity heatmap.

## [0.1.4](https://github.com/minipps/aggregato/releases/tag/v0.1.4) — 2026-08-04 UTC

- Add the Bento-style Catppuccin Mocha interface, fix linked resolution decisions, and hide the
  fixture provider from API listings.

## [0.1.3](https://github.com/minipps/aggregato/releases/tag/v0.1.3) — 2026-08-04 UTC

- Serialize SQLite sync runs after restart; refresh Letterboxd RSS and infer its username from
  imports.
- Show safe provider settings and sync Goodreads bookshelf RSS.

## [0.1.2](https://github.com/minipps/aggregato/releases/tag/v0.1.2) — 2026-07-30 UTC

- Rename the `tv_series` and `anime_series` media types to `tv` and `anime`, and add a completed
  status filter for entries.
- Rate AniList using the account's score format and support configured cross-origin preflights.
- Forward optional API tokens and CORS origins through Compose, pass run payloads to the child on
  stdin, and serve cached covers without a credential.

## [0.1.1](https://github.com/minipps/aggregato/releases/tag/v0.1.1) — 2026-07-30 UTC

- Merge seasons into series, backfill artwork onto existing works, and use AniList's list status.
- Carry full-resync requests through to providers and add a release script matching tag-workflow
  checks.

## [0.1.0](https://github.com/minipps/aggregato/releases/tag/v0.1.0) — 2026-07-30 UTC

- Initial release; see its [commit history](https://github.com/minipps/aggregato/commits/v0.1.0).
