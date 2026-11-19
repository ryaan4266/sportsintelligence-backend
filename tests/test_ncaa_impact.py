from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services.ncaa_impact import (
    APPollInput,
    AP_VISIBILITY_DISCLAIMER,
    METHODOLOGY_VERSION,
    NCAAImpactCalculator,
    PlayerStatInput,
)


def stat_row(
    athlete_id: int,
    *,
    season: int = 2026,
    team_id: int | None = None,
    conference_id: int = 1,
    position: str | None = "G",
    games: int | None = 20,
    minutes: Decimal | None = Decimal("400"),
    points: int | None = 200,
    rebounds: int | None = 80,
    assists: int | None = 60,
    steals: int | None = 20,
    blocks: int | None = 8,
    turnovers: int | None = 35,
    field_goals_attempted: int | None = 160,
    free_throws_attempted: int | None = 60,
) -> PlayerStatInput:
    resolved_team_id = team_id if team_id is not None else athlete_id
    return PlayerStatInput(
        season=season,
        athlete_id=athlete_id,
        display_name=f"Player {athlete_id}",
        team_id=resolved_team_id,
        team_name=f"Team {resolved_team_id}",
        conference_id=conference_id,
        conference_name=f"Conference {conference_id}",
        raw_position=position,
        games=games,
        minutes=minutes,
        points=points,
        rebounds=rebounds,
        assists=assists,
        steals=steals,
        blocks=blocks,
        turnovers=turnovers,
        field_goals_attempted=field_goals_attempted,
        free_throws_attempted=free_throws_attempted,
        observed_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
    )


def varied_population(season: int = 2026, size: int = 12) -> list[PlayerStatInput]:
    return [
        stat_row(
            athlete_id,
            season=season,
            points=120 + athlete_id * 18,
            rebounds=45 + athlete_id * 9,
            assists=30 + athlete_id * 7,
            steals=8 + athlete_id * 2,
            blocks=2 + athlete_id * 2,
            turnovers=50 - athlete_id,
            field_goals_attempted=120 + athlete_id * 8,
            free_throws_attempted=30 + athlete_id * 3,
            position=("G", "F", "C")[athlete_id % 3],
        )
        for athlete_id in range(1, size + 1)
    ]


def player(snapshot, athlete_id: int):
    return next(item for item in snapshot.players if item.athlete_id == athlete_id)


def test_aggregate_weighted_baselines_and_true_shooting_prior() -> None:
    rows = [
        stat_row(
            1,
            games=2,
            minutes=Decimal("100"),
            points=100,
            field_goals_attempted=80,
            free_throws_attempted=0,
        ),
        stat_row(
            2,
            games=2,
            minutes=Decimal("900"),
            points=0,
            field_goals_attempted=20,
            free_throws_attempted=0,
        ),
    ]

    snapshot = NCAAImpactCalculator().calculate(2026, rows)

    assert snapshot.rate_baselines["scoring_rate"] == Decimal("4")
    assert snapshot.true_shooting_prior == Decimal("0.5")


def test_zero_minutes_and_low_samples_are_unranked() -> None:
    rows = varied_population()
    rows.extend(
        [
            stat_row(90, games=20, minutes=Decimal("0")),
            stat_row(91, games=9, minutes=Decimal("199")),
        ]
    )

    snapshot = NCAAImpactCalculator().calculate(2026, rows)

    zero = player(snapshot, 90)
    low = player(snapshot, 91)
    assert zero.impact_score is None
    assert "zero_minutes" in zero.eligibility_reasons
    assert low.impact_score is None
    assert set(low.eligibility_reasons) == {
        "below_minimum_games",
        "below_minimum_minutes",
    }


def test_current_season_uses_provisional_eligibility() -> None:
    rows = varied_population(season=2027)
    rows.append(
        stat_row(
            90,
            season=2027,
            games=3,
            minutes=Decimal("60"),
        )
    )

    snapshot = NCAAImpactCalculator().calculate(2027, rows)
    result = player(snapshot, 90)

    assert result.eligible is True
    assert result.provisional is True
    assert result.impact_score is not None
    assert snapshot.eligibility_profile.minimum_games == 3
    assert snapshot.eligibility_profile.minimum_minutes == Decimal("60")


def test_missing_position_uses_global_percentiles_without_inference() -> None:
    rows = varied_population()
    rows.append(stat_row(90, position=None))

    result = player(NCAAImpactCalculator().calculate(2026, rows), 90)

    assert result.position_group == "Unknown"
    assert result.position_handling == "missing_or_unsupported_provider_position"
    assert all(
        component.position_percentile is None
        for component in result.components.values()
    )
    assert result.impact_score is not None


def test_no_shot_attempts_use_neutral_prior_and_preserve_observed_unavailable() -> None:
    rows = varied_population()
    rows.append(
        stat_row(
            90,
            points=0,
            field_goals_attempted=0,
            free_throws_attempted=0,
        )
    )

    snapshot = NCAAImpactCalculator().calculate(2026, rows)
    result = player(snapshot, 90)
    efficiency = result.components["scoring_efficiency"]

    assert result.eligible is True
    assert efficiency.observed is None
    assert efficiency.stabilized == snapshot.true_shooting_prior
    assert efficiency.reliability == Decimal("0")


def test_null_is_not_treated_as_zero_and_real_zero_ts_is_preserved() -> None:
    rows = varied_population()
    rows.extend(
        [
            stat_row(90, points=None),
            stat_row(
                91,
                points=0,
                field_goals_attempted=10,
                free_throws_attempted=0,
            ),
        ]
    )

    snapshot = NCAAImpactCalculator().calculate(2026, rows)
    missing = player(snapshot, 90)
    zero = player(snapshot, 91)

    assert missing.impact_score is None
    assert "missing_points" in missing.eligibility_reasons
    assert zero.eligible is True
    assert zero.components["scoring_efficiency"].observed == Decimal("0")
    assert zero.components["scoring_efficiency"].stabilized < snapshot.true_shooting_prior


def test_missing_shooting_attempts_remain_missing() -> None:
    rows = varied_population()
    rows.append(stat_row(90, field_goals_attempted=None))

    result = player(NCAAImpactCalculator().calculate(2026, rows), 90)

    assert result.eligible is False
    assert result.impact_score is None
    assert "missing_field_goals_attempted" in result.eligibility_reasons
    assert result.components["scoring_efficiency"].observed is None
    assert result.components["scoring_efficiency"].stabilized is None


def test_transfer_rows_form_one_player_season_and_use_all_team_evidence() -> None:
    rows = varied_population()
    rows.extend(
        [
            stat_row(
                90,
                team_id=90,
                conference_id=1,
                games=10,
                minutes=Decimal("200"),
                points=100,
                rebounds=40,
                assists=30,
                steals=10,
                blocks=4,
                turnovers=18,
                field_goals_attempted=80,
                free_throws_attempted=30,
            ),
            stat_row(
                90,
                team_id=91,
                conference_id=2,
                games=10,
                minutes=Decimal("200"),
                points=120,
                rebounds=45,
                assists=35,
                steals=11,
                blocks=5,
                turnovers=17,
                field_goals_attempted=85,
                free_throws_attempted=35,
            ),
        ]
    )

    snapshot = NCAAImpactCalculator().calculate(
        2026,
        rows,
        [APPollInput(team_id=91, ranking=20)],
    )
    result = player(snapshot, 90)

    assert result.team_ids == (90, 91)
    assert result.conference_ids == (1, 2)
    assert result.games == 20
    assert result.minutes == Decimal("400")
    assert result.components["scoring_rate"].observed == Decimal("22")
    assert result.hidden_gem is not None
    assert result.hidden_gem.ap_program_status == "top_25_program"
    assert "program_appeared_in_ap_top_25" in result.hidden_gem.reasons


def test_seasons_are_independent_and_mixed_input_is_rejected() -> None:
    calculator = NCAAImpactCalculator()
    completed = calculator.calculate(2026, varied_population(2026))
    current = calculator.calculate(2027, varied_population(2027))

    assert completed.metadata.snapshot_id != current.metadata.snapshot_id
    assert completed.players[0].provisional is False
    assert current.players[0].provisional is True
    with pytest.raises(ValueError, match="multiple seasons"):
        calculator.calculate(
            2026,
            [stat_row(1, season=2026), stat_row(2, season=2027)],
        )


def test_ranking_is_deterministic_with_stable_tie_breaking() -> None:
    rows = [stat_row(2), stat_row(1), *varied_population()[2:]]
    calculator = NCAAImpactCalculator()

    first = calculator.calculate(2026, rows)
    second = calculator.calculate(2026, list(reversed(rows)))

    assert first.metadata.input_fingerprint == second.metadata.input_fingerprint
    assert [item.athlete_id for item in first.players] == [
        item.athlete_id for item in second.players
    ]
    assert player(first, 1).impact_score == player(first, 2).impact_score
    assert player(first, 1).rank < player(first, 2).rank


def test_component_weights_and_contributions_equal_impact_score() -> None:
    snapshot = NCAAImpactCalculator().calculate(2026, varied_population())
    result = snapshot.players[0]

    assert sum(
        (component.weight for component in result.components.values()), Decimal("0")
    ) == Decimal("1.00")
    assert Decimal("100") * sum(
        (
            component.contribution
            for component in result.components.values()
            if component.contribution is not None
        ),
        Decimal("0"),
    ) == result.impact_score
    assert result.components["scoring_rate"].weight == Decimal("0.30")
    assert result.components["scoring_efficiency"].weight == Decimal("0.15")


def test_ap_evidence_is_team_level_and_null_rank_does_not_mean_top_25() -> None:
    rows = varied_population()
    calculator = NCAAImpactCalculator()
    without_ap = calculator.calculate(2026, rows)
    top_player = without_ap.players[0]
    with_null_entry = calculator.calculate(
        2026,
        rows,
        [APPollInput(team_id=top_player.team_ids[0], ranking=None)],
    )
    null_assessment = player(with_null_entry, top_player.athlete_id).hidden_gem
    assert null_assessment is not None
    assert null_assessment.ap_program_status == "ap_entry_without_top_25"
    assert null_assessment.disclaimer == AP_VISIBILITY_DISCLAIMER
    assert "program_appeared_in_ap_top_25" not in null_assessment.reasons

    with_top_25 = calculator.calculate(
        2026,
        rows,
        [APPollInput(team_id=top_player.team_ids[0], ranking=25)],
    )
    ranked_assessment = player(with_top_25, top_player.athlete_id).hidden_gem
    assert ranked_assessment is not None
    assert ranked_assessment.qualifies is False
    assert ranked_assessment.ap_program_status == "top_25_program"


def test_snapshot_metadata_is_versioned_and_tracks_cutoff() -> None:
    rows = varied_population()
    cutoff = datetime(2027, 1, 15, tzinfo=timezone.utc)
    rows[0] = replace(rows[0], observed_at=cutoff)

    snapshot = NCAAImpactCalculator().calculate(2026, rows)

    assert snapshot.metadata.methodology_version == METHODOLOGY_VERSION
    assert snapshot.metadata.data_cutoff == cutoff
    assert snapshot.metadata.source_stat_rows == len(rows)
    assert snapshot.metadata.aggregated_athletes == len(rows)
    assert "Eligible athlete-season aggregates" in snapshot.metadata.percentile_population
