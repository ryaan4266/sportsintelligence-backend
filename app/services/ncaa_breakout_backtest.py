from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import math
import random
from time import perf_counter
from typing import Literal, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.ncaa_breakout import (
    Appearance,
    BreakoutSnapshot,
    GameInput,
    METRICS,
    METHODOLOGY_VERSION,
    NCAABreakoutCalculator,
    PlayerBreakoutResult,
    PlayerGameInput,
    WindowAggregate,
    validate_player_row,
    aggregate_window,
    empirical_midrank,
    game_exclusion_reasons,
)
from app.services.ncaa_breakout_data import (
    AthleteDisplayName,
    BreakoutDatabaseInputs,
    NCAABreakoutDatabaseService,
)
from app.services.ncaa_impact import NCAAImpactCalculator, PlayerStatInput


BACKTEST_VERSION = "athena-breakout-backtest-v0.1.0"
RANDOM_BASELINE_SEED = 20_260_318
DEFAULT_OUTCOME_HORIZON = timedelta(days=14)
MINIMUM_OUTCOME_GAMES = 3
MINIMUM_OUTCOME_MINUTES = Decimal("45")
TOP_FRACTION = Decimal("0.10")
BOOTSTRAP_SAMPLES = 200

RankingMethod = Literal[
    "breakout",
    "recent_ppg",
    "ppg_change",
    "impact_quality",
    "random",
]


@dataclass(frozen=True, slots=True)
class RetrospectiveSeasonData:
    season: int
    dataset_snapshot_time: datetime
    games: tuple[GameInput, ...]
    player_rows: tuple[PlayerGameInput, ...]
    athlete_names: tuple[AthleteDisplayName, ...]
    database_query_count: int
    provenance_mode: str
    limitation: str

    def display_name_for(self, athlete_id: int) -> str | None:
        for item in self.athlete_names:
            if item.athlete_id == athlete_id:
                return item.display_name
        return None


@dataclass(frozen=True, slots=True)
class FutureOutcome:
    athlete_id: int
    games: int
    minutes: Decimal
    minutes_per_game: Decimal
    points_per_40: Decimal
    true_shooting: Decimal
    all_around_quality: Decimal
    top_quartile_quality: bool


@dataclass(frozen=True, slots=True)
class MethodCutoffEvaluation:
    method: RankingMethod
    population: int
    selected: int
    hits: int
    precision: Decimal
    base_rate: Decimal
    lift: Decimal | None
    mean_future_quality: Decimal
    retained_scoring_rate: Decimal
    selected_athlete_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class CutoffBacktestResult:
    cutoff: datetime
    outcome_end: datetime
    input_games: int
    input_player_rows: int
    scored_athletes: int
    priority_eligible_athletes: int
    provisional_athletes: int
    low_confidence_athletes: int
    medium_confidence_athletes: int
    high_confidence_athletes: int
    complete_outcomes: int
    missing_outcomes: int
    impact_common_population: int
    max_input_event_at: datetime | None
    min_outcome_event_at: datetime | None
    max_outcome_event_at: datetime | None
    snapshot_id: str
    methods: tuple[MethodCutoffEvaluation, ...]
    impact_common_methods: tuple[MethodCutoffEvaluation, ...]


@dataclass(frozen=True, slots=True)
class MethodSummary:
    method: RankingMethod
    cutoff_count: int
    population_observations: int
    selected_observations: int
    unique_selected_athletes: int
    precision: Decimal
    precision_ci_low: Decimal
    precision_ci_high: Decimal
    base_rate: Decimal
    lift: Decimal | None
    mean_future_quality: Decimal
    retained_scoring_rate: Decimal
    adjacent_top_set_jaccard: Decimal


@dataclass(frozen=True, slots=True)
class SegmentSummary:
    segment: str
    observations: int
    unique_athletes: int
    top_quartile_outcome_rate: Decimal
    mean_future_quality: Decimal
    retained_scoring_rate: Decimal
    breakout_top_decile_observations: int
    breakout_top_decile_precision: Decimal | None


@dataclass(frozen=True, slots=True)
class HistoricalBacktestResult:
    backtest_version: str
    methodology_version: str
    season: int
    dataset_snapshot_time: datetime
    outcome_horizon_days: int
    random_seed: int
    provenance_mode: str
    provenance_limitation: str
    database_query_count: int
    cutoff_results: tuple[CutoffBacktestResult, ...]
    method_summaries: tuple[MethodSummary, ...]
    impact_common_method_summaries: tuple[MethodSummary, ...]
    eligibility_segments: tuple[SegmentSummary, ...]
    confidence_segments: tuple[SegmentSummary, ...]
    outlier_segments: tuple[SegmentSummary, ...]
    backtest_id: str
    load_seconds: float
    evaluation_seconds: float
    total_seconds: float


@dataclass(frozen=True, slots=True)
class _EvaluationObservation:
    cutoff: datetime
    athlete_id: int
    breakout_score: Decimal
    recent_ppg: Decimal
    ppg_change: Decimal
    impact_quality: Decimal | None
    random_value: int
    outcome: FutureOutcome
    retained_scoring: bool
    eligibility_segment: str
    confidence_segment: str
    outlier_segment: str


@dataclass(slots=True)
class _ImpactAggregate:
    athlete_id: int
    team_id: int
    games: int = 0
    minutes: Decimal = Decimal("0")
    points: int = 0
    rebounds: int = 0
    assists: int = 0
    steals: int = 0
    blocks: int = 0
    turnovers: int = 0
    field_goals_attempted: int = 0
    free_throws_attempted: int = 0


class NCAARetrospectiveEventLoader:
    """Load the current corrected store for event-time-only historical analysis.

    This intentionally calls the strict production loader at the dataset snapshot
    time, not at a historical event cutoff. The backtester later slices only on game
    event timestamps. It is therefore retrospective and must never be described as
    reconstructing what the provider or Athena knew at the historical cutoff.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def load(
        self, season: int, dataset_snapshot_time: datetime
    ) -> RetrospectiveSeasonData:
        loaded = NCAABreakoutDatabaseService(self.session).load_inputs(
            season, dataset_snapshot_time
        )
        return RetrospectiveSeasonData(
            season=season,
            dataset_snapshot_time=loaded.metadata.evaluation_time,
            games=loaded.games,
            player_rows=loaded.player_rows,
            athlete_names=loaded.athlete_names,
            database_query_count=loaded.metadata.query_count,
            provenance_mode="retrospective_current_verified_event_time",
            limitation=(
                "Historical events are evaluated from the current corrected store. "
                "Observation, identity, and audit timestamps do not establish what "
                "Athena or the provider knew on the historical event date."
            ),
        )


class NCAABreakoutBacktester:
    """Run the locked breakout model and fixed baselines over historical cutoffs."""

    def __init__(
        self,
        session: Session,
        calculator: NCAABreakoutCalculator | None = None,
        *,
        require_read_only: bool = True,
    ) -> None:
        self.session = session
        self.calculator = calculator or NCAABreakoutCalculator()
        self.require_read_only = require_read_only

    def run(
        self,
        season: int,
        dataset_snapshot_time: datetime,
        cutoffs: Sequence[datetime],
        *,
        outcome_horizon: timedelta = DEFAULT_OUTCOME_HORIZON,
    ) -> HistoricalBacktestResult:
        started = perf_counter()
        normalized_snapshot = _aware_utc(
            dataset_snapshot_time, "dataset_snapshot_time"
        )
        normalized_cutoffs = _validate_cutoffs(cutoffs, outcome_horizon)
        self._assert_read_only()

        load_started = perf_counter()
        data = NCAARetrospectiveEventLoader(self.session).load(
            season, normalized_snapshot
        )
        load_seconds = perf_counter() - load_started

        evaluation_started = perf_counter()
        rows_by_game: dict[int, list[PlayerGameInput]] = defaultdict(list)
        for row in data.player_rows:
            rows_by_game[row.game_id].append(row)

        cutoff_results: list[CutoffBacktestResult] = []
        observations_by_cutoff: list[tuple[_EvaluationObservation, ...]] = []
        full_ranking_sets: dict[RankingMethod, list[frozenset[int]]] = defaultdict(list)
        impact_ranking_sets: dict[RankingMethod, list[frozenset[int]]] = defaultdict(list)

        for cutoff in normalized_cutoffs:
            result, observations, ranking_sets, impact_sets = self._evaluate_cutoff(
                data,
                rows_by_game,
                cutoff,
                outcome_horizon,
            )
            cutoff_results.append(result)
            observations_by_cutoff.append(observations)
            for method, athlete_ids in ranking_sets.items():
                full_ranking_sets[method].append(athlete_ids)
            for method, athlete_ids in impact_sets.items():
                impact_ranking_sets[method].append(athlete_ids)

        method_summaries = _summarize_methods(
            observations_by_cutoff,
            cutoff_results,
            full_ranking_sets,
            include_impact=False,
            seed=RANDOM_BASELINE_SEED,
        )
        impact_common_summaries = _summarize_methods(
            observations_by_cutoff,
            cutoff_results,
            impact_ranking_sets,
            include_impact=True,
            seed=RANDOM_BASELINE_SEED + 1,
            impact_common=True,
        )

        all_observations = tuple(
            observation
            for cutoff_observations in observations_by_cutoff
            for observation in cutoff_observations
        )
        breakout_selected = {
            (result.cutoff, athlete_id)
            for result in cutoff_results
            for method in result.methods
            if method.method == "breakout"
            for athlete_id in method.selected_athlete_ids
        }
        eligibility_segments = _segment_summaries(
            all_observations,
            breakout_selected,
            "eligibility_segment",
            ("priority", "provisional"),
        )
        confidence_segments = _segment_summaries(
            all_observations,
            breakout_selected,
            "confidence_segment",
            ("low", "medium", "high"),
        )
        outlier_segments = _segment_summaries(
            all_observations,
            breakout_selected,
            "outlier_segment",
            ("outlier_sensitive", "not_outlier_sensitive"),
        )
        evaluation_seconds = perf_counter() - evaluation_started
        backtest_id = _backtest_id(
            season,
            normalized_snapshot,
            normalized_cutoffs,
            outcome_horizon,
            cutoff_results,
        )
        return HistoricalBacktestResult(
            backtest_version=BACKTEST_VERSION,
            methodology_version=METHODOLOGY_VERSION,
            season=season,
            dataset_snapshot_time=normalized_snapshot,
            outcome_horizon_days=outcome_horizon.days,
            random_seed=RANDOM_BASELINE_SEED,
            provenance_mode=data.provenance_mode,
            provenance_limitation=data.limitation,
            database_query_count=data.database_query_count
            + (1 if self._read_only_check_is_query() else 0),
            cutoff_results=tuple(cutoff_results),
            method_summaries=method_summaries,
            impact_common_method_summaries=impact_common_summaries,
            eligibility_segments=eligibility_segments,
            confidence_segments=confidence_segments,
            outlier_segments=outlier_segments,
            backtest_id=backtest_id,
            load_seconds=load_seconds,
            evaluation_seconds=evaluation_seconds,
            total_seconds=perf_counter() - started,
        )

    def _assert_read_only(self) -> None:
        if not self.require_read_only:
            return
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            raise RuntimeError(
                "read-only enforcement is only supported for PostgreSQL; pass "
                "require_read_only=False only for isolated test databases"
            )
        status = self.session.scalar(
            text("select current_setting('transaction_read_only')")
        )
        if status != "on":
            raise RuntimeError("historical backtest requires a READ ONLY transaction")

    def _read_only_check_is_query(self) -> bool:
        return self.require_read_only and self.session.get_bind().dialect.name == "postgresql"

    def _evaluate_cutoff(
        self,
        data: RetrospectiveSeasonData,
        rows_by_game: dict[int, list[PlayerGameInput]],
        cutoff: datetime,
        outcome_horizon: timedelta,
    ) -> tuple[
        CutoffBacktestResult,
        tuple[_EvaluationObservation, ...],
        dict[RankingMethod, frozenset[int]],
        dict[RankingMethod, frozenset[int]],
    ]:
        input_games = tuple(game for game in data.games if game.start_time <= cutoff)
        input_game_ids = {game.game_id for game in input_games}
        input_rows = tuple(
            row for row in data.player_rows if row.game_id in input_game_ids
        )
        snapshot = self.calculator.calculate(
            data.season, cutoff, input_games, input_rows
        )
        scored_players = tuple(
            player for player in snapshot.players if player.score is not None
        )
        impact_scores = _historical_impact_scores(
            data,
            input_games,
            rows_by_game,
            cutoff,
        )
        outcome_end = cutoff + outcome_horizon
        outcomes, min_outcome_at, max_outcome_at = _future_outcomes(
            data.games,
            rows_by_game,
            cutoff,
            outcome_end,
            snapshot,
        )

        observations: list[_EvaluationObservation] = []
        for player in scored_players:
            outcome = outcomes.get(player.athlete_id)
            if outcome is None or player.recent is None or player.baseline is None:
                continue
            recent_ppg = Decimal(player.recent.points) / Decimal(player.recent.games)
            baseline_ppg = Decimal(player.baseline.points) / Decimal(
                player.baseline.games
            )
            confidence = player.confidence.level if player.confidence else "low"
            observations.append(
                _EvaluationObservation(
                    cutoff=cutoff,
                    athlete_id=player.athlete_id,
                    breakout_score=player.score,
                    recent_ppg=recent_ppg,
                    ppg_change=recent_ppg - baseline_ppg,
                    impact_quality=impact_scores.get(player.athlete_id),
                    random_value=_random_value(cutoff, player.athlete_id),
                    outcome=outcome,
                    retained_scoring=(
                        player.baseline.points_per_40 is not None
                        and outcome.points_per_40 > player.baseline.points_per_40
                    ),
                    eligibility_segment=(
                        "priority" if player.priority_eligible else "provisional"
                    ),
                    confidence_segment=confidence,
                    outlier_segment=(
                        "outlier_sensitive"
                        if player.persistence is not None
                        and player.persistence.outlier_sensitive
                        else "not_outlier_sensitive"
                    ),
                )
            )

        ordered_observations = tuple(sorted(observations, key=lambda item: item.athlete_id))
        methods, ranking_sets = _evaluate_methods(ordered_observations)
        impact_common = tuple(
            item for item in ordered_observations if item.impact_quality is not None
        )
        impact_methods, impact_sets = _evaluate_methods(
            impact_common, include_impact=True
        )
        confidence_counts = defaultdict(int)
        for player in scored_players:
            if player.confidence is not None:
                confidence_counts[player.confidence.level] += 1
        max_input = max((game.start_time for game in input_games), default=None)
        result = CutoffBacktestResult(
            cutoff=cutoff,
            outcome_end=outcome_end,
            input_games=len(input_games),
            input_player_rows=len(input_rows),
            scored_athletes=len(scored_players),
            priority_eligible_athletes=sum(
                player.priority_eligible for player in scored_players
            ),
            provisional_athletes=sum(player.provisional for player in scored_players),
            low_confidence_athletes=confidence_counts["low"],
            medium_confidence_athletes=confidence_counts["medium"],
            high_confidence_athletes=confidence_counts["high"],
            complete_outcomes=len(ordered_observations),
            missing_outcomes=len(scored_players) - len(ordered_observations),
            impact_common_population=len(impact_common),
            max_input_event_at=max_input,
            min_outcome_event_at=min_outcome_at,
            max_outcome_event_at=max_outcome_at,
            snapshot_id=snapshot.metadata.snapshot_id,
            methods=methods,
            impact_common_methods=impact_methods,
        )
        return result, ordered_observations, ranking_sets, impact_sets


def _aware_utc(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _validate_cutoffs(
    cutoffs: Sequence[datetime], outcome_horizon: timedelta
) -> tuple[datetime, ...]:
    if outcome_horizon <= timedelta(0):
        raise ValueError("outcome_horizon must be positive")
    normalized = tuple(_aware_utc(value, "cutoff") for value in cutoffs)
    if not normalized:
        raise ValueError("at least one historical cutoff is required")
    if tuple(sorted(set(normalized))) != normalized:
        raise ValueError("cutoffs must be unique and strictly increasing")
    return normalized


def _valid_appearances(
    games: Sequence[GameInput],
    rows_by_game: dict[int, list[PlayerGameInput]],
) -> tuple[Appearance, ...]:
    appearances: list[Appearance] = []
    for game in games:
        if game_exclusion_reasons(game):
            continue
        for row in rows_by_game.get(game.game_id, ()):
            minutes, reasons = validate_player_row(row)
            if reasons or minutes is None or minutes <= 0:
                continue
            appearances.append(Appearance(game=game, player=row, minutes=minutes))
    return tuple(appearances)


def _future_outcomes(
    all_games: Sequence[GameInput],
    rows_by_game: dict[int, list[PlayerGameInput]],
    cutoff: datetime,
    outcome_end: datetime,
    snapshot: BreakoutSnapshot,
) -> tuple[dict[int, FutureOutcome], datetime | None, datetime | None]:
    future_games = tuple(
        game for game in all_games if cutoff < game.start_time <= outcome_end
    )
    appearances = _valid_appearances(future_games, rows_by_game)
    by_athlete: dict[int, list[Appearance]] = defaultdict(list)
    for appearance in appearances:
        by_athlete[appearance.player.athlete_id].append(appearance)

    aggregates: dict[int, WindowAggregate] = {}
    for athlete_id, athlete_appearances in by_athlete.items():
        aggregate = aggregate_window(
            athlete_appearances, snapshot.population_priors.true_shooting
        )
        if (
            aggregate.games >= MINIMUM_OUTCOME_GAMES
            and aggregate.minutes >= MINIMUM_OUTCOME_MINUTES
            and aggregate.points_per_40 is not None
        ):
            aggregates[athlete_id] = aggregate

    references = {
        metric.code: tuple(
            aggregate.metric_value(metric) for aggregate in aggregates.values()
        )
        for metric in METRICS
    }
    raw_quality: dict[int, Decimal] = {}
    for athlete_id, aggregate in aggregates.items():
        raw_quality[athlete_id] = sum(
            (
                empirical_midrank(
                    aggregate.metric_value(metric), references[metric.code]
                )
                * metric.weight
                if metric.direction == "higher"
                else (
                    Decimal("1")
                    - empirical_midrank(
                        aggregate.metric_value(metric), references[metric.code]
                    )
                )
                * metric.weight
            )
            for metric in METRICS
        )
    quality_reference = tuple(raw_quality.values())
    outcomes: dict[int, FutureOutcome] = {}
    for athlete_id, aggregate in aggregates.items():
        quality = Decimal("100") * empirical_midrank(
            raw_quality[athlete_id], quality_reference
        )
        outcomes[athlete_id] = FutureOutcome(
            athlete_id=athlete_id,
            games=aggregate.games,
            minutes=aggregate.minutes,
            minutes_per_game=aggregate.minutes / Decimal(aggregate.games),
            points_per_40=aggregate.points_per_40,
            true_shooting=aggregate.true_shooting,
            all_around_quality=quality,
            top_quartile_quality=quality >= Decimal("75"),
        )
    eligible_future_dates = tuple(
        appearance.game.start_time for appearance in appearances
    )
    return (
        outcomes,
        min(eligible_future_dates) if eligible_future_dates else None,
        max(eligible_future_dates) if eligible_future_dates else None,
    )


def _historical_impact_scores(
    data: RetrospectiveSeasonData,
    input_games: Sequence[GameInput],
    rows_by_game: dict[int, list[PlayerGameInput]],
    cutoff: datetime,
) -> dict[int, Decimal]:
    appearances = _valid_appearances(input_games, rows_by_game)
    aggregates: dict[tuple[int, int], _ImpactAggregate] = {}
    for appearance in appearances:
        row = appearance.player
        key = (row.athlete_id, row.team_id)
        aggregate = aggregates.setdefault(
            key, _ImpactAggregate(athlete_id=row.athlete_id, team_id=row.team_id)
        )
        aggregate.games += 1
        aggregate.minutes += appearance.minutes
        aggregate.points += int(row.points)
        aggregate.rebounds += int(row.rebounds)
        aggregate.assists += int(row.assists)
        aggregate.steals += int(row.steals)
        aggregate.blocks += int(row.blocks)
        aggregate.turnovers += int(row.turnovers)
        aggregate.field_goals_attempted += int(row.field_goals_attempted)
        aggregate.free_throws_attempted += int(row.free_throws_attempted)

    if not aggregates:
        return {}
    stat_rows = [
        PlayerStatInput(
            season=data.season,
            athlete_id=item.athlete_id,
            display_name=data.display_name_for(item.athlete_id)
            or f"Athlete {item.athlete_id}",
            team_id=item.team_id,
            team_name=f"Team {item.team_id}",
            conference_id=None,
            conference_name=None,
            raw_position=None,
            games=item.games,
            minutes=item.minutes,
            points=item.points,
            rebounds=item.rebounds,
            assists=item.assists,
            steals=item.steals,
            blocks=item.blocks,
            turnovers=item.turnovers,
            field_goals_attempted=item.field_goals_attempted,
            free_throws_attempted=item.free_throws_attempted,
            observed_at=cutoff,
        )
        for item in sorted(
            aggregates.values(), key=lambda value: (value.athlete_id, value.team_id)
        )
    ]
    impact = NCAAImpactCalculator().calculate(data.season, stat_rows, [])
    return {
        player.athlete_id: player.impact_score
        for player in impact.players
        if player.impact_score is not None
    }


def _random_value(cutoff: datetime, athlete_id: int) -> int:
    payload = f"{RANDOM_BASELINE_SEED}:{cutoff.isoformat()}:{athlete_id}".encode()
    return int(hashlib.sha256(payload).hexdigest(), 16)


def _method_value(
    observation: _EvaluationObservation, method: RankingMethod
) -> Decimal | int | None:
    if method == "breakout":
        return observation.breakout_score
    if method == "recent_ppg":
        return observation.recent_ppg
    if method == "ppg_change":
        return observation.ppg_change
    if method == "impact_quality":
        return observation.impact_quality
    if method == "random":
        return observation.random_value
    raise KeyError(method)


def _evaluate_methods(
    observations: Sequence[_EvaluationObservation],
    *,
    include_impact: bool = False,
) -> tuple[
    tuple[MethodCutoffEvaluation, ...],
    dict[RankingMethod, frozenset[int]],
]:
    methods: tuple[RankingMethod, ...] = (
        ("breakout", "recent_ppg", "ppg_change", "impact_quality", "random")
        if include_impact
        else ("breakout", "recent_ppg", "ppg_change", "random")
    )
    evaluations: list[MethodCutoffEvaluation] = []
    ranking_sets: dict[RankingMethod, frozenset[int]] = {}
    if not observations:
        return (), ranking_sets
    base_rate = Decimal(
        sum(item.outcome.top_quartile_quality for item in observations)
    ) / Decimal(len(observations))
    selected_count = max(
        1,
        math.ceil(Decimal(len(observations)) * TOP_FRACTION),
    )
    for method in methods:
        ordered = sorted(
            observations,
            key=lambda item: (
                -_method_value(item, method),  # type: ignore[operator]
                item.athlete_id,
            ),
        )
        selected = ordered[:selected_count]
        hits = sum(item.outcome.top_quartile_quality for item in selected)
        precision = Decimal(hits) / Decimal(len(selected))
        retained = Decimal(sum(item.retained_scoring for item in selected)) / Decimal(
            len(selected)
        )
        mean_quality = sum(
            (item.outcome.all_around_quality for item in selected), Decimal("0")
        ) / Decimal(len(selected))
        athlete_ids = tuple(item.athlete_id for item in selected)
        evaluations.append(
            MethodCutoffEvaluation(
                method=method,
                population=len(observations),
                selected=len(selected),
                hits=hits,
                precision=precision,
                base_rate=base_rate,
                lift=precision / base_rate if base_rate > 0 else None,
                mean_future_quality=mean_quality,
                retained_scoring_rate=retained,
                selected_athlete_ids=athlete_ids,
            )
        )
        ranking_sets[method] = frozenset(athlete_ids)
    return tuple(evaluations), ranking_sets


def _summarize_methods(
    observations_by_cutoff: Sequence[Sequence[_EvaluationObservation]],
    cutoff_results: Sequence[CutoffBacktestResult],
    ranking_sets: dict[RankingMethod, list[frozenset[int]]],
    *,
    include_impact: bool,
    seed: int,
    impact_common: bool = False,
) -> tuple[MethodSummary, ...]:
    methods: tuple[RankingMethod, ...] = (
        ("breakout", "recent_ppg", "ppg_change", "impact_quality", "random")
        if include_impact
        else ("breakout", "recent_ppg", "ppg_change", "random")
    )
    summaries: list[MethodSummary] = []
    for method_index, method in enumerate(methods):
        evaluations = [
            evaluation
            for cutoff in cutoff_results
            for evaluation in (
                cutoff.impact_common_methods if impact_common else cutoff.methods
            )
            if evaluation.method == method
        ]
        if not evaluations:
            continue
        selected_pairs = {
            (cutoff.cutoff, athlete_id)
            for cutoff in cutoff_results
            for evaluation in (
                cutoff.impact_common_methods if impact_common else cutoff.methods
            )
            if evaluation.method == method
            for athlete_id in evaluation.selected_athlete_ids
        }
        source_observations = tuple(
            item
            for cutoff_observations in observations_by_cutoff
            for item in cutoff_observations
            if not impact_common or item.impact_quality is not None
        )
        selected_observations = tuple(
            item
            for item in source_observations
            if (item.cutoff, item.athlete_id) in selected_pairs
        )
        hits = sum(item.outcome.top_quartile_quality for item in selected_observations)
        precision = Decimal(hits) / Decimal(len(selected_observations))
        population_hits = sum(
            item.outcome.top_quartile_quality for item in source_observations
        )
        base_rate = Decimal(population_hits) / Decimal(len(source_observations))
        mean_quality = sum(
            (item.outcome.all_around_quality for item in selected_observations),
            Decimal("0"),
        ) / Decimal(len(selected_observations))
        retained = Decimal(
            sum(item.retained_scoring for item in selected_observations)
        ) / Decimal(len(selected_observations))
        ci_low, ci_high = _cluster_precision_interval(
            selected_observations, seed + method_index
        )
        sets = ranking_sets.get(method, [])
        jaccards = [
            _jaccard(first, second) for first, second in zip(sets, sets[1:])
        ]
        summaries.append(
            MethodSummary(
                method=method,
                cutoff_count=len(evaluations),
                population_observations=len(source_observations),
                selected_observations=len(selected_observations),
                unique_selected_athletes=len(
                    {item.athlete_id for item in selected_observations}
                ),
                precision=precision,
                precision_ci_low=ci_low,
                precision_ci_high=ci_high,
                base_rate=base_rate,
                lift=precision / base_rate if base_rate > 0 else None,
                mean_future_quality=mean_quality,
                retained_scoring_rate=retained,
                adjacent_top_set_jaccard=(
                    sum(jaccards, Decimal("0")) / Decimal(len(jaccards))
                    if jaccards
                    else Decimal("0")
                ),
            )
        )
    return tuple(summaries)


def _cluster_precision_interval(
    observations: Sequence[_EvaluationObservation], seed: int
) -> tuple[Decimal, Decimal]:
    by_athlete: dict[int, list[_EvaluationObservation]] = defaultdict(list)
    for observation in observations:
        by_athlete[observation.athlete_id].append(observation)
    athlete_ids = sorted(by_athlete)
    if not athlete_ids:
        return Decimal("0"), Decimal("0")
    rng = random.Random(seed)
    values: list[Decimal] = []
    for _ in range(BOOTSTRAP_SAMPLES):
        sampled = [rng.choice(athlete_ids) for _ in athlete_ids]
        hits = 0
        total = 0
        for athlete_id in sampled:
            rows = by_athlete[athlete_id]
            total += len(rows)
            hits += sum(row.outcome.top_quartile_quality for row in rows)
        values.append(Decimal(hits) / Decimal(total))
    values.sort()
    return values[4], values[194]


def _segment_summaries(
    observations: Sequence[_EvaluationObservation],
    breakout_selected: set[tuple[datetime, int]],
    field: str,
    segments: Sequence[str],
) -> tuple[SegmentSummary, ...]:
    results: list[SegmentSummary] = []
    for segment in segments:
        rows = tuple(item for item in observations if getattr(item, field) == segment)
        if not rows:
            continue
        selected = tuple(
            item
            for item in rows
            if (item.cutoff, item.athlete_id) in breakout_selected
        )
        results.append(
            SegmentSummary(
                segment=segment,
                observations=len(rows),
                unique_athletes=len({item.athlete_id for item in rows}),
                top_quartile_outcome_rate=Decimal(
                    sum(item.outcome.top_quartile_quality for item in rows)
                )
                / Decimal(len(rows)),
                mean_future_quality=sum(
                    (item.outcome.all_around_quality for item in rows), Decimal("0")
                )
                / Decimal(len(rows)),
                retained_scoring_rate=Decimal(
                    sum(item.retained_scoring for item in rows)
                )
                / Decimal(len(rows)),
                breakout_top_decile_observations=len(selected),
                breakout_top_decile_precision=(
                    Decimal(
                        sum(
                            item.outcome.top_quartile_quality for item in selected
                        )
                    )
                    / Decimal(len(selected))
                    if selected
                    else None
                ),
            )
        )
    return tuple(results)


def _jaccard(first: frozenset[int], second: frozenset[int]) -> Decimal:
    union = first | second
    if not union:
        return Decimal("0")
    return Decimal(len(first & second)) / Decimal(len(union))


def _backtest_id(
    season: int,
    dataset_snapshot_time: datetime,
    cutoffs: Sequence[datetime],
    outcome_horizon: timedelta,
    results: Sequence[CutoffBacktestResult],
) -> str:
    payload = "|".join(
        [
            BACKTEST_VERSION,
            METHODOLOGY_VERSION,
            str(season),
            dataset_snapshot_time.isoformat(),
            str(outcome_horizon.total_seconds()),
            *(cutoff.isoformat() for cutoff in cutoffs),
            *(result.snapshot_id for result in results),
            *(
                ":".join(
                    (
                        result.cutoff.isoformat(),
                        evaluation.method,
                        str(evaluation.population),
                        str(evaluation.selected),
                        str(evaluation.hits),
                        str(evaluation.precision),
                        str(evaluation.mean_future_quality),
                        str(evaluation.retained_scoring_rate),
                        ",".join(
                            str(value)
                            for value in evaluation.selected_athlete_ids
                        ),
                    )
                )
                for result in results
                for evaluation in (
                    *result.methods,
                    *result.impact_common_methods,
                )
            ),
        ]
    )
    return f"{BACKTEST_VERSION}:{hashlib.sha256(payload.encode()).hexdigest()[:20]}"
