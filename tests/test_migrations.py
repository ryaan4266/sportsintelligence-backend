from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from app.config import settings


PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TABLES = {
    "alembic_version",
    "games",
    "player_game_stats",
    "players",
    "teams",
    "users",
}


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
