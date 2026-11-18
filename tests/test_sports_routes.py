import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Player, Team


def test_list_teams_returns_seeded_teams(client: TestClient) -> None:
    response = client.get("/teams")

    assert response.status_code == 200
    assert [team["abbreviation"] for team in response.json()] == ["BKC", "DNS"]


def test_get_team_returns_players(client: TestClient) -> None:
    team_id = client.get("/teams").json()[0]["id"]

    response = client.get(f"/teams/{team_id}")

    assert response.status_code == 200
    assert response.json()["players"][0]["last_name"] == "Carter"
    assert response.json()["roster_status"] == "verified"
    assert response.json()["roster_verified_at"] is not None


def test_team_detail_reports_unverified_roster_without_catalog_players(
    client: TestClient,
    db_session: Session,
) -> None:
    team = db_session.get(Team, 1)
    assert team is not None
    team.roster_verified_at = None
    db_session.commit()

    payload = client.get(f"/teams/{team.id}").json()

    assert payload["roster_status"] == "unverified"
    assert payload["roster_verified_at"] is None
    assert payload["players"] == []
    assert "historical or unverified" in payload["roster_note"]


def test_list_players_returns_team_summary(client: TestClient) -> None:
    response = client.get("/players")

    assert response.status_code == 200
    assert response.json()["items"][0]["team"]["abbreviation"] == "BKC"
    assert response.json()["total"] == 2
    assert response.json()["limit"] == 50
    assert response.json()["offset"] == 0


def test_get_player_returns_player_and_team(client: TestClient) -> None:
    player_id = client.get("/players").json()["items"][0]["id"]

    response = client.get(f"/players/{player_id}")

    assert response.status_code == 200
    assert response.json()["team"]["city"] == "Brooklyn"
    assert response.json()["is_active"] is True
    assert response.json()["activity_status"] == "verified_active"
    assert response.json()["team_affiliation_status"] == "verified_current"


def test_list_players_returns_inactive_provider_players_without_mutation(
    client: TestClient,
    db_session: Session,
) -> None:
    player = db_session.get(Player, 1)
    assert player is not None
    player.is_active = False
    player.activity_status = "unverified"
    db_session.commit()

    payload = client.get("/players").json()

    listed_player = next(item for item in payload["items"] if item["id"] == player.id)
    assert listed_player["is_active"] is False
    assert listed_player["activity_status"] == "unverified"
    assert listed_player["team_affiliation_status"] == "historical_or_unverified"
    active_player = next(item for item in payload["items"] if item["id"] == 2)
    assert active_player["is_active"] is True
    db_session.refresh(player)
    assert player.is_active is False
    assert db_session.get(Player, 2).is_active is True


def test_list_players_paginates_with_total_and_offset(client: TestClient) -> None:
    first_page = client.get("/players", params={"limit": 1}).json()
    second_page = client.get("/players", params={"limit": 1, "offset": 1}).json()

    assert first_page["total"] == second_page["total"] == 2
    assert first_page["limit"] == second_page["limit"] == 1
    assert first_page["offset"] == 0
    assert second_page["offset"] == 1
    assert [item["last_name"] for item in first_page["items"]] == ["Carter"]
    assert [item["last_name"] for item in second_page["items"]] == ["Rivera"]


@pytest.mark.parametrize("limit", ["0", "101", "invalid"])
def test_list_players_validates_limit(client: TestClient, limit: str) -> None:
    response = client.get("/players", params={"limit": limit})

    assert response.status_code == 422


def test_list_players_accepts_maximum_limit(client: TestClient) -> None:
    response = client.get("/players", params={"limit": 100})

    assert response.status_code == 200
    assert response.json()["limit"] == 100


def test_list_players_rejects_negative_offset(client: TestClient) -> None:
    response = client.get("/players", params={"offset": -1})

    assert response.status_code == 422


def test_list_players_searches_names_case_insensitively(client: TestClient) -> None:
    for search in ("miles", "CARTER", "MiLeS cArTeR"):
        payload = client.get("/players", params={"search": search}).json()
        assert [item["last_name"] for item in payload["items"]] == ["Carter"]
        assert payload["total"] == 1


def test_list_players_treats_whitespace_search_as_no_search(client: TestClient) -> None:
    payload = client.get("/players", params={"search": "   \t "}).json()

    assert [item["last_name"] for item in payload["items"]] == ["Carter", "Rivera"]
    assert payload["total"] == 2


def test_list_players_filters_by_team(client: TestClient) -> None:
    team_id = client.get("/teams").json()[1]["id"]

    payload = client.get("/players", params={"team_id": team_id}).json()

    assert [item["last_name"] for item in payload["items"]] == ["Rivera"]
    assert payload["total"] == 1


def test_list_players_unknown_team_filter_is_empty(client: TestClient) -> None:
    payload = client.get("/players", params={"team_id": 999_999}).json()

    assert payload["items"] == []
    assert payload["total"] == 0


def test_list_players_offset_beyond_total_is_empty(client: TestClient) -> None:
    payload = client.get("/players", params={"offset": 999_999}).json()

    assert payload["items"] == []
    assert payload["total"] == 2


def test_list_players_excludes_unnamed_records_but_keeps_single_names(
    client: TestClient,
    db_session: Session,
) -> None:
    players = [
        Player(
            provider="fixture-provider",
            external_id="empty-name",
            team_id=1,
            first_name="",
            last_name="",
            position="N/A",
            jersey_number=None,
        ),
        Player(
            provider="fixture-provider",
            external_id="whitespace-name",
            team_id=1,
            first_name=" \t",
            last_name="\n ",
            position="N/A",
            jersey_number=None,
        ),
        Player(
            provider="fixture-provider",
            external_id="first-name-only",
            team_id=1,
            first_name="Nene",
            last_name="",
            position="F",
            jersey_number=None,
        ),
        Player(
            provider="fixture-provider",
            external_id="last-name-only",
            team_id=1,
            first_name="",
            last_name="Hilario",
            position="F",
            jersey_number=None,
        ),
    ]
    db_session.add_all(players)
    db_session.commit()

    payload = client.get("/players", params={"limit": 100}).json()
    listed_ids = {item["id"] for item in payload["items"]}

    assert players[0].id not in listed_ids
    assert players[1].id not in listed_ids
    assert players[2].id in listed_ids
    assert players[3].id in listed_ids
    assert payload["total"] == 4


def test_unnamed_player_exclusion_preserves_search_and_pagination(
    client: TestClient,
    db_session: Session,
) -> None:
    unnamed = Player(
        provider="fixture-provider",
        external_id="sorts-before-valid-players",
        team_id=1,
        first_name=" ",
        last_name=" ",
        position="N/A",
        jersey_number=None,
    )
    db_session.add(unnamed)
    db_session.commit()

    first_page = client.get("/players", params={"limit": 1}).json()
    second_page = client.get(
        "/players", params={"limit": 1, "offset": 1}
    ).json()
    search = client.get("/players", params={"search": "miles carter"}).json()

    assert first_page["total"] == second_page["total"] == 2
    assert [item["last_name"] for item in first_page["items"]] == ["Carter"]
    assert [item["last_name"] for item in second_page["items"]] == ["Rivera"]
    assert search["total"] == 1
    assert [item["last_name"] for item in search["items"]] == ["Carter"]


def test_unnamed_player_detail_remains_available(
    client: TestClient,
    db_session: Session,
) -> None:
    unnamed = Player(
        provider="fixture-provider",
        external_id="detail-compatible",
        team_id=1,
        first_name="",
        last_name="",
        position="N/A",
        jersey_number=None,
    )
    db_session.add(unnamed)
    db_session.commit()

    response = client.get(f"/players/{unnamed.id}")

    assert response.status_code == 200
    assert response.json()["id"] == unnamed.id
    assert response.json()["first_name"] == ""
    assert response.json()["last_name"] == ""


def test_player_detail_supports_unknown_team_affiliation(
    client: TestClient,
    db_session: Session,
) -> None:
    player = db_session.get(Player, 1)
    assert player is not None
    player.team_id = None
    player.activity_status = "unverified"
    db_session.commit()

    payload = client.get(f"/players/{player.id}").json()

    assert payload["team"] is None
    assert payload["team_id"] is None
    assert payload["team_affiliation_status"] == "unaffiliated_or_unknown"


def test_list_players_uses_deterministic_ordering(
    client: TestClient,
    db_session: Session,
) -> None:
    team_id = client.get("/teams").json()[0]["id"]
    players = [
        Player(
            provider="fixture-provider",
            external_id=f"ordered-{index}",
            team_id=team_id,
            first_name="Alex",
            last_name="Anderson",
            position="G",
            jersey_number=None,
            is_active=False,
        )
        for index in range(2)
    ]
    db_session.add_all(players)
    db_session.commit()

    payload = client.get("/players").json()
    ordered_ids = [
        item["id"]
        for item in payload["items"]
        if item["first_name"] == "Alex" and item["last_name"] == "Anderson"
    ]

    assert ordered_ids == sorted(ordered_ids)


def test_list_players_excludes_local_demo_players(
    client: TestClient,
    db_session: Session,
) -> None:
    db_session.add(
        Player(
            team_id=1,
            first_name="Local",
            last_name="Demo",
            position="G",
            jersey_number=None,
        )
    )
    db_session.commit()

    payload = client.get("/players").json()

    assert all(item["last_name"] != "Demo" for item in payload["items"])
    assert payload["total"] == 2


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
