from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Team(Base):
    __tablename__ = "teams"
    __table_args__ = (
        UniqueConstraint("provider", "external_id", name="uq_teams_provider_external_id"),
        CheckConstraint(
            "(provider IS NULL AND external_id IS NULL) OR "
            "(provider IS NOT NULL AND external_id IS NOT NULL)",
            name="ck_teams_provider_external_id_pair",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    abbreviation: Mapped[str] = mapped_column(String(5), nullable=False, unique=True, index=True)
    conference: Mapped[str] = mapped_column(String(50), nullable=False)
    division: Mapped[str] = mapped_column(String(50), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    roster_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    players: Mapped[list[Player]] = relationship(back_populates="team")
    home_games: Mapped[list[Game]] = relationship(
        back_populates="home_team",
        foreign_keys="Game.home_team_id",
    )
    away_games: Mapped[list[Game]] = relationship(
        back_populates="away_team",
        foreign_keys="Game.away_team_id",
    )

    @property
    def roster_status(self) -> str:
        return "verified" if self.roster_verified_at is not None else "unverified"

    @property
    def roster_note(self) -> str:
        if self.roster_verified_at is not None:
            return "Current roster verified from a complete provider snapshot."
        return (
            "Current roster unavailable; catalog team associations may be "
            "historical or unverified."
        )


class Player(Base):
    __tablename__ = "players"
    __table_args__ = (
        UniqueConstraint("provider", "external_id", name="uq_players_provider_external_id"),
        CheckConstraint(
            "(provider IS NULL AND external_id IS NULL) OR "
            "(provider IS NOT NULL AND external_id IS NOT NULL)",
            name="ck_players_provider_external_id_pair",
        ),
        CheckConstraint(
            "activity_status IN ('verified_active', 'verified_inactive', 'unverified')",
            name="ck_players_activity_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int | None] = mapped_column(
        ForeignKey("teams.id"), nullable=True, index=True
    )
    first_name: Mapped[str] = mapped_column(String(80), nullable=False)
    last_name: Mapped[str] = mapped_column(String(80), nullable=False)
    position: Mapped[str] = mapped_column(String(20), nullable=False)
    jersey_number: Mapped[int | None] = mapped_column(nullable=True)
    is_active: Mapped[bool] = mapped_column(
        nullable=False,
        default=True,
        server_default=true(),
    )
    # `is_active` remains for compatibility. New code should use this explicit
    # three-state value so an unverified catalog record is not called retired.
    activity_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="unverified",
        server_default="unverified",
    )
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    team: Mapped[Team | None] = relationship(back_populates="players")
    stats: Mapped[list[PlayerGameStat]] = relationship(back_populates="player")

    @property
    def team_affiliation_status(self) -> str:
        if self.team_id is None:
            return "unaffiliated_or_unknown"
        if (
            self.activity_status == "verified_active"
            and self.team is not None
            and self.team.roster_verified_at is not None
        ):
            return "verified_current"
        return "historical_or_unverified"


class Game(Base):
    __tablename__ = "games"
    __table_args__ = (
        UniqueConstraint(
            "home_team_id",
            "away_team_id",
            "game_date",
            name="uq_games_matchup_date",
        ),
        CheckConstraint("home_team_id != away_team_id", name="ck_games_different_teams"),
        CheckConstraint(
            "home_score IS NULL OR home_score >= 0",
            name="ck_games_home_score_non_negative",
        ),
        CheckConstraint(
            "away_score IS NULL OR away_score >= 0",
            name="ck_games_away_score_non_negative",
        ),
        UniqueConstraint("provider", "external_id", name="uq_games_provider_external_id"),
        CheckConstraint(
            "(provider IS NULL AND external_id IS NULL) OR "
            "(provider IS NOT NULL AND external_id IS NOT NULL)",
            name="ck_games_provider_external_id_pair",
        ),
        CheckConstraint(
            "period IS NULL OR period >= 0",
            name="ck_games_period_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False, index=True)
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False, index=True)
    home_score: Mapped[int | None] = mapped_column(nullable=True)
    away_score: Mapped[int | None] = mapped_column(nullable=True)
    game_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    period: Mapped[int | None] = mapped_column(nullable=True)
    clock: Mapped[str | None] = mapped_column(String(20), nullable=True)
    is_postponed: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default=false(),
    )
    provider_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    home_team: Mapped[Team] = relationship(
        back_populates="home_games",
        foreign_keys=[home_team_id],
    )
    away_team: Mapped[Team] = relationship(
        back_populates="away_games",
        foreign_keys=[away_team_id],
    )
    player_stats: Mapped[list[PlayerGameStat]] = relationship(back_populates="game")


class PlayerGameStat(Base):
    __tablename__ = "player_game_stats"
    __table_args__ = (
        UniqueConstraint("player_id", "game_id", name="uq_player_game_stats_player_game"),
        CheckConstraint("points >= 0", name="ck_player_game_stats_points_non_negative"),
        CheckConstraint("rebounds >= 0", name="ck_player_game_stats_rebounds_non_negative"),
        CheckConstraint("assists >= 0", name="ck_player_game_stats_assists_non_negative"),
        CheckConstraint("steals >= 0", name="ck_player_game_stats_steals_non_negative"),
        CheckConstraint("blocks >= 0", name="ck_player_game_stats_blocks_non_negative"),
        CheckConstraint("turnovers >= 0", name="ck_player_game_stats_turnovers_non_negative"),
        CheckConstraint("minutes >= 0", name="ck_player_game_stats_minutes_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), nullable=False, index=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"), nullable=False, index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True)
    points: Mapped[int] = mapped_column(nullable=False, default=0)
    rebounds: Mapped[int] = mapped_column(nullable=False, default=0)
    assists: Mapped[int] = mapped_column(nullable=False, default=0)
    steals: Mapped[int] = mapped_column(nullable=False, default=0)
    blocks: Mapped[int] = mapped_column(nullable=False, default=0)
    turnovers: Mapped[int] = mapped_column(nullable=False, default=0)
    minutes: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=0)

    player: Mapped[Player] = relationship(back_populates="stats")
    game: Mapped[Game] = relationship(back_populates="player_stats")
    team: Mapped[Team | None] = relationship()
