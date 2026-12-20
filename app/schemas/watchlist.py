from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.ncaa import (
    NCAABreakoutConfidenceResponse,
    NCAABreakoutEligibilityClass,
    NCAABreakoutEligibilityStatus,
    NCAABreakoutScoreStatus,
    NCAABreakoutTeamResponse,
    NCAABreakoutTier,
    NCAAPagination,
)


class NCAAWatchlistBreakoutSummaryResponse(BaseModel):
    season: int
    evaluation_cutoff: datetime
    is_demo_snapshot: bool = False
    eligibility_status: NCAABreakoutEligibilityStatus
    eligibility_class: NCAABreakoutEligibilityClass
    score_status: NCAABreakoutScoreStatus
    score: float | None = Field(default=None, ge=0, le=100)
    rank: int | None = Field(default=None, ge=1)
    tier: NCAABreakoutTier | None
    confidence: NCAABreakoutConfidenceResponse | None
    provisional: bool


class NCAAWatchlistEntryResponse(BaseModel):
    athlete_id: int = Field(gt=0)
    display_name: str
    saved_at: datetime
    season: int
    teams: list[NCAABreakoutTeamResponse]
    breakout_summary: NCAAWatchlistBreakoutSummaryResponse | None


class NCAAWatchlistResponse(BaseModel):
    season: int
    breakout_status: Literal["available", "temporarily_unavailable"]
    items: list[NCAAWatchlistEntryResponse]
    pagination: NCAAPagination


class NCAAWatchlistStatusResponse(BaseModel):
    athlete_id: int = Field(gt=0)
    saved: bool
    saved_at: datetime | None = None
