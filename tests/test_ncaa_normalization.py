from decimal import Decimal

import pytest

from app.services.ncaa_normalization import (
    NCAADataValidationError,
    normalize_ap_rankings,
    normalize_games,
    normalize_player_game_stats,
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


def test_game_normalization_preserves_status_scores_and_nullable_fields() -> None:
    game = normalize_games(
        [
            {
                "id": 500,
                "sourceId": "source-500",
                "season": 2027,
                "seasonType": "regular",
                "startDate": "2026-11-20T01:00:00Z",
                "status": "final",
                "neutralSite": False,
                "conferenceGame": None,
                "homeTeamId": 10,
                "homeTeam": "Alpha",
                "homePoints": 80.0,
                "awayTeamId": 11,
                "awayTeam": "Beta",
                "awayPoints": None,
            }
        ],
        2027,
    )[0]

    assert game.provider_id == "500"
    assert game.provider_source_id == "source-500"
    assert game.status == "final"
    assert game.home_score == 80
    assert game.away_score is None
    assert game.conference_game is None


def test_player_game_normalization_preserves_nulls_and_integral_counts() -> None:
    box = normalize_player_game_stats(
        [
            {
                "gameId": 500,
                "season": 2027,
                "seasonType": "regular",
                "startDate": "2026-11-20T01:00:00Z",
                "teamId": 10,
                "team": "Alpha",
                "opponentId": 11,
                "opponent": "Beta",
                "isHome": True,
                "players": [
                    {
                        "athleteId": 100,
                        "athleteSourceId": "player-100",
                        "name": "Null Shooter",
                        "position": "",
                        "starter": None,
                        "ejected": False,
                        "minutes": 12.25,
                        "points": 0.0,
                        "rebounds": None,
                        "assists": None,
                        "steals": 0,
                        "blocks": None,
                        "turnovers": 0,
                        "fouls": None,
                        "fieldGoals": {
                            "made": 0.0,
                            "attempted": 0.0,
                            "pct": None,
                        },
                        "twoPointFieldGoals": None,
                        "threePointFieldGoals": None,
                        "freeThrows": None,
                    }
                ],
            }
        ],
        2027,
    )[0]
    player = box.players[0]

    assert player.minutes == Decimal("12.25")
    assert player.points == 0
    assert player.rebounds is None
    assert player.field_goals_made == 0
    assert player.raw_position is None
    assert player.starter is None


@pytest.mark.parametrize("field,value", [("points", 1.5), ("assists", "2.25")])
def test_player_game_normalization_rejects_nonintegral_counts(
    field: str, value: object
) -> None:
    player = {
        "athleteId": 100,
        "name": "Invalid Count",
        "position": None,
        field: value,
    }
    with pytest.raises(NCAADataValidationError, match="nonintegral"):
        normalize_player_game_stats(
            [
                {
                    "gameId": 500,
                    "season": 2027,
                    "seasonType": "regular",
                    "startDate": "2026-11-20T01:00:00Z",
                    "teamId": 10,
                    "team": "Alpha",
                    "opponentId": 11,
                    "opponent": "Beta",
                    "isHome": True,
                    "players": [player],
                }
            ],
            2027,
        )


@pytest.mark.parametrize(
    ("container", "field"),
    [("game", "id"), ("box", "gameId"), ("player", "athleteId")],
)
def test_game_level_normalization_rejects_nonintegral_identifiers(
    container: str, field: str
) -> None:
    game = {
        "id": 500,
        "season": 2027,
        "seasonType": "regular",
        "startDate": "2026-11-20T01:00:00Z",
        "status": "final",
        "homeTeamId": 10,
        "homeTeam": "Alpha",
        "awayTeamId": 11,
        "awayTeam": "Beta",
    }
    box = {
        "gameId": 500,
        "season": 2027,
        "seasonType": "regular",
        "startDate": "2026-11-20T01:00:00Z",
        "teamId": 10,
        "team": "Alpha",
        "opponentId": 11,
        "opponent": "Beta",
        "isHome": True,
        "players": [{"athleteId": 100, "name": "Invalid ID"}],
    }
    target = game if container == "game" else box
    if container == "player":
        target = box["players"][0]
    target[field] = 1.5

    with pytest.raises(NCAADataValidationError, match="nonintegral"):
        if container == "game":
            normalize_games([game], 2027)
        else:
            normalize_player_game_stats([box], 2027)

