"""Rate limits, request ids, circuit breakers and uniform errors (15D)."""

import re
import uuid
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.circuit import CircuitBreaker, Guarded, State, get_breaker, reset_breakers
from app.core.config import get_settings
from app.core.errors import CODE_FORMAT, AppError, register_exception_handlers
from app.core.ratelimit import Limits, MemoryCounter, RateLimit, RedisCounter, bucket_for
from app.core.request_context import RequestId
from app.integrations.email.base import EmailSendError, get_email_provider
from app.integrations.llm.base import LLMUnavailable
from app.main import create_app

SECRET = "test-secret-for-rate-limits-only-000000"


def token(sub: str) -> str:
    return jwt.encode({"sub": sub}, SECRET, algorithm="HS256")


SMALL = Limits(default=5, expensive=2, webhook=50)


def small_app(counter, limits=SMALL) -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/things")
    async def things():
        return {"ok": True}

    @app.post("/discovery/runs")
    async def discover():
        return {"ok": True}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret detail")

    @app.get("/llm-down")
    async def llm_down():
        raise LLMUnavailable("groq timed out")

    app.add_middleware(RateLimit, counter=counter, limits=limits, secret=SECRET)
    app.add_middleware(RequestId)
    return app


# --- Rate limits --------------------------------------------------------------------------------


def test_burst_requests_receive_429():
    client = TestClient(small_app(MemoryCounter()))
    headers = {"Authorization": f"Bearer {token('alice')}"}
    codes = [client.get("/things", headers=headers).status_code for _ in range(7)]
    assert codes == [200] * 5 + [429] * 2
    refused = client.get("/things", headers=headers)
    assert refused.json()["error"]["code"] == "rate_limited"
    assert int(refused.headers["retry-after"]) >= 1
    assert refused.headers["x-ratelimit-remaining"] == "0"
    assert refused.json()["error"]["request_id"] == refused.headers["x-request-id"]
    # Another user has their own budget; health checks are never limited.
    assert client.get("/things", headers={"Authorization": f"Bearer {token('bob')}"}).is_success
    assert all(client.get("/health").is_success for _ in range(20))


def test_expensive_routes_have_a_lower_limit():
    client = TestClient(small_app(MemoryCounter()))
    headers = {"Authorization": f"Bearer {token('carol')}"}
    codes = [client.post("/discovery/runs", headers=headers).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert "AI or provider" in client.post("/discovery/runs", headers=headers).text
    # The default bucket is separate.
    assert client.get("/things", headers=headers).status_code == 200


def test_unsigned_tokens_fall_back_to_the_client_address():
    client = TestClient(small_app(MemoryCounter()))
    forged = jwt.encode({"sub": "someone"}, "wrong-secret", algorithm="HS256")
    codes = {
        client.get("/things", headers={"Authorization": f"Bearer {forged}-{i}"}).status_code
        for i in range(6)
    }
    assert 429 in codes  # all counted against the one address


def test_redis_outage_lets_requests_through():
    class Broken:
        async def hit(self, key, window):
            raise ConnectionError("redis down")

    client = TestClient(small_app(Broken()))
    assert all(client.get("/things").is_success for _ in range(10))


def test_buckets():
    assert bucket_for("POST", "/organizations/x/research") == "expensive"
    assert bucket_for("POST", "/organizations/x/builder/workflows") == "expensive"
    assert bucket_for("GET", "/organizations/x/research") == "default"
    assert bucket_for("POST", "/webhooks/email/ses") == "webhook"
    assert bucket_for("PATCH", "/drafts/x") == "default"


async def test_redis_counter_shares_counts():
    counter = RedisCounter(get_settings().redis_url)
    key = f"ratelimit:test:{uuid.uuid4()}"
    assert [await counter.hit(key, 60) for _ in range(3)] == [1, 2, 3]
    assert 0 < await counter.client.ttl(key) <= 60
    await counter.client.delete(key)
    await counter.client.aclose()


def test_limits_are_configurable_in_the_real_app():
    settings = get_settings().model_copy(update={"rate_limit_per_minute": 3})
    client = TestClient(create_app(settings))
    signed = jwt.encode(
        {"sub": str(uuid.uuid4())}, settings.jwt_secret, algorithm=settings.jwt_algorithm
    )
    headers = {"Authorization": f"Bearer {signed}"}
    codes = [client.get("/workspaces/current", headers=headers).status_code for _ in range(5)]
    assert codes[-1] == 429 and 429 not in codes[:3]
    off = get_settings().model_copy(update={"rate_limit_enabled": False})
    assert TestClient(create_app(off)).get("/health").is_success


# --- Request ids and errors ---------------------------------------------------------------------


def test_request_id_header_and_incoming_ids():
    client = TestClient(small_app(MemoryCounter()))
    first = client.get("/things")
    assert re.fullmatch(r"[0-9a-f]{32}", first.headers["x-request-id"])
    kept = client.get("/things", headers={"X-Request-ID": "frontend-1234abcd"})
    assert kept.headers["x-request-id"] == "frontend-1234abcd"
    replaced = client.get("/things", headers={"X-Request-ID": "bad id with spaces"})
    assert replaced.headers["x-request-id"] != "bad id with spaces"


def test_unhandled_errors_carry_the_request_id_and_hide_details():
    client = TestClient(small_app(MemoryCounter()), raise_server_exceptions=False)
    resp = client.get("/boom")
    assert resp.status_code == 500 and "secret" not in resp.text
    assert resp.json()["error"]["request_id"] == resp.headers["x-request-id"]


def test_provider_outage_is_a_503_with_retry_after():
    client = TestClient(small_app(MemoryCounter()), raise_server_exceptions=False)
    resp = client.get("/llm-down")
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "provider_unavailable"
    assert resp.headers["retry-after"] == "60"
    assert "groq" not in resp.text


def test_every_error_code_in_the_app_is_snake_case():
    root = Path(__file__).resolve().parents[1] / "app"
    pattern = re.compile(r'\bAppError\(\s*"([^"]+)"')
    codes = {c for f in root.rglob("*.py") for c in pattern.findall(f.read_text())}
    assert len(codes) > 50
    assert sorted(c for c in codes if not CODE_FORMAT.match(c)) == []


# --- Circuit breakers ---------------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_breaker_opens_fails_fast_and_recovers():
    clock = Clock()
    breaker = CircuitBreaker("test", threshold=3, reset_seconds=30, clock=clock)
    for _ in range(3):
        assert breaker.allow()
        breaker.failed()
    assert breaker.state is State.OPEN and not breaker.allow()
    assert breaker.retry_after() == 31
    clock.now = 31
    assert breaker.allow() and breaker.state is State.HALF_OPEN
    assert not breaker.allow()  # one trial at a time
    breaker.failed()
    assert breaker.state is State.OPEN and breaker.opens == 2
    clock.now = 62
    assert breaker.allow()
    breaker.succeeded()
    assert breaker.state is State.CLOSED and breaker.failures == 0


class FlakyProvider:
    def __init__(self, error):
        self.error = error
        self.calls = 0

    async def send(self, message):
        self.calls += 1
        raise self.error


async def test_provider_outage_opens_the_breaker_without_reaching_the_provider():
    clock = Clock()
    breaker = CircuitBreaker("email:test", threshold=2, reset_seconds=60, clock=clock)
    inner = FlakyProvider(EmailSendError("SES timed out"))
    provider = Guarded(
        inner,
        breaker,
        "send",
        counts=lambda e: isinstance(e, EmailSendError) and not e.permanent,
        open_error=lambda b: EmailSendError("circuit open"),
    )
    for _ in range(2):
        with pytest.raises(EmailSendError, match="timed out"):
            await provider.send(None)
    with pytest.raises(EmailSendError, match="circuit open") as caught:
        await provider.send(None)
    assert inner.calls == 2  # the open breaker did not call the provider
    assert caught.value.permanent is False  # so the send job retries later


async def test_permanent_failures_do_not_open_the_breaker():
    breaker = CircuitBreaker("email:test2", threshold=1)
    inner = FlakyProvider(EmailSendError("address rejected", permanent=True))
    provider = Guarded(
        inner,
        breaker,
        "send",
        counts=lambda e: isinstance(e, EmailSendError) and not e.permanent,
        open_error=lambda b: EmailSendError("circuit open"),
    )
    for _ in range(3):
        with pytest.raises(EmailSendError, match="rejected"):
            await provider.send(None)
    assert breaker.state is State.CLOSED and inner.calls == 3


def test_factories_return_guarded_clients():
    import app.integrations.email.fake  # noqa: F401  registers the "fake" provider

    reset_breakers()
    assert isinstance(get_email_provider("fake", get_settings()), Guarded)
    assert get_breaker("email:fake").state is State.CLOSED


def test_app_error_codes_reach_the_client_unchanged():
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/x")
    async def x():
        raise AppError("thing_missing", "Gone", 404)

    app.add_middleware(RequestId)
    resp = TestClient(app).get("/x")
    assert resp.json()["error"]["code"] == "thing_missing"


async def test_async_client_sees_request_id():
    app = small_app(MemoryCounter())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        resp = await c.get("/things")
    assert resp.headers["x-request-id"]
