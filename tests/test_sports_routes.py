import pytest
from fastapi.testclient import TestClient


def test_list_teams_returns_seeded_teams(client: TestClient) -> None:
    response = client.get("/teams")

    assert response.status_code == 200
    assert [team["abbreviation"] for team in response.json()] == ["BKC", "DNS"]


def test_get_team_returns_players(client: TestClient) -> None:
    team_id = client.get("/teams").json()[0]["id"]

    response = client.get(f"/teams/{team_id}")

    assert response.status_code == 200
    assert response.json()["players"][0]["last_name"] == "Carter"


def test_list_players_returns_team_summary(client: TestClient) -> None:
    response = client.get("/players")

    assert response.status_code == 200
    assert response.json()[0]["team"]["abbreviation"] == "BKC"


def test_get_player_returns_player_and_team(client: TestClient) -> None:
    player_id = client.get("/players").json()[0]["id"]

    response = client.get(f"/players/{player_id}")

    assert response.status_code == 200
    assert response.json()["team"]["city"] == "Brooklyn"


def test_list_games_returns_completed_and_scheduled_games(client: TestClient) -> None:
    response = client.get("/games")

    assert response.status_code == 200
    statuses = [game["status"] for game in response.json()]
    assert statuses == ["completed", "scheduled"]
    assert response.json()[1]["home_score"] is None
    assert response.json()[1]["away_score"] is None


def test_get_game_returns_teams_and_stat_lines(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]

    response = client.get(f"/games/{game_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["home_team"]["abbreviation"] == "BKC"
    assert payload["away_team"]["abbreviation"] == "DNS"
    assert payload["player_stats"][0]["points"] == 24
    assert payload["player_stats"][0]["player"]["last_name"] == "Carter"


@pytest.mark.parametrize("path", ["/teams/999", "/players/999", "/games/999"])
def test_detail_routes_return_404_for_invalid_ids(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 404


def test_openapi_includes_sports_routes(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert "/teams" in paths
    assert "/teams/{team_id}" in paths
    assert "/players" in paths
    assert "/players/{player_id}" in paths
    assert "/games" in paths
    assert "/games/{game_id}" in paths
