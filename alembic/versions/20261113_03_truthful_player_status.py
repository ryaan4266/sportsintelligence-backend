"""Represent player activity uncertainty and roster verification.

Revision ID: 20261113_03
Revises: 20260902_02
Create Date: 2026-11-13

The new player column deliberately defaults every existing row to ``unverified``.
An old ``is_active=False`` value is not evidence that a catalog player retired.
Only a later verified roster synchronization may assign a verified status.
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261113_03"
down_revision: str | None = "20260902_02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("teams") as batch_op:
        batch_op.add_column(
            sa.Column("roster_verified_at", sa.DateTime(timezone=True), nullable=True)
        )

    with op.batch_alter_table("players") as batch_op:
        batch_op.add_column(
            sa.Column(
                "activity_status",
                sa.String(length=30),
                server_default="unverified",
                nullable=False,
            )
        )
        batch_op.create_check_constraint(
            "ck_players_activity_status",
            "activity_status IN ('verified_active', 'verified_inactive', 'unverified')",
        )


def downgrade() -> None:
    with op.batch_alter_table("players") as batch_op:
        batch_op.drop_constraint("ck_players_activity_status", type_="check")
        batch_op.drop_column("activity_status")

    with op.batch_alter_table("teams") as batch_op:
        batch_op.drop_column("roster_verified_at")
