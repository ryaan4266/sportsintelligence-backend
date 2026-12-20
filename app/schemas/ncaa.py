from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


NCAAPositionGroup = Literal["Guard", "Forward", "Center", "Unknown"]
NCAAConfidenceLevel = Literal["limited", "moderate", "high"]
NCAASeasonStatus = Literal["completed", "provisional"]
APProgramStatus = Literal[
    "top_25_program", "ap_entry_without_top_25", "no_ap_entry"
]


class NCAAPagination(BaseModel):
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)
    has_more: bool


class NCAATeamAffiliationResponse(BaseModel):
    team_id: int
    team_name: str
    conference: str | None
    jersey: str | None = None
    roster_position: str | None = None
    height_inches: int | None = None
    weight_pounds: int | None = None


class NCAASampleConfidenceResponse(BaseModel):
    level: NCAAConfidenceLevel
    overall_reliability: float = Field(ge=0, le=1)
    minute_reliability: float = Field(ge=0, le=1)
    shooting_reliability: float = Field(ge=0, le=1)
    provisional: bool


class NCAAHiddenGemResponse(BaseModel):
    qualifies: bool
    provisional: bool
    impact_percentile: float | None = Field(default=None, ge=0, le=1)
    minimum_conference_percentile: float | None = Field(
        default=None, ge=0, le=1
    )
    ap_program_status: APProgramStatus
    reasons: list[str]
    disclaimer: str


class NCAAPlayerRankingResponse(BaseModel):
    athlete_id: int
    display_name: str
    season: int
    season_status: NCAASeasonStatus
    rank: int | None
    impact_score: float | None = Field(default=None, ge=0, le=100)
    impact_percentile: float | None = Field(default=None, ge=0, le=1)
    eligible: bool
    eligibility_reasons: list[str]
    position_group: NCAAPositionGroup
    raw_positions: list[str]
    games: int | None
    minutes: float | None
    affiliations: list[NCAATeamAffiliationResponse]
    confidence: NCAASampleConfidenceResponse | None
    hidden_gem: NCAAHiddenGemResponse | None


class NCAARankingMetadataResponse(BaseModel):
    methodology_version: str
    snapshot_id: str
    season: int
    season_status: NCAASeasonStatus
    data_cutoff: datetime | None
    eligible_population: int
    ineligible_population: int
    percentile_population: str
    tie_breaking: str


class NCAARankingsResponse(BaseModel):
    metadata: NCAARankingMetadataResponse
    items: list[NCAAPlayerRankingResponse]
    pagination: NCAAPagination


class NCAAPlayerDiscoveryResponse(NCAAPlayerRankingResponse):
    has_statistics: bool
    on_roster: bool


class NCAAPlayerDiscoveryPageResponse(BaseModel):
    methodology_version: str
    season: int
    season_status: NCAASeasonStatus
    data_cutoff: datetime | None
    items: list[NCAAPlayerDiscoveryResponse]
    pagination: NCAAPagination


class NCAASeasonStatisticsResponse(BaseModel):
    games: int | None
    minutes: float | None
    points: int | None
    rebounds: int | None
    assists: int | None
    steals: int | None
    blocks: int | None
    turnovers: int | None
    field_goals_attempted: int | None
    free_throws_attempted: int | None
    observed_true_shooting: float | None


class NCAAImpactComponentResponse(BaseModel):
    key: str
    label: str
    observed: float | None
    baseline: float
    stabilized: float | None
    reliability: float = Field(ge=0, le=1)
    global_percentile: float | None = Field(default=None, ge=0, le=1)
    position_percentile: float | None = Field(default=None, ge=0, le=1)
    effective_percentile: float | None = Field(default=None, ge=0, le=1)
    weight: float = Field(ge=0, le=1)
    contribution: float | None
    direction: Literal["higher", "lower"]


class NCAAAPTeamEvidenceResponse(BaseModel):
    team_id: int
    team_name: str
    entries: int = Field(ge=0)
    best_rank: int | None = Field(default=None, ge=1)
    null_rank_entries: int = Field(ge=0)


class NCAAAPContextResponse(BaseModel):
    program_status: APProgramStatus
    appeared_in_top_25: bool
    teams: list[NCAAAPTeamEvidenceResponse]
    disclaimer: str


class NCAAPlayerDetailResponse(BaseModel):
    athlete_id: int
    display_name: str
    first_name: str | None
    last_name: str | None
    season: int
    season_status: NCAASeasonStatus
    affiliations: list[NCAATeamAffiliationResponse]
    raw_positions: list[str]
    position_group: NCAAPositionGroup
    position_handling: str
    on_roster: bool
    has_statistics: bool
    statistics: NCAASeasonStatisticsResponse | None
    eligible: bool
    eligibility_reasons: list[str]
    rank: int | None
    impact_score: float | None = Field(default=None, ge=0, le=100)
    impact_percentile: float | None = Field(default=None, ge=0, le=1)
    confidence: NCAASampleConfidenceResponse | None
    components: list[NCAAImpactComponentResponse]
    hidden_gem: NCAAHiddenGemResponse | None
    ap_context: NCAAAPContextResponse
    methodology_version: str
    snapshot_id: str
    data_cutoff: datetime | None


class NCAAPlayerComparisonSelection(BaseModel):
    athlete_id: int = Field(gt=0)
    season: int


class NCAAPlayerComparisonRequest(BaseModel):
    selections: list[NCAAPlayerComparisonSelection] = Field(
        min_length=2,
        max_length=3,
    )

    @model_validator(mode="after")
    def selections_must_be_unique(self) -> "NCAAPlayerComparisonRequest":
        keys = {(item.athlete_id, item.season) for item in self.selections}
        if len(keys) != len(self.selections):
            raise ValueError("comparison selections must be unique athlete-season pairs")
        return self


class NCAAComparisonTotalsResponse(BaseModel):
    games: int | None
    starts: int | None
    minutes: float | None
    points: int | None
    rebounds: int | None
    offensive_rebounds: int | None
    defensive_rebounds: int | None
    assists: int | None
    steals: int | None
    blocks: int | None
    turnovers: int | None
    fouls: int | None


class NCAAComparisonPer40Response(BaseModel):
    points: float | None
    rebounds: float | None
    offensive_rebounds: float | None
    defensive_rebounds: float | None
    assists: float | None
    steals: float | None
    blocks: float | None
    turnovers: float | None
    fouls: float | None


class NCAAShootingLineResponse(BaseModel):
    made: int | None
    attempted: int | None
    percentage: float | None


class NCAAComparisonShootingResponse(BaseModel):
    field_goals: NCAAShootingLineResponse
    two_point: NCAAShootingLineResponse
    three_point: NCAAShootingLineResponse
    free_throws: NCAAShootingLineResponse
    observed_true_shooting: float | None
    stabilized_true_shooting: float | None


class NCAAComparisonPopulationResponse(BaseModel):
    season: int
    season_status: NCAASeasonStatus
    snapshot_id: str
    data_cutoff: datetime | None
    eligible_population: int = Field(ge=0)
    ineligible_population: int = Field(ge=0)
    percentile_population: str


class NCAAComparisonPolicyResponse(BaseModel):
    impact_score_comparison: Literal["same_season_only"]
    universal_winner: Literal["not_calculated"]
    null_handling: Literal["preserved"]


class NCAAComparisonPlayerResponse(BaseModel):
    athlete_id: int
    display_name: str
    season: int
    season_status: NCAASeasonStatus
    affiliations: list[NCAATeamAffiliationResponse]
    raw_positions: list[str]
    position_group: NCAAPositionGroup
    position_handling: str
    on_roster: bool
    has_statistics: bool
    statistics: NCAAComparisonTotalsResponse | None
    per_40: NCAAComparisonPer40Response | None
    shooting: NCAAComparisonShootingResponse | None
    eligible: bool
    eligibility_reasons: list[str]
    provisional: bool
    rank: int | None
    impact_score: float | None = Field(default=None, ge=0, le=100)
    impact_percentile: float | None = Field(default=None, ge=0, le=1)
    confidence: NCAASampleConfidenceResponse | None
    components: list[NCAAImpactComponentResponse]
    hidden_gem: NCAAHiddenGemResponse | None
    methodology_version: str
    snapshot_id: str
    data_cutoff: datetime | None


class NCAAPlayerComparisonResponse(BaseModel):
    methodology_version: str
    same_season: bool
    policy: NCAAComparisonPolicyResponse
    populations: list[NCAAComparisonPopulationResponse]
    warnings: list[str]
    players: list[NCAAComparisonPlayerResponse]


class NCAAMethodologyComponentResponse(BaseModel):
    key: str
    label: str
    weight: float = Field(ge=0, le=1)
    direction: Literal["higher", "lower"]


class NCAAEligibilityResponse(BaseModel):
    season: int
    minimum_games: int
    minimum_minutes: float
    status: NCAASeasonStatus


class NCAAAvailableSeasonResponse(BaseModel):
    season: int
    label: str
    is_current: bool
    status: NCAASeasonStatus
    data_cutoff: datetime | None


class NCAAMethodologyResponse(BaseModel):
    methodology_version: str
    components: list[NCAAMethodologyComponentResponse]
    minute_stabilization: float
    shooting_possession_stabilization: float
    global_percentile_weight: float
    position_percentile_weight: float
    percentile_population: str
    tie_breaking: str
    eligibility: list[NCAAEligibilityResponse]
    available_seasons: list[NCAAAvailableSeasonResponse]
    hidden_gem_impact_percentile: float
    hidden_gem_conference_percentile: float
    ap_visibility_disclaimer: str


NCAABreakoutEligibilityStatus = Literal[
    "ELIGIBLE",
    "INSUFFICIENT_RECENT",
    "INSUFFICIENT_BASELINE",
    "EXCLUDED_DATA_QUALITY",
]
NCAABreakoutScoreStatus = Literal[
    "SCORED",
    "INSUFFICIENT_EVIDENCE",
    "INSUFFICIENT_POPULATION",
]
NCAABreakoutConfidenceLevel = Literal["low", "medium", "high"]
NCAABreakoutTier = Literal["PRIORITY_REVIEW", "WATCH", "MONITOR"]
NCAABreakoutEligibilityClass = Literal[
    "priority",
    "standard",
    "provisional",
    "insufficient",
]
NCAABreakoutPipelineStatus = Literal["COMPLETE", "EMPTY_VALID_COHORT"]
NCAABreakoutSnapshotStatus = Literal["COMPLETE", "INSUFFICIENT_POPULATION"]


class NCAABreakoutConfidenceResponse(BaseModel):
    value: float = Field(ge=0, le=1)
    level: NCAABreakoutConfidenceLevel
    provisional: bool


class NCAABreakoutTeamResponse(BaseModel):
    team_id: int = Field(gt=0)
    team_name: str


class NCAABreakoutSampleResponse(BaseModel):
    games: int = Field(ge=0)
    minutes: float = Field(ge=0)
    first_game_at: datetime | None
    last_game_at: datetime | None
    team_ids: list[int]


class NCAABreakoutWindowResponse(NCAABreakoutSampleResponse):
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
    shot_opportunities: float = Field(ge=0)
    points_per_40: float | None
    assists_per_40: float | None
    rebounds_per_40: float | None
    steals_per_40: float | None
    blocks_per_40: float | None
    turnovers_per_40: float | None
    true_shooting: float
    true_shooting_used_prior: bool


class NCAABreakoutMetricResponse(BaseModel):
    code: str
    label: str
    direction: Literal["higher", "lower"]
    unit: str
    weight: float = Field(ge=0, le=1)
    baseline_value: float
    recent_value: float
    directional_delta: float
    paired_reliability: float = Field(ge=0, le=1)
    improvement_value: float
    improvement_percentile: float = Field(ge=0, le=1)
    improvement_contribution: float
    stabilized_recent: float
    quality_percentile: float = Field(ge=0, le=1)
    quality_contribution: float


class NCAABreakoutLeaveOneOutResponse(BaseModel):
    omitted_game_id: int
    improvement: float


class NCAABreakoutPersistenceResponse(BaseModel):
    iterations: int = Field(ge=0)
    positive_count: int = Field(ge=0)
    minimum_improvement: float
    maximum_drop: float
    outlier_sensitive: bool
    values: list[NCAABreakoutLeaveOneOutResponse]


class NCAABreakoutExplanationResponse(BaseModel):
    code: str
    importance: Literal["primary", "supporting"]
    metric: str
    baseline: float
    recent: float
    delta: float
    unit: str
    contribution: float
    message: str


class NCAABreakoutCohortResponse(BaseModel):
    candidate_athletes: int = Field(ge=0)
    eligible_athletes: int = Field(ge=0)
    insufficient_athletes: int = Field(ge=0)
    excluded_data_quality_athletes: int = Field(ge=0)
    provisional_athletes: int = Field(ge=0)
    priority_eligible_athletes: int = Field(ge=0)
    scored_athletes: int = Field(ge=0)
    null_score_athletes: int = Field(ge=0)
    low_confidence_athletes: int = Field(ge=0)
    medium_confidence_athletes: int = Field(ge=0)
    high_confidence_athletes: int = Field(ge=0)
    invalid_player_observations: int = Field(ge=0)
    coverage_excluded_player_observations: int = Field(ge=0)
    minimum_score: float | None = Field(default=None, ge=0, le=100)
    maximum_score: float | None = Field(default=None, ge=0, le=100)


class NCAABreakoutMetadataResponse(BaseModel):
    methodology_version: str
    coverage_policy_version: str
    season: int
    evaluation_cutoff: datetime
    latest_source_game_at: datetime | None
    is_demo_snapshot: bool = False
    cutoff_policy: str
    cutoff_semantics: str
    pipeline_status: NCAABreakoutPipelineStatus
    snapshot_status: NCAABreakoutSnapshotStatus | None
    snapshot_id: str | None
    input_fingerprint: str | None
    source_games: int = Field(ge=0)
    source_player_rows: int = Field(ge=0)
    qualifying_population_rows: int = Field(ge=0)
    cohort: NCAABreakoutCohortResponse
    game_exclusion_counts: dict[str, int]
    known_quarantined_games: int = Field(ge=0)
    known_partial_games: int = Field(ge=0)
    recovered_games: int = Field(ge=0)
    percentile_population: str | None
    tie_breaking: str | None
    rounding: str | None
    score_interpretation: str
    research_status: str
    filtering_policy: str
    team_filter_semantics: str
    team_options: list[NCAABreakoutTeamResponse]
    provenance_limitation: str


class NCAABreakoutPlayerResponse(BaseModel):
    athlete_id: int
    display_name: str
    season: int
    eligibility_status: NCAABreakoutEligibilityStatus
    eligibility_class: NCAABreakoutEligibilityClass
    score_status: NCAABreakoutScoreStatus
    score: float | None = Field(default=None, ge=0, le=100)
    rank: int | None = Field(default=None, ge=1)
    tier: NCAABreakoutTier | None
    provisional: bool
    standard_sample: bool
    priority_eligible: bool
    confidence: NCAABreakoutConfidenceResponse | None
    improvement: float | None
    current_quality: float | None
    opportunity: float | None
    recent_teams: list[NCAABreakoutTeamResponse]
    recent_sample: NCAABreakoutSampleResponse | None
    baseline_sample: NCAABreakoutSampleResponse | None
    primary_reason: str | None
    warnings: list[str]


class NCAABreakoutLeaderboardResponse(BaseModel):
    metadata: NCAABreakoutMetadataResponse
    items: list[NCAABreakoutPlayerResponse]
    pagination: NCAAPagination


class NCAABreakoutPlayerDetailResponse(NCAABreakoutPlayerResponse):
    metadata: NCAABreakoutMetadataResponse
    eligibility_reasons: list[str]
    exclusion_counts: dict[str, int]
    raw_opportunity: float | None
    opportunity_gate: float | None
    latent_evidence: float | None
    recent_statistics: NCAABreakoutWindowResponse | None
    baseline_statistics: NCAABreakoutWindowResponse | None
    metrics: list[NCAABreakoutMetricResponse]
    persistence: NCAABreakoutPersistenceResponse | None
    efficiency_guard_failed: bool
    explanations: list[NCAABreakoutExplanationResponse]
    data_quality_limitations: list[str]


class NCAABreakoutMethodologyMetricResponse(BaseModel):
    code: str
    label: str
    direction: Literal["higher", "lower"]
    unit: str
    weight: float = Field(ge=0, le=1)


class NCAABreakoutMethodologyResponse(BaseModel):
    methodology_version: str
    coverage_policy_version: str
    season: int
    evaluation_cutoff: datetime
    latest_source_game_at: datetime | None = None
    is_demo_snapshot: bool = False
    pipeline_status: NCAABreakoutPipelineStatus
    snapshot_id: str | None
    available_seasons: list[int]
    score_interpretation: str
    research_status: str
    objective: str
    cutoff_policy: str
    public_historical_cutoffs: Literal["not_available"]
    component_weights: dict[str, float]
    metrics: list[NCAABreakoutMethodologyMetricResponse]
    recent_games: int
    baseline_min_games: int
    baseline_max_games: int
    recent_lookback_days: int
    newest_game_max_age_days: int
    recent_min_minutes: float
    baseline_min_minutes: float
    standard_baseline_games: int
    standard_baseline_minutes: float
    minimum_reference_population: int
    confidence_rules: list[str]
    tier_rules: list[str]
    cohort: NCAABreakoutCohortResponse
    limitations: list[str]
