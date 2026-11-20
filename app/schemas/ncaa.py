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
