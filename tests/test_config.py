import pytest

from app.config import Settings


def test_database_url_uses_environment_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://app_user@db.example.test/athena")
    monkeypatch.setenv("APP_ENV", "production")

    settings = Settings()

    assert settings.database_url == "postgresql://app_user@db.example.test/athena"


def test_development_database_url_fallback_has_no_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("APP_ENV", "development")

    settings = Settings()

    assert settings.database_url == "postgresql://localhost:5432/athena_sports"


def test_database_url_is_required_outside_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("APP_ENV", "production")

    settings = Settings()

    with pytest.raises(RuntimeError, match="DATABASE_URL must be set"):
        _ = settings.database_url


def test_live_game_limits_are_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_GAME_MAX_ACTIVE_GAMES", "12")
    monkeypatch.setenv("LIVE_GAME_MAX_CLIENTS_PER_GAME", "34")
    monkeypatch.setenv("LIVE_GAME_SEND_TIMEOUT_SECONDS", "0.25")

    settings = Settings()

    assert settings.live_game_max_active_games == 12
    assert settings.live_game_max_clients_per_game == 34
    assert settings.live_game_send_timeout_seconds == 0.25
