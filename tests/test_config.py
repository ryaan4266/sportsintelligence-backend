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


def test_ai_configuration_is_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    settings = Settings()

    assert settings.openai_api_key is None


def test_ai_configuration_uses_environment_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    monkeypatch.setenv("AI_REQUEST_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setenv("AI_MAX_OUTPUT_TOKENS", "750")
    monkeypatch.setenv("AI_MAX_CONCURRENT_REQUESTS", "3")

    settings = Settings()

    assert settings.openai_api_key == "test-key"
    assert settings.openai_model == "test-model"
    assert settings.ai_request_timeout_seconds == 2.5
    assert settings.ai_max_output_tokens == 750
    assert settings.ai_max_concurrent_requests == 3


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AI_REQUEST_TIMEOUT_SECONDS", "0"),
        ("AI_MAX_OUTPUT_TOKENS", "99"),
        ("AI_MAX_CONCURRENT_REQUESTS", "0"),
    ],
)
def test_ai_configuration_rejects_out_of_range_values(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        Settings()
