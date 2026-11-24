from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
import gzip
import hashlib
import json
import shutil
import stat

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
    NCAATeam,
    NCAATeamSeason,
)
from app.services.ncaa_game_artifacts import (
    CapturingGameProviderClient,
    NCAAArtifactError,
    ReplayGameProviderClient,
    build_command_failure_report,
    build_discrepancy_report,
    bundle_filename,
    safe_failure_message,
    write_discrepancy_report,
)
from app.services.ncaa_game_sync import (
    DEFAULT_MINIMUM_WINDOW,
    GameLevelSyncFailure,
    NCAAGameSynchronizationService,
    UTCDateWindow,
)
import scripts.sync_ncaa_games as sync_cli
from scripts.sync_ncaa_games import build_parser


START = datetime(2026, 11, 17, tzinfo=UTC)
END = datetime(2026, 11, 17, 23, 59, 59, 999000, tzinfo=UTC)
GAME_TIME = datetime(2026, 11, 17, 1, tzinfo=UTC)
RETRIEVED_AT = datetime(2026, 11, 21, 12, tzinfo=UTC)


class FakeProvider:
    def __init__(self) -> None:
        self.request_count = 0
        self.games = [_game_payload()]
        self.boxes = [_box_payload(10, 99, True), _box_payload(99, 10, False)]

    def get_games(self, _season, *, start_date, end_date):
        self.request_count += 1
        assert (start_date, end_date) == (START, END)
        return deepcopy(self.games)

    def get_game_player_stats(self, _season, *, start_date, end_date):
        self.request_count += 1
        assert (start_date, end_date) == (START, END)
        return deepcopy(self.boxes)


def test_capture_replay_equivalence_without_network_and_dry_run_rollback(
    db_session: Session,
    tmp_path,
) -> None:
    _seed_directory(db_session)
    live = FakeProvider()
    capture = CapturingGameProviderClient(
        live,
        tmp_path / "captures",
        code_version="test-version",
        clock=lambda: RETRIEVED_AT,
    )

    captured = NCAAGameSynchronizationService(
        db_session, capture, min_refresh_minutes=0
    ).sync_range(
        2027,
        start=START,
        end=END,
        window_days=1,
        dry_run=True,
        force=True,
    )
    replay = ReplayGameProviderClient(tmp_path / "captures")
    manifest = replay.preflight(2027, (UTCDateWindow(START, END),))
    frozen_references = manifest.references
    replayed = NCAAGameSynchronizationService(
        db_session, replay, min_refresh_minutes=0
    ).sync_range(
        2027,
        start=START,
        end=END,
        window_days=1,
        dry_run=True,
        force=True,
    )

    assert live.request_count == 2
    assert replay.request_count == 0
    assert len(capture.bundle_references) == 2
    assert capture.bundle_references == replay.bundle_references
    assert replay.manifest is manifest
    assert replay.manifest.references == frozen_references
    assert replay.runtime_bundle_references == frozen_references
    assert captured.provider_requests == 2
    assert replayed.provider_requests == 0
    assert captured.games_created == replayed.games_created == 1
    assert captured.player_rows_created == replayed.player_rows_created == 2
    assert captured.discrepancies == replayed.discrepancies
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0
    assert db_session.scalar(select(func.count(NCAADataSyncRun.id))) == 0


def test_replay_report_explicitly_identifies_empty_final_game_quarantine(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    live = FakeProvider()
    for box in live.boxes:
        box["players"] = []
    capture = CapturingGameProviderClient(
        live,
        tmp_path / "captures",
        code_version="test-version",
        clock=lambda: RETRIEVED_AT,
    )
    capture.get_games(2027, start_date=START, end_date=END)
    capture.get_game_player_stats(2027, start_date=START, end_date=END)

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    report_path = tmp_path / "quarantined-report.json"

    result = sync_cli.main(
        _replay_cli_args(capture.directory, report_path, execute=False)
    )

    assert result == 3
    report = json.loads(report_path.read_text())
    assert report["validation"] == {
        "outcome": "quarantined_errors",
        "error_codes": ["empty_final_game_boxes_quarantined"],
        "has_error_discrepancies": True,
        "dry_run_rolled_back": True,
    }
    quarantines = [
        row
        for row in report["discrepancies"]
        if row["code"] == "empty_final_game_boxes_quarantined"
    ]
    assert quarantines == [
        {
            "code": "empty_final_game_boxes_quarantined",
            "dataset": "coverage",
            "details": {
                "committed_game_rows": "0",
                "committed_player_rows": "0",
                "empty_team_boxes": "2",
                "provider_team_ids": '["10","99"]',
                "quarantined_game": "true",
            },
            "message": (
                "final game returned both participant team boxes with no player "
                "records; the game and its stored statistics were quarantined"
            ),
            "provider_game_id": "500",
            "provider_player_id": None,
            "provider_team_id": None,
            "severity": "error",
            "window_end": "2026-11-17T23:59:59.999Z",
            "window_start": "2026-11-17T00:00:00.000Z",
        }
    ]
    assert report["counts"]["games_created"] == 0
    assert report["counts"]["player_rows_created"] == 0
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0
    assert db_session.scalar(select(func.count(NCAADataSyncRun.id))) == 0


def test_tampered_payload_is_rejected(tmp_path) -> None:
    capture_dir, _live = _capture_fixture(tmp_path)
    path = capture_dir / bundle_filename("/games", 2027, START, END)
    path.chmod(0o600)
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        document = json.load(stream)
    document["payload"][0]["homePoints"] = 999
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(document, stream)
    path.chmod(0o400)

    replay = ReplayGameProviderClient(capture_dir)
    with pytest.raises(NCAAArtifactError, match="checksum verification failed"):
        replay.verify_window(2027, start_date=START, end_date=END)


def test_incorrect_record_counts_are_rejected_even_with_valid_bundle_hash(
    tmp_path,
) -> None:
    capture_dir, _live = _capture_fixture(tmp_path)
    path = capture_dir / bundle_filename("/games", 2027, START, END)
    path.chmod(0o600)
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        document = json.load(stream)
    document["metadata"]["record_counts"]["containers"] = 99
    envelope = {
        "metadata": document["metadata"],
        "payload": document["payload"],
    }
    canonical = json.dumps(
        envelope,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    document["bundle_sha256"] = hashlib.sha256(canonical).hexdigest()
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(document, stream)
    path.chmod(0o400)

    replay = ReplayGameProviderClient(capture_dir)
    with pytest.raises(NCAAArtifactError, match="record counts"):
        replay.verify_window(2027, start_date=START, end_date=END)


@pytest.mark.parametrize("mismatch", ["season", "window"])
def test_incorrect_season_or_window_metadata_is_rejected(
    tmp_path,
    mismatch: str,
) -> None:
    capture_dir, _live = _capture_fixture(tmp_path)
    source = capture_dir / bundle_filename("/games", 2027, START, END)
    if mismatch == "season":
        season = 2026
        start = START
        end = END
    else:
        season = 2027
        start = datetime(2026, 11, 18, tzinfo=UTC)
        end = datetime(2026, 11, 18, 23, 59, 59, 999000, tzinfo=UTC)
    target = capture_dir / bundle_filename("/games", season, start, end)
    shutil.copyfile(source, target)
    target.chmod(0o400)

    replay = ReplayGameProviderClient(capture_dir)
    expected = (
        "season does not match"
        if mismatch == "season"
        else "window does not match"
    )
    with pytest.raises(NCAAArtifactError, match=expected):
        replay.verify_window(season, start_date=start, end_date=end)


def test_missing_and_malformed_bundles_are_rejected(tmp_path) -> None:
    replay_dir = tmp_path / "replay"
    replay_dir.mkdir(mode=0o700)
    replay = ReplayGameProviderClient(replay_dir)
    with pytest.raises(NCAAArtifactError, match="bundle is missing"):
        replay.verify_window(2027, start_date=START, end_date=END)

    path = replay_dir / bundle_filename("/games", 2027, START, END)
    path.write_bytes(b"not-gzip")
    path.chmod(0o400)
    with pytest.raises(NCAAArtifactError, match="not valid gzip"):
        replay.verify_window(2027, start_date=START, end_date=END)


def test_replay_games_fetch_requires_valid_player_bundle(tmp_path) -> None:
    capture_dir, _live = _capture_fixture(tmp_path)
    player_path = capture_dir / bundle_filename(
        "/games/players", 2027, START, END
    )
    player_path.unlink()

    replay = ReplayGameProviderClient(capture_dir)
    with pytest.raises(NCAAArtifactError, match="bundle is missing"):
        replay.verify_window(2027, start_date=START, end_date=END)
    assert [row.endpoint for row in replay.bundle_references] == ["/games"]


def test_capture_is_private_atomic_and_never_overwrites(tmp_path) -> None:
    capture_dir, live = _capture_fixture(tmp_path)
    files = sorted(capture_dir.iterdir())

    assert len(files) == 2
    assert not [path for path in files if path.name.endswith(".tmp")]
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o400 for path in files)
    requests_before_duplicate = live.request_count
    duplicate = CapturingGameProviderClient(
        live,
        capture_dir,
        code_version="test-version",
        clock=lambda: RETRIEVED_AT,
    )
    with pytest.raises(NCAAArtifactError, match="refusing to overwrite"):
        duplicate.get_games(2027, start_date=START, end_date=END)
    assert live.request_count == requests_before_duplicate

    default_clock_capture = CapturingGameProviderClient(
        FakeProvider(),
        tmp_path / "default-clock",
        code_version="test-version",
    )
    default_clock_capture.get_games(2027, start_date=START, end_date=END)
    assert len(default_clock_capture.bundle_references) == 1


def test_replay_rejects_insecure_permissions_and_symlink_directory(tmp_path) -> None:
    capture_dir, _live = _capture_fixture(tmp_path)
    path = capture_dir / bundle_filename("/games", 2027, START, END)
    path.chmod(0o644)
    replay = ReplayGameProviderClient(capture_dir)
    with pytest.raises(NCAAArtifactError, match="permissions"):
        replay.verify_window(2027, start_date=START, end_date=END)

    link = tmp_path / "capture-link"
    link.symlink_to(capture_dir, target_is_directory=True)
    with pytest.raises(NCAAArtifactError, match="symbolic link"):
        ReplayGameProviderClient(link)


def test_structured_report_is_complete_deterministic_and_private(
    db_session: Session,
    tmp_path,
) -> None:
    _seed_directory(db_session)
    live = FakeProvider()
    capture = CapturingGameProviderClient(
        live,
        tmp_path / "captures",
        code_version="test-version",
        clock=lambda: RETRIEVED_AT,
    )
    summary = NCAAGameSynchronizationService(
        db_session, capture, min_refresh_minutes=0
    ).sync_range(
        2027,
        start=START,
        end=END,
        window_days=1,
        dry_run=True,
        force=True,
    )

    first = build_discrepancy_report(
        summary,
        start=START,
        end=END,
        window_days=1,
        source_mode="capture",
        code_version="test-version",
        bundles=capture.bundle_references,
    )
    second = build_discrepancy_report(
        summary,
        start=START,
        end=END,
        window_days=1,
        source_mode="capture",
        code_version="test-version",
        bundles=tuple(reversed(capture.bundle_references)),
    )
    report_path = write_discrepancy_report(tmp_path / "report.json", first)

    assert first == second
    assert first["validation"]["dry_run_rolled_back"] is True
    assert first["counts"]["discrepancy_codes"] == {
        "non_division_i_opponent": 1
    }
    assert len(first["responses"]) == 2
    discrepancy = first["discrepancies"][0]
    assert discrepancy["provider_game_id"] == "500"
    assert discrepancy["provider_team_id"] == "99"
    assert stat.S_IMODE(report_path.stat().st_mode) == 0o400
    assert json.loads(report_path.read_text()) == first
    with pytest.raises(NCAAArtifactError, match="refusing to overwrite"):
        write_discrepancy_report(report_path, first)
    with pytest.raises(NCAAArtifactError, match="does not match"):
        build_discrepancy_report(
            summary,
            start=START,
            end=END,
            window_days=1,
            source_mode="replay",
            code_version="test-version",
            bundles=(),
            artifact_verification_required=True,
            expected_bundle_references=capture.bundle_references,
        )


def test_capture_and_replay_cli_options_are_mutually_exclusive() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(
            [
                "--season",
                "2027",
                "--start-date",
                "2026-11-17",
                "--end-date",
                "2026-11-17",
                "--dry-run",
                "--capture-dir",
                "capture",
                "--replay-dir",
                "replay",
            ]
        )


def test_replay_cli_never_initializes_live_provider(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    _seed_recent_success(db_session)
    capture_dir, _live = _capture_fixture(tmp_path)

    @contextmanager
    def isolated_session():
        yield db_session

    def forbidden_live_client(*_args, **_kwargs):
        pytest.fail("replay attempted to initialize the live provider client")

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(
        sync_cli, "CollegeBasketballDataClient", forbidden_live_client
    )
    result = sync_cli.main(
        [
            "--season",
            "2027",
            "--start-date",
            "2026-11-17",
            "--end-date",
            "2026-11-17",
            "--window-days",
            "1",
            "--dry-run",
            "--replay-dir",
            str(capture_dir),
            "--report-file",
            str(tmp_path / "replay-report.json"),
        ]
    )

    assert result == 0
    report = json.loads((tmp_path / "replay-report.json").read_text())
    assert report["artifact_verification"] == {
        "required": True,
        "outcome": "verified",
        "manifest_complete": True,
        "expected_responses": 2,
        "verified_responses": 2,
        "error_code": None,
    }
    assert report["reconciliation"] == {
        "attempted": True,
        "outcome": "reconciled",
        "applied_windows": 1,
        "skipped_windows": 0,
    }
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0


def test_valid_replay_verifies_artifacts_before_fresh_execute_skip(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    _seed_recent_success(db_session)
    capture_dir, _live = _capture_fixture(tmp_path)

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    report_path = tmp_path / "skipped-report.json"
    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=True)
    )

    assert result == 0
    report = json.loads(report_path.read_text())
    assert report["artifact_verification"]["outcome"] == "verified"
    assert report["artifact_verification"]["verified_responses"] == 2
    assert report["reconciliation"] == {
        "attempted": True,
        "outcome": "skipped",
        "applied_windows": 0,
        "skipped_windows": 1,
    }
    assert report["validation"]["outcome"] == (
        "artifacts_verified_sync_skipped"
    )
    assert report["counts"]["games_received"] == 0
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0


@pytest.mark.parametrize("failure", ["missing", "tampered"])
def test_fresh_audit_cannot_bypass_replay_bundle_failure(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    _seed_directory(db_session)
    _seed_recent_success(db_session)
    capture_dir, _live = _capture_fixture(tmp_path)
    player_path = capture_dir / bundle_filename(
        "/games/players", 2027, START, END
    )
    if failure == "missing":
        player_path.unlink()
    else:
        player_path.chmod(0o600)
        with gzip.open(player_path, "rt", encoding="utf-8") as stream:
            document = json.load(stream)
        document["payload"][0]["players"][0]["points"] = 999
        with gzip.open(player_path, "wt", encoding="utf-8") as stream:
            json.dump(document, stream)
        player_path.chmod(0o400)

    @contextmanager
    def isolated_session():
        pytest.fail("failed replay validation must not open a database session")
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    report_path = tmp_path / f"{failure}-report.json"
    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=True)
    )

    assert result == 1
    report = json.loads(report_path.read_text())
    assert report["artifact_verification"]["outcome"] == "failed"
    assert report["artifact_verification"]["verified_responses"] == 1
    assert report["reconciliation"] == {
        "attempted": False,
        "outcome": "not_attempted",
        "applied_windows": 0,
        "skipped_windows": 0,
    }
    assert report["validation"]["outcome"] == "artifact_validation_failed"
    assert report["validation"]["dry_run_rolled_back"] is False
    assert report["counts"]["discrepancy_codes"] == {
        "artifact_validation_failed": 1
    }


def test_capped_parent_preflights_complete_child_manifest(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    root = UTCDateWindow(START, END)
    left, right = root.split(DEFAULT_MINIMUM_WINDOW)
    capture_dir = _capture_window_payloads(
        tmp_path,
        {
            root: (_capped_games(), []),
            left: ([], []),
            right: ([], []),
        },
    )

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(sync_cli, "DEFAULT_GAME_RESPONSE_LIMIT", 2)
    report_path = tmp_path / "split-report.json"
    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=False)
    )

    assert result == 0
    report = json.loads(report_path.read_text())
    assert report["artifact_verification"]["manifest_complete"] is True
    assert report["artifact_verification"]["expected_responses"] == 6
    assert report["artifact_verification"]["verified_responses"] == 6
    assert len(report["responses"]) == 6
    assert report["counts"]["split_windows"] == 1
    assert report["counts"]["applied_windows"] == 2
    assert db_session.scalar(select(func.count(NCAADataSyncRun.id))) == 0


@pytest.mark.parametrize("failure", ["missing", "tampered"])
def test_recursive_child_failure_precedes_database_session_and_is_reported(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    _seed_directory(db_session)
    root = UTCDateWindow(START, END)
    left, right = root.split(DEFAULT_MINIMUM_WINDOW)
    left_boxes = None if failure == "missing" else []
    capture_dir = _capture_window_payloads(
        tmp_path,
        {
            root: (_capped_games(), []),
            left: ([], left_boxes),
            right: ([], []),
        },
    )
    if failure == "tampered":
        path = capture_dir / bundle_filename(
            "/games/players", 2027, left.start, left.end
        )
        _tamper_payload(path)

    @contextmanager
    def forbidden_session():
        pytest.fail("recursive preflight failure opened a database session")
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", forbidden_session)
    monkeypatch.setattr(sync_cli, "DEFAULT_GAME_RESPONSE_LIMIT", 2)
    report_path = tmp_path / f"child-{failure}-report.json"
    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=True)
    )

    assert result == 1
    report = json.loads(report_path.read_text())
    assert report["artifact_verification"]["outcome"] == "failed"
    assert report["artifact_verification"]["manifest_complete"] is False
    assert report["artifact_verification"]["expected_responses"] is None
    assert report["reconciliation"]["outcome"] == "not_attempted"
    assert report["validation"]["outcome"] == "artifact_validation_failed"
    assert report["counts"]["discrepancy_codes"] == {
        "artifact_validation_failed": 1
    }
    assert db_session.scalar(select(func.count(NCAADataSyncRun.id))) == 0


def test_preflight_discovers_multiple_recursive_levels(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    root = UTCDateWindow(START, END)
    left, right = root.split(DEFAULT_MINIMUM_WINDOW)
    lower_left, lower_right = left.split(DEFAULT_MINIMUM_WINDOW)
    capture_dir = _capture_window_payloads(
        tmp_path,
        {
            root: (_capped_games(), []),
            left: (_capped_games(), []),
            lower_left: ([], []),
            lower_right: ([], []),
            right: ([], []),
        },
    )

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(sync_cli, "DEFAULT_GAME_RESPONSE_LIMIT", 2)
    report_path = tmp_path / "recursive-report.json"
    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=False)
    )

    assert result == 0
    report = json.loads(report_path.read_text())
    assert report["artifact_verification"]["expected_responses"] == 10
    assert report["artifact_verification"]["verified_responses"] == 10
    assert report["counts"]["split_windows"] == 2
    assert report["counts"]["applied_windows"] == 3


def test_player_box_cap_uses_same_recursive_preflight_plan(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    root = UTCDateWindow(START, END)
    left, right = root.split(DEFAULT_MINIMUM_WINDOW)
    capture_dir = _capture_window_payloads(
        tmp_path,
        {
            root: ([], _capped_boxes()),
            left: ([], []),
            right: ([], []),
        },
    )

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(sync_cli, "DEFAULT_PLAYER_GAME_RESPONSE_LIMIT", 2)
    report_path = tmp_path / "player-cap-report.json"
    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=False)
    )

    assert result == 0
    report = json.loads(report_path.read_text())
    assert report["artifact_verification"]["expected_responses"] == 6
    assert report["counts"]["split_windows"] == 1
    assert report["counts"]["applied_windows"] == 2


def test_runtime_replay_rejects_bundle_outside_verified_manifest(tmp_path) -> None:
    root = UTCDateWindow(START, END)
    extra = UTCDateWindow(
        datetime(2026, 11, 18, tzinfo=UTC),
        datetime(2026, 11, 18, 23, 59, 59, 999000, tzinfo=UTC),
    )
    capture_dir = _capture_window_payloads(
        tmp_path,
        {root: ([], []), extra: ([], [])},
    )
    replay = ReplayGameProviderClient(capture_dir)
    with pytest.raises(NCAAArtifactError, match="requires a completed"):
        replay.get_games(2027, start_date=root.start, end_date=root.end)
    replay.preflight(2027, (root,))

    with pytest.raises(NCAAArtifactError, match="absent from the verified manifest"):
        replay.get_games(2027, start_date=extra.start, end_date=extra.end)


def test_runtime_rejects_valid_replacement_before_reconciliation(
    db_session: Session,
    tmp_path,
) -> None:
    _seed_directory(db_session)
    capture_dir, _live = _capture_fixture(tmp_path)
    replay = ReplayGameProviderClient(capture_dir)
    manifest = replay.preflight(2027, (UTCDateWindow(START, END),))
    frozen_references = manifest.references

    replacement = FakeProvider()
    replacement.games[0]["homePoints"] = 999
    replacement_capture = CapturingGameProviderClient(
        replacement,
        tmp_path / "replacement",
        code_version="test-version",
        clock=lambda: RETRIEVED_AT,
    )
    replacement_capture.get_games(2027, start_date=START, end_date=END)
    _replace_artifact(
        replacement_capture.directory
        / bundle_filename("/games", 2027, START, END),
        capture_dir / bundle_filename("/games", 2027, START, END),
    )

    service = NCAAGameSynchronizationService(
        db_session, replay, min_refresh_minutes=0
    )
    with pytest.raises(
        GameLevelSyncFailure,
        match="runtime_artifact_verification_failed",
    ) as failure:
        service.sync_range(
            2027,
            start=START,
            end=END,
            dry_run=False,
            force=True,
        )
    assert failure.value.context.original_exception_type == "NCAAArtifactError"
    assert failure.value.context.reconciliation_began is False
    assert failure.value.context.rollback_outcome == "succeeded"

    assert replay.manifest is manifest
    assert replay.manifest.references == frozen_references
    assert replay.bundle_references == frozen_references
    assert replay.runtime_bundle_references == ()
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0


def test_recursive_child_runtime_rejects_valid_replacement(
    db_session: Session,
    tmp_path,
) -> None:
    _seed_directory(db_session)
    root = UTCDateWindow(START, END)
    left, right = root.split(DEFAULT_MINIMUM_WINDOW)
    original_game = _game_payload()
    capture_dir = _capture_window_payloads(
        tmp_path,
        {
            root: (_capped_games(), []),
            left: ([original_game], []),
            right: ([], []),
        },
    )
    replay = ReplayGameProviderClient(capture_dir)
    manifest = replay.preflight(
        2027,
        (root,),
        game_response_limit=2,
    )
    frozen_references = manifest.references

    replacement_game = deepcopy(original_game)
    replacement_game["homePoints"] = 999
    replacement_dir = _capture_window_payloads(
        tmp_path / "recursive-replacement",
        {left: ([replacement_game], [])},
    )
    _replace_artifact(
        replacement_dir
        / bundle_filename("/games", 2027, left.start, left.end),
        capture_dir
        / bundle_filename("/games", 2027, left.start, left.end),
    )

    service = NCAAGameSynchronizationService(
        db_session,
        replay,
        min_refresh_minutes=0,
        game_response_limit=2,
    )
    with pytest.raises(
        GameLevelSyncFailure,
        match="runtime_artifact_verification_failed",
    ) as failure:
        service.sync_range(
            2027,
            start=START,
            end=END,
            dry_run=False,
            force=True,
        )
    assert failure.value.context.failed_window_start == left.start
    assert failure.value.context.completed_windows[0].outcome == "split"

    assert replay.manifest.references == frozen_references
    assert replay.bundle_references == frozen_references
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0


@pytest.mark.parametrize("mutation", ["replace", "remove", "corrupt"])
def test_runtime_artifact_failure_writes_complete_failure_report(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    mutation: str,
) -> None:
    _seed_directory(db_session)
    capture_dir, _live = _capture_fixture(tmp_path)
    target = capture_dir / bundle_filename("/games", 2027, START, END)
    original_run_sync = sync_cli._run_sync

    def mutate_after_preflight(client, args, start, end):
        if mutation == "replace":
            replacement = FakeProvider()
            replacement.games[0]["homePoints"] = 999
            replacement_capture = CapturingGameProviderClient(
                replacement,
                tmp_path / "replacement-runtime",
                code_version="replacement-version",
                clock=lambda: RETRIEVED_AT,
            )
            replacement_capture.get_games(
                2027, start_date=START, end_date=END
            )
            _replace_artifact(
                replacement_capture.directory
                / bundle_filename("/games", 2027, START, END),
                target,
            )
        elif mutation == "remove":
            target.unlink()
        else:
            _tamper_payload(target)
        return original_run_sync(client, args, start, end)

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(sync_cli, "_run_sync", mutate_after_preflight)
    report_path = tmp_path / f"runtime-{mutation}.json"

    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=True)
    )

    assert result == 1
    report = json.loads(report_path.read_text())
    assert report["failure"]["phase"] == "runtime_artifact_verification"
    assert report["failure"]["code"] == (
        "runtime_artifact_verification_failed"
    )
    assert report["validation"]["outcome"] == "failed"
    assert report["artifact_verification"]["outcome"] == (
        "runtime_verification_failed"
    )
    assert report["artifact_verification"]["expected_responses"] == 2
    assert report["transactions"]["rollback_outcome"] == "succeeded"
    assert report["transactions"]["execute_audit_outcome"] == "failed_recorded"
    assert report["reconciliation"]["attempted"] is False
    assert report["runtime_observations"] == []
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0


def test_recursive_runtime_failure_reports_manifest_and_completed_split(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    root = UTCDateWindow(START, END)
    left, right = root.split(DEFAULT_MINIMUM_WINDOW)
    capture_dir = _capture_window_payloads(
        tmp_path,
        {
            root: (_capped_games(), []),
            left: ([], []),
            right: ([], []),
        },
    )
    target = capture_dir / bundle_filename(
        "/games/players", 2027, left.start, left.end
    )
    original_run_sync = sync_cli._run_sync

    def remove_child_after_preflight(client, args, start, end):
        target.unlink()
        return original_run_sync(client, args, start, end)

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(sync_cli, "_run_sync", remove_child_after_preflight)
    monkeypatch.setattr(sync_cli, "DEFAULT_GAME_RESPONSE_LIMIT", 2)
    report_path = tmp_path / "recursive-runtime-failure.json"

    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=False)
    )

    assert result == 1
    report = json.loads(report_path.read_text())
    assert report["artifact_verification"]["expected_responses"] == 6
    assert len(report["responses"]) == 6
    assert len(report["runtime_observations"]) == 3
    assert report["transactions"]["completed_windows"] == [
        {
            "start": "2026-11-17T00:00:00.000Z",
            "end": "2026-11-17T23:59:59.999Z",
            "outcome": "split",
            "transaction_state": "not_started",
            "records_applied": 0,
        }
    ]
    assert report["transactions"]["rollback_outcome"] == "succeeded"
    assert report["validation"]["dry_run_rolled_back"] is True
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0


@pytest.mark.parametrize("execute", [False, True])
def test_reconciliation_failure_reports_confirmed_transaction_outcome(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    execute: bool,
) -> None:
    _seed_directory(db_session)
    capture_dir, _live = _capture_fixture(tmp_path)
    original_apply = NCAAGameSynchronizationService._apply_window

    def fail_after_reconciliation(self, *args, **kwargs):
        original_apply(self, *args, **kwargs)
        raise RuntimeError("forced reconciliation failure")

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(
        NCAAGameSynchronizationService,
        "_apply_window",
        fail_after_reconciliation,
    )
    report_path = tmp_path / f"reconciliation-{execute}.json"

    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=execute)
    )

    assert result == 1
    report = json.loads(report_path.read_text())
    assert report["failure"]["phase"] == "database_reconciliation"
    assert report["failure"]["code"] == "database_reconciliation_failed"
    assert report["reconciliation"]["outcome"] == "failed"
    assert report["transactions"]["rollback_outcome"] == "succeeded"
    assert report["transactions"]["domain_commit_state"] == "none_committed"
    assert report["validation"]["outcome"] == "failed"
    assert report["validation"]["dry_run_rolled_back"] is (not execute)
    if execute:
        assert report["transactions"]["execute_audit_may_be_retained"] is True
        assert report["transactions"]["execute_audit_outcome"] == (
            "failed_recorded"
        )
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0


def test_failure_after_committed_window_reports_retained_prior_domain_work(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    second_start = datetime(2026, 11, 18, tzinfo=UTC)
    second_end = datetime(
        2026, 11, 18, 23, 59, 59, 999000, tzinfo=UTC
    )
    first = UTCDateWindow(START, END)
    second = UTCDateWindow(second_start, second_end)
    capture_dir = _capture_window_payloads(
        tmp_path,
        {
            first: (
                [_game_payload()],
                [_box_payload(10, 99, True), _box_payload(99, 10, False)],
            ),
            second: ([], []),
        },
    )
    original_apply = NCAAGameSynchronizationService._apply_window

    def fail_second_window(self, season, window, *args, **kwargs):
        if window.start == second_start:
            raise RuntimeError("forced second-window failure")
        return original_apply(self, season, window, *args, **kwargs)

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(
        NCAAGameSynchronizationService,
        "_apply_window",
        fail_second_window,
    )
    report_path = tmp_path / "later-window-failure.json"
    args = _replay_cli_args(capture_dir, report_path, execute=True)
    args[5] = "2026-11-18"

    result = sync_cli.main(args)

    assert result == 1
    report = json.loads(report_path.read_text())
    assert report["transactions"]["domain_commit_state"] == (
        "earlier_windows_committed"
    )
    completed = report["transactions"]["completed_windows"]
    assert len(completed) == 1
    assert completed[0]["outcome"] == "committed"
    assert completed[0]["records_applied"] > 0
    assert report["failure"]["failed_window"]["start"] == (
        "2026-11-18T00:00:00.000Z"
    )
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 1


def test_rollback_failure_is_reported_without_false_rollback_claim(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    capture_dir, _live = _capture_fixture(tmp_path)

    class RollbackFailingSession:
        def __getattr__(self, name):
            return getattr(db_session, name)

        def rollback(self):
            raise RuntimeError("forced rollback failure")

    @contextmanager
    def isolated_session():
        yield RollbackFailingSession()

    def fail_reconciliation(*_args, **_kwargs):
        raise RuntimeError("original reconciliation failure")

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(
        NCAAGameSynchronizationService,
        "_apply_window",
        fail_reconciliation,
    )
    report_path = tmp_path / "rollback-failure.json"

    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=False)
    )

    assert result == 1
    report = json.loads(report_path.read_text())
    assert report["failure"]["message"] == "original reconciliation failure"
    assert report["transactions"]["rollback_outcome"] == "failed"
    assert report["transactions"]["rollback_error"] == {
        "type": "RuntimeError",
        "message": "forced rollback failure",
    }
    assert report["validation"]["dry_run_rolled_back"] is False
    assert report["validation"]["outcome"] == "failed"
    db_session.rollback()


def test_final_dry_run_rollback_failure_becomes_reported_failure(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    capture_dir = _capture_window_payloads(
        tmp_path,
        {UTCDateWindow(START, END): ([], [])},
    )

    class RollbackFailingSession:
        def __getattr__(self, name):
            return getattr(db_session, name)

        def rollback(self):
            raise RuntimeError("forced final rollback failure")

    @contextmanager
    def isolated_session():
        yield RollbackFailingSession()

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    report_path = tmp_path / "final-rollback-failure.json"

    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=False)
    )

    assert result == 1
    report = json.loads(report_path.read_text())
    assert report["failure"]["phase"] == "dry_run_rollback"
    assert report["failure"]["code"] == "dry_run_rollback_failed"
    assert report["failure"]["message"] == "forced final rollback failure"
    assert report["transactions"]["rollback_outcome"] == "failed"
    assert report["transactions"]["domain_commit_state"] == "unknown"
    assert report["validation"]["dry_run_rolled_back"] is False
    assert report["validation"]["outcome"] == "failed"
    db_session.rollback()


def test_failure_report_write_error_preserves_original_failure(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    capture_dir, _live = _capture_fixture(tmp_path)
    target = capture_dir / bundle_filename("/games", 2027, START, END)
    target.unlink()

    @contextmanager
    def forbidden_session():
        pytest.fail("preflight failure opened a database session")
        yield db_session

    def fail_report_write(*_args, **_kwargs):
        raise NCAAArtifactError("forced report write failure")

    monkeypatch.setattr(sync_cli, "SessionLocal", forbidden_session)
    monkeypatch.setattr(
        sync_cli, "write_discrepancy_report", fail_report_write
    )

    result = sync_cli.main(
        _replay_cli_args(
            capture_dir,
            tmp_path / "unwritten-report.json",
            execute=True,
        )
    )

    output = capsys.readouterr().out
    assert result == 1
    assert "required replay bundle is missing" in output
    assert "forced report write failure" in output
    assert "Original failure remains" in output


def test_failure_reports_and_cli_output_redact_all_credential_formats(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    replay_dir = tmp_path / "replay"
    replay_dir.mkdir(mode=0o700)
    report_path = tmp_path / "credential-failure.json"
    secrets = (
        "top-secret-token",
        "standalone-bearer-token",
        "api-key-secret",
        "access-token-secret",
        "password-secret",
        "database-secret",
        "nested-secret",
        "basic-auth-secret",
        "json-token-secret",
        "environment-password-secret",
        "aws-secret-key",
    )
    message = "\n".join(
        (
            "request failed while checking provider access",
            "Authorization: Bearer top-secret-token",
            "Bearer standalone-bearer-token",
            "api_key=api-key-secret",
            "access_token: access-token-secret",
            "password='password-secret'",
            "postgresql://operator:database-secret@host/db",
            'headers={"Authorization": "Basic basic-auth-secret"}',
            'credentials={"token": "json-token-secret"}',
            "DB_PASSWORD='environment-password-secret'",
            "AWS_SECRET_ACCESS_KEY=aws-secret-key",
        )
    )

    def fail_replay_initialization(*_args, **_kwargs):
        try:
            raise ValueError("token=nested-secret")
        except ValueError as inner:
            raise NCAAArtifactError(f"{message}\nnested={inner!r}") from inner

    monkeypatch.setattr(
        sync_cli,
        "ReplayGameProviderClient",
        fail_replay_initialization,
    )

    result = sync_cli.main(
        _replay_cli_args(replay_dir, report_path, execute=False)
    )

    output = capsys.readouterr().out
    report_text = report_path.read_text()
    assert result == 1
    assert "request failed while checking provider access" in output
    assert "host/db" in output
    assert "[REDACTED]" in output
    assert "[REDACTED]" in report_text
    assert all(secret not in output for secret in secrets)
    assert all(secret not in report_text for secret in secrets)

    chained = RuntimeError(message)
    chained.__cause__ = ValueError("password=nested-secret")
    direct_report = build_command_failure_report(
        season=2027,
        dry_run=True,
        start=START,
        end=END,
        window_days=1,
        requested_windows=1,
        source_mode="live",
        code_version="test-version",
        code="test_failure",
        phase="test",
        error=chained,
    )
    direct_text = json.dumps(direct_report, sort_keys=True)
    assert all(secret not in direct_text for secret in secrets)


def test_credential_sanitizer_fails_closed_when_stringification_fails() -> None:
    class UnsafeError:
        def __str__(self) -> str:
            raise RuntimeError("password=must-not-escape")

    assert safe_failure_message(UnsafeError()) == (
        "[REDACTED: error message unavailable]"
    )


def test_sync_failure_redacts_credentials_from_report_and_cli(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _seed_directory(db_session)
    capture_dir = _capture_window_payloads(
        tmp_path,
        {UTCDateWindow(START, END): ([], [])},
    )
    report_path = tmp_path / "sync-credential-failure.json"
    secrets = ("sync-bearer-secret", "sync-database-secret")

    def fail_reconciliation(*_args, **_kwargs):
        raise RuntimeError(
            "Authorization: Bearer sync-bearer-secret\n"
            "postgresql://operator:sync-database-secret@host/db"
        )

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(
        NCAAGameSynchronizationService,
        "_apply_window",
        fail_reconciliation,
    )

    result = sync_cli.main(
        _replay_cli_args(capture_dir, report_path, execute=False)
    )

    output = capsys.readouterr().out
    report = json.loads(report_path.read_text())
    report_text = json.dumps(report, sort_keys=True)
    assert result == 1
    assert report["validation"]["outcome"] == "failed"
    assert report["failure"]["phase"] == "database_reconciliation"
    assert report["failure"]["code"] == "database_reconciliation_failed"
    assert "[REDACTED]" in output
    assert "[REDACTED]" in report_text
    assert all(secret not in output for secret in secrets)
    assert all(secret not in report_text for secret in secrets)


def test_zero_count_identity_commit_is_reported_before_later_failure(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_directory(db_session)
    athlete = NCAAAthlete(display_name="Metadata Only Athlete")
    db_session.add(athlete)
    db_session.flush()
    identity = NCAAExternalPlayerIdentity(
        athlete_id=athlete.id,
        provider="cbbd",
        provider_player_id="metadata-only-player",
        provider_source_id=None,
    )
    db_session.add(identity)
    db_session.commit()

    second_start = datetime(2026, 11, 18, tzinfo=UTC)
    second_end = datetime(
        2026, 11, 18, 23, 59, 59, 999000, tzinfo=UTC
    )
    first = UTCDateWindow(START, END)
    second = UTCDateWindow(second_start, second_end)
    capture_dir = _capture_window_payloads(
        tmp_path,
        {first: ([], []), second: ([], [])},
    )

    def update_identity_then_fail(
        self,
        _season,
        window,
        *_args,
        **_kwargs,
    ):
        if window == first:
            stored = self.session.get(NCAAExternalPlayerIdentity, identity.id)
            assert stored is not None
            stored.provider_source_id = "committed-source-id"
            return
        raise RuntimeError("forced later-window failure")

    @contextmanager
    def isolated_session():
        yield db_session

    monkeypatch.setattr(sync_cli, "SessionLocal", isolated_session)
    monkeypatch.setattr(
        NCAAGameSynchronizationService,
        "_apply_window",
        update_identity_then_fail,
    )
    report_path = tmp_path / "zero-count-partial-commit.json"
    args = _replay_cli_args(capture_dir, report_path, execute=True)
    args[5] = "2026-11-18"

    result = sync_cli.main(args)

    assert result == 1
    report = json.loads(report_path.read_text())
    completed = report["transactions"]["completed_windows"]
    assert completed == [
        {
            "start": "2026-11-17T00:00:00.000Z",
            "end": "2026-11-17T23:59:59.999Z",
            "outcome": "committed",
            "transaction_state": "committed",
            "records_applied": 0,
        }
    ]
    assert report["transactions"]["domain_commit_state"] == (
        "earlier_windows_committed"
    )
    db_session.refresh(identity)
    assert identity.provider_source_id == "committed-source-id"
    assert db_session.scalar(select(func.count(NCAAGame.id))) == 0
    assert db_session.scalar(select(func.count(NCAAPlayerGameStat.id))) == 0


def _capture_fixture(tmp_path):
    live = FakeProvider()
    capture = CapturingGameProviderClient(
        live,
        tmp_path / "captures",
        code_version="test-version",
        clock=lambda: RETRIEVED_AT,
    )
    capture.get_games(2027, start_date=START, end_date=END)
    capture.get_game_player_stats(2027, start_date=START, end_date=END)
    return capture.directory, live


class _WindowPayloadProvider:
    def __init__(
        self,
        payloads: dict[
            UTCDateWindow,
            tuple[list[dict], list[dict] | None],
        ],
    ) -> None:
        self.request_count = 0
        self.payloads = payloads

    def get_games(self, _season, *, start_date, end_date):
        self.request_count += 1
        return deepcopy(self.payloads[UTCDateWindow(start_date, end_date)][0])

    def get_game_player_stats(self, _season, *, start_date, end_date):
        self.request_count += 1
        boxes = self.payloads[UTCDateWindow(start_date, end_date)][1]
        assert boxes is not None
        return deepcopy(boxes)


def _capture_window_payloads(
    tmp_path,
    payloads: dict[
        UTCDateWindow,
        tuple[list[dict], list[dict] | None],
    ],
):
    provider = _WindowPayloadProvider(payloads)
    capture = CapturingGameProviderClient(
        provider,
        tmp_path / "window-captures",
        code_version="test-version",
        clock=lambda: RETRIEVED_AT,
    )
    for window, (_games, boxes) in payloads.items():
        capture.get_games(
            2027, start_date=window.start, end_date=window.end
        )
        if boxes is not None:
            capture.get_game_player_stats(
                2027, start_date=window.start, end_date=window.end
            )
    return capture.directory


def _capped_games() -> list[dict]:
    return [{"id": 1}, {"id": 2}]


def _capped_boxes() -> list[dict]:
    return [
        {"gameId": 1, "players": []},
        {"gameId": 2, "players": []},
    ]


def _tamper_payload(path) -> None:
    path.chmod(0o600)
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        document = json.load(stream)
    document["payload"].append({"gameId": 999, "players": []})
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(document, stream)
    path.chmod(0o400)


def _replace_artifact(source, target) -> None:
    target.chmod(0o600)
    shutil.copyfile(source, target)
    target.chmod(0o400)


def _replay_cli_args(capture_dir, report_path, *, execute: bool) -> list[str]:
    return [
        "--season",
        "2027",
        "--start-date",
        "2026-11-17",
        "--end-date",
        "2026-11-17",
        "--window-days",
        "1",
        "--execute" if execute else "--dry-run",
        "--replay-dir",
        str(capture_dir),
        "--report-file",
        str(report_path),
    ]


def _seed_directory(session: Session) -> None:
    season = NCAASeason(ending_year=2027, label="2026-27", is_current=True)
    team = NCAATeam(
        provider="cbbd",
        provider_team_id="10",
        provider_source_id="team-source-10",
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


def _seed_recent_success(session: Session) -> None:
    session.add(
        NCAADataSyncRun(
            idempotency_key="test:recent-game-sync",
            provider="cbbd",
            dataset="game_level",
            season_year=2027,
            window_start=START,
            window_end=END,
            status="succeeded",
            request_count=2,
            completed_at=datetime.now(UTC),
        )
    )
    session.commit()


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
        "players": [_player_payload(athlete_id)],
    }


def _player_payload(athlete_id: int) -> dict:
    return {
        "athleteId": athlete_id,
        "athleteSourceId": f"source-{athlete_id}",
        "name": f"Player {athlete_id}",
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
        "fieldGoals": {"made": 7, "attempted": 12},
        "twoPointFieldGoals": {"made": 5, "attempted": 8},
        "threePointFieldGoals": {"made": 2, "attempted": 4},
        "freeThrows": {"made": 4, "attempted": 5},
    }
