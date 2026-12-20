from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import (
    Decimal,
    InvalidOperation,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    localcontext,
)
import hashlib
import json
from typing import Literal, Sequence


METHODOLOGY_VERSION = "athena-breakout-v0.1.0"
DECIMAL_PRECISION = 40

EligibilityStatus = Literal[
    "ELIGIBLE",
    "INSUFFICIENT_RECENT",
    "INSUFFICIENT_BASELINE",
    "EXCLUDED_DATA_QUALITY",
]
ScoreStatus = Literal["SCORED", "INSUFFICIENT_EVIDENCE", "INSUFFICIENT_POPULATION"]
SnapshotStatus = Literal["COMPLETE", "INSUFFICIENT_POPULATION"]
ConfidenceLevel = Literal["low", "medium", "high"]
BreakoutTier = Literal["PRIORITY_REVIEW", "WATCH", "MONITOR"]
Direction = Literal["higher", "lower"]
ReliabilityKind = Literal["minutes", "shots"]


@dataclass(frozen=True, slots=True)
class BreakoutConfig:
    recent_games: int = 5
    baseline_min_games: int = 3
    baseline_max_games: int = 10
    recent_lookback: timedelta = timedelta(days=28)
    newest_game_max_age: timedelta = timedelta(days=14)
    recent_min_minutes: Decimal = Decimal("75")
    baseline_min_minutes: Decimal = Decimal("45")
    standard_baseline_games: int = 5
    standard_baseline_minutes: Decimal = Decimal("75")
    minute_stabilization: Decimal = Decimal("200")
    shooting_stabilization: Decimal = Decimal("50")
    minimum_reference_population: int = 100
    improvement_weight: Decimal = Decimal("0.60")
    quality_weight: Decimal = Decimal("0.30")
    opportunity_weight: Decimal = Decimal("0.10")
    opportunity_full_strength: Decimal = Decimal("25")
    medium_confidence: Decimal = Decimal("0.25")
    high_confidence: Decimal = Decimal("0.40")
    display_quantum: Decimal = Decimal("0.1")


DEFAULT_CONFIG = BreakoutConfig()


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    code: str
    label: str
    field: str | None
    direction: Direction
    weight: Decimal
    unit: str
    reliability: ReliabilityKind


METRICS = (
    MetricDefinition(
        "scoring",
        "Scoring rate",
        "points",
        "higher",
        Decimal("0.30"),
        "per_40",
        "minutes",
    ),
    MetricDefinition(
        "playmaking",
        "Playmaking",
        "assists",
        "higher",
        Decimal("0.15"),
        "per_40",
        "minutes",
    ),
    MetricDefinition(
        "rebounding",
        "Rebounding",
        "rebounds",
        "higher",
        Decimal("0.15"),
        "per_40",
        "minutes",
    ),
    MetricDefinition(
        "disruption",
        "Disruption",
        "steals",
        "higher",
        Decimal("0.10"),
        "per_40",
        "minutes",
    ),
    MetricDefinition(
        "rim_protection",
        "Rim protection",
        "blocks",
        "higher",
        Decimal("0.10"),
        "per_40",
        "minutes",
    ),
    MetricDefinition(
        "ball_security",
        "Ball security",
        "turnovers",
        "lower",
        Decimal("0.05"),
        "per_40",
        "minutes",
    ),
    MetricDefinition(
        "scoring_efficiency",
        "Scoring efficiency",
        None,
        "higher",
        Decimal("0.15"),
        "true_shooting",
        "shots",
    ),
)


@dataclass(frozen=True, slots=True)
class GameInput:
    season: int
    game_id: int
    provider_game_id: str
    start_time: datetime
    status: str
    home_team_id: int
    away_team_id: int
    home_team_division_i: bool
    away_team_division_i: bool
    home_box_complete: bool
    away_box_complete: bool
    home_positive_minutes: bool
    away_positive_minutes: bool
    quarantined: bool = False
    provenance_verified: bool = True


@dataclass(frozen=True, slots=True)
class PlayerGameInput:
    season: int
    game_id: int
    athlete_id: int
    team_id: int
    minutes: Decimal | int | float | None
    points: int | None
    rebounds: int | None
    assists: int | None
    steals: int | None
    blocks: int | None
    turnovers: int | None
    field_goals_made: int | None
    field_goals_attempted: int | None
    three_point_made: int | None
    three_point_attempted: int | None
    free_throws_made: int | None
    free_throws_attempted: int | None
    offensive_rebounds: int | None = None
    defensive_rebounds: int | None = None
    player_record_valid: bool = True
    identity_verified: bool = True


@dataclass(frozen=True, slots=True)
class Appearance:
    game: GameInput
    player: PlayerGameInput
    minutes: Decimal


@dataclass(frozen=True, slots=True)
class PopulationPriors:
    points_per_40: Decimal
    assists_per_40: Decimal
    rebounds_per_40: Decimal
    steals_per_40: Decimal
    blocks_per_40: Decimal
    turnovers_per_40: Decimal
    true_shooting: Decimal
    source_rows: int
    source_minutes: Decimal
    shot_opportunities: Decimal

    def metric_value(self, metric: MetricDefinition) -> Decimal:
        if metric.code == "scoring":
            return self.points_per_40
        if metric.code == "playmaking":
            return self.assists_per_40
        if metric.code == "rebounding":
            return self.rebounds_per_40
        if metric.code == "disruption":
            return self.steals_per_40
        if metric.code == "rim_protection":
            return self.blocks_per_40
        if metric.code == "ball_security":
            return self.turnovers_per_40
        if metric.code == "scoring_efficiency":
            return self.true_shooting
        raise KeyError(metric.code)


@dataclass(frozen=True, slots=True)
class WindowAggregate:
    game_ids: tuple[int, ...]
    team_ids: tuple[int, ...]
    games: int
    minutes: Decimal
    first_game_at: datetime | None
    last_game_at: datetime | None
    points: int
    rebounds: int
    assists: int
    steals: int
    blocks: int
    turnovers: int
    field_goals_made: int
    field_goals_attempted: int
    three_point_made: int
    three_point_attempted: int
    free_throws_made: int
    free_throws_attempted: int
    shot_opportunities: Decimal
    points_per_40: Decimal | None
    assists_per_40: Decimal | None
    rebounds_per_40: Decimal | None
    steals_per_40: Decimal | None
    blocks_per_40: Decimal | None
    turnovers_per_40: Decimal | None
    true_shooting: Decimal
    true_shooting_used_prior: bool

    def metric_value(self, metric: MetricDefinition) -> Decimal:
        if metric.code == "scoring":
            value = self.points_per_40
        elif metric.code == "playmaking":
            value = self.assists_per_40
        elif metric.code == "rebounding":
            value = self.rebounds_per_40
        elif metric.code == "disruption":
            value = self.steals_per_40
        elif metric.code == "rim_protection":
            value = self.blocks_per_40
        elif metric.code == "ball_security":
            value = self.turnovers_per_40
        elif metric.code == "scoring_efficiency":
            value = self.true_shooting
        else:
            raise KeyError(metric.code)
        if value is None:
            raise ValueError(f"window has no value for {metric.code}")
        return value


@dataclass(frozen=True, slots=True)
class ConfidenceResult:
    value: Decimal
    level: ConfidenceLevel
    provisional: bool


@dataclass(frozen=True, slots=True)
class PlayerBreakoutFeature:
    athlete_id: int
    eligibility_status: EligibilityStatus
    eligibility_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    exclusion_counts: tuple[tuple[str, int], ...]
    recent_appearances: tuple[Appearance, ...]
    baseline_appearances: tuple[Appearance, ...]
    recent: WindowAggregate | None
    baseline: WindowAggregate | None
    provisional: bool
    standard_sample: bool
    priority_eligible: bool
    confidence: ConfidenceResult | None


@dataclass(frozen=True, slots=True)
class BreakoutFeatureSet:
    methodology_version: str
    season: int
    evaluation_time: datetime
    input_fingerprint: str
    config: BreakoutConfig
    population_priors: PopulationPriors
    source_games: int
    source_player_rows: int
    qualifying_population_rows: int
    game_exclusion_counts: tuple[tuple[str, int], ...]
    players: tuple[PlayerBreakoutFeature, ...]


@dataclass(frozen=True, slots=True)
class MetricEvidence:
    code: str
    label: str
    direction: Direction
    unit: str
    weight: Decimal
    baseline_value: Decimal
    recent_value: Decimal
    directional_delta: Decimal
    paired_reliability: Decimal
    improvement_value: Decimal
    improvement_percentile: Decimal
    improvement_contribution: Decimal
    stabilized_recent: Decimal
    quality_percentile: Decimal
    quality_contribution: Decimal


@dataclass(frozen=True, slots=True)
class LeaveOneOutValue:
    omitted_game_id: int
    improvement: Decimal


@dataclass(frozen=True, slots=True)
class PersistenceResult:
    values: tuple[LeaveOneOutValue, ...]
    positive_count: int
    minimum_improvement: Decimal
    maximum_drop: Decimal
    outlier_sensitive: bool


@dataclass(frozen=True, slots=True)
class BreakoutExplanation:
    code: str
    importance: Literal["primary", "supporting"]
    metric: str
    baseline: Decimal
    recent: Decimal
    delta: Decimal
    unit: str
    contribution: Decimal
    message: str


@dataclass(frozen=True, slots=True)
class PlayerBreakoutResult:
    athlete_id: int
    eligibility_status: EligibilityStatus
    score_status: ScoreStatus
    eligibility_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    exclusion_counts: tuple[tuple[str, int], ...]
    provisional: bool
    standard_sample: bool
    priority_eligible: bool
    recent: WindowAggregate | None
    baseline: WindowAggregate | None
    confidence: ConfidenceResult | None
    metrics: tuple[MetricEvidence, ...]
    improvement: Decimal | None = None
    current_quality: Decimal | None = None
    raw_opportunity: Decimal | None = None
    opportunity_gate: Decimal | None = None
    opportunity: Decimal | None = None
    latent_evidence: Decimal | None = None
    unrounded_score: Decimal | None = None
    score: Decimal | None = None
    rank: int | None = None
    tier: BreakoutTier | None = None
    persistence: PersistenceResult | None = None
    efficiency_guard_failed: bool = False
    primary_reason: str | None = None
    explanations: tuple[BreakoutExplanation, ...] = ()


@dataclass(frozen=True, slots=True)
class BreakoutSnapshotMetadata:
    methodology_version: str
    season: int
    evaluation_time: datetime
    snapshot_status: SnapshotStatus
    snapshot_id: str
    input_fingerprint: str
    source_games: int
    source_player_rows: int
    qualifying_population_rows: int
    eligible_athletes: int
    scored_athletes: int
    insufficient_athletes: int
    minimum_reference_population: int
    game_exclusion_counts: tuple[tuple[str, int], ...]
    percentile_population: str
    tie_breaking: str
    rounding: str


@dataclass(frozen=True, slots=True)
class BreakoutSnapshot:
    metadata: BreakoutSnapshotMetadata
    population_priors: PopulationPriors
    players: tuple[PlayerBreakoutResult, ...]


class BreakoutDataIntegrityError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True, slots=True)
class _ChronologyEntry:
    game: GameInput
    row: PlayerGameInput
    appearance: Appearance | None
    invalid_reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _RawPlayerScore:
    feature: PlayerBreakoutFeature
    raw_metrics: tuple[tuple[MetricDefinition, Decimal, Decimal, Decimal, Decimal], ...]
    delta_minutes_per_game: Decimal


@dataclass(frozen=True, slots=True)
class _CohortScore:
    raw: _RawPlayerScore
    metrics: tuple[MetricEvidence, ...]
    improvement: Decimal
    current_quality: Decimal
    raw_opportunity: Decimal
    opportunity_gate: Decimal
    opportunity: Decimal
    latent_evidence: Decimal


@contextmanager
def _math_context():
    with localcontext() as active:
        active.prec = DECIMAL_PRECISION
        active.rounding = ROUND_HALF_EVEN
        yield


def _direction(metric: MetricDefinition) -> Decimal:
    return Decimal("-1") if metric.direction == "lower" else Decimal("1")


def _as_decimal(value: Decimal | int | float | None) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (Decimal, int, float)):
        return None
    try:
        converted = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return converted if converted.is_finite() else None


def _utc(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise BreakoutDataIntegrityError("naive_datetime", f"{field} must be timezone-aware")
    return value.astimezone(timezone.utc)


def rate_per_40(total: int | Decimal, minutes: Decimal) -> Decimal:
    with _math_context():
        if minutes <= 0:
            raise ValueError("minutes must be positive")
        return Decimal(total) * Decimal("40") / minutes


def aggregate_true_shooting(
    points: int | Decimal,
    field_goal_attempts: int | Decimal,
    free_throw_attempts: int | Decimal,
    prior: Decimal,
) -> tuple[Decimal, Decimal, bool]:
    with _math_context():
        opportunity = Decimal(field_goal_attempts) + Decimal("0.44") * Decimal(
            free_throw_attempts
        )
        if opportunity < 0:
            raise ValueError("shot opportunity cannot be negative")
        if opportunity == 0:
            return prior, opportunity, True
        return Decimal(points) / (Decimal("2") * opportunity), opportunity, False


def minute_reliability(
    minutes: Decimal, config: BreakoutConfig = DEFAULT_CONFIG
) -> Decimal:
    with _math_context():
        if minutes < 0:
            raise ValueError("minutes cannot be negative")
        denominator = minutes + config.minute_stabilization
        return minutes / denominator if denominator > 0 else Decimal("0")


def shot_reliability(
    opportunity: Decimal, config: BreakoutConfig = DEFAULT_CONFIG
) -> Decimal:
    with _math_context():
        if opportunity < 0:
            raise ValueError("shot opportunity cannot be negative")
        denominator = opportunity + config.shooting_stabilization
        return opportunity / denominator if denominator > 0 else Decimal("0")


def harmonic_reliability(first: Decimal, second: Decimal) -> Decimal:
    with _math_context():
        if first < 0 or second < 0:
            raise ValueError("reliability cannot be negative")
        denominator = first + second
        if denominator == 0:
            return Decimal("0")
        return Decimal("2") * first * second / denominator


def empirical_midrank(value: Decimal, reference: Sequence[Decimal]) -> Decimal:
    with _math_context():
        if not reference:
            raise ValueError("midrank reference population cannot be empty")
        return _empirical_midrank_sorted(value, tuple(sorted(reference)))


def _empirical_midrank_sorted(
    value: Decimal, ordered_reference: Sequence[Decimal]
) -> Decimal:
    """Return a midrank from an already sorted, non-empty reference vector."""

    with _math_context():
        lower = bisect_left(ordered_reference, value)
        upper = bisect_right(ordered_reference, value)
        return (Decimal(lower) + Decimal("0.5") * Decimal(upper - lower)) / Decimal(
            len(ordered_reference)
        )


def opportunity_value(
    improvement: Decimal, raw_opportunity: Decimal, config: BreakoutConfig = DEFAULT_CONFIG
) -> tuple[Decimal, Decimal]:
    with _math_context():
        gate = (improvement - Decimal("50")) / config.opportunity_full_strength
        gate = min(Decimal("1"), max(Decimal("0"), gate))
        return gate, Decimal("50") + gate * (raw_opportunity - Decimal("50"))


def latent_breakout_evidence(
    improvement: Decimal,
    quality: Decimal,
    opportunity: Decimal,
    config: BreakoutConfig = DEFAULT_CONFIG,
) -> Decimal:
    with _math_context():
        return (
            config.improvement_weight * improvement
            + config.quality_weight * quality
            + config.opportunity_weight * opportunity
        )


def classify_confidence(
    recent: WindowAggregate,
    baseline: WindowAggregate,
    config: BreakoutConfig = DEFAULT_CONFIG,
) -> ConfidenceResult:
    with _math_context():
        minute_pair = harmonic_reliability(
            minute_reliability(recent.minutes, config),
            minute_reliability(baseline.minutes, config),
        )
        shot_pair = harmonic_reliability(
            shot_reliability(recent.shot_opportunities, config),
            shot_reliability(baseline.shot_opportunities, config),
        )
        value = Decimal("0.85") * minute_pair + Decimal("0.15") * shot_pair
        if value < config.medium_confidence:
            level: ConfidenceLevel = "low"
        elif value < config.high_confidence:
            level = "medium"
        else:
            level = "high"
        if baseline.games < config.standard_baseline_games:
            level = "low"
        standard = (
            baseline.games >= config.standard_baseline_games
            and baseline.minutes >= config.standard_baseline_minutes
        )
        return ConfidenceResult(value=value, level=level, provisional=not standard)


def aggregate_window(
    appearances: Sequence[Appearance], true_shooting_prior: Decimal
) -> WindowAggregate:
    with _math_context():
        ordered = tuple(
            sorted(
                appearances,
                key=lambda item: (_utc(item.game.start_time, "game.start_time"), item.game.game_id),
            )
        )
        minutes = sum((item.minutes for item in ordered), Decimal("0"))

        def total(field: str) -> int:
            return sum(int(getattr(item.player, field)) for item in ordered)

        points = total("points")
        rebounds = total("rebounds")
        assists = total("assists")
        steals = total("steals")
        blocks = total("blocks")
        turnovers = total("turnovers")
        field_goals_made = total("field_goals_made")
        field_goals_attempted = total("field_goals_attempted")
        three_point_made = total("three_point_made")
        three_point_attempted = total("three_point_attempted")
        free_throws_made = total("free_throws_made")
        free_throws_attempted = total("free_throws_attempted")
        true_shooting, shot_opportunities, used_prior = aggregate_true_shooting(
            points,
            field_goals_attempted,
            free_throws_attempted,
            true_shooting_prior,
        )

        def rate(value: int) -> Decimal | None:
            return rate_per_40(value, minutes) if minutes > 0 else None

        return WindowAggregate(
            game_ids=tuple(item.game.game_id for item in ordered),
            team_ids=tuple(sorted({item.player.team_id for item in ordered})),
            games=len(ordered),
            minutes=minutes,
            first_game_at=ordered[0].game.start_time if ordered else None,
            last_game_at=ordered[-1].game.start_time if ordered else None,
            points=points,
            rebounds=rebounds,
            assists=assists,
            steals=steals,
            blocks=blocks,
            turnovers=turnovers,
            field_goals_made=field_goals_made,
            field_goals_attempted=field_goals_attempted,
            three_point_made=three_point_made,
            three_point_attempted=three_point_attempted,
            free_throws_made=free_throws_made,
            free_throws_attempted=free_throws_attempted,
            shot_opportunities=shot_opportunities,
            points_per_40=rate(points),
            assists_per_40=rate(assists),
            rebounds_per_40=rate(rebounds),
            steals_per_40=rate(steals),
            blocks_per_40=rate(blocks),
            turnovers_per_40=rate(turnovers),
            true_shooting=true_shooting,
            true_shooting_used_prior=used_prior,
        )


def calculate_population_priors(
    appearances: Sequence[Appearance],
) -> PopulationPriors:
    with _math_context():
        if not appearances:
            raise BreakoutDataIntegrityError(
                "empty_prior_population",
                "at least one valid positive-minute Division-I appearance is required",
            )
        minutes = sum((item.minutes for item in appearances), Decimal("0"))
        if minutes <= 0:
            raise BreakoutDataIntegrityError(
                "empty_prior_exposure", "population minutes must be positive"
            )

        def total(field: str) -> int:
            return sum(int(getattr(item.player, field)) for item in appearances)

        points = total("points")
        field_goal_attempts = total("field_goals_attempted")
        free_throw_attempts = total("free_throws_attempted")
        shot_opportunities = Decimal(field_goal_attempts) + Decimal("0.44") * Decimal(
            free_throw_attempts
        )
        if shot_opportunities <= 0:
            raise BreakoutDataIntegrityError(
                "undefined_true_shooting_prior",
                "the as-of population has no shooting opportunity",
            )
        return PopulationPriors(
            points_per_40=rate_per_40(points, minutes),
            assists_per_40=rate_per_40(total("assists"), minutes),
            rebounds_per_40=rate_per_40(total("rebounds"), minutes),
            steals_per_40=rate_per_40(total("steals"), minutes),
            blocks_per_40=rate_per_40(total("blocks"), minutes),
            turnovers_per_40=rate_per_40(total("turnovers"), minutes),
            true_shooting=Decimal(points) / (Decimal("2") * shot_opportunities),
            source_rows=len(appearances),
            source_minutes=minutes,
            shot_opportunities=shot_opportunities,
        )


def _validate_config(config: BreakoutConfig) -> None:
    integer_fields = (
        config.recent_games,
        config.baseline_min_games,
        config.baseline_max_games,
        config.standard_baseline_games,
        config.minimum_reference_population,
    )
    if any(type(value) is not int for value in integer_fields):
        raise ValueError("configuration game and population counts must be integers")
    if config.recent_games != 5:
        raise ValueError("Athena Breakout v0.1.0 requires exactly five recent games")
    if config.baseline_min_games < 1 or config.baseline_max_games < config.baseline_min_games:
        raise ValueError("invalid baseline game bounds")
    if not (
        config.baseline_min_games
        <= config.standard_baseline_games
        <= config.baseline_max_games
    ):
        raise ValueError("standard baseline games must fall within baseline bounds")
    if config.minimum_reference_population < 1:
        raise ValueError("minimum reference population must be positive")
    if (
        not isinstance(config.recent_lookback, timedelta)
        or config.recent_lookback <= timedelta(0)
        or not isinstance(config.newest_game_max_age, timedelta)
        or config.newest_game_max_age < timedelta(0)
        or config.newest_game_max_age > config.recent_lookback
    ):
        raise ValueError("invalid freshness durations")
    decimal_fields = {
        "recent_min_minutes": config.recent_min_minutes,
        "baseline_min_minutes": config.baseline_min_minutes,
        "standard_baseline_minutes": config.standard_baseline_minutes,
        "minute_stabilization": config.minute_stabilization,
        "shooting_stabilization": config.shooting_stabilization,
        "improvement_weight": config.improvement_weight,
        "quality_weight": config.quality_weight,
        "opportunity_weight": config.opportunity_weight,
        "opportunity_full_strength": config.opportunity_full_strength,
        "medium_confidence": config.medium_confidence,
        "high_confidence": config.high_confidence,
        "display_quantum": config.display_quantum,
    }
    if any(
        not isinstance(value, Decimal) or not value.is_finite()
        for value in decimal_fields.values()
    ):
        raise ValueError("configuration decimals must be finite Decimal values")
    if (
        config.recent_min_minutes <= 0
        or config.baseline_min_minutes <= 0
        or config.standard_baseline_minutes <= 0
        or config.standard_baseline_minutes < config.baseline_min_minutes
    ):
        raise ValueError("invalid minute floors")
    if config.minute_stabilization <= 0 or config.shooting_stabilization <= 0:
        raise ValueError("stabilization constants must be positive")
    if config.opportunity_full_strength <= 0:
        raise ValueError("opportunity full-strength divisor must be positive")
    if config.display_quantum <= 0:
        raise ValueError("display quantum must be positive")
    if not (
        Decimal("0")
        <= config.medium_confidence
        < config.high_confidence
        <= Decimal("1")
    ):
        raise ValueError("invalid confidence bands")
    if any(
        weight < 0
        for weight in (
            config.improvement_weight,
            config.quality_weight,
            config.opportunity_weight,
        )
    ):
        raise ValueError("latent component weights cannot be negative")
    if (
        config.improvement_weight + config.quality_weight + config.opportunity_weight
        != Decimal("1")
    ):
        raise ValueError("latent component weights must sum to one")
    if sum((metric.weight for metric in METRICS), Decimal("0")) != Decimal("1"):
        raise ValueError("metric weights must sum to one")


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise BreakoutDataIntegrityError("invalid_identifier", f"{field} must be positive")
    return value


def _validate_structure(
    season: int,
    games: Sequence[GameInput],
    player_rows: Sequence[PlayerGameInput],
    cutoff: datetime,
) -> tuple[tuple[GameInput, ...], tuple[PlayerGameInput, ...]]:
    normalized_games: list[GameInput] = []
    games_by_id: dict[int, GameInput] = {}
    provider_game_ids: set[str] = set()
    future_game_ids: set[object] = set()
    for game in games:
        if game.season != season:
            raise BreakoutDataIntegrityError(
                "mixed_seasons", "game inputs must match the requested season"
            )
        normalized_start = _utc(game.start_time, "game.start_time")
        if normalized_start > cutoff:
            if type(game.game_id) is int and game.game_id in games_by_id:
                raise BreakoutDataIntegrityError(
                    "duplicate_game",
                    f"game_id {game.game_id} appears both on and after the cutoff",
                )
            future_game_ids.add(game.game_id)
            continue
        _positive_int(game.game_id, "game_id")
        _positive_int(game.home_team_id, "home_team_id")
        _positive_int(game.away_team_id, "away_team_id")
        if game.home_team_id == game.away_team_id:
            raise BreakoutDataIntegrityError(
                "invalid_participants", f"game {game.game_id} has one team on both sides"
            )
        if game.game_id in games_by_id or game.game_id in future_game_ids:
            raise BreakoutDataIntegrityError(
                "duplicate_game", f"game_id {game.game_id} appears more than once"
            )
        if not isinstance(game.provider_game_id, str) or not game.provider_game_id.strip():
            raise BreakoutDataIntegrityError(
                "missing_provider_game_id", f"game {game.game_id} lacks provider provenance"
            )
        provider_game_id = game.provider_game_id.strip()
        if provider_game_id in provider_game_ids:
            raise BreakoutDataIntegrityError(
                "duplicate_provider_game",
                f"provider_game_id {provider_game_id} appears more than once",
            )
        provider_game_ids.add(provider_game_id)
        if not isinstance(game.status, str) or not game.status.strip():
            raise BreakoutDataIntegrityError(
                "missing_game_status", f"game {game.game_id} has no status"
            )
        for field in (
            "home_team_division_i",
            "away_team_division_i",
            "home_box_complete",
            "away_box_complete",
            "home_positive_minutes",
            "away_positive_minutes",
            "quarantined",
            "provenance_verified",
        ):
            if type(getattr(game, field)) is not bool:
                raise BreakoutDataIntegrityError(
                    "invalid_game_metadata", f"game {game.game_id} {field} must be boolean"
                )
        normalized = replace(game, start_time=normalized_start)
        normalized_games.append(normalized)
        games_by_id[game.game_id] = normalized

    targets: set[tuple[int, int, int]] = set()
    athlete_game_teams: dict[tuple[int, int], set[int]] = defaultdict(set)
    normalized_rows: list[PlayerGameInput] = []
    for row in player_rows:
        if row.season != season:
            raise BreakoutDataIntegrityError(
                "mixed_seasons", "player-game inputs must match the requested season"
            )
        if row.game_id not in games_by_id and row.game_id in future_game_ids:
            continue
        _positive_int(row.game_id, "player.game_id")
        _positive_int(row.athlete_id, "athlete_id")
        _positive_int(row.team_id, "player.team_id")
        game = games_by_id.get(row.game_id)
        if game is None:
            raise BreakoutDataIntegrityError(
                "missing_game", f"player target references absent game {row.game_id}"
            )
        if row.team_id not in {game.home_team_id, game.away_team_id}:
            raise BreakoutDataIntegrityError(
                "non_participant_team",
                f"athlete {row.athlete_id} team {row.team_id} is not in game {row.game_id}",
            )
        target = (row.game_id, row.team_id, row.athlete_id)
        if target in targets:
            raise BreakoutDataIntegrityError(
                "duplicate_player_target", f"duplicate player target {target}"
            )
        targets.add(target)
        athlete_game_teams[(row.game_id, row.athlete_id)].add(row.team_id)
        if type(row.player_record_valid) is not bool or type(row.identity_verified) is not bool:
            raise BreakoutDataIntegrityError(
                "invalid_player_metadata",
                f"athlete {row.athlete_id} validity flags must be boolean",
            )
        normalized_rows.append(row)

    collisions = sorted(
        key for key, team_ids in athlete_game_teams.items() if len(team_ids) > 1
    )
    if collisions:
        game_id, athlete_id = collisions[0]
        raise BreakoutDataIntegrityError(
            "cross_team_canonical_collision",
            f"athlete {athlete_id} appears for opposing teams in game {game_id}",
        )
    return tuple(normalized_games), tuple(normalized_rows)


def _game_exclusions(game: GameInput) -> tuple[str, ...]:
    reasons: list[str] = []
    if game.status.strip().lower() != "final":
        reasons.append("non_final_game")
    if not game.home_team_division_i or not game.away_team_division_i:
        reasons.append("non_division_i_game")
    if game.quarantined:
        reasons.append("quarantined_game")
    if not (
        game.home_box_complete
        and game.away_box_complete
        and game.home_positive_minutes
        and game.away_positive_minutes
    ):
        reasons.append("coverage_excluded_game")
    if not game.provenance_verified:
        reasons.append("unverified_provenance")
    return tuple(reasons)


_REQUIRED_COUNT_FIELDS = (
    "points",
    "rebounds",
    "assists",
    "steals",
    "blocks",
    "turnovers",
    "field_goals_made",
    "field_goals_attempted",
    "three_point_made",
    "three_point_attempted",
    "free_throws_made",
    "free_throws_attempted",
)


def validate_player_row(
    row: PlayerGameInput,
) -> tuple[Decimal | None, tuple[str, ...]]:
    """Return normalized minutes and deterministic row-level rejection reasons."""

    reasons: list[str] = []
    if not row.player_record_valid:
        reasons.append("invalid_player_record")
    if not row.identity_verified:
        reasons.append("uncertain_identity")
    minutes = _as_decimal(row.minutes)
    if row.minutes is None:
        reasons.append("missing_minutes")
    elif minutes is None:
        reasons.append("non_finite_minutes")
    elif minutes < 0:
        reasons.append("negative_minutes")
    if minutes is None or minutes <= 0:
        return minutes, tuple(dict.fromkeys(reasons))

    for field in _REQUIRED_COUNT_FIELDS:
        value = getattr(row, field)
        if value is None:
            reasons.append(f"missing_{field}")
        elif type(value) is not int:
            reasons.append(f"non_integral_{field}")
        elif value < 0:
            reasons.append(f"negative_{field}")
    for field in ("offensive_rebounds", "defensive_rebounds"):
        value = getattr(row, field)
        if value is not None and (type(value) is not int or value < 0):
            reasons.append(f"invalid_{field}")

    if not any(
        reason.startswith(("missing_", "non_integral_", "negative_", "invalid_"))
        for reason in reasons
    ):
        if row.field_goals_made > row.field_goals_attempted:
            reasons.append("field_goals_made_exceed_attempts")
        if row.three_point_made > row.three_point_attempted:
            reasons.append("three_point_made_exceed_attempts")
        if row.free_throws_made > row.free_throws_attempted:
            reasons.append("free_throws_made_exceed_attempts")
        if row.three_point_made > row.field_goals_made:
            reasons.append("three_point_made_exceed_field_goals_made")
        if row.three_point_attempted > row.field_goals_attempted:
            reasons.append("three_point_attempted_exceed_field_goal_attempts")
        if (
            row.field_goals_made - row.three_point_made
            > row.field_goals_attempted - row.three_point_attempted
        ):
            reasons.append("two_point_made_exceed_attempts")
        if row.offensive_rebounds is not None and row.offensive_rebounds > row.rebounds:
            reasons.append("offensive_rebounds_exceed_total")
        if row.defensive_rebounds is not None and row.defensive_rebounds > row.rebounds:
            reasons.append("defensive_rebounds_exceed_total")
    return minutes, tuple(dict.fromkeys(reasons))


_WARNING_ORDER = (
    "LIMITED_CONFIDENCE",
    "SHORT_BASELINE",
    "NON_DIVISION_I_GAMES_EXCLUDED",
    "COVERAGE_GAMES_EXCLUDED",
    "PARTIAL_PLAYER_COVERAGE",
    "ZERO_MINUTE_ROWS_IGNORED",
    "NON_FINAL_GAMES_EXCLUDED",
    "UNVERIFIED_PROVENANCE_EXCLUDED",
    "OUTLIER_SENSITIVE",
    "INEFFICIENT_SCORING_VOLUME",
    "TEAM_CHANGED_DURING_SAMPLE",
    "REFERENCE_POPULATION_SMALL",
)


def _warnings_from_counts(counts: Counter[str]) -> list[str]:
    warnings: set[str] = set()
    if counts["non_division_i_game"]:
        warnings.add("NON_DIVISION_I_GAMES_EXCLUDED")
    if counts["coverage_excluded_game"] or counts["quarantined_game"]:
        warnings.add("COVERAGE_GAMES_EXCLUDED")
    if counts["invalid_player_target"]:
        warnings.add("PARTIAL_PLAYER_COVERAGE")
    if counts["zero_minute_row"]:
        warnings.add("ZERO_MINUTE_ROWS_IGNORED")
    if counts["non_final_game"]:
        warnings.add("NON_FINAL_GAMES_EXCLUDED")
    if counts["unverified_provenance"]:
        warnings.add("UNVERIFIED_PROVENANCE_EXCLUDED")
    return [warning for warning in _WARNING_ORDER if warning in warnings]


def _decimal_text(value: Decimal | int | float | None) -> str | None:
    converted = _as_decimal(value)
    if converted is None:
        return None
    if converted == 0:
        return "0"
    return format(converted.normalize(), "f")


def _fingerprint(
    season: int,
    evaluation_time: datetime,
    games: Sequence[GameInput],
    player_rows: Sequence[PlayerGameInput],
    config: BreakoutConfig,
) -> str:
    game_payload = [
        {
            "season": game.season,
            "game_id": game.game_id,
            "provider_game_id": game.provider_game_id,
            "start_time": game.start_time.isoformat(),
            "status": game.status,
            "home_team_id": game.home_team_id,
            "away_team_id": game.away_team_id,
            "home_team_division_i": game.home_team_division_i,
            "away_team_division_i": game.away_team_division_i,
            "home_box_complete": game.home_box_complete,
            "away_box_complete": game.away_box_complete,
            "home_positive_minutes": game.home_positive_minutes,
            "away_positive_minutes": game.away_positive_minutes,
            "quarantined": game.quarantined,
            "provenance_verified": game.provenance_verified,
        }
        for game in sorted(games, key=lambda item: item.game_id)
    ]
    row_payload = []
    for row in sorted(
        player_rows, key=lambda item: (item.game_id, item.team_id, item.athlete_id)
    ):
        item = {
            "season": row.season,
            "game_id": row.game_id,
            "athlete_id": row.athlete_id,
            "team_id": row.team_id,
            "minutes": _decimal_text(row.minutes),
            "player_record_valid": row.player_record_valid,
            "identity_verified": row.identity_verified,
        }
        for field in (*_REQUIRED_COUNT_FIELDS, "offensive_rebounds", "defensive_rebounds"):
            item[field] = getattr(row, field)
        row_payload.append(item)
    config_payload = {
        field: (
            _decimal_text(value)
            if isinstance(value, Decimal)
            else value.total_seconds()
            if isinstance(value, timedelta)
            else value
        )
        for field, value in (
            (name, getattr(config, name)) for name in config.__dataclass_fields__
        )
    }
    payload = {
        "methodology": METHODOLOGY_VERSION,
        "season": season,
        "evaluation_time": evaluation_time.isoformat(),
        "config": config_payload,
        "games": game_payload,
        "player_rows": row_payload,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def game_exclusion_reasons(game: GameInput) -> tuple[str, ...]:
    """Return deterministic reasons a prepared game is not scoreable."""

    return _game_exclusions(game)


def select_player_windows(
    appearances: Sequence[Appearance], config: BreakoutConfig = DEFAULT_CONFIG
) -> tuple[tuple[Appearance, ...], tuple[Appearance, ...]]:
    """Select non-overlapping recent and immediately preceding baseline windows."""

    ordered = tuple(
        sorted(
            appearances,
            key=lambda item: (_utc(item.game.start_time, "game.start_time"), item.game.game_id),
        )
    )
    recent = ordered[-config.recent_games :]
    before_recent = ordered[: -config.recent_games] if len(ordered) >= config.recent_games else ()
    baseline = before_recent[-config.baseline_max_games :]
    return tuple(recent), tuple(baseline)


def _feature_for_athlete(
    athlete_id: int,
    entries: Sequence[_ChronologyEntry],
    exclusion_counts: Counter[str],
    priors: PopulationPriors,
    evaluation_time: datetime,
    config: BreakoutConfig,
) -> PlayerBreakoutFeature:
    ordered = tuple(
        sorted(entries, key=lambda item: (item.game.start_time, item.game.game_id))
    )
    recent_entries = ordered[-config.recent_games :]
    before_recent = (
        ordered[: -config.recent_games]
        if len(ordered) >= config.recent_games
        else ()
    )
    baseline_entries = before_recent[-config.baseline_max_games :]
    selected_invalid = tuple(
        reason
        for entry in (*recent_entries, *baseline_entries)
        for reason in entry.invalid_reasons
    )
    recent_appearances = tuple(
        entry.appearance for entry in recent_entries if entry.appearance is not None
    )
    baseline_appearances = tuple(
        entry.appearance for entry in baseline_entries if entry.appearance is not None
    )
    warnings = _warnings_from_counts(exclusion_counts)

    if selected_invalid:
        reasons = ("invalid_player_record_in_scoring_window", *dict.fromkeys(selected_invalid))
        return PlayerBreakoutFeature(
            athlete_id=athlete_id,
            eligibility_status="EXCLUDED_DATA_QUALITY",
            eligibility_reasons=tuple(reasons),
            warnings=tuple(warnings),
            exclusion_counts=tuple(sorted(exclusion_counts.items())),
            recent_appearances=recent_appearances,
            baseline_appearances=baseline_appearances,
            recent=None,
            baseline=None,
            provisional=False,
            standard_sample=False,
            priority_eligible=False,
            confidence=None,
        )

    recent = aggregate_window(recent_appearances, priors.true_shooting)
    baseline = aggregate_window(baseline_appearances, priors.true_shooting)
    recent_reasons: list[str] = []
    if recent.games < config.recent_games:
        recent_reasons.append("fewer_than_five_recent_appearances")
    if recent.games == config.recent_games:
        if (
            recent.first_game_at is not None
            and evaluation_time - recent.first_game_at > config.recent_lookback
        ):
            recent_reasons.append("recent_window_outside_28_days")
        if (
            recent.last_game_at is not None
            and evaluation_time - recent.last_game_at > config.newest_game_max_age
        ):
            recent_reasons.append("recent_window_stale")
    if recent.minutes < config.recent_min_minutes:
        recent_reasons.append("below_recent_minimum_minutes")

    baseline_reasons: list[str] = []
    if baseline.games < config.baseline_min_games:
        baseline_reasons.append("fewer_than_three_baseline_appearances")
    if baseline.minutes < config.baseline_min_minutes:
        baseline_reasons.append("below_baseline_minimum_minutes")

    if recent_reasons:
        status: EligibilityStatus = "INSUFFICIENT_RECENT"
        reasons = tuple(recent_reasons)
    elif baseline_reasons:
        status = "INSUFFICIENT_BASELINE"
        reasons = tuple(baseline_reasons)
    else:
        status = "ELIGIBLE"
        reasons = ()

    standard = status == "ELIGIBLE" and (
        baseline.games >= config.standard_baseline_games
        and baseline.minutes >= config.standard_baseline_minutes
    )
    confidence = classify_confidence(recent, baseline, config) if status == "ELIGIBLE" else None
    if confidence is not None and confidence.level == "low":
        warnings.append("LIMITED_CONFIDENCE")
    if status == "ELIGIBLE" and baseline.games < config.standard_baseline_games:
        warnings.append("SHORT_BASELINE")
    selected_team_ids = set(recent.team_ids) | set(baseline.team_ids)
    if len(selected_team_ids) > 1:
        warnings.append("TEAM_CHANGED_DURING_SAMPLE")
    warning_set = set(warnings)
    ordered_warnings = tuple(
        warning for warning in _WARNING_ORDER if warning in warning_set
    )
    return PlayerBreakoutFeature(
        athlete_id=athlete_id,
        eligibility_status=status,
        eligibility_reasons=reasons,
        warnings=ordered_warnings,
        exclusion_counts=tuple(sorted(exclusion_counts.items())),
        recent_appearances=recent_appearances,
        baseline_appearances=baseline_appearances,
        recent=recent,
        baseline=baseline,
        provisional=status == "ELIGIBLE" and not standard,
        standard_sample=standard,
        priority_eligible=standard,
        confidence=confidence,
    )


def prepare_breakout_features(
    season: int,
    evaluation_time: datetime,
    games: Sequence[GameInput],
    player_rows: Sequence[PlayerGameInput],
    config: BreakoutConfig = DEFAULT_CONFIG,
) -> BreakoutFeatureSet:
    """Validate prepared rows, select windows, and extract non-cohort features."""

    with _math_context():
        _validate_config(config)
        _positive_int(season, "season")
        cutoff = _utc(evaluation_time, "evaluation_time")
        normalized_games, normalized_rows = _validate_structure(
            season, games, player_rows, cutoff
        )
        visible_games = normalized_games
        visible_rows = normalized_rows
        games_by_id = {game.game_id: game for game in visible_games}

        global_game_counts: Counter[str] = Counter()
        for game in visible_games:
            global_game_counts.update(_game_exclusions(game))

        entries_by_athlete: dict[int, list[_ChronologyEntry]] = defaultdict(list)
        counts_by_athlete: dict[int, Counter[str]] = defaultdict(Counter)
        all_athlete_ids = {row.athlete_id for row in visible_rows}
        prior_appearances: list[Appearance] = []
        for row in visible_rows:
            game = games_by_id[row.game_id]
            game_reasons = _game_exclusions(game)
            if game_reasons:
                counts_by_athlete[row.athlete_id].update(game_reasons)
                continue
            minutes, invalid_reasons = validate_player_row(row)
            if minutes == 0:
                counts_by_athlete[row.athlete_id]["zero_minute_row"] += 1
                if invalid_reasons:
                    counts_by_athlete[row.athlete_id]["invalid_player_target"] += 1
                continue
            if invalid_reasons or minutes is None or minutes < 0:
                counts_by_athlete[row.athlete_id]["invalid_player_target"] += 1
                counts_by_athlete[row.athlete_id].update(invalid_reasons)
                entries_by_athlete[row.athlete_id].append(
                    _ChronologyEntry(
                        game=game,
                        row=row,
                        appearance=None,
                        invalid_reasons=invalid_reasons or ("invalid_minutes",),
                    )
                )
                continue
            appearance = Appearance(game=game, player=row, minutes=minutes)
            entries_by_athlete[row.athlete_id].append(
                _ChronologyEntry(
                    game=game,
                    row=row,
                    appearance=appearance,
                    invalid_reasons=(),
                )
            )
            prior_appearances.append(appearance)

        priors = calculate_population_priors(prior_appearances)
        features = tuple(
            _feature_for_athlete(
                athlete_id,
                entries_by_athlete.get(athlete_id, ()),
                counts_by_athlete[athlete_id],
                priors,
                cutoff,
                config,
            )
            for athlete_id in sorted(all_athlete_ids)
        )
        fingerprint = _fingerprint(
            season, cutoff, visible_games, visible_rows, config
        )
        return BreakoutFeatureSet(
            methodology_version=METHODOLOGY_VERSION,
            season=season,
            evaluation_time=cutoff,
            input_fingerprint=fingerprint,
            config=config,
            population_priors=priors,
            source_games=len(visible_games),
            source_player_rows=len(visible_rows),
            qualifying_population_rows=len(prior_appearances),
            game_exclusion_counts=tuple(sorted(global_game_counts.items())),
            players=features,
        )


def _metric_reliabilities(
    metric: MetricDefinition,
    recent: WindowAggregate,
    baseline: WindowAggregate,
    config: BreakoutConfig,
) -> tuple[Decimal, Decimal]:
    if metric.reliability == "shots":
        return (
            shot_reliability(recent.shot_opportunities, config),
            shot_reliability(baseline.shot_opportunities, config),
        )
    return (
        minute_reliability(recent.minutes, config),
        minute_reliability(baseline.minutes, config),
    )


def _raw_player_score(
    feature: PlayerBreakoutFeature,
    priors: PopulationPriors,
    config: BreakoutConfig,
) -> _RawPlayerScore:
    if feature.recent is None or feature.baseline is None:
        raise ValueError("eligible feature requires recent and baseline windows")
    recent = feature.recent
    baseline = feature.baseline
    raw_metrics: list[
        tuple[MetricDefinition, Decimal, Decimal, Decimal, Decimal]
    ] = []
    for metric in METRICS:
        recent_value = recent.metric_value(metric)
        baseline_value = baseline.metric_value(metric)
        direction = _direction(metric)
        raw_directional_delta = direction * (recent_value - baseline_value)
        recent_reliability, baseline_reliability = _metric_reliabilities(
            metric, recent, baseline, config
        )
        paired = harmonic_reliability(recent_reliability, baseline_reliability)
        improvement_value = paired * raw_directional_delta
        prior = priors.metric_value(metric)
        stabilized_recent = prior + recent_reliability * (recent_value - prior)
        raw_metrics.append(
            (
                metric,
                raw_directional_delta,
                paired,
                improvement_value,
                stabilized_recent,
            )
        )
    delta_minutes_per_game = (
        recent.minutes / Decimal(config.recent_games)
        - baseline.minutes / Decimal(baseline.games)
    )
    return _RawPlayerScore(
        feature=feature,
        raw_metrics=tuple(raw_metrics),
        delta_minutes_per_game=delta_minutes_per_game,
    )


def _raw_references(
    raw_players: Sequence[_RawPlayerScore],
) -> tuple[dict[str, tuple[Decimal, ...]], dict[str, tuple[Decimal, ...]]]:
    improvements: dict[str, list[Decimal]] = {metric.code: [] for metric in METRICS}
    quality: dict[str, list[Decimal]] = {metric.code: [] for metric in METRICS}
    for raw_player in raw_players:
        for metric, _, _, improvement_value, stabilized_recent in raw_player.raw_metrics:
            improvements[metric.code].append(improvement_value)
            quality[metric.code].append(_direction(metric) * stabilized_recent)
    return (
        {code: tuple(sorted(values)) for code, values in improvements.items()},
        {code: tuple(sorted(values)) for code, values in quality.items()},
    )


def _score_raw_player(
    raw: _RawPlayerScore,
    improvement_references: dict[str, tuple[Decimal, ...]],
    quality_references: dict[str, tuple[Decimal, ...]],
    opportunity_reference: tuple[Decimal, ...],
    config: BreakoutConfig,
) -> _CohortScore:
    feature = raw.feature
    if feature.recent is None or feature.baseline is None:
        raise ValueError("eligible feature requires windows")
    evidence: list[MetricEvidence] = []
    improvement = Decimal("0")
    quality = Decimal("0")
    for metric, directional_delta, paired, improvement_value, stabilized in raw.raw_metrics:
        improvement_percentile = _empirical_midrank_sorted(
            improvement_value, improvement_references[metric.code]
        )
        quality_percentile = _empirical_midrank_sorted(
            _direction(metric) * stabilized, quality_references[metric.code]
        )
        improvement_contribution = (
            Decimal("100") * metric.weight * improvement_percentile
        )
        quality_contribution = Decimal("100") * metric.weight * quality_percentile
        improvement += improvement_contribution
        quality += quality_contribution
        evidence.append(
            MetricEvidence(
                code=metric.code,
                label=metric.label,
                direction=metric.direction,
                unit=metric.unit,
                weight=metric.weight,
                baseline_value=feature.baseline.metric_value(metric),
                recent_value=feature.recent.metric_value(metric),
                directional_delta=directional_delta,
                paired_reliability=paired,
                improvement_value=improvement_value,
                improvement_percentile=improvement_percentile,
                improvement_contribution=improvement_contribution,
                stabilized_recent=stabilized,
                quality_percentile=quality_percentile,
                quality_contribution=quality_contribution,
            )
        )
    raw_opportunity = Decimal("100") * _empirical_midrank_sorted(
        raw.delta_minutes_per_game, opportunity_reference
    )
    gate, opportunity = opportunity_value(improvement, raw_opportunity, config)
    latent = latent_breakout_evidence(improvement, quality, opportunity, config)
    return _CohortScore(
        raw=raw,
        metrics=tuple(evidence),
        improvement=improvement,
        current_quality=quality,
        raw_opportunity=raw_opportunity,
        opportunity_gate=gate,
        opportunity=opportunity,
        latent_evidence=latent,
    )


def calculate_leave_one_out(
    score: _CohortScore,
    priors: PopulationPriors,
    improvement_references: dict[str, tuple[Decimal, ...]],
    config: BreakoutConfig = DEFAULT_CONFIG,
) -> PersistenceResult:
    feature = score.raw.feature
    if feature.baseline is None or len(feature.recent_appearances) != config.recent_games:
        raise ValueError("leave-one-out requires five recent appearances and a baseline")
    values: list[LeaveOneOutValue] = []
    for omitted_index, omitted in enumerate(feature.recent_appearances):
        remaining = tuple(
            appearance
            for index, appearance in enumerate(feature.recent_appearances)
            if index != omitted_index
        )
        recent = aggregate_window(remaining, priors.true_shooting)
        improvement = Decimal("0")
        for metric in METRICS:
            recent_value = recent.metric_value(metric)
            baseline_value = feature.baseline.metric_value(metric)
            recent_reliability, baseline_reliability = _metric_reliabilities(
                metric, recent, feature.baseline, config
            )
            paired = harmonic_reliability(recent_reliability, baseline_reliability)
            directional_delta = _direction(metric) * (recent_value - baseline_value)
            adjusted_delta = paired * directional_delta
            percentile = _empirical_midrank_sorted(
                adjusted_delta, improvement_references[metric.code]
            )
            improvement += Decimal("100") * metric.weight * percentile
        values.append(
            LeaveOneOutValue(
                omitted_game_id=omitted.game.game_id,
                improvement=improvement,
            )
        )
    minimum = min(value.improvement for value in values)
    maximum_drop = max(Decimal("0"), score.improvement - minimum)
    positive_count = sum(value.improvement > Decimal("50") for value in values)
    return PersistenceResult(
        values=tuple(values),
        positive_count=positive_count,
        minimum_improvement=minimum,
        maximum_drop=maximum_drop,
        outlier_sensitive=positive_count < config.recent_games,
    )


def classify_tier(
    score: Decimal,
    improvement: Decimal,
    quality: Decimal,
    standard_sample: bool,
    confidence_level: ConfidenceLevel,
    persistence_values: Sequence[Decimal],
    efficiency_guard_failed: bool,
) -> BreakoutTier:
    positive = sum(value > Decimal("50") for value in persistence_values)
    if (
        score >= Decimal("90")
        and improvement >= Decimal("60")
        and quality >= Decimal("50")
        and standard_sample
        and confidence_level in {"medium", "high"}
        and positive == 5
        and not efficiency_guard_failed
    ):
        return "PRIORITY_REVIEW"
    if (
        score >= Decimal("75")
        and improvement >= Decimal("55")
        and quality >= Decimal("45")
        and positive >= 4
    ):
        return "WATCH"
    return "MONITOR"


_REASON_DETAILS = (
    (
        "scoring",
        "SCORING_RATE_INCREASED",
        "Recent scoring rate improved relative to baseline.",
    ),
    (
        "playmaking",
        "PLAYMAKING_INCREASED",
        "Recent assist rate improved relative to baseline.",
    ),
    (
        "rebounding",
        "REBOUNDING_INCREASED",
        "Recent rebounding rate improved relative to baseline.",
    ),
    (
        "disruption",
        "STEAL_RATE_INCREASED",
        "Recent steal rate improved relative to baseline.",
    ),
    (
        "rim_protection",
        "BLOCK_RATE_INCREASED",
        "Recent block rate improved relative to baseline.",
    ),
    (
        "ball_security",
        "TURNOVER_RATE_DECREASED",
        "Recent turnover rate improved relative to baseline.",
    ),
    (
        "scoring_efficiency",
        "SCORING_EFFICIENCY_INCREASED",
        "Recent scoring efficiency improved relative to baseline.",
    ),
)


def _reason_detail(metric_code: str) -> tuple[str, str]:
    for code, reason, message in _REASON_DETAILS:
        if code == metric_code:
            return reason, message
    raise KeyError(metric_code)


def _explanations(
    metrics: Sequence[MetricEvidence],
) -> tuple[str | None, tuple[BreakoutExplanation, ...]]:
    order = {metric.code: index for index, metric in enumerate(METRICS)}
    positive: list[tuple[Decimal, int, MetricEvidence]] = []
    for item in metrics:
        if item.directional_delta > 0 and item.improvement_contribution > 0:
            positive.append(
                (item.improvement_contribution, order[item.code], item)
            )
    positive.sort(key=lambda item: (-item[0], item[1]))
    explanations: list[BreakoutExplanation] = []
    for index, (contribution, _, item) in enumerate(positive[:3]):
        code, message = _reason_detail(item.code)
        explanations.append(
            BreakoutExplanation(
                code=code,
                importance="primary" if index == 0 else "supporting",
                metric=item.code,
                baseline=item.baseline_value,
                recent=item.recent_value,
                delta=item.directional_delta,
                unit=item.unit,
                contribution=contribution,
                message=message,
            )
        )
    primary = explanations[0].code if explanations else None
    return primary, tuple(explanations)


def _efficiency_guard(metrics: Sequence[MetricEvidence]) -> bool:
    order = {metric.code: index for index, metric in enumerate(METRICS)}
    positive: list[tuple[Decimal, int, MetricEvidence]] = []
    for item in metrics:
        if item.directional_delta > 0 and item.improvement_contribution > 0:
            positive.append(
                (item.improvement_contribution, order[item.code], item)
            )
    if not positive:
        return False
    positive.sort(key=lambda item: (-item[0], item[1]))
    if positive[0][2].code != "scoring":
        return False
    efficiency = next(item for item in metrics if item.code == "scoring_efficiency")
    return (
        efficiency.quality_percentile < Decimal("0.25")
        and efficiency.stabilized_recent < efficiency.baseline_value
    )


def _base_result(
    feature: PlayerBreakoutFeature, score_status: ScoreStatus
) -> PlayerBreakoutResult:
    return PlayerBreakoutResult(
        athlete_id=feature.athlete_id,
        eligibility_status=feature.eligibility_status,
        score_status=score_status,
        eligibility_reasons=feature.eligibility_reasons,
        warnings=feature.warnings,
        exclusion_counts=feature.exclusion_counts,
        provisional=feature.provisional,
        standard_sample=feature.standard_sample,
        priority_eligible=feature.priority_eligible,
        recent=feature.recent,
        baseline=feature.baseline,
        confidence=feature.confidence,
        metrics=(),
    )


def _metadata(
    features: BreakoutFeatureSet,
    status: SnapshotStatus,
    eligible_count: int,
    scored_count: int,
) -> BreakoutSnapshotMetadata:
    fingerprint = features.input_fingerprint
    return BreakoutSnapshotMetadata(
        methodology_version=METHODOLOGY_VERSION,
        season=features.season,
        evaluation_time=features.evaluation_time,
        snapshot_status=status,
        snapshot_id=(
            f"{METHODOLOGY_VERSION}:{features.season}:"
            f"{features.evaluation_time.isoformat()}:{fingerprint[:16]}"
        ),
        input_fingerprint=fingerprint,
        source_games=features.source_games,
        source_player_rows=features.source_player_rows,
        qualifying_population_rows=features.qualifying_population_rows,
        eligible_athletes=eligible_count,
        scored_athletes=scored_count,
        insufficient_athletes=len(features.players) - eligible_count,
        minimum_reference_population=features.config.minimum_reference_population,
        game_exclusion_counts=features.game_exclusion_counts,
        percentile_population=(
            "Players meeting the same-season recent and baseline sample rules at the "
            "inclusive UTC cutoff; provisional and standard samples share the cohort."
        ),
        tie_breaking=(
            "Unrounded latent evidence, Improvement, Current Quality, confidence, "
            "recent minutes, baseline minutes descending; canonical athlete ID ascending."
        ),
        rounding="Public score only: one decimal using ROUND_HALF_UP; gates and ranks use full precision.",
    )


def score_breakout_cohort(features: BreakoutFeatureSet) -> BreakoutSnapshot:
    """Apply cohort midranks, scoring, persistence, tiers, and deterministic ranking."""

    with _math_context():
        config = features.config
        eligible_features = tuple(
            feature
            for feature in features.players
            if feature.eligibility_status == "ELIGIBLE"
        )
        if len(eligible_features) < config.minimum_reference_population:
            results: list[PlayerBreakoutResult] = []
            for feature in features.players:
                if feature.eligibility_status == "ELIGIBLE":
                    warning_set = set(feature.warnings) | {"REFERENCE_POPULATION_SMALL"}
                    result = replace(
                        _base_result(feature, "INSUFFICIENT_POPULATION"),
                        warnings=tuple(
                            item for item in _WARNING_ORDER if item in warning_set
                        ),
                    )
                else:
                    result = _base_result(feature, "INSUFFICIENT_EVIDENCE")
                results.append(result)
            return BreakoutSnapshot(
                metadata=_metadata(
                    features,
                    "INSUFFICIENT_POPULATION",
                    len(eligible_features),
                    0,
                ),
                population_priors=features.population_priors,
                players=tuple(sorted(results, key=lambda item: item.athlete_id)),
            )

        raw_players = tuple(
            _raw_player_score(feature, features.population_priors, config)
            for feature in eligible_features
        )
        improvement_references, quality_references = _raw_references(raw_players)
        opportunity_reference = tuple(
            sorted(player.delta_minutes_per_game for player in raw_players)
        )
        cohort_scores = tuple(
            _score_raw_player(
                player,
                improvement_references,
                quality_references,
                opportunity_reference,
                config,
            )
            for player in raw_players
        )
        latent_reference = tuple(
            sorted(item.latent_evidence for item in cohort_scores)
        )
        scored_results: list[PlayerBreakoutResult] = []
        for item in cohort_scores:
            feature = item.raw.feature
            if feature.confidence is None:
                raise ValueError("eligible feature requires confidence")
            unrounded_score = Decimal("100") * _empirical_midrank_sorted(
                item.latent_evidence, latent_reference
            )
            display_score = unrounded_score.quantize(
                config.display_quantum, rounding=ROUND_HALF_UP
            )
            persistence = calculate_leave_one_out(
                item,
                features.population_priors,
                improvement_references,
                config,
            )
            guard_failed = _efficiency_guard(item.metrics)
            tier = classify_tier(
                unrounded_score,
                item.improvement,
                item.current_quality,
                feature.standard_sample,
                feature.confidence.level,
                tuple(value.improvement for value in persistence.values),
                guard_failed,
            )
            warning_set = set(feature.warnings)
            if persistence.outlier_sensitive:
                warning_set.add("OUTLIER_SENSITIVE")
            if guard_failed:
                warning_set.add("INEFFICIENT_SCORING_VOLUME")
            warnings = tuple(
                warning for warning in _WARNING_ORDER if warning in warning_set
            )
            primary_reason, explanations = _explanations(item.metrics)
            scored_results.append(
                PlayerBreakoutResult(
                    athlete_id=feature.athlete_id,
                    eligibility_status=feature.eligibility_status,
                    score_status="SCORED",
                    eligibility_reasons=feature.eligibility_reasons,
                    warnings=warnings,
                    exclusion_counts=feature.exclusion_counts,
                    provisional=feature.provisional,
                    standard_sample=feature.standard_sample,
                    priority_eligible=feature.priority_eligible,
                    recent=feature.recent,
                    baseline=feature.baseline,
                    confidence=feature.confidence,
                    metrics=item.metrics,
                    improvement=item.improvement,
                    current_quality=item.current_quality,
                    raw_opportunity=item.raw_opportunity,
                    opportunity_gate=item.opportunity_gate,
                    opportunity=item.opportunity,
                    latent_evidence=item.latent_evidence,
                    unrounded_score=unrounded_score,
                    score=display_score,
                    tier=tier,
                    persistence=persistence,
                    efficiency_guard_failed=guard_failed,
                    primary_reason=primary_reason,
                    explanations=explanations,
                )
            )

        def ranking_key(result: PlayerBreakoutResult):
            if (
                result.latent_evidence is None
                or result.improvement is None
                or result.current_quality is None
                or result.confidence is None
                or result.recent is None
                or result.baseline is None
            ):
                raise ValueError("scored result lacks ranking fields")
            return (
                -result.latent_evidence,
                -result.improvement,
                -result.current_quality,
                -result.confidence.value,
                -result.recent.minutes,
                -result.baseline.minutes,
                result.athlete_id,
            )

        ranked = [
            replace(result, rank=index)
            for index, result in enumerate(sorted(scored_results, key=ranking_key), start=1)
        ]
        insufficient = [
            _base_result(feature, "INSUFFICIENT_EVIDENCE")
            for feature in features.players
            if feature.eligibility_status != "ELIGIBLE"
        ]
        return BreakoutSnapshot(
            metadata=_metadata(
                features, "COMPLETE", len(eligible_features), len(ranked)
            ),
            population_priors=features.population_priors,
            players=tuple(ranked + sorted(insufficient, key=lambda item: item.athlete_id)),
        )


class NCAABreakoutCalculator:
    """Pure deterministic Athena Breakout v0.1.0 calculator."""

    def __init__(self, config: BreakoutConfig = DEFAULT_CONFIG) -> None:
        _validate_config(config)
        self._config = config

    @property
    def config(self) -> BreakoutConfig:
        return self._config

    def extract_features(
        self,
        season: int,
        evaluation_time: datetime,
        games: Sequence[GameInput],
        player_rows: Sequence[PlayerGameInput],
    ) -> BreakoutFeatureSet:
        return prepare_breakout_features(
            season, evaluation_time, games, player_rows, self._config
        )

    def score(self, features: BreakoutFeatureSet) -> BreakoutSnapshot:
        if features.config != self._config:
            raise ValueError("feature set was prepared with a different calculator config")
        return score_breakout_cohort(features)

    def calculate(
        self,
        season: int,
        evaluation_time: datetime,
        games: Sequence[GameInput],
        player_rows: Sequence[PlayerGameInput],
    ) -> BreakoutSnapshot:
        features = self.extract_features(season, evaluation_time, games, player_rows)
        return self.score(features)
