import argparse
from collections.abc import Callable
from datetime import date
import logging

from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.database import SessionLocal
from app.providers.nba import configured_nba_provider
from app.providers.nba.balldontlie import NBAProviderError
from app.services.nba_sync_service import (
    NBASyncError,
    NBASyncService,
    SyncResult,
    validate_date_range,
)


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("dates must use YYYY-MM-DD") from error


def _add_range_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--start-date", required=True, type=_date)
    parser.add_argument("--end-date", required=True, type=_date)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Synchronize bounded real NBA data")
    subparsers = parser.add_subparsers(dest="resource", required=True)
    subparsers.add_parser("teams", help="synchronize NBA teams")
    subparsers.add_parser("players", help="synchronize the NBA player catalog")
    _add_range_arguments(
        subparsers.add_parser("games", help="synchronize games in a date range")
    )
    _add_range_arguments(
        subparsers.add_parser("stats", help="synchronize player stats in a date range")
    )
    _add_range_arguments(
        subparsers.add_parser("all", help="synchronize teams, players, games, and stats")
    )
    return parser


def _run_operation(label: str, operation: Callable[[], SyncResult]) -> None:
    result = operation()
    print(
        f"{label}: created={result.created} "
        f"updated={result.updated} skipped={result.skipped}"
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if hasattr(args, "start_date"):
            validate_date_range(args.start_date, args.end_date)
        provider = configured_nba_provider(settings)
        service = NBASyncService(provider)
        with SessionLocal() as db:
            if args.resource in {"teams", "all"}:
                _run_operation("teams", lambda: service.sync_teams(db))
            if args.resource in {"players", "all"}:
                _run_operation("players", lambda: service.sync_players(db))
            if args.resource in {"games", "all"}:
                _run_operation(
                    "games",
                    lambda: service.sync_games(db, args.start_date, args.end_date),
                )
            if args.resource in {"stats", "all"}:
                _run_operation(
                    "stats",
                    lambda: service.sync_game_stats(db, args.start_date, args.end_date),
                )
        return 0
    except (NBAProviderError, NBASyncError, SQLAlchemyError) as error:
        print(f"NBA synchronization failed: {error}")
        return 1
    finally:
        if "provider" in locals():
            provider.close()


if __name__ == "__main__":
    raise SystemExit(main())
