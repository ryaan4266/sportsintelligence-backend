from decimal import Decimal

import pytest

from app.services.ncaa_normalization import (
    NCAADataValidationError,
    normalize_ap_rankings,
    normalize_player_season_stats,
    normalize_rosters,
)


def test_normalization_preserves_null_blank_and_zero_distinctions() -> None:
    roster = normalize_rosters(
        [
            {
                "season": 2027,
                "teamId": 10,
                "teamSourceId": "100",
                "players": [
                    {
                        "id": 20,
                        "sourceId": "200",
                        "name": "Null Position",
                        "position": "   ",
                    }
                ],
            }
        ],
        2027,
    )
    stats = normalize_player_season_stats(
        [
            {
                "season": 2027,
                "teamId": 10,
                "athleteId": 20,
                "athleteSourceId": "200",
                "name": "Null Position",
                "position": None,
                "games": 0,
                "minutes": None,
                "points": 0,
                "rebounds": None,
                "assists": None,
                "steals": 0,
                "blocks": None,
                "turnovers": 0,
                "fieldGoals": {"made": 0, "attempted": 0, "pct": None},
                "twoPointFieldGoals": None,
                "threePointFieldGoals": None,
                "freeThrows": None,
            }
        ],
        2027,
    )

    assert roster[0].players[0].raw_position is None
    assert stats[0].games == 0
    assert stats[0].minutes is None
    assert stats[0].points == 0
    assert stats[0].rebounds is None
    assert stats[0].field_goals_made == 0
    assert stats[0].field_goal_percentage is None


@pytest.mark.parametrize(
    "provider_poll_type",
    ["AP", "AP Top 25", "  ap  ", "\tAp   ToP 25\n"],
)
def test_normalization_accepts_verified_ap_poll_types(
    provider_poll_type: str,
) -> None:
    entries = normalize_ap_rankings(
        [
            {
                "season": 2027,
                "seasonType": "regular",
                "week": 1,
                "pollType": provider_poll_type,
                "pollDate": None,
                "teamId": 10,
                "ranking": None,
                "points": 3,
                "firstPlaceVotes": 0,
            }
        ],
        2027,
    )

    assert entries[0].poll_type == "ap"
    assert entries[0].ranking is None
    assert entries[0].points == 3
    assert entries[0].first_place_votes == 0


@pytest.mark.parametrize(
    "unsupported_poll_type",
    ["Coaches", "USA Today", "AP Top 20", "Associated Press"],
)
def test_normalization_rejects_non_ap_poll_types(
    unsupported_poll_type: str,
) -> None:
    with pytest.raises(NCAADataValidationError, match="unexpected poll type"):
        normalize_ap_rankings(
            [
                {
                    "season": 2027,
                    "seasonType": "regular",
                    "week": 1,
                    "pollType": unsupported_poll_type,
                    "teamId": 10,
                    "ranking": 1,
                }
            ],
            2027,
        )


def test_normalization_rejects_wrong_season_and_invalid_numeric_value() -> None:
    with pytest.raises(NCAADataValidationError, match="does not match"):
        normalize_rosters(
            [{"season": 2026, "teamId": 10, "players": []}], 2027
        )

    with pytest.raises(NCAADataValidationError, match="minutes"):
        normalize_player_season_stats(
            [
                {
                    "season": 2027,
                    "teamId": 10,
                    "athleteId": 20,
                    "name": "Invalid",
                    "minutes": "not-a-number",
                }
            ],
            2027,
        )


def test_decimal_values_are_not_converted_to_binary_floats() -> None:
    stats = normalize_player_season_stats(
        [
            {
                "season": 2027,
                "teamId": 10,
                "athleteId": 20,
                "name": "Precise",
                "minutes": 12.25,
            }
        ],
        2027,
    )
    assert stats[0].minutes == Decimal("12.25")

