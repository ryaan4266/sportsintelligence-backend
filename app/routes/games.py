from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Game
from app.queries import SportsRecordNotFound
from app.queries import get_game as fetch_game
from app.queries import list_games as fetch_games
from app.schemas import GameDetailResponse, GameResponse


router = APIRouter(prefix="/games", tags=["games"])

DbSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=list[GameResponse])
def list_games(db: DbSession) -> list[Game]:
    return fetch_games(db)


@router.get("/{game_id}", response_model=GameDetailResponse)
def get_game(game_id: int, db: DbSession) -> Game:
    try:
        return fetch_game(db, game_id)
    except SportsRecordNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
