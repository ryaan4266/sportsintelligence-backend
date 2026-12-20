from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import User
from app.schemas.watchlist import (
    NCAAWatchlistResponse,
    NCAAWatchlistStatusResponse,
)
from app.services.ncaa_breakout_discovery import SUPPORTED_BREAKOUT_SEASONS
from app.services.ncaa_watchlist import (
    NCAAWatchlistAthleteNotFound,
    NCAAWatchlistUnavailable,
    get_ncaa_watchlist_status,
    list_ncaa_watchlist,
    remove_ncaa_watchlist_entry,
    save_ncaa_watchlist_entry,
)


router = APIRouter(prefix="/ncaa/watchlist", tags=["ncaa-watchlist"])
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
AthleteId = Annotated[int, Path(gt=0)]


def _not_found(error: NCAAWatchlistAthleteNotFound) -> HTTPException:
    return HTTPException(status_code=404, detail=str(error))


def _unavailable(error: NCAAWatchlistUnavailable) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="Watchlist data is temporarily unavailable",
    )


@router.get("", response_model=NCAAWatchlistResponse)
def get_watchlist(
    db: DbSession,
    current_user: CurrentUser,
    season: Annotated[int, Query()],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> NCAAWatchlistResponse:
    if season not in SUPPORTED_BREAKOUT_SEASONS:
        supported = ", ".join(str(value) for value in SUPPORTED_BREAKOUT_SEASONS)
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported NCAA season {season}. Available seasons: {supported}",
        )
    try:
        return list_ncaa_watchlist(
            db,
            owner_user_id=current_user.id,
            season=season,
            limit=limit,
            offset=offset,
        )
    except NCAAWatchlistUnavailable as error:
        raise _unavailable(error) from error


@router.put("/{athlete_id}", response_model=NCAAWatchlistStatusResponse)
def save_watchlist_player(
    athlete_id: AthleteId,
    response: Response,
    db: DbSession,
    current_user: CurrentUser,
) -> NCAAWatchlistStatusResponse:
    try:
        entry, created = save_ncaa_watchlist_entry(
            db,
            owner_user_id=current_user.id,
            athlete_id=athlete_id,
        )
    except NCAAWatchlistAthleteNotFound as error:
        raise _not_found(error) from error
    except NCAAWatchlistUnavailable as error:
        raise _unavailable(error) from error
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return NCAAWatchlistStatusResponse(
        athlete_id=athlete_id,
        saved=True,
        saved_at=entry.created_at,
    )


@router.delete("/{athlete_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_watchlist_player(
    athlete_id: AthleteId,
    db: DbSession,
    current_user: CurrentUser,
) -> Response:
    try:
        remove_ncaa_watchlist_entry(
            db,
            owner_user_id=current_user.id,
            athlete_id=athlete_id,
        )
    except NCAAWatchlistAthleteNotFound as error:
        raise _not_found(error) from error
    except NCAAWatchlistUnavailable as error:
        raise _unavailable(error) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{athlete_id}/status", response_model=NCAAWatchlistStatusResponse)
def get_watchlist_player_status(
    athlete_id: AthleteId,
    db: DbSession,
    current_user: CurrentUser,
) -> NCAAWatchlistStatusResponse:
    try:
        entry = get_ncaa_watchlist_status(
            db,
            owner_user_id=current_user.id,
            athlete_id=athlete_id,
        )
    except NCAAWatchlistAthleteNotFound as error:
        raise _not_found(error) from error
    except NCAAWatchlistUnavailable as error:
        raise _unavailable(error) from error
    return NCAAWatchlistStatusResponse(
        athlete_id=athlete_id,
        saved=entry is not None,
        saved_at=entry.created_at if entry is not None else None,
    )
