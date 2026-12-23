"""Authentication contract, including the optional public read-only mode.

The app assembled here is the one ``main.py`` builds: the app-level ``require_auth`` dependency,
the real error handlers, the real ``POST /auth/session``, and two throwaway routes standing in for
every other endpoint. Driven in-process through ``httpx2.ASGITransport``, over a temp-file SQLite
database, so the autouse socket blocker in ``tests/conftest.py`` is satisfied.
"""

from __future__ import annotations

import asyncio
import hmac
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from aggregato.api import deps as auth_deps
from aggregato.api.deps import (
    CSRF_COOKIE,
    CSRF_HEADER,
    SESSION_COOKIE,
    AuthContext,
    register_auth,
    require_auth,
)
from aggregato.api.errors import PROBLEM_MEDIA_TYPE, register_error_handlers
from aggregato.api.routes import auth
from aggregato.config import Config, load_config
from aggregato.db.engine import create_engine, transaction
from aggregato.db.schema import metadata, sessions
from tests.conftest import FrozenClock

TOKEN = "correct-horse-battery-staple"
AUTH_DEP = Depends(require_auth)  # module-level: ruff B008 forbids the call in a default


def _config(token: str, data_dir: Path) -> Config:
    return load_config(env={"AGGREGATO_TOKEN": token, "AGGREGATO_DATA": str(data_dir)})


@pytest.fixture
async def engine(data_dir: Path) -> AsyncIterator[AsyncEngine]:
    eng = create_engine(f"sqlite+aiosqlite:///{data_dir}/aggregato.db")
    async with eng.begin() as conn:
        await conn.run_sync(metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture
async def app(engine: AsyncEngine, data_dir: Path) -> FastAPI:
    """The real assembly: auth enforced app-wide, so a route cannot opt out."""
    application = FastAPI(dependencies=[Depends(require_auth)])
    register_error_handlers(application)
    register_auth(application, config=_config(TOKEN, data_dir), engine=engine)
    application.include_router(auth.router)

    @application.get("/probe")
    async def probe(ctx: AuthContext = AUTH_DEP) -> dict[str, str]:
        return {"via": ctx.via}

    @application.post("/probe")
    async def write_probe() -> dict[str, bool]:
        return {"written": True}

    @application.get("/media/image/{hash}")
    async def image_probe(hash: str) -> dict[str, str]:
        return {"hash": hash}

    @application.post("/media/image/{hash}")
    async def image_write_probe(hash: str) -> dict[str, bool]:
        return {"written": True}

    return application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx2.AsyncClient]:
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


def _assert_problem(response: httpx2.Response, status: int) -> None:
    assert response.status_code == status
    assert response.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)
    body = response.json()
    assert body["status"] == status
    assert body["title"]


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/probe"), ("POST", "/probe"), ("POST", "/auth/session")],
)
async def test_no_endpoint_is_reachable_unauthenticated(
    client: httpx2.AsyncClient, method: str, path: str
) -> None:
    """: the default remains authenticated, and no 401 escapes as FastAPI's default shape."""
    _assert_problem(await client.request(method, path), 401)


async def test_cached_image_reads_without_credentials(client: httpx2.AsyncClient) -> None:
    """Covers are embeddable in an <img>, which carries no bearer header ."""
    response = await client.get(f"/media/image/{'a' * 64}")
    assert response.status_code == 200


async def test_the_image_exemption_is_reads_only(client: httpx2.AsyncClient) -> None:
    _assert_problem(await client.post(f"/media/image/{'a' * 64}"), 401)


async def test_public_readonly_mode_allows_reads_but_not_writes(
    client: httpx2.AsyncClient, app: FastAPI, data_dir: Path
) -> None:
    register_auth(
        app,
        config=load_config(
            env={
                "AGGREGATO_TOKEN": TOKEN,
                "AGGREGATO_ALLOW_UNAUTHENTICATED_READONLY": "true",
                "AGGREGATO_DATA": str(data_dir),
            }
        ),
        engine=app.state.engine,
    )

    response = await client.get("/probe")
    assert response.status_code == 200
    assert response.json() == {"via": "public"}
    session = await client.get("/auth/session")
    assert session.json() == {"via": "public", "readonly": True}
    client.cookies.set(SESSION_COOKIE, "stale-session")
    assert (await client.get("/probe")).json() == {"via": "public"}
    _assert_problem(await client.post("/probe"), 401)
    _assert_problem(await client.post("/auth/session"), 401)


async def test_valid_bearer_authenticates(client: httpx2.AsyncClient) -> None:
    response = await client.get("/probe", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    assert response.json() == {"via": "bearer"}


async def test_wrong_bearer_is_rejected(client: httpx2.AsyncClient) -> None:
    _assert_problem(await client.get("/probe", headers={"Authorization": "Bearer nope"}), 401)


async def test_bearer_differing_only_in_length_is_rejected(client: httpx2.AsyncClient) -> None:
    """A prefix of the real token must not pass — the comparison is constant-time, not a prefix."""
    for candidate in (TOKEN[:-1], TOKEN + "x"):
        _assert_problem(
            await client.get("/probe", headers={"Authorization": f"Bearer {candidate}"}), 401
        )


async def test_session_exchange_sets_httponly_cookie(client: httpx2.AsyncClient) -> None:
    response = await client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 204
    session_cookie = next(
        value for key, value in response.headers.multi_items() if key.lower() == "set-cookie"
    )
    assert session_cookie.startswith(f"{SESSION_COOKIE}=")
    assert "HttpOnly" in session_cookie
    assert "SameSite=lax" in session_cookie
    # Plain HTTP is a supported LAN deployment, so Secure must not be forced on .
    assert "Secure" not in session_cookie
    assert client.cookies[CSRF_COOKIE]


async def test_session_exchange_marks_cookies_secure_over_https(
    app: FastAPI,
) -> None:
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="https://t") as secure_client:
        response = await secure_client.post(
            "/auth/session", headers={"Authorization": f"Bearer {TOKEN}"}
        )
    assert response.status_code == 204
    assert all("Secure" in value for value in response.headers.get_list("set-cookie"))


async def test_concurrent_session_issuance_keeps_the_active_cap(
    client: httpx2.AsyncClient,
    engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_deps, "MAX_ACTIVE_SESSIONS", 2)
    responses = await asyncio.gather(
        *(
            client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
            for _ in range(8)
        )
    )
    assert all(response.status_code == 204 for response in responses)
    async with transaction(engine) as conn:
        count = await conn.scalar(select(func.count()).select_from(sessions))
    assert count == 2


async def test_postgres_session_issuance_uses_a_transaction_lock() -> None:
    conn = AsyncMock()
    conn.dialect = SimpleNamespace(name="postgresql")

    await auth_deps._lock_session_issuance(conn)

    statement = conn.execute.await_args.args[0]
    assert "pg_advisory_xact_lock" in str(statement)


async def test_cookie_authenticates_a_get(client: httpx2.AsyncClient) -> None:
    await client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    response = await client.get("/probe")
    assert response.status_code == 200
    assert response.json() == {"via": "cookie"}


async def test_cookie_write_without_csrf_is_rejected(client: httpx2.AsyncClient) -> None:
    await client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    _assert_problem(await client.post("/probe"), 403)


async def test_cookie_write_with_csrf_succeeds(client: httpx2.AsyncClient) -> None:
    await client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    response = await client.post("/probe", headers={CSRF_HEADER: client.cookies[CSRF_COOKIE]})
    assert response.status_code == 200


async def test_cookie_write_with_wrong_csrf_is_rejected(client: httpx2.AsyncClient) -> None:
    await client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    _assert_problem(await client.post("/probe", headers={CSRF_HEADER: "forged"}), 403)


async def test_bearer_write_needs_no_csrf(client: httpx2.AsyncClient) -> None:
    """A browser never attaches a bearer token by itself, so there is nothing to forge ."""
    response = await client.post("/probe", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200


async def test_expired_session_is_rejected(client: httpx2.AsyncClient, engine: AsyncEngine) -> None:
    session_id = "expired-session-id"
    past = datetime.now(UTC) - timedelta(days=1)
    async with transaction(engine) as conn:
        await conn.execute(
            sessions.insert().values(
                id=session_id,
                created_at=past - timedelta(days=14),
                expires_at=past,
                token_fingerprint=sha256(TOKEN.encode()).hexdigest(),
            )
        )
    signature = hmac.new(TOKEN.encode(), session_id.encode(), sha256).hexdigest()
    client.cookies.set(SESSION_COOKIE, f"{session_id}.{signature}")
    _assert_problem(await client.get("/probe"), 401)


async def test_rotating_the_token_invalidates_an_existing_session(
    client: httpx2.AsyncClient, app: FastAPI, data_dir: Path
) -> None:
    """The whole reason sessions live in the database and carry a token fingerprint ."""
    await client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    assert (await client.get("/probe")).status_code == 200

    rotated = "a-freshly-rotated-token"
    app.state.config = _config(rotated, data_dir)

    _assert_problem(await client.get("/probe"), 401)
    _assert_problem(await client.get("/probe", headers={"Authorization": f"Bearer {TOKEN}"}), 401)

    # Re-sign the surviving session id under the *new* token, so the signature check passes and the
    # only thing left to reject it is the stored token_fingerprint.
    session_id = client.cookies[SESSION_COOKIE].rpartition(".")[0]
    signature = hmac.new(rotated.encode(), session_id.encode(), sha256).hexdigest()
    client.cookies.set(SESSION_COOKIE, f"{session_id}.{signature}")
    _assert_problem(await client.get("/probe"), 401)


# --- The optional read-only token ------------------------------------------------------------

READONLY = "read-only-horse-battery-staple"


@pytest.fixture
async def readonly_app(engine: AsyncEngine, app: FastAPI, data_dir: Path) -> FastAPI:
    """The same app, with ``api.readonly_token`` configured."""
    register_auth(
        app,
        config=load_config(
            env={
                "AGGREGATO_TOKEN": TOKEN,
                "AGGREGATO_READONLY_TOKEN": READONLY,
                "AGGREGATO_DATA": str(data_dir),
            }
        ),
        engine=engine,
    )
    return app


@pytest.fixture
async def readonly_client(readonly_app: FastAPI) -> AsyncIterator[httpx2.AsyncClient]:
    transport = httpx2.ASGITransport(app=readonly_app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def test_readonly_token_reads(readonly_client: httpx2.AsyncClient) -> None:
    response = await readonly_client.get("/probe", headers={"Authorization": f"Bearer {READONLY}"})
    assert response.status_code == 200
    assert response.json() == {"via": "bearer"}


async def test_readonly_token_cannot_write(readonly_client: httpx2.AsyncClient) -> None:
    _assert_problem(
        await readonly_client.post("/probe", headers={"Authorization": f"Bearer {READONLY}"}), 403
    )


async def test_readonly_token_reports_itself(readonly_client: httpx2.AsyncClient) -> None:
    """What the SPA reads to render itself read-only."""
    response = await readonly_client.get(
        "/auth/session", headers={"Authorization": f"Bearer {READONLY}"}
    )
    assert response.json() == {"via": "bearer", "readonly": True}


async def test_full_token_is_not_readonly(client: httpx2.AsyncClient) -> None:
    response = await client.get("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.json() == {"via": "bearer", "readonly": False}


async def test_readonly_session_cookie_reads_but_cannot_write(
    readonly_client: httpx2.AsyncClient,
) -> None:
    """The SPA path: the read-only token buys a cookie, and the cookie is read-only too (
    forbids keeping the token in page source, so the exchange has to be allowed)."""
    exchange = await readonly_client.post(
        "/auth/session", headers={"Authorization": f"Bearer {READONLY}"}
    )
    assert exchange.status_code == 204
    assert readonly_client.cookies[SESSION_COOKIE]

    session = await readonly_client.get("/auth/session")
    assert session.json() == {"via": "cookie", "readonly": True}
    # A valid CSRF token is attached by the client fixture's cookie jar, so the 403 is the read-only
    # refusal and not the CSRF one.
    _assert_problem(
        await readonly_client.post(
            "/probe", headers={CSRF_HEADER: readonly_client.cookies[CSRF_COOKIE]}
        ),
        403,
    )


async def test_full_session_cookie_still_writes(readonly_client: httpx2.AsyncClient) -> None:
    """Configuring a read-only token must not restrict the real one's session."""
    await readonly_client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    session = await readonly_client.get("/auth/session")
    assert session.json() == {"via": "cookie", "readonly": False}
    response = await readonly_client.post(
        "/probe", headers={CSRF_HEADER: readonly_client.cookies[CSRF_COOKIE]}
    )
    assert response.status_code == 200


async def test_readonly_token_is_not_accepted_when_unconfigured(
    client: httpx2.AsyncClient,
) -> None:
    """The default config has no read-only token, so that value is just a wrong token."""
    _assert_problem(
        await client.get("/probe", headers={"Authorization": f"Bearer {READONLY}"}), 401
    )


# --- Limiting wrong tokens ------------------------------------------------------------------------


def _from(app: FastAPI, host: str) -> httpx2.AsyncClient:
    """A client connecting from ``host``."""
    transport = httpx2.ASGITransport(app=app, client=(host, 40000))
    return httpx2.AsyncClient(transport=transport, base_url="http://t")


async def _guess(client: httpx2.AsyncClient, times: int) -> list[int]:
    wrong = {"Authorization": "Bearer wrong"}
    return [(await client.get("/probe", headers=wrong)).status_code for _ in range(times)]


async def test_wrong_tokens_are_limited_until_the_window_passes(
    app: FastAPI, clock: FrozenClock
) -> None:
    app.state.clock = clock
    right = {"Authorization": f"Bearer {TOKEN}"}
    async with _from(app, "203.0.113.7") as guesser:
        assert await _guess(guesser, 21) == [401] * 20 + [429]
        _assert_problem(await guesser.get("/probe", headers=right), 429)
        _assert_problem(await guesser.post("/auth/session", headers=right), 429)
        clock.advance(timedelta(minutes=1))
        assert (await guesser.get("/probe", headers=right)).status_code == 200


async def test_a_signed_in_browser_is_not_locked_out_by_someone_on_the_same_address(
    app: FastAPI,
) -> None:
    async with _from(app, "203.0.113.7") as browser, _from(app, "203.0.113.7") as guesser:
        await browser.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
        assert 429 in await _guess(guesser, 30)
        assert (await browser.get("/probe")).json() == {"via": "cookie"}


@pytest.mark.parametrize("cookies", [{}, {SESSION_COOKIE: "left-over.from-an-old-token"}])
async def test_requests_without_a_token_do_not_use_up_login_attempts(
    app: FastAPI, cookies: dict[str, str]
) -> None:
    async with _from(app, "203.0.113.7") as client:
        client.cookies.update(cookies)
        for _ in range(30):
            _assert_problem(await client.get("/probe"), 401)
        signed_in = await client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    assert signed_in.status_code == 204


@pytest.mark.parametrize(
    ("guesser", "other", "expected"),
    [
        ("203.0.113.7", "203.0.113.8", 200),
        ("2001:db8:1:1::1", "2001:db8:1:1:ffff::2", 429),
        ("2001:db8:1:1::1", "2001:db8:1:2::1", 200),
        ("::ffff:203.0.113.7", "::ffff:203.0.113.8", 200),
    ],
)
async def test_clients_are_limited_separately_and_an_ipv6_network_is_one_client(
    app: FastAPI, guesser: str, other: str, expected: int
) -> None:
    async with _from(app, guesser) as first, _from(app, other) as second:
        await _guess(first, 20)
        response = await second.get("/probe", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == expected


@pytest.mark.parametrize(("token", "blocked"), [("readonly", True), (TOKEN, False)])
async def test_only_the_full_token_resets_the_limit(
    engine: AsyncEngine, data_dir: Path, token: str, blocked: bool
) -> None:
    """Otherwise a read-only guest could guess the full token without limit."""
    app = FastAPI(dependencies=[Depends(require_auth)])
    register_error_handlers(app)
    config = load_config(
        env={
            "AGGREGATO_TOKEN": TOKEN,
            "AGGREGATO_READONLY_TOKEN": "readonly",
            "AGGREGATO_DATA": str(data_dir),
        }
    )
    register_auth(app, config=config, engine=engine)

    @app.get("/probe")
    async def probe() -> dict[str, bool]:
        return {"read": True}

    async with _from(app, "203.0.113.7") as client:
        for _ in range(3):
            await _guess(client, 10)
            await client.get("/probe", headers={"Authorization": f"Bearer {token}"})
        assert (await _guess(client, 1) == [429]) is blocked


def test_the_limiter_forgets_the_client_idle_longest(clock: FrozenClock) -> None:
    failures = auth_deps.AuthFailures()
    for _ in range(auth_deps.AUTH_FAILURE_LIMIT):
        failures.record("persistent", clock.now())
    for number in range(auth_deps._MAX_TRACKED_CLIENTS - 1):
        failures.record(f"client-{number}", clock.now())
    failures.record("persistent", clock.now())
    failures.record("one-more", clock.now())

    assert failures.exhausted("persistent", clock.now())
    assert len(failures._by_client) == auth_deps._MAX_TRACKED_CLIENTS


# --- Signing out ----------------------------------------------------------------------------------


async def test_signing_out_ends_the_session_for_every_copy_of_its_cookie(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    bearer = {"Authorization": f"Bearer {TOKEN}"}
    await client.post("/auth/session", headers=bearer)
    copied = dict(client.cookies)

    response = await client.delete(
        "/auth/session", headers={CSRF_HEADER: client.cookies[CSRF_COOKIE]}
    )

    assert response.status_code == 204
    assert not client.cookies
    async with _from(app, "203.0.113.7") as thief, _from(app, "203.0.113.8") as elsewhere:
        await elsewhere.post("/auth/session", headers=bearer)
        thief.cookies.update(copied)
        _assert_problem(await thief.get("/probe"), 401)
        assert (await elsewhere.get("/probe")).status_code == 200


async def test_signing_out_needs_the_csrf_header(client: httpx2.AsyncClient) -> None:
    await client.post("/auth/session", headers={"Authorization": f"Bearer {TOKEN}"})
    _assert_problem(await client.delete("/auth/session"), 403)
    assert (await client.get("/probe")).status_code == 200


async def test_signing_out_with_a_bearer_token_has_no_effect(client: httpx2.AsyncClient) -> None:
    bearer = {"Authorization": f"Bearer {TOKEN}"}
    assert (await client.delete("/auth/session", headers=bearer)).status_code == 204
    assert (await client.get("/probe", headers=bearer)).status_code == 200


async def test_a_readonly_session_can_sign_out(readonly_client: httpx2.AsyncClient) -> None:
    await readonly_client.post("/auth/session", headers={"Authorization": f"Bearer {READONLY}"})
    response = await readonly_client.delete(
        "/auth/session", headers={CSRF_HEADER: readonly_client.cookies[CSRF_COOKIE]}
    )
    assert response.status_code == 204
    _assert_problem(await readonly_client.get("/auth/session"), 401)
