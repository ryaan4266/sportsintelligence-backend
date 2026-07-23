from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Player
from app.queries import SportsRecordNotFound
from app.queries import get_player as fetch_player
from app.queries import list_players as fetch_players
from app.schemas import PlayerDetailResponse, PlayerResponse


router = APIRouter(prefix="/players", tags=["players"])

DbSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=list[PlayerResponse])
def list_players(db: DbSession) -> list[Player]:
    return fetch_players(db)


@router.get("/{player_id}", response_model=PlayerDetailResponse)
def get_player(player_id: int, db: DbSession) -> Player:
    try:
        return fetch_player(db, player_id)
    except SportsRecordNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
