import pytest

from app.core.config import Settings, load_settings


def test_missing_required_env_fails_fast_with_readable_message(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)

    with pytest.raises(SystemExit) as exit_info:
        load_settings()

    assert exit_info.value.code == 1
    stderr = capsys.readouterr().err
    assert "DATABASE_URL is required but not set" in stderr
    assert "REDIS_URL is required but not set" in stderr
    assert ".env.example" in stderr
    assert "Traceback" not in stderr


def test_settings_load_from_environment(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://a:b@localhost:5434/x")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/1")
    monkeypatch.setenv("CORS_ORIGINS", "http://a.test, http://b.test")

    settings = load_settings()

    assert settings.database_url.endswith("/x")
    assert settings.cors_origin_list == ["http://a.test", "http://b.test"]
    assert settings.app_env == "development"
