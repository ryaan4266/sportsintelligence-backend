from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    NCAAAthlete,
    NCAADataSyncRun,
    NCAAExternalPlayerIdentity,
    NCAAGame,
    NCAAPlayerGameStat,
    NCAASeason,
    NCAATeam,
    NCAATeamSeason,
)
from app.services.ncaa_breakout import BreakoutConfig, NCAABreakoutCalculator
from app.services.ncaa_breakout_backtest import NCAABreakoutBacktester
from app.services.ncaa_breakout_data import NCAABreakoutDatabaseService


UTC = timezone.utc
OBSERVED_AT = datetime(2026, 12, 1, 12, tzinfo=UTC)
DATASET_SNAPSHOT = datetime(2026, 12, 5, 23, 59, 59, tzinfo=UTC)
EVALUATION_CUTOFF = datetime(2026, 1, 10, 23, 59, 59, tzinfo=UTC)


@pytest.fixture()
def historical_session():
    engine = create_engine("sqlite://", poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session, engine
    Base.metadata.drop_all(engine)


def _box_values(points: int) -> dict[str, int]:
    three_made = 1 if points >= 3 else 0
    free_throws = points % 2
    two_made = (points - 3 * three_made - free_throws) // 2
    field_goals_made = two_made + three_made
    return {
        "points": points,
        "field_goals_made": field_goals_made,
        "field_goals_attempted": field_goals_made + 4,
        "three_point_made": three_made,
        "three_point_attempted": three_made + 2,
        "free_throws_made": free_throws,
        "free_throws_attempted": free_throws + 1,
    }


def seed_historical_season(session: Session):
    run = NCAADataSyncRun(
        idempotency_key="retrospective-seed",
        provider="cbbd",
        dataset="game_level",
        season_year=2026,
        status="succeeded",
        completed_at=OBSERVED_AT,
    )
    season = NCAASeason(ending_year=2026, label="2025-26")
    home = NCAATeam(provider="cbbd", provider_team_id="home", school="Home")
    away = NCAATeam(provider="cbbd", provider_team_id="away", school="Away")
    session.add_all([run, season, home, away])
    session.flush()
    session.add_all(
        [
            NCAATeamSeason(
                season=season,
                team=home,
                is_division_i=True,
                observed_at=OBSERVED_AT,
                last_sync_run=run,
            ),
            NCAATeamSeason(
                season=season,
                team=away,
                is_division_i=True,
                observed_at=OBSERVED_AT,
                last_sync_run=run,
            ),
        ]
    )
    athletes = [
        NCAAAthlete(display_name="Same Name"),
        NCAAAthlete(display_name="Reference Player"),
        NCAAAthlete(display_name="Same Name"),
    ]
    session.add_all(athletes)
    session.flush()
    for index, athlete in enumerate(athletes, start=1):
        session.add(
            NCAAExternalPlayerIdentity(
                athlete=athlete,
                provider="cbbd",
                provider_player_id=f"player-{index}",
                provider_source_id=f"source-{index}",
                first_seen_at=OBSERVED_AT,
                last_seen_at=OBSERVED_AT,
                last_sync_run=run,
            )
        )

    future_rows: list[NCAAPlayerGameStat] = []
    for day in range(1, 14):
        game = NCAAGame(
            provider="cbbd",
            provider_game_id=f"game-{day}",
            season=season,
            home_team=home,
            away_team=away,
            start_date=datetime(2026, 1, day, 20, tzinfo=UTC),
            season_type="regular",
            status="final",
            observed_at=OBSERVED_AT,
            last_sync_run=run,
        )
        session.add(game)
        session.flush()
        primary_points = 5 if day <= 5 else (15 if day <= 10 else 14)
        reference_points = 10
        rows = [
            NCAAPlayerGameStat(
                game=game,
                team=home,
                athlete=athletes[0],
                minutes=Decimal("20"),
                rebounds=5,
                offensive_rebounds=1,
                defensive_rebounds=4,
                assists=4,
                steals=1,
                blocks=1,
                turnovers=1,
                observed_at=OBSERVED_AT,
                last_sync_run=run,
                **_box_values(primary_points),
            ),
            NCAAPlayerGameStat(
                game=game,
                team=away,
                athlete=athletes[1],
                minutes=Decimal("20"),
                rebounds=4,
                offensive_rebounds=1,
                defensive_rebounds=3,
                assists=3,
                steals=1,
                blocks=0,
                turnovers=2,
                observed_at=OBSERVED_AT,
                last_sync_run=run,
                **_box_values(reference_points),
            ),
        ]
        if day >= 3:
            provisional_points = 4 if day <= 5 else (16 if day <= 10 else 12)
            rows.append(
                NCAAPlayerGameStat(
                    game=game,
                    team=home,
                    athlete=athletes[2],
                    minutes=Decimal("20"),
                    rebounds=6,
                    offensive_rebounds=2,
                    defensive_rebounds=4,
                    assists=2,
                    steals=2,
                    blocks=0,
                    turnovers=1,
                    observed_at=OBSERVED_AT,
                    last_sync_run=run,
                    **_box_values(provisional_points),
                )
            )
        session.add_all(rows)
        if day > 10:
            future_rows.extend(rows)
    session.commit()
    return athletes, future_rows


def _backtester(session: Session) -> NCAABreakoutBacktester:
    return NCAABreakoutBacktester(
        session,
        NCAABreakoutCalculator(
            BreakoutConfig(minimum_reference_population=1)
        ),
        require_read_only=False,
    )


def test_production_cutoff_stays_strict_while_retrospective_path_uses_event_time(
    historical_session,
) -> None:
    session, engine = historical_session
    seed_historical_season(session)

    strict = NCAABreakoutDatabaseService(session).load_inputs(
        2026, EVALUATION_CUTOFF
    )
    assert strict.games == ()
    assert strict.player_rows == ()

    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = _backtester(session).run(
            2026, DATASET_SNAPSHOT, [EVALUATION_CUTOFF]
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert statements == ["SELECT", "SELECT"]
    assert result.database_query_count == 2
    cutoff = result.cutoff_results[0]
    assert cutoff.input_games == 10
    assert cutoff.input_player_rows == 28
    assert cutoff.max_input_event_at <= EVALUATION_CUTOFF
    assert cutoff.min_outcome_event_at > EVALUATION_CUTOFF
    assert cutoff.max_outcome_event_at <= EVALUATION_CUTOFF + timedelta(days=14)
    assert "retrospective" in result.provenance_mode
    assert "do not establish what" in result.provenance_limitation


def test_backtest_preserves_same_name_ids_and_locked_scoring(historical_session) -> None:
    session, _engine = historical_session
    athletes, _future_rows = seed_historical_season(session)

    result = _backtester(session).run(
        2026, DATASET_SNAPSHOT, [EVALUATION_CUTOFF]
    )

    cutoff = result.cutoff_results[0]
    assert cutoff.scored_athletes == 3
    assert cutoff.priority_eligible_athletes == 2
    assert cutoff.provisional_athletes == 1
    assert cutoff.complete_outcomes == 3
    assert cutoff.missing_outcomes == 0
    assert cutoff.impact_common_population == 2
    breakout_method = next(
        method for method in cutoff.methods if method.method == "breakout"
    )
    assert breakout_method.base_rate == Decimal("1") / Decimal("3")
    selected_ids = {
        athlete_id
        for method in cutoff.methods
        for athlete_id in method.selected_athlete_ids
    }
    assert selected_ids <= {athlete.id for athlete in athletes}
    assert athletes[0].id != athletes[2].id
    assert athletes[0].display_name == athletes[2].display_name
    assert result.methodology_version == "athena-breakout-v0.1.0"


def test_future_outcome_changes_cannot_change_historical_scores_or_rankings(
    historical_session,
) -> None:
    session, _engine = historical_session
    _athletes, future_rows = seed_historical_season(session)
    first = _backtester(session).run(
        2026, DATASET_SNAPSHOT, [EVALUATION_CUTOFF]
    )
    first_cutoff = first.cutoff_results[0]
    first_rankings = {
        method.method: method.selected_athlete_ids for method in first_cutoff.methods
    }

    for row in future_rows:
        row.points = 0
        row.field_goals_made = 0
        row.three_point_made = 0
        row.free_throws_made = 0
    session.commit()
    second = _backtester(session).run(
        2026, DATASET_SNAPSHOT, [EVALUATION_CUTOFF]
    )
    second_cutoff = second.cutoff_results[0]
    second_rankings = {
        method.method: method.selected_athlete_ids for method in second_cutoff.methods
    }

    assert first_cutoff.snapshot_id == second_cutoff.snapshot_id
    assert first_rankings == second_rankings
    assert first.backtest_id != second.backtest_id
    assert first_cutoff.methods != second_cutoff.methods


def test_backtest_is_reproducible_and_leaves_session_clean(historical_session) -> None:
    session, _engine = historical_session
    seed_historical_season(session)
    before = (
        session.scalar(select(func.count()).select_from(NCAAGame)),
        session.scalar(select(func.count()).select_from(NCAAPlayerGameStat)),
    )

    first = _backtester(session).run(
        2026, DATASET_SNAPSHOT, [EVALUATION_CUTOFF]
    )
    second = _backtester(session).run(
        2026, DATASET_SNAPSHOT, [EVALUATION_CUTOFF]
    )

    assert first.backtest_id == second.backtest_id
    assert first.cutoff_results == second.cutoff_results
    assert first.method_summaries == second.method_summaries
    assert first.random_seed == 20_260_318
    after = (
        session.scalar(select(func.count()).select_from(NCAAGame)),
        session.scalar(select(func.count()).select_from(NCAAPlayerGameStat)),
    )
    assert after == before
    assert not session.new
    assert not session.dirty
    assert not session.deleted


def test_read_only_enforcement_rejects_non_postgresql_test_session(
    historical_session,
) -> None:
    session, _engine = historical_session
    seed_historical_season(session)

    with pytest.raises(RuntimeError, match="only supported for PostgreSQL"):
        NCAABreakoutBacktester(session).run(
            2026, DATASET_SNAPSHOT, [EVALUATION_CUTOFF]
        )


def test_cutoffs_must_be_aware_unique_and_ordered(historical_session) -> None:
    session, _engine = historical_session
    seed_historical_season(session)
    backtester = _backtester(session)

    with pytest.raises(ValueError, match="timezone-aware"):
        backtester.run(
            2026,
            DATASET_SNAPSHOT,
            [datetime(2026, 1, 10, 23, 59, 59)],
        )
    with pytest.raises(ValueError, match="strictly increasing"):
        backtester.run(
            2026,
            DATASET_SNAPSHOT,
            [EVALUATION_CUTOFF, EVALUATION_CUTOFF],
        )
