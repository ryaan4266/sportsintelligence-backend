from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class ProviderTeam:
    external_id: str
    abbreviation: str
    city: str
    name: str
    conference: str
    division: str


@dataclass(frozen=True, slots=True)
class ProviderPlayer:
    external_id: str
    first_name: str
    last_name: str
    position: str
    jersey_number: int | None
    team_external_id: str | None
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class ProviderActivePlayerSnapshot:
    players: tuple[ProviderPlayer, ...]
    verified_complete: bool


@dataclass(frozen=True, slots=True)
class ProviderPlayerCatalog:
    players: tuple[ProviderPlayer, ...]


@dataclass(frozen=True, slots=True)
class ProviderGame:
    external_id: str
    home_team_external_id: str
    away_team_external_id: str
    home_score: int | None
    away_score: int | None
    game_date: datetime
    status: str
    period: int | None = None
    clock: str | None = None
    is_postponed: bool = False
    fetched_at: datetime | None = None
    home_team: ProviderTeam | None = None
    away_team: ProviderTeam | None = None


@dataclass(frozen=True, slots=True)
class ProviderPlayerGameStat:
    player_external_id: str
    game_external_id: str
    team_external_id: str
    points: int
    rebounds: int
    assists: int
    steals: int
    blocks: int
    turnovers: int
    minutes: Decimal
