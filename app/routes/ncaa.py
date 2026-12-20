from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.ncaa import (
    NCAABreakoutLeaderboardResponse,
    NCAABreakoutMethodologyResponse,
    NCAABreakoutPlayerDetailResponse,
    NCAAMethodologyResponse,
    NCAAPlayerComparisonRequest,
    NCAAPlayerComparisonResponse,
    NCAAPlayerDetailResponse,
    NCAAPlayerDiscoveryPageResponse,
    NCAARankingsResponse,
)
from app.services.ncaa_breakout_discovery import (
    BreakoutPlayerNotFound,
    BreakoutReadUnavailable,
    InvalidBreakoutFilter,
    NCAABreakoutReadService,
    UnsupportedBreakoutSeason,
)
from app.services.ncaa_discovery import (
    InvalidNCAAFilter,
    NCAAImpactReadService,
    NCAAPlayerNotFound,
    UnsupportedNCAASeason,
)


router = APIRouter(prefix="/ncaa", tags=["ncaa"])
DbSession = Annotated[Session, Depends(get_db)]
Season = Annotated[int, Query(description="NCAA season ending year")]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=10_000)]
Search = Annotated[str | None, Query(max_length=100)]
Conference = Annotated[str | None, Query(max_length=30)]
Position = Annotated[str | None, Query(max_length=20)]
BreakoutTeam = Annotated[
    int | None,
    Query(gt=0, description="Canonical team ID in the player's recent window"),
]
BreakoutEligibility = Annotated[
    Literal["all", "priority", "provisional"],
    Query(description="Post-cohort breakout eligibility class"),
]
BreakoutConfidence = Annotated[
    Literal["low", "medium", "high"] | None,
    Query(description="Post-cohort confidence classification"),
]
BreakoutEvaluationCutoff = Annotated[
    datetime | None,
    Query(include_in_schema=False),
]


def _reject_breakout_cutoff(evaluation_cutoff: datetime | None) -> None:
    if evaluation_cutoff is not None:
        raise HTTPException(
            status_code=400,
            detail=(
                "Public historical evaluation cutoffs are unavailable; omit "
                "evaluation_cutoff to use the server-configured cutoff"
            ),
        )


@router.get("/breakouts", response_model=NCAABreakoutLeaderboardResponse)
def get_ncaa_breakouts(
    db: DbSession,
    season: Season,
    limit: Limit = 25,
    offset: Offset = 0,
    team_id: BreakoutTeam = None,
    eligibility_class: BreakoutEligibility = "all",
    confidence: BreakoutConfidence = None,
    evaluation_cutoff: BreakoutEvaluationCutoff = None,
) -> NCAABreakoutLeaderboardResponse:
    _reject_breakout_cutoff(evaluation_cutoff)
    try:
        return NCAABreakoutReadService(db).leaderboard(
            season=season,
            limit=limit,
            offset=offset,
            team_id=team_id,
            eligibility_class=eligibility_class,
            confidence=confidence,
        )
    except (UnsupportedBreakoutSeason, InvalidBreakoutFilter) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except BreakoutReadUnavailable as error:
        raise HTTPException(
            status_code=503,
            detail="Breakout data is temporarily unavailable",
        ) from error


@router.get(
    "/breakouts/methodology",
    response_model=NCAABreakoutMethodologyResponse,
)
def get_ncaa_breakout_methodology(
    db: DbSession,
    season: Season,
    evaluation_cutoff: BreakoutEvaluationCutoff = None,
) -> NCAABreakoutMethodologyResponse:
    _reject_breakout_cutoff(evaluation_cutoff)
    try:
        return NCAABreakoutReadService(db).methodology(season=season)
    except UnsupportedBreakoutSeason as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except BreakoutReadUnavailable as error:
        raise HTTPException(
            status_code=503,
            detail="Breakout data is temporarily unavailable",
        ) from error


@router.get(
    "/players/{athlete_id}/breakout",
    response_model=NCAABreakoutPlayerDetailResponse,
)
def get_ncaa_player_breakout(
    athlete_id: int,
    db: DbSession,
    season: Season,
    evaluation_cutoff: BreakoutEvaluationCutoff = None,
) -> NCAABreakoutPlayerDetailResponse:
    if athlete_id < 1:
        raise HTTPException(status_code=400, detail="athlete_id must be positive")
    _reject_breakout_cutoff(evaluation_cutoff)
    try:
        return NCAABreakoutReadService(db).player_detail(
            season=season,
            athlete_id=athlete_id,
        )
    except (UnsupportedBreakoutSeason, InvalidBreakoutFilter) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except BreakoutPlayerNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except BreakoutReadUnavailable as error:
        raise HTTPException(
            status_code=503,
            detail="Breakout data is temporarily unavailable",
        ) from error


@router.post(
    "/player-comparisons",
    response_model=NCAAPlayerComparisonResponse,
)
def compare_ncaa_players(
    request: NCAAPlayerComparisonRequest,
    db: DbSession,
) -> NCAAPlayerComparisonResponse:
    try:
        return NCAAImpactReadService(db).player_comparisons(request.selections)
    except UnsupportedNCAASeason as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except NCAAPlayerNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/rankings", response_model=NCAARankingsResponse)
def get_ncaa_rankings(
    db: DbSession,
    season: Season,
    limit: Limit = 25,
    offset: Offset = 0,
    eligible_only: bool = True,
    hidden_gems_only: bool = False,
    conference: Conference = None,
    position: Position = None,
) -> NCAARankingsResponse:
    try:
        return NCAAImpactReadService(db).rankings(
            season=season,
            limit=limit,
            offset=offset,
            eligible_only=eligible_only,
            hidden_gems_only=hidden_gems_only,
            conference=conference,
            position=position,
        )
    except (UnsupportedNCAASeason, InvalidNCAAFilter) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/players", response_model=NCAAPlayerDiscoveryPageResponse)
def discover_ncaa_players(
    db: DbSession,
    season: Season,
    limit: Limit = 25,
    offset: Offset = 0,
    search: Search = None,
    eligible_only: bool = False,
    hidden_gems_only: bool = False,
    conference: Conference = None,
    position: Position = None,
) -> NCAAPlayerDiscoveryPageResponse:
    try:
        return NCAAImpactReadService(db).discover_players(
            season=season,
            limit=limit,
            offset=offset,
            search=search,
            eligible_only=eligible_only,
            hidden_gems_only=hidden_gems_only,
            conference=conference,
            position=position,
        )
    except (UnsupportedNCAASeason, InvalidNCAAFilter) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/players/{athlete_id}", response_model=NCAAPlayerDetailResponse)
def get_ncaa_player_detail(
    athlete_id: int,
    db: DbSession,
    season: Season,
) -> NCAAPlayerDetailResponse:
    if athlete_id < 1:
        raise HTTPException(status_code=400, detail="athlete_id must be positive")
    try:
        return NCAAImpactReadService(db).player_detail(
            season=season,
            athlete_id=athlete_id,
        )
    except UnsupportedNCAASeason as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except NCAAPlayerNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/methodology", response_model=NCAAMethodologyResponse)
def get_ncaa_methodology(db: DbSession) -> NCAAMethodologyResponse:
    return NCAAImpactReadService(db).methodology()
