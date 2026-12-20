from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from time import perf_counter
from typing import Literal

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session, aliased

from app.models import (
    NCAAAthlete,
    NCAADataSyncRun,
    NCAAExternalPlayerIdentity,
    NCAAGame,
    NCAAPlayerGameStat,
    NCAASeason,
    NCAATeam,
    NCAATeamSeason,
)
from app.services.ncaa_breakout import (
    BreakoutDataIntegrityError,
    BreakoutSnapshot,
    GameInput,
    NCAABreakoutCalculator,
    PlayerGameInput,
    game_exclusion_reasons,
    validate_player_row,
)


PROVIDER = "cbbd"
COVERAGE_POLICY_VERSION = "phase-5d-contract-2026-12-10"

# These are current-state exceptions from the verified Phase 5D data contract. Games
# recovered by later audits are intentionally absent: old discrepancy observations do
# not override the current rows.
KNOWN_WHOLE_GAME_QUARANTINES = frozenset(
    {
        "212874",
        "213018",
        "374843",
        "375369",
        "378083",
        "378726",
    }
)
KNOWN_PARTIAL_GAME_IDS = frozenset({"212801"})
KNOWN_RECOVERED_GAME_IDS = frozenset(
    {"375260", "375295", "378699", "378728", "378729"}
)

CutoffSemantics = Literal[
    "stored_observation_and_successful_audit_at_or_before_cutoff"
]
PipelineStatus = Literal["COMPLETE", "EMPTY_VALID_COHORT"]


@dataclass(frozen=True, slots=True)
class AthleteDisplayName:
    athlete_id: int
    display_name: str


@dataclass(frozen=True, slots=True)
class TeamDisplayName:
    team_id: int
    team_name: str


@dataclass(frozen=True, slots=True)
class BreakoutLoadMetadata:
    provider: str
    season: int
    evaluation_time: datetime
    latest_source_game_at: datetime | None
    cutoff_semantics: CutoffSemantics
    coverage_policy_version: str
    query_count: int
    source_games: int
    source_player_rows: int
    candidate_athletes: int
    game_exclusion_counts: tuple[tuple[str, int], ...]
    player_rows_with_unverified_provenance: int
    player_rows_with_unverified_identity: int
    known_quarantined_game_ids: tuple[str, ...]
    known_partial_game_ids: tuple[str, ...]
    recovered_game_ids: tuple[str, ...]
    historical_availability_note: str


@dataclass(frozen=True, slots=True)
class BreakoutDatabaseInputs:
    games: tuple[GameInput, ...]
    player_rows: tuple[PlayerGameInput, ...]
    athlete_names: tuple[AthleteDisplayName, ...]
    team_names: tuple[TeamDisplayName, ...]
    metadata: BreakoutLoadMetadata

    def display_name_for(self, athlete_id: int) -> str | None:
        for item in self.athlete_names:
            if item.athlete_id == athlete_id:
                return item.display_name
        return None


@dataclass(frozen=True, slots=True)
class BreakoutCohortSummary:
    candidate_athletes: int
    eligible_athletes: int
    insufficient_athletes: int
    excluded_data_quality_athletes: int
    provisional_athletes: int
    priority_eligible_athletes: int
    scored_athletes: int
    null_score_athletes: int
    low_confidence_athletes: int
    medium_confidence_athletes: int
    high_confidence_athletes: int
    invalid_player_observations: int
    coverage_excluded_player_observations: int
    minimum_score: Decimal | None
    maximum_score: Decimal | None


@dataclass(frozen=True, slots=True)
class BreakoutPipelineResult:
    status: PipelineStatus
    inputs: BreakoutDatabaseInputs
    snapshot: BreakoutSnapshot | None
    summary: BreakoutCohortSummary
    load_seconds: float
    calculation_seconds: float
    total_seconds: float
    failure_code: str | None = None
    failure_detail: str | None = None


def _stored_utc(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None:
        # PostgreSQL returns aware values; SQLite test fixtures do not preserve the
        # timezone flag. Stored NCAA timestamps are UTC by contract.
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _evaluation_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("evaluation_time must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _successful_by_cutoff(
    provider: str | None,
    status: str | None,
    completed_at: datetime | None,
    cutoff: datetime,
) -> bool:
    return (
        provider == PROVIDER
        and status == "succeeded"
        and completed_at is not None
        and _stored_utc(completed_at, "sync_run.completed_at") <= cutoff
    )


class NCAABreakoutDatabaseService:
    """Load real NCAA rows in two SELECTs and apply the pure breakout calculator.

    The cutoff is deliberately conservative. A game or player row is visible only
    when both its stored observation timestamp and its successful audit completion
    are at or before the requested timestamp. Because updates replace the stored
    observation time, this can exclude a row that may have existed earlier; it never
    claims historical provider availability that the schema cannot prove.
    """

    def __init__(
        self,
        session: Session,
        calculator: NCAABreakoutCalculator | None = None,
    ) -> None:
        self.session = session
        self.calculator = calculator or NCAABreakoutCalculator()

    def calculate(self, season: int, evaluation_time: datetime) -> BreakoutPipelineResult:
        started = perf_counter()
        load_started = perf_counter()
        inputs = self.load_inputs(season, evaluation_time)
        load_seconds = perf_counter() - load_started
        calculation_started = perf_counter()
        try:
            snapshot = self.calculator.calculate(
                season,
                inputs.metadata.evaluation_time,
                inputs.games,
                inputs.player_rows,
            )
        except BreakoutDataIntegrityError as exc:
            if exc.code != "empty_prior_population":
                raise
            calculation_seconds = perf_counter() - calculation_started
            return BreakoutPipelineResult(
                status="EMPTY_VALID_COHORT",
                inputs=inputs,
                snapshot=None,
                summary=_empty_summary(inputs),
                load_seconds=load_seconds,
                calculation_seconds=calculation_seconds,
                total_seconds=perf_counter() - started,
                failure_code=exc.code,
                failure_detail=exc.detail,
            )
        calculation_seconds = perf_counter() - calculation_started
        return BreakoutPipelineResult(
            status="COMPLETE",
            inputs=inputs,
            snapshot=snapshot,
            summary=_summarize(inputs, snapshot),
            load_seconds=load_seconds,
            calculation_seconds=calculation_seconds,
            total_seconds=perf_counter() - started,
        )

    def load_inputs(
        self, season: int, evaluation_time: datetime
    ) -> BreakoutDatabaseInputs:
        if type(season) is not int or season <= 0:
            raise ValueError("season must be a positive ending year")
        cutoff = _evaluation_utc(evaluation_time)

        with self.session.no_autoflush:
            player_records = self.session.execute(
                self._player_query(season, cutoff)
            ).all()
            coverage_records = self.session.execute(
                self._coverage_query(season, cutoff)
            ).all()

        player_rows: list[PlayerGameInput] = []
        names: dict[int, str] = {}
        team_names: dict[int, str] = {}
        unverified_provenance = 0
        unverified_identity = 0
        for row in player_records:
            record_valid = _successful_by_cutoff(
                row.stat_run_provider,
                row.stat_run_status,
                row.stat_run_completed_at,
                cutoff,
            )
            identity_verified = row.identity_athlete_id is not None
            if not record_valid:
                unverified_provenance += 1
            if not identity_verified:
                unverified_identity += 1
            names[row.athlete_id] = row.display_name
            team_names[row.team_id] = row.team_name
            player_rows.append(
                PlayerGameInput(
                    season=row.ending_year,
                    game_id=row.game_id,
                    athlete_id=row.athlete_id,
                    team_id=row.team_id,
                    minutes=row.minutes,
                    points=row.points,
                    rebounds=row.rebounds,
                    assists=row.assists,
                    steals=row.steals,
                    blocks=row.blocks,
                    turnovers=row.turnovers,
                    field_goals_made=row.field_goals_made,
                    field_goals_attempted=row.field_goals_attempted,
                    three_point_made=row.three_point_made,
                    three_point_attempted=row.three_point_attempted,
                    free_throws_made=row.free_throws_made,
                    free_throws_attempted=row.free_throws_attempted,
                    offensive_rebounds=row.offensive_rebounds,
                    defensive_rebounds=row.defensive_rebounds,
                    player_record_valid=record_valid,
                    identity_verified=identity_verified,
                )
            )

        accepted_positive_game_teams: set[tuple[int, int]] = set()
        for player_row in player_rows:
            minutes, rejection_reasons = validate_player_row(player_row)
            if (
                not rejection_reasons
                and minutes is not None
                and minutes > 0
            ):
                accepted_positive_game_teams.add(
                    (player_row.game_id, player_row.team_id)
                )

        games: list[GameInput] = []
        for row in coverage_records:
            provenance_verified = all(
                (
                    _successful_by_cutoff(
                        row.game_run_provider,
                        row.game_run_status,
                        row.game_run_completed_at,
                        cutoff,
                    ),
                    _successful_by_cutoff(
                        row.home_run_provider,
                        row.home_run_status,
                        row.home_run_completed_at,
                        cutoff,
                    ),
                    _successful_by_cutoff(
                        row.away_run_provider,
                        row.away_run_status,
                        row.away_run_completed_at,
                        cutoff,
                    ),
                )
            )
            games.append(
                GameInput(
                    season=row.ending_year,
                    game_id=row.game_id,
                    provider_game_id=row.provider_game_id,
                    start_time=_stored_utc(row.start_date, "game.start_date"),
                    status=row.status,
                    home_team_id=row.home_team_id,
                    away_team_id=row.away_team_id,
                    home_team_division_i=row.home_is_division_i is True,
                    away_team_division_i=row.away_is_division_i is True,
                    home_box_complete=row.home_row_count > 0,
                    away_box_complete=row.away_row_count > 0,
                    home_positive_minutes=(
                        row.home_positive_minutes > 0
                        and (row.game_id, row.home_team_id)
                        in accepted_positive_game_teams
                    ),
                    away_positive_minutes=(
                        row.away_positive_minutes > 0
                        and (row.game_id, row.away_team_id)
                        in accepted_positive_game_teams
                    ),
                    quarantined=(
                        row.provider_game_id in KNOWN_WHOLE_GAME_QUARANTINES
                    ),
                    provenance_verified=provenance_verified,
                )
            )

        game_exclusions: Counter[str] = Counter()
        for game in games:
            game_exclusions.update(game_exclusion_reasons(game))
        provider_ids = {game.provider_game_id for game in games}
        metadata = BreakoutLoadMetadata(
            provider=PROVIDER,
            season=season,
            evaluation_time=cutoff,
            latest_source_game_at=max(
                (game.start_time for game in games),
                default=None,
            ),
            cutoff_semantics=(
                "stored_observation_and_successful_audit_at_or_before_cutoff"
            ),
            coverage_policy_version=COVERAGE_POLICY_VERSION,
            query_count=2,
            source_games=len(games),
            source_player_rows=len(player_rows),
            candidate_athletes=len(names),
            game_exclusion_counts=tuple(sorted(game_exclusions.items())),
            player_rows_with_unverified_provenance=unverified_provenance,
            player_rows_with_unverified_identity=unverified_identity,
            known_quarantined_game_ids=tuple(
                sorted(provider_ids & KNOWN_WHOLE_GAME_QUARANTINES)
            ),
            known_partial_game_ids=tuple(
                sorted(provider_ids & KNOWN_PARTIAL_GAME_IDS)
            ),
            recovered_game_ids=tuple(
                sorted(provider_ids & KNOWN_RECOVERED_GAME_IDS)
            ),
            historical_availability_note=(
                "The current schema overwrites observation provenance on refresh. "
                "This loader therefore excludes rows it cannot prove visible by the "
                "cutoff and does not claim reconstruction of historical provider "
                "availability."
            ),
        )
        return BreakoutDatabaseInputs(
            games=tuple(games),
            player_rows=tuple(player_rows),
            athlete_names=tuple(
                AthleteDisplayName(athlete_id, display_name)
                for athlete_id, display_name in sorted(names.items())
            ),
            team_names=tuple(
                TeamDisplayName(team_id, team_name)
                for team_id, team_name in sorted(team_names.items())
            ),
            metadata=metadata,
        )

    @staticmethod
    def _player_query(season: int, cutoff: datetime):
        stat_run = aliased(NCAADataSyncRun)
        identity_run = aliased(NCAADataSyncRun)
        verified_identities = (
            select(
                NCAAExternalPlayerIdentity.athlete_id.label(
                    "identity_athlete_id"
                )
            )
            .join(
                identity_run,
                identity_run.id == NCAAExternalPlayerIdentity.last_sync_run_id,
            )
            .where(
                NCAAExternalPlayerIdentity.provider == PROVIDER,
                NCAAExternalPlayerIdentity.first_seen_at <= cutoff,
                identity_run.provider == PROVIDER,
                identity_run.status == "succeeded",
                identity_run.completed_at.is_not(None),
                identity_run.completed_at <= cutoff,
            )
            .group_by(NCAAExternalPlayerIdentity.athlete_id)
            .subquery()
        )
        return (
            select(
                NCAASeason.ending_year,
                NCAAGame.id.label("game_id"),
                NCAAPlayerGameStat.athlete_id,
                NCAAAthlete.display_name,
                NCAAPlayerGameStat.team_id,
                NCAATeam.school.label("team_name"),
                NCAAPlayerGameStat.minutes,
                NCAAPlayerGameStat.points,
                NCAAPlayerGameStat.rebounds,
                NCAAPlayerGameStat.offensive_rebounds,
                NCAAPlayerGameStat.defensive_rebounds,
                NCAAPlayerGameStat.assists,
                NCAAPlayerGameStat.steals,
                NCAAPlayerGameStat.blocks,
                NCAAPlayerGameStat.turnovers,
                NCAAPlayerGameStat.field_goals_made,
                NCAAPlayerGameStat.field_goals_attempted,
                NCAAPlayerGameStat.three_point_made,
                NCAAPlayerGameStat.three_point_attempted,
                NCAAPlayerGameStat.free_throws_made,
                NCAAPlayerGameStat.free_throws_attempted,
                stat_run.provider.label("stat_run_provider"),
                stat_run.status.label("stat_run_status"),
                stat_run.completed_at.label("stat_run_completed_at"),
                verified_identities.c.identity_athlete_id,
            )
            .select_from(NCAAPlayerGameStat)
            .join(NCAAGame, NCAAGame.id == NCAAPlayerGameStat.game_id)
            .join(NCAASeason, NCAASeason.id == NCAAGame.season_id)
            .join(NCAAAthlete, NCAAAthlete.id == NCAAPlayerGameStat.athlete_id)
            .join(NCAATeam, NCAATeam.id == NCAAPlayerGameStat.team_id)
            .outerjoin(
                stat_run, stat_run.id == NCAAPlayerGameStat.last_sync_run_id
            )
            .outerjoin(
                verified_identities,
                verified_identities.c.identity_athlete_id
                == NCAAPlayerGameStat.athlete_id,
            )
            .where(
                NCAASeason.ending_year == season,
                NCAAGame.provider == PROVIDER,
                NCAAGame.start_date <= cutoff,
                NCAAGame.observed_at <= cutoff,
                NCAAPlayerGameStat.observed_at <= cutoff,
            )
            .order_by(
                NCAAGame.start_date,
                NCAAGame.provider_game_id,
                NCAAPlayerGameStat.team_id,
                NCAAPlayerGameStat.athlete_id,
                NCAAPlayerGameStat.id,
            )
        )

    @staticmethod
    def _coverage_query(season: int, cutoff: datetime):
        home_membership = aliased(NCAATeamSeason)
        away_membership = aliased(NCAATeamSeason)
        game_run = aliased(NCAADataSyncRun)
        home_run = aliased(NCAADataSyncRun)
        away_run = aliased(NCAADataSyncRun)

        home_count = func.sum(
            case(
                (NCAAPlayerGameStat.team_id == NCAAGame.home_team_id, 1),
                else_=0,
            )
        ).label("home_row_count")
        away_count = func.sum(
            case(
                (NCAAPlayerGameStat.team_id == NCAAGame.away_team_id, 1),
                else_=0,
            )
        ).label("away_row_count")
        home_positive = func.sum(
            case(
                (
                    and_(
                        NCAAPlayerGameStat.team_id == NCAAGame.home_team_id,
                        NCAAPlayerGameStat.minutes > 0,
                    ),
                    1,
                ),
                else_=0,
            )
        ).label("home_positive_minutes")
        away_positive = func.sum(
            case(
                (
                    and_(
                        NCAAPlayerGameStat.team_id == NCAAGame.away_team_id,
                        NCAAPlayerGameStat.minutes > 0,
                    ),
                    1,
                ),
                else_=0,
            )
        ).label("away_positive_minutes")

        grouped_columns = (
            NCAASeason.ending_year,
            NCAAGame.id,
            NCAAGame.provider_game_id,
            NCAAGame.start_date,
            NCAAGame.status,
            NCAAGame.home_team_id,
            NCAAGame.away_team_id,
            home_membership.is_division_i,
            away_membership.is_division_i,
            game_run.provider,
            game_run.status,
            game_run.completed_at,
            home_run.provider,
            home_run.status,
            home_run.completed_at,
            away_run.provider,
            away_run.status,
            away_run.completed_at,
        )
        return (
            select(
                NCAASeason.ending_year,
                NCAAGame.id.label("game_id"),
                NCAAGame.provider_game_id,
                NCAAGame.start_date,
                NCAAGame.status,
                NCAAGame.home_team_id,
                NCAAGame.away_team_id,
                home_membership.is_division_i.label("home_is_division_i"),
                away_membership.is_division_i.label("away_is_division_i"),
                game_run.provider.label("game_run_provider"),
                game_run.status.label("game_run_status"),
                game_run.completed_at.label("game_run_completed_at"),
                home_run.provider.label("home_run_provider"),
                home_run.status.label("home_run_status"),
                home_run.completed_at.label("home_run_completed_at"),
                away_run.provider.label("away_run_provider"),
                away_run.status.label("away_run_status"),
                away_run.completed_at.label("away_run_completed_at"),
                home_count,
                away_count,
                home_positive,
                away_positive,
            )
            .select_from(NCAAGame)
            .join(NCAASeason, NCAASeason.id == NCAAGame.season_id)
            .outerjoin(
                NCAAPlayerGameStat,
                and_(
                    NCAAPlayerGameStat.game_id == NCAAGame.id,
                    NCAAPlayerGameStat.observed_at <= cutoff,
                ),
            )
            .outerjoin(
                home_membership,
                and_(
                    home_membership.season_id == NCAAGame.season_id,
                    home_membership.team_id == NCAAGame.home_team_id,
                    home_membership.observed_at <= cutoff,
                ),
            )
            .outerjoin(
                away_membership,
                and_(
                    away_membership.season_id == NCAAGame.season_id,
                    away_membership.team_id == NCAAGame.away_team_id,
                    away_membership.observed_at <= cutoff,
                ),
            )
            .outerjoin(game_run, game_run.id == NCAAGame.last_sync_run_id)
            .outerjoin(home_run, home_run.id == home_membership.last_sync_run_id)
            .outerjoin(away_run, away_run.id == away_membership.last_sync_run_id)
            .where(
                NCAASeason.ending_year == season,
                NCAAGame.provider == PROVIDER,
                NCAAGame.start_date <= cutoff,
                NCAAGame.observed_at <= cutoff,
            )
            .group_by(*grouped_columns)
            .order_by(NCAAGame.start_date, NCAAGame.provider_game_id, NCAAGame.id)
        )


def _empty_summary(inputs: BreakoutDatabaseInputs) -> BreakoutCohortSummary:
    coverage_game_ids = {
        game.game_id
        for game in inputs.games
        if "coverage_excluded_game" in game_exclusion_reasons(game)
        or "quarantined_game" in game_exclusion_reasons(game)
    }
    return BreakoutCohortSummary(
        candidate_athletes=inputs.metadata.candidate_athletes,
        eligible_athletes=0,
        insufficient_athletes=inputs.metadata.candidate_athletes,
        excluded_data_quality_athletes=0,
        provisional_athletes=0,
        priority_eligible_athletes=0,
        scored_athletes=0,
        null_score_athletes=inputs.metadata.candidate_athletes,
        low_confidence_athletes=0,
        medium_confidence_athletes=0,
        high_confidence_athletes=0,
        invalid_player_observations=sum(
            not row.player_record_valid or not row.identity_verified
            for row in inputs.player_rows
        ),
        coverage_excluded_player_observations=sum(
            row.game_id in coverage_game_ids for row in inputs.player_rows
        ),
        minimum_score=None,
        maximum_score=None,
    )


def _summarize(
    inputs: BreakoutDatabaseInputs, snapshot: BreakoutSnapshot
) -> BreakoutCohortSummary:
    scores = tuple(
        player.score for player in snapshot.players if player.score is not None
    )
    confidence_counts = Counter(
        player.confidence.level
        for player in snapshot.players
        if player.confidence is not None
    )
    invalid_observations = sum(
        dict(player.exclusion_counts).get("invalid_player_target", 0)
        for player in snapshot.players
    )
    coverage_observations = sum(
        dict(player.exclusion_counts).get("coverage_excluded_game", 0)
        + dict(player.exclusion_counts).get("quarantined_game", 0)
        for player in snapshot.players
    )
    eligible = sum(
        player.eligibility_status == "ELIGIBLE" for player in snapshot.players
    )
    excluded = sum(
        player.eligibility_status == "EXCLUDED_DATA_QUALITY"
        for player in snapshot.players
    )
    return BreakoutCohortSummary(
        candidate_athletes=len(snapshot.players),
        eligible_athletes=eligible,
        insufficient_athletes=len(snapshot.players) - eligible - excluded,
        excluded_data_quality_athletes=excluded,
        provisional_athletes=sum(player.provisional for player in snapshot.players),
        priority_eligible_athletes=sum(
            player.priority_eligible for player in snapshot.players
        ),
        scored_athletes=len(scores),
        null_score_athletes=len(snapshot.players) - len(scores),
        low_confidence_athletes=confidence_counts["low"],
        medium_confidence_athletes=confidence_counts["medium"],
        high_confidence_athletes=confidence_counts["high"],
        invalid_player_observations=invalid_observations,
        coverage_excluded_player_observations=coverage_observations,
        minimum_score=min(scores) if scores else None,
        maximum_score=max(scores) if scores else None,
    )
