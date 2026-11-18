from datetime import date
from typing import Protocol

from app.providers.nba.types import (
    ProviderActivePlayerSnapshot,
    ProviderGame,
    ProviderPlayerCatalog,
    ProviderPlayerGameStat,
    ProviderTeam,
)


class NBAProvider(Protocol):
    name: str

    def get_teams(self) -> list[ProviderTeam]: ...

    def get_players(self) -> ProviderPlayerCatalog: ...

    def get_active_players(self) -> ProviderActivePlayerSnapshot: ...

    def get_games(
        self,
        start_date: date,
        end_date: date,
        *,
        season: int | None = None,
    ) -> list[ProviderGame]: ...

    def get_player_game_stats(
        self,
        start_date: date,
        end_date: date,
    ) -> list[ProviderPlayerGameStat]: ...

    def close(self) -> None: ...
