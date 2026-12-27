# Operations

## Portable archive and restore

**Settings → Download archive** requires operator authentication and is available for an on-disk
SQLite database. It creates a ZIP with a consistent database snapshot, cached images, and public
configuration. The database copy omits configured secrets, sessions, import and replay jobs,
ingest-failure payloads, run logs, raw response diagnostics, and cursor state. The archive still
contains the personal history and retained provider-item payloads; keep it private.

To restore, run `uv sync --all-extras --dev` in a checkout with the project code, and use an empty
data directory:

```bash
uv run python -c 'from pathlib import Path; from aggregato.export import restore_archive; print(restore_archive(Path("backup.zip"), Path("./restored-data")))'
```

The helper validates the ZIP, stages its files, checks the SQLite database, and then publishes them
to the empty directory. It returns public configuration for review; it does not apply that
configuration. The restored database retains safe provider settings but disables every provider and
omits configured credentials and sessions. Retained platform payloads still contain private user
data. Set `AGGREGATO_DATA=./restored-data` and a fresh `AGGREGATO_TOKEN` when
starting the API and worker, then check providers and enter their credentials again. For Compose,
mount the restored directory at `/data` instead of using an empty volume.

The Settings archive is SQLite-only. For PostgreSQL, use PostgreSQL's backup and restore tools, and
preserve the configured image-cache directory separately. The portable ZIP omits operational
evidence; if failure payloads or diagnostics are needed, keep a separate private full database
backup. A native database backup preserves that evidence but also contains provider credentials,
sessions, and personal history, so keep it private.
For an on-disk SQLite database, Python's standard-library backup API includes committed WAL data:

```bash
uv run python -c 'import sqlite3; src=sqlite3.connect("data/aggregato.db"); dst=sqlite3.connect("private-database-copy.db"); src.backup(dst); dst.close(); src.close()'
```

Replace `data/aggregato.db` with the configured database path. Keep that copy private and preserve
the image-cache directory if you need a complete local instance backup.

## A provider reports `structure_changed`

`structure_changed` means the provider's page or export format changed. Aggregato does not retry
it: repeated automated requests would only hit the same incompatible format. The standard operator
response is:

1. Check the provider's action-required message and preserve the retained failure payload.
2. Pull the current release: `docker compose -f docker/compose.yml pull`.
3. Restart it: `docker compose -f docker/compose.yml up -d`.
4. Trigger one provider sync from the Providers screen. If it still reports `structure_changed`,
   file an issue with the provider id and the sanitized failure context; do not keep retrying it.

## A migration went wrong

The worker holds its single-owner database lock before it applies migrations and recovers interrupted
runs. SQLite migrations use a separate lock as well, so they serialize with migrations from API
startup. `aggregato.db.migrate` creates a timestamped copy beside the SQLite database only when a
migration is pending and the database already exists; names look like
`aggregato.db.YYYYMMDDTHHMMSSffffff.bak`. Backups use sqlite3's backup API rather than `cp`, so each
copy includes committed WAL data. No migration backup is made for PostgreSQL, an in-memory database,
a new SQLite database, or a SQLite database already at head. The copies are not pruned automatically;
manage their storage yourself. Migrations are forward-only; see
[the migration rules](data-model.md#migrations).

Two failure modes look different and are both recoverable.

**Startup loops on `Can't locate revision identified by 'NNNN'`.** The database is stamped at a
revision whose file is not in the running image — usually a revision that was applied and then
deleted or renumbered in the checkout. Nothing is wrong with the data. Restore the missing revision
file, matching that id, and restart. Do not "fix" it by stamping the database backwards. A failed
migration can leave another timestamped pre-migration backup on each restart while work is still
pending. A scheduler that keeps failing is restarted less and less often, up to five minutes apart,
but it can still fill `/data` if left alone, and so can a container that restarts as a whole. Once it
is healthy, review and remove surplus copies yourself, keeping a backup from before the migration.

**A migration applied cleanly but rows are missing.** The likeliest cause on SQLite is a table
rebuild that cascaded into child tables ([migration rules](data-model.md#migrations)). Roll back to
the backup after obtaining a corrected release or repair instructions. Do not restart the same
failing migration. First identify a backup that contains the missing rows by checking its
`alembic_version` and row counts for `entries` and `opinions`. The example below assumes the default
SQLite path; substitute the configured path when using a different one.
Run the commands from the same Compose project as the deployment. If it uses a custom project name,
pass that same `-p <name>` option to each command.

```bash
docker compose -f docker/compose.yml stop aggregato
docker compose -f docker/compose.yml run --rm --no-deps --entrypoint python aggregato -c "
import sqlite3, glob, os, shutil
live = '/data/aggregato.db'
shutil.copy2(live, live + '.broken')                # keep the evidence
for sidecar in glob.glob(live + '-*'): os.remove(sidecar)   # a stale -wal over a restored db is corruption
with sqlite3.connect('/data/aggregato.db.TIMESTAMP.bak') as src, sqlite3.connect(live + '.tmp') as dst:
    src.backup(dst)
os.replace(live + '.tmp', live)
"
docker compose -f docker/compose.yml start aggregato
```

The Compose `run` command uses the backend service's configured `/data` mount and project volume.
After restart, check `pragma integrity_check` and `pragma foreign_key_check`; both should return clean
results.

## Retention and storage growth

The defaults retain resolved ingest-failure payloads for 90 days, successful sync history for 30
days, and failed or partial runs for 180 days. Unresolved ingest failures are kept until they are
replayed or otherwise resolved. Provider-item payloads are the normalization-replay source and are
not currently removed by the cleanup worker, even when the similarly named retention setting is
lowered. Failures are intentionally retained because they are the evidence needed to repair a
provider or replay a poison record. The cleanup worker runs at startup and then daily.

Storage usage in Settings separates `database_bytes`, `raw_payload_bytes`, and image-cache bytes.
`raw_payload_bytes` estimates the UTF-8 byte length of the database-rendered JSON for retained
provider-item and ingest-failure payloads; it is not physical database usage and excludes indexes
and other overhead. `database_bytes` sums the active on-disk SQLite database and its `-wal` and
`-shm` files. It reports zero for PostgreSQL and in-memory SQLite. Image-cache bytes come from the
cached image sizes recorded by the service. Turning off image caching returns a local placeholder
immediately; the cleanup worker then removes the image files. Small copies for lists are kept in
`thumbnails` beside `images`; they are made again when needed, so neither the reported size nor a
backup includes them. Portable archives omit
ingest-failure payloads and diagnostics; keep a private full database backup if that evidence must
be retained.

## API limits and asynchronous work

Collection endpoints use keyset pagination. `limit` defaults to 50 and is clamped to 1–200; a
non-null `next_cursor` means another page is available. There is no offset mode. Title and review
search conditions run in the database query before the page limit is applied. A work-detail response
embeds only the 200 newest live entries and 200 newest opinions for that work; those embedded lists
do not have separate pagination.

`POST /providers/{id}/sync` and `POST /providers/{id}/import` return `202` after queueing work.
The returned `lineage_id` groups the attempts; consult provider run history for `running`, `partial`,
`failed`, or eventual `success` rather than treating the queue response as completion. The check
endpoint queues an isolated credential check and returns immediately; its result appears in
`Provider.last_check`. It can contact the platform while the provider is disabled. The last-run
endpoint reads history without making a platform request.

Imports accept `.csv`, `.rss`, and `.xml` filenames up to 50 MiB. The upload is written under the
private `/data/imports/<provider>` directory before the worker validates it. Completed and failed
orphan files are removed by the daily cleanup job; queued or leased jobs keep their referenced file.
Provider-specific parse failures remain in the ingest-failure queue with their retained payload for
operator diagnosis or replay. The failure endpoint and raw diagnostic routes require operator
authentication; read-only access does not include those payloads.

Recoverable transport and server failures use the retry ladder. Authentication, blocking, and
structure-change failures do not retry automatically and move the provider to `degraded`; fix the
configuration or provider issue, then trigger a manual sync. The provider status and last error are
also visible through `/health` and the Providers screen.

## Behind a CDN or caching proxy

Every `/api/` response is private to the credential that requested it, and is sent with
`Cache-Control: no-store`. A CDN rule that caches everything regardless of origin headers would still
store those responses and serve them to anyone requesting the same URL, without credentials. Exclude
`/api/` from caching on the CDN as well: on Cloudflare, add a Cache Rule matching
`starts_with(http.request.uri.path, "/api/")` for the instance's hostname, set it to *Bypass cache*,
and order it after any rule that caches the host. Purge the hostname after adding it.

## Behind a reverse proxy

The frontend container passes the client's address and scheme to the API. The API uses the address to
limit wrong tokens (20 a minute for each client; signed-in browsers are never limited) and the scheme
to mark cookies `Secure`. A reverse proxy in front must send `X-Forwarded-For` and
`X-Forwarded-Proto`, as Caddy, Traefik, and Cloudflare Tunnel do by default. It must connect from a
private address, which a proxy on the same host or Docker network does.

`docker/compose.yml` makes the API trust the frontend container through
`AGGREGATO_FORWARDED_ALLOW_IPS`. With an older copy of that file, or your own, set it to the range of
the Docker network. Otherwise all clients share one limit.

## Provider configuration in Docker

The normal Compose stack has two long-lived containers: `aggregato` runs the API and scheduler, and
`frontend` serves the built SPA and proxies `/api` to it. `docker compose -f docker/compose.yml pull`
pulls both release images. Only the frontend publishes a host port (8000 by default); set
`AGGREGATO_FRONTEND_PORT` to choose another one. The development overlay replaces both images with
local builds and enables Vite and API hot reload.

Settings saved from the Providers screen are stored in the archive database at
`/data/aggregato.db`. Docker Compose mounts `/data` on the named `aggregato-data` volume, so those
settings survive `docker compose stop`, `docker compose up`, image upgrades, and `docker compose
down`. Do not run `docker compose down --volumes` (or remove `aggregato-data`) unless the whole
archive, including provider settings, is intentionally being discarded. YAML-mounted provider
settings remain file-pinned and cannot be changed from the web.

Disabling a provider during an operation prevents future scheduled work but does not cancel the
active operation. Its status remains `syncing` until that operation finishes. Provider configuration
changes return `409` during that time; retry after completion.

Only one scheduler worker may own a database at a time. SQLite uses a sidecar file lock, and
PostgreSQL uses a session advisory lock. On shutdown, the worker stops admitting syncs, allows active
syncs up to three seconds to finish, then cancels and reaps remaining children while stopping the
now-playing monitor. It disposes the database engine after that shutdown work completes.

## Rootless Podman

`podman/` holds [Quadlet](https://docs.podman.io/en/latest/markdown/podman-systemd.unit.5.html) units
that run the release images as systemd user services. No daemon runs as root, and the root account
inside a container is an ordinary user on the host. The units also drop the capabilities the
containers do not need and mount their root filesystems read-only. They are tested with Podman 5.4 and
6.2.

As the user that will run Aggregato, from a checkout or an unpacked release:

```bash
mkdir -p ~/.config/containers/systemd
cp podman/* ~/.config/containers/systemd/
(umask 077; echo "AGGREGATO_TOKEN=$(openssl rand -hex 32)" > ~/.config/aggregato.env)
systemctl --user daemon-reload
systemctl --user start aggregato-frontend
loginctl enable-linger   # start at boot, and keep running after you log out
```

Open <http://localhost:8000> and sign in with the token in `~/.config/aggregato.env`. Other settings
from `.env.example` go in that file too, except `AGGREGATO_DATA`, `AGGREGATO_HOST`,
`AGGREGATO_PORT`, and `AGGREGATO_FORWARDED_ALLOW_IPS`, which the unit sets. Restart
`aggregato.service` after changing it.

The web UI listens on loopback only. To change the port, or anything else, add a drop-in instead of
editing the unit, so that an upgrade can replace it. For example, in
`~/.config/containers/systemd/aggregato-frontend.container.d/port.conf`:

```ini
[Container]
# The empty line clears the default.
PublishPort=
PublishPort=127.0.0.1:5173:80
```

To upgrade, copy the units from the new release over the old ones, then run
`systemctl --user daemon-reload` and `systemctl --user restart aggregato aggregato-frontend`. Read
the logs with `journalctl --user -u aggregato`.

The archive is in the `aggregato-data` volume of that user. `podman volume rm aggregato-data` deletes
it.

### Moving from Docker Compose

Stop the Compose stack first, so that nothing writes to the database during the copy, and leave its
volume in place until the new service works. Create the units and `~/.config/aggregato.env` as above,
reusing the token from the Compose stack, but copy the archive before the first start:

```bash
docker compose -f docker/compose.yml stop
podman volume create aggregato-data
docker run --rm -v docker_aggregato-data:/data:ro --entrypoint tar \
  ghcr.io/minipps/aggregato:1.3.0 -C /data -cf - . | podman volume import aggregato-data -
systemctl --user start aggregato-frontend
```

Compose names the volume after its project, which is `docker` unless you set another one; check with
`docker volume ls`.
