import os
import secrets
from functools import cached_property

from dotenv import load_dotenv


load_dotenv()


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


class Settings:
    def __init__(self) -> None:
        self.environment = os.getenv("APP_ENV", "development")
        self.frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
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
        self.cbbd_base_url = os.getenv(
            "CBBD_BASE_URL", "https://api.collegebasketballdata.com"
        ).rstrip("/")
        self.cbbd_timeout_seconds = _bounded_float_setting(
            "CBBD_TIMEOUT_SECONDS",
            30.0,
            minimum=1.0,
            maximum=120.0,
        )
        self.cbbd_max_requests_per_run = _bounded_int_setting(
            "CBBD_MAX_REQUESTS_PER_RUN",
            12,
            minimum=1,
            maximum=100,
        )
        self.cbbd_quota_reserve = _bounded_int_setting(
            "CBBD_QUOTA_RESERVE",
            50,
            minimum=0,
            maximum=999,
        )
        self.ncaa_sync_min_refresh_minutes = _bounded_int_setting(
            "NCAA_SYNC_MIN_REFRESH_MINUTES",
            360,
            minimum=0,
            maximum=43_200,
        )

    @cached_property
    def database_url(self) -> str:
        database_url = os.getenv("DATABASE_URL")
        if database_url:
            return database_url
        if self.environment == "development":
            return "postgresql://localhost:5432/athena_sports"
        raise RuntimeError("DATABASE_URL must be set outside development")

    @property
    def cbbd_api_key(self) -> str:
        api_key = os.getenv("CBBD_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError(
                "CBBD_API_KEY must be configured for NCAA synchronization"
            )
        return api_key

settings = Settings()
