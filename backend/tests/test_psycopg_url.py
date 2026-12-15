from app.graphs.runtime import psycopg_url


def test_ssl_require_becomes_sslmode():
    url = psycopg_url("postgresql+asyncpg://u:pw@host.example/db?ssl=require")
    assert url == "postgresql://u:pw@host.example/db?sslmode=require"


def test_no_ssl_param_unchanged():
    url = psycopg_url("postgresql+asyncpg://u:pw@localhost:5432/db")
    assert url == "postgresql://u:pw@localhost:5432/db"


def test_existing_sslmode_kept():
    url = psycopg_url("postgresql+asyncpg://u:pw@h/db?sslmode=disable")
    assert url.endswith("?sslmode=disable")


def test_ssl_true_maps_to_require():
    assert psycopg_url("postgresql+asyncpg://u:pw@h/db?ssl=true").endswith("sslmode=require")
