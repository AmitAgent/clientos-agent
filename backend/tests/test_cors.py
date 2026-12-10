from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def _client(origins: str) -> TestClient:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test",
        database_url="postgresql+asyncpg://u:p@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        cors_origins=origins,
    )
    return TestClient(create_app(settings), raise_server_exceptions=False)


def test_configured_origin_is_allowed():
    client = _client("http://localhost:3000")
    response = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_unconfigured_origin_gets_no_cors_header():
    client = _client("http://localhost:3000")
    response = client.get("/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in response.headers


def test_preflight_for_configured_origin():
    client = _client("http://localhost:3000")
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_multiple_origins_are_comma_separated():
    client = _client("http://localhost:3000, http://127.0.0.1:3000")
    response = client.get("/health", headers={"Origin": "http://127.0.0.1:3000"})
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
