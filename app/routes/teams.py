from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Team
from app.queries import SportsRecordNotFound
from app.queries import get_team as fetch_team
from app.queries import list_teams as fetch_teams
from app.schemas import TeamDetailResponse, TeamResponse


router = APIRouter(prefix="/teams", tags=["teams"])

DbSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=list[TeamResponse])
def list_teams(db: DbSession) -> list[Team]:
    return fetch_teams(db)


@router.get("/{team_id}", response_model=TeamDetailResponse)
def get_team(team_id: int, db: DbSession) -> Team:
    try:
        return fetch_team(db, team_id)
    except SportsRecordNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
