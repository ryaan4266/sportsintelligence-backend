import os
import secrets
from functools import cached_property

from dotenv import load_dotenv


load_dotenv()


def _bounded_float_setting(
    name: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    value = float(os.getenv(name, str(default)))
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _bounded_int_setting(
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    value = int(os.getenv(name, str(default)))
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


class Settings:
    def __init__(self) -> None:
        self.environment = os.getenv("APP_ENV", "development")
        self.frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
        openai_api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.openai_api_key = openai_api_key or None
        self.openai_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
        if not self.openai_model:
            raise ValueError("OPENAI_MODEL must not be empty")
        self.ai_request_timeout_seconds = _bounded_float_setting(
            "AI_REQUEST_TIMEOUT_SECONDS",
            10.0,
            minimum=0.1,
            maximum=60.0,
        )
        self.ai_max_output_tokens = _bounded_int_setting(
            "AI_MAX_OUTPUT_TOKENS",
            1_000,
            minimum=100,
            maximum=4_096,
        )
        self.ai_max_concurrent_requests = _bounded_int_setting(
            "AI_MAX_CONCURRENT_REQUESTS",
            8,
            minimum=1,
            maximum=100,
        )
        self.nba_data_provider = (
            os.getenv("NBA_DATA_PROVIDER", "balldontlie").strip().lower()
        )
        if not self.nba_data_provider:
            raise ValueError("NBA_DATA_PROVIDER must not be empty")
        balldontlie_api_key = os.getenv("BALLDONTLIE_API_KEY", "").strip()
        self.balldontlie_api_key = balldontlie_api_key or None
        self.balldontlie_base_url = os.getenv(
            "BALLDONTLIE_BASE_URL",
            "https://api.balldontlie.io",
        ).strip().rstrip("/")
        if not self.balldontlie_base_url:
            raise ValueError("BALLDONTLIE_BASE_URL must not be empty")
        self.nba_api_timeout_seconds = _bounded_float_setting(
            "NBA_API_TIMEOUT_SECONDS",
            10.0,
            minimum=0.1,
            maximum=60.0,
        )
        self.game_centre_refresh_seconds = _bounded_float_setting(
            "GAME_CENTRE_REFRESH_SECONDS",
            90.0,
            minimum=60.0,
            maximum=300.0,
        )
        self.game_centre_stale_after_seconds = _bounded_float_setting(
            "GAME_CENTRE_STALE_AFTER_SECONDS",
            300.0,
            minimum=60.0,
            maximum=3_600.0,
        )
        self.game_centre_provider_requests_per_minute = _bounded_int_setting(
            "GAME_CENTRE_PROVIDER_REQUESTS_PER_MINUTE",
            4,
            minimum=1,
            maximum=5,
        )
        self.live_game_max_active_games = _bounded_int_setting(
            "LIVE_GAME_MAX_ACTIVE_GAMES",
            100,
            minimum=1,
            maximum=10_000,
        )
        self.live_game_max_clients_per_game = _bounded_int_setting(
            "LIVE_GAME_MAX_CLIENTS_PER_GAME",
            250,
            minimum=1,
            maximum=10_000,
        )
        self.live_game_send_timeout_seconds = _bounded_float_setting(
            "LIVE_GAME_SEND_TIMEOUT_SECONDS",
            1.0,
            minimum=0.05,
            maximum=30.0,
        )
        jwt_secret_key = os.getenv("JWT_SECRET_KEY", "").strip()
        if jwt_secret_key and len(jwt_secret_key) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters")
        if not jwt_secret_key:
            if self.environment != "development":
                raise RuntimeError("JWT_SECRET_KEY must be set outside development")
            jwt_secret_key = secrets.token_urlsafe(32)
        self.jwt_secret_key = jwt_secret_key
        self.jwt_algorithm = os.getenv("JWT_ALGORITHM", "HS256").strip()
        if self.jwt_algorithm != "HS256":
            raise ValueError("JWT_ALGORITHM must be HS256")
        self.jwt_access_token_expire_minutes = _bounded_int_setting(
            "JWT_ACCESS_TOKEN_EXPIRE_MINUTES",
            30,
            minimum=1,
            maximum=1_440,
        )

    @cached_property
    def database_url(self) -> str:
        database_url = os.getenv("DATABASE_URL")
        if database_url:
            return database_url
        if self.environment == "development":
            return "postgresql://localhost:5432/athena_sports"
        raise RuntimeError("DATABASE_URL must be set outside development")

settings = Settings()
