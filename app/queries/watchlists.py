from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    NCAAAthlete,
    NCAARosterMembership,
    NCAASeason,
    NCAATeam,
    NCAAWatchlistEntry,
)


@dataclass(frozen=True, slots=True)
class NCAAWatchlistRow:
    entry_id: int
    athlete_id: int
    display_name: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NCAAWatchlistTeamRow:
    athlete_id: int
    team_id: int
    team_name: str


def ncaa_athlete_exists(db: Session, athlete_id: int) -> bool:
    return db.scalar(
        select(NCAAAthlete.id).where(NCAAAthlete.id == athlete_id)
    ) is not None


def get_ncaa_watchlist_entry(
    db: Session,
    owner_user_id: int,
    athlete_id: int,
) -> NCAAWatchlistEntry | None:
    return db.scalar(
        select(NCAAWatchlistEntry).where(
            NCAAWatchlistEntry.owner_user_id == owner_user_id,
            NCAAWatchlistEntry.athlete_id == athlete_id,
        )
    )


def count_ncaa_watchlist_entries(db: Session, owner_user_id: int) -> int:
    return int(
        db.scalar(
            select(func.count(NCAAWatchlistEntry.id)).where(
                NCAAWatchlistEntry.owner_user_id == owner_user_id
            )
        )
        or 0
    )


def list_ncaa_watchlist_rows(
    db: Session,
    owner_user_id: int,
    *,
    limit: int,
    offset: int,
) -> list[NCAAWatchlistRow]:
    rows = db.execute(
        select(
            NCAAWatchlistEntry.id.label("entry_id"),
            NCAAWatchlistEntry.athlete_id,
            NCAAAthlete.display_name,
            NCAAWatchlistEntry.created_at,
        )
        .join(NCAAAthlete, NCAAAthlete.id == NCAAWatchlistEntry.athlete_id)
        .where(NCAAWatchlistEntry.owner_user_id == owner_user_id)
        .order_by(
            NCAAWatchlistEntry.created_at.desc(),
            NCAAWatchlistEntry.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return [NCAAWatchlistRow(**row._mapping) for row in rows]


def list_ncaa_watchlist_team_rows(
    db: Session,
    athlete_ids: list[int] | tuple[int, ...],
    *,
    season: int,
) -> list[NCAAWatchlistTeamRow]:
    unique_ids = tuple(sorted(set(athlete_ids)))
    if not unique_ids:
        return []
    rows = db.execute(
        select(
            NCAARosterMembership.athlete_id,
            NCAATeam.id.label("team_id"),
            NCAATeam.school.label("team_name"),
        )
        .join(NCAASeason, NCAASeason.id == NCAARosterMembership.season_id)
        .join(NCAATeam, NCAATeam.id == NCAARosterMembership.team_id)
        .where(
            NCAASeason.ending_year == season,
            NCAARosterMembership.athlete_id.in_(unique_ids),
        )
        .order_by(
            NCAARosterMembership.athlete_id,
            NCAATeam.school,
            NCAATeam.id,
        )
    ).all()
    return [NCAAWatchlistTeamRow(**row._mapping) for row in rows]
