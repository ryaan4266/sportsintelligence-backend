"""Create the complete Athena baseline schema.

Revision ID: 20260902_01
Revises: None
Create Date: 2026-09-02
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260902_01"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "teams",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("city", sa.String(length=100), nullable=False),
        sa.Column("abbreviation", sa.String(length=5), nullable=False),
        sa.Column("conference", sa.String(length=50), nullable=False),
        sa.Column("division", sa.String(length=50), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_teams_abbreviation", "teams", ["abbreviation"], unique=True)

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    # The unique email index enforces uniqueness and serves the login lookup; a
    # second non-unique index on the same column would add write cost, not value.
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "games",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("home_team_id", sa.Integer(), nullable=False),
        sa.Column("away_team_id", sa.Integer(), nullable=False),
        sa.Column("home_score", sa.Integer(), nullable=True),
        sa.Column("away_score", sa.Integer(), nullable=True),
        sa.Column("game_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.CheckConstraint(
            "away_score IS NULL OR away_score >= 0",
            name="ck_games_away_score_non_negative",
        ),
        sa.CheckConstraint(
            "home_team_id != away_team_id",
            name="ck_games_different_teams",
        ),
        sa.CheckConstraint(
            "home_score IS NULL OR home_score >= 0",
            name="ck_games_home_score_non_negative",
        ),
        sa.ForeignKeyConstraint(["away_team_id"], ["teams.id"]),
        sa.ForeignKeyConstraint(["home_team_id"], ["teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "home_team_id",
            "away_team_id",
            "game_date",
            name="uq_games_matchup_date",
        ),
    )
    op.create_index("ix_games_away_team_id", "games", ["away_team_id"], unique=False)
    op.create_index("ix_games_game_date", "games", ["game_date"], unique=False)
    op.create_index("ix_games_home_team_id", "games", ["home_team_id"], unique=False)

    op.create_table(
        "players",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("first_name", sa.String(length=80), nullable=False),
        sa.Column("last_name", sa.String(length=80), nullable=False),
        sa.Column("position", sa.String(length=20), nullable=False),
        sa.Column("jersey_number", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("team_id", "jersey_number", name="uq_players_team_jersey_number"),
    )
    op.create_index("ix_players_team_id", "players", ["team_id"], unique=False)

    op.create_table(
        "player_game_stats",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.Column("rebounds", sa.Integer(), nullable=False),
        sa.Column("assists", sa.Integer(), nullable=False),
        sa.Column("steals", sa.Integer(), nullable=False),
        sa.Column("blocks", sa.Integer(), nullable=False),
        sa.Column("turnovers", sa.Integer(), nullable=False),
        sa.Column("minutes", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.CheckConstraint(
            "assists >= 0", name="ck_player_game_stats_assists_non_negative"
        ),
        sa.CheckConstraint(
            "blocks >= 0", name="ck_player_game_stats_blocks_non_negative"
        ),
        sa.CheckConstraint(
            "minutes >= 0", name="ck_player_game_stats_minutes_non_negative"
        ),
        sa.CheckConstraint(
            "points >= 0", name="ck_player_game_stats_points_non_negative"
        ),
        sa.CheckConstraint(
            "rebounds >= 0", name="ck_player_game_stats_rebounds_non_negative"
        ),
        sa.CheckConstraint(
            "steals >= 0", name="ck_player_game_stats_steals_non_negative"
        ),
        sa.CheckConstraint(
            "turnovers >= 0", name="ck_player_game_stats_turnovers_non_negative"
        ),
        sa.ForeignKeyConstraint(["game_id"], ["games.id"]),
        sa.ForeignKeyConstraint(["player_id"], ["players.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "player_id", "game_id", name="uq_player_game_stats_player_game"
        ),
    )
    op.create_index(
        "ix_player_game_stats_game_id",
        "player_game_stats",
        ["game_id"],
        unique=False,
    )
    op.create_index(
        "ix_player_game_stats_player_id",
        "player_game_stats",
        ["player_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_player_game_stats_player_id", table_name="player_game_stats")
    op.drop_index("ix_player_game_stats_game_id", table_name="player_game_stats")
    op.drop_table("player_game_stats")
    op.drop_index("ix_players_team_id", table_name="players")
    op.drop_table("players")
    op.drop_index("ix_games_home_team_id", table_name="games")
    op.drop_index("ix_games_game_date", table_name="games")
    op.drop_index("ix_games_away_team_id", table_name="games")
    op.drop_table("games")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
    op.drop_index("ix_teams_abbreviation", table_name="teams")
    op.drop_table("teams")
