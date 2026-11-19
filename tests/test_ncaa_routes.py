from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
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
            team = teams[index - 1]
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
                        minutes=minutes,
                        points=points,
                        rebounds=rebounds,
                        assists=assists,
                        steals=steals,
                        blocks=blocks,
                        turnovers=turnovers,
                        field_goals_attempted=field_goals_attempted,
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
