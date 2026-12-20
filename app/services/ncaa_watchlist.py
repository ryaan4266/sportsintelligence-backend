from __future__ import annotations

from collections import defaultdict

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import NCAAWatchlistEntry
from app.queries.watchlists import (
    count_ncaa_watchlist_entries,
    get_ncaa_watchlist_entry,
    list_ncaa_watchlist_rows,
    list_ncaa_watchlist_team_rows,
    ncaa_athlete_exists,
)
from app.schemas.ncaa import NCAABreakoutTeamResponse, NCAAPagination
from app.schemas.watchlist import (
    NCAAWatchlistBreakoutSummaryResponse,
    NCAAWatchlistEntryResponse,
    NCAAWatchlistResponse,
)
from app.services.ncaa_breakout_discovery import (
    BreakoutReadUnavailable,
    NCAABreakoutReadService,
)


class NCAAWatchlistAthleteNotFound(LookupError):
    pass


class NCAAWatchlistUnavailable(RuntimeError):
    pass


def _unavailable(error: Exception) -> NCAAWatchlistUnavailable:
    return NCAAWatchlistUnavailable("Watchlist data is temporarily unavailable")


def save_ncaa_watchlist_entry(
    db: Session,
    *,
    owner_user_id: int,
    athlete_id: int,
) -> tuple[NCAAWatchlistEntry, bool]:
    try:
        if not ncaa_athlete_exists(db, athlete_id):
            raise NCAAWatchlistAthleteNotFound(
                f"NCAA athlete {athlete_id} was not found"
            )
        existing = get_ncaa_watchlist_entry(db, owner_user_id, athlete_id)
        if existing is not None:
            return existing, False

        entry = NCAAWatchlistEntry(
            owner_user_id=owner_user_id,
            athlete_id=athlete_id,
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)
        return entry, True
    except NCAAWatchlistAthleteNotFound:
        db.rollback()
        raise
    except IntegrityError as error:
        db.rollback()
        try:
            concurrent = get_ncaa_watchlist_entry(db, owner_user_id, athlete_id)
        except SQLAlchemyError as lookup_error:
            db.rollback()
            raise _unavailable(lookup_error) from lookup_error
        if concurrent is not None:
            return concurrent, False
        raise _unavailable(error) from error
    except SQLAlchemyError as error:
        db.rollback()
        raise _unavailable(error) from error


def remove_ncaa_watchlist_entry(
    db: Session,
    *,
    owner_user_id: int,
    athlete_id: int,
) -> None:
    try:
        if not ncaa_athlete_exists(db, athlete_id):
            raise NCAAWatchlistAthleteNotFound(
                f"NCAA athlete {athlete_id} was not found"
            )
        entry = get_ncaa_watchlist_entry(db, owner_user_id, athlete_id)
        if entry is not None:
            db.delete(entry)
            db.commit()
    except NCAAWatchlistAthleteNotFound:
        db.rollback()
        raise
    except SQLAlchemyError as error:
        db.rollback()
        raise _unavailable(error) from error


def get_ncaa_watchlist_status(
    db: Session,
    *,
    owner_user_id: int,
    athlete_id: int,
) -> NCAAWatchlistEntry | None:
    try:
        if not ncaa_athlete_exists(db, athlete_id):
            raise NCAAWatchlistAthleteNotFound(
                f"NCAA athlete {athlete_id} was not found"
            )
        return get_ncaa_watchlist_entry(db, owner_user_id, athlete_id)
    except NCAAWatchlistAthleteNotFound:
        raise
    except SQLAlchemyError as error:
        db.rollback()
        raise _unavailable(error) from error


def list_ncaa_watchlist(
    db: Session,
    *,
    owner_user_id: int,
    season: int,
    limit: int,
    offset: int,
) -> NCAAWatchlistResponse:
    try:
        total = count_ncaa_watchlist_entries(db, owner_user_id)
        rows = list_ncaa_watchlist_rows(
            db,
            owner_user_id,
            limit=limit,
            offset=offset,
        )
        athlete_ids = [row.athlete_id for row in rows]
        team_rows = list_ncaa_watchlist_team_rows(
            db,
            athlete_ids,
            season=season,
        )
    except SQLAlchemyError as error:
        db.rollback()
        raise _unavailable(error) from error

    teams_by_athlete: dict[int, list[NCAABreakoutTeamResponse]] = defaultdict(list)
    for row in team_rows:
        teams_by_athlete[row.athlete_id].append(
            NCAABreakoutTeamResponse(
                team_id=row.team_id,
                team_name=row.team_name,
            )
        )

    breakout_status = "available"
    summaries = {}
    breakout_service = NCAABreakoutReadService(db)
    if athlete_ids:
        try:
            summaries = breakout_service.summaries_for_athletes(
                season=season,
                athlete_ids=athlete_ids,
            )
        except BreakoutReadUnavailable:
            breakout_status = "temporarily_unavailable"

    items: list[NCAAWatchlistEntryResponse] = []
    for row in rows:
        breakout = summaries.get(row.athlete_id)
        teams = teams_by_athlete[row.athlete_id]
        if not teams and breakout is not None:
            teams = breakout.recent_teams
        items.append(
            NCAAWatchlistEntryResponse(
                athlete_id=row.athlete_id,
                display_name=row.display_name,
                saved_at=row.created_at,
                season=season,
                teams=teams,
                breakout_summary=(
                    NCAAWatchlistBreakoutSummaryResponse(
                        season=season,
                        evaluation_cutoff=breakout_service.evaluation_cutoff,
                        is_demo_snapshot=breakout_service.is_demo_snapshot,
                        eligibility_status=breakout.eligibility_status,
                        eligibility_class=breakout.eligibility_class,
                        score_status=breakout.score_status,
                        score=breakout.score,
                        rank=breakout.rank,
                        tier=breakout.tier,
                        confidence=breakout.confidence,
                        provisional=breakout.provisional,
                    )
                    if breakout is not None
                    else None
                ),
            )
        )

    return NCAAWatchlistResponse(
        season=season,
        breakout_status=breakout_status,
        items=items,
        pagination=NCAAPagination(
            total=total,
            limit=limit,
            offset=offset,
            has_more=offset + limit < total,
        ),
    )
