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
    assert stats_foreign_keys == {("game_id",): "games", ("player_id",): "players"}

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
