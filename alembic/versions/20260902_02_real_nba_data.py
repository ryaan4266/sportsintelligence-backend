"""Add provider identity and real NBA roster support.

Revision ID: 20260902_02
Revises: 20260902_01
Create Date: 2026-09-02
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260902_02"
down_revision: str | None = "20260902_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


PAIR_CHECK = (
    "(provider IS NULL AND external_id IS NULL) OR "
    "(provider IS NOT NULL AND external_id IS NOT NULL)"
)


def upgrade() -> None:
    with op.batch_alter_table("teams") as batch_op:
        batch_op.add_column(sa.Column("provider", sa.String(length=50), nullable=True))
        batch_op.add_column(
            sa.Column("external_id", sa.String(length=100), nullable=True)
        )
        batch_op.create_check_constraint(
            "ck_teams_provider_external_id_pair", PAIR_CHECK
        )
        batch_op.create_unique_constraint(
            "uq_teams_provider_external_id", ["provider", "external_id"]
        )

    with op.batch_alter_table("players") as batch_op:
        batch_op.alter_column("team_id", existing_type=sa.Integer(), nullable=True)
        batch_op.alter_column("jersey_number", existing_type=sa.Integer(), nullable=True)
        batch_op.add_column(
            sa.Column(
                "is_active",
                sa.Boolean(),
                server_default=sa.true(),
                nullable=False,
            )
        )
        batch_op.add_column(sa.Column("provider", sa.String(length=50), nullable=True))
        batch_op.add_column(
            sa.Column("external_id", sa.String(length=100), nullable=True)
        )
        batch_op.drop_constraint("uq_players_team_jersey_number", type_="unique")
        batch_op.create_check_constraint(
            "ck_players_provider_external_id_pair", PAIR_CHECK
        )
        batch_op.create_unique_constraint(
            "uq_players_provider_external_id", ["provider", "external_id"]
        )

    with op.batch_alter_table("games") as batch_op:
        batch_op.add_column(sa.Column("provider", sa.String(length=50), nullable=True))
        batch_op.add_column(
            sa.Column("external_id", sa.String(length=100), nullable=True)
        )
        batch_op.create_check_constraint(
            "ck_games_provider_external_id_pair", PAIR_CHECK
        )
        batch_op.create_unique_constraint(
            "uq_games_provider_external_id", ["provider", "external_id"]
        )

    with op.batch_alter_table("player_game_stats") as batch_op:
        batch_op.add_column(sa.Column("team_id", sa.Integer(), nullable=True))

    op.execute(
        sa.text(
            "UPDATE player_game_stats SET team_id = "
            "(SELECT players.team_id FROM players "
            "WHERE players.id = player_game_stats.player_id)"
        )
    )

    with op.batch_alter_table("player_game_stats") as batch_op:
        batch_op.create_foreign_key(
            "fk_player_game_stats_team_id_teams",
            "teams",
            ["team_id"],
            ["id"],
        )


def downgrade() -> None:
    with op.batch_alter_table("player_game_stats") as batch_op:
        batch_op.drop_constraint(
            "fk_player_game_stats_team_id_teams", type_="foreignkey"
        )
        batch_op.drop_column("team_id")

    with op.batch_alter_table("games") as batch_op:
        batch_op.drop_constraint("uq_games_provider_external_id", type_="unique")
        batch_op.drop_constraint("ck_games_provider_external_id_pair", type_="check")
        batch_op.drop_column("external_id")
        batch_op.drop_column("provider")

    with op.batch_alter_table("players") as batch_op:
        batch_op.drop_constraint("uq_players_provider_external_id", type_="unique")
        batch_op.drop_constraint("ck_players_provider_external_id_pair", type_="check")
        batch_op.drop_column("external_id")
        batch_op.drop_column("provider")
        batch_op.drop_column("is_active")
        batch_op.alter_column("jersey_number", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column("team_id", existing_type=sa.Integer(), nullable=False)
        batch_op.create_unique_constraint(
            "uq_players_team_jersey_number", ["team_id", "jersey_number"]
        )

    with op.batch_alter_table("teams") as batch_op:
        batch_op.drop_constraint("uq_teams_provider_external_id", type_="unique")
        batch_op.drop_constraint("ck_teams_provider_external_id_pair", type_="check")
        batch_op.drop_column("external_id")
        batch_op.drop_column("provider")
