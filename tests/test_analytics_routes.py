from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Game, Player, PlayerGameStat, Team


def test_team_analytics_returns_calculated_record(client: TestClient) -> None:
    team_id = _team_id(client, "BKC")

    response = client.get(f"/analytics/teams/{team_id}")

    assert response.status_code == 200
    assert response.json() == {
        "team_id": team_id,
        "games_played": 1,
        "total_wins": 1,
        "total_losses": 0,
        "win_percentage": 1.0,
        "average_points_scored": 112.0,
        "average_points_allowed": 108.0,
        "average_point_differential": 4.0,
        "availability": "available",
        "availability_reason": None,
    }


def test_team_analytics_handles_team_with_no_games(
    client: TestClient,
    db_session: Session,
) -> None:
    team = Team(
        name="Pulse",
        city="Portland",
        abbreviation="PTP",
        conference="Western",
        division="Northwest",
    )
    db_session.add(team)
    db_session.commit()

    response = client.get(f"/analytics/teams/{team.id}")

    assert response.status_code == 200
    assert response.json()["games_played"] == 0
    assert response.json()["total_wins"] == 0
    assert response.json()["total_losses"] == 0
    assert response.json()["win_percentage"] == 0.0
    assert response.json()["average_points_scored"] == 0.0
    assert response.json()["average_points_allowed"] == 0.0
    assert response.json()["average_point_differential"] == 0.0
    assert response.json()["availability"] == "unavailable"
    assert "No completed games" in response.json()["availability_reason"]


def test_team_analytics_excludes_in_progress_provider_scores(
    client: TestClient,
    db_session: Session,
) -> None:
    home_team_id = _team_id(client, "BKC")
    away_team_id = _team_id(client, "DNS")
    db_session.add(
        Game(
            home_team_id=home_team_id,
            away_team_id=away_team_id,
            home_score=52,
            away_score=49,
            game_date=datetime(2026, 3, 3, 0, 30, tzinfo=timezone.utc),
            status="in_progress",
        )
    )
    db_session.commit()

    response = client.get(f"/analytics/teams/{home_team_id}")

    assert response.status_code == 200
    assert response.json()["games_played"] == 1


def test_player_analytics_handles_fewer_than_five_games(client: TestClient) -> None:
    player_id = _player_id(client, "Carter")

    response = client.get(f"/analytics/players/{player_id}")

    assert response.status_code == 200
    assert response.json() == {
        "player_id": player_id,
        "games_played": 1,
        "points_per_game": 24.0,
        "rebounds_per_game": 5.0,
        "assists_per_game": 9.0,
        "steals_per_game": 2.0,
        "turnovers_per_game": 3.0,
        "recent_five_points_per_game": 24.0,
        "availability": "available",
        "availability_reason": None,
    }


def test_player_analytics_uses_five_most_recent_games(
    client: TestClient,
    db_session: Session,
) -> None:
    player_id = _player_id(client, "Carter")
    home_team_id = _team_id(client, "BKC")
    away_team_id = _team_id(client, "DNS")

    for index, points in enumerate([10, 20, 30, 40, 50], start=1):
        game = Game(
            home_team_id=home_team_id,
            away_team_id=away_team_id,
            home_score=100 + index,
            away_score=90,
            game_date=datetime(2026, 1, 12 + index, 0, 30, tzinfo=timezone.utc),
            status="completed",
        )
        db_session.add(game)
        db_session.flush()
        db_session.add(
            PlayerGameStat(
                player_id=player_id,
                game_id=game.id,
                points=points,
                rebounds=4,
                assists=3,
                steals=1,
                blocks=0,
                turnovers=2,
                minutes=Decimal("28.00"),
            )
        )
    db_session.commit()

    response = client.get(f"/analytics/players/{player_id}")

    assert response.status_code == 200
    assert response.json()["games_played"] == 6
    assert response.json()["points_per_game"] == 29.0
    assert response.json()["recent_five_points_per_game"] == 30.0


def test_game_analytics_returns_leaders_and_team_comparison(
    client: TestClient,
    db_session: Session,
) -> None:
    game_id = client.get("/games").json()[0]["id"]
    away_player_id = _player_id(client, "Rivera")

    db_session.add(
        PlayerGameStat(
            player_id=away_player_id,
            game_id=game_id,
            points=30,
            rebounds=7,
            assists=4,
            steals=1,
            blocks=0,
            turnovers=2,
            minutes=Decimal("31.25"),
        )
    )
    db_session.commit()

    response = client.get(f"/analytics/games/{game_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["top_scorer"] == {
        "player_id": away_player_id,
        "player_name": "Mateo Rivera",
        "team_id": _team_id(client, "DNS"),
        "category": "points",
        "value": 30,
    }
    assert payload["biggest_individual_statistical_advantage"] == {
        "category": "points",
        "leading_player": {
            "player_id": away_player_id,
            "player_name": "Mateo Rivera",
            "team_id": _team_id(client, "DNS"),
        },
        "leading_value": 30,
        "runner_up_value": 24,
        "advantage_margin": 6,
    }
    assert payload["team_comparison"] == {
        "home_team_id": _team_id(client, "BKC"),
        "away_team_id": _team_id(client, "DNS"),
        "home_team_points": 112,
        "away_team_points": 108,
        "winning_team_id": _team_id(client, "BKC"),
        "final_point_differential": 4,
    }


def test_game_analytics_handles_scheduled_game_without_stats(client: TestClient) -> None:
    game_id = client.get("/games").json()[1]["id"]

    response = client.get(f"/analytics/games/{game_id}")

    assert response.status_code == 200
    assert response.json()["top_scorer"] is None
    assert response.json()["biggest_individual_statistical_advantage"] is None
    assert response.json()["team_comparison"]["home_team_points"] is None
    assert response.json()["team_comparison"]["away_team_points"] is None
    assert response.json()["team_comparison"]["winning_team_id"] is None
    assert response.json()["team_comparison"]["final_point_differential"] is None


def test_game_analytics_returns_no_winner_for_tied_game(
    client: TestClient,
    db_session: Session,
) -> None:
    game = Game(
        home_team_id=_team_id(client, "BKC"),
        away_team_id=_team_id(client, "DNS"),
        home_score=101,
        away_score=101,
        game_date=datetime(2026, 3, 1, 0, 30, tzinfo=timezone.utc),
        status="completed",
    )
    db_session.add(game)
    db_session.commit()

    response = client.get(f"/analytics/games/{game.id}")

    assert response.status_code == 200
    assert response.json()["team_comparison"]["winning_team_id"] is None
    assert response.json()["team_comparison"]["final_point_differential"] == 0


def test_game_analytics_tied_top_scorers_selects_lowest_player_id(
    client: TestClient,
    db_session: Session,
) -> None:
    game_id = client.get("/games").json()[0]["id"]
    home_player_id = _player_id(client, "Carter")
    away_player_id = _player_id(client, "Rivera")

    db_session.add(
        PlayerGameStat(
            player_id=away_player_id,
            game_id=game_id,
            points=24,
            rebounds=7,
            assists=4,
            steals=1,
            blocks=0,
            turnovers=2,
            minutes=Decimal("31.25"),
        )
    )
    db_session.commit()

    response = client.get(f"/analytics/games/{game_id}")

    assert response.status_code == 200
    assert response.json()["top_scorer"]["player_id"] == home_player_id


def test_game_analytics_tied_category_advantages_selects_first_category(
    client: TestClient,
    db_session: Session,
) -> None:
    game_id = client.get("/games").json()[0]["id"]
    home_player_id = _player_id(client, "Carter")
    away_player_id = _player_id(client, "Rivera")

    db_session.add(
        PlayerGameStat(
            player_id=away_player_id,
            game_id=game_id,
            points=14,
            rebounds=15,
            assists=1,
            steals=0,
            blocks=0,
            turnovers=2,
            minutes=Decimal("31.25"),
        )
    )
    db_session.commit()

    response = client.get(f"/analytics/games/{game_id}")

    assert response.status_code == 200
    assert response.json()["biggest_individual_statistical_advantage"] == {
        "category": "points",
        "leading_player": {
            "player_id": home_player_id,
            "player_name": "Miles Carter",
            "team_id": _team_id(client, "BKC"),
        },
        "leading_value": 24,
        "runner_up_value": 14,
        "advantage_margin": 10,
    }


def test_player_analytics_handles_player_with_zero_stat_lines(
    client: TestClient,
    db_session: Session,
) -> None:
    player = Player(
        team_id=_team_id(client, "BKC"),
        first_name="Nia",
        last_name="Brooks",
        position="SG",
        jersey_number=12,
    )
    db_session.add(player)
    db_session.commit()

    response = client.get(f"/analytics/players/{player.id}")

    assert response.status_code == 200
    assert response.json() == {
        "player_id": player.id,
        "games_played": 0,
        "points_per_game": 0.0,
        "rebounds_per_game": 0.0,
        "assists_per_game": 0.0,
        "steals_per_game": 0.0,
        "turnovers_per_game": 0.0,
        "recent_five_points_per_game": 0.0,
        "availability": "unavailable",
        "availability_reason": (
            "Player box scores are unavailable from the configured free data source."
        ),
    }


def test_game_analytics_advantage_is_none_without_player_statistics(
    client: TestClient,
    db_session: Session,
) -> None:
    game = Game(
        home_team_id=_team_id(client, "BKC"),
        away_team_id=_team_id(client, "DNS"),
        home_score=98,
        away_score=91,
        game_date=datetime(2026, 3, 2, 0, 30, tzinfo=timezone.utc),
        status="completed",
    )
    db_session.add(game)
    db_session.commit()

    response = client.get(f"/analytics/games/{game.id}")

    assert response.status_code == 200
    assert response.json()["biggest_individual_statistical_advantage"] is None
    assert response.json()["player_statistics_available"] is False
    assert response.json()["player_statistics_note"]


@pytest.mark.parametrize(
    "path",
    ["/analytics/teams/999", "/analytics/players/999", "/analytics/games/999"],
)
def test_analytics_routes_return_404_for_invalid_ids(
    client: TestClient,
    path: str,
) -> None:
    response = client.get(path)

    assert response.status_code == 404


@pytest.mark.parametrize(
    "path",
    ["/analytics/teams/0", "/analytics/players/0", "/analytics/games/0"],
)
def test_analytics_routes_validate_positive_ids(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 422


def test_openapi_includes_analytics_routes(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert "/analytics/teams/{team_id}" in paths
    assert "/analytics/players/{player_id}" in paths
    assert "/analytics/games/{game_id}" in paths


def test_openapi_restricts_analytics_stat_categories(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    expected_categories = ["points", "rebounds", "assists", "steals", "blocks"]

    assert schemas["PlayerStatLeader"]["properties"]["category"]["enum"] == expected_categories
    assert (
        schemas["StatisticalAdvantage"]["properties"]["category"]["enum"]
        == expected_categories
    )


def _team_id(client: TestClient, abbreviation: str) -> int:
    teams = client.get("/teams").json()
    return next(team["id"] for team in teams if team["abbreviation"] == abbreviation)


def _player_id(client: TestClient, last_name: str) -> int:
    players = client.get("/players").json()["items"]
    return next(player["id"] for player in players if player["last_name"] == last_name)
