from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from app.config import settings


PROJECT_ROOT = Path(__file__).resolve().parents[1]
NCAA_TABLES = {
    "ncaa_ap_poll_rankings",
    "ncaa_ap_poll_snapshots",
    "ncaa_athletes",
    "ncaa_conferences",
    "ncaa_data_sync_runs",
    "ncaa_external_player_identities",
    "ncaa_games",
    "ncaa_player_game_stats",
    "ncaa_player_season_stats",
    "ncaa_roster_memberships",
    "ncaa_seasons",
    "ncaa_sync_discrepancies",
    "ncaa_team_seasons",
    "ncaa_teams",
    "ncaa_watchlist_entries",
}
EXPECTED_TABLES = {
    "alembic_version",
    "games",
    "player_game_stats",
    "players",
    "teams",
    "users",
} | NCAA_TABLES


def test_baseline_upgrade_constraints_and_downgrade(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "migration.db"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    # Other tests may already have evaluated this cached setting.
    monkeypatch.setattr(settings, "database_url", database_url)

    config = Config(PROJECT_ROOT / "alembic.ini")
    command.upgrade(config, "head")

    engine = sa.create_engine(database_url)
    inspector = sa.inspect(engine)
    assert set(inspector.get_table_names()) == EXPECTED_TABLES

    user_columns = {column["name"]: column for column in inspector.get_columns("users")}
    assert user_columns["email"]["nullable"] is False
    assert user_columns["password_hash"]["nullable"] is False
    assert user_columns["is_active"]["nullable"] is False
    assert user_columns["created_at"]["nullable"] is False

    user_indexes = {index["name"]: index for index in inspector.get_indexes("users")}
    assert user_indexes["ix_users_email"]["unique"] == 1

    stats_foreign_keys = {
        tuple(foreign_key["constrained_columns"]): foreign_key["referred_table"]
        for foreign_key in inspector.get_foreign_keys("player_game_stats")
    }
    assert stats_foreign_keys == {
        ("game_id",): "games",
        ("player_id",): "players",
        ("team_id",): "teams",
    }

    users = sa.Table("users", sa.MetaData(), autoload_with=engine)
    with engine.begin() as connection:
        connection.execute(
            users.insert().values(
                email="analyst@example.com",
                password_hash="not-a-real-hash",
                is_active=True,
            )
        )

    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                users.insert().values(
                    email="analyst@example.com",
                    password_hash="another-not-real-hash",
                    is_active=True,
                )
            )

    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                users.insert().values(email="missing-fields@example.com")
            )

    engine.dispose()
    command.downgrade(config, "base")
    remaining_tables = set(sa.inspect(sa.create_engine(database_url)).get_table_names())
    assert remaining_tables == {"alembic_version"}


def test_real_nba_upgrade_and_downgrade_are_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'phase-7b-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(PROJECT_ROOT / "alembic.ini")

    command.upgrade(config, "20260902_01")
    engine = sa.create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO teams "
                "(id, name, city, abbreviation, conference, division) VALUES "
                "(1, 'One', 'First', 'ONE', 'East', 'Atlantic'), "
                "(2, 'Two', 'Second', 'TWO', 'West', 'Pacific')"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO players "
                "(id, team_id, first_name, last_name, position, jersey_number) "
                "VALUES (1, 1, 'Test', 'Player', 'G', 1)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO games "
                "(id, home_team_id, away_team_id, game_date, status) "
                "VALUES (1, 1, 2, '2026-01-01 00:00:00', 'completed')"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO player_game_stats "
                "(id, player_id, game_id, points, rebounds, assists, steals, "
                "blocks, turnovers, minutes) "
                "VALUES (1, 1, 1, 1, 1, 1, 1, 1, 1, 1.00)"
            )
        )
    engine.dispose()

    command.upgrade(config, "head")
    engine = sa.create_engine(database_url)
    inspector = sa.inspect(engine)
    assert {"provider", "external_id"} <= {
        column["name"] for column in inspector.get_columns("teams")
    }
    player_columns = {
        column["name"]: column for column in inspector.get_columns("players")
    }
    assert player_columns["team_id"]["nullable"] is True
    assert player_columns["jersey_number"]["nullable"] is True
    assert player_columns["is_active"]["nullable"] is False
    assert player_columns["activity_status"]["nullable"] is False
    assert {
        column["name"] for column in inspector.get_columns("teams")
    } >= {"roster_verified_at"}
    assert {
        column["name"] for column in inspector.get_columns("games")
    } >= {"period", "clock", "is_postponed", "provider_updated_at"}
    stat_columns = {
        column["name"]: column
        for column in inspector.get_columns("player_game_stats")
    }
    assert stat_columns["team_id"]["nullable"] is True
    with engine.connect() as connection:
        assert connection.scalar(
            sa.text("SELECT team_id FROM player_game_stats WHERE id = 1")
        ) == 1
        assert connection.scalar(
            sa.text("SELECT activity_status FROM players WHERE id = 1")
        ) == "unverified"
    player_uniques = {
        constraint["name"] for constraint in inspector.get_unique_constraints("players")
    }
    assert "uq_players_provider_external_id" in player_uniques
    assert "uq_players_team_jersey_number" not in player_uniques
    engine.dispose()

    command.downgrade(config, "20260902_01")
    inspector = sa.inspect(sa.create_engine(database_url))
    assert "provider" not in {
        column["name"] for column in inspector.get_columns("teams")
    }
    player_columns = {
        column["name"]: column for column in inspector.get_columns("players")
    }
    assert player_columns["team_id"]["nullable"] is False
    assert player_columns["jersey_number"]["nullable"] is False
    assert "is_active" not in player_columns
    assert "team_id" not in {
        column["name"] for column in inspector.get_columns("player_game_stats")
    }
    assert "uq_players_team_jersey_number" in {
        constraint["name"] for constraint in inspector.get_unique_constraints("players")
    }


def test_ncaa_migration_is_additive_and_has_expected_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'ncaa-foundation.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(PROJECT_ROOT / "alembic.ini")

    command.upgrade(config, "20261114_04")
    engine = sa.create_engine(database_url)
    inspector = sa.inspect(engine)
    legacy_tables = set(inspector.get_table_names())
    legacy_columns = {
        table: tuple(column["name"] for column in inspector.get_columns(table))
        for table in legacy_tables
        if table != "alembic_version"
    }
    engine.dispose()

    command.upgrade(config, "head")
    engine = sa.create_engine(database_url)
    inspector = sa.inspect(engine)
    assert NCAA_TABLES <= set(inspector.get_table_names())
    assert {
        table: tuple(column["name"] for column in inspector.get_columns(table))
        for table in legacy_columns
    } == legacy_columns

    stat_foreign_keys = {
        tuple(foreign_key["constrained_columns"]): foreign_key["referred_table"]
        for foreign_key in inspector.get_foreign_keys("ncaa_player_season_stats")
    }
    assert stat_foreign_keys == {
        ("athlete_id",): "ncaa_athletes",
        ("last_sync_run_id",): "ncaa_data_sync_runs",
        ("season_id",): "ncaa_seasons",
        ("team_id",): "ncaa_teams",
    }
    stat_uniques = {
        constraint["name"]
        for constraint in inspector.get_unique_constraints(
            "ncaa_player_season_stats"
        )
    }
    assert "uq_ncaa_player_season_stats_season_team_athlete" in stat_uniques
    poll_columns = {
        column["name"]: column
        for column in inspector.get_columns("ncaa_ap_poll_rankings")
    }
    assert poll_columns["ranking"]["nullable"] is True
    assert {
        column["name"]: column
        for column in inspector.get_columns("ncaa_roster_memberships")
    }["raw_position"]["nullable"] is True
    discrepancy_foreign_keys = {
        tuple(foreign_key["constrained_columns"]): foreign_key["referred_table"]
        for foreign_key in inspector.get_foreign_keys(
            "ncaa_sync_discrepancies"
        )
    }
    assert discrepancy_foreign_keys == {
        ("sync_run_id",): "ncaa_data_sync_runs"
    }
    discrepancy_uniques = {
        constraint["name"]
        for constraint in inspector.get_unique_constraints(
            "ncaa_sync_discrepancies"
        )
    }
    assert "uq_ncaa_sync_discrepancies_run_fingerprint" in (
        discrepancy_uniques
    )
    discrepancy_indexes = {
        index["name"]
        for index in inspector.get_indexes("ncaa_sync_discrepancies")
    }
    assert discrepancy_indexes == {
        "ix_ncaa_sync_discrepancies_code_created_at",
        "ix_ncaa_sync_discrepancies_provider_game",
        "ix_ncaa_sync_discrepancies_unresolved",
    }
    engine.dispose()

    command.downgrade(config, "20261114_04")
    inspector = sa.inspect(sa.create_engine(database_url))
    assert not (NCAA_TABLES & set(inspector.get_table_names()))
    assert legacy_tables == set(inspector.get_table_names())


def test_discrepancy_migration_is_additive_and_reversible(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'discrepancy-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(PROJECT_ROOT / "alembic.ini")
    command.upgrade(config, "20261117_05")

    engine = sa.create_engine(database_url)
    before_tables = set(sa.inspect(engine).get_table_names())
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO ncaa_data_sync_runs "
                "(id, idempotency_key, provider, dataset, season_year, status, "
                "request_count) VALUES "
                "(1, 'migration-preservation', 'cbbd', 'game_level', 2027, "
                "'succeeded', 0)"
            )
        )
    engine.dispose()

    command.upgrade(config, "20261122_06")
    engine = sa.create_engine(database_url)
    after_tables = set(sa.inspect(engine).get_table_names())
    assert after_tables - before_tables == {"ncaa_sync_discrepancies"}
    with engine.connect() as connection:
        assert connection.scalar(
            sa.text(
                "SELECT id FROM ncaa_data_sync_runs "
                "WHERE idempotency_key = 'migration-preservation'"
            )
        ) == 1
    engine.dispose()

    command.downgrade(config, "20261117_05")
    engine = sa.create_engine(database_url)
    assert set(sa.inspect(engine).get_table_names()) == before_tables
    with engine.connect() as connection:
        assert connection.scalar(
            sa.text(
                "SELECT id FROM ncaa_data_sync_runs "
                "WHERE idempotency_key = 'migration-preservation'"
            )
        ) == 1
    engine.dispose()


def test_watchlist_migration_is_additive_constrained_and_reversible(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'watchlist-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(PROJECT_ROOT / "alembic.ini")
    command.upgrade(config, "20261122_06")

    engine = sa.create_engine(database_url)
    before_tables = set(sa.inspect(engine).get_table_names())
    with engine.begin() as connection:
        connection.execute(sa.text("PRAGMA foreign_keys=ON"))
        connection.execute(
            sa.text(
                "INSERT INTO users (id, email, password_hash, is_active) VALUES "
                "(1, 'watchlist-owner@example.com', 'not-a-real-hash', 1), "
                "(2, 'other-owner@example.com', 'not-a-real-hash', 1)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO ncaa_athletes (id, display_name) VALUES "
                "(1, 'Canonical Athlete')"
            )
        )
    engine.dispose()

    command.upgrade(config, "head")
    engine = sa.create_engine(database_url)
    inspector = sa.inspect(engine)
    assert set(inspector.get_table_names()) - before_tables == {
        "ncaa_watchlist_entries"
    }
    columns = {column["name"]: column for column in inspector.get_columns(
        "ncaa_watchlist_entries"
    )}
    assert set(columns) == {"id", "owner_user_id", "athlete_id", "created_at"}
    assert all(columns[name]["nullable"] is False for name in columns)
    assert {
        constraint["name"]: tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints("ncaa_watchlist_entries")
    } == {
        "uq_ncaa_watchlist_entries_owner_athlete": (
            "owner_user_id",
            "athlete_id",
        )
    }
    assert {
        index["name"] for index in inspector.get_indexes("ncaa_watchlist_entries")
    } == {
        "ix_ncaa_watchlist_entries_athlete",
        "ix_ncaa_watchlist_entries_owner_created",
    }
    foreign_keys = {
        tuple(foreign_key["constrained_columns"]): (
            foreign_key["referred_table"],
            foreign_key["options"].get("ondelete"),
        )
        for foreign_key in inspector.get_foreign_keys("ncaa_watchlist_entries")
    }
    assert foreign_keys == {
        ("athlete_id",): ("ncaa_athletes", None),
        ("owner_user_id",): ("users", "CASCADE"),
    }

    with engine.begin() as connection:
        connection.execute(sa.text("PRAGMA foreign_keys=ON"))
        connection.execute(
            sa.text(
                "INSERT INTO ncaa_watchlist_entries "
                "(owner_user_id, athlete_id) VALUES (1, 1)"
            )
        )
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(sa.text("PRAGMA foreign_keys=ON"))
            connection.execute(
                sa.text(
                    "INSERT INTO ncaa_watchlist_entries "
                    "(owner_user_id, athlete_id) VALUES (1, 1)"
                )
            )
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(sa.text("PRAGMA foreign_keys=ON"))
            connection.execute(sa.text("DELETE FROM ncaa_athletes WHERE id = 1"))
    with engine.begin() as connection:
        connection.execute(sa.text("PRAGMA foreign_keys=ON"))
        connection.execute(sa.text("DELETE FROM users WHERE id = 1"))
        assert connection.scalar(
            sa.text("SELECT count(*) FROM ncaa_watchlist_entries")
        ) == 0
    engine.dispose()

    command.downgrade(config, "20261122_06")
    engine = sa.create_engine(database_url)
    assert set(sa.inspect(engine).get_table_names()) == before_tables
    with engine.connect() as connection:
        assert connection.scalar(
            sa.text("SELECT display_name FROM ncaa_athletes WHERE id = 1")
        ) == "Canonical Athlete"
        assert connection.scalar(
            sa.text("SELECT email FROM users WHERE id = 2")
        ) == "other-owner@example.com"
    engine.dispose()
