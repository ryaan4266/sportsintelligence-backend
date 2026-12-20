from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    NCAAAPPollRanking,
    NCAAAPPollSnapshot,
    NCAAAthlete,
    NCAAConference,
    NCAADataSyncRun,
    NCAAExternalPlayerIdentity,
    NCAAGame,
    NCAAPlayerGameStat,
    NCAAPlayerSeasonStat,
    NCAARosterMembership,
    NCAASeason,
    NCAATeam,
    NCAATeamSeason,
)


@pytest.fixture()
def ncaa_session() -> Session:
    engine = create_engine("sqlite://", poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    Base.metadata.drop_all(engine)


def test_ncaa_relationships_support_transfers_and_roster_only_players(
    ncaa_session: Session,
) -> None:
    sync_run = NCAADataSyncRun(
        idempotency_key="cbbd:rosters:2027:2026-11-17",
        provider="cbbd",
        dataset="rosters",
        season_year=2027,
    )
    season = NCAASeason(ending_year=2027, label="2026–27", is_current=True)
    conference = NCAAConference(
        provider="cbbd",
        provider_conference_id="2",
        name="Atlantic Coast Conference",
        abbreviation="ACC",
        last_sync_run=sync_run,
    )
    first_team = NCAATeam(
        provider="cbbd",
        provider_team_id="72",
        provider_source_id="150",
        school="Duke",
        last_sync_run=sync_run,
    )
    second_team = NCAATeam(
        provider="cbbd",
        provider_team_id="359",
        school="Xavier",
        last_sync_run=sync_run,
    )
    ncaa_session.add_all([season, conference, first_team, second_team])
    ncaa_session.flush()

    directory_membership = NCAATeamSeason(
        season=season,
        team=first_team,
        conference=conference,
        is_division_i=True,
        directory_verified_at=datetime(2026, 11, 17, tzinfo=timezone.utc),
        last_sync_run=sync_run,
    )
    ncaa_session.add_all(
        [
            directory_membership,
            NCAATeamSeason(
                season=season,
                team=second_team,
                conference=None,
                is_division_i=False,
                last_sync_run=sync_run,
            ),
        ]
    )

    transfer = NCAAAthlete(display_name="Transfer Player")
    roster_only = NCAAAthlete(display_name="Roster Only")
    ncaa_session.add_all([transfer, roster_only])
    ncaa_session.flush()
    ncaa_session.add_all(
        [
            NCAAExternalPlayerIdentity(
                athlete=transfer,
                provider="cbbd",
                provider_player_id="7363",
                provider_source_id="5152658",
                last_sync_run=sync_run,
            ),
            NCAARosterMembership(
                season=season,
                team=first_team,
                athlete=transfer,
                raw_position=None,
                normalized_position=None,
                last_sync_run=sync_run,
            ),
            NCAARosterMembership(
                season=season,
                team=first_team,
                athlete=roster_only,
                raw_position=None,
                last_sync_run=sync_run,
            ),
            NCAAPlayerSeasonStat(
                season=season,
                team=first_team,
                athlete=transfer,
                raw_position=None,
                games=29,
                points=0,
                last_sync_run=sync_run,
            ),
            NCAAPlayerSeasonStat(
                season=season,
                team=second_team,
                athlete=transfer,
                raw_position=None,
                games=1,
                points=None,
                last_sync_run=sync_run,
            ),
        ]
    )
    poll = NCAAAPPollSnapshot(season=season, season_type="regular", week=1)
    poll.rankings.append(
        NCAAAPPollRanking(team=first_team, ranking=None, points=12)
    )
    game = NCAAGame(
        provider="cbbd",
        provider_game_id="214375",
        season=season,
        home_team=first_team,
        away_team=second_team,
        start_date=datetime(2026, 11, 17, tzinfo=timezone.utc),
        season_type="regular",
        status="final",
        last_sync_run=sync_run,
    )
    game.player_stats.append(
        NCAAPlayerGameStat(
            team=first_team,
            athlete=transfer,
            raw_position=None,
            minutes=None,
            points=0,
            last_sync_run=sync_run,
        )
    )
    ncaa_session.add_all([poll, game])
    ncaa_session.commit()

    loaded_transfer = ncaa_session.scalar(
        select(NCAAAthlete).where(NCAAAthlete.id == transfer.id)
    )
    assert loaded_transfer is not None
    assert {(row.team.school, row.points) for row in loaded_transfer.season_stats} == {
        ("Duke", 0),
        ("Xavier", None),
    }
    assert loaded_transfer.external_identities[0].provider_player_id == "7363"
    assert roster_only.season_stats == []
    assert roster_only.roster_memberships[0].raw_position is None
    assert directory_membership.is_division_i is True
    assert directory_membership.conference is conference
    assert poll.rankings[0].ranking is None
    assert loaded_transfer.game_stats[0].game is game
    assert loaded_transfer.game_stats[0].minutes is None
    assert loaded_transfer.game_stats[0].points == 0


def test_ncaa_uniqueness_and_foreign_keys_are_enforced(
    ncaa_session: Session,
) -> None:
    season = NCAASeason(ending_year=2027, label="2026–27")
    team = NCAATeam(
        provider="cbbd", provider_team_id="72", school="Duke"
    )
    athlete = NCAAAthlete(display_name="Player")
    ncaa_session.add_all([season, team, athlete])
    ncaa_session.flush()
    ncaa_session.add(
        NCAAPlayerSeasonStat(
            season=season,
            team=team,
            athlete=athlete,
            games=None,
            points=None,
        )
    )
    ncaa_session.commit()

    ncaa_session.add(
        NCAAPlayerSeasonStat(
            season_id=season.id,
            team_id=team.id,
            athlete_id=athlete.id,
        )
    )
    with pytest.raises(IntegrityError):
        ncaa_session.commit()
    ncaa_session.rollback()
    ncaa_session.add(
        NCAARosterMembership(
            season_id=season.id,
            team_id=team.id,
            athlete_id=999_999,
        )
    )
    with pytest.raises(IntegrityError):
        ncaa_session.commit()
    ncaa_session.rollback()
