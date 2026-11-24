from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    NCAAAthlete,
    NCAADataSyncRun,
    NCAAExternalPlayerIdentity,
    NCAAGame,
    NCAAPlayerGameStat,
    NCAASeason,
    NCAASyncDiscrepancy,
    NCAATeam,
    NCAATeamSeason,
)
from app.services.ncaa_game_sync import (
    NCAAGameSynchronizationService,
    UTCDateWindow,
    build_utc_windows,
)
from scripts.sync_ncaa_games import main as game_sync_main


START = datetime(2026, 11, 1, tzinfo=UTC)
END = datetime(2026, 11, 14, 23, 59, 59, 999000, tzinfo=UTC)
GAME_TIME = datetime(2026, 11, 5, 1, tzinfo=UTC)


class FakeGameClient:
    def __init__(self) -> None:
        self.request_count = 0
        self.games = [_game_payload()]
        self.boxes = [_box_payload(10, 99, True), _box_payload(99, 10, False)]
        self.fail_player_stats = False

    def get_games(self, _season, *, start_date, end_date):
        self.request_count += 1
        assert start_date <= end_date
        return deepcopy(self.games)

    def get_game_player_stats(self, _season, *, start_date, end_date):
        self.request_count += 1
        assert start_date <= end_date
        if self.fail_player_stats:
            raise RuntimeError("controlled player-box failure")
        return deepcopy(self.boxes)


def test_utc_windows_are_inclusive_non_overlapping_and_deterministic() -> None:
    windows = build_utc_windows(START, END, window_days=7)

    assert windows == (
        UTCDateWindow(
            START,
            datetime(2026, 11, 7, 23, 59, 59, 999000, tzinfo=UTC),
        ),
        UTCDateWindow(
            datetime(2026, 11, 8, tzinfo=UTC),
            END,
        ),
    )
    assert windows[0].end + timedelta(milliseconds=1) == windows[1].start


def test_game_sync_command_rejects_invalid_range_and_request_budget_preflight() -> None:
    assert game_sync_main(
        [
            "--season",
            "2027",
            "--start-date",
            "2026-11-02",
            "--end-date",
            "2026-11-01",
            "--dry-run",
        ]
    ) == 2
    assert game_sync_main(
        [
            "--season",
            "2027",
            "--start-date",
            "2026-11-01",
            "--end-date",
            "2026-11-30",
            "--dry-run",
            "--max-requests",
            "2",
        ]
    ) == 2


def test_game_sync_retains_non_d1_opponent_and_is_idempotent(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    client.games[0]["homeTeam"] = "Provider Alias"
    client.boxes[0]["team"] = "Provider Alias"
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    first = service.sync_range(
        2027, start=START, end=END, dry_run=False, force=True
    )
    second = service.sync_range(
        2027, start=START, end=END, dry_run=False, force=True
    )

    assert first.games_created == 1
    assert first.player_rows_created == 2
    assert second.games_created == 0
    assert second.player_rows_created == 0
    assert second.games_unchanged == 1
    assert second.player_rows_unchanged == 2
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 1
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 2
    opponent = db_session.scalar(
        select(NCAATeam).where(NCAATeam.provider_team_id == "99")
    )
    assert opponent is not None
    membership = db_session.scalar(
        select(NCAATeamSeason).where(NCAATeamSeason.team_id == opponent.id)
    )
    assert membership is not None and membership.is_division_i is False
    assert "non_division_i_opponent" in first.discrepancy_counts
    assert db_session.scalar(
        select(func.count(NCAASyncDiscrepancy.id))
    ) == 2
    division_i_team = db_session.scalar(
        select(NCAATeam).where(NCAATeam.provider_team_id == "10")
    )
    assert division_i_team is not None
    assert division_i_team.school == "Alpha"
    assert division_i_team.last_sync_run_id is None


def test_provider_corrections_update_without_deleting_omitted_player_rows(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    client.boxes[0]["players"].append(_player_payload(102, "Second Player"))
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_range(2027, start=START, end=END, force=True)

    client.games[0]["homePoints"] = 81
    client.boxes[0]["players"][0]["points"] = 21
    client.boxes[0]["players"] = client.boxes[0]["players"][:1]
    corrected = service.sync_range(2027, start=START, end=END, force=True)

    assert corrected.games_updated == 1
    assert corrected.player_rows_updated == 1
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 3
    assert "historical_player_row_omitted" in corrected.discrepancy_counts
    game = db_session.scalar(select(NCAAGame))
    assert game is not None and game.home_score == 81

    client.games = []
    client.boxes = []
    omitted = service.sync_range(2027, start=START, end=END, force=True)

    assert db_session.scalar(select(func.count(NCAAGame.id))) == 1
    assert "historical_game_omitted" in omitted.discrepancy_counts


def test_participant_correction_reports_and_preserves_historical_player_rows(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_range(2027, start=START, end=END, force=True)
    _correct_away_participant(client, 98)

    corrected = service.sync_range(2027, start=START, end=END, force=True)
    repeated = service.sync_range(2027, start=START, end=END, force=True)

    for summary in (corrected, repeated):
        stale_rows = [
            row
            for row in summary.discrepancies
            if row.code == "historical_player_row_nonparticipant"
        ]
        assert len(stale_rows) == 1
        assert stale_rows[0].provider_game_id == "500"
        assert stale_rows[0].provider_team_id == "99"
        assert stale_rows[0].provider_player_id == "101"
        assert dict(stale_rows[0].details)["current_provider_team_ids"] == "10,98"

    assert corrected.games_updated == 1
    assert corrected.player_rows_created == 1
    assert repeated.games_unchanged == 1
    assert repeated.player_rows_created == 0
    assert repeated.player_rows_unchanged == 2
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 3
    historical_team = db_session.scalar(
        select(NCAATeam).where(NCAATeam.provider_team_id == "99")
    )
    historical_identity = db_session.scalar(
        select(NCAAExternalPlayerIdentity).where(
            NCAAExternalPlayerIdentity.provider_player_id == "101"
        )
    )
    assert historical_team is not None
    assert historical_identity is not None
    assert db_session.scalar(
        select(func.count(NCAAPlayerGameStat.id)).where(
            NCAAPlayerGameStat.team_id == historical_team.id,
            NCAAPlayerGameStat.athlete_id == historical_identity.athlete_id,
        )
    ) == 1


def test_participant_correction_dry_run_reports_but_rolls_back(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_range(2027, start=START, end=END, force=True)
    _correct_away_participant(client, 98)

    summary = service.sync_range(
        2027, start=START, end=END, dry_run=True, force=True
    )

    assert "historical_player_row_nonparticipant" in summary.discrepancy_counts
    game = db_session.scalar(select(NCAAGame))
    assert game is not None
    away_team = db_session.get(NCAATeam, game.away_team_id)
    assert away_team is not None and away_team.provider_team_id == "99"
    assert db_session.scalar(
        select(func.count(NCAATeam.id)).where(NCAATeam.provider_team_id == "98")
    ) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 2


def test_cross_season_game_conflict_creates_no_supporting_records(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    historical_season = NCAASeason(
        ending_year=2026,
        label="2025-26",
        is_current=False,
    )
    historical_home = NCAATeam(
        provider="cbbd",
        provider_team_id="20",
        school="Historical Home",
    )
    historical_away = NCAATeam(
        provider="cbbd",
        provider_team_id="21",
        school="Historical Away",
    )
    db_session.add_all([historical_season, historical_home, historical_away])
    db_session.flush()
    historical_game = NCAAGame(
        provider="cbbd",
        provider_game_id="500",
        provider_source_id="historical-source",
        season_id=historical_season.id,
        home_team_id=historical_home.id,
        away_team_id=historical_away.id,
        start_date=datetime(2025, 11, 5, 1, tzinfo=UTC),
        season_type="regular",
        status="final",
    )
    db_session.add(historical_game)
    db_session.commit()
    initial_team_count = db_session.scalar(select(func.count(NCAATeam.id)))
    initial_membership_count = db_session.scalar(
        select(func.count(NCAATeamSeason.id))
    )
    client = FakeGameClient()
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    assert "game_season_identity_conflict" in summary.discrepancy_counts
    assert summary.supporting_records_created == 0
    assert db_session.scalar(select(func.count(NCAATeam.id))) == initial_team_count
    assert (
        db_session.scalar(select(func.count(NCAATeamSeason.id)))
        == initial_membership_count
    )
    assert db_session.scalar(
        select(func.count(NCAATeam.id)).where(NCAATeam.provider_team_id == "99")
    ) == 0
    stored_game = db_session.scalar(
        select(NCAAGame).where(NCAAGame.provider_game_id == "500")
    )
    assert stored_game is not None
    assert stored_game.season_id == historical_season.id
    assert stored_game.home_team_id == historical_home.id
    assert stored_game.away_team_id == historical_away.id
    assert db_session.scalar(select(func.count(NCAAAthlete.id))) == 0


def test_game_and_box_dates_use_inclusive_window_boundaries(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    boundary = START.isoformat().replace("+00:00", "Z")
    client.games[0]["startDate"] = boundary
    for box in client.boxes:
        box["startDate"] = boundary
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    assert summary.games_created == 1
    assert summary.player_rows_created == 2


def test_duplicate_and_unresolved_records_are_quarantined(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    conflicting = deepcopy(client.games[0])
    conflicting["homePoints"] = 999
    client.games.append(conflicting)
    client.boxes[0]["players"].append(deepcopy(client.boxes[0]["players"][0]))
    client.boxes[1]["players"][0].pop("athleteId")
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert "conflicting_duplicate_game" in summary.discrepancy_counts
    assert "invalid_player_record" in summary.discrepancy_counts
    assert "unmatched_box_game" in summary.discrepancy_counts


def test_invalid_player_is_quarantined_without_discarding_valid_teammates(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    invalid_player = _player_payload(102, "Missing Identity")
    invalid_player.pop("athleteId")
    client.boxes[0]["players"].append(invalid_player)
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    assert summary.player_rows_received == 3
    assert summary.player_rows_created == 2
    assert "invalid_player_record" in summary.discrepancy_counts
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 2


def test_identical_duplicate_player_rows_are_deduplicated(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    client.boxes[0]["players"].append(deepcopy(client.boxes[0]["players"][0]))
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 2
    assert "duplicate_player_deduplicated" in summary.discrepancy_counts


def test_canonical_game_stat_collisions_are_order_independent_and_quarantined(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    athlete = _seed_dual_alias_athlete(db_session, name="Deion Ware")
    client = FakeGameClient()
    aliases = [
        _aliased_player_payload(700, "deion-700", "Deion Ware", points=20),
        _aliased_player_payload(701, "deion-701", "Deion Ware", points=20),
    ]
    client.boxes[0]["players"] = aliases
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    first = service.sync_range(2027, start=START, end=END, force=True)
    client.boxes[0]["players"].reverse()
    second = service.sync_range(2027, start=START, end=END, force=True)

    canonical_stat = db_session.scalar(
        select(NCAAPlayerGameStat).where(
            NCAAPlayerGameStat.athlete_id == athlete.id
        )
    )
    assert canonical_stat is not None and canonical_stat.points == 20
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 2
    for summary in (first, second):
        assert summary.player_rows_received == 3
        assert summary.discrepancy_counts[
            "canonical_game_stat_collision_deduplicated"
        ] == 1
        collision = next(
            row
            for row in summary.discrepancies
            if row.code == "canonical_game_stat_collision_deduplicated"
        )
        evidence = dict(collision.details)
        assert evidence["incoming_rows"] == "2"
        assert evidence["committed_rows"] == "1"
        assert "deion-700" in evidence["provider_identifiers"]
        assert "deion-701" in evidence["provider_identifiers"]

    persisted_identical = db_session.scalars(
        select(NCAASyncDiscrepancy).where(
            NCAASyncDiscrepancy.code
            == "canonical_game_stat_collision_deduplicated"
        )
    ).all()
    assert len(persisted_identical) == 2
    assert all(
        "deion-700" in row.evidence["provider_identifiers"]
        and "deion-701" in row.evidence["provider_identifiers"]
        for row in persisted_identical
    )

    conflicting = [
        _aliased_player_payload(700, "deion-700", "First Mutation", points=31),
        _aliased_player_payload(701, "deion-701", "Second Mutation", points=32),
    ]
    client.boxes[0]["players"] = conflicting
    persisted_before_dry_run = db_session.scalar(
        select(func.count(NCAASyncDiscrepancy.id)).where(
            NCAASyncDiscrepancy.code
            == "canonical_game_stat_collision_quarantined"
        )
    )
    dry_run = service.sync_range(
        2027,
        start=START,
        end=END,
        dry_run=True,
        force=True,
    )
    db_session.refresh(canonical_stat)
    db_session.refresh(athlete)
    assert canonical_stat.points == 20
    assert athlete.display_name == "Deion Ware"
    assert dry_run.discrepancy_counts[
        "canonical_game_stat_collision_quarantined"
    ] == 1
    assert db_session.scalar(
        select(func.count(NCAASyncDiscrepancy.id)).where(
            NCAASyncDiscrepancy.code
            == "canonical_game_stat_collision_quarantined"
        )
    ) == persisted_before_dry_run

    execute = service.sync_range(2027, start=START, end=END, force=True)
    client.boxes[0]["players"].reverse()
    reversed_execute = service.sync_range(
        2027, start=START, end=END, force=True
    )
    db_session.refresh(canonical_stat)
    db_session.refresh(athlete)
    assert canonical_stat.points == 20
    assert athlete.display_name == "Deion Ware"
    for summary in (execute, reversed_execute):
        assert summary.discrepancy_counts[
            "canonical_game_stat_collision_quarantined"
        ] == 1


def test_conflicting_provider_duplicates_taint_all_canonical_aliases(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    athlete = _seed_dual_alias_athlete(db_session, name="Deion Ware")
    client = FakeGameClient()
    client.boxes[0]["players"] = [
        _aliased_player_payload(700, "deion-700", "Deion Ware", points=20)
    ]
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_range(2027, start=START, end=END, force=True)
    stored = db_session.scalar(
        select(NCAAPlayerGameStat).where(
            NCAAPlayerGameStat.athlete_id == athlete.id
        )
    )
    assert stored is not None and stored.points == 20

    rows = [
        _aliased_player_payload(700, "deion-700", "Deion Ware", points=31),
        _aliased_player_payload(700, "deion-700", "Deion Ware", points=32),
        _aliased_player_payload(701, "deion-701", "Deion Ware", points=40),
    ]
    client.boxes[0]["players"] = rows
    first = service.sync_range(2027, start=START, end=END, force=True)
    client.boxes[0]["players"] = list(reversed(rows))
    second = service.sync_range(2027, start=START, end=END, force=True)

    db_session.refresh(stored)
    assert stored.points == 20
    assert first.discrepancy_counts == second.discrepancy_counts
    assert (
        first.player_rows_created,
        first.player_rows_updated,
        first.player_rows_unchanged,
    ) == (
        second.player_rows_created,
        second.player_rows_updated,
        second.player_rows_unchanged,
    )
    for summary in (first, second):
        assert summary.discrepancy_counts[
            "conflicting_duplicate_player"
        ] == 1
        assert summary.discrepancy_counts[
            "canonical_game_stat_collision_quarantined"
        ] == 1
        assert "historical_player_row_omitted" not in summary.discrepancy_counts
        collision = next(
            row
            for row in summary.discrepancies
            if row.code == "canonical_game_stat_collision_quarantined"
        )
        evidence = dict(collision.details)
        assert evidence["incoming_rows"] == "3"
        assert evidence["committed_rows"] == "0"
        assert '"provider_player_id":"700"' in evidence[
            "provider_identifiers"
        ]
        assert '"provider_player_id":"701"' in evidence[
            "provider_identifiers"
        ]
        assert "deion-700" in evidence["provider_identifiers"]
        assert "deion-701" in evidence["provider_identifiers"]


def test_conflicting_provider_and_source_identities_are_quarantined(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    provider_athlete = NCAAAthlete(display_name="Provider Athlete")
    source_athlete = NCAAAthlete(display_name="Source Athlete")
    db_session.add_all([provider_athlete, source_athlete])
    db_session.flush()
    db_session.add_all(
        [
            NCAAExternalPlayerIdentity(
                athlete_id=provider_athlete.id,
                provider="cbbd",
                provider_player_id="100",
                provider_source_id="provider-source",
            ),
            NCAAExternalPlayerIdentity(
                athlete_id=source_athlete.id,
                provider="cbbd",
                provider_player_id="different-player",
                provider_source_id="source-100",
            ),
        ]
    )
    db_session.commit()
    client = FakeGameClient()
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    assert "athlete_identity_conflict" in summary.discrepancy_counts
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 1


def test_changed_non_null_athlete_source_id_is_quarantined_and_preserved(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    identity = _seed_external_identity(
        db_session,
        provider_player_id="100",
        provider_source_id="stored-source-100",
    )
    client = FakeGameClient()
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    conflicts = [
        row
        for row in summary.discrepancies
        if row.code == "athlete_identity_conflict"
        and row.provider_player_id == "100"
    ]
    assert len(conflicts) == 1
    db_session.refresh(identity)
    assert identity.provider_source_id == "stored-source-100"
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 1


def test_existing_null_athlete_source_id_is_filled_normally(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    identity = _seed_external_identity(
        db_session,
        provider_player_id="100",
        provider_source_id=None,
    )
    client = FakeGameClient()
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    db_session.refresh(identity)
    assert identity.provider_source_id == "source-100"
    assert "athlete_identity_conflict" not in summary.discrepancy_counts
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 2


def test_incomplete_final_game_boxes_are_reported_without_invented_rows(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    client.boxes = client.boxes[:1]
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(2027, start=START, end=END, force=True)

    assert "missing_final_game_box" in summary.discrepancy_counts
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 1


def test_populated_final_game_boxes_are_not_quarantined(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()

    summary = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    ).sync_range(2027, start=START, end=END, force=True)

    assert "empty_final_game_boxes_quarantined" not in summary.discrepancy_counts
    assert summary.games_created == 1
    assert summary.player_rows_created == 2
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 1
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 2


def test_empty_final_game_boxes_quarantine_only_the_affected_game(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_range(2027, start=START, end=END, force=True)
    stored_game = db_session.scalar(
        select(NCAAGame).where(NCAAGame.provider_game_id == "500")
    )
    assert stored_game is not None
    stored_stat_ids = tuple(
        db_session.scalars(
            select(NCAAPlayerGameStat.id)
            .where(NCAAPlayerGameStat.game_id == stored_game.id)
            .order_by(NCAAPlayerGameStat.id)
        )
    )

    client.games[0]["homePoints"] = 999
    for box in client.boxes:
        box["players"] = []
    _append_valid_game(client, 501)

    summary = service.sync_range(2027, start=START, end=END, force=True)
    quarantine = [
        row
        for row in summary.discrepancies
        if row.code == "empty_final_game_boxes_quarantined"
    ]

    assert summary.games_created == 1
    assert summary.games_updated == 0
    assert summary.player_rows_created == 2
    assert len(quarantine) == 1
    assert quarantine[0].severity == "error"
    assert quarantine[0].dataset == "coverage"
    assert quarantine[0].provider_game_id == "500"
    assert dict(quarantine[0].details) == {
        "committed_game_rows": "0",
        "committed_player_rows": "0",
        "empty_team_boxes": "2",
        "provider_team_ids": '["10","99"]',
        "quarantined_game": "true",
    }
    assert "historical_game_omitted" not in summary.discrepancy_counts
    assert "historical_player_row_omitted" not in summary.discrepancy_counts
    assert "unmatched_box_game" not in summary.discrepancy_counts

    db_session.refresh(stored_game)
    assert stored_game.home_score == 80
    assert tuple(
        db_session.scalars(
            select(NCAAPlayerGameStat.id)
            .where(NCAAPlayerGameStat.game_id == stored_game.id)
            .order_by(NCAAPlayerGameStat.id)
        )
    ) == stored_stat_ids
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 2
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 4

    client.boxes.reverse()
    repeated = service.sync_range(2027, start=START, end=END, force=True)
    repeated_quarantine = [
        row
        for row in repeated.discrepancies
        if row.code == "empty_final_game_boxes_quarantined"
    ]
    assert repeated_quarantine == quarantine
    assert repeated.games_unchanged == 1
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 2
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 4


def test_empty_final_game_box_quarantine_dry_run_rolls_back_unrelated_game(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    initial_teams = db_session.scalar(select(func.count(NCAATeam.id)))
    client = FakeGameClient()
    for box in client.boxes:
        box["players"] = []
    _append_valid_game(client, 501)

    summary = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    ).sync_range(
        2027,
        start=START,
        end=END,
        dry_run=True,
        force=True,
    )

    assert summary.games_received == 2
    assert summary.player_rows_received == 2
    assert summary.games_created == 1
    assert summary.player_rows_created == 2
    assert summary.discrepancy_counts[
        "empty_final_game_boxes_quarantined"
    ] == 1
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0
    assert db_session.scalar(select(func.count(NCAADataSyncRun.id))) == 0
    assert db_session.scalar(select(func.count(NCAASyncDiscrepancy.id))) == 0
    assert db_session.scalar(select(func.count(NCAATeam.id))) == initial_teams


def test_capped_window_is_split_before_any_data_is_applied(
    db_session: Session,
) -> None:
    _seed_directory(db_session)

    class SplittingClient(FakeGameClient):
        def get_games(self, season, *, start_date, end_date):
            self.request_count += 1
            if end_date - start_date > timedelta(days=1):
                return [{"id": 1}, {"id": 2}]
            return []

        def get_game_player_stats(self, season, *, start_date, end_date):
            self.request_count += 1
            return []

    client = SplittingClient()
    service = NCAAGameSynchronizationService(
        db_session,
        client,
        min_refresh_minutes=0,
        game_response_limit=2,
        minimum_window=timedelta(hours=1),
    )

    summary = service.sync_range(
        2027,
        start=START,
        end=datetime(2026, 11, 2, 23, 59, 59, 999000, tzinfo=UTC),
        window_days=2,
        force=True,
    )

    assert summary.split_windows >= 1
    assert summary.applied_windows >= 2
    assert summary.provider_requests > 2
    assert "response_cap_reached" in summary.discrepancy_counts
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(
        select(func.count(NCAADataSyncRun.id)).where(
            NCAADataSyncRun.status == "failed"
        )
    ) >= 1
    assert db_session.scalar(
        select(func.count(NCAASyncDiscrepancy.id)).where(
            NCAASyncDiscrepancy.code == "response_cap_reached"
        )
    ) >= 1


def test_player_box_cap_uses_distinct_game_ids_and_splits_window(
    db_session: Session,
) -> None:
    _seed_directory(db_session)

    class PlayerCapClient(FakeGameClient):
        def get_games(self, season, *, start_date, end_date):
            self.request_count += 1
            return []

        def get_game_player_stats(self, season, *, start_date, end_date):
            self.request_count += 1
            if end_date - start_date > timedelta(days=1):
                return [{"gameId": 1}, {"gameId": 2}]
            return []

    client = PlayerCapClient()
    service = NCAAGameSynchronizationService(
        db_session,
        client,
        min_refresh_minutes=0,
        player_game_response_limit=2,
        minimum_window=timedelta(hours=1),
    )

    summary = service.sync_range(
        2027,
        start=START,
        end=datetime(2026, 11, 2, 23, 59, 59, 999000, tzinfo=UTC),
        window_days=2,
        force=True,
    )

    assert summary.split_windows >= 1
    assert summary.provider_requests > 2
    assert "response_cap_reached" in summary.discrepancy_counts


def test_failed_player_fetch_rolls_back_window_and_retains_failed_audit(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    client = FakeGameClient()
    client.fail_player_stats = True
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    with pytest.raises(RuntimeError, match="controlled player-box failure"):
        service.sync_range(2027, start=START, end=END, force=True)

    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    failed = db_session.scalar(
        select(NCAADataSyncRun).where(NCAADataSyncRun.status == "failed")
    )
    assert failed is not None
    assert failed.request_count == 2
    assert "controlled player-box failure" in (failed.error_message or "")


def test_dry_run_validates_without_persisting_any_ncaa_records(
    db_session: Session,
) -> None:
    _seed_directory(db_session)
    initial_teams = db_session.scalar(select(func.count(NCAATeam.id)))
    client = FakeGameClient()
    service = NCAAGameSynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summary = service.sync_range(
        2027, start=START, end=END, dry_run=True, force=True
    )

    assert summary.dry_run is True
    assert summary.games_created == 1
    assert summary.player_rows_created == 2
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0
    assert db_session.scalar(select(func.count(NCAADataSyncRun.id))) == 0
    assert db_session.scalar(
        select(func.count(NCAASyncDiscrepancy.id))
    ) == 0
    assert db_session.scalar(select(func.count(NCAATeam.id))) == initial_teams


def _seed_directory(session: Session) -> None:
    season = NCAASeason(ending_year=2027, label="2026-27", is_current=True)
    team = NCAATeam(
        provider="cbbd",
        provider_team_id="10",
        school="Alpha",
        display_name="Alpha",
    )
    session.add_all([season, team])
    session.flush()
    session.add(
        NCAATeamSeason(
            season_id=season.id,
            team_id=team.id,
            is_division_i=True,
        )
    )
    session.commit()


def _seed_external_identity(
    session: Session,
    *,
    provider_player_id: str,
    provider_source_id: str | None,
) -> NCAAExternalPlayerIdentity:
    athlete = NCAAAthlete(display_name=f"Player {provider_player_id}")
    session.add(athlete)
    session.flush()
    identity = NCAAExternalPlayerIdentity(
        athlete_id=athlete.id,
        provider="cbbd",
        provider_player_id=provider_player_id,
        provider_source_id=provider_source_id,
    )
    session.add(identity)
    session.commit()
    return identity


def _seed_dual_alias_athlete(
    session: Session,
    *,
    name: str,
) -> NCAAAthlete:
    athlete = NCAAAthlete(display_name=name)
    session.add(athlete)
    session.flush()
    session.add_all(
        [
            NCAAExternalPlayerIdentity(
                athlete_id=athlete.id,
                provider="cbbd",
                provider_player_id="700",
                provider_source_id="deion-700",
            ),
            NCAAExternalPlayerIdentity(
                athlete_id=athlete.id,
                provider="cbbd",
                provider_player_id="701",
                provider_source_id="deion-701",
            ),
        ]
    )
    session.commit()
    return athlete


def _correct_away_participant(client: FakeGameClient, team_id: int) -> None:
    client.games[0]["awayTeamId"] = team_id
    client.games[0]["awayTeam"] = f"Corrected Opponent {team_id}"
    client.boxes = [
        _box_payload(10, team_id, True),
        _box_payload(team_id, 10, False),
    ]


def _append_valid_game(client: FakeGameClient, game_id: int) -> None:
    start = GAME_TIME + timedelta(hours=1)
    game = deepcopy(_game_payload())
    game.update(
        id=game_id,
        sourceId=f"game-source-{game_id}",
        startDate=start.isoformat().replace("+00:00", "Z"),
    )
    boxes = [
        _box_payload(10, 99, True),
        _box_payload(99, 10, False),
    ]
    for box in boxes:
        box["gameId"] = game_id
        box["startDate"] = start.isoformat().replace("+00:00", "Z")
    client.games.append(game)
    client.boxes.extend(boxes)


def _game_payload() -> dict:
    return {
        "id": 500,
        "sourceId": "game-source-500",
        "season": 2027,
        "seasonType": "regular",
        "startDate": GAME_TIME.isoformat().replace("+00:00", "Z"),
        "status": "final",
        "neutralSite": False,
        "conferenceGame": False,
        "homeTeamId": 10,
        "homeTeam": "Alpha",
        "homePoints": 80,
        "awayTeamId": 99,
        "awayTeam": "Non-D1 College",
        "awayPoints": 70,
    }


def _box_payload(team_id: int, opponent_id: int, is_home: bool) -> dict:
    name = "Alpha" if team_id == 10 else "Non-D1 College"
    opponent = "Alpha" if opponent_id == 10 else "Non-D1 College"
    athlete_id = 100 if team_id == 10 else 101
    return {
        "gameId": 500,
        "season": 2027,
        "seasonType": "regular",
        "startDate": GAME_TIME.isoformat().replace("+00:00", "Z"),
        "teamId": team_id,
        "team": name,
        "opponentId": opponent_id,
        "opponent": opponent,
        "isHome": is_home,
        "players": [_player_payload(athlete_id, f"Player {athlete_id}")],
    }


def _player_payload(athlete_id: int, name: str) -> dict:
    return {
        "athleteId": athlete_id,
        "athleteSourceId": f"source-{athlete_id}",
        "name": name,
        "position": "G",
        "starter": True,
        "ejected": False,
        "minutes": 30.5,
        "points": 20,
        "rebounds": {"total": 5, "offensive": 1, "defensive": 4},
        "assists": 4,
        "steals": 1,
        "blocks": 0,
        "turnovers": 2,
        "fouls": 2,
        "fieldGoals": {"made": 7, "attempted": 12, "pct": 0.583},
        "twoPointFieldGoals": {"made": 5, "attempted": 8, "pct": 0.625},
        "threePointFieldGoals": {"made": 2, "attempted": 4, "pct": 0.5},
        "freeThrows": {"made": 4, "attempted": 5, "pct": 0.8},
    }


def _aliased_player_payload(
    athlete_id: int,
    source_id: str,
    name: str,
    *,
    points: int,
) -> dict:
    row = _player_payload(athlete_id, name)
    row["athleteSourceId"] = source_id
    row["points"] = points
    return row
