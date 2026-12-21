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


@pytest.mark.parametrize(
    ("configured", "expected"),
    [(None, False), ("false", False), ("true", True)],
)
def test_breakout_demo_snapshot_is_explicitly_enabled(
    monkeypatch: pytest.MonkeyPatch,
    configured: str | None,
    expected: bool,
) -> None:
    if configured is None:
        monkeypatch.delenv("BREAKOUT_DEMO_SNAPSHOT", raising=False)
    else:
        monkeypatch.setenv("BREAKOUT_DEMO_SNAPSHOT", configured)

    assert Settings().breakout_demo_snapshot is expected


def test_breakout_demo_snapshot_rejects_invalid_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BREAKOUT_DEMO_SNAPSHOT", "yes")

    with pytest.raises(ValueError, match="BREAKOUT_DEMO_SNAPSHOT"):
        Settings()


@pytest.mark.parametrize(
    ("environment", "configured", "expected"),
    [
        ("development", None, True),
        ("test", None, True),
        ("production", None, False),
        ("staging", None, False),
        ("production", "true", True),
        ("development", "false", False),
    ],
)
def test_accounts_default_off_in_production(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    configured: str | None,
    expected: bool,
) -> None:
    monkeypatch.setenv("APP_ENV", environment)
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 32)
    if configured is None:
        monkeypatch.delenv("PUBLIC_ACCOUNTS_ENABLED", raising=False)
    else:
        monkeypatch.setenv("PUBLIC_ACCOUNTS_ENABLED", configured)

    assert Settings().public_accounts_enabled is expected


def test_accounts_reject_invalid_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_ACCOUNTS_ENABLED", "yes")

    with pytest.raises(ValueError, match="PUBLIC_ACCOUNTS_ENABLED"):
        Settings()


def test_database_pool_configuration_uses_bounded_environment_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_POOL_SIZE", "3")
    monkeypatch.setenv("DATABASE_MAX_OVERFLOW", "2")
    monkeypatch.setenv("DATABASE_POOL_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("DATABASE_POOL_RECYCLE_SECONDS", "900")

    settings = Settings()

    assert settings.database_pool_size == 3
    assert settings.database_max_overflow == 2
    assert settings.database_pool_timeout_seconds == 12.5
    assert settings.database_pool_recycle_seconds == 900


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DATABASE_POOL_SIZE", "0"),
        ("DATABASE_MAX_OVERFLOW", "21"),
        ("DATABASE_POOL_TIMEOUT_SECONDS", "0"),
        ("DATABASE_POOL_RECYCLE_SECONDS", "59"),
    ],
)
def test_database_pool_configuration_rejects_out_of_range_values(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        Settings()


def test_jwt_configuration_uses_environment_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-secret-that-is-long-enough")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "45")

    settings = Settings()

    assert settings.jwt_secret_key == "test-only-secret-that-is-long-enough"
    assert settings.jwt_algorithm == "HS256"
    assert settings.jwt_access_token_expire_minutes == 45


def test_frontend_origin_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRONTEND_URL", "https://app.example.test/")

    settings = Settings()

    assert settings.frontend_url == "https://app.example.test"


@pytest.mark.parametrize(
    "value",
    [
        "*",
        "app.example.test",
        "ftp://app.example.test",
        "https://user:password@app.example.test",
        "https://app.example.test/path",
        "https://app.example.test?mode=test",
        "https://app.example.test#fragment",
    ],
)
def test_frontend_origin_rejects_unsafe_or_non_origin_values(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("FRONTEND_URL", value)

    with pytest.raises(ValueError, match="FRONTEND_URL"):
        Settings()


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
