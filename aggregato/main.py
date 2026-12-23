"""The API process: app factory, HTTP routes, static assets, and startup migrations.

The API serves the contract under ``/api/v1`` and the built SPA on other paths. Authentication and
authorization are enforced by the server. Syncs run in the separate worker process; import-linter
forbids ``aggregato.api`` from importing ``aggregato.sync``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import RequestResponseEndpoint

from aggregato import __version__
from aggregato.api.deps import CSRF_HEADER, register_auth, require_auth
from aggregato.api.errors import register_error_handlers
from aggregato.api.live import LiveSnapshots
from aggregato.api.routes import (
    auth,
    creators,
    entries,
    export,
    health,
    identity,
    images,
    imports,
    now_playing,
    opinions,
    providers,
    resolution,
    runs,
    stats,
    sync_requests,
    works,
)
from aggregato.api.routes import settings as settings_routes
from aggregato.config import Config, load_config
from aggregato.db.engine import create_engine
from aggregato.db.migrate import upgrade_to_head
from aggregato.domain.clock import SYSTEM_CLOCK, Clock
from aggregato.logging import configure_logging

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
_DOCS_PATH = f"{API_PREFIX}/docs"

_CONTENT_POLICY = (
    "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; "
    "object-src 'none'; img-src 'self' data:; connect-src 'self'; script-src 'self'{docs}; "
    "style-src 'self'{docs}"
)
"""Everything the SPA needs is its own file, so no page may run inline code or load a CDN's. The
one exception is the API reference, which FastAPI generates that way."""


def create_app(
    config: Config | None = None,
    *,
    run_migrations: bool = True,
    clock: Clock = SYSTEM_CLOCK,
) -> FastAPI:
    """Build the application.

    Args:
        config: Loaded configuration, or ``None`` to load it from the environment. Injectable so a
            test builds an app without touching the real environment.
        run_migrations: Whether to apply migrations during application startup. Tests that build
            their own schema pass ``False``.
        clock: Injectable UTC time source for request-side timestamps.

    Returns:
        A configured ``FastAPI`` app.

    Raises:
        aggregato.config.MissingTokenError: ``api.token`` is unset. Startup fails rather than
            serving; it remains required for protected requests even when public read-only access
            is enabled. Invalid provider settings are isolated and do not prevent startup.
    """
    settings = config or load_config()
    engine = create_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        if run_migrations:
            # Alembic's environment calls asyncio.run, so run it in a thread rather than inside
            # lifespan's active event loop.
            #
            # Apply migrations before this API process serves requests. The worker also migrates
            # under its own startup lock, so either process may perform the upgrade first.
            await asyncio.to_thread(upgrade_to_head, settings.database_url)
        yield
        await engine.dispose()

    app = FastAPI(
        title="Aggregato",
        version=__version__,
        lifespan=lifespan,
        # Apply authentication to every route by default; public routes opt out explicitly.
        dependencies=[Depends(require_auth)],
        docs_url=_DOCS_PATH,
        # A second viewer of the same document, which would need the relaxed content policy too.
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    app.state.clock = clock
    app.state.live = LiveSnapshots()

    register_error_handlers(app)
    register_auth(app, config=settings, engine=engine)
    _add_security_headers(app)
    _mount_cors(app, settings)

    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(entries.router, prefix=API_PREFIX)
    app.include_router(works.router, prefix=API_PREFIX)
    app.include_router(opinions.router, prefix=API_PREFIX)
    app.include_router(creators.router, prefix=API_PREFIX)
    app.include_router(identity.router, prefix=API_PREFIX)
    app.include_router(resolution.router, prefix=API_PREFIX)
    app.include_router(images.router, prefix=API_PREFIX)
    app.include_router(now_playing.router, prefix=API_PREFIX)
    app.include_router(providers.router, prefix=API_PREFIX)
    app.include_router(sync_requests.router, prefix=API_PREFIX)
    app.include_router(imports.router, prefix=API_PREFIX)
    app.include_router(runs.router, prefix=API_PREFIX)
    app.include_router(stats.router, prefix=API_PREFIX)
    app.include_router(export.router, prefix=API_PREFIX)
    app.include_router(settings_routes.router, prefix=API_PREFIX)

    _mount_frontend(app, settings)
    return app


def _add_security_headers(app: FastAPI) -> None:
    """Set baseline browser isolation headers on API, SPA, and cached media responses."""

    @app.middleware("http")
    async def security_headers(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        if request.url.path.startswith(f"{API_PREFIX}/"):
            # An API answer belongs to the credential that asked for it. Without this, a CDN rule
            # that caches everything stores authenticated JSON and serves it to anyone requesting
            # the URL, and the browser reuses it for the CDN's TTL, so a page reloaded after a write
            # shows stale data. Routes with a deliberate policy (cached images) keep their own.
            response.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.startswith("/assets/") and response.status_code < 400:
            # Vite puts a hash of the content in the name, so a file never changes under its name.
            response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        else:
            # The page naming those files does change, with every release.
            response.headers.setdefault("Cache-Control", "no-cache")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            _CONTENT_POLICY.format(
                docs=" 'unsafe-inline' https://cdn.jsdelivr.net"
                if request.url.path == _DOCS_PATH
                else ""
            ),
        )
        return response


def _mount_cors(app: FastAPI, settings: Config) -> None:
    """Answer cross-origin preflights, for the origins the operator listed and no others.

    Nothing is mounted unless ``api.cors_origins`` is set, and that is the normal case: the API
    serves the SPA from its own origin and Vite proxies ``/api`` in development, so a browser does
    not preflight either setup. Without this middleware, ``OPTIONS`` on an API path returns 405
    because no route declares that method; a 200 without ``Access-Control-Allow-Origin`` would still
    fail the browser's preflight check.

    Mounted as middleware rather than per-route handlers because a preflight arrives *without*
    credentials — browsers strip ``Authorization`` and cookies from it — so it has to be answered
    before the app-wide ``require_auth`` dependency, which would otherwise 401 it.
    """
    origins = settings.api.cors_origins
    if not origins:
        return
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(origins),
        # The session cookie is the point: without this a cross-origin SPA could only ever use a
        # bearer token, and `POST /auth/session` would set a cookie the browser discards.
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        # X-CSRF-Token is what makes a cookie-authenticated write possible at all (api/deps.py);
        # omitting it here would let the preflight pass and then block every write.
        allow_headers=["Authorization", "Content-Type", CSRF_HEADER],
    )
    log.info("CORS enabled for %s", ", ".join(origins))


def _mount_frontend(app: FastAPI, settings: Config) -> None:
    """Serve the built SPA, if it was built.

    Absent in a development checkout, where Vite serves the frontend on its own port and proxies
    ``/api`` here — so a missing directory is normal rather than an error.

    Client-side routes need the index page: a browser reloading ``/works/abc`` asks the server for
    a path only the SPA router knows, so anything that is not under ``/api`` and not a real file
    falls back to ``index.html``.
    """
    configured_dir = settings.static_dir
    if configured_dir is None or not configured_dir.is_dir():
        log.info("no built frontend at %s; serving the API only", configured_dir)
        return
    static_dir = configured_dir.resolve()

    assets = static_dir / "assets"
    if _contained_path(static_dir, assets) is not None and assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = _contained_path(static_dir, static_dir / path)
        if candidate is None:
            raise HTTPException(status_code=404)
        if path and candidate.is_file():
            return FileResponse(candidate)
        index = _contained_path(static_dir, static_dir / "index.html")
        if index is None:
            raise HTTPException(status_code=404)
        return FileResponse(index)


def _contained_path(root: Path, candidate: Path) -> Path | None:
    """Resolve a configured asset only when it remains inside the frontend root."""
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved


def __getattr__(name: str) -> object:
    """Build ``app`` on first access, for ``uvicorn aggregato.main:app``.

    Lazy (PEP 562) rather than a module-level ``app = create_app()``, because that would load
    configuration merely by importing this module — so a test importing :func:`create_app` would
    need ``AGGREGATO_TOKEN`` set, and a missing token would surface as an import error in places it
    has no business surfacing.

    Accessing ``app`` DOES load configuration and will fail if ``api.token`` is unset, which is
    correct: uvicorn then reports a startup failure rather than serving and 500-ing per request.
    """
    if name == "app":
        configure_logging()
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
