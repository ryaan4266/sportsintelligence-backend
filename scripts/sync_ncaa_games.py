"""Explicit bounded CBBD game-level synchronization command."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, time

from app.config import settings
from app.database import SessionLocal
from app.providers.cbbd import CBBDError, CollegeBasketballDataClient
from app.services.ncaa_game_sync import (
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

    quota_info_requests = 0 if args.confirmed_remaining_calls is not None else 1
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
    try:
        with CollegeBasketballDataClient(max_requests=request_ceiling) as client:
            if args.confirmed_remaining_calls is None:
                quota = client.get_info()
                print(
                    f"Provider tier={quota.tier_name}; remaining_calls="
                    f"{quota.remaining_calls}; reserve={client.quota_reserve}."
                )
            else:
                client.set_confirmed_remaining_calls(
                    args.confirmed_remaining_calls
                )
            with SessionLocal() as session:
                summary = NCAAGameSynchronizationService(session, client).sync_range(
                    args.season,
                    start=start,
                    end=end,
                    window_days=args.window_days,
                    dry_run=args.dry_run,
                    force=args.force,
                )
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
    except (CBBDError, NCAASyncError, ValueError) as exc:
        print(f"Synchronization stopped safely: {type(exc).__name__}: {exc}")
        return 1
    except Exception as exc:
        print(
            "Synchronization stopped safely after an unexpected "
            f"{type(exc).__name__}; inspect the failed window audit."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
