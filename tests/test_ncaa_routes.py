from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    NCAAAPPollRanking,
    NCAAAPPollSnapshot,
    NCAAAthlete,
    NCAAConference,
    NCAAPlayerSeasonStat,
    NCAARosterMembership,
    NCAASeason,
    NCAATeam,
    NCAATeamSeason,
)
from app.services.ncaa_discovery import NCAAImpactReadService
from app.services.ncaa_impact import METHODOLOGY_VERSION, NCAAImpactScoringService


@pytest.fixture()
def ncaa_api(client: TestClient, db_session: Session):
    seed_ncaa_api_data(db_session)
    NCAAImpactReadService.clear_cache()
    yield client
    NCAAImpactReadService.clear_cache()


def seed_ncaa_api_data(session: Session) -> None:
    observed_at = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
    seasons = {
        2026: NCAASeason(ending_year=2026, label="2025–26", is_current=False),
        2027: NCAASeason(ending_year=2027, label="2026–27", is_current=True),
    }
    conferences = {
        "ACC": NCAAConference(
            provider="test",
            provider_conference_id="acc",
            name="Atlantic Coast Conference",
            abbreviation="ACC",
        ),
        "SEC": NCAAConference(
            provider="test",
            provider_conference_id="sec",
            name="Southeastern Conference",
            abbreviation="SEC",
        ),
    }
    session.add_all([*seasons.values(), *conferences.values()])
    teams = [
        NCAATeam(
            provider="test",
            provider_team_id=f"team-{index}",
            school=f"School {index:02d}",
        )
        for index in range(1, 14)
    ]
    athletes = [
        NCAAAthlete(
            display_name=f"Player {index:02d}",
            first_name="Player",
            last_name=f"{index:02d}",
        )
        for index in range(1, 13)
    ]
    roster_only = NCAAAthlete(
        display_name="Roster Only",
        first_name="Roster",
        last_name="Only",
    )
    session.add_all([*teams, *athletes, roster_only])
    session.flush()

    for season in seasons.values():
        for index, team in enumerate(teams, start=1):
            conference = conferences["ACC" if index <= 6 else "SEC"]
            session.add(
                NCAATeamSeason(
                    season=season,
                    team=team,
                    conference=conference,
                    is_division_i=True,
                    observed_at=observed_at,
                )
            )

    positions = ("G", "F", "C")
    for season_year, season in seasons.items():
        for index, athlete in enumerate(athletes, start=1):
            position = None if index == 11 else positions[(index - 1) % 3]
            games = 5 if season_year == 2026 and index == 12 else 20
            minutes = Decimal("100") if games == 5 else Decimal("400")
            points = 100 + index * 20
            rebounds = 40 + index * 8
            assists = 25 + index * 6
            steals = 5 + index * 2
            blocks = 2 + index * 2
            turnovers = 42 - index
            field_goals_attempted = 100 + index * 8
            free_throws_attempted = 20 + index * 3
            field_goals_made = 45 + index
            two_point_attempted = 60 + index * 2
            two_point_made = 30 + index
            three_point_attempted = field_goals_attempted - two_point_attempted
            three_point_made = field_goals_made - two_point_made
            free_throws_made = 15 + index
            if index in (1, 2):
                points = 120
                rebounds = 48
                assists = 31
                steals = 7
                blocks = 4
                turnovers = 41
                field_goals_attempted = 108
                free_throws_attempted = 23
                position = "G"
            if index == 10:
                points = 0
                field_goals_attempted = 0
                free_throws_attempted = 0
                field_goals_made = 0
                two_point_attempted = 0
                two_point_made = 0
                three_point_attempted = 0
                three_point_made = 0
                free_throws_made = 0
            if index == 11:
                three_point_attempted = None
                three_point_made = None
            team = teams[12] if season_year == 2027 and index == 3 else teams[index - 1]
            session.add_all(
                [
                    NCAARosterMembership(
                        season=season,
                        team=team,
                        athlete=athlete,
                        jersey=str(index),
                        raw_position=position,
                        height_inches=72 + index,
                        weight_pounds=170 + index,
                        observed_at=observed_at,
                    ),
                    NCAAPlayerSeasonStat(
                        season=season,
                        team=team,
                        athlete=athlete,
                        raw_position=position,
                        games=games,
                        starts=games - 2,
                        minutes=minutes,
                        points=points,
                        rebounds=rebounds,
                        offensive_rebounds=10 + index,
                        defensive_rebounds=rebounds - (10 + index),
                        assists=assists,
                        steals=steals,
                        blocks=blocks,
                        turnovers=turnovers,
                        fouls=20 + index,
                        field_goals_made=field_goals_made,
                        field_goals_attempted=field_goals_attempted,
                        two_point_made=two_point_made,
                        two_point_attempted=two_point_attempted,
                        three_point_made=three_point_made,
                        three_point_attempted=three_point_attempted,
                        free_throws_made=free_throws_made,
                        free_throws_attempted=free_throws_attempted,
                        observed_at=observed_at,
                    ),
                ]
            )
        session.add(
            NCAARosterMembership(
                season=season,
                team=teams[12],
                athlete=roster_only,
                jersey="99",
                raw_position=None,
                observed_at=observed_at,
            )
        )
        poll = NCAAAPPollSnapshot(
            season=season,
            season_type="regular",
            week=1,
            poll_date=observed_at,
            observed_at=observed_at,
        )
        poll.rankings.extend(
            [
                NCAAAPPollRanking(
                    team=teams[0],
                    ranking=None,
                    observed_at=observed_at,
                ),
                NCAAAPPollRanking(
                    team=teams[11],
                    ranking=5,
                    observed_at=observed_at,
                ),
            ]
        )
        session.add(poll)
    session.commit()


def athlete_id(session: Session, display_name: str) -> int:
    value = session.scalar(
        select(NCAAAthlete.id).where(NCAAAthlete.display_name == display_name)
    )
    assert value is not None
    return value


def test_rankings_are_public_paginated_and_eligible_by_default(
    ncaa_api: TestClient,
) -> None:
    response = ncaa_api.get("/ncaa/rankings?season=2026&limit=3&offset=0")

    assert response.status_code == 200
    payload = response.json()
    assert payload["metadata"]["methodology_version"] == METHODOLOGY_VERSION
    assert payload["metadata"]["season_status"] == "completed"
    assert payload["pagination"] == {
        "total": 11,
        "limit": 3,
        "offset": 0,
        "has_more": True,
    }
    assert len(payload["items"]) == 3
    assert all(item["eligible"] for item in payload["items"])
    assert [item["rank"] for item in payload["items"]] == sorted(
        item["rank"] for item in payload["items"]
    )


def test_rankings_preserve_deterministic_order_across_pages(
    ncaa_api: TestClient,
) -> None:
    full = ncaa_api.get("/ncaa/rankings?season=2026&limit=100").json()["items"]
    first = ncaa_api.get("/ncaa/rankings?season=2026&limit=5").json()["items"]
    second = ncaa_api.get(
        "/ncaa/rankings?season=2026&limit=5&offset=5"
    ).json()["items"]

    assert [item["athlete_id"] for item in first + second] == [
        item["athlete_id"] for item in full[:10]
    ]
    tied = [item for item in full if item["display_name"] in {"Player 01", "Player 02"}]
    assert [item["display_name"] for item in tied] == ["Player 01", "Player 02"]


def test_rankings_support_hidden_conference_and_position_filters(
    ncaa_api: TestClient,
) -> None:
    hidden = ncaa_api.get(
        "/ncaa/rankings?season=2026&hidden_gems_only=true&limit=100"
    )
    assert hidden.status_code == 200
    assert hidden.json()["items"]
    assert all(item["hidden_gem"]["qualifies"] for item in hidden.json()["items"])

    filtered = ncaa_api.get(
        "/ncaa/rankings?season=2026&conference=acc&position=guard&limit=100"
    )
    assert filtered.status_code == 200
    assert all(
        item["position_group"] == "Guard"
        and any(team["conference"] == "ACC" for team in item["affiliations"])
        for item in filtered.json()["items"]
    )


def test_discovery_search_is_literal_and_includes_roster_only_players(
    ncaa_api: TestClient,
) -> None:
    response = ncaa_api.get("/ncaa/players?season=2026&search=roster")

    assert response.status_code == 200
    payload = response.json()
    assert payload["pagination"]["total"] == 1
    assert payload["items"][0]["display_name"] == "Roster Only"
    assert payload["items"][0]["has_statistics"] is False
    assert payload["items"][0]["impact_score"] is None
    assert payload["items"][0]["eligibility_reasons"] == [
        "no_season_statistics"
    ]

    literal_wildcard = ncaa_api.get("/ncaa/players?season=2026&search=%25")
    assert literal_wildcard.status_code == 200
    assert literal_wildcard.json()["pagination"]["total"] == 0


def test_player_detail_exposes_components_confidence_and_null_true_shooting(
    ncaa_api: TestClient,
) -> None:
    search = ncaa_api.get("/ncaa/players?season=2026&search=Player%2010").json()
    athlete_id = search["items"][0]["athlete_id"]
    response = ncaa_api.get(f"/ncaa/players/{athlete_id}?season=2026")

    assert response.status_code == 200
    payload = response.json()
    assert payload["statistics"]["points"] == 0
    assert payload["statistics"]["field_goals_attempted"] == 0
    assert payload["statistics"]["observed_true_shooting"] is None
    assert payload["impact_score"] is not None
    assert payload["confidence"]["level"] == "limited"
    assert len(payload["components"]) == 7
    efficiency = next(
        item for item in payload["components"] if item["key"] == "scoring_efficiency"
    )
    assert efficiency["observed"] is None
    assert efficiency["stabilized"] == efficiency["baseline"]


def test_player_detail_reports_null_ap_rank_without_calling_it_top_25(
    ncaa_api: TestClient,
) -> None:
    search = ncaa_api.get("/ncaa/players?season=2026&search=Player%2001").json()
    athlete_id = search["items"][0]["athlete_id"]
    payload = ncaa_api.get(f"/ncaa/players/{athlete_id}?season=2026").json()

    assert payload["ap_context"]["program_status"] == "ap_entry_without_top_25"
    assert payload["ap_context"]["appeared_in_top_25"] is False
    assert payload["ap_context"]["teams"][0]["best_rank"] is None
    assert payload["ap_context"]["teams"][0]["null_rank_entries"] == 1
    assert "individual player" in payload["ap_context"]["disclaimer"]


def test_current_season_is_isolated_and_provisional(ncaa_api: TestClient) -> None:
    completed = ncaa_api.get("/ncaa/rankings?season=2026&limit=100").json()
    current = ncaa_api.get("/ncaa/rankings?season=2027&limit=100").json()

    assert completed["metadata"]["season_status"] == "completed"
    assert current["metadata"]["season_status"] == "provisional"
    assert all(item["confidence"]["provisional"] for item in current["items"])
    assert current["pagination"]["total"] == 12
    assert completed["pagination"]["total"] == 11


def test_two_player_comparison_exposes_supported_statistics_and_scoring(
    ncaa_api: TestClient,
    db_session: Session,
) -> None:
    first_id = athlete_id(db_session, "Player 01")
    second_id = athlete_id(db_session, "Player 02")
    response = ncaa_api.post(
        "/ncaa/player-comparisons",
        json={
            "selections": [
                {"athlete_id": first_id, "season": 2026},
                {"athlete_id": second_id, "season": 2026},
            ]
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["methodology_version"] == METHODOLOGY_VERSION
    assert payload["same_season"] is True
    assert payload["policy"] == {
        "impact_score_comparison": "same_season_only",
        "universal_winner": "not_calculated",
        "null_handling": "preserved",
    }
    assert len(payload["populations"]) == 1
    assert [player["athlete_id"] for player in payload["players"]] == [
        first_id,
        second_id,
    ]

    first = payload["players"][0]
    assert first["statistics"]["games"] == 20
    assert first["statistics"]["starts"] == 18
    assert first["statistics"]["minutes"] == 400
    assert first["per_40"]["points"] == pytest.approx(12)
    assert first["shooting"]["field_goals"] == {
        "made": 46,
        "attempted": 108,
        "percentage": pytest.approx(46 / 108),
    }
    assert first["shooting"]["observed_true_shooting"] is not None
    assert first["shooting"]["stabilized_true_shooting"] is not None
    assert first["affiliations"][0]["height_inches"] == 73
    assert first["affiliations"][0]["weight_pounds"] == 171
    assert len(first["components"]) == 7

    detail = ncaa_api.get(f"/ncaa/players/{first_id}?season=2026").json()
    assert first["snapshot_id"] == detail["snapshot_id"]
    assert first["impact_score"] == detail["impact_score"]
    assert first["impact_percentile"] == detail["impact_percentile"]
    assert first["components"] == detail["components"]


def test_three_player_comparison_supports_different_positions(
    ncaa_api: TestClient,
    db_session: Session,
) -> None:
    ids = [athlete_id(db_session, f"Player {index:02d}") for index in (1, 3, 5)]
    response = ncaa_api.post(
        "/ncaa/player-comparisons",
        json={
            "selections": [
                {"athlete_id": value, "season": 2026} for value in ids
            ]
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["players"]) == 3
    assert [player["athlete_id"] for player in payload["players"]] == ids
    assert len({player["position_group"] for player in payload["players"]}) > 1
    assert any("different peer populations" in item for item in payload["warnings"])


def test_mixed_season_comparison_keeps_populations_and_affiliations_separate(
    ncaa_api: TestClient,
    db_session: Session,
) -> None:
    player_id = athlete_id(db_session, "Player 03")
    response = ncaa_api.post(
        "/ncaa/player-comparisons",
        json={
            "selections": [
                {"athlete_id": player_id, "season": 2026},
                {"athlete_id": player_id, "season": 2027},
            ]
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["same_season"] is False
    assert [population["season"] for population in payload["populations"]] == [
        2026,
        2027,
    ]
    assert [population["season_status"] for population in payload["populations"]] == [
        "completed",
        "provisional",
    ]
    assert payload["players"][0]["affiliations"][0]["team_name"] == "School 03"
    assert payload["players"][1]["affiliations"][0]["team_name"] == "School 13"
    assert any("season-relative" in item for item in payload["warnings"])
    assert "impact_score_difference" not in payload


def test_comparison_preserves_missing_values_and_roster_only_athletes(
    ncaa_api: TestClient,
    db_session: Session,
) -> None:
    statistical_id = athlete_id(db_session, "Player 11")
    roster_only_id = athlete_id(db_session, "Roster Only")
    response = ncaa_api.post(
        "/ncaa/player-comparisons",
        json={
            "selections": [
                {"athlete_id": statistical_id, "season": 2026},
                {"athlete_id": roster_only_id, "season": 2026},
            ]
        },
    )

    assert response.status_code == 200
    payload = response.json()
    statistical, roster_only = payload["players"]
    assert statistical["shooting"]["three_point"] == {
        "made": None,
        "attempted": None,
        "percentage": None,
    }
    assert roster_only["has_statistics"] is False
    assert roster_only["statistics"] is None
    assert roster_only["per_40"] is None
    assert roster_only["shooting"] is None
    assert roster_only["impact_score"] is None
    assert roster_only["components"] == []
    assert roster_only["eligibility_reasons"] == ["no_season_statistics"]
    assert any("Roster-only" in item for item in payload["warnings"])


def test_comparison_reuses_one_snapshot_per_distinct_season_and_is_deterministic(
    ncaa_api: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = [athlete_id(db_session, f"Player {index:02d}") for index in (1, 2, 3)]
    request = {
        "selections": [
            {"athlete_id": value, "season": 2026} for value in ids
        ]
    }
    NCAAImpactReadService.clear_cache()
    original = NCAAImpactScoringService.load_season_data
    calls = 0

    def counted(self, season):
        nonlocal calls
        calls += 1
        return original(self, season)

    monkeypatch.setattr(NCAAImpactScoringService, "load_season_data", counted)
    first = ncaa_api.post("/ncaa/player-comparisons", json=request)
    second = ncaa_api.post("/ncaa/player-comparisons", json=request)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()
    assert calls == 1

    mixed = ncaa_api.post(
        "/ncaa/player-comparisons",
        json={
            "selections": [
                {"athlete_id": ids[0], "season": 2026},
                {"athlete_id": ids[0], "season": 2027},
            ]
        },
    )
    assert mixed.status_code == 200
    assert calls == 2


def test_comparison_rejects_invalid_input(
    ncaa_api: TestClient,
    db_session: Session,
) -> None:
    first_id = athlete_id(db_session, "Player 01")
    second_id = athlete_id(db_session, "Player 02")
    valid = {"athlete_id": first_id, "season": 2026}

    invalid_bodies = [
        {"selections": [valid]},
        {
            "selections": [
                valid,
                {"athlete_id": second_id, "season": 2026},
                {"athlete_id": athlete_id(db_session, "Player 03"), "season": 2026},
                {"athlete_id": athlete_id(db_session, "Player 04"), "season": 2026},
            ]
        },
        {"selections": [valid, valid]},
        {
            "selections": [
                {"athlete_id": 0, "season": 2026},
                {"athlete_id": second_id, "season": 2026},
            ]
        },
    ]
    for body in invalid_bodies:
        assert ncaa_api.post("/ncaa/player-comparisons", json=body).status_code == 422

    unsupported = ncaa_api.post(
        "/ncaa/player-comparisons",
        json={
            "selections": [
                {"athlete_id": first_id, "season": 2025},
                {"athlete_id": second_id, "season": 2025},
            ]
        },
    )
    assert unsupported.status_code == 400
    assert "Unsupported NCAA season 2025" in unsupported.json()["detail"]

    missing = ncaa_api.post(
        "/ncaa/player-comparisons",
        json={
            "selections": [
                {"athlete_id": first_id, "season": 2026},
                {"athlete_id": 99999, "season": 2026},
            ]
        },
    )
    assert missing.status_code == 404
    assert "99999" in missing.json()["detail"]


@pytest.mark.parametrize(
    ("path", "status_code", "detail"),
    [
        (
            "/ncaa/rankings?season=2025",
            400,
            "Unsupported NCAA season 2025",
        ),
        (
            "/ncaa/rankings?season=2026&position=PointGuard",
            400,
            "Unsupported position",
        ),
        (
            "/ncaa/rankings?season=2026&conference=XYZ",
            400,
            "Unknown conference",
        ),
        ("/ncaa/rankings?season=2026&limit=101", 422, None),
        ("/ncaa/players/0?season=2026", 400, "athlete_id must be positive"),
        ("/ncaa/players/99999?season=2026", 404, "not found"),
    ],
)
def test_invalid_requests_return_clear_errors(
    ncaa_api: TestClient,
    path: str,
    status_code: int,
    detail: str | None,
) -> None:
    response = ncaa_api.get(path)

    assert response.status_code == status_code
    if detail is not None:
        assert detail in response.json()["detail"]


def test_methodology_endpoint_exposes_version_weights_and_cutoffs(
    ncaa_api: TestClient,
) -> None:
    response = ncaa_api.get("/ncaa/methodology")

    assert response.status_code == 200
    payload = response.json()
    assert payload["methodology_version"] == METHODOLOGY_VERSION
    assert sum(item["weight"] for item in payload["components"]) == pytest.approx(1)
    assert payload["minute_stabilization"] == 200
    assert payload["shooting_possession_stabilization"] == 50
    assert [item["season"] for item in payload["available_seasons"]] == [2026, 2027]
    assert all(item["data_cutoff"] is not None for item in payload["available_seasons"])


def test_cached_snapshot_is_reused_across_read_endpoints(
    ncaa_api: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    NCAAImpactReadService.clear_cache()
    original = NCAAImpactScoringService.load_season_data
    calls = 0

    def counted(self, season):
        nonlocal calls
        calls += 1
        return original(self, season)

    monkeypatch.setattr(NCAAImpactScoringService, "load_season_data", counted)

    assert ncaa_api.get("/ncaa/rankings?season=2026").status_code == 200
    assert ncaa_api.get("/ncaa/players?season=2026&search=Player").status_code == 200
    assert calls == 1
