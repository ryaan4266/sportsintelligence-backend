import pytest

from app.config import Settings


def test_database_url_uses_environment_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://app_user@db.example.test/athena")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 32)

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
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 32)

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


def test_game_centre_limits_are_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GAME_CENTRE_REFRESH_SECONDS", "120")
    monkeypatch.setenv("GAME_CENTRE_STALE_AFTER_SECONDS", "600")
    monkeypatch.setenv("GAME_CENTRE_PROVIDER_REQUESTS_PER_MINUTE", "3")

    settings = Settings()

    assert settings.game_centre_refresh_seconds == 120
    assert settings.game_centre_stale_after_seconds == 600
    assert settings.game_centre_provider_requests_per_minute == 3


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LIVE_GAME_MAX_ACTIVE_GAMES", "0"),
        ("LIVE_GAME_MAX_CLIENTS_PER_GAME", "0"),
        ("LIVE_GAME_SEND_TIMEOUT_SECONDS", "0"),
    ],
)
def test_live_game_configuration_rejects_unsafe_values(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        Settings()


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


def test_nba_provider_configuration_is_optional_until_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BALLDONTLIE_API_KEY", raising=False)

    settings = Settings()

    assert settings.nba_data_provider == "balldontlie"
    assert settings.balldontlie_api_key is None
    assert settings.balldontlie_base_url == "https://api.balldontlie.io"


def test_nba_provider_configuration_uses_environment_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NBA_DATA_PROVIDER", "BALLDONTLIE")
    monkeypatch.setenv("BALLDONTLIE_API_KEY", "test-provider-key")
    monkeypatch.setenv("BALLDONTLIE_BASE_URL", "https://provider.example.test/")
    monkeypatch.setenv("NBA_API_TIMEOUT_SECONDS", "2.5")

    settings = Settings()

    assert settings.nba_data_provider == "balldontlie"
    assert settings.balldontlie_api_key == "test-provider-key"
    assert settings.balldontlie_base_url == "https://provider.example.test"
    assert settings.nba_api_timeout_seconds == 2.5


def test_jwt_configuration_uses_environment_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-secret-that-is-long-enough")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "45")

    settings = Settings()

    assert settings.jwt_secret_key == "test-only-secret-that-is-long-enough"
    assert settings.jwt_algorithm == "HS256"
    assert settings.jwt_access_token_expire_minutes == 45


def test_jwt_secret_is_required_outside_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY must be set"):
        Settings()


def test_jwt_secret_rejects_short_configured_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_SECRET_KEY", "too-short")

    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("JWT_ALGORITHM", "none"),
        ("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "0"),
        ("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "1441"),
    ],
)
def test_jwt_configuration_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        Settings()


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
