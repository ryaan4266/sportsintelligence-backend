from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    NCAAAPPollRanking,
    NCAAAPPollSnapshot,
    NCAAAthlete,
    NCAAConference,
    NCAAPlayerSeasonStat,
    NCAARosterMembership,
    NCAASeason,
    NCAATeam,
    NCAATeamSeason,
)


@dataclass(frozen=True, slots=True)
class NCAARosterPlayerRow:
    athlete_id: int
    display_name: str
    team_id: int
    team_name: str
    conference_id: int | None
    conference_name: str | None
    raw_position: str | None
    jersey: str | None
    height_inches: int | None
    weight_pounds: int | None


@dataclass(frozen=True, slots=True)
class NCAAAthleteIdentity:
    athlete_id: int
    display_name: str
    first_name: str | None
    last_name: str | None


@dataclass(frozen=True, slots=True)
class NCAASeasonDescriptor:
    season: int
    label: str
    is_current: bool
    stat_count: int
    data_cutoff: datetime | None


def list_ncaa_roster_rows(
    db: Session,
    season: int,
) -> list[NCAARosterPlayerRow]:
    rows = db.execute(
        select(
            NCAARosterMembership.athlete_id,
            NCAAAthlete.display_name,
            NCAARosterMembership.team_id,
            NCAATeam.school,
            NCAATeamSeason.conference_id,
            NCAAConference.abbreviation.label("conference_name"),
            NCAARosterMembership.raw_position,
            NCAARosterMembership.jersey,
            NCAARosterMembership.height_inches,
            NCAARosterMembership.weight_pounds,
        )
        .join(NCAASeason, NCAASeason.id == NCAARosterMembership.season_id)
        .join(NCAAAthlete, NCAAAthlete.id == NCAARosterMembership.athlete_id)
        .join(NCAATeam, NCAATeam.id == NCAARosterMembership.team_id)
        .join(
            NCAATeamSeason,
            (NCAATeamSeason.season_id == NCAARosterMembership.season_id)
            & (NCAATeamSeason.team_id == NCAARosterMembership.team_id),
        )
        .outerjoin(
            NCAAConference,
            NCAAConference.id == NCAATeamSeason.conference_id,
        )
        .where(
            NCAASeason.ending_year == season,
            NCAATeamSeason.is_division_i.is_(True),
        )
        .order_by(
            NCAARosterMembership.athlete_id,
            NCAARosterMembership.team_id,
        )
    ).all()
    return [
        NCAARosterPlayerRow(
            athlete_id=row.athlete_id,
            display_name=row.display_name,
            team_id=row.team_id,
            team_name=row.school,
            conference_id=row.conference_id,
            conference_name=row.conference_name,
            raw_position=row.raw_position,
            jersey=row.jersey,
            height_inches=row.height_inches,
            weight_pounds=row.weight_pounds,
        )
        for row in rows
    ]


def get_ncaa_athlete_identity(
    db: Session,
    athlete_id: int,
) -> NCAAAthleteIdentity | None:
    row = db.execute(
        select(
            NCAAAthlete.id,
            NCAAAthlete.display_name,
            NCAAAthlete.first_name,
            NCAAAthlete.last_name,
        ).where(NCAAAthlete.id == athlete_id)
    ).one_or_none()
    if row is None:
        return None
    return NCAAAthleteIdentity(
        athlete_id=row.id,
        display_name=row.display_name,
        first_name=row.first_name,
        last_name=row.last_name,
    )


def list_ncaa_season_descriptors(db: Session) -> list[NCAASeasonDescriptor]:
    stat_rows = db.execute(
        select(
            NCAASeason.ending_year,
            NCAASeason.label,
            NCAASeason.is_current,
            func.count(NCAAPlayerSeasonStat.id).label("stat_count"),
            func.max(NCAAPlayerSeasonStat.observed_at).label("stat_cutoff"),
        )
        .outerjoin(
            NCAAPlayerSeasonStat,
            NCAAPlayerSeasonStat.season_id == NCAASeason.id,
        )
        .group_by(NCAASeason.id)
        .order_by(NCAASeason.ending_year)
    ).all()
    poll_cutoffs = dict(
        db.execute(
            select(
                NCAASeason.ending_year,
                func.max(NCAAAPPollRanking.observed_at),
            )
            .join(
                NCAAAPPollSnapshot,
                NCAAAPPollSnapshot.season_id == NCAASeason.id,
            )
            .join(
                NCAAAPPollRanking,
                NCAAAPPollRanking.snapshot_id == NCAAAPPollSnapshot.id,
            )
            .group_by(NCAASeason.ending_year)
        ).all()
    )
    descriptors: list[NCAASeasonDescriptor] = []
    for row in stat_rows:
        cutoffs = [
            cutoff
            for cutoff in (row.stat_cutoff, poll_cutoffs.get(row.ending_year))
            if cutoff is not None
        ]
        descriptors.append(
            NCAASeasonDescriptor(
                season=row.ending_year,
                label=row.label,
                is_current=row.is_current,
                stat_count=row.stat_count,
                data_cutoff=max(cutoffs) if cutoffs else None,
            )
        )
    return descriptors
