"""Request hardening (14F): failed-login limits, the body size cap and CORS."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.limits import LoginLimiter
from app.db.session import get_session
from app.main import create_app
from app.services.auth import create_user


@pytest.fixture
def api(db_session):
    application = create_app(get_settings().model_copy(update={"login_max_attempts": 3}))

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    return application


@pytest.fixture
async def client(api):
    transport = httpx.ASGITransport(app=api)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def login(client, email, password):
    return await client.post("/auth/login", json={"email": email, "password": password})


async def test_failed_logins_are_limited_per_email(client, db_session):
    await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    await db_session.commit()
    for _ in range(3):
        assert (await login(client, "owner@example.com", "wrong password")).status_code == 401
    resp = await login(client, "owner@example.com", "correct horse battery")
    assert resp.status_code == 429  # refused before the password is checked
    assert int(resp.headers["retry-after"]) > 0
    assert resp.json()["error"]["code"] == "too_many_attempts"


async def test_a_successful_login_clears_the_count(client, db_session):
    await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    await db_session.commit()
    for _ in range(2):
        await login(client, "owner@example.com", "wrong password")
    assert (await login(client, "owner@example.com", "correct horse battery")).status_code == 200
    for _ in range(2):
        assert (await login(client, "owner@example.com", "wrong")).status_code == 401


def test_limiter_window_expires():
    now = [0.0]
    limiter = LoginLimiter(2, 60, clock=lambda: now[0])
    limiter.failed("email:a")
    limiter.failed("email:a")
    with pytest.raises(Exception, match="Too many"):
        limiter.check("email:a")
    now[0] = 61
    limiter.check("email:a")  # the window moved on


def _app(**values) -> TestClient:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test",
        database_url="postgresql+asyncpg://u:p@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        cors_origins="http://localhost:3000",
        **values,
    )
    return TestClient(create_app(settings), raise_server_exceptions=False)


def test_bodies_over_the_cap_are_refused():
    client = _app(max_request_bytes=10_000)
    resp = client.post(
        "/auth/login", content=b"x" * 20_000, headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "body_too_large"

    def chunks():
        for _ in range(5):
            yield b"x" * 5_000

    resp = client.post(
        "/auth/login", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == 413


def test_cors_allows_only_the_headers_and_methods_the_app_uses():
    client = _app()
    preflight = {
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "authorization, x-workspace-id, content-type",
    }
    assert client.options("/health", headers=preflight).status_code == 200
    odd = {**preflight, "Access-Control-Request-Headers": "x-evil"}
    assert client.options("/health", headers=odd).status_code == 400
    trace = {**preflight, "Access-Control-Request-Method": "TRACE"}
    assert client.options("/health", headers=trace).status_code == 400
