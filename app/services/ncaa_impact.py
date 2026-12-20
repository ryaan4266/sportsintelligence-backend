from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    NCAAAPPollRanking,
    NCAAAPPollSnapshot,
    NCAAAthlete,
    NCAAConference,
    NCAAPlayerSeasonStat,
    NCAASeason,
    NCAATeam,
    NCAATeamSeason,
)

METHODOLOGY_VERSION = "athena-impact-v0.1.0"
MINUTE_STABILIZATION = Decimal("200")
SHOOTING_STABILIZATION = Decimal("50")
HIDDEN_GEM_IMPACT_PERCENTILE = Decimal("0.90")
HIDDEN_GEM_CONFERENCE_PERCENTILE = Decimal("0.75")
AP_VISIBILITY_DISCLAIMER = (
    "AP program status is a team-level exposure proxy and does not establish "
    "whether an individual player has received scouting or media attention."
)

PositionGroup = Literal["Guard", "Forward", "Center", "Unknown"]


@dataclass(frozen=True)
class EligibilityProfile:
    season: int
    minimum_games: int
    minimum_minutes: Decimal
    provisional: bool


ELIGIBILITY_PROFILES = {
    2026: EligibilityProfile(2026, 10, Decimal("200"), False),
    2027: EligibilityProfile(2027, 3, Decimal("60"), True),
}


@dataclass(frozen=True)
class PlayerStatInput:
    season: int
    athlete_id: int
    display_name: str
    team_id: int
    team_name: str
    conference_id: int | None
    conference_name: str | None
    raw_position: str | None
    games: int | None
    minutes: Decimal | None
    points: int | None
    rebounds: int | None
    assists: int | None
    steals: int | None
    blocks: int | None
    turnovers: int | None
    field_goals_attempted: int | None
    free_throws_attempted: int | None
    observed_at: datetime | None = None


@dataclass(frozen=True)
class APPollInput:
    team_id: int
    ranking: int | None
    observed_at: datetime | None = None


@dataclass(frozen=True)
class ComponentResult:
    observed: Decimal | None
    baseline: Decimal
    stabilized: Decimal | None
    reliability: Decimal
    global_percentile: Decimal | None
    position_percentile: Decimal | None
    blended_percentile: Decimal | None
    effective_percentile: Decimal | None
    weight: Decimal
    contribution: Decimal | None
    direction: Literal["higher", "lower"] = "higher"


@dataclass(frozen=True)
class HiddenGemAssessment:
    qualifies: bool
    provisional: bool
    impact_percentile: Decimal | None
    conference_percentiles: tuple[tuple[int, Decimal], ...]
    minimum_conference_percentile: Decimal | None
    ap_program_status: Literal[
        "top_25_program", "ap_entry_without_top_25", "no_ap_entry"
    ]
    reasons: tuple[str, ...]
    disclaimer: str = AP_VISIBILITY_DISCLAIMER


@dataclass(frozen=True)
class PlayerImpactResult:
    athlete_id: int
    display_name: str
    season: int
    team_ids: tuple[int, ...]
    team_names: tuple[str, ...]
    conference_ids: tuple[int, ...]
    raw_positions: tuple[str, ...]
    position_group: PositionGroup
    position_handling: str
    games: int | None
    minutes: Decimal | None
    eligible: bool
    provisional: bool
    eligibility_reasons: tuple[str, ...]
    minute_reliability: Decimal
    shooting_reliability: Decimal
    components: dict[str, ComponentResult]
    impact_score: Decimal | None = None
    rank: int | None = None
    impact_percentile: Decimal | None = None
    hidden_gem: HiddenGemAssessment | None = None


@dataclass(frozen=True)
class ImpactSnapshotMetadata:
    methodology_version: str
    season: int
    data_cutoff: datetime | None
    input_fingerprint: str
    snapshot_id: str
    source_stat_rows: int
    aggregated_athletes: int
    eligible_athletes: int
    ineligible_athletes: int
    percentile_population: str
    tie_breaking: str


@dataclass(frozen=True)
class SeasonImpactSnapshot:
    metadata: ImpactSnapshotMetadata
    eligibility_profile: EligibilityProfile
    rate_baselines: dict[str, Decimal]
    true_shooting_prior: Decimal
    players: tuple[PlayerImpactResult, ...]


@dataclass(frozen=True)
class SeasonImpactData:
    """A scored snapshot and the immutable source inputs used to build it."""

    snapshot: SeasonImpactSnapshot
    stat_rows: tuple[PlayerStatInput, ...]
    ap_rows: tuple[APPollInput, ...]


@dataclass
class _Aggregate:
    athlete_id: int
    display_name: str
    rows: list[PlayerStatInput] = field(default_factory=list)
    team_ids: tuple[int, ...] = ()
    team_names: tuple[str, ...] = ()
    conference_ids: tuple[int, ...] = ()
    raw_positions: tuple[str, ...] = ()
    position_group: PositionGroup = "Unknown"
    position_handling: str = "missing_provider_position"
    games: int | None = None
    minutes: Decimal | None = None
    totals: dict[str, Decimal | None] = field(default_factory=dict)
    shot_possessions: Decimal | None = None
    observed_true_shooting: Decimal | None = None
    eligible: bool = False
    reasons: tuple[str, ...] = ()
    minute_reliability: Decimal = Decimal("0")
    shooting_reliability: Decimal = Decimal("0")
    components: dict[str, ComponentResult] = field(default_factory=dict)


RATE_COMPONENTS = {
    "scoring_rate": ("points", Decimal("0.30"), "higher"),
    "playmaking": ("assists", Decimal("0.15"), "higher"),
    "rebounding": ("rebounds", Decimal("0.15"), "higher"),
    "steals": ("steals", Decimal("0.10"), "higher"),
    "blocks": ("blocks", Decimal("0.10"), "higher"),
    "ball_security": ("turnovers", Decimal("0.05"), "lower"),
}
EFFICIENCY_WEIGHT = Decimal("0.15")


class NCAAImpactCalculator:
    """Pure, deterministic implementation of Athena Impact v0.1.0."""

    def calculate(
        self,
        season: int,
        stat_rows: list[PlayerStatInput],
        ap_rows: list[APPollInput] | None = None,
    ) -> SeasonImpactSnapshot:
        profile = ELIGIBILITY_PROFILES.get(season)
        if profile is None:
            raise ValueError(f"no Impact Score eligibility profile for season {season}")
        if any(row.season != season for row in stat_rows):
            raise ValueError("stat rows from multiple seasons cannot share a snapshot")
        if not stat_rows:
            raise ValueError(f"season {season} has no player statistics")

        aggregates = self._aggregate(stat_rows, profile)
        rate_baselines = self._rate_baselines(aggregates)
        ts_prior = self._true_shooting_prior(aggregates)
        self._prepare_components(aggregates, rate_baselines, ts_prior)
        self._apply_component_percentiles(aggregates)
        results = self._score_and_rank(aggregates, profile)
        results = self._classify_hidden_gems(results, ap_rows or [])

        fingerprint = _fingerprint(season, stat_rows, ap_rows or [])
        cutoff_values = [
            value
            for value in [
                *(row.observed_at for row in stat_rows),
                *((row.observed_at for row in (ap_rows or []))),
            ]
            if value is not None
        ]
        cutoff = max(cutoff_values) if cutoff_values else None
        eligible_count = sum(player.eligible for player in results)
        metadata = ImpactSnapshotMetadata(
            methodology_version=METHODOLOGY_VERSION,
            season=season,
            data_cutoff=cutoff,
            input_fingerprint=fingerprint,
            snapshot_id=f"{METHODOLOGY_VERSION}:{season}:{fingerprint[:16]}",
            source_stat_rows=len(stat_rows),
            aggregated_athletes=len(aggregates),
            eligible_athletes=eligible_count,
            ineligible_athletes=len(aggregates) - eligible_count,
            percentile_population=(
                "Eligible athlete-season aggregates in the same season; component "
                "percentiles exclude ineligible and unavailable-component records."
            ),
            tie_breaking=(
                "Impact Score descending, minutes descending, games descending, "
                "Athena athlete ID ascending."
            ),
        )
        return SeasonImpactSnapshot(
            metadata=metadata,
            eligibility_profile=profile,
            rate_baselines=rate_baselines,
            true_shooting_prior=ts_prior,
            players=tuple(results),
        )

    def _aggregate(
        self,
        rows: list[PlayerStatInput],
        profile: EligibilityProfile,
    ) -> list[_Aggregate]:
        grouped: dict[int, _Aggregate] = {}
        for row in sorted(rows, key=lambda item: (item.athlete_id, item.team_id)):
            aggregate = grouped.setdefault(
                row.athlete_id,
                _Aggregate(row.athlete_id, row.display_name),
            )
            aggregate.rows.append(row)

        result: list[_Aggregate] = []
        numeric_fields = (
            "points",
            "rebounds",
            "assists",
            "steals",
            "blocks",
            "turnovers",
            "field_goals_attempted",
            "free_throws_attempted",
        )
        for aggregate in grouped.values():
            aggregate.team_ids = tuple(sorted({row.team_id for row in aggregate.rows}))
            aggregate.team_names = tuple(
                sorted({row.team_name for row in aggregate.rows})
            )
            aggregate.conference_ids = tuple(
                sorted(
                    {
                        row.conference_id
                        for row in aggregate.rows
                        if row.conference_id is not None
                    }
                )
            )
            aggregate.raw_positions = tuple(
                sorted(
                    {
                        row.raw_position.strip()
                        for row in aggregate.rows
                        if row.raw_position and row.raw_position.strip()
                    }
                )
            )
            (
                aggregate.position_group,
                aggregate.position_handling,
            ) = map_position_group(aggregate.raw_positions)
            aggregate.games = _strict_sum_int(aggregate.rows, "games")
            aggregate.minutes = _strict_sum_decimal(aggregate.rows, "minutes")
            aggregate.totals = {
                field_name: _strict_sum_decimal(aggregate.rows, field_name)
                for field_name in numeric_fields
            }
            fga = aggregate.totals["field_goals_attempted"]
            fta = aggregate.totals["free_throws_attempted"]
            points = aggregate.totals["points"]
            if fga is not None and fta is not None:
                aggregate.shot_possessions = fga + Decimal("0.44") * fta
            if (
                points is not None
                and aggregate.shot_possessions is not None
                and aggregate.shot_possessions > 0
            ):
                aggregate.observed_true_shooting = points / (
                    Decimal("2") * aggregate.shot_possessions
                )
            aggregate.reasons = _eligibility_reasons(aggregate, profile)
            aggregate.eligible = not aggregate.reasons
            if aggregate.minutes is not None and aggregate.minutes > 0:
                aggregate.minute_reliability = aggregate.minutes / (
                    aggregate.minutes + MINUTE_STABILIZATION
                )
            if (
                aggregate.shot_possessions is not None
                and aggregate.shot_possessions > 0
            ):
                aggregate.shooting_reliability = aggregate.shot_possessions / (
                    aggregate.shot_possessions + SHOOTING_STABILIZATION
                )
            result.append(aggregate)
        return sorted(result, key=lambda item: item.athlete_id)

    def _rate_baselines(
        self, aggregates: list[_Aggregate]
    ) -> dict[str, Decimal]:
        baselines: dict[str, Decimal] = {}
        for component, (field_name, _weight, _direction) in RATE_COMPONENTS.items():
            valid = [
                aggregate
                for aggregate in aggregates
                if aggregate.minutes is not None
                and aggregate.minutes > 0
                and aggregate.totals[field_name] is not None
            ]
            total_minutes = sum(
                (aggregate.minutes for aggregate in valid), Decimal("0")
            )
            total_value = sum(
                (aggregate.totals[field_name] for aggregate in valid),
                Decimal("0"),
            )
            if total_minutes <= 0:
                raise ValueError(f"no valid minutes for {component} baseline")
            baselines[component] = Decimal("40") * total_value / total_minutes
        return baselines

    def _true_shooting_prior(self, aggregates: list[_Aggregate]) -> Decimal:
        valid = [
            aggregate
            for aggregate in aggregates
            if aggregate.totals["points"] is not None
            and aggregate.shot_possessions is not None
            and aggregate.shot_possessions > 0
        ]
        total_points = sum(
            (aggregate.totals["points"] for aggregate in valid), Decimal("0")
        )
        total_possessions = sum(
            (aggregate.shot_possessions for aggregate in valid), Decimal("0")
        )
        if total_possessions <= 0:
            raise ValueError("no valid shooting possessions for true-shooting prior")
        return total_points / (Decimal("2") * total_possessions)

    def _prepare_components(
        self,
        aggregates: list[_Aggregate],
        rate_baselines: dict[str, Decimal],
        ts_prior: Decimal,
    ) -> None:
        for aggregate in aggregates:
            for component, (field_name, weight, direction) in RATE_COMPONENTS.items():
                observed = None
                stabilized = None
                total = aggregate.totals[field_name]
                if (
                    total is not None
                    and aggregate.minutes is not None
                    and aggregate.minutes > 0
                ):
                    observed = Decimal("40") * total / aggregate.minutes
                    baseline = rate_baselines[component]
                    stabilized = baseline + aggregate.minute_reliability * (
                        observed - baseline
                    )
                aggregate.components[component] = ComponentResult(
                    observed=observed,
                    baseline=rate_baselines[component],
                    stabilized=stabilized,
                    reliability=aggregate.minute_reliability,
                    global_percentile=None,
                    position_percentile=None,
                    blended_percentile=None,
                    effective_percentile=None,
                    weight=weight,
                    contribution=None,
                    direction=direction,
                )

            shooting_inputs_available = (
                aggregate.totals["points"] is not None
                and aggregate.totals["field_goals_attempted"] is not None
                and aggregate.totals["free_throws_attempted"] is not None
            )
            stabilized_ts = None
            if shooting_inputs_available:
                observed_or_prior = (
                    aggregate.observed_true_shooting
                    if aggregate.observed_true_shooting is not None
                    else ts_prior
                )
                stabilized_ts = ts_prior + aggregate.shooting_reliability * (
                    observed_or_prior - ts_prior
                )
            aggregate.components["scoring_efficiency"] = ComponentResult(
                observed=aggregate.observed_true_shooting,
                baseline=ts_prior,
                stabilized=stabilized_ts,
                reliability=aggregate.shooting_reliability,
                global_percentile=None,
                position_percentile=None,
                blended_percentile=None,
                effective_percentile=None,
                weight=EFFICIENCY_WEIGHT,
                contribution=None,
            )

    def _apply_component_percentiles(self, aggregates: list[_Aggregate]) -> None:
        component_names = (*RATE_COMPONENTS.keys(), "scoring_efficiency")
        for component_name in component_names:
            eligible = [
                aggregate
                for aggregate in aggregates
                if aggregate.eligible
                and aggregate.components[component_name].stabilized is not None
            ]
            global_values = sorted(
                aggregate.components[component_name].stabilized
                for aggregate in eligible
                if aggregate.components[component_name].stabilized is not None
            )
            position_values: dict[PositionGroup, list[Decimal]] = {}
            for aggregate in eligible:
                if aggregate.position_group == "Unknown":
                    continue
                position_values.setdefault(aggregate.position_group, []).append(
                    aggregate.components[component_name].stabilized  # type: ignore[arg-type]
                )
            for values in position_values.values():
                values.sort()

            for aggregate in aggregates:
                component = aggregate.components[component_name]
                if not aggregate.eligible or component.stabilized is None:
                    continue
                global_percentile = _percentile(component.stabilized, global_values)
                position_percentile = None
                blended = global_percentile
                peer_values = position_values.get(aggregate.position_group, [])
                if aggregate.position_group != "Unknown" and len(peer_values) >= 2:
                    position_percentile = _percentile(
                        component.stabilized, peer_values
                    )
                    blended = (
                        Decimal("0.75") * global_percentile
                        + Decimal("0.25") * position_percentile
                    )
                effective_percentile = (
                    Decimal("1") - blended
                    if component.direction == "lower"
                    else blended
                )
                aggregate.components[component_name] = replace(
                    component,
                    global_percentile=global_percentile,
                    position_percentile=position_percentile,
                    blended_percentile=blended,
                    effective_percentile=effective_percentile,
                    contribution=component.weight * effective_percentile,
                )

    def _score_and_rank(
        self,
        aggregates: list[_Aggregate],
        profile: EligibilityProfile,
    ) -> list[PlayerImpactResult]:
        results: list[PlayerImpactResult] = []
        for aggregate in aggregates:
            contributions = [
                component.contribution for component in aggregate.components.values()
            ]
            score = None
            if aggregate.eligible and all(value is not None for value in contributions):
                score = Decimal("100") * sum(
                    (value for value in contributions if value is not None),
                    Decimal("0"),
                )
            results.append(
                PlayerImpactResult(
                    athlete_id=aggregate.athlete_id,
                    display_name=aggregate.display_name,
                    season=profile.season,
                    team_ids=aggregate.team_ids,
                    team_names=aggregate.team_names,
                    conference_ids=aggregate.conference_ids,
                    raw_positions=aggregate.raw_positions,
                    position_group=aggregate.position_group,
                    position_handling=aggregate.position_handling,
                    games=aggregate.games,
                    minutes=aggregate.minutes,
                    eligible=aggregate.eligible,
                    provisional=profile.provisional,
                    eligibility_reasons=aggregate.reasons,
                    minute_reliability=aggregate.minute_reliability,
                    shooting_reliability=aggregate.shooting_reliability,
                    components=dict(aggregate.components),
                    impact_score=score,
                )
            )

        eligible = sorted(
            (result for result in results if result.impact_score is not None),
            key=lambda result: (
                -result.impact_score,  # type: ignore[operator]
                -(result.minutes or Decimal("0")),
                -(result.games or 0),
                result.athlete_id,
            ),
        )
        scored_values = sorted(
            result.impact_score
            for result in eligible
            if result.impact_score is not None
        )
        ranked_by_id = {
            result.athlete_id: replace(
                result,
                rank=index,
                impact_percentile=_percentile(
                    result.impact_score, scored_values  # type: ignore[arg-type]
                ),
            )
            for index, result in enumerate(eligible, start=1)
        }
        unranked = sorted(
            (result for result in results if result.impact_score is None),
            key=lambda result: result.athlete_id,
        )
        return [ranked_by_id[result.athlete_id] for result in eligible] + unranked

    def _classify_hidden_gems(
        self,
        results: list[PlayerImpactResult],
        ap_rows: list[APPollInput],
    ) -> list[PlayerImpactResult]:
        ap_by_team: dict[int, list[APPollInput]] = {}
        for row in ap_rows:
            ap_by_team.setdefault(row.team_id, []).append(row)

        conference_scores: dict[int, list[Decimal]] = {}
        for result in results:
            if result.impact_score is None:
                continue
            for conference_id in result.conference_ids:
                conference_scores.setdefault(conference_id, []).append(
                    result.impact_score
                )
        for scores in conference_scores.values():
            scores.sort()

        classified: list[PlayerImpactResult] = []
        for result in results:
            conference_percentiles = tuple(
                (
                    conference_id,
                    _percentile(
                        result.impact_score, conference_scores[conference_id]
                    ),
                )
                for conference_id in result.conference_ids
                if result.impact_score is not None
                and conference_scores.get(conference_id)
            )
            minimum_conference = (
                min(value for _conference_id, value in conference_percentiles)
                if conference_percentiles
                else None
            )
            team_ap_rows = [
                row
                for team_id in result.team_ids
                for row in ap_by_team.get(team_id, [])
            ]
            ever_top_25 = any(
                row.ranking is not None and 1 <= row.ranking <= 25
                for row in team_ap_rows
            )
            if ever_top_25:
                ap_status = "top_25_program"
            elif team_ap_rows:
                ap_status = "ap_entry_without_top_25"
            else:
                ap_status = "no_ap_entry"

            reasons: list[str] = []
            if result.impact_score is None:
                reasons.append("impact_score_unavailable")
            if (
                result.impact_percentile is None
                or result.impact_percentile < HIDDEN_GEM_IMPACT_PERCENTILE
            ):
                reasons.append("below_impact_percentile_threshold")
            if minimum_conference is None:
                reasons.append("conference_percentile_unavailable")
            elif minimum_conference < HIDDEN_GEM_CONFERENCE_PERCENTILE:
                reasons.append("below_conference_percentile_threshold")
            if ever_top_25:
                reasons.append("program_appeared_in_ap_top_25")
            assessment = HiddenGemAssessment(
                qualifies=not reasons,
                provisional=result.provisional,
                impact_percentile=result.impact_percentile,
                conference_percentiles=conference_percentiles,
                minimum_conference_percentile=minimum_conference,
                ap_program_status=ap_status,  # type: ignore[arg-type]
                reasons=tuple(reasons),
            )
            classified.append(replace(result, hidden_gem=assessment))
        return classified


class NCAAImpactScoringService:
    """Read NCAA inputs from SQLAlchemy and return a non-persisted snapshot."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.calculator = NCAAImpactCalculator()

    def score_season(self, season: int) -> SeasonImpactSnapshot:
        return self.load_season_data(season).snapshot

    def load_season_data(self, season: int) -> SeasonImpactData:
        stat_rows = self._load_stats(season)
        ap_rows = self._load_ap_rows(season)
        return SeasonImpactData(
            snapshot=self.calculator.calculate(season, stat_rows, ap_rows),
            stat_rows=tuple(stat_rows),
            ap_rows=tuple(ap_rows),
        )

    def _load_stats(self, season: int) -> list[PlayerStatInput]:
        rows = self.session.execute(
            select(
                NCAASeason.ending_year,
                NCAAPlayerSeasonStat.athlete_id,
                NCAAAthlete.display_name,
                NCAAPlayerSeasonStat.team_id,
                NCAATeam.school,
                NCAATeamSeason.conference_id,
                NCAAConference.abbreviation.label("conference_name"),
                NCAAPlayerSeasonStat.raw_position,
                NCAAPlayerSeasonStat.games,
                NCAAPlayerSeasonStat.minutes,
                NCAAPlayerSeasonStat.points,
                NCAAPlayerSeasonStat.rebounds,
                NCAAPlayerSeasonStat.assists,
                NCAAPlayerSeasonStat.steals,
                NCAAPlayerSeasonStat.blocks,
                NCAAPlayerSeasonStat.turnovers,
                NCAAPlayerSeasonStat.field_goals_attempted,
                NCAAPlayerSeasonStat.free_throws_attempted,
                NCAAPlayerSeasonStat.observed_at,
            )
            .join(NCAASeason, NCAASeason.id == NCAAPlayerSeasonStat.season_id)
            .join(NCAAAthlete, NCAAAthlete.id == NCAAPlayerSeasonStat.athlete_id)
            .join(NCAATeam, NCAATeam.id == NCAAPlayerSeasonStat.team_id)
            .join(
                NCAATeamSeason,
                (NCAATeamSeason.season_id == NCAAPlayerSeasonStat.season_id)
                & (NCAATeamSeason.team_id == NCAAPlayerSeasonStat.team_id),
            )
            .outerjoin(
                NCAAConference,
                NCAAConference.id == NCAATeamSeason.conference_id,
            )
            .where(
                NCAASeason.ending_year == season,
                NCAATeamSeason.is_division_i.is_(True),
            )
            .order_by(
                NCAAPlayerSeasonStat.athlete_id,
                NCAAPlayerSeasonStat.team_id,
            )
        ).all()
        return [
            PlayerStatInput(
                season=row.ending_year,
                athlete_id=row.athlete_id,
                display_name=row.display_name,
                team_id=row.team_id,
                team_name=row.school,
                conference_id=row.conference_id,
                conference_name=row.conference_name,
                raw_position=row.raw_position,
                games=row.games,
                minutes=row.minutes,
                points=row.points,
                rebounds=row.rebounds,
                assists=row.assists,
                steals=row.steals,
                blocks=row.blocks,
                turnovers=row.turnovers,
                field_goals_attempted=row.field_goals_attempted,
                free_throws_attempted=row.free_throws_attempted,
                observed_at=row.observed_at,
            )
            for row in rows
        ]

    def _load_ap_rows(self, season: int) -> list[APPollInput]:
        rows = self.session.execute(
            select(
                NCAAAPPollRanking.team_id,
                NCAAAPPollRanking.ranking,
                NCAAAPPollRanking.observed_at,
            )
            .join(
                NCAAAPPollSnapshot,
                NCAAAPPollSnapshot.id == NCAAAPPollRanking.snapshot_id,
            )
            .join(NCAASeason, NCAASeason.id == NCAAAPPollSnapshot.season_id)
            .where(NCAASeason.ending_year == season)
            .order_by(NCAAAPPollRanking.snapshot_id, NCAAAPPollRanking.team_id)
        ).all()
        return [
            APPollInput(row.team_id, row.ranking, row.observed_at) for row in rows
        ]


def map_position_group(
    raw_positions: tuple[str, ...],
) -> tuple[PositionGroup, str]:
    mapping: dict[str, PositionGroup] = {
        "G": "Guard",
        "PG": "Guard",
        "SG": "Guard",
        "F": "Forward",
        "PF": "Forward",
        "SF": "Forward",
        "C": "Center",
    }
    known = {mapping[value.upper()] for value in raw_positions if value.upper() in mapping}
    if len(known) == 1:
        return known.pop(), "explicit_provider_position"
    if len(known) > 1:
        return "Unknown", "conflicting_provider_positions"
    return "Unknown", "missing_or_unsupported_provider_position"


def _eligibility_reasons(
    aggregate: _Aggregate,
    profile: EligibilityProfile,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if aggregate.games is None:
        reasons.append("missing_games")
    elif aggregate.games < profile.minimum_games:
        reasons.append("below_minimum_games")
    if aggregate.minutes is None:
        reasons.append("missing_minutes")
    elif aggregate.minutes <= 0:
        reasons.append("zero_minutes")
    elif aggregate.minutes < profile.minimum_minutes:
        reasons.append("below_minimum_minutes")
    for field_name in (
        "points",
        "rebounds",
        "assists",
        "steals",
        "blocks",
        "turnovers",
        "field_goals_attempted",
        "free_throws_attempted",
    ):
        if aggregate.totals[field_name] is None:
            reasons.append(f"missing_{field_name}")
    return tuple(reasons)


def _strict_sum_int(rows: list[PlayerStatInput], field_name: str) -> int | None:
    values = [getattr(row, field_name) for row in rows]
    if any(value is None for value in values):
        return None
    return sum(values)  # type: ignore[arg-type]


def _strict_sum_decimal(
    rows: list[PlayerStatInput], field_name: str
) -> Decimal | None:
    values = [getattr(row, field_name) for row in rows]
    if any(value is None for value in values):
        return None
    return sum((Decimal(str(value)) for value in values), Decimal("0"))


def _percentile(value: Decimal, sorted_values: list[Decimal]) -> Decimal:
    if not sorted_values:
        raise ValueError("percentile population cannot be empty")
    if len(sorted_values) == 1:
        return Decimal("0")
    return Decimal(bisect_left(sorted_values, value)) / Decimal(
        len(sorted_values) - 1
    )


def _fingerprint(
    season: int,
    stat_rows: list[PlayerStatInput],
    ap_rows: list[APPollInput],
) -> str:
    payload = {
        "methodology": METHODOLOGY_VERSION,
        "season": season,
        "stats": [
            {
                key: _json_value(value)
                for key, value in sorted(row.__dict__.items())
            }
            for row in sorted(stat_rows, key=lambda item: (item.athlete_id, item.team_id))
        ],
        "ap": [
            {
                key: _json_value(value)
                for key, value in sorted(row.__dict__.items())
            }
            for row in sorted(
                ap_rows,
                key=lambda item: (
                    item.team_id,
                    item.ranking if item.ranking is not None else 999,
                    item.observed_at.isoformat() if item.observed_at else "",
                ),
            )
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _json_value(value: object) -> object:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    return value
