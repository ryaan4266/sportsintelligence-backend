from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Game
from app.queries import SportsRecordNotFound
from app.queries import get_game as fetch_game
from app.queries import list_games as fetch_games
from app.schemas import (
    GameCentreResponse,
    GameDetailResponse,
    GameResponse,
    ProviderGameDetailResponse,
)
from app.services.game_centre_service import (
    DEFAULT_TIMEZONE,
    GameCentreService,
    get_game_centre_service,
    toronto_today,
)


router = APIRouter(prefix="/games", tags=["games"])

DbSession = Annotated[Session, Depends(get_db)]
GameCentre = Annotated[GameCentreService, Depends(get_game_centre_service)]


@router.get("", response_model=list[GameResponse])
def list_games(db: DbSession) -> list[Game]:
    return fetch_games(db)


@router.get("/centre", response_model=GameCentreResponse)
def get_game_centre(
    db: DbSession,
    game_centre: GameCentre,
    selected_date: Annotated[date | None, Query(alias="date")] = None,
    timezone: Annotated[str, Query(min_length=1, max_length=100)] = DEFAULT_TIMEZONE,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> GameCentreResponse:
    try:
        return game_centre.get_slate(
            db,
            day=selected_date or toronto_today(),
            timezone_name=timezone,
            limit=limit,
            offset=offset,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get(
    "/provider/{provider_game_id}",
    response_model=ProviderGameDetailResponse,
)
def get_provider_game(
    provider_game_id: Annotated[str, Path(min_length=1, max_length=100)],
    db: DbSession,
    game_centre: GameCentre,
    selected_date: Annotated[date | None, Query(alias="date")] = None,
    timezone: Annotated[str, Query(min_length=1, max_length=100)] = DEFAULT_TIMEZONE,
) -> ProviderGameDetailResponse:
    try:
        game = game_centre.get_provider_game(
            db,
            external_id=provider_game_id,
            day=selected_date or toronto_today(),
            timezone_name=timezone,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if game is None:
        raise HTTPException(status_code=404, detail="Provider game not found")
    return game


@router.get("/{game_id}", response_model=GameDetailResponse)
def get_game(game_id: int, db: DbSession) -> Game:
    try:
        return fetch_game(db, game_id)
    except SportsRecordNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
