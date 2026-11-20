from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.ncaa import (
    NCAAMethodologyResponse,
    NCAAPlayerComparisonRequest,
    NCAAPlayerComparisonResponse,
    NCAAPlayerDetailResponse,
    NCAAPlayerDiscoveryPageResponse,
    NCAARankingsResponse,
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
