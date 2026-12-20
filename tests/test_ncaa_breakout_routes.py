from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import NCAAGame, NCAAPlayerGameStat
from app.providers.cbbd import CollegeBasketballDataClient
from app.services.ncaa_breakout import (
    METRICS,
    METHODOLOGY_VERSION,
    BreakoutSnapshot,
    GameInput,
    NCAABreakoutCalculator,
    PlayerGameInput,
)
from app.services.ncaa_breakout_data import (
    COVERAGE_POLICY_VERSION,
    AthleteDisplayName,
    BreakoutCohortSummary,
    BreakoutDatabaseInputs,
    BreakoutLoadMetadata,
    BreakoutPipelineResult,
    TeamDisplayName,
)
from app.services.ncaa_breakout_discovery import (
    BreakoutReadUnavailable,
    NCAABreakoutReadService,
)


UTC = timezone.utc
CUTOFF = datetime(2026, 11, 20, 23, 59, 59, tzinfo=UTC)
DEMO_CUTOFF = datetime(2026, 12, 13, 23, 59, 59, 999999, tzinfo=UTC)
HOME_TEAM_ID = 11
AWAY_TEAM_ID = 22


def _game(
    game_id: int,
    start_time: datetime,
    *,
    quarantined: bool = False,
) -> GameInput:
    return GameInput(
        season=2027,
        game_id=game_id,
        provider_game_id=str(50_000 + game_id),
        start_time=start_time,
        status="final",
        home_team_id=HOME_TEAM_ID,
        away_team_id=AWAY_TEAM_ID,
        home_team_division_i=True,
        away_team_division_i=True,
        home_box_complete=True,
        away_box_complete=True,
        home_positive_minutes=True,
        away_positive_minutes=True,
        quarantined=quarantined,
        provenance_verified=True,
    )


def _player_row(
    game: GameInput,
    athlete_id: int,
    game_index: int,
) -> PlayerGameInput:
    recent = game_index >= 5
    team_id = HOME_TEAM_ID if athlete_id % 2 else AWAY_TEAM_ID
    scoring_offset = athlete_id % 17
    points = 5 + (athlete_id % 5)
    field_goals_made = 2 + (athlete_id % 2)
    field_goals_attempted = 7 + (athlete_id % 3)
    assists = 1 + (athlete_id % 4)
    rebounds = 2 + (athlete_id % 6)
    if recent:
        points += 3 + scoring_offset
        field_goals_made += 2 + (athlete_id % 3)
        field_goals_attempted += 4 + (athlete_id % 4)
        assists += athlete_id % 3
        rebounds += athlete_id % 4
    return PlayerGameInput(
        season=2027,
        game_id=game.game_id,
        athlete_id=athlete_id,
        team_id=team_id,
        minutes=Decimal(20 + (athlete_id % 3 if recent else 0)),
        points=points,
        rebounds=rebounds,
        assists=assists,
        steals=athlete_id % 3,
        blocks=athlete_id % 2,
        turnovers=1 + (athlete_id % 3),
        field_goals_made=field_goals_made,
        field_goals_attempted=field_goals_attempted,
        three_point_made=1,
        three_point_attempted=3,
        free_throws_made=1 + (athlete_id % 2),
        free_throws_attempted=2 + (athlete_id % 3),
        offensive_rebounds=athlete_id % 2,
        defensive_rebounds=rebounds - (athlete_id % 2),
        player_record_valid=True,
        identity_verified=True,
    )


def _summary(snapshot: BreakoutSnapshot) -> BreakoutCohortSummary:
    players = snapshot.players
    scores = tuple(player.score for player in players if player.score is not None)
    confidence = Counter(
        player.confidence.level
        for player in players
        if player.confidence is not None
    )
    eligible = sum(
        player.eligibility_status == "ELIGIBLE" for player in players
    )
    excluded = sum(
        player.eligibility_status == "EXCLUDED_DATA_QUALITY"
        for player in players
    )
    return BreakoutCohortSummary(
        candidate_athletes=len(players),
        eligible_athletes=eligible,
        insufficient_athletes=len(players) - eligible - excluded,
        excluded_data_quality_athletes=excluded,
        provisional_athletes=sum(player.provisional for player in players),
        priority_eligible_athletes=sum(
            player.priority_eligible for player in players
        ),
        scored_athletes=len(scores),
        null_score_athletes=len(players) - len(scores),
        low_confidence_athletes=confidence["low"],
        medium_confidence_athletes=confidence["medium"],
        high_confidence_athletes=confidence["high"],
        invalid_player_observations=sum(
            dict(player.exclusion_counts).get("invalid_player_target", 0)
            for player in players
        ),
        coverage_excluded_player_observations=sum(
            dict(player.exclusion_counts).get("coverage_excluded_game", 0)
            + dict(player.exclusion_counts).get("quarantined_game", 0)
            for player in players
        ),
        minimum_score=min(scores) if scores else None,
        maximum_score=max(scores) if scores else None,
    )


def build_pipeline(
    *,
    eligible_athletes: int = 100,
    include_insufficient: bool = True,
    evaluation_cutoff: datetime = CUTOFF,
) -> BreakoutPipelineResult:
    first_game_date = datetime(2026, 10, 30, tzinfo=UTC) + (
        evaluation_cutoff.date() - CUTOFF.date()
    )
    regular_games = tuple(
        _game(
            index + 1,
            first_game_date + timedelta(days=index),
        )
        for index in range(10)
    )
    quarantined_game = _game(
        11,
        first_game_date + timedelta(days=10),
        quarantined=True,
    )
    rows: list[PlayerGameInput] = []
    for athlete_id in range(1, eligible_athletes + 1):
        first_game = 2 if athlete_id == eligible_athletes else 0
        for game_index, game in enumerate(regular_games):
            if game_index >= first_game:
                rows.append(_player_row(game, athlete_id, game_index))
        rows.append(_player_row(quarantined_game, athlete_id, 10))

    candidate_count = eligible_athletes
    if include_insufficient:
        candidate_count += 1
        for game_index in (8, 9):
            rows.append(
                _player_row(
                    regular_games[game_index],
                    candidate_count,
                    game_index,
                )
            )
        rows.append(_player_row(quarantined_game, candidate_count, 10))

    games = regular_games + (quarantined_game,)
    snapshot = NCAABreakoutCalculator().calculate(2027, evaluation_cutoff, games, rows)
    names = tuple(
        AthleteDisplayName(
            athlete_id=athlete_id,
            display_name=(
                "Isaiah Brown"
                if athlete_id in {1, 2}
                else f"Player {athlete_id:03d}"
            ),
        )
        for athlete_id in range(1, candidate_count + 1)
    )
    inputs = BreakoutDatabaseInputs(
        games=games,
        player_rows=tuple(rows),
        athlete_names=names,
        team_names=(
            TeamDisplayName(HOME_TEAM_ID, "Home University"),
            TeamDisplayName(AWAY_TEAM_ID, "Away University"),
        ),
        metadata=BreakoutLoadMetadata(
            provider="cbbd",
            season=2027,
            evaluation_time=evaluation_cutoff,
            latest_source_game_at=max(game.start_time for game in games),
            cutoff_semantics=(
                "stored_observation_and_successful_audit_at_or_before_cutoff"
            ),
            coverage_policy_version=COVERAGE_POLICY_VERSION,
            query_count=2,
            source_games=len(games),
            source_player_rows=len(rows),
            candidate_athletes=candidate_count,
            game_exclusion_counts=snapshot.metadata.game_exclusion_counts,
            player_rows_with_unverified_provenance=0,
            player_rows_with_unverified_identity=0,
            known_quarantined_game_ids=(quarantined_game.provider_game_id,),
            known_partial_game_ids=(),
            recovered_game_ids=(),
            historical_availability_note=(
                "Current rows cannot reconstruct historical provider availability."
            ),
        ),
    )
    return BreakoutPipelineResult(
        status="COMPLETE",
        inputs=inputs,
        snapshot=snapshot,
        summary=_summary(snapshot),
        load_seconds=0.01,
        calculation_seconds=0.02,
        total_seconds=0.03,
    )


def build_empty_pipeline() -> BreakoutPipelineResult:
    inputs = BreakoutDatabaseInputs(
        games=(),
        player_rows=(),
        athlete_names=(),
        team_names=(),
        metadata=BreakoutLoadMetadata(
            provider="cbbd",
            season=2027,
            evaluation_time=CUTOFF,
            latest_source_game_at=None,
            cutoff_semantics=(
                "stored_observation_and_successful_audit_at_or_before_cutoff"
            ),
            coverage_policy_version=COVERAGE_POLICY_VERSION,
            query_count=2,
            source_games=0,
            source_player_rows=0,
            candidate_athletes=0,
            game_exclusion_counts=(),
            player_rows_with_unverified_provenance=0,
            player_rows_with_unverified_identity=0,
            known_quarantined_game_ids=(),
            known_partial_game_ids=(),
            recovered_game_ids=(),
            historical_availability_note=(
                "Current rows cannot reconstruct historical provider availability."
            ),
        ),
    )
    return BreakoutPipelineResult(
        status="EMPTY_VALID_COHORT",
        inputs=inputs,
        snapshot=None,
        summary=BreakoutCohortSummary(
            candidate_athletes=0,
            eligible_athletes=0,
            insufficient_athletes=0,
            excluded_data_quality_athletes=0,
            provisional_athletes=0,
            priority_eligible_athletes=0,
            scored_athletes=0,
            null_score_athletes=0,
            low_confidence_athletes=0,
            medium_confidence_athletes=0,
            high_confidence_athletes=0,
            invalid_player_observations=0,
            coverage_excluded_player_observations=0,
            minimum_score=None,
            maximum_score=None,
        ),
        load_seconds=0.01,
        calculation_seconds=0,
        total_seconds=0.01,
        failure_code="empty_prior_population",
        failure_detail="No valid rows",
    )


@pytest.fixture()
def breakout_api(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    pipeline = build_pipeline()
    calls: list[tuple[int, datetime]] = []

    def calculate(self, season: int, evaluation_cutoff: datetime):
        calls.append((season, evaluation_cutoff))
        return pipeline

    NCAABreakoutReadService.clear_cache()
    monkeypatch.setattr(settings, "breakout_demo_snapshot", False)
    monkeypatch.setattr(
        NCAABreakoutReadService,
        "latest_complete_utc_cutoff",
        staticmethod(lambda reference_time=None: CUTOFF),
    )
    monkeypatch.setattr(NCAABreakoutReadService, "_calculate_pipeline", calculate)
    yield SimpleNamespace(client=client, pipeline=pipeline, calls=calls)
    NCAABreakoutReadService.clear_cache()


def test_breakout_leaderboard_is_public_paginated_and_deterministic(
    breakout_api,
) -> None:
    client = breakout_api.client
    full_response = client.get("/ncaa/breakouts?season=2027&limit=100")

    assert full_response.status_code == 200
    full = full_response.json()
    assert full["metadata"]["methodology_version"] == METHODOLOGY_VERSION
    assert full["metadata"]["coverage_policy_version"] == COVERAGE_POLICY_VERSION
    assert full["metadata"]["snapshot_status"] == "COMPLETE"
    assert full["metadata"]["is_demo_snapshot"] is False
    assert full["metadata"]["cutoff_policy"] == "latest_completed_utc_day_only"
    assert datetime.fromisoformat(full["metadata"]["evaluation_cutoff"]) == CUTOFF
    assert datetime.fromisoformat(
        full["metadata"]["latest_source_game_at"]
    ) == max(game.start_time for game in breakout_api.pipeline.inputs.games)
    assert full["metadata"]["cohort"]["scored_athletes"] == 100
    assert full["metadata"]["known_quarantined_games"] == 1
    assert "not a probability" in full["metadata"]["score_interpretation"]
    assert full["pagination"] == {
        "total": 100,
        "limit": 100,
        "offset": 0,
        "has_more": False,
    }
    assert [item["rank"] for item in full["items"]] == sorted(
        item["rank"] for item in full["items"]
    )
    assert breakout_api.pipeline.snapshot is not None
    locked_results = {
        player.athlete_id: player
        for player in breakout_api.pipeline.snapshot.players
        if player.score is not None
    }
    for item in full["items"]:
        locked = locked_results[item["athlete_id"]]
        assert item["score"] == float(locked.score)
        assert item["rank"] == locked.rank
        assert item["tier"] == locked.tier

    first = client.get("/ncaa/breakouts?season=2027&limit=7").json()
    second = client.get(
        "/ncaa/breakouts?season=2027&limit=7&offset=7"
    ).json()
    assert [item["athlete_id"] for item in first["items"] + second["items"]] == [
        item["athlete_id"] for item in full["items"][:14]
    ]
    assert first["metadata"]["snapshot_id"] == second["metadata"]["snapshot_id"]
    assert breakout_api.calls == [(2027, CUTOFF)]


def test_demo_snapshot_uses_a_shared_cutoff_and_preserves_scoring(
    breakout_api,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = breakout_api.client
    demo_pipeline = build_pipeline(evaluation_cutoff=DEMO_CUTOFF)

    def calculate(self, season: int, evaluation_cutoff: datetime):
        breakout_api.calls.append((season, evaluation_cutoff))
        if evaluation_cutoff == DEMO_CUTOFF:
            return demo_pipeline
        return breakout_api.pipeline

    monkeypatch.setattr(NCAABreakoutReadService, "_calculate_pipeline", calculate)
    monkeypatch.setattr(settings, "breakout_demo_snapshot", True)

    leaderboard_path = "/ncaa/breakouts?season=2027"
    methodology_path = "/ncaa/breakouts/methodology?season=2027"
    leaderboard_response = client.get(leaderboard_path)
    assert leaderboard_response.status_code == 200
    leaderboard = leaderboard_response.json()
    athlete_id = leaderboard["items"][0]["athlete_id"]
    player_path = f"/ncaa/players/{athlete_id}/breakout?season=2027"
    detail_response = client.get(player_path)
    methodology_response = client.get(methodology_path)
    assert detail_response.status_code == methodology_response.status_code == 200

    latest_source_game_at = max(game.start_time for game in demo_pipeline.inputs.games)
    for metadata in (
        leaderboard["metadata"],
        detail_response.json()["metadata"],
        methodology_response.json(),
    ):
        assert metadata["is_demo_snapshot"] is True
        assert metadata["cutoff_policy"] == "fixed_demo_snapshot_utc"
        assert datetime.fromisoformat(metadata["evaluation_cutoff"]) == DEMO_CUTOFF
        assert datetime.fromisoformat(metadata["latest_source_game_at"]) == latest_source_game_at

    for path in (leaderboard_path, player_path, methodology_path):
        response = client.get(f"{path}&evaluation_cutoff=2026-12-14T12:00:00Z")
        assert response.status_code == 400

    explicit_demo_date = NCAABreakoutReadService(
        db_session,
        evaluation_cutoff=DEMO_CUTOFF,
    ).leaderboard(season=2027, limit=25, offset=0)
    assert explicit_demo_date.metadata.is_demo_snapshot is False
    assert explicit_demo_date.model_dump(mode="json")["items"] == leaderboard["items"]
    assert (
        explicit_demo_date.metadata.input_fingerprint
        == leaderboard["metadata"]["input_fingerprint"]
    )

    explicit_other_date = NCAABreakoutReadService(
        db_session,
        evaluation_cutoff=CUTOFF,
    ).methodology(season=2027)
    assert explicit_other_date.is_demo_snapshot is False
    assert explicit_other_date.evaluation_cutoff == CUTOFF
    assert breakout_api.calls == [(2027, DEMO_CUTOFF), (2027, CUTOFF)]


def test_breakout_filters_apply_after_scoring_without_changing_results(
    breakout_api,
) -> None:
    client = breakout_api.client
    unfiltered = client.get("/ncaa/breakouts?season=2027&limit=100").json()
    by_id = {item["athlete_id"]: item for item in unfiltered["items"]}

    priority = client.get(
        "/ncaa/breakouts?season=2027&eligibility_class=priority&limit=100"
    ).json()
    provisional = client.get(
        "/ncaa/breakouts?season=2027&eligibility_class=provisional&limit=100"
    ).json()
    home_team = client.get(
        f"/ncaa/breakouts?season=2027&team_id={HOME_TEAM_ID}&limit=100"
    ).json()
    low_confidence = client.get(
        "/ncaa/breakouts?season=2027&confidence=low&limit=100"
    ).json()

    expected_priority = sum(
        item["tier"] == "PRIORITY_REVIEW" for item in unfiltered["items"]
    )
    assert priority["pagination"]["total"] == expected_priority
    assert provisional["pagination"]["total"] == 1
    assert all(item["eligibility_class"] == "priority" for item in priority["items"])
    assert all(item["tier"] == "PRIORITY_REVIEW" for item in priority["items"])
    assert all(
        item["confidence"]["level"] in {"medium", "high"}
        for item in priority["items"]
    )
    assert all(
        item["eligibility_class"] == "provisional"
        for item in provisional["items"]
    )
    assert all(
        HOME_TEAM_ID in item["recent_sample"]["team_ids"]
        for item in home_team["items"]
    )
    assert all(
        item["confidence"]["level"] == "low"
        for item in low_confidence["items"]
    )
    for response in (priority, provisional, home_team, low_confidence):
        assert response["metadata"]["cohort"] == unfiltered["metadata"]["cohort"]
        assert response["metadata"]["snapshot_id"] == unfiltered["metadata"][
            "snapshot_id"
        ]
        for item in response["items"]:
            original = by_id[item["athlete_id"]]
            assert (item["rank"], item["score"], item["tier"]) == (
                original["rank"],
                original["score"],
                original["tier"],
            )


def test_breakout_detail_matches_leaderboard_and_exposes_locked_evidence(
    breakout_api,
) -> None:
    client = breakout_api.client
    leaderboard = client.get("/ncaa/breakouts?season=2027&limit=100").json()
    listed = leaderboard["items"][0]
    path = f"/ncaa/players/{listed['athlete_id']}/breakout?season=2027"

    first = client.get(path)
    second = client.get(path)

    assert first.status_code == 200
    assert first.json() == second.json()
    detail = first.json()
    assert (detail["rank"], detail["score"], detail["tier"]) == (
        listed["rank"],
        listed["score"],
        listed["tier"],
    )
    assert detail["metadata"]["snapshot_id"] == leaderboard["metadata"][
        "snapshot_id"
    ]
    assert detail["recent_sample"] == listed["recent_sample"]
    assert detail["baseline_sample"] == listed["baseline_sample"]
    assert detail["recent_statistics"]["games"] == 5
    assert detail["baseline_statistics"]["games"] == 5
    assert len(detail["metrics"]) == 7
    assert detail["persistence"]["iterations"] == 5
    assert len(detail["persistence"]["values"]) == 5
    assert detail["explanations"]
    assert detail["exclusion_counts"]["quarantined_game"] == 1
    assert any(
        "excluded rather than imputed" in limitation
        for limitation in detail["data_quality_limitations"]
    )


def test_insufficient_evidence_is_null_and_same_names_remain_distinct(
    breakout_api,
) -> None:
    client = breakout_api.client
    leaderboard = client.get("/ncaa/breakouts?season=2027&limit=100").json()
    insufficient_id = 101

    detail_response = client.get(
        f"/ncaa/players/{insufficient_id}/breakout?season=2027"
    )

    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["score_status"] == "INSUFFICIENT_EVIDENCE"
    assert detail["score"] is None
    assert detail["rank"] is None
    assert detail["tier"] is None
    assert detail["metrics"] == []
    assert detail["persistence"] is None
    assert insufficient_id not in {
        item["athlete_id"] for item in leaderboard["items"]
    }

    isaiahs = [
        item for item in leaderboard["items"] if item["display_name"] == "Isaiah Brown"
    ]
    assert {item["athlete_id"] for item in isaiahs} == {1, 2}


def test_breakout_methodology_is_frozen_and_not_a_probability(
    breakout_api,
) -> None:
    response = breakout_api.client.get(
        "/ncaa/breakouts/methodology?season=2027"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["methodology_version"] == METHODOLOGY_VERSION
    assert len(payload["metrics"]) == len(METRICS)
    assert payload["component_weights"] == {
        "improvement": 0.6,
        "current_quality": 0.3,
        "gated_opportunity": 0.1,
    }
    assert sum(metric["weight"] for metric in payload["metrics"]) == pytest.approx(1)
    assert payload["recent_games"] == 5
    assert payload["baseline_min_games"] == 3
    assert payload["minimum_reference_population"] == 100
    assert payload["public_historical_cutoffs"] == "not_available"
    assert "not a probability" in payload["score_interpretation"]
    assert "not an independently validated" in payload["research_status"]
    assert any("retrospective" in item for item in payload["limitations"])

    openapi = breakout_api.client.get("/openapi.json").json()
    parameters = openapi["paths"]["/ncaa/breakouts"]["get"]["parameters"]
    assert not {
        parameter["name"]
        for parameter in parameters
        if "cutoff" in parameter["name"] or "as_of" in parameter["name"]
    }


@pytest.mark.parametrize(
    ("path", "status_code", "detail"),
    [
        ("/ncaa/breakouts?season=2025", 400, "Unsupported NCAA season 2025"),
        ("/ncaa/breakouts?season=2027&limit=0", 422, None),
        ("/ncaa/breakouts?season=2027&limit=101", 422, None),
        ("/ncaa/breakouts?season=2027&offset=10001", 422, None),
        ("/ncaa/breakouts?season=2027&team_id=0", 422, None),
        ("/ncaa/breakouts?season=2027&eligibility_class=elite", 422, None),
        ("/ncaa/breakouts?season=2027&confidence=unknown", 422, None),
        (
            "/ncaa/breakouts?season=2027&evaluation_cutoff=2026-01-01T00:00:00Z",
            400,
            "historical evaluation cutoffs are unavailable",
        ),
        ("/ncaa/players/0/breakout?season=2027", 400, "must be positive"),
        ("/ncaa/players/not-an-id/breakout?season=2027", 422, None),
        ("/ncaa/players/99999/breakout?season=2027", 404, "no breakout data"),
    ],
)
def test_invalid_breakout_requests_return_clear_errors(
    breakout_api,
    path: str,
    status_code: int,
    detail: str | None,
) -> None:
    response = breakout_api.client.get(path)

    assert response.status_code == status_code
    if detail is not None:
        assert detail in response.json()["detail"]


def test_empty_cohort_is_safe_and_does_not_fabricate_scores(
    breakout_api,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty = build_empty_pipeline()
    known_candidate = replace(
        empty,
        inputs=replace(
            empty.inputs,
            athlete_names=(AthleteDisplayName(1, "Known Candidate"),),
            metadata=replace(
                empty.inputs.metadata,
                candidate_athletes=1,
            ),
        ),
        summary=replace(
            empty.summary,
            candidate_athletes=1,
            insufficient_athletes=1,
            null_score_athletes=1,
        ),
    )
    NCAABreakoutReadService.clear_cache()
    monkeypatch.setattr(
        NCAABreakoutReadService,
        "_calculate_pipeline",
        lambda self, season, evaluation_cutoff: known_candidate,
    )

    response = breakout_api.client.get("/ncaa/breakouts?season=2027")

    assert response.status_code == 200
    payload = response.json()
    assert payload["items"] == []
    assert payload["pagination"]["total"] == 0
    assert payload["metadata"]["pipeline_status"] == "EMPTY_VALID_COHORT"
    assert payload["metadata"]["snapshot_id"] is None
    assert payload["metadata"]["cohort"]["minimum_score"] is None
    assert (
        breakout_api.client.get("/ncaa/players/1/breakout?season=2027").status_code
        == 503
    )
    assert (
        breakout_api.client.get("/ncaa/players/999/breakout?season=2027").status_code
        == 404
    )


def test_insufficient_reference_population_returns_null_player_scores(
    breakout_api,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    small = build_pipeline(eligible_athletes=2, include_insufficient=False)
    assert small.snapshot is not None
    assert small.snapshot.metadata.snapshot_status == "INSUFFICIENT_POPULATION"
    NCAABreakoutReadService.clear_cache()
    monkeypatch.setattr(
        NCAABreakoutReadService,
        "_calculate_pipeline",
        lambda self, season, evaluation_cutoff: small,
    )

    leaderboard = breakout_api.client.get("/ncaa/breakouts?season=2027").json()
    detail = breakout_api.client.get(
        "/ncaa/players/1/breakout?season=2027"
    ).json()

    assert leaderboard["items"] == []
    assert leaderboard["metadata"]["snapshot_status"] == "INSUFFICIENT_POPULATION"
    assert leaderboard["metadata"]["cohort"]["scored_athletes"] == 0
    assert detail["score_status"] == "INSUFFICIENT_POPULATION"
    assert detail["score"] is None
    assert detail["rank"] is None


def test_breakout_cache_reuses_one_full_cohort_across_all_routes(
    breakout_api,
) -> None:
    client = breakout_api.client
    assert client.get("/ncaa/breakouts?season=2027").status_code == 200
    athlete_id = client.get("/ncaa/breakouts?season=2027").json()["items"][0][
        "athlete_id"
    ]
    assert (
        client.get(f"/ncaa/players/{athlete_id}/breakout?season=2027").status_code
        == 200
    )
    assert (
        client.get("/ncaa/breakouts/methodology?season=2027").status_code == 200
    )
    assert client.get(
        "/ncaa/breakouts?season=2027&eligibility_class=provisional"
    ).status_code == 200
    assert breakout_api.calls == [(2027, CUTOFF)]


def test_breakout_cache_isolated_by_season_and_exact_cutoff(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = build_pipeline()
    calls: list[tuple[int, datetime]] = []

    def calculate(self, season, evaluation_cutoff):
        calls.append((season, evaluation_cutoff))
        return pipeline

    NCAABreakoutReadService.clear_cache()
    monkeypatch.setattr(NCAABreakoutReadService, "_calculate_pipeline", calculate)
    first = NCAABreakoutReadService(db_session, evaluation_cutoff=CUTOFF)
    later_cutoff = CUTOFF + timedelta(days=1)
    second = NCAABreakoutReadService(
        db_session,
        evaluation_cutoff=later_cutoff,
    )

    first.methodology(season=2027)
    first.methodology(season=2027)
    first.methodology(season=2026)
    second.methodology(season=2027)

    assert calls == [
        (2027, CUTOFF),
        (2026, CUTOFF),
        (2027, later_cutoff),
    ]
    NCAABreakoutReadService.clear_cache()


def test_breakout_cache_refreshes_at_ttl_without_serving_failed_refresh(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = build_pipeline()
    clock = iter((0.0, 59.999, 60.0, 61.0))
    calls = 0

    def calculate(self, season, evaluation_cutoff):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OperationalError(
                "SELECT unavailable",
                {},
                RuntimeError("temporary database failure"),
            )
        return pipeline

    NCAABreakoutReadService.clear_cache()
    monkeypatch.setattr(
        "app.services.ncaa_breakout_discovery.monotonic",
        lambda: next(clock),
    )
    monkeypatch.setattr(NCAABreakoutReadService, "_calculate_pipeline", calculate)
    service = NCAABreakoutReadService(db_session, evaluation_cutoff=CUTOFF)

    service.methodology(season=2027)
    service.methodology(season=2027)
    with pytest.raises(BreakoutReadUnavailable):
        service.methodology(season=2027)
    recovered = service.methodology(season=2027)

    assert recovered.methodology_version == METHODOLOGY_VERSION
    assert calls == 3
    NCAABreakoutReadService.clear_cache()


def test_mutating_response_models_cannot_change_cached_breakout_results(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = build_pipeline()
    NCAABreakoutReadService.clear_cache()
    monkeypatch.setattr(
        NCAABreakoutReadService,
        "_calculate_pipeline",
        lambda self, season, evaluation_cutoff: pipeline,
    )
    service = NCAABreakoutReadService(db_session, evaluation_cutoff=CUTOFF)
    first = service.leaderboard(season=2027, limit=25, offset=0)
    original_score = first.items[0].score
    original_athlete_id = first.items[0].athlete_id

    first.items[0].score = 0
    first.items.clear()
    second = service.leaderboard(season=2027, limit=25, offset=0)

    assert second.items[0].athlete_id == original_athlete_id
    assert second.items[0].score == original_score
    NCAABreakoutReadService.clear_cache()


def test_database_failure_is_sanitized(
    breakout_api,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    NCAABreakoutReadService.clear_cache()

    def fail(self, season, evaluation_cutoff):
        raise OperationalError(
            "SELECT secret FROM /private/internal/path",
            {},
            RuntimeError("password=do-not-leak"),
        )

    monkeypatch.setattr(NCAABreakoutReadService, "_calculate_pipeline", fail)
    response = breakout_api.client.get("/ncaa/breakouts?season=2027")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Breakout data is temporarily unavailable"
    }
    serialized = response.text
    assert "secret" not in serialized
    assert "private/internal" not in serialized
    assert "password" not in serialized


def test_real_empty_route_uses_two_selects_and_performs_no_writes_or_provider_calls(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    NCAABreakoutReadService.clear_cache()
    engine = db_session.get_bind()
    before = (
        db_session.scalar(select(func.count()).select_from(NCAAGame)),
        db_session.scalar(select(func.count()).select_from(NCAAPlayerGameStat)),
    )
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    def provider_bomb(*_args, **_kwargs):
        raise AssertionError("breakout API must not call CBBD")

    monkeypatch.setattr(CollegeBasketballDataClient, "_get", provider_bomb)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        first = client.get("/ncaa/breakouts?season=2027")
        second = client.get("/ncaa/breakouts?season=2027")
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert first.status_code == 200
    assert first.json()["metadata"]["pipeline_status"] == "EMPTY_VALID_COHORT"
    assert second.json() == first.json()
    assert statements == ["SELECT", "SELECT"]
    after = (
        db_session.scalar(select(func.count()).select_from(NCAAGame)),
        db_session.scalar(select(func.count()).select_from(NCAAPlayerGameStat)),
    )
    assert after == before
    assert not db_session.new
    assert not db_session.dirty
    assert not db_session.deleted
    NCAABreakoutReadService.clear_cache()
