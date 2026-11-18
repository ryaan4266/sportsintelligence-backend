from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
