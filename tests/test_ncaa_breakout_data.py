from __future__ import annotations

from dataclasses import dataclass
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
from app.services.ncaa_breakout import (
    BreakoutConfig,
    BreakoutDataIntegrityError,
    NCAABreakoutCalculator,
    game_exclusion_reasons,
)
from app.services.ncaa_breakout_data import NCAABreakoutDatabaseService


UTC = timezone.utc
OBSERVED_AT = datetime(2026, 11, 1, 12, tzinfo=UTC)
CUTOFF = datetime(2026, 11, 20, 23, 59, tzinfo=UTC)


@dataclass
class World:
    session: Session
    season: NCAASeason
    home: NCAATeam
    away: NCAATeam
    third: NCAATeam
    run: NCAADataSyncRun


@pytest.fixture()
def ncaa_session():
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


def add_run(
    session: Session,
    key: str,
    *,
    status: str = "succeeded",
    completed_at: datetime | None = OBSERVED_AT,
) -> NCAADataSyncRun:
    run = NCAADataSyncRun(
        idempotency_key=key,
        provider="cbbd",
        dataset="ncaa_games",
        season_year=2027,
        status=status,
        completed_at=completed_at,
    )
    session.add(run)
    session.flush()
    return run


def seed_world(session: Session) -> World:
    run = add_run(session, "seed")
    season = NCAASeason(ending_year=2027, label="2026-27", is_current=True)
    home = NCAATeam(provider="cbbd", provider_team_id="h", school="Home")
    away = NCAATeam(provider="cbbd", provider_team_id="a", school="Away")
    third = NCAATeam(provider="cbbd", provider_team_id="x", school="Non-DI")
    session.add_all([season, home, away, third])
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
            NCAATeamSeason(
                season=season,
                team=third,
                is_division_i=False,
                observed_at=OBSERVED_AT,
                last_sync_run=run,
            ),
        ]
    )
    session.flush()
    return World(session, season, home, away, third, run)


def add_athlete(
    world: World,
    display_name: str,
    provider_id: str,
    *,
    with_identity: bool = True,
    aliases: int = 1,
    identity_run: NCAADataSyncRun | None = None,
) -> NCAAAthlete:
    athlete = NCAAAthlete(display_name=display_name)
    world.session.add(athlete)
    world.session.flush()
    if with_identity:
        for index in range(aliases):
            world.session.add(
                NCAAExternalPlayerIdentity(
                    athlete=athlete,
                    provider="cbbd",
                    provider_player_id=f"{provider_id}-{index}",
                    provider_source_id=f"source-{provider_id}-{index}",
                    first_seen_at=OBSERVED_AT,
                    last_seen_at=OBSERVED_AT,
                    last_sync_run=identity_run or world.run,
                )
            )
    world.session.flush()
    return athlete


def add_game(
    world: World,
    provider_game_id: str,
    start_date: datetime,
    *,
    home: NCAATeam | None = None,
    away: NCAATeam | None = None,
    status: str = "final",
    observed_at: datetime = OBSERVED_AT,
    run: NCAADataSyncRun | None = None,
) -> NCAAGame:
    game = NCAAGame(
        provider="cbbd",
        provider_game_id=provider_game_id,
        season=world.season,
        home_team=home or world.home,
        away_team=away or world.away,
        start_date=start_date,
        season_type="regular",
        status=status,
        observed_at=observed_at,
        last_sync_run=run or world.run,
    )
    world.session.add(game)
    world.session.flush()
    return game


def add_stat(
    world: World,
    game: NCAAGame,
    athlete: NCAAAthlete,
    team: NCAATeam,
    *,
    minutes: Decimal | None = Decimal("20"),
    points: int | None = 10,
    rebounds: int | None = 4,
    offensive_rebounds: int | None = 1,
    defensive_rebounds: int | None = 3,
    assists: int | None = 3,
    steals: int | None = 1,
    blocks: int | None = 0,
    turnovers: int | None = 2,
    field_goals_made: int | None = 4,
    field_goals_attempted: int | None = 8,
    three_point_made: int | None = 1,
    three_point_attempted: int | None = 3,
    free_throws_made: int | None = 1,
    free_throws_attempted: int | None = 2,
    observed_at: datetime = OBSERVED_AT,
    run: NCAADataSyncRun | None = None,
) -> NCAAPlayerGameStat:
    row = NCAAPlayerGameStat(
        game=game,
        athlete=athlete,
        team=team,
        minutes=minutes,
        points=points,
        rebounds=rebounds,
        offensive_rebounds=offensive_rebounds,
        defensive_rebounds=defensive_rebounds,
        assists=assists,
        steals=steals,
        blocks=blocks,
        turnovers=turnovers,
        field_goals_made=field_goals_made,
        field_goals_attempted=field_goals_attempted,
        three_point_made=three_point_made,
        three_point_attempted=three_point_attempted,
        free_throws_made=free_throws_made,
        free_throws_attempted=free_throws_attempted,
        observed_at=observed_at,
        last_sync_run=run or world.run,
    )
    world.session.add(row)
    world.session.flush()
    return row


def by_provider_id(inputs, provider_game_id: str):
    return next(
        game for game in inputs.games if game.provider_game_id == provider_game_id
    )


def test_loader_maps_exact_values_preserves_same_names_and_uses_two_selects(
    ncaa_session,
) -> None:
    session, engine = ncaa_session
    world = seed_world(session)
    first = add_athlete(world, "Isaiah Brown", "one", aliases=2)
    second = add_athlete(world, "Isaiah Brown", "two")
    game = add_game(world, "100", datetime(2026, 11, 2, tzinfo=UTC))
    add_stat(
        world,
        game,
        first,
        world.home,
        points=0,
        offensive_rebounds=None,
        defensive_rebounds=None,
        three_point_made=0,
        free_throws_made=0,
    )
    add_stat(world, game, second, world.away, minutes=Decimal("19.50"))
    session.commit()

    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    event.listen(engine, "before_cursor_execute", capture)
    try:
        inputs = NCAABreakoutDatabaseService(session).load_inputs(2027, CUTOFF)
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert statements == ["SELECT", "SELECT"]
    assert inputs.metadata.query_count == 2
    assert len(inputs.player_rows) == 2
    assert {row.athlete_id for row in inputs.player_rows} == {first.id, second.id}
    mapped = next(row for row in inputs.player_rows if row.athlete_id == first.id)
    assert mapped.game_id == game.id
    assert mapped.team_id == world.home.id
    assert mapped.points == 0
    assert mapped.minutes == Decimal("20.00")
    assert mapped.offensive_rebounds is None
    assert mapped.defensive_rebounds is None
    assert mapped.three_point_made == 0
    assert mapped.player_record_valid is True
    assert mapped.identity_verified is True
    assert inputs.athlete_names[0].display_name == "Isaiah Brown"
    assert inputs.athlete_names[1].display_name == "Isaiah Brown"
    assert by_provider_id(inputs, "100").home_box_complete is True
    assert by_provider_id(inputs, "100").away_box_complete is True


def test_cutoff_excludes_future_events_and_unprovable_later_observations(
    ncaa_session,
) -> None:
    session, _engine = ncaa_session
    world = seed_world(session)
    home = add_athlete(world, "Home Player", "home")
    away = add_athlete(world, "Away Player", "away")
    visible = add_game(world, "visible", datetime(2026, 11, 10, tzinfo=UTC))
    add_stat(world, visible, home, world.home)
    add_stat(world, visible, away, world.away)

    future = add_game(world, "future", CUTOFF + timedelta(seconds=1))
    add_stat(world, future, home, world.home)
    add_stat(world, future, away, world.away)

    late_game = add_game(
        world,
        "late-game-observation",
        datetime(2026, 11, 11, tzinfo=UTC),
        observed_at=CUTOFF + timedelta(seconds=1),
    )
    add_stat(world, late_game, home, world.home)
    add_stat(world, late_game, away, world.away)

    late_stat = add_game(
        world, "late-stat-observation", datetime(2026, 11, 12, tzinfo=UTC)
    )
    add_stat(
        world,
        late_stat,
        home,
        world.home,
        observed_at=CUTOFF + timedelta(seconds=1),
    )
    add_stat(
        world,
        late_stat,
        away,
        world.away,
        observed_at=CUTOFF + timedelta(seconds=1),
    )
    session.commit()

    inputs = NCAABreakoutDatabaseService(session).load_inputs(2027, CUTOFF)

    assert {game.provider_game_id for game in inputs.games} == {
        "visible",
        "late-stat-observation",
    }
    assert {row.game_id for row in inputs.player_rows} == {visible.id}
    late_coverage = by_provider_id(inputs, "late-stat-observation")
    assert "coverage_excluded_game" in game_exclusion_reasons(late_coverage)
    assert "does not claim reconstruction" in inputs.metadata.historical_availability_note


def test_coverage_status_division_and_current_quarantine_policy(ncaa_session) -> None:
    session, _engine = ncaa_session
    world = seed_world(session)
    home = add_athlete(world, "Home Player", "home")
    away = add_athlete(world, "Away Player", "away")

    complete = add_game(world, "complete", datetime(2026, 11, 2, tzinfo=UTC))
    add_stat(world, complete, home, world.home)
    add_stat(world, complete, away, world.away)

    add_game(world, "zero-box", datetime(2026, 11, 3, tzinfo=UTC))

    one_sided = add_game(world, "211438", datetime(2026, 11, 4, tzinfo=UTC))
    add_stat(world, one_sided, home, world.home)

    zero_minutes = add_game(world, "zero-minutes", datetime(2026, 11, 5, tzinfo=UTC))
    add_stat(world, zero_minutes, home, world.home, minutes=Decimal("0"))
    add_stat(world, zero_minutes, away, world.away, minutes=Decimal("0"))

    scheduled = add_game(
        world,
        "scheduled",
        datetime(2026, 11, 6, tzinfo=UTC),
        status="scheduled",
    )
    add_stat(world, scheduled, home, world.home)
    add_stat(world, scheduled, away, world.away)

    non_di = add_game(
        world,
        "non-di",
        datetime(2026, 11, 7, tzinfo=UTC),
        away=world.third,
    )
    add_stat(world, non_di, home, world.home)
    add_stat(world, non_di, away, world.third)

    quarantined = add_game(world, "378083", datetime(2026, 11, 8, tzinfo=UTC))
    add_stat(world, quarantined, home, world.home)
    add_stat(world, quarantined, away, world.away)

    recovered = add_game(world, "378699", datetime(2026, 11, 9, tzinfo=UTC))
    add_stat(world, recovered, home, world.home)
    add_stat(world, recovered, away, world.away)
    session.commit()

    inputs = NCAABreakoutDatabaseService(session).load_inputs(2027, CUTOFF)

    assert game_exclusion_reasons(by_provider_id(inputs, "complete")) == ()
    assert "coverage_excluded_game" in game_exclusion_reasons(
        by_provider_id(inputs, "zero-box")
    )
    assert "coverage_excluded_game" in game_exclusion_reasons(
        by_provider_id(inputs, "211438")
    )
    assert "coverage_excluded_game" in game_exclusion_reasons(
        by_provider_id(inputs, "zero-minutes")
    )
    assert "non_final_game" in game_exclusion_reasons(
        by_provider_id(inputs, "scheduled")
    )
    assert "non_division_i_game" in game_exclusion_reasons(
        by_provider_id(inputs, "non-di")
    )
    assert "quarantined_game" in game_exclusion_reasons(
        by_provider_id(inputs, "378083")
    )
    assert game_exclusion_reasons(by_provider_id(inputs, "378699")) == ()
    assert inputs.metadata.known_quarantined_game_ids == ("378083",)
    assert inputs.metadata.recovered_game_ids == ("378699",)


def test_provenance_identity_and_aliases_are_validated_without_row_duplication(
    ncaa_session,
) -> None:
    session, _engine = ncaa_session
    world = seed_world(session)
    failed = add_run(
        session,
        "failed",
        status="failed",
        completed_at=OBSERVED_AT,
    )
    aliased_player = add_athlete(world, "Alias Player", "alias", aliases=3)
    no_identity = add_athlete(
        world, "No Identity", "none", with_identity=False
    )
    game = add_game(world, "provenance", datetime(2026, 11, 2, tzinfo=UTC))
    add_stat(world, game, aliased_player, world.home, run=failed)
    add_stat(world, game, no_identity, world.away)
    session.commit()

    inputs = NCAABreakoutDatabaseService(session).load_inputs(2027, CUTOFF)

    assert len(inputs.player_rows) == 2
    alias_row = next(
        row for row in inputs.player_rows if row.athlete_id == aliased_player.id
    )
    no_identity_row = next(
        row for row in inputs.player_rows if row.athlete_id == no_identity.id
    )
    assert alias_row.player_record_valid is False
    assert alias_row.identity_verified is True
    assert no_identity_row.player_record_valid is True
    assert no_identity_row.identity_verified is False
    assert inputs.metadata.player_rows_with_unverified_provenance == 1
    assert inputs.metadata.player_rows_with_unverified_identity == 1


def test_game_coverage_requires_an_accepted_positive_minute_row_for_each_team(
    ncaa_session,
) -> None:
    session, _engine = ncaa_session
    world = seed_world(session)
    failed = add_run(
        session,
        "failed-home-stat",
        status="failed",
        completed_at=OBSERVED_AT,
    )
    home = add_athlete(world, "Unverified Home Player", "home")
    away = add_athlete(world, "Verified Away Player", "away")
    game = add_game(world, "invalid-one-sided", datetime(2026, 11, 2, tzinfo=UTC))
    add_stat(world, game, home, world.home, run=failed)
    add_stat(world, game, away, world.away)
    session.commit()

    inputs = NCAABreakoutDatabaseService(session).load_inputs(2027, CUTOFF)
    loaded_game = by_provider_id(inputs, "invalid-one-sided")

    assert loaded_game.home_box_complete is True
    assert loaded_game.away_box_complete is True
    assert loaded_game.home_positive_minutes is False
    assert loaded_game.away_positive_minutes is True
    assert "coverage_excluded_game" in game_exclusion_reasons(loaded_game)


def test_partial_target_is_reported_without_fabricating_a_player_row(
    ncaa_session,
) -> None:
    session, _engine = ncaa_session
    world = seed_world(session)
    home = add_athlete(world, "Charlie Yoder", "charlie")
    away = add_athlete(world, "Away Player", "away")
    game = add_game(world, "212801", datetime(2026, 11, 2, tzinfo=UTC))
    add_stat(world, game, home, world.home)
    add_stat(world, game, away, world.away)
    session.commit()

    inputs = NCAABreakoutDatabaseService(session).load_inputs(2027, CUTOFF)

    assert inputs.metadata.known_partial_game_ids == ("212801",)
    assert len(inputs.player_rows) == 2
    assert len({(row.game_id, row.team_id, row.athlete_id) for row in inputs.player_rows}) == 2


def test_pipeline_builds_one_deterministic_cohort_and_remains_read_only(
    ncaa_session,
) -> None:
    session, engine = ncaa_session
    world = seed_world(session)
    home = add_athlete(world, "Breakout Player", "home")
    away = add_athlete(world, "Reference Player", "away")
    for index in range(8):
        game = add_game(
            world,
            str(1_000 + index),
            datetime(2026, 11, 10 + index, tzinfo=UTC),
        )
        add_stat(
            world,
            game,
            home,
            world.home,
            points=5 + index,
            field_goals_made=2 + (index // 3),
        )
        add_stat(world, game, away, world.away, points=8)
    session.commit()
    before = (
        session.scalar(select(func.count()).select_from(NCAAGame)),
        session.scalar(select(func.count()).select_from(NCAAPlayerGameStat)),
    )
    calculator = NCAABreakoutCalculator(
        BreakoutConfig(minimum_reference_population=1)
    )
    service = NCAABreakoutDatabaseService(session, calculator)

    first = service.calculate(2027, CUTOFF)
    second = service.calculate(2027, CUTOFF)

    assert first.status == "COMPLETE"
    assert first.snapshot is not None
    assert second.snapshot is not None
    assert first.snapshot.metadata.input_fingerprint == second.snapshot.metadata.input_fingerprint
    assert first.snapshot.players == second.snapshot.players
    assert first.summary.eligible_athletes == 2
    assert first.summary.provisional_athletes == 2
    assert first.summary.scored_athletes == 2
    assert first.summary.null_score_athletes == 0
    assert first.inputs.metadata.query_count == 2
    after = (
        session.scalar(select(func.count()).select_from(NCAAGame)),
        session.scalar(select(func.count()).select_from(NCAAPlayerGameStat)),
    )
    assert after == before
    assert not session.new
    assert not session.dirty
    assert not session.deleted
    assert engine.dialect.name == "sqlite"


def test_empty_valid_population_returns_typed_safe_result(ncaa_session) -> None:
    session, _engine = ncaa_session
    seed_world(session)
    session.commit()

    result = NCAABreakoutDatabaseService(session).calculate(2027, CUTOFF)

    assert result.status == "EMPTY_VALID_COHORT"
    assert result.snapshot is None
    assert result.failure_code == "empty_prior_population"
    assert result.summary.candidate_athletes == 0
    assert result.summary.minimum_score is None
    assert result.inputs.metadata.query_count == 2


def test_evaluation_cutoff_requires_an_explicit_timezone(ncaa_session) -> None:
    session, _engine = ncaa_session
    seed_world(session)
    session.commit()

    with pytest.raises(ValueError, match="timezone-aware"):
        NCAABreakoutDatabaseService(session).load_inputs(
            2027, datetime(2026, 11, 20, 23, 59)
        )


def test_cross_team_canonical_collision_fails_before_scoring(ncaa_session) -> None:
    session, _engine = ncaa_session
    world = seed_world(session)
    collision = add_athlete(world, "Collision", "collision")
    game = add_game(world, "collision", datetime(2026, 11, 2, tzinfo=UTC))
    add_stat(world, game, collision, world.home)
    add_stat(world, game, collision, world.away)
    session.commit()

    with pytest.raises(
        BreakoutDataIntegrityError, match="cross_team_canonical_collision"
    ):
        NCAABreakoutDatabaseService(session).calculate(2027, CUTOFF)
