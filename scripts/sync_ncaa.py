"""Explicit CollegeBasketballData-to-Athena NCAA synchronization command."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from app.database import SessionLocal
from app.providers.cbbd import CBBDError, CollegeBasketballDataClient
from app.services.ncaa_sync import (
    DATASET_ORDER,
    SUPPORTED_SEASONS,
    Dataset,
    NCAASyncError,
    NCAASynchronizationService,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Synchronize selected NCAA bulk datasets from CBBD."
    )
    parser.add_argument(
        "--season",
        action="append",
        required=True,
        type=int,
        choices=sorted(SUPPORTED_SEASONS),
        help="Ending-year season. Repeat to select both supported seasons.",
    )
    parser.add_argument(
        "--dataset",
        action="append",
        required=True,
        choices=[*DATASET_ORDER, "all"],
        help="Dataset to synchronize. Repeat as needed, or use all.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and validate data, then roll back all database changes.",
    )
    mode.add_argument(
        "--execute",
        action="store_true",
        help="Persist synchronization changes.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore the configurable successful-refresh interval.",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        help="Lower per-run request ceiling; includes the quota-info request.",
    )
    parser.add_argument(
        "--confirmed-remaining-calls",
        type=int,
        help=(
            "Reuse a remaining-call value obtained during this operator run; "
            "skips the quota-info request."
        ),
    )
    return parser


def _datasets(values: list[str]) -> list[Dataset]:
    if "all" in values:
        return list(DATASET_ORDER)
    requested = set(values)
    return [dataset for dataset in DATASET_ORDER if dataset in requested]


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    seasons = list(dict.fromkeys(args.season))
    datasets = _datasets(args.dataset)
    quota_requests = 0 if args.confirmed_remaining_calls is not None else 1
    maximum_requests = quota_requests + len(seasons) * len(datasets)
    if args.max_requests is not None and args.max_requests < maximum_requests:
        print(
            "Refusing to start: the selected work can require "
            f"{maximum_requests} requests, above --max-requests "
            f"{args.max_requests}."
        )
        return 2

    mode = "DRY RUN" if args.dry_run else "EXECUTE"
    print(
        f"NCAA synchronization {mode}: at most {maximum_requests} provider "
        "requests "
        + (
            "(reusing a confirmed quota value)."
            if quota_requests == 0
            else "(one quota-info request plus one bulk request per dataset)."
        )
    )

    try:
        with CollegeBasketballDataClient(max_requests=args.max_requests) as client:
            if args.confirmed_remaining_calls is None:
                quota = client.get_info()
                remaining = (
                    "unknown"
                    if quota.remaining_calls is None
                    else str(quota.remaining_calls)
                )
                print(
                    f"Provider tier={quota.tier_name}; remaining calls={remaining}; "
                    f"configured reserve={client.quota_reserve}."
                )
            else:
                client.set_confirmed_remaining_calls(
                    args.confirmed_remaining_calls
                )
                print(
                    "Reusing explicitly confirmed remaining calls="
                    f"{client.remaining_calls}; configured reserve="
                    f"{client.quota_reserve}."
                )
            with SessionLocal() as session:
                service = NCAASynchronizationService(session, client)
                summaries = []
                for season in seasons:
                    summaries.extend(
                        service.sync_season(
                            season,
                            datasets,
                            dry_run=args.dry_run,
                            force=args.force,
                        )
                    )
            for summary in summaries:
                print(
                    f"season={summary.season} dataset={summary.dataset} "
                    f"status={summary.status} requests={summary.provider_requests} "
                    f"received={summary.records_received} "
                    f"created={summary.created} updated={summary.updated} "
                    f"unchanged={summary.unchanged} "
                    f"skipped_non_d1={summary.skipped_non_division_i} "
                    f"dry_run={summary.dry_run}"
                )
            print(f"Provider requests made: {client.request_count}")
            remaining = (
                "unknown"
                if client.remaining_calls is None
                else str(client.remaining_calls)
            )
            print(f"Remaining provider calls: {remaining}")
            return 0
    except (CBBDError, NCAASyncError, ValueError) as exc:
        print(f"Synchronization stopped safely: {type(exc).__name__}: {exc}")
        return 1
    except Exception as exc:
        print(
            "Synchronization stopped safely after an unexpected "
            f"{type(exc).__name__}; inspect the synchronization audit record."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
