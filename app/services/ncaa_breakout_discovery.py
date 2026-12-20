from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from threading import RLock
from time import monotonic
from types import MappingProxyType
from typing import Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.schemas.ncaa import (
    NCAABreakoutCohortResponse,
    NCAABreakoutConfidenceResponse,
    NCAABreakoutExplanationResponse,
    NCAABreakoutLeaderboardResponse,
    NCAABreakoutLeaveOneOutResponse,
    NCAABreakoutMetadataResponse,
    NCAABreakoutMethodologyMetricResponse,
    NCAABreakoutMethodologyResponse,
    NCAABreakoutMetricResponse,
    NCAABreakoutPersistenceResponse,
    NCAABreakoutPlayerDetailResponse,
    NCAABreakoutPlayerResponse,
    NCAABreakoutSampleResponse,
    NCAABreakoutTeamResponse,
    NCAABreakoutWindowResponse,
    NCAAPagination,
)
from app.services.ncaa_breakout import (
    DEFAULT_CONFIG,
    METRICS,
    METHODOLOGY_VERSION,
    BreakoutDataIntegrityError,
    PlayerBreakoutResult,
    WindowAggregate,
)
from app.services.ncaa_breakout_data import (
    COVERAGE_POLICY_VERSION,
    BreakoutCohortSummary,
    BreakoutPipelineResult,
    NCAABreakoutDatabaseService,
)


SUPPORTED_BREAKOUT_SEASONS = (2026, 2027)
CACHE_TTL_SECONDS = 60.0
MAX_CACHE_ENTRIES = 16
SCORE_INTERPRETATION = (
    "A cohort-relative percentile-like rank from 0 to 100 within one season, "
    "evaluation cutoff, and methodology version. It is not a probability of a "
    "breakout, NBA success, or future performance."
)
RESEARCH_STATUS = (
    "Frozen research methodology with encouraging exploratory one-season evidence; "
    "it is not an independently validated prediction model."
)
CUTOFF_POLICY = "latest_completed_utc_day_only"
DEMO_SNAPSHOT_CUTOFF = datetime.combine(
    date(2026, 12, 13), time.max, tzinfo=timezone.utc
)
DEMO_SNAPSHOT_CUTOFF_POLICY = "fixed_demo_snapshot_utc"
FILTERING_POLICY = (
    "The complete season cohort is scored first. Filters and pagination are applied "
    "after scoring and never change ranks, percentiles, tiers, or explanations."
)
TEAM_FILTER_SEMANTICS = (
    "team_id matches membership in the player's recent scoring window; historical "
    "baseline teams alone do not match."
)

EligibilityFilter = Literal["all", "priority", "provisional"]
ConfidenceFilter = Literal["low", "medium", "high"]


class UnsupportedBreakoutSeason(ValueError):
    pass


class InvalidBreakoutFilter(ValueError):
    pass


class BreakoutPlayerNotFound(LookupError):
    pass


class BreakoutReadUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class _BreakoutContext:
    pipeline: BreakoutPipelineResult
    players: tuple[PlayerBreakoutResult, ...]
    players_by_id: Mapping[int, PlayerBreakoutResult]
    names_by_id: Mapping[int, str]
    team_names_by_id: Mapping[int, str]


@dataclass(frozen=True, slots=True)
class _CachedContext:
    created_at: float
    context: _BreakoutContext


class NCAABreakoutReadService:
    """Read-only API mapping over one locked, complete breakout cohort."""

    _cache: OrderedDict[
        tuple[int, int, datetime, str, str], _CachedContext
    ] = OrderedDict()
    _cache_lock = RLock()

    def __init__(
        self,
        session: Session,
        *,
        evaluation_cutoff: datetime | None = None,
    ) -> None:
        self.session = session
        self.is_demo_snapshot = (
            evaluation_cutoff is None and settings.breakout_demo_snapshot
        )
        if evaluation_cutoff is not None:
            self.evaluation_cutoff = self._normalize_cutoff(evaluation_cutoff)
        elif self.is_demo_snapshot:
            self.evaluation_cutoff = DEMO_SNAPSHOT_CUTOFF
        else:
            self.evaluation_cutoff = self.latest_complete_utc_cutoff()

    @classmethod
    def clear_cache(cls) -> None:
        with cls._cache_lock:
            cls._cache.clear()

    @staticmethod
    def latest_complete_utc_cutoff(
        reference_time: datetime | None = None,
    ) -> datetime:
        reference = reference_time or datetime.now(timezone.utc)
        if reference.tzinfo is None:
            raise ValueError("reference_time must be timezone-aware")
        completed_date = reference.astimezone(timezone.utc).date() - timedelta(days=1)
        return datetime.combine(completed_date, time.max, tzinfo=timezone.utc)

    def leaderboard(
        self,
        *,
        season: int,
        limit: int,
        offset: int,
        team_id: int | None = None,
        eligibility_class: EligibilityFilter = "all",
        confidence: ConfidenceFilter | None = None,
    ) -> NCAABreakoutLeaderboardResponse:
        self._validate_filters(
            team_id=team_id,
            eligibility_class=eligibility_class,
            confidence=confidence,
        )
        context = self._context(season)
        candidates = [
            player
            for player in context.players
            if player.score_status == "SCORED"
            and player.eligibility_status == "ELIGIBLE"
            and player.score is not None
            and (
                team_id is None
                or (player.recent is not None and team_id in player.recent.team_ids)
            )
            and (
                eligibility_class == "all"
                or (
                    eligibility_class == "priority"
                    and player.tier == "PRIORITY_REVIEW"
                )
                or (
                    eligibility_class == "provisional"
                    and player.provisional
                )
            )
            and (
                confidence is None
                or (
                    player.confidence is not None
                    and player.confidence.level == confidence
                )
            )
        ]
        return NCAABreakoutLeaderboardResponse(
            metadata=self._metadata(context),
            items=[
                self._player_item(context, player)
                for player in candidates[offset : offset + limit]
            ],
            pagination=self._pagination(len(candidates), limit, offset),
        )

    def player_detail(
        self,
        *,
        season: int,
        athlete_id: int,
    ) -> NCAABreakoutPlayerDetailResponse:
        if athlete_id < 1:
            raise InvalidBreakoutFilter("athlete_id must be positive")
        context = self._context(season)
        player = context.players_by_id.get(athlete_id)
        if player is None:
            if (
                context.pipeline.snapshot is None
                and athlete_id in context.names_by_id
            ):
                raise BreakoutReadUnavailable(
                    "Breakout data is temporarily unavailable"
                )
            raise BreakoutPlayerNotFound(
                f"NCAA athlete {athlete_id} has no breakout data for season {season}"
            )
        item = self._player_item(context, player).model_dump()
        return NCAABreakoutPlayerDetailResponse(
            **item,
            metadata=self._metadata(context),
            eligibility_reasons=list(player.eligibility_reasons),
            exclusion_counts=dict(player.exclusion_counts),
            raw_opportunity=self._number(player.raw_opportunity),
            opportunity_gate=self._number(player.opportunity_gate),
            latent_evidence=self._number(player.latent_evidence),
            recent_statistics=self._window(player.recent),
            baseline_statistics=self._window(player.baseline),
            metrics=[self._metric(metric) for metric in player.metrics],
            persistence=self._persistence(player),
            efficiency_guard_failed=player.efficiency_guard_failed,
            explanations=[
                NCAABreakoutExplanationResponse(
                    code=explanation.code,
                    importance=explanation.importance,
                    metric=explanation.metric,
                    baseline=float(explanation.baseline),
                    recent=float(explanation.recent),
                    delta=float(explanation.delta),
                    unit=explanation.unit,
                    contribution=float(explanation.contribution),
                    message=explanation.message,
                )
                for explanation in player.explanations
            ],
            data_quality_limitations=self._player_limitations(context, player),
        )

    def methodology(self, *, season: int) -> NCAABreakoutMethodologyResponse:
        context = self._context(season)
        config = DEFAULT_CONFIG
        metadata = self._metadata(context)
        return NCAABreakoutMethodologyResponse(
            methodology_version=METHODOLOGY_VERSION,
            coverage_policy_version=COVERAGE_POLICY_VERSION,
            season=season,
            evaluation_cutoff=metadata.evaluation_cutoff,
            latest_source_game_at=metadata.latest_source_game_at,
            is_demo_snapshot=metadata.is_demo_snapshot,
            pipeline_status=metadata.pipeline_status,
            snapshot_id=metadata.snapshot_id,
            available_seasons=list(SUPPORTED_BREAKOUT_SEASONS),
            score_interpretation=SCORE_INTERPRETATION,
            research_status=RESEARCH_STATUS,
            objective=(
                "Identify credible improvement over a player's own non-overlapping "
                "baseline while retaining a current-quality floor."
            ),
            cutoff_policy=metadata.cutoff_policy,
            public_historical_cutoffs="not_available",
            component_weights={
                "improvement": float(config.improvement_weight),
                "current_quality": float(config.quality_weight),
                "gated_opportunity": float(config.opportunity_weight),
            },
            metrics=[
                NCAABreakoutMethodologyMetricResponse(
                    code=metric.code,
                    label=metric.label,
                    direction=metric.direction,
                    unit=metric.unit,
                    weight=float(metric.weight),
                )
                for metric in METRICS
            ],
            recent_games=config.recent_games,
            baseline_min_games=config.baseline_min_games,
            baseline_max_games=config.baseline_max_games,
            recent_lookback_days=config.recent_lookback.days,
            newest_game_max_age_days=config.newest_game_max_age.days,
            recent_min_minutes=float(config.recent_min_minutes),
            baseline_min_minutes=float(config.baseline_min_minutes),
            standard_baseline_games=config.standard_baseline_games,
            standard_baseline_minutes=float(config.standard_baseline_minutes),
            minimum_reference_population=config.minimum_reference_population,
            confidence_rules=[
                "low when confidence is below 0.25",
                "medium when confidence is at least 0.25 and below 0.40",
                "high when confidence is at least 0.40",
                "fewer than five baseline games caps confidence at low",
            ],
            tier_rules=[
                "PRIORITY_REVIEW requires a standard sample, medium or high "
                "confidence, persistence in all five leave-one-out checks, and the "
                "locked score, improvement, and quality thresholds",
                "WATCH and MONITOR preserve the locked v0.1 thresholds",
                "priority_eligible describes sample sufficiency and is not itself a "
                "PRIORITY_REVIEW classification",
            ],
            cohort=metadata.cohort,
            limitations=[
                RESEARCH_STATUS,
                context.pipeline.inputs.metadata.historical_availability_note,
                "Only the latest completed UTC-day cutoff is public; retrospective "
                "backtest loading is not exposed.",
                "Scores are season-and-cutoff cohort relative and should not be "
                "compared as absolute probabilities.",
            ],
        )

    def summaries_for_athletes(
        self,
        *,
        season: int,
        athlete_ids: list[int] | tuple[int, ...],
    ) -> dict[int, NCAABreakoutPlayerResponse]:
        """Return requested summaries from one shared, owner-agnostic cohort.

        The complete cohort remains process-cached. The caller composes these public
        summaries with owner-scoped data and must never cache that composition.
        """

        unique_ids = tuple(sorted(set(athlete_ids)))
        if not unique_ids:
            return {}
        if any(athlete_id < 1 for athlete_id in unique_ids):
            raise InvalidBreakoutFilter("athlete_id must be positive")
        context = self._context(season)
        return {
            athlete_id: self._player_item(context, context.players_by_id[athlete_id])
            for athlete_id in unique_ids
            if athlete_id in context.players_by_id
        }

    def _context(self, season: int) -> _BreakoutContext:
        self._validate_season(season)
        bind = self.session.get_bind()
        cache_key = (
            id(bind),
            season,
            self.evaluation_cutoff,
            METHODOLOGY_VERSION,
            COVERAGE_POLICY_VERSION,
        )
        now = monotonic()
        with self._cache_lock:
            expired = [
                key
                for key, value in self._cache.items()
                if now - value.created_at >= CACHE_TTL_SECONDS
            ]
            for key in expired:
                self._cache.pop(key, None)
            cached = self._cache.get(cache_key)
            if cached is not None:
                self._cache.move_to_end(cache_key)
                return cached.context

            context = self._load_context(season)
            self._cache[cache_key] = _CachedContext(now, context)
            self._cache.move_to_end(cache_key)
            while len(self._cache) > MAX_CACHE_ENTRIES:
                self._cache.popitem(last=False)
            return context

    def _load_context(self, season: int) -> _BreakoutContext:
        try:
            pipeline = self._calculate_pipeline(season, self.evaluation_cutoff)
        except (SQLAlchemyError, BreakoutDataIntegrityError) as error:
            raise BreakoutReadUnavailable(
                "Breakout data is temporarily unavailable"
            ) from error

        names = {
            item.athlete_id: item.display_name
            for item in pipeline.inputs.athlete_names
        }
        team_names = {
            item.team_id: item.team_name for item in pipeline.inputs.team_names
        }
        players = pipeline.snapshot.players if pipeline.snapshot is not None else ()
        missing_names = [
            player.athlete_id
            for player in players
            if player.athlete_id not in names
        ]
        if missing_names:
            raise BreakoutReadUnavailable("Breakout data is temporarily unavailable")
        missing_team_names = sorted(
            {
                team_id
                for player in players
                for window in (player.recent, player.baseline)
                if window is not None
                for team_id in window.team_ids
                if team_id not in team_names
            }
        )
        if missing_team_names:
            raise BreakoutReadUnavailable("Breakout data is temporarily unavailable")
        return _BreakoutContext(
            pipeline=pipeline,
            players=tuple(players),
            players_by_id=MappingProxyType(
                {player.athlete_id: player for player in players}
            ),
            names_by_id=MappingProxyType(names),
            team_names_by_id=MappingProxyType(team_names),
        )

    def _calculate_pipeline(
        self,
        season: int,
        evaluation_cutoff: datetime,
    ) -> BreakoutPipelineResult:
        return NCAABreakoutDatabaseService(self.session).calculate(
            season,
            evaluation_cutoff,
        )

    @staticmethod
    def _normalize_cutoff(value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("evaluation_cutoff must be timezone-aware")
        return value.astimezone(timezone.utc)

    @staticmethod
    def _validate_season(season: int) -> None:
        if season not in SUPPORTED_BREAKOUT_SEASONS:
            supported = ", ".join(str(value) for value in SUPPORTED_BREAKOUT_SEASONS)
            raise UnsupportedBreakoutSeason(
                f"Unsupported NCAA season {season}. Available seasons: {supported}"
            )

    @staticmethod
    def _validate_filters(
        *,
        team_id: int | None,
        eligibility_class: str,
        confidence: str | None,
    ) -> None:
        if team_id is not None and team_id < 1:
            raise InvalidBreakoutFilter("team_id must be positive")
        if eligibility_class not in {"all", "priority", "provisional"}:
            raise InvalidBreakoutFilter(
                "eligibility_class must be all, priority, or provisional"
            )
        if confidence is not None and confidence not in {"low", "medium", "high"}:
            raise InvalidBreakoutFilter(
                "confidence must be low, medium, or high"
            )

    def _player_item(
        self,
        context: _BreakoutContext,
        player: PlayerBreakoutResult,
    ) -> NCAABreakoutPlayerResponse:
        return NCAABreakoutPlayerResponse(
            athlete_id=player.athlete_id,
            display_name=context.names_by_id[player.athlete_id],
            season=context.pipeline.inputs.metadata.season,
            eligibility_status=player.eligibility_status,
            eligibility_class=self._eligibility_class(player),
            score_status=player.score_status,
            score=self._number(player.score),
            rank=player.rank,
            tier=player.tier,
            provisional=player.provisional,
            standard_sample=player.standard_sample,
            priority_eligible=player.priority_eligible,
            confidence=(
                NCAABreakoutConfidenceResponse(
                    value=float(player.confidence.value),
                    level=player.confidence.level,
                    provisional=player.confidence.provisional,
                )
                if player.confidence is not None
                else None
            ),
            improvement=self._number(player.improvement),
            current_quality=self._number(player.current_quality),
            opportunity=self._number(player.opportunity),
            recent_teams=self._teams(context, player.recent),
            recent_sample=self._sample(player.recent),
            baseline_sample=self._sample(player.baseline),
            primary_reason=player.primary_reason,
            warnings=list(player.warnings),
        )

    @staticmethod
    def _teams(
        context: _BreakoutContext,
        window: WindowAggregate | None,
    ) -> list[NCAABreakoutTeamResponse]:
        if window is None:
            return []
        return [
            NCAABreakoutTeamResponse(
                team_id=team_id,
                team_name=context.team_names_by_id[team_id],
            )
            for team_id in window.team_ids
        ]

    @staticmethod
    def _eligibility_class(player: PlayerBreakoutResult) -> str:
        if player.tier == "PRIORITY_REVIEW":
            return "priority"
        if player.provisional:
            return "provisional"
        if player.eligibility_status == "ELIGIBLE":
            return "standard"
        return "insufficient"

    @staticmethod
    def _number(value: Decimal | None) -> float | None:
        return float(value) if value is not None else None

    @classmethod
    def _sample(
        cls,
        window: WindowAggregate | None,
    ) -> NCAABreakoutSampleResponse | None:
        if window is None:
            return None
        return NCAABreakoutSampleResponse(
            games=window.games,
            minutes=float(window.minutes),
            first_game_at=window.first_game_at,
            last_game_at=window.last_game_at,
            team_ids=list(window.team_ids),
        )

    @classmethod
    def _window(
        cls,
        window: WindowAggregate | None,
    ) -> NCAABreakoutWindowResponse | None:
        if window is None:
            return None
        return NCAABreakoutWindowResponse(
            **cls._sample(window).model_dump(),
            points=window.points,
            rebounds=window.rebounds,
            assists=window.assists,
            steals=window.steals,
            blocks=window.blocks,
            turnovers=window.turnovers,
            field_goals_made=window.field_goals_made,
            field_goals_attempted=window.field_goals_attempted,
            three_point_made=window.three_point_made,
            three_point_attempted=window.three_point_attempted,
            free_throws_made=window.free_throws_made,
            free_throws_attempted=window.free_throws_attempted,
            shot_opportunities=float(window.shot_opportunities),
            points_per_40=cls._number(window.points_per_40),
            assists_per_40=cls._number(window.assists_per_40),
            rebounds_per_40=cls._number(window.rebounds_per_40),
            steals_per_40=cls._number(window.steals_per_40),
            blocks_per_40=cls._number(window.blocks_per_40),
            turnovers_per_40=cls._number(window.turnovers_per_40),
            true_shooting=float(window.true_shooting),
            true_shooting_used_prior=window.true_shooting_used_prior,
        )

    @staticmethod
    def _metric(metric) -> NCAABreakoutMetricResponse:
        return NCAABreakoutMetricResponse(
            code=metric.code,
            label=metric.label,
            direction=metric.direction,
            unit=metric.unit,
            weight=float(metric.weight),
            baseline_value=float(metric.baseline_value),
            recent_value=float(metric.recent_value),
            directional_delta=float(metric.directional_delta),
            paired_reliability=float(metric.paired_reliability),
            improvement_value=float(metric.improvement_value),
            improvement_percentile=float(metric.improvement_percentile),
            improvement_contribution=float(metric.improvement_contribution),
            stabilized_recent=float(metric.stabilized_recent),
            quality_percentile=float(metric.quality_percentile),
            quality_contribution=float(metric.quality_contribution),
        )

    @staticmethod
    def _persistence(
        player: PlayerBreakoutResult,
    ) -> NCAABreakoutPersistenceResponse | None:
        persistence = player.persistence
        if persistence is None:
            return None
        return NCAABreakoutPersistenceResponse(
            iterations=len(persistence.values),
            positive_count=persistence.positive_count,
            minimum_improvement=float(persistence.minimum_improvement),
            maximum_drop=float(persistence.maximum_drop),
            outlier_sensitive=persistence.outlier_sensitive,
            values=[
                NCAABreakoutLeaveOneOutResponse(
                    omitted_game_id=value.omitted_game_id,
                    improvement=float(value.improvement),
                )
                for value in persistence.values
            ],
        )

    @staticmethod
    def _cohort(summary: BreakoutCohortSummary) -> NCAABreakoutCohortResponse:
        return NCAABreakoutCohortResponse(
            candidate_athletes=summary.candidate_athletes,
            eligible_athletes=summary.eligible_athletes,
            insufficient_athletes=summary.insufficient_athletes,
            excluded_data_quality_athletes=(
                summary.excluded_data_quality_athletes
            ),
            provisional_athletes=summary.provisional_athletes,
            priority_eligible_athletes=summary.priority_eligible_athletes,
            scored_athletes=summary.scored_athletes,
            null_score_athletes=summary.null_score_athletes,
            low_confidence_athletes=summary.low_confidence_athletes,
            medium_confidence_athletes=summary.medium_confidence_athletes,
            high_confidence_athletes=summary.high_confidence_athletes,
            invalid_player_observations=summary.invalid_player_observations,
            coverage_excluded_player_observations=(
                summary.coverage_excluded_player_observations
            ),
            minimum_score=NCAABreakoutReadService._number(summary.minimum_score),
            maximum_score=NCAABreakoutReadService._number(summary.maximum_score),
        )

    def _metadata(
        self,
        context: _BreakoutContext,
    ) -> NCAABreakoutMetadataResponse:
        pipeline = context.pipeline
        load = pipeline.inputs.metadata
        snapshot = pipeline.snapshot.metadata if pipeline.snapshot is not None else None
        return NCAABreakoutMetadataResponse(
            methodology_version=METHODOLOGY_VERSION,
            coverage_policy_version=load.coverage_policy_version,
            season=load.season,
            evaluation_cutoff=load.evaluation_time,
            latest_source_game_at=load.latest_source_game_at,
            is_demo_snapshot=self.is_demo_snapshot,
            cutoff_policy=(
                DEMO_SNAPSHOT_CUTOFF_POLICY if self.is_demo_snapshot else CUTOFF_POLICY
            ),
            cutoff_semantics=load.cutoff_semantics,
            pipeline_status=pipeline.status,
            snapshot_status=snapshot.snapshot_status if snapshot is not None else None,
            snapshot_id=snapshot.snapshot_id if snapshot is not None else None,
            input_fingerprint=(
                snapshot.input_fingerprint if snapshot is not None else None
            ),
            source_games=load.source_games,
            source_player_rows=load.source_player_rows,
            qualifying_population_rows=(
                snapshot.qualifying_population_rows if snapshot is not None else 0
            ),
            cohort=self._cohort(pipeline.summary),
            game_exclusion_counts=dict(load.game_exclusion_counts),
            known_quarantined_games=len(load.known_quarantined_game_ids),
            known_partial_games=len(load.known_partial_game_ids),
            recovered_games=len(load.recovered_game_ids),
            percentile_population=(
                snapshot.percentile_population if snapshot is not None else None
            ),
            tie_breaking=snapshot.tie_breaking if snapshot is not None else None,
            rounding=snapshot.rounding if snapshot is not None else None,
            score_interpretation=SCORE_INTERPRETATION,
            research_status=RESEARCH_STATUS,
            filtering_policy=FILTERING_POLICY,
            team_filter_semantics=TEAM_FILTER_SEMANTICS,
            team_options=self._team_options(context),
            provenance_limitation=load.historical_availability_note,
        )

    @classmethod
    def _team_options(
        cls,
        context: _BreakoutContext,
    ) -> list[NCAABreakoutTeamResponse]:
        team_ids = {
            team_id
            for player in context.players
            if player.score_status == "SCORED"
            and player.eligibility_status == "ELIGIBLE"
            and player.score is not None
            and player.recent is not None
            for team_id in player.recent.team_ids
        }
        return [
            NCAABreakoutTeamResponse(team_id=team_id, team_name=team_name)
            for team_name, team_id in sorted(
                (context.team_names_by_id[team_id], team_id)
                for team_id in team_ids
            )
        ]

    @staticmethod
    def _pagination(total: int, limit: int, offset: int) -> NCAAPagination:
        return NCAAPagination(
            total=total,
            limit=limit,
            offset=offset,
            has_more=offset + limit < total,
        )

    @staticmethod
    def _player_limitations(
        context: _BreakoutContext,
        player: PlayerBreakoutResult,
    ) -> list[str]:
        limitations = [
            SCORE_INTERPRETATION,
            context.pipeline.inputs.metadata.historical_availability_note,
        ]
        if player.score is None:
            limitations.append(
                "score is null because the locked methodology found insufficient "
                "player evidence or an insufficient reference population"
            )
        if player.provisional:
            limitations.append(
                "provisional result: the player meets minimum eligibility but not "
                "the standard baseline sample"
            )
        if player.confidence is not None and player.confidence.level == "low":
            limitations.append("low-confidence result; interpret the ranking cautiously")
        if player.exclusion_counts:
            limitations.append(
                "invalid, unverified, non-final, or quarantined observations are "
                "excluded rather than imputed"
            )
        return limitations
