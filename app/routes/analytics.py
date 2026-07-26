from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from app.database import get_db
from app.queries import SportsRecordNotFound
from app.schemas import GameAnalyticsResponse, PlayerAnalyticsResponse, TeamAnalyticsResponse
from app.services.analytics_service import (
    get_game_analytics,
    get_player_analytics,
    get_team_analytics,
)


router = APIRouter(prefix="/analytics", tags=["analytics"])

DbSession = Annotated[Session, Depends(get_db)]
PositiveId = Annotated[int, Path(ge=1)]


@router.get("/teams/{team_id}", response_model=TeamAnalyticsResponse)
def get_team_analytics_response(team_id: PositiveId, db: DbSession) -> TeamAnalyticsResponse:
    try:
        return get_team_analytics(db, team_id)
    except SportsRecordNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/players/{player_id}", response_model=PlayerAnalyticsResponse)
def get_player_analytics_response(
    player_id: PositiveId,
    db: DbSession,
) -> PlayerAnalyticsResponse:
    try:
        return get_player_analytics(db, player_id)
    except SportsRecordNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/games/{game_id}", response_model=GameAnalyticsResponse)
def get_game_analytics_response(game_id: PositiveId, db: DbSession) -> GameAnalyticsResponse:
    try:
        return get_game_analytics(db, game_id)
    except SportsRecordNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
