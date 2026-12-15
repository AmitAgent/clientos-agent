from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.integrations.llm import get_llm_client
from app.main import create_app
from app.services.email_validation import set_mx_lookup
from app.services.realtime import RecordingBroker, set_broker
from tests.helpers.fake_llm import ReplayLLMClient

CASSETTES = Path(__file__).parent / "fixtures" / "llm"


def pytest_addoption(parser):
    parser.addoption(
        "--record",
        action="store_true",
        default=False,
        help="Record LLM cassettes with the real provider in LLM_PROVIDER (costs money).",
    )


@pytest.fixture(autouse=True)
def no_dns():
    """Email validation (9C) never reaches DNS in tests: every domain has an MX record except
    those with "nomx" in them or under .invalid."""

    async def lookup(domain: str, timeout: float) -> list[str]:
        if "nomx" in domain or domain.endswith(".invalid"):
            return []
        return [f"mx.{domain}"]

    set_mx_lookup(lookup)
    yield
    set_mx_lookup(None)


@pytest.fixture(autouse=True)
def realtime_events():
    """Realtime events (12D) are recorded, not sent to Redis; a test that needs Redis opts in."""
    broker = RecordingBroker()
    set_broker(broker)
    yield broker
    set_broker(None)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test",
        database_url="postgresql+asyncpg://u:p@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
    )


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def llm_cassette(request):
    """``llm_cassette("org_summary/sunrise")`` -> a client replaying tests/fixtures/llm/<name>.json.

    With ``pytest --record`` it calls the configured real provider instead and rewrites the cassette
    when the test ends.
    """
    recorders: list[ReplayLLMClient] = []

    def make(name: str) -> ReplayLLMClient:
        path = CASSETTES / f"{name}.json"
        if not request.config.getoption("--record"):
            return ReplayLLMClient.replay(path)
        settings = get_settings()
        if settings.llm_provider == "fake":
            pytest.fail("--record needs a real provider: set LLM_PROVIDER in backend/.env.")
        client = ReplayLLMClient.record(path, get_llm_client(settings))
        recorders.append(client)
        return client

    yield make
    for client in recorders:
        client.save()
