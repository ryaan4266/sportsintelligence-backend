from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

import pytest

from app.services.ncaa_breakout import (
    Appearance,
    BreakoutConfig,
    BreakoutDataIntegrityError,
    GameInput,
    METHODOLOGY_VERSION,
    MetricEvidence,
    NCAABreakoutCalculator,
    PlayerGameInput,
    _efficiency_guard,
    aggregate_true_shooting,
    aggregate_window,
    classify_tier,
    empirical_midrank,
    harmonic_reliability,
    latent_breakout_evidence,
    minute_reliability,
    opportunity_value,
    rate_per_40,
    select_player_windows,
    shot_reliability,
)


CUTOFF = datetime(2026, 3, 20, 12, tzinfo=timezone.utc)
SMALL_COHORT = BreakoutConfig(minimum_reference_population=1)


def game(
    game_id: int,
    *,
    start_time: datetime | None = None,
    season: int = 2026,
    home_team_id: int = 1,
    away_team_id: int = 2,
    **changes,
) -> GameInput:
    values = {
        "season": season,
        "game_id": game_id,
        "provider_game_id": f"provider-{game_id}",
        "start_time": start_time or CUTOFF - timedelta(days=20 - game_id),
        "status": "final",
        "home_team_id": home_team_id,
        "away_team_id": away_team_id,
        "home_team_division_i": True,
        "away_team_division_i": True,
        "home_box_complete": True,
        "away_box_complete": True,
        "home_positive_minutes": True,
        "away_positive_minutes": True,
        "quarantined": False,
        "provenance_verified": True,
    }
    values.update(changes)
    return GameInput(**values)


def player_row(
    athlete_id: int,
    game_id: int,
    *,
    season: int = 2026,
    team_id: int = 1,
    minutes: Decimal | int | float | None = Decimal("20"),
    points: int | None = 10,
    rebounds: int | None = 4,
    assists: int | None = 3,
    steals: int | None = 1,
    blocks: int | None = 1,
    turnovers: int | None = 2,
    field_goals_made: int | None = 4,
    field_goals_attempted: int | None = 8,
    three_point_made: int | None = 1,
    three_point_attempted: int | None = 3,
    free_throws_made: int | None = 1,
    free_throws_attempted: int | None = 2,
    **changes,
) -> PlayerGameInput:
    values = {
        "season": season,
        "game_id": game_id,
        "athlete_id": athlete_id,
        "team_id": team_id,
        "minutes": minutes,
        "points": points,
        "rebounds": rebounds,
        "assists": assists,
        "steals": steals,
        "blocks": blocks,
        "turnovers": turnovers,
        "field_goals_made": field_goals_made,
        "field_goals_attempted": field_goals_attempted,
        "three_point_made": three_point_made,
        "three_point_attempted": three_point_attempted,
        "free_throws_made": free_throws_made,
        "free_throws_attempted": free_throws_attempted,
        "offensive_rebounds": None,
        "defensive_rebounds": None,
        "player_record_valid": True,
        "identity_verified": True,
    }
    values.update(changes)
    return PlayerGameInput(**values)


def history_games(count: int = 15) -> list[GameInput]:
    return [
        game(
            game_id,
            start_time=CUTOFF - timedelta(days=count - game_id),
        )
        for game_id in range(1, count + 1)
    ]


def history_rows(
    athletes: range | tuple[int, ...] | list[int],
    count: int = 15,
) -> list[PlayerGameInput]:
    return [
        player_row(athlete_id, game_id)
        for athlete_id in athletes
        for game_id in range(1, count + 1)
    ]


def result(snapshot, athlete_id: int):
    return next(player for player in snapshot.players if player.athlete_id == athlete_id)


def metric(player, code: str):
    return next(item for item in player.metrics if item.code == code)


def calculate(
    games: list[GameInput],
    rows: list[PlayerGameInput],
    config: BreakoutConfig = SMALL_COHORT,
):
    return NCAABreakoutCalculator(config).calculate(2026, CUTOFF, games, rows)


def test_exact_rate_reliability_midrank_opportunity_and_latent_math() -> None:
    assert rate_per_40(10, Decimal("40")) == Decimal("10")
    assert minute_reliability(Decimal("100")) == Decimal(
        "0.3333333333333333333333333333333333333333"
    )
    assert shot_reliability(Decimal("40")) == Decimal(
        "0.4444444444444444444444444444444444444444"
    )
    assert harmonic_reliability(
        Decimal("0.4444444444444444444444444444444444444444"),
        Decimal("0.375"),
    ) == Decimal("0.4067796610169491525423728813559322033898")
    values = [Decimal("1"), Decimal("2"), Decimal("2"), Decimal("4")]
    assert [empirical_midrank(value, values) for value in values] == [
        Decimal("0.125"),
        Decimal("0.5"),
        Decimal("0.5"),
        Decimal("0.875"),
    ]
    assert empirical_midrank(Decimal("2"), [Decimal("2")]) == Decimal("0.5")
    assert empirical_midrank(Decimal("3"), values) == Decimal("0.75")
    assert opportunity_value(Decimal("50"), Decimal("99.5")) == (
        Decimal("0"),
        Decimal("50.0"),
    )
    assert opportunity_value(Decimal("62.5"), Decimal("99.5")) == (
        Decimal("0.5"),
        Decimal("74.75"),
    )
    assert opportunity_value(Decimal("75"), Decimal("99.5")) == (
        Decimal("1"),
        Decimal("99.5"),
    )
    assert latent_breakout_evidence(Decimal("60"), Decimal("70"), Decimal("40")) == Decimal(
        "61.00"
    )


def test_window_aggregation_uses_totals_not_game_percentage_averages() -> None:
    first_game = game(1)
    second_game = game(2)
    first = Appearance(
        first_game,
        player_row(
            1,
            1,
            minutes=Decimal("10"),
            points=20,
            field_goals_made=8,
            field_goals_attempted=10,
            three_point_made=2,
            three_point_attempted=4,
            free_throws_made=2,
            free_throws_attempted=0,
        ),
        Decimal("10"),
    )
    second = Appearance(
        second_game,
        player_row(
            1,
            2,
            minutes=Decimal("30"),
            points=0,
            rebounds=0,
            assists=0,
            steals=0,
            blocks=0,
            turnovers=0,
            field_goals_made=0,
            field_goals_attempted=30,
            three_point_made=0,
            three_point_attempted=0,
            free_throws_made=0,
            free_throws_attempted=0,
        ),
        Decimal("30"),
    )
    aggregate = aggregate_window((first, second), Decimal("0.55"))

    assert aggregate.points_per_40 == Decimal("20")
    assert aggregate.true_shooting == Decimal("0.25")
    assert aggregate.field_goals_attempted == 40
    assert aggregate_true_shooting(0, 0, 0, Decimal("0.55")) == (
        Decimal("0.55"),
        Decimal("0.00"),
        True,
    )


def test_exact_adjusted_change_quality_and_confidence_formulas() -> None:
    games = history_games(10)
    rows: list[PlayerGameInput] = []
    for game_id in range(1, 11):
        recent = game_id > 5
        rows.append(
            player_row(
                1,
                game_id,
                points=12 if recent else 6,
                field_goals_made=5 if recent else 3,
                field_goals_attempted=8 if recent else 6,
                three_point_made=1,
                three_point_attempted=2,
                free_throws_made=0,
                free_throws_attempted=0,
            )
        )
    player = result(calculate(games, rows), 1)
    scoring = metric(player, "scoring")
    efficiency = metric(player, "scoring_efficiency")

    assert player.recent.points_per_40 == Decimal("24")
    assert player.baseline.points_per_40 == Decimal("12")
    assert player.recent.true_shooting == Decimal("0.75")
    assert player.baseline.true_shooting == Decimal("0.5")
    assert scoring.paired_reliability == Decimal(
        "0.3333333333333333333333333333333333333333"
    )
    assert scoring.improvement_value == Decimal("4")
    assert efficiency.paired_reliability == Decimal(
        "0.4067796610169491525423728813559322033898"
    )
    assert efficiency.improvement_value == Decimal(
        "0.1016949152542372881355932203389830508474"
    )
    expected_confidence = Decimal(
        "0.3443502824858757062146892655367231638418"
    )
    assert player.confidence.value == expected_confidence
    assert player.confidence.level == "medium"


def test_window_selection_is_non_overlapping_and_deterministic() -> None:
    games = history_games(17)
    appearances = tuple(
        Appearance(item, player_row(1, item.game_id), Decimal("20"))
        for item in reversed(games)
    )
    recent, baseline = select_player_windows(appearances)

    assert tuple(item.game.game_id for item in recent) == (13, 14, 15, 16, 17)
    assert tuple(item.game.game_id for item in baseline) == tuple(range(3, 13))
    assert not ({item.game.game_id for item in recent} & {item.game.game_id for item in baseline})

    tied_games = [
        game(game_id, start_time=CUTOFF - timedelta(days=1))
        for game_id in range(1, 9)
    ]
    tied = tuple(
        Appearance(item, player_row(1, item.game_id), Decimal("20"))
        for item in reversed(tied_games)
    )
    tied_recent, tied_baseline = select_player_windows(tied)
    assert tuple(item.game.game_id for item in tied_recent) == (4, 5, 6, 7, 8)
    assert tuple(item.game.game_id for item in tied_baseline) == (1, 2, 3)


@pytest.mark.parametrize(
    ("game_count", "row_change", "expected_status", "expected_reason"),
    [
        (4, {}, "INSUFFICIENT_RECENT", "fewer_than_five_recent_appearances"),
        (7, {}, "INSUFFICIENT_BASELINE", "fewer_than_three_baseline_appearances"),
        (
            8,
            {"recent_minutes": Decimal("14.999")},
            "INSUFFICIENT_RECENT",
            "below_recent_minimum_minutes",
        ),
        (
            8,
            {"baseline_minutes": Decimal("14.999")},
            "INSUFFICIENT_BASELINE",
            "below_baseline_minimum_minutes",
        ),
    ],
)
def test_insufficient_samples_return_null_not_zero(
    game_count, row_change, expected_status, expected_reason
) -> None:
    games = history_games(game_count)
    rows = history_rows((1,), game_count)
    if "recent_minutes" in row_change:
        rows = [
            replace(row, minutes=row_change["recent_minutes"])
            if row.game_id > game_count - 5
            else row
            for row in rows
        ]
    if "baseline_minutes" in row_change:
        rows = [
            replace(row, minutes=row_change["baseline_minutes"])
            if row.game_id <= game_count - 5
            else row
            for row in rows
        ]
    player = result(calculate(games, rows), 1)

    assert player.eligibility_status == expected_status
    assert expected_reason in player.eligibility_reasons
    assert player.score is None
    assert player.unrounded_score is None


@pytest.mark.parametrize("baseline_games", [3, 4])
def test_short_baselines_are_scored_provisionally_and_confidence_capped_low(
    baseline_games: int,
) -> None:
    count = baseline_games + 5
    player = result(calculate(history_games(count), history_rows((1,), count)), 1)

    assert player.eligibility_status == "ELIGIBLE"
    assert player.provisional is True
    assert player.standard_sample is False
    assert player.priority_eligible is False
    assert player.confidence.level == "low"
    assert player.score is not None
    assert "SHORT_BASELINE" in player.warnings


def test_five_game_75_minute_baseline_is_standard_but_thin_baseline_is_not() -> None:
    games = history_games(10)
    standard_rows = [replace(row, minutes=Decimal("15")) for row in history_rows((1,), 10)]
    standard = result(calculate(games, standard_rows), 1)
    thin_rows = [
        replace(row, minutes=Decimal("10")) if row.game_id <= 5 else row
        for row in history_rows((1,), 10)
    ]
    thin = result(calculate(games, thin_rows), 1)

    assert standard.standard_sample is True
    assert standard.provisional is False
    assert standard.priority_eligible is True
    assert thin.eligibility_status == "ELIGIBLE"
    assert thin.standard_sample is False
    assert thin.provisional is True
    assert thin.priority_eligible is False


def test_28_day_and_14_day_freshness_boundaries_are_inclusive_elapsed_time() -> None:
    dates = [31, 30, 29, 28, 10, 5, 2, 0]
    games = [
        game(index, start_time=CUTOFF - timedelta(days=age))
        for index, age in enumerate(dates, start=1)
    ]
    rows = history_rows((1,), 8)
    boundary = result(calculate(games, rows), 1)
    assert boundary.eligibility_status == "ELIGIBLE"

    outside_games = [
        replace(item, start_time=item.start_time - timedelta(microseconds=1))
        if item.game_id == 4
        else item
        for item in games
    ]
    outside = result(calculate(outside_games, rows), 1)
    assert "recent_window_outside_28_days" in outside.eligibility_reasons

    fresh_dates = [40, 35, 30, 28, 25, 20, 16, 14]
    fresh_games = [
        game(index, start_time=CUTOFF - timedelta(days=age))
        for index, age in enumerate(fresh_dates, start=1)
    ]
    fresh = result(calculate(fresh_games, rows), 1)
    assert fresh.eligibility_status == "ELIGIBLE"
    stale_games = [
        replace(item, start_time=item.start_time - timedelta(microseconds=1))
        if item.game_id == 8
        else item
        for item in fresh_games
    ]
    stale = result(calculate(stale_games, rows), 1)
    assert "recent_window_stale" in stale.eligibility_reasons


@pytest.mark.parametrize(
    "game_change",
    [
        {"status": "scheduled"},
        {"away_team_division_i": False},
        {"away_box_complete": False},
        {"away_positive_minutes": False},
        {"quarantined": True},
        {"provenance_verified": False},
    ],
)
def test_nonqualifying_games_are_excluded_before_windows(game_change) -> None:
    games = history_games(16)
    games[-1] = replace(games[-1], **game_change)
    player = result(calculate(games, history_rows((1,), 16)), 1)

    assert player.eligibility_status == "ELIGIBLE"
    assert player.recent.game_ids == (11, 12, 13, 14, 15)


def test_zero_minute_row_is_not_an_appearance_or_fabricated_zero() -> None:
    games = history_games(16)
    rows = history_rows((1,), 16)
    rows[-1] = replace(
        rows[-1],
        minutes=Decimal("0"),
        points=99,
        field_goals_made=None,
        field_goals_attempted=None,
    )
    player = result(calculate(games, rows), 1)

    assert player.recent.game_ids == (11, 12, 13, 14, 15)
    assert player.recent.points == 50
    assert "ZERO_MINUTE_ROWS_IGNORED" in player.warnings


@pytest.mark.parametrize(
    "change",
    [
        {"points": None},
        {"points": -1},
        {"points": 1.5},
        {"minutes": Decimal("NaN")},
        {"field_goals_made": 9},
        {"three_point_made": 4},
        {"free_throws_made": 3},
        {
            "field_goals_made": 8,
            "field_goals_attempted": 8,
            "three_point_made": 0,
            "three_point_attempted": 7,
        },
        {"player_record_valid": False},
        {"identity_verified": False},
    ],
)
def test_invalid_selected_target_excludes_only_that_athlete(change) -> None:
    games = history_games(15)
    rows = history_rows((1, 2), 15)
    rows = [
        replace(row, **change)
        if row.athlete_id == 1 and row.game_id == 15
        else row
        for row in rows
    ]
    snapshot = calculate(games, rows)
    invalid = result(snapshot, 1)
    unrelated = result(snapshot, 2)

    assert invalid.eligibility_status == "EXCLUDED_DATA_QUALITY"
    assert invalid.score is None
    assert "invalid_player_record_in_scoring_window" in invalid.eligibility_reasons
    assert "PARTIAL_PLAYER_COVERAGE" in invalid.warnings
    assert unrelated.score_status == "SCORED"
    assert unrelated.score is not None


@pytest.mark.parametrize(
    "mutation, code",
    [
        ("duplicate", "duplicate_player_target"),
        ("cross_team", "cross_team_canonical_collision"),
        ("wrong_team", "non_participant_team"),
        ("provider_duplicate", "duplicate_provider_game"),
    ],
)
def test_structural_identity_and_target_conflicts_block_snapshot(mutation, code) -> None:
    games = history_games(8)
    rows = history_rows((1,), 8)
    if mutation == "duplicate":
        rows.append(rows[-1])
    elif mutation == "cross_team":
        rows.append(replace(rows[-1], team_id=2))
    elif mutation == "provider_duplicate":
        games[1] = replace(games[1], provider_game_id=games[0].provider_game_id)
    else:
        rows[-1] = replace(rows[-1], team_id=999)

    with pytest.raises(BreakoutDataIntegrityError) as error:
        calculate(games, rows)
    assert error.value.code == code


def test_mixed_seasons_are_rejected_and_never_backfill_a_baseline() -> None:
    games = history_games(7)
    rows = history_rows((1,), 7)
    games.append(game(99, season=2025, start_time=CUTOFF - timedelta(days=50)))
    rows.append(player_row(1, 99, season=2025))

    with pytest.raises(BreakoutDataIntegrityError) as error:
        calculate(games, rows)
    assert error.value.code == "mixed_seasons"


def test_future_rows_are_invisible_to_features_priors_and_fingerprint() -> None:
    games = history_games(15)
    rows = history_rows((1,), 15)
    baseline = calculate(games, rows)
    future_game = game(99, start_time=CUTOFF + timedelta(seconds=1))
    future_row = player_row(
        1,
        99,
        points=1000,
        rebounds=1000,
        assists=1000,
        steals=100,
        blocks=100,
        turnovers=0,
        field_goals_made=100,
        field_goals_attempted=100,
        three_point_made=100,
        three_point_attempted=100,
        free_throws_made=100,
        free_throws_attempted=100,
    )
    with_future = calculate(
        games + [future_game],
        rows
        + [
            future_row,
            future_row,
            replace(future_row, team_id=2),
        ],
    )

    assert with_future == baseline


@pytest.mark.parametrize("future_first", [False, True])
def test_visible_and_future_games_cannot_share_an_internal_id(future_first: bool) -> None:
    games = history_games(15)
    rows = history_rows((1,), 15)
    future_game = game(1, start_time=CUTOFF + timedelta(seconds=1))
    supplied_games = [future_game, *games] if future_first else [*games, future_game]
    supplied_rows = [*rows, player_row(2, 1)]

    with pytest.raises(BreakoutDataIntegrityError) as error:
        calculate(supplied_games, supplied_rows)

    assert error.value.code == "duplicate_game"


@pytest.mark.parametrize(
    "config",
    [
        replace(SMALL_COHORT, opportunity_full_strength=Decimal("0")),
        replace(SMALL_COHORT, minute_stabilization=Decimal("NaN")),
        replace(SMALL_COHORT, recent_min_minutes=Decimal("-1")),
        replace(SMALL_COHORT, display_quantum=Decimal("0")),
        replace(SMALL_COHORT, baseline_max_games=10.0),
        replace(
            SMALL_COHORT,
            medium_confidence=Decimal("0.5"),
            high_confidence=Decimal("0.4"),
        ),
        replace(
            SMALL_COHORT,
            improvement_weight=Decimal("-0.1"),
            quality_weight=Decimal("1.0"),
            opportunity_weight=Decimal("0.1"),
        ),
    ],
)
def test_invalid_configuration_is_rejected_before_calculation(config) -> None:
    with pytest.raises(ValueError):
        NCAABreakoutCalculator(config)


def test_99_players_suppress_scores_and_100_enable_them() -> None:
    games = history_games(15)
    insufficient = NCAABreakoutCalculator().calculate(
        2026, CUTOFF, games, history_rows(range(1, 100), 15)
    )
    complete = NCAABreakoutCalculator().calculate(
        2026, CUTOFF, games, history_rows(range(1, 101), 15)
    )

    assert insufficient.metadata.snapshot_status == "INSUFFICIENT_POPULATION"
    assert insufficient.metadata.eligible_athletes == 99
    assert all(player.score is None for player in insufficient.players)
    assert all(player.rank is None for player in insufficient.players)
    assert complete.metadata.snapshot_status == "COMPLETE"
    assert complete.metadata.scored_athletes == 100
    assert all(player.score == Decimal("50.0") for player in complete.players)


def _behavior_cohort(kind: str):
    games = history_games(15)
    rows = history_rows(range(1, 101), 15)
    changed: list[PlayerGameInput] = []
    for row in rows:
        if row.athlete_id != 100:
            changed.append(row)
            continue
        is_recent = row.game_id > 10
        if kind == "stable_high":
            changed.append(
                replace(
                    row,
                    points=18,
                    rebounds=8,
                    assists=6,
                    steals=2,
                    blocks=2,
                    turnovers=1,
                    field_goals_made=7,
                    field_goals_attempted=12,
                    three_point_made=2,
                    three_point_attempted=5,
                    free_throws_made=2,
                    free_throws_attempted=2,
                )
            )
        elif kind == "improving" and is_recent:
            changed.append(
                replace(
                    row,
                    points=18,
                    rebounds=8,
                    assists=6,
                    steals=2,
                    blocks=2,
                    turnovers=1,
                    field_goals_made=7,
                    field_goals_attempted=12,
                    three_point_made=2,
                    three_point_attempted=5,
                    free_throws_made=2,
                    free_throws_attempted=2,
                )
            )
        elif kind == "minutes_only":
            factor_two = is_recent
            changed.append(
                replace(
                    row,
                    minutes=Decimal("20") if factor_two else Decimal("10"),
                    points=10 if factor_two else 5,
                    rebounds=4 if factor_two else 2,
                    assists=4 if factor_two else 2,
                    steals=2 if factor_two else 1,
                    blocks=2 if factor_two else 1,
                    turnovers=2 if factor_two else 1,
                    field_goals_made=4 if factor_two else 2,
                    field_goals_attempted=8 if factor_two else 4,
                    three_point_made=1,
                    three_point_attempted=2 if factor_two else 1,
                    free_throws_made=1,
                    free_throws_attempted=2 if factor_two else 1,
                )
            )
        elif kind == "inefficient" and is_recent:
            changed.append(
                replace(
                    row,
                    points=18,
                    rebounds=8,
                    assists=6,
                    field_goals_made=8,
                    field_goals_attempted=25,
                    three_point_made=2,
                    three_point_attempted=8,
                    free_throws_made=0,
                    free_throws_attempted=0,
                )
            )
        elif kind == "non_scoring" and is_recent:
            changed.append(
                replace(
                    row,
                    rebounds=8,
                    assists=6,
                    steals=2,
                    blocks=2,
                    turnovers=1,
                )
            )
        elif kind == "spike" and row.game_id == 15:
            changed.append(
                replace(
                    row,
                    points=50,
                    rebounds=20,
                    assists=15,
                    steals=5,
                    blocks=5,
                    turnovers=0,
                    field_goals_made=20,
                    field_goals_attempted=30,
                    three_point_made=5,
                    three_point_attempted=10,
                    free_throws_made=5,
                    free_throws_attempted=10,
                )
            )
        else:
            changed.append(row)
    return NCAABreakoutCalculator().calculate(2026, CUTOFF, games, changed)


def test_stable_high_performer_has_quality_but_not_breakout_improvement() -> None:
    player = result(_behavior_cohort("stable_high"), 100)

    assert player.improvement == Decimal("50.000")
    assert player.current_quality == Decimal("99.500")
    assert player.score == Decimal("99.5")
    assert player.tier == "MONITOR"
    assert player.opportunity == Decimal("50.0")


def test_sustained_multi_category_improvement_reaches_priority() -> None:
    player = result(_behavior_cohort("improving"), 100)

    assert player.improvement == Decimal("99.500")
    assert player.current_quality == Decimal("99.500")
    assert player.persistence.positive_count == 5
    assert player.persistence.minimum_improvement > Decimal("50")
    assert player.tier == "PRIORITY_REVIEW"
    assert player.rank == 1
    assert player.primary_reason == "SCORING_RATE_INCREASED"


def test_more_minutes_without_rate_improvement_gets_no_opportunity_credit() -> None:
    player = result(_behavior_cohort("minutes_only"), 100)

    assert player.recent.points == 50
    assert player.baseline.points == 50
    assert player.recent.points_per_40 == player.baseline.points_per_40
    assert player.improvement == Decimal("50.000")
    assert player.raw_opportunity == Decimal("99.500")
    assert player.opportunity_gate == Decimal("0")
    assert player.opportunity == Decimal("50.000")
    assert player.tier == "MONITOR"


def test_inefficient_scoring_volume_guard_blocks_priority_only() -> None:
    player = result(_behavior_cohort("inefficient"), 100)

    assert player.improvement >= Decimal("60")
    assert player.efficiency_guard_failed is True
    assert "INEFFICIENT_SCORING_VOLUME" in player.warnings
    assert player.tier == "WATCH"
    efficiency = metric(player, "scoring_efficiency")
    assert efficiency.recent_value < efficiency.baseline_value
    assert efficiency.quality_percentile < Decimal("0.25")


def test_efficiency_guard_uses_defined_full_improvement_contributions() -> None:
    metrics = tuple(
        MetricEvidence(
            code=code,
            label=code,
            direction="higher",
            unit="per_40",
            weight=weight,
            baseline_value=(Decimal("0.5") if code == "scoring_efficiency" else Decimal("1")),
            recent_value=(Decimal("0.4") if code == "scoring_efficiency" else Decimal("2")),
            directional_delta=delta,
            paired_reliability=Decimal("0.5"),
            improvement_value=delta * Decimal("0.5"),
            improvement_percentile=percentile,
            improvement_contribution=Decimal("100") * weight * percentile,
            stabilized_recent=(
                Decimal("0.4") if code == "scoring_efficiency" else Decimal("2")
            ),
            quality_percentile=(
                Decimal("0.2") if code == "scoring_efficiency" else Decimal("0.5")
            ),
            quality_contribution=Decimal("50") * weight,
        )
        for code, weight, percentile, delta in (
            ("scoring", Decimal("0.30"), Decimal("0.55"), Decimal("1")),
            ("playmaking", Decimal("0.15"), Decimal("0.99"), Decimal("1")),
            ("rebounding", Decimal("0.15"), Decimal("0.50"), Decimal("0")),
            ("disruption", Decimal("0.10"), Decimal("0.50"), Decimal("0")),
            ("rim_protection", Decimal("0.10"), Decimal("0.50"), Decimal("0")),
            ("ball_security", Decimal("0.05"), Decimal("0.50"), Decimal("0")),
            (
                "scoring_efficiency",
                Decimal("0.15"),
                Decimal("0.20"),
                Decimal("-0.1"),
            ),
        )
    )

    assert metrics[0].improvement_contribution > metrics[1].improvement_contribution
    assert _efficiency_guard(metrics) is True


def test_non_scoring_breakout_is_not_blocked_by_scoring_efficiency_guard() -> None:
    player = result(_behavior_cohort("non_scoring"), 100)

    assert player.improvement > Decimal("60")
    assert player.efficiency_guard_failed is False
    assert player.primary_reason == "PLAYMAKING_INCREASED"
    assert player.tier == "PRIORITY_REVIEW"


def test_one_game_spike_is_detected_by_frozen_leave_one_out_references() -> None:
    player = result(_behavior_cohort("spike"), 100)

    omitted_spike = next(
        item for item in player.persistence.values if item.omitted_game_id == 15
    )
    assert omitted_spike.improvement == Decimal("49.500")
    assert player.persistence.positive_count == 4
    assert player.persistence.outlier_sensitive is True
    assert player.persistence.maximum_drop == player.improvement - Decimal("49.500")
    assert "OUTLIER_SENSITIVE" in player.warnings
    assert player.tier != "PRIORITY_REVIEW"


def test_zero_attempt_windows_use_prior_with_zero_efficiency_reliability() -> None:
    games = history_games(15)
    rows = history_rows((1, 2), 15)
    rows = [
        replace(
            row,
            points=0,
            field_goals_made=0,
            field_goals_attempted=0,
            three_point_made=0,
            three_point_attempted=0,
            free_throws_made=0,
            free_throws_attempted=0,
        )
        if row.athlete_id == 1
        else row
        for row in rows
    ]
    snapshot = calculate(games, rows)
    player = result(snapshot, 1)
    efficiency = metric(player, "scoring_efficiency")

    assert player.recent.true_shooting_used_prior is True
    assert player.baseline.true_shooting_used_prior is True
    assert player.recent.true_shooting == snapshot.population_priors.true_shooting
    assert efficiency.paired_reliability == 0
    assert efficiency.improvement_value == 0


def test_near_zero_baseline_is_finite_and_turnover_direction_is_correct() -> None:
    games = history_games(15)
    rows = history_rows((1, 2, 3), 15)
    changed: list[PlayerGameInput] = []
    for row in rows:
        if row.athlete_id == 1 and row.game_id <= 10:
            changed.append(
                replace(
                    row,
                    points=0,
                    field_goals_made=0,
                    field_goals_attempted=1,
                    three_point_made=0,
                    three_point_attempted=0,
                    free_throws_made=0,
                    free_throws_attempted=0,
                )
            )
        elif row.athlete_id == 2 and row.game_id > 10:
            changed.append(replace(row, turnovers=1))
        elif row.athlete_id == 3 and row.game_id > 10:
            changed.append(replace(row, turnovers=3))
        else:
            changed.append(row)
    snapshot = calculate(
        games, changed, BreakoutConfig(minimum_reference_population=3)
    )
    near_zero = result(snapshot, 1)
    decrease = metric(result(snapshot, 2), "ball_security")
    increase = metric(result(snapshot, 3), "ball_security")

    assert near_zero.score is not None and near_zero.score.is_finite()
    assert Decimal("0") < near_zero.unrounded_score < Decimal("100")
    assert decrease.directional_delta > 0
    assert decrease.improvement_value > 0
    assert increase.directional_delta < 0
    assert increase.improvement_value < 0


def test_ordering_is_reproducible_and_score_rounding_never_drives_rank() -> None:
    games = history_games(15)
    rows = history_rows(range(1, 6), 15)
    config = BreakoutConfig(minimum_reference_population=5)
    first = calculate(games, rows, config)
    reversed_input = calculate(list(reversed(games)), list(reversed(rows)), config)

    assert reversed_input == first
    assert [player.athlete_id for player in first.players] == [1, 2, 3, 4, 5]
    for player in first.players:
        assert player.score == player.unrounded_score.quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        assert Decimal("0") < player.unrounded_score < Decimal("100")


def test_team_change_across_games_is_valid_and_warned() -> None:
    games = history_games(15)
    games = [
        replace(item, home_team_id=3) if item.game_id > 10 else item
        for item in games
    ]
    rows = [
        replace(row, team_id=3) if row.game_id > 10 else row
        for row in history_rows((1,), 15)
    ]
    player = result(calculate(games, rows), 1)

    assert player.eligibility_status == "ELIGIBLE"
    assert player.recent.team_ids == (3,)
    assert player.baseline.team_ids == (1,)
    assert "TEAM_CHANGED_DURING_SAMPLE" in player.warnings


def test_independent_canonical_ids_remain_distinct_without_name_matching() -> None:
    snapshot = calculate(history_games(15), history_rows((3355, 5589), 15))

    assert {player.athlete_id for player in snapshot.players} == {3355, 5589}
    assert snapshot.metadata.eligible_athletes == 2


def test_empty_or_one_sided_game_is_represented_without_fabricated_player_rows() -> None:
    games = history_games(15)
    games.append(
        game(
            99,
            start_time=CUTOFF,
            home_box_complete=True,
            away_box_complete=False,
            home_positive_minutes=True,
            away_positive_minutes=False,
        )
    )
    snapshot = calculate(games, history_rows((1,), 15))

    assert ("coverage_excluded_game", 1) in snapshot.metadata.game_exclusion_counts
    assert snapshot.metadata.source_games == 16
    assert result(snapshot, 1).recent.game_ids == (11, 12, 13, 14, 15)


def test_tier_boundaries_are_exact_and_leave_one_out_is_strictly_above_50() -> None:
    assert classify_tier(
        Decimal("90"),
        Decimal("60"),
        Decimal("50"),
        True,
        "medium",
        [Decimal("50.0001")] * 5,
        False,
    ) == "PRIORITY_REVIEW"
    assert classify_tier(
        Decimal("90"),
        Decimal("60"),
        Decimal("50"),
        True,
        "medium",
        [Decimal("50"), *([Decimal("51")] * 4)],
        False,
    ) == "WATCH"
    assert classify_tier(
        Decimal("75"),
        Decimal("55"),
        Decimal("45"),
        False,
        "low",
        [Decimal("51")] * 4 + [Decimal("49")],
        False,
    ) == "WATCH"
    assert classify_tier(
        Decimal("74.999"),
        Decimal("99"),
        Decimal("99"),
        True,
        "high",
        [Decimal("99")] * 5,
        False,
    ) == "MONITOR"


def test_explanations_are_deterministic_metric_only_and_bounded() -> None:
    first = result(_behavior_cohort("improving"), 100)
    second = result(_behavior_cohort("improving"), 100)

    assert first.explanations == second.explanations
    assert first.primary_reason == first.explanations[0].code
    assert first.explanations[0].importance == "primary"
    assert len(first.explanations) <= 3
    assert sum(item.importance == "supporting" for item in first.explanations) <= 2
    assert first.explanations[0].metric != "opportunity"
    assert first.explanations[0].contribution == metric(
        first, "scoring"
    ).improvement_contribution
    assert first.score is not None
    assert METHODOLOGY_VERSION == "athena-breakout-v0.1.0"
