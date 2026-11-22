"""Add durable NCAA synchronization discrepancies.

Revision ID: 20261122_06
Revises: 20261117_05
Create Date: 2026-11-22

This migration is additive. It creates only the NCAA synchronization
discrepancy table and its indexes; existing NCAA and NBA records are untouched.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20261122_06"
down_revision: str | None = "20261117_05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect_name = op.get_bind().dialect.name
    evidence_type = sa.JSON().with_variant(
        postgresql.JSONB(astext_type=sa.Text()),
        "postgresql",
    )
    evidence_size_check = (
        "length(CAST(evidence AS TEXT)) <= 16384"
        if dialect_name == "sqlite"
        else "octet_length(CAST(evidence AS TEXT)) <= 16384"
    )
    op.create_table(
        "ncaa_sync_discrepancies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sync_run_id", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=100), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("dataset", sa.String(length=80), nullable=False),
        sa.Column("message", sa.String(length=2000), nullable=False),
        sa.Column("season_year", sa.Integer(), nullable=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_game_id", sa.String(length=100), nullable=True),
        sa.Column("provider_team_id", sa.String(length=100), nullable=True),
        sa.Column("provider_player_id", sa.String(length=100), nullable=True),
        sa.Column(
            "evidence",
            evidence_type,
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "resolution_status",
            sa.String(length=20),
            server_default="open",
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(length=200), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            evidence_size_check,
            name="ck_ncaa_sync_discrepancies_evidence_size",
        ),
        sa.CheckConstraint(
            "length(fingerprint) = 64",
            name="ck_ncaa_sync_discrepancies_fingerprint_length",
        ),
        sa.CheckConstraint(
            "resolution_note IS NULL OR length(resolution_note) <= 2000",
            name="ck_ncaa_sync_discrepancies_resolution_note_length",
        ),
        sa.CheckConstraint(
            "(resolution_status = 'open' AND resolved_at IS NULL "
            "AND resolved_by IS NULL AND resolution_note IS NULL) OR "
            "(resolution_status = 'resolved' AND resolved_at IS NOT NULL "
            "AND resolved_by IS NOT NULL)",
            name="ck_ncaa_sync_discrepancies_resolution",
        ),
        sa.CheckConstraint(
            "severity IN ('info', 'warning', 'error')",
            name="ck_ncaa_sync_discrepancies_severity",
        ),
        sa.CheckConstraint(
            "window_start IS NULL AND window_end IS NULL OR "
            "window_start IS NOT NULL AND window_end IS NOT NULL "
            "AND window_start <= window_end",
            name="ck_ncaa_sync_discrepancies_window",
        ),
        sa.ForeignKeyConstraint(
            ["sync_run_id"],
            ["ncaa_data_sync_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "sync_run_id",
            "fingerprint",
            name="uq_ncaa_sync_discrepancies_run_fingerprint",
        ),
    )
    op.create_index(
        "ix_ncaa_sync_discrepancies_code_created_at",
        "ncaa_sync_discrepancies",
        ["code", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_sync_discrepancies_provider_game",
        "ncaa_sync_discrepancies",
        ["provider_game_id"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_sync_discrepancies_unresolved",
        "ncaa_sync_discrepancies",
        ["resolution_status", "severity", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ncaa_sync_discrepancies_unresolved",
        table_name="ncaa_sync_discrepancies",
    )
    op.drop_index(
        "ix_ncaa_sync_discrepancies_provider_game",
        table_name="ncaa_sync_discrepancies",
    )
    op.drop_index(
        "ix_ncaa_sync_discrepancies_code_created_at",
        table_name="ncaa_sync_discrepancies",
    )
    op.drop_table("ncaa_sync_discrepancies")
