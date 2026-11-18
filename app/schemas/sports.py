from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


StatCategory = Literal["points", "rebounds", "assists", "steals", "blocks"]
PlayerActivityStatus = Literal[
    "verified_active", "verified_inactive", "unverified"
]
TeamAffiliationStatus = Literal[
    "verified_current", "historical_or_unverified", "unaffiliated_or_unknown"
]
RosterStatus = Literal["verified", "unverified"]


class TeamBase(BaseModel):
    name: str
    city: str
    abbreviation: str
    conference: str
    division: str


class TeamCreate(TeamBase):
    pass


class TeamSummary(TeamBase):
    model_config = ConfigDict(from_attributes=True)

    id: int


class PlayerBase(BaseModel):
    first_name: str
    last_name: str
    position: str
    jersey_number: int | None


class PlayerCreate(PlayerBase):
    team_id: int


class PlayerSummary(PlayerBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    team_id: int | None


class PlayerResponse(PlayerSummary):
    team: TeamSummary | None
    is_active: bool
    activity_status: PlayerActivityStatus
    team_affiliation_status: TeamAffiliationStatus


class PlayerDirectoryItemResponse(PlayerResponse):
    pass


class PlayerDirectoryResponse(BaseModel):
    items: list[PlayerDirectoryItemResponse]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class PlayerDetailResponse(PlayerResponse):
    pass


class TeamResponse(TeamSummary):
    pass


class TeamDetailResponse(TeamSummary):
    players: list[PlayerSummary]
    roster_status: RosterStatus
    roster_verified_at: datetime | None
    roster_note: str


class GameBase(BaseModel):
    home_team_id: int
    away_team_id: int
    home_score: int | None = None
    away_score: int | None = None
    game_date: datetime
    status: str
    period: int | None = Field(default=None, ge=0)
    clock: str | None = None
    is_postponed: bool = False
    provider_updated_at: datetime | None = None


class GameCreate(GameBase):
    pass


class GameSummary(GameBase):
    model_config = ConfigDict(from_attributes=True)

    id: int


class GameResponse(GameSummary):
    home_team: TeamSummary
    away_team: TeamSummary


class PlayerGameStatBase(BaseModel):
    points: int = 0
    rebounds: int = 0
    assists: int = 0
    steals: int = 0
    blocks: int = 0
    turnovers: int = 0
    minutes: Decimal = Decimal("0")


class PlayerGameStatCreate(PlayerGameStatBase):
    player_id: int
    game_id: int


class PlayerGameStatResponse(PlayerGameStatBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    player_id: int
    game_id: int
    team_id: int | None
    player: PlayerSummary


class GameDetailResponse(GameResponse):
    player_stats: list[PlayerGameStatResponse]


class GameCentreTeam(BaseModel):
    id: int | None = None
    external_id: str | None = None
    name: str
    city: str
    abbreviation: str


class GameCentreGame(BaseModel):
    id: int | None = None
    provider: str | None = None
    provider_external_id: str | None = None
    game_date: datetime
    status: str
    period: int | None = Field(default=None, ge=0)
    clock: str | None = None
    is_postponed: bool = False
    home_score: int | None = Field(default=None, ge=0)
    away_score: int | None = Field(default=None, ge=0)
    home_team: GameCentreTeam
    away_team: GameCentreTeam
    last_refreshed_at: datetime | None = None
    data_source: Literal["provider", "provider_cache", "database"]


class GameCentreResponse(BaseModel):
    date: date
    timezone: str
    season: int
    season_label: str
    items: list[GameCentreGame]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    refreshed_at: datetime | None = None
    is_stale: bool
    refresh_interval_seconds: int = Field(ge=60)
    warning: str | None = None


class ProviderGameDetailResponse(GameCentreGame):
    player_statistics_available: Literal[False] = False
    player_statistics_note: str = (
        "BALLDONTLIE's free games endpoint does not include player box scores. "
        "Athena does not invent player statistics."
    )


class TeamAnalyticsResponse(BaseModel):
    team_id: int
    games_played: int
    total_wins: int
    total_losses: int
    win_percentage: float
    average_points_scored: float
    average_points_allowed: float
    average_point_differential: float
    availability: Literal["available", "unavailable"]
    availability_reason: str | None = None


class PlayerAnalyticsResponse(BaseModel):
    player_id: int
    games_played: int
    points_per_game: float
    rebounds_per_game: float
    assists_per_game: float
    steals_per_game: float
    turnovers_per_game: float
    recent_five_points_per_game: float
    availability: Literal["available", "unavailable"]
    availability_reason: str | None = None


class PlayerAnalyticsLeader(BaseModel):
    player_id: int
    player_name: str
    team_id: int | None


class PlayerStatLeader(PlayerAnalyticsLeader):
    category: StatCategory
    value: int


class StatisticalAdvantage(BaseModel):
    category: StatCategory
    leading_player: PlayerAnalyticsLeader
    leading_value: int
    runner_up_value: int
    advantage_margin: int


class TeamComparisonSummary(BaseModel):
    home_team_id: int
    away_team_id: int
    home_team_points: int | None
    away_team_points: int | None
    winning_team_id: int | None
    final_point_differential: int | None


class GameAnalyticsResponse(BaseModel):
    game_id: int
    top_scorer: PlayerStatLeader | None
    biggest_individual_statistical_advantage: StatisticalAdvantage | None
    team_comparison: TeamComparisonSummary
    player_statistics_available: bool
    player_statistics_note: str | None = None


class LivePlayerStatChange(BaseModel):
    player_id: int
    player_name: str
    team_id: int
    points_delta: int = Field(default=0, ge=0)
    rebounds_delta: int = Field(default=0, ge=0)
    assists_delta: int = Field(default=0, ge=0)
    steals_delta: int = Field(default=0, ge=0)
    blocks_delta: int = Field(default=0, ge=0)
    turnovers_delta: int = Field(default=0, ge=0)
    points_total: int = Field(default=0, ge=0)
    rebounds_total: int = Field(default=0, ge=0)
    assists_total: int = Field(default=0, ge=0)
    steals_total: int = Field(default=0, ge=0)
    blocks_total: int = Field(default=0, ge=0)
    turnovers_total: int = Field(default=0, ge=0)


class LiveGameUpdate(BaseModel):
    game_id: int
    quarter: int = Field(ge=1, le=4)
    time_remaining: str
    home_score: int = Field(ge=0)
    away_score: int = Field(ge=0)
    recent_event: str
    momentum_value: float = Field(ge=-100, le=100)
    player_stat_changes: list[LivePlayerStatChange]
    status: str
    data_kind: Literal["simulation"] = "simulation"
    is_simulated: Literal[True] = True
