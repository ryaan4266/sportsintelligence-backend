from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class NCAADataSyncRun(Base):
    __tablename__ = "ncaa_data_sync_runs"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_ncaa_sync_runs_idempotency_key"),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_ncaa_sync_runs_status",
        ),
        CheckConstraint(
            "request_count >= 0",
            name="ck_ncaa_sync_runs_request_count_non_negative",
        ),
        Index("ix_ncaa_sync_runs_provider_dataset", "provider", "dataset"),
        Index("ix_ncaa_sync_runs_status_started_at", "status", "started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    dataset: Mapped[str] = mapped_column(String(80), nullable=False)
    season_year: Mapped[int | None] = mapped_column(nullable=True)
    window_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    window_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="running", server_default="running"
    )
    request_count: Mapped[int] = mapped_column(
        nullable=False, default=0, server_default="0"
    )
    records_received: Mapped[int | None] = mapped_column(nullable=True)
    records_applied: Mapped[int | None] = mapped_column(nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    discrepancies: Mapped[list[NCAASyncDiscrepancy]] = relationship(
        back_populates="sync_run"
    )


class NCAASyncDiscrepancy(Base):
    __tablename__ = "ncaa_sync_discrepancies"
    __table_args__ = (
        UniqueConstraint(
            "sync_run_id",
            "fingerprint",
            name="uq_ncaa_sync_discrepancies_run_fingerprint",
        ),
        CheckConstraint(
            "length(fingerprint) = 64",
            name="ck_ncaa_sync_discrepancies_fingerprint_length",
        ),
        CheckConstraint(
            "severity IN ('info', 'warning', 'error')",
            name="ck_ncaa_sync_discrepancies_severity",
        ),
        CheckConstraint(
            "window_start IS NULL AND window_end IS NULL OR "
            "window_start IS NOT NULL AND window_end IS NOT NULL "
            "AND window_start <= window_end",
            name="ck_ncaa_sync_discrepancies_window",
        ),
        CheckConstraint(
            "length(CAST(evidence AS TEXT)) <= 16384",
            name="ck_ncaa_sync_discrepancies_evidence_size",
        ),
        CheckConstraint(
            "resolution_note IS NULL OR length(resolution_note) <= 2000",
            name="ck_ncaa_sync_discrepancies_resolution_note_length",
        ),
        CheckConstraint(
            "(resolution_status = 'open' AND resolved_at IS NULL "
            "AND resolved_by IS NULL AND resolution_note IS NULL) OR "
            "(resolution_status = 'resolved' AND resolved_at IS NOT NULL "
            "AND resolved_by IS NOT NULL)",
            name="ck_ncaa_sync_discrepancies_resolution",
        ),
        Index(
            "ix_ncaa_sync_discrepancies_unresolved",
            "resolution_status",
            "severity",
            "created_at",
        ),
        Index(
            "ix_ncaa_sync_discrepancies_code_created_at",
            "code",
            "created_at",
        ),
        Index(
            "ix_ncaa_sync_discrepancies_provider_game",
            "provider_game_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sync_run_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=False
    )
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(100), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    dataset: Mapped[str] = mapped_column(String(80), nullable=False)
    message: Mapped[str] = mapped_column(String(2000), nullable=False)
    season_year: Mapped[int | None] = mapped_column(nullable=True)
    window_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    window_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_game_id: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )
    provider_team_id: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )
    provider_player_id: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )
    evidence: Mapped[dict[str, str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolution_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="open", server_default="open"
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_by: Mapped[str | None] = mapped_column(
        String(200), nullable=True
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    sync_run: Mapped[NCAADataSyncRun] = relationship(
        back_populates="discrepancies"
    )


class NCAASeason(Base):
    __tablename__ = "ncaa_seasons"
    __table_args__ = (
        UniqueConstraint("ending_year", name="uq_ncaa_seasons_ending_year"),
        CheckConstraint("ending_year >= 1893", name="ck_ncaa_seasons_ending_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ending_year: Mapped[int] = mapped_column(nullable=False)
    label: Mapped[str] = mapped_column(String(20), nullable=False)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    team_memberships: Mapped[list[NCAATeamSeason]] = relationship(
        back_populates="season"
    )
    roster_memberships: Mapped[list[NCAARosterMembership]] = relationship(
        back_populates="season"
    )
    player_stats: Mapped[list[NCAAPlayerSeasonStat]] = relationship(
        back_populates="season"
    )
    games: Mapped[list[NCAAGame]] = relationship(back_populates="season")
    poll_snapshots: Mapped[list[NCAAAPPollSnapshot]] = relationship(
        back_populates="season"
    )


class NCAAConference(Base):
    __tablename__ = "ncaa_conferences"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "provider_conference_id",
            name="uq_ncaa_conferences_provider_id",
        ),
        Index("ix_ncaa_conferences_abbreviation", "abbreviation"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_conference_id: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_source_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    abbreviation: Mapped[str] = mapped_column(String(30), nullable=False)
    short_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    team_memberships: Mapped[list[NCAATeamSeason]] = relationship(
        back_populates="conference"
    )
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAATeam(Base):
    __tablename__ = "ncaa_teams"
    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_team_id", name="uq_ncaa_teams_provider_id"
        ),
        Index("ix_ncaa_teams_school", "school"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_team_id: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_source_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    school: Mapped[str] = mapped_column(String(150), nullable=False)
    mascot: Mapped[str | None] = mapped_column(String(100), nullable=True)
    abbreviation: Mapped[str | None] = mapped_column(String(20), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    season_memberships: Mapped[list[NCAATeamSeason]] = relationship(
        back_populates="team"
    )
    roster_memberships: Mapped[list[NCAARosterMembership]] = relationship(
        back_populates="team"
    )
    player_season_stats: Mapped[list[NCAAPlayerSeasonStat]] = relationship(
        back_populates="team"
    )
    player_game_stats: Mapped[list[NCAAPlayerGameStat]] = relationship(
        back_populates="team"
    )
    home_games: Mapped[list[NCAAGame]] = relationship(
        back_populates="home_team", foreign_keys="NCAAGame.home_team_id"
    )
    away_games: Mapped[list[NCAAGame]] = relationship(
        back_populates="away_team", foreign_keys="NCAAGame.away_team_id"
    )
    poll_rankings: Mapped[list[NCAAAPPollRanking]] = relationship(
        back_populates="team"
    )
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAATeamSeason(Base):
    __tablename__ = "ncaa_team_seasons"
    __table_args__ = (
        UniqueConstraint(
            "season_id", "team_id", name="uq_ncaa_team_seasons_season_team"
        ),
        Index("ix_ncaa_team_seasons_conference", "season_id", "conference_id"),
        Index("ix_ncaa_team_seasons_division_i", "season_id", "is_division_i"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_seasons.id"), nullable=False
    )
    team_id: Mapped[int] = mapped_column(ForeignKey("ncaa_teams.id"), nullable=False)
    conference_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_conferences.id"), nullable=True
    )
    is_division_i: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    directory_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    season: Mapped[NCAASeason] = relationship(back_populates="team_memberships")
    team: Mapped[NCAATeam] = relationship(back_populates="season_memberships")
    conference: Mapped[NCAAConference | None] = relationship(
        back_populates="team_memberships"
    )
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAAAthlete(Base):
    __tablename__ = "ncaa_athletes"
    __table_args__ = (Index("ix_ncaa_athletes_display_name", "display_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    external_identities: Mapped[list[NCAAExternalPlayerIdentity]] = relationship(
        back_populates="athlete"
    )
    roster_memberships: Mapped[list[NCAARosterMembership]] = relationship(
        back_populates="athlete"
    )
    season_stats: Mapped[list[NCAAPlayerSeasonStat]] = relationship(
        back_populates="athlete"
    )
    game_stats: Mapped[list[NCAAPlayerGameStat]] = relationship(
        back_populates="athlete"
    )


class NCAAExternalPlayerIdentity(Base):
    __tablename__ = "ncaa_external_player_identities"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "provider_player_id",
            name="uq_ncaa_external_player_identities_provider_id",
        ),
        UniqueConstraint(
            "provider",
            "provider_source_id",
            name="uq_ncaa_external_player_identities_source_id",
        ),
        Index("ix_ncaa_external_player_identities_athlete", "athlete_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    athlete_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_athletes.id"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_player_id: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_source_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    athlete: Mapped[NCAAAthlete] = relationship(back_populates="external_identities")
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAARosterMembership(Base):
    __tablename__ = "ncaa_roster_memberships"
    __table_args__ = (
        UniqueConstraint(
            "season_id",
            "team_id",
            "athlete_id",
            name="uq_ncaa_roster_memberships_season_team_athlete",
        ),
        Index("ix_ncaa_roster_memberships_team_season", "team_id", "season_id"),
        Index(
            "ix_ncaa_roster_memberships_athlete_season", "athlete_id", "season_id"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_seasons.id"), nullable=False
    )
    team_id: Mapped[int] = mapped_column(ForeignKey("ncaa_teams.id"), nullable=False)
    athlete_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_athletes.id"), nullable=False
    )
    jersey: Mapped[str | None] = mapped_column(String(20), nullable=True)
    raw_position: Mapped[str | None] = mapped_column(String(50), nullable=True)
    normalized_position: Mapped[str | None] = mapped_column(String(30), nullable=True)
    height_inches: Mapped[int | None] = mapped_column(nullable=True)
    weight_pounds: Mapped[int | None] = mapped_column(nullable=True)
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    season: Mapped[NCAASeason] = relationship(back_populates="roster_memberships")
    team: Mapped[NCAATeam] = relationship(back_populates="roster_memberships")
    athlete: Mapped[NCAAAthlete] = relationship(back_populates="roster_memberships")
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAAPlayerSeasonStat(Base):
    __tablename__ = "ncaa_player_season_stats"
    __table_args__ = (
        UniqueConstraint(
            "season_id",
            "team_id",
            "athlete_id",
            name="uq_ncaa_player_season_stats_season_team_athlete",
        ),
        Index("ix_ncaa_player_season_stats_team_season", "team_id", "season_id"),
        Index(
            "ix_ncaa_player_season_stats_athlete_season", "athlete_id", "season_id"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_seasons.id"), nullable=False
    )
    team_id: Mapped[int] = mapped_column(ForeignKey("ncaa_teams.id"), nullable=False)
    athlete_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_athletes.id"), nullable=False
    )
    raw_position: Mapped[str | None] = mapped_column(String(50), nullable=True)
    normalized_position: Mapped[str | None] = mapped_column(String(30), nullable=True)
    games: Mapped[int | None] = mapped_column(nullable=True)
    starts: Mapped[int | None] = mapped_column(nullable=True)
    minutes: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    points: Mapped[int | None] = mapped_column(nullable=True)
    rebounds: Mapped[int | None] = mapped_column(nullable=True)
    offensive_rebounds: Mapped[int | None] = mapped_column(nullable=True)
    defensive_rebounds: Mapped[int | None] = mapped_column(nullable=True)
    assists: Mapped[int | None] = mapped_column(nullable=True)
    steals: Mapped[int | None] = mapped_column(nullable=True)
    blocks: Mapped[int | None] = mapped_column(nullable=True)
    turnovers: Mapped[int | None] = mapped_column(nullable=True)
    fouls: Mapped[int | None] = mapped_column(nullable=True)
    field_goals_made: Mapped[int | None] = mapped_column(nullable=True)
    field_goals_attempted: Mapped[int | None] = mapped_column(nullable=True)
    field_goal_percentage: Mapped[Decimal | None] = mapped_column(
        Numeric(8, 5), nullable=True
    )
    two_point_made: Mapped[int | None] = mapped_column(nullable=True)
    two_point_attempted: Mapped[int | None] = mapped_column(nullable=True)
    two_point_percentage: Mapped[Decimal | None] = mapped_column(
        Numeric(8, 5), nullable=True
    )
    three_point_made: Mapped[int | None] = mapped_column(nullable=True)
    three_point_attempted: Mapped[int | None] = mapped_column(nullable=True)
    three_point_percentage: Mapped[Decimal | None] = mapped_column(
        Numeric(8, 5), nullable=True
    )
    free_throws_made: Mapped[int | None] = mapped_column(nullable=True)
    free_throws_attempted: Mapped[int | None] = mapped_column(nullable=True)
    free_throw_percentage: Mapped[Decimal | None] = mapped_column(
        Numeric(8, 5), nullable=True
    )
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    season: Mapped[NCAASeason] = relationship(back_populates="player_stats")
    team: Mapped[NCAATeam] = relationship(back_populates="player_season_stats")
    athlete: Mapped[NCAAAthlete] = relationship(back_populates="season_stats")
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAAGame(Base):
    __tablename__ = "ncaa_games"
    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_game_id", name="uq_ncaa_games_provider_id"
        ),
        CheckConstraint(
            "home_team_id != away_team_id", name="ck_ncaa_games_different_teams"
        ),
        Index("ix_ncaa_games_season_start_date", "season_id", "start_date"),
        Index("ix_ncaa_games_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_game_id: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_source_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    season_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_seasons.id"), nullable=False
    )
    home_team_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_teams.id"), nullable=False
    )
    away_team_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_teams.id"), nullable=False
    )
    start_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    season_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    neutral_site: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    conference_game: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    home_score: Mapped[int | None] = mapped_column(nullable=True)
    away_score: Mapped[int | None] = mapped_column(nullable=True)
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    season: Mapped[NCAASeason] = relationship(back_populates="games")
    home_team: Mapped[NCAATeam] = relationship(
        back_populates="home_games", foreign_keys=[home_team_id]
    )
    away_team: Mapped[NCAATeam] = relationship(
        back_populates="away_games", foreign_keys=[away_team_id]
    )
    player_stats: Mapped[list[NCAAPlayerGameStat]] = relationship(
        back_populates="game"
    )
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAAPlayerGameStat(Base):
    __tablename__ = "ncaa_player_game_stats"
    __table_args__ = (
        UniqueConstraint(
            "game_id",
            "team_id",
            "athlete_id",
            name="uq_ncaa_player_game_stats_game_team_athlete",
        ),
        Index("ix_ncaa_player_game_stats_team_game", "team_id", "game_id"),
        Index("ix_ncaa_player_game_stats_athlete_game", "athlete_id", "game_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("ncaa_games.id"), nullable=False)
    team_id: Mapped[int] = mapped_column(ForeignKey("ncaa_teams.id"), nullable=False)
    athlete_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_athletes.id"), nullable=False
    )
    raw_position: Mapped[str | None] = mapped_column(String(50), nullable=True)
    normalized_position: Mapped[str | None] = mapped_column(String(30), nullable=True)
    starter: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ejected: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    minutes: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    points: Mapped[int | None] = mapped_column(nullable=True)
    rebounds: Mapped[int | None] = mapped_column(nullable=True)
    offensive_rebounds: Mapped[int | None] = mapped_column(nullable=True)
    defensive_rebounds: Mapped[int | None] = mapped_column(nullable=True)
    assists: Mapped[int | None] = mapped_column(nullable=True)
    steals: Mapped[int | None] = mapped_column(nullable=True)
    blocks: Mapped[int | None] = mapped_column(nullable=True)
    turnovers: Mapped[int | None] = mapped_column(nullable=True)
    fouls: Mapped[int | None] = mapped_column(nullable=True)
    field_goals_made: Mapped[int | None] = mapped_column(nullable=True)
    field_goals_attempted: Mapped[int | None] = mapped_column(nullable=True)
    two_point_made: Mapped[int | None] = mapped_column(nullable=True)
    two_point_attempted: Mapped[int | None] = mapped_column(nullable=True)
    three_point_made: Mapped[int | None] = mapped_column(nullable=True)
    three_point_attempted: Mapped[int | None] = mapped_column(nullable=True)
    free_throws_made: Mapped[int | None] = mapped_column(nullable=True)
    free_throws_attempted: Mapped[int | None] = mapped_column(nullable=True)
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    game: Mapped[NCAAGame] = relationship(back_populates="player_stats")
    team: Mapped[NCAATeam] = relationship(back_populates="player_game_stats")
    athlete: Mapped[NCAAAthlete] = relationship(back_populates="game_stats")
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAAAPPollSnapshot(Base):
    __tablename__ = "ncaa_ap_poll_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "season_id",
            "season_type",
            "week",
            name="uq_ncaa_ap_poll_snapshots_season_type_week",
        ),
        Index("ix_ncaa_ap_poll_snapshots_poll_date", "poll_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_seasons.id"), nullable=False
    )
    season_type: Mapped[str] = mapped_column(String(20), nullable=False)
    week: Mapped[int] = mapped_column(nullable=False)
    poll_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    season: Mapped[NCAASeason] = relationship(back_populates="poll_snapshots")
    rankings: Mapped[list[NCAAAPPollRanking]] = relationship(
        back_populates="snapshot"
    )
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()


class NCAAAPPollRanking(Base):
    __tablename__ = "ncaa_ap_poll_rankings"
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id", "team_id", name="uq_ncaa_ap_poll_rankings_snapshot_team"
        ),
        CheckConstraint(
            "ranking IS NULL OR ranking > 0",
            name="ck_ncaa_ap_poll_rankings_positive_or_null",
        ),
        Index("ix_ncaa_ap_poll_rankings_ranking", "snapshot_id", "ranking"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_ap_poll_snapshots.id"), nullable=False
    )
    team_id: Mapped[int] = mapped_column(ForeignKey("ncaa_teams.id"), nullable=False)
    ranking: Mapped[int | None] = mapped_column(nullable=True)
    points: Mapped[int | None] = mapped_column(nullable=True)
    first_place_votes: Mapped[int | None] = mapped_column(nullable=True)
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ncaa_data_sync_runs.id"), nullable=True
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    snapshot: Mapped[NCAAAPPollSnapshot] = relationship(back_populates="rankings")
    team: Mapped[NCAATeam] = relationship(back_populates="poll_rankings")
    last_sync_run: Mapped[NCAADataSyncRun | None] = relationship()
