"""Explicit bounded CBBD game-level synchronization command."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, time

from app.config import settings
from app.database import SessionLocal
from app.providers.cbbd import CBBDError, CollegeBasketballDataClient
from app.services.ncaa_game_artifacts import (
    CapturingGameProviderClient,
    NCAAArtifactError,
    ReplayGameProviderClient,
    build_artifact_validation_failure_report,
    build_command_failure_report,
    build_discrepancy_report,
    build_synchronization_failure_report,
    resolve_code_version,
    safe_failure_message,
    validate_new_report_path,
    write_discrepancy_report,
)
from app.services.ncaa_game_sync import (
    DEFAULT_GAME_RESPONSE_LIMIT,
    DEFAULT_MINIMUM_WINDOW,
    DEFAULT_PLAYER_GAME_RESPONSE_LIMIT,
    GameLevelSyncFailure,
    GameLevelProviderClient,
    GameLevelSyncSummary,
    NCAAGameSynchronizationService,
    build_utc_windows,
)
from app.services.ncaa_sync import NCAASyncError, SUPPORTED_SEASONS


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Synchronize bounded NCAA games and player box scores."
    )
    parser.add_argument(
        "--season",
        required=True,
        type=int,
        choices=sorted(SUPPORTED_SEASONS),
        help="Ending-year NCAA season.",
    )
    parser.add_argument(
        "--start-date",
        required=True,
        type=date.fromisoformat,
        help="First UTC calendar date, formatted YYYY-MM-DD.",
    )
    parser.add_argument(
        "--end-date",
        required=True,
        type=date.fromisoformat,
        help="Last UTC calendar date, formatted YYYY-MM-DD.",
    )
    parser.add_argument(
        "--window-days",
        type=int,
        default=14,
        choices=range(1, 32),
        metavar="1-31",
        help="Initial inclusive UTC window size; capped responses split further.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch, validate, and reconcile, then roll back all database changes.",
    )
    mode.add_argument(
        "--execute",
        action="store_true",
        help="Persist validated leaf windows.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Refresh an exact window even when it has a recent successful audit.",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        help="Per-command HTTP request ceiling, including the quota-info request.",
    )
    parser.add_argument(
        "--confirmed-remaining-calls",
        type=int,
        help=(
            "Reuse a quota value obtained during the same operator workflow and "
            "omit the unmetered /info request."
        ),
    )
    response_source = parser.add_mutually_exclusive_group()
    response_source.add_argument(
        "--capture-dir",
        help=(
            "Secure directory for immutable gzip response bundles. Existing "
            "bundles are never overwritten."
        ),
    )
    response_source.add_argument(
        "--replay-dir",
        help=(
            "Read verified response bundles without initializing an HTTP client "
            "or falling back to live requests."
        ),
    )
    parser.add_argument(
        "--report-file",
        help=(
            "New .json file for the complete structured discrepancy report. "
            "Required with capture or replay."
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    start = datetime.combine(args.start_date, time.min, tzinfo=UTC)
    end = datetime.combine(
        args.end_date,
        time(23, 59, 59, 999000),
        tzinfo=UTC,
    )
    try:
        windows = build_utc_windows(start, end, window_days=args.window_days)
    except (TypeError, ValueError) as exc:
        print(f"Refusing to start: {exc}")
        return 2

    if (args.capture_dir or args.replay_dir) and not args.report_file:
        print("Refusing to start: capture and replay require --report-file.")
        return 2
    if args.replay_dir and (
        args.max_requests is not None
        or args.confirmed_remaining_calls is not None
    ):
        print(
            "Refusing to start: replay does not accept quota or HTTP request "
            "options."
        )
        return 2
    try:
        if args.report_file:
            validate_new_report_path(args.report_file)
        code_version = (
            resolve_code_version()
            if args.capture_dir or args.replay_dir or args.report_file
            else "unreported"
        )
    except NCAAArtifactError as exc:
        print(f"Refusing to start: {exc}")
        return 2

    if args.replay_dir:
        base_http_requests = 0
        request_ceiling = 0
    else:
        quota_info_requests = (
            0 if args.confirmed_remaining_calls is not None else 1
        )
        base_http_requests = quota_info_requests + len(windows) * 2
        request_ceiling = (
            settings.cbbd_max_requests_per_run
            if args.max_requests is None
            else args.max_requests
        )
        if request_ceiling < base_http_requests:
            print(
                "Refusing to start: the unsplit work requires at least "
                f"{base_http_requests} HTTP requests, above the configured ceiling "
                f"of {request_ceiling}. Splits can require additional requests."
            )
            return 2

    mode = "DRY RUN" if args.dry_run else "EXECUTE"
    print(
        f"NCAA game synchronization {mode}: season={args.season} "
        f"windows={len(windows)} base_http_requests={base_http_requests} "
        f"request_ceiling={request_ceiling}."
    )
    expected_bundle_references = None
    source_mode = (
        "replay" if args.replay_dir else "capture" if args.capture_dir else "live"
    )
    replay_client: ReplayGameProviderClient | None = None
    capture_client: CapturingGameProviderClient | None = None
    try:
        if args.replay_dir:
            print(
                "Replay mode uses captured provider state at retrieval time; "
                "it does not establish current-provider freshness."
            )
            replay_client = ReplayGameProviderClient(args.replay_dir)
            try:
                manifest = replay_client.preflight(
                    args.season,
                    windows,
                    game_response_limit=DEFAULT_GAME_RESPONSE_LIMIT,
                    player_game_response_limit=(
                        DEFAULT_PLAYER_GAME_RESPONSE_LIMIT
                    ),
                    minimum_window=DEFAULT_MINIMUM_WINDOW,
                )
                expected_bundle_references = manifest.references
            except NCAAArtifactError as exc:
                _attempt_failure_report(
                    args.report_file,
                    lambda: build_artifact_validation_failure_report(
                        season=args.season,
                        dry_run=args.dry_run,
                        start=start,
                        end=end,
                        window_days=args.window_days,
                        requested_windows=len(windows),
                        code_version=code_version,
                        bundles=replay_client.bundle_references,
                        error=exc,
                    ),
                    exc,
                )
                print(
                    "Synchronization stopped safely: "
                    f"{type(exc).__name__}: {safe_failure_message(exc)}"
                )
                return 1
            summary = _run_sync(replay_client, args, start, end)
            bundles = replay_client.bundle_references
        else:
            with CollegeBasketballDataClient(
                max_requests=request_ceiling
            ) as live_client:
                if args.confirmed_remaining_calls is None:
                    quota = live_client.get_info()
                    print(
                        f"Provider tier={quota.tier_name}; remaining_calls="
                        f"{quota.remaining_calls}; reserve={live_client.quota_reserve}."
                    )
                else:
                    live_client.set_confirmed_remaining_calls(
                        args.confirmed_remaining_calls
                    )
                if args.capture_dir:
                    capture_client = CapturingGameProviderClient(
                        live_client,
                        args.capture_dir,
                        code_version=code_version,
                    )
                    summary = _run_sync(capture_client, args, start, end)
                    bundles = capture_client.bundle_references
                else:
                    summary = _run_sync(live_client, args, start, end)
                    bundles = ()
        if args.report_file:
            report = build_discrepancy_report(
                summary,
                start=start,
                end=end,
                window_days=args.window_days,
                source_mode=source_mode,
                code_version=code_version,
                bundles=bundles,
                artifact_verification_required=source_mode == "replay",
                expected_bundle_references=expected_bundle_references,
            )
            report_path = write_discrepancy_report(args.report_file, report)
            print(f"Structured report: {report_path}")
        discrepancy_counts = Counter(row.code for row in summary.discrepancies)
        print(
            f"requests={summary.provider_requests} "
            f"applied_windows={summary.applied_windows} "
            f"skipped_windows={summary.skipped_windows} "
            f"split_windows={summary.split_windows} "
            f"games_received={summary.games_received} "
            f"players_received={summary.player_rows_received} "
            f"games_created={summary.games_created} "
            f"games_updated={summary.games_updated} "
            f"player_rows_created={summary.player_rows_created} "
            f"player_rows_updated={summary.player_rows_updated} "
            f"dry_run={summary.dry_run}"
        )
        print(f"Discrepancies: {dict(sorted(discrepancy_counts.items()))}")
        if any(row.severity == "error" for row in summary.discrepancies):
            print(
                "Synchronization completed with quarantined error-level records; "
                "review the discrepancy report before any broader backfill."
            )
            return 3
        return 0
    except GameLevelSyncFailure as exc:
        if replay_client is not None:
            bundles = replay_client.bundle_references
            runtime_observations = replay_client.runtime_bundle_references
        elif capture_client is not None:
            bundles = capture_client.bundle_references
            runtime_observations = ()
        else:
            bundles = ()
            runtime_observations = ()
        if args.report_file:
            _attempt_failure_report(
                args.report_file,
                lambda: build_synchronization_failure_report(
                    exc,
                    start=start,
                    end=end,
                    window_days=args.window_days,
                    source_mode=source_mode,
                    code_version=code_version,
                    bundles=bundles,
                    runtime_observations=runtime_observations,
                    expected_bundle_references=expected_bundle_references,
                ),
                exc,
            )
        print(
            "Synchronization stopped safely: "
            f"{exc.context.original_exception_type}: "
            f"{exc.context.original_message}"
        )
        return 1
    except (CBBDError, NCAAArtifactError, NCAASyncError, ValueError) as exc:
        if args.report_file:
            bundles, runtime_observations = _artifact_evidence(
                replay_client, capture_client
            )
            _attempt_failure_report(
                args.report_file,
                lambda: build_command_failure_report(
                    season=args.season,
                    dry_run=args.dry_run,
                    start=start,
                    end=end,
                    window_days=args.window_days,
                    requested_windows=len(windows),
                    source_mode=source_mode,
                    code_version=code_version,
                    code="synchronization_lifecycle_failed",
                    phase="synchronization_lifecycle",
                    error=exc,
                    bundles=bundles,
                    runtime_observations=runtime_observations,
                    expected_bundle_references=expected_bundle_references,
                ),
                exc,
            )
        print(
            "Synchronization stopped safely: "
            f"{type(exc).__name__}: {safe_failure_message(exc)}"
        )
        return 1
    except Exception as exc:
        if args.report_file:
            bundles, runtime_observations = _artifact_evidence(
                replay_client, capture_client
            )
            _attempt_failure_report(
                args.report_file,
                lambda: build_command_failure_report(
                    season=args.season,
                    dry_run=args.dry_run,
                    start=start,
                    end=end,
                    window_days=args.window_days,
                    requested_windows=len(windows),
                    source_mode=source_mode,
                    code_version=code_version,
                    code="unexpected_synchronization_failure",
                    phase="synchronization_lifecycle",
                    error=exc,
                    bundles=bundles,
                    runtime_observations=runtime_observations,
                    expected_bundle_references=expected_bundle_references,
                ),
                exc,
            )
        print(
            "Synchronization stopped safely after an unexpected "
            f"{type(exc).__name__}; inspect the failed window audit."
        )
        return 1


def _attempt_failure_report(
    path: str,
    report_factory,
    original_error: Exception,
) -> None:
    try:
        report = report_factory()
        report_path = write_discrepancy_report(path, report)
    except Exception as report_error:
        print(
            "Structured failure report could not be written: "
            f"{type(report_error).__name__}: "
            f"{safe_failure_message(report_error)}. "
            "Original failure remains: "
            f"{type(original_error).__name__}: "
            f"{safe_failure_message(original_error)}"
        )
        return
    print(f"Structured report: {report_path}")


def _artifact_evidence(
    replay_client: ReplayGameProviderClient | None,
    capture_client: CapturingGameProviderClient | None,
):
    if replay_client is not None:
        return (
            replay_client.bundle_references,
            replay_client.runtime_bundle_references,
        )
    if capture_client is not None:
        return capture_client.bundle_references, ()
    return (), ()


def _run_sync(
    client: GameLevelProviderClient,
    args: argparse.Namespace,
    start: datetime,
    end: datetime,
) -> GameLevelSyncSummary:
    with SessionLocal() as session:
        return NCAAGameSynchronizationService(
            session,
            client,
            game_response_limit=DEFAULT_GAME_RESPONSE_LIMIT,
            player_game_response_limit=DEFAULT_PLAYER_GAME_RESPONSE_LIMIT,
            minimum_window=DEFAULT_MINIMUM_WINDOW,
        ).sync_range(
            args.season,
            start=start,
            end=end,
            window_days=args.window_days,
            dry_run=args.dry_run,
            force=args.force or bool(args.replay_dir and args.dry_run),
        )


if __name__ == "__main__":
    raise SystemExit(main())
