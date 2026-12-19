"""Copy a sanitized NCAA snapshot into an empty local demo and verify Breakout."""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date, datetime, time, timezone
from ipaddress import ip_address

from sqlalchemy import String, cast, create_engine, insert, literal, select, text, union
from sqlalchemy.engine import Connection, URL, make_url
from sqlalchemy.orm import Session
from sqlalchemy.schema import Table
from sqlalchemy.sql import Select

from app import models  # noqa: F401 - register all model tables
from app.config import settings
from app.database import Base
from app.schemas.ncaa import NCAABreakoutLeaderboardResponse
from app.services.ncaa_breakout_discovery import NCAABreakoutReadService


SCHEMA_REVISION = "20261210_07"
SYNC_RUN_TABLE = "ncaa_data_sync_runs"
IDENTITY_TABLE = "ncaa_external_player_identities"
DEMO_TABLES = frozenset({
    SYNC_RUN_TABLE,
    IDENTITY_TABLE,
    "ncaa_seasons",
    "ncaa_conferences",
    "ncaa_teams",
    "ncaa_team_seasons",
    "ncaa_athletes",
    "ncaa_roster_memberships",
    "ncaa_player_season_stats",
    "ncaa_games",
    "ncaa_player_game_stats",
    "ncaa_ap_poll_snapshots",
    "ncaa_ap_poll_rankings",
})


def _local_url(value: str, *, demo: bool) -> URL:
    url = make_url(value)
    valid_name = (
        re.fullmatch(r"athena_demo_[a-z0-9_]+", url.database or "")
        if demo else url.database == "athena_sports"
    )
    if (
        url.drivername not in {"postgresql", "postgresql+psycopg2"}
        or url.host not in {"localhost", "127.0.0.1", "::1"}
        or url.query
        or not valid_name
    ):
        role = "destination athena_demo_*" if demo else "source athena_sports"
        raise ValueError(f"Expected a local PostgreSQL URL without options for {role}")
    return url


def _verify_database(connection: Connection, expected: str | None) -> None:
    name, address = connection.execute(
        text("SELECT current_database(), inet_server_addr()")
    ).one()
    if name != expected or address is None or not ip_address(str(address)).is_loopback:
        raise ValueError("Connected database does not match the requested local target")
    connection.exec_driver_sql("SET LOCAL search_path TO public")
    revisions = connection.execute(
        text("SELECT version_num FROM public.alembic_version")
    ).scalars().all()
    if revisions != [SCHEMA_REVISION]:
        raise ValueError(f"{name} must be at Alembic revision {SCHEMA_REVISION}")


def _export_query(table: Table, tables: list[Table]) -> Select:
    if table.name == SYNC_RUN_TABLE:
        references = union(*[
            select(t.c.last_sync_run_id).where(t.c.last_sync_run_id.is_not(None))
            for t in tables if "last_sync_run_id" in t.c
        ])
        return select(
            table.c.id,
            (literal("demo-run-") + cast(table.c.id, String)).label("idempotency_key"),
            table.c.provider,
            table.c.dataset,
            table.c.status,
            table.c.started_at,
            table.c.completed_at,
        ).where(table.c.id.in_(references))

    columns = []
    for column in table.c:
        if column.name in {"provider_source_id", "date_of_birth"}:
            continue
        if table.name == IDENTITY_TABLE and column.name == "provider_player_id":
            column = (literal("demo-player-") + cast(table.c.id, String)).label(column.name)
        columns.append(column)
    return select(*columns)


def _leaderboard(
    connection: Connection, season: int, cutoff: datetime
) -> NCAABreakoutLeaderboardResponse:
    with Session(connection) as session:
        return NCAABreakoutReadService(session, evaluation_cutoff=cutoff).leaderboard(
            season=season, limit=25, offset=0
        )


def prepare_demo(
    source_url: str, demo_url: str, season: int, cutoff: datetime
) -> dict[str, object]:
    source_address = _local_url(source_url, demo=False)
    demo_address = _local_url(demo_url, demo=True)
    source_engine = create_engine(source_address, hide_parameters=True)
    demo_engine = create_engine(demo_address, hide_parameters=True)
    tables = [t for t in Base.metadata.sorted_tables if t.name in DEMO_TABLES]
    counts = {}
    try:
        with source_engine.connect() as source, demo_engine.begin() as destination:
            source.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            _verify_database(source, source_address.database)
            _verify_database(destination, demo_address.database)
            for table in Base.metadata.sorted_tables:
                if destination.execute(select(table.c.id).limit(1)).first() is not None:
                    raise ValueError(f"Demo destination must be empty; found rows in {table.name}")

            for table in tables:
                count = 0
                query = _export_query(table, tables).execution_options(yield_per=2000)
                with source.execute(query) as result:
                    for batch in result.mappings().partitions():
                        destination.execute(insert(table), [dict(row) for row in batch])
                        count += len(batch)
                counts[table.name] = count

            expected = _leaderboard(source, season, cutoff)
            actual = _leaderboard(destination, season, cutoff)
            if not expected.items or not expected.metadata.input_fingerprint:
                raise ValueError("Source Breakout is empty at this cutoff; choose a verified populated cutoff")
            if actual != expected:
                raise ValueError("Sanitized demo Breakout results differ from the source snapshot")

        return {
            "table_counts": counts,
            "season": season,
            "evaluation_cutoff": cutoff.isoformat(),
            "scored_athletes": actual.metadata.cohort.scored_athletes,
            "leaderboard_rows_compared": len(actual.items),
            "input_fingerprint": actual.metadata.input_fingerprint,
        }
    finally:
        source_engine.dispose()
        demo_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", required=True, type=int)
    parser.add_argument(
        "--evaluation-cutoff", required=True, type=date.fromisoformat,
        help="Completed UTC date (YYYY-MM-DD) with a populated source cohort",
    )
    args = parser.parse_args()
    demo_url = os.getenv("ATHENA_DEMO_DATABASE_URL")
    if not demo_url:
        parser.error("Set ATHENA_DEMO_DATABASE_URL to an empty, migrated local demo database")
    cutoff = datetime.combine(args.evaluation_cutoff, time.max, tzinfo=timezone.utc)
    print(json.dumps(prepare_demo(settings.database_url, demo_url, args.season, cutoff), indent=2))


if __name__ == "__main__":
    main()
