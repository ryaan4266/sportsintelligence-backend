"""Preserve real provider game state for the NBA Game Centre.

Revision ID: 20261114_04
Revises: 20261113_03
Create Date: 2026-11-14

This migration is deliberately additive. Existing games remain valid and no
scores, statuses, or provider identities are rewritten.
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261114_04"
down_revision: str | None = "20261113_03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("games") as batch_op:
        batch_op.add_column(sa.Column("period", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("clock", sa.String(length=20), nullable=True))
        batch_op.add_column(
            sa.Column(
                "is_postponed",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.create_check_constraint(
            "ck_games_period_non_negative",
            "period IS NULL OR period >= 0",
        )


def downgrade() -> None:
    with op.batch_alter_table("games") as batch_op:
        batch_op.drop_constraint("ck_games_period_non_negative", type_="check")
        batch_op.drop_column("provider_updated_at")
        batch_op.drop_column("is_postponed")
        batch_op.drop_column("clock")
        batch_op.drop_column("period")
