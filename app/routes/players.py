from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Player
from app.queries import SportsRecordNotFound
from app.queries import get_player as fetch_player
from app.queries import list_players as fetch_players
from app.schemas import PlayerDetailResponse, PlayerDirectoryResponse


router = APIRouter(prefix="/players", tags=["players"])

DbSession = Annotated[Session, Depends(get_db)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
Search = Annotated[str | None, Query(max_length=160)]
TeamId = Annotated[int | None, Query(ge=1)]


@router.get("", response_model=PlayerDirectoryResponse)
def list_players(
    db: DbSession,
    limit: Limit = 50,
    offset: Offset = 0,
    search: Search = None,
    team_id: TeamId = None,
) -> PlayerDirectoryResponse:
    page = fetch_players(
        db,
        limit=limit,
        offset=offset,
        search=search,
        team_id=team_id,
    )
    return PlayerDirectoryResponse(
        items=page.items,
        total=page.total,
        limit=limit,
        offset=offset,
    )


@router.get("/{player_id}", response_model=PlayerDetailResponse)
def get_player(player_id: int, db: DbSession) -> Player:
    try:
        return fetch_player(db, player_id)
    except SportsRecordNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
