from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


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
    jersey_number: int


class PlayerCreate(PlayerBase):
    team_id: int


class PlayerSummary(PlayerBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    team_id: int


class PlayerResponse(PlayerSummary):
    team: TeamSummary


class PlayerDetailResponse(PlayerResponse):
    pass


class TeamResponse(TeamSummary):
    pass


class TeamDetailResponse(TeamSummary):
    players: list[PlayerSummary]


class GameBase(BaseModel):
    home_team_id: int
    away_team_id: int
    home_score: int | None = None
    away_score: int | None = None
    game_date: datetime
    status: str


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
    player: PlayerSummary


class GameDetailResponse(GameResponse):
    player_stats: list[PlayerGameStatResponse]
