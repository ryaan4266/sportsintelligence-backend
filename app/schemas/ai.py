from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


GameScore = Annotated[int, Field(ge=0, le=500)]
BoxScoreCount = Annotated[int, Field(ge=0, le=500)]
Percentage = Annotated[float, Field(ge=0, le=100)]
RecentEvent = Annotated[str, Field(min_length=1, max_length=500)]
ANALYSIS_POINT_MAX_LENGTH = 500
AnalysisPoint = Annotated[str, Field(min_length=1, max_length=ANALYSIS_POINT_MAX_LENGTH)]


class CurrentScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    home_team: str = Field(min_length=1, max_length=100)
    away_team: str = Field(min_length=1, max_length=100)
    home_score: GameScore
    away_score: GameScore

    @model_validator(mode="after")
    def validate_distinct_teams(self) -> Self:
        if self.home_team.casefold() == self.away_team.casefold():
            raise ValueError("home_team and away_team must be different")
        return self


class TeamStatistics(BaseModel):
    """Common team box-score fields; omitted metrics remain optional."""

    model_config = ConfigDict(extra="forbid")

    field_goal_percentage: Percentage | None = None
    three_point_percentage: Percentage | None = None
    free_throw_percentage: Percentage | None = None
    rebounds: BoxScoreCount | None = None
    offensive_rebounds: BoxScoreCount | None = None
    assists: BoxScoreCount | None = None
    steals: BoxScoreCount | None = None
    blocks: BoxScoreCount | None = None
    turnovers: BoxScoreCount | None = None
    fouls: BoxScoreCount | None = None
    points_in_paint: BoxScoreCount | None = None
    fast_break_points: BoxScoreCount | None = None


class PlayerStatistics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    player_name: str = Field(min_length=1, max_length=100)
    team_name: str = Field(min_length=1, max_length=100)
    points: BoxScoreCount = 0
    rebounds: BoxScoreCount = 0
    assists: BoxScoreCount = 0
    steals: BoxScoreCount = 0
    blocks: BoxScoreCount = 0
    turnovers: BoxScoreCount = 0
    minutes: float | None = Field(default=None, ge=0, le=80)


class GameAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game_id: int = Field(gt=0, le=2_147_483_647)
    current_score: CurrentScore
    recent_events: list[RecentEvent] = Field(default_factory=list, max_length=50)
    team_stats: dict[str, TeamStatistics] = Field(min_length=2, max_length=2)
    player_stats: list[PlayerStatistics] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_team_references(self) -> Self:
        game_teams = {self.current_score.home_team, self.current_score.away_team}
        if set(self.team_stats) != game_teams:
            raise ValueError("team_stats must be keyed by the home and away team names")

        unknown_player_teams = {
            player.team_name for player in self.player_stats if player.team_name not in game_teams
        }
        if unknown_player_teams:
            raise ValueError("every player_stats team_name must identify a team in the game")
        return self


class GameAnalysisResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=2_000)
    winning_reasons: list[AnalysisPoint] = Field(
        min_length=3,
        max_length=3,
    )
    improvement_areas: list[AnalysisPoint] = Field(
        min_length=3,
        max_length=3,
    )
    standout_player: str = Field(min_length=1, max_length=200)
    prediction: str = Field(min_length=1, max_length=1_000)
    analysis_source: Literal["local_deterministic", "external_provider"] = (
        "local_deterministic"
    )
    evidence_scope: Literal["client_supplied_game_data"] = "client_supplied_game_data"
