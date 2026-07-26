import os
from functools import cached_property

from dotenv import load_dotenv


load_dotenv()


class Settings:
    def __init__(self) -> None:
        self.environment = os.getenv("APP_ENV", "development")
        self.frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
        self.live_game_max_active_games = int(os.getenv("LIVE_GAME_MAX_ACTIVE_GAMES", "100"))
        self.live_game_max_clients_per_game = int(
            os.getenv("LIVE_GAME_MAX_CLIENTS_PER_GAME", "250")
        )
        self.live_game_send_timeout_seconds = float(
            os.getenv("LIVE_GAME_SEND_TIMEOUT_SECONDS", "1.0")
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
