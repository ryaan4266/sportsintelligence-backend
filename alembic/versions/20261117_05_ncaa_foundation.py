"""Add the NCAA data foundation.

Revision ID: 20261117_05
Revises: 20261114_04
Create Date: 2026-11-17

This migration is additive. It creates only NCAA-specific tables and leaves the
legacy NBA schema unchanged.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261117_05"
down_revision: str | None = "20261114_04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ncaa_data_sync_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("dataset", sa.String(length=80), nullable=False),
        sa.Column("season_year", sa.Integer(), nullable=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="running",
            nullable=False,
        ),
        sa.Column(
            "request_count", sa.Integer(), server_default="0", nullable=False
        ),
        sa.Column("records_received", sa.Integer(), nullable=True),
        sa.Column("records_applied", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "request_count >= 0",
            name="ck_ncaa_sync_runs_request_count_non_negative",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_ncaa_sync_runs_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_ncaa_sync_runs_idempotency_key"
        ),
    )
    op.create_index(
        "ix_ncaa_sync_runs_provider_dataset",
        "ncaa_data_sync_runs",
        ["provider", "dataset"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_sync_runs_status_started_at",
        "ncaa_data_sync_runs",
        ["status", "started_at"],
        unique=False,
    )

    op.create_table(
        "ncaa_seasons",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ending_year", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=20), nullable=False),
        sa.Column(
            "is_current",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "ending_year >= 1893", name="ck_ncaa_seasons_ending_year"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ending_year", name="uq_ncaa_seasons_ending_year"),
    )

    op.create_table(
        "ncaa_conferences",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_conference_id", sa.String(length=100), nullable=False),
        sa.Column("provider_source_id", sa.String(length=100), nullable=True),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("abbreviation", sa.String(length=30), nullable=False),
        sa.Column("short_name", sa.String(length=100), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "provider_conference_id",
            name="uq_ncaa_conferences_provider_id",
        ),
    )
    op.create_index(
        "ix_ncaa_conferences_abbreviation",
        "ncaa_conferences",
        ["abbreviation"],
        unique=False,
    )

    op.create_table(
        "ncaa_teams",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_team_id", sa.String(length=100), nullable=False),
        sa.Column("provider_source_id", sa.String(length=100), nullable=True),
        sa.Column("school", sa.String(length=150), nullable=False),
        sa.Column("mascot", sa.String(length=100), nullable=True),
        sa.Column("abbreviation", sa.String(length=20), nullable=True),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "provider_team_id", name="uq_ncaa_teams_provider_id"
        ),
    )
    op.create_index(
        "ix_ncaa_teams_school", "ncaa_teams", ["school"], unique=False
    )

    op.create_table(
        "ncaa_athletes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("first_name", sa.String(length=100), nullable=True),
        sa.Column("last_name", sa.String(length=100), nullable=True),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ncaa_athletes_display_name",
        "ncaa_athletes",
        ["display_name"],
        unique=False,
    )

    op.create_table(
        "ncaa_team_seasons",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("conference_id", sa.Integer(), nullable=True),
        sa.Column(
            "is_division_i",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("directory_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["conference_id"], ["ncaa_conferences.id"]),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.ForeignKeyConstraint(["season_id"], ["ncaa_seasons.id"]),
        sa.ForeignKeyConstraint(["team_id"], ["ncaa_teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "season_id", "team_id", name="uq_ncaa_team_seasons_season_team"
        ),
    )
    op.create_index(
        "ix_ncaa_team_seasons_conference",
        "ncaa_team_seasons",
        ["season_id", "conference_id"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_team_seasons_division_i",
        "ncaa_team_seasons",
        ["season_id", "is_division_i"],
        unique=False,
    )

    op.create_table(
        "ncaa_external_player_identities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("athlete_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_player_id", sa.String(length=100), nullable=False),
        sa.Column("provider_source_id", sa.String(length=100), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["athlete_id"], ["ncaa_athletes.id"]),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "provider_player_id",
            name="uq_ncaa_external_player_identities_provider_id",
        ),
        sa.UniqueConstraint(
            "provider",
            "provider_source_id",
            name="uq_ncaa_external_player_identities_source_id",
        ),
    )
    op.create_index(
        "ix_ncaa_external_player_identities_athlete",
        "ncaa_external_player_identities",
        ["athlete_id"],
        unique=False,
    )

    op.create_table(
        "ncaa_roster_memberships",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("athlete_id", sa.Integer(), nullable=False),
        sa.Column("jersey", sa.String(length=20), nullable=True),
        sa.Column("raw_position", sa.String(length=50), nullable=True),
        sa.Column("normalized_position", sa.String(length=30), nullable=True),
        sa.Column("height_inches", sa.Integer(), nullable=True),
        sa.Column("weight_pounds", sa.Integer(), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["athlete_id"], ["ncaa_athletes.id"]),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.ForeignKeyConstraint(["season_id"], ["ncaa_seasons.id"]),
        sa.ForeignKeyConstraint(["team_id"], ["ncaa_teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "season_id",
            "team_id",
            "athlete_id",
            name="uq_ncaa_roster_memberships_season_team_athlete",
        ),
    )
    op.create_index(
        "ix_ncaa_roster_memberships_athlete_season",
        "ncaa_roster_memberships",
        ["athlete_id", "season_id"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_roster_memberships_team_season",
        "ncaa_roster_memberships",
        ["team_id", "season_id"],
        unique=False,
    )

    op.create_table(
        "ncaa_player_season_stats",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("athlete_id", sa.Integer(), nullable=False),
        sa.Column("raw_position", sa.String(length=50), nullable=True),
        sa.Column("normalized_position", sa.String(length=30), nullable=True),
        sa.Column("games", sa.Integer(), nullable=True),
        sa.Column("starts", sa.Integer(), nullable=True),
        sa.Column("minutes", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column("points", sa.Integer(), nullable=True),
        sa.Column("rebounds", sa.Integer(), nullable=True),
        sa.Column("offensive_rebounds", sa.Integer(), nullable=True),
        sa.Column("defensive_rebounds", sa.Integer(), nullable=True),
        sa.Column("assists", sa.Integer(), nullable=True),
        sa.Column("steals", sa.Integer(), nullable=True),
        sa.Column("blocks", sa.Integer(), nullable=True),
        sa.Column("turnovers", sa.Integer(), nullable=True),
        sa.Column("fouls", sa.Integer(), nullable=True),
        sa.Column("field_goals_made", sa.Integer(), nullable=True),
        sa.Column("field_goals_attempted", sa.Integer(), nullable=True),
        sa.Column(
            "field_goal_percentage",
            sa.Numeric(precision=8, scale=5),
            nullable=True,
        ),
        sa.Column("two_point_made", sa.Integer(), nullable=True),
        sa.Column("two_point_attempted", sa.Integer(), nullable=True),
        sa.Column(
            "two_point_percentage",
            sa.Numeric(precision=8, scale=5),
            nullable=True,
        ),
        sa.Column("three_point_made", sa.Integer(), nullable=True),
        sa.Column("three_point_attempted", sa.Integer(), nullable=True),
        sa.Column(
            "three_point_percentage",
            sa.Numeric(precision=8, scale=5),
            nullable=True,
        ),
        sa.Column("free_throws_made", sa.Integer(), nullable=True),
        sa.Column("free_throws_attempted", sa.Integer(), nullable=True),
        sa.Column(
            "free_throw_percentage",
            sa.Numeric(precision=8, scale=5),
            nullable=True,
        ),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["athlete_id"], ["ncaa_athletes.id"]),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.ForeignKeyConstraint(["season_id"], ["ncaa_seasons.id"]),
        sa.ForeignKeyConstraint(["team_id"], ["ncaa_teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "season_id",
            "team_id",
            "athlete_id",
            name="uq_ncaa_player_season_stats_season_team_athlete",
        ),
    )
    op.create_index(
        "ix_ncaa_player_season_stats_athlete_season",
        "ncaa_player_season_stats",
        ["athlete_id", "season_id"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_player_season_stats_team_season",
        "ncaa_player_season_stats",
        ["team_id", "season_id"],
        unique=False,
    )

    op.create_table(
        "ncaa_games",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_game_id", sa.String(length=100), nullable=False),
        sa.Column("provider_source_id", sa.String(length=100), nullable=True),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("home_team_id", sa.Integer(), nullable=False),
        sa.Column("away_team_id", sa.Integer(), nullable=False),
        sa.Column("start_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("season_type", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("neutral_site", sa.Boolean(), nullable=True),
        sa.Column("conference_game", sa.Boolean(), nullable=True),
        sa.Column("home_score", sa.Integer(), nullable=True),
        sa.Column("away_score", sa.Integer(), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "home_team_id != away_team_id", name="ck_ncaa_games_different_teams"
        ),
        sa.ForeignKeyConstraint(["away_team_id"], ["ncaa_teams.id"]),
        sa.ForeignKeyConstraint(["home_team_id"], ["ncaa_teams.id"]),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.ForeignKeyConstraint(["season_id"], ["ncaa_seasons.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "provider_game_id", name="uq_ncaa_games_provider_id"
        ),
    )
    op.create_index(
        "ix_ncaa_games_season_start_date",
        "ncaa_games",
        ["season_id", "start_date"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_games_status", "ncaa_games", ["status"], unique=False
    )

    op.create_table(
        "ncaa_player_game_stats",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("athlete_id", sa.Integer(), nullable=False),
        sa.Column("raw_position", sa.String(length=50), nullable=True),
        sa.Column("normalized_position", sa.String(length=30), nullable=True),
        sa.Column("starter", sa.Boolean(), nullable=True),
        sa.Column("ejected", sa.Boolean(), nullable=True),
        sa.Column("minutes", sa.Numeric(precision=7, scale=2), nullable=True),
        sa.Column("points", sa.Integer(), nullable=True),
        sa.Column("rebounds", sa.Integer(), nullable=True),
        sa.Column("offensive_rebounds", sa.Integer(), nullable=True),
        sa.Column("defensive_rebounds", sa.Integer(), nullable=True),
        sa.Column("assists", sa.Integer(), nullable=True),
        sa.Column("steals", sa.Integer(), nullable=True),
        sa.Column("blocks", sa.Integer(), nullable=True),
        sa.Column("turnovers", sa.Integer(), nullable=True),
        sa.Column("fouls", sa.Integer(), nullable=True),
        sa.Column("field_goals_made", sa.Integer(), nullable=True),
        sa.Column("field_goals_attempted", sa.Integer(), nullable=True),
        sa.Column("two_point_made", sa.Integer(), nullable=True),
        sa.Column("two_point_attempted", sa.Integer(), nullable=True),
        sa.Column("three_point_made", sa.Integer(), nullable=True),
        sa.Column("three_point_attempted", sa.Integer(), nullable=True),
        sa.Column("free_throws_made", sa.Integer(), nullable=True),
        sa.Column("free_throws_attempted", sa.Integer(), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["athlete_id"], ["ncaa_athletes.id"]),
        sa.ForeignKeyConstraint(["game_id"], ["ncaa_games.id"]),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.ForeignKeyConstraint(["team_id"], ["ncaa_teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "game_id",
            "team_id",
            "athlete_id",
            name="uq_ncaa_player_game_stats_game_team_athlete",
        ),
    )
    op.create_index(
        "ix_ncaa_player_game_stats_athlete_game",
        "ncaa_player_game_stats",
        ["athlete_id", "game_id"],
        unique=False,
    )
    op.create_index(
        "ix_ncaa_player_game_stats_team_game",
        "ncaa_player_game_stats",
        ["team_id", "game_id"],
        unique=False,
    )

    op.create_table(
        "ncaa_ap_poll_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("season_type", sa.String(length=20), nullable=False),
        sa.Column("week", sa.Integer(), nullable=False),
        sa.Column("poll_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.ForeignKeyConstraint(["season_id"], ["ncaa_seasons.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "season_id",
            "season_type",
            "week",
            name="uq_ncaa_ap_poll_snapshots_season_type_week",
        ),
    )
    op.create_index(
        "ix_ncaa_ap_poll_snapshots_poll_date",
        "ncaa_ap_poll_snapshots",
        ["poll_date"],
        unique=False,
    )

    op.create_table(
        "ncaa_ap_poll_rankings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("ranking", sa.Integer(), nullable=True),
        sa.Column("points", sa.Integer(), nullable=True),
        sa.Column("first_place_votes", sa.Integer(), nullable=True),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "ranking IS NULL OR ranking > 0",
            name="ck_ncaa_ap_poll_rankings_positive_or_null",
        ),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"], ["ncaa_data_sync_runs.id"]
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"], ["ncaa_ap_poll_snapshots.id"]
        ),
        sa.ForeignKeyConstraint(["team_id"], ["ncaa_teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "team_id",
            name="uq_ncaa_ap_poll_rankings_snapshot_team",
        ),
    )
    op.create_index(
        "ix_ncaa_ap_poll_rankings_ranking",
        "ncaa_ap_poll_rankings",
        ["snapshot_id", "ranking"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ncaa_ap_poll_rankings_ranking", table_name="ncaa_ap_poll_rankings"
    )
    op.drop_table("ncaa_ap_poll_rankings")
    op.drop_index(
        "ix_ncaa_ap_poll_snapshots_poll_date",
        table_name="ncaa_ap_poll_snapshots",
    )
    op.drop_table("ncaa_ap_poll_snapshots")
    op.drop_index(
        "ix_ncaa_player_game_stats_team_game",
        table_name="ncaa_player_game_stats",
    )
    op.drop_index(
        "ix_ncaa_player_game_stats_athlete_game",
        table_name="ncaa_player_game_stats",
    )
    op.drop_table("ncaa_player_game_stats")
    op.drop_index("ix_ncaa_games_status", table_name="ncaa_games")
    op.drop_index("ix_ncaa_games_season_start_date", table_name="ncaa_games")
    op.drop_table("ncaa_games")
    op.drop_index(
        "ix_ncaa_player_season_stats_team_season",
        table_name="ncaa_player_season_stats",
    )
    op.drop_index(
        "ix_ncaa_player_season_stats_athlete_season",
        table_name="ncaa_player_season_stats",
    )
    op.drop_table("ncaa_player_season_stats")
    op.drop_index(
        "ix_ncaa_roster_memberships_team_season",
        table_name="ncaa_roster_memberships",
    )
    op.drop_index(
        "ix_ncaa_roster_memberships_athlete_season",
        table_name="ncaa_roster_memberships",
    )
    op.drop_table("ncaa_roster_memberships")
    op.drop_index(
        "ix_ncaa_external_player_identities_athlete",
        table_name="ncaa_external_player_identities",
    )
    op.drop_table("ncaa_external_player_identities")
    op.drop_index(
        "ix_ncaa_team_seasons_division_i", table_name="ncaa_team_seasons"
    )
    op.drop_index(
        "ix_ncaa_team_seasons_conference", table_name="ncaa_team_seasons"
    )
    op.drop_table("ncaa_team_seasons")
    op.drop_index("ix_ncaa_athletes_display_name", table_name="ncaa_athletes")
    op.drop_table("ncaa_athletes")
    op.drop_index("ix_ncaa_teams_school", table_name="ncaa_teams")
    op.drop_table("ncaa_teams")
    op.drop_index(
        "ix_ncaa_conferences_abbreviation", table_name="ncaa_conferences"
    )
    op.drop_table("ncaa_conferences")
    op.drop_table("ncaa_seasons")
    op.drop_index(
        "ix_ncaa_sync_runs_status_started_at", table_name="ncaa_data_sync_runs"
    )
    op.drop_index(
        "ix_ncaa_sync_runs_provider_dataset", table_name="ncaa_data_sync_runs"
    )
    op.drop_table("ncaa_data_sync_runs")
