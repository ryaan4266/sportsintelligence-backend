"""Add authenticated NCAA player watchlists.

Revision ID: 20261210_07
Revises: 20261122_06
Create Date: 2026-12-10

This migration is additive and scoped to one identity-only watchlist table. It
does not alter NCAA identities, statistics, scoring, synchronization, or users.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261210_07"
down_revision: str | None = "20261122_06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ncaa_watchlist_entries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), nullable=False),
        sa.Column("athlete_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["athlete_id"],
            ["ncaa_athletes.id"],
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "owner_user_id",
            "athlete_id",
            name="uq_ncaa_watchlist_entries_owner_athlete",
        ),
    )
    op.create_index(
        "ix_ncaa_watchlist_entries_athlete",
        "ncaa_watchlist_entries",
        ["athlete_id"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_watchlist_entries_owner_created",
        "ncaa_watchlist_entries",
        ["owner_user_id", "created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ncaa_watchlist_entries_owner_created",
        table_name="ncaa_watchlist_entries",
    )
    op.drop_index(
        "ix_ncaa_watchlist_entries_athlete",
        table_name="ncaa_watchlist_entries",
    )
    op.drop_table("ncaa_watchlist_entries")
