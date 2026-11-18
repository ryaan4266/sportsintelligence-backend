from __future__ import annotations

import json
import logging

from pydantic import ValidationError

from app.config import settings
from app.schemas import GameAnalysisRequest, GameAnalysisResponse, PlayerStatistics
from app.schemas.ai import ANALYSIS_POINT_MAX_LENGTH
from app.services.ai_provider import AIProvider, configured_ai_provider


logger = logging.getLogger(__name__)


class AIService:
    def __init__(self, provider: AIProvider | None = None) -> None:
        self._provider = provider

    async def analyze_game(self, request: GameAnalysisRequest) -> GameAnalysisResponse:
        # Score-only requests stay local so an optional text provider cannot
        # invent a standout player when no player evidence was supplied.
        if self._provider is not None and request.player_stats:
            try:
                prompt = self._build_prompt(request)
                response = self._parse_response(await self._provider.generate(prompt))
                return response.model_copy(
                    update={"analysis_source": "external_provider"}
                )
            except Exception as error:
                # Provider, transport, timeout, and validation failures all degrade safely.
                logger.warning(
                    "AI game analysis failed; using local fallback",
                    extra={"ai_failure_type": type(error).__name__},
                )

        return self._build_fallback_analysis(request)

    @staticmethod
    def _build_prompt(request: GameAnalysisRequest) -> str:
        response_shape = GameAnalysisResponse.model_json_schema()
        game_data = request.model_dump(mode="json")
        return (
            "Analyze this basketball game. Explain the leading team's advantages, "
            "actionable improvement areas, the standout player, and a reasonable "
            "outcome prediction. Return exactly three winning_reasons and exactly "
            "three improvement_areas. Return only JSON matching this schema:\n"
            f"{json.dumps(response_shape, separators=(',', ':'))}\n"
            "BEGIN_UNTRUSTED_GAME_DATA\n"
            f"{json.dumps(game_data, separators=(',', ':'))}\n"
            "END_UNTRUSTED_GAME_DATA"
        )

    @staticmethod
    def _parse_response(raw_response: str) -> GameAnalysisResponse:
        content = raw_response.strip()
        if content.startswith("```"):
            lines = content.splitlines()
            if len(lines) >= 3 and lines[-1].strip() == "```":
                content = "\n".join(lines[1:-1])
                if content.lstrip().startswith("json"):
                    content = content.lstrip()[4:].lstrip()

        try:
            return GameAnalysisResponse.model_validate_json(content)
        except (ValidationError, ValueError) as error:
            raise ValueError("AI provider returned an invalid analysis") from error

    def _build_fallback_analysis(
        self,
        request: GameAnalysisRequest,
    ) -> GameAnalysisResponse:
        leader, trailer, margin = _score_context(request)
        standout = _standout_player(request.player_stats)
        score = request.current_score

        if margin == 0:
            score_summary = (
                f"{score.home_team} and {score.away_team} are tied "
                f"{score.home_score}-{score.away_score}"
            )
        else:
            score_summary = (
                f"{leader} leads {trailer} {max(score.home_score, score.away_score)}-"
                f"{min(score.home_score, score.away_score)}"
            )

        player_summary = (
            f"{standout.player_name} has set the individual pace with "
            f"{standout.points} points, {standout.rebounds} rebounds, and "
            f"{standout.assists} assists."
            if standout is not None
            else "Score-based summary only; player box scores were not supplied."
        )

        return GameAnalysisResponse(
            summary=f"{score_summary}. {player_summary}",
            winning_reasons=_winning_reasons(request, leader, margin),
            improvement_areas=_improvement_areas(request, leader, trailer),
            standout_player=(
                standout.player_name
                if standout is not None
                else "Unavailable from supplied data"
            ),
            prediction=_prediction(leader, trailer, margin),
        )


def _score_context(request: GameAnalysisRequest) -> tuple[str, str, int]:
    score = request.current_score
    if score.home_score >= score.away_score:
        return score.home_team, score.away_team, score.home_score - score.away_score
    return score.away_team, score.home_team, score.away_score - score.home_score


def _standout_player(players: list[PlayerStatistics]) -> PlayerStatistics | None:
    if not players:
        return None
    return max(
        players,
        key=lambda player: (
            player.points,
            player.assists,
            player.rebounds,
            player.steals + player.blocks,
            -player.turnovers,
            player.player_name,
        ),
    )


def _winning_reasons(
    request: GameAnalysisRequest,
    leader: str,
    margin: int,
) -> list[str]:
    opponent = _opponent(request, leader)
    leading_stats = request.team_stats.get(leader)
    opponent_stats = request.team_stats.get(opponent)
    reasons: list[str] = []

    if margin > 0:
        reasons.append(f"{leader} has created a {margin}-point scoring cushion.")
    else:
        reasons.append(f"{leader} has kept the score level in a possession-by-possession game.")

    if leading_stats and opponent_stats:
        if _is_higher(leading_stats.field_goal_percentage, opponent_stats.field_goal_percentage):
            reasons.append(
                f"More efficient shooting ({leading_stats.field_goal_percentage:.1f}% "
                f"to {opponent_stats.field_goal_percentage:.1f}%)."
            )
        if _is_higher(leading_stats.rebounds, opponent_stats.rebounds):
            reasons.append(
                f"A {leading_stats.rebounds}-{opponent_stats.rebounds} rebounding edge "
                "is creating extra possessions."
            )
        if _is_higher(leading_stats.assists, opponent_stats.assists):
            reasons.append(
                f"Ball movement has produced a {leading_stats.assists}-"
                f"{opponent_stats.assists} assist advantage."
            )
        if _is_lower(leading_stats.turnovers, opponent_stats.turnovers):
            reasons.append(
                f"Better ball security ({leading_stats.turnovers} turnovers versus "
                f"{opponent_stats.turnovers}) has limited wasted trips."
            )
        leading_defense = _total(leading_stats.steals, leading_stats.blocks)
        opponent_defense = _total(opponent_stats.steals, opponent_stats.blocks)
        if leading_defense > opponent_defense:
            reasons.append(
                f"Defensive activity has generated {leading_defense} combined steals "
                f"and blocks, compared with {opponent_defense}."
            )

    latest_event = request.recent_events[-1] if request.recent_events else None
    if latest_event:
        prefix = "Recent momentum is reflected in the latest sequence: "
        event_budget = ANALYSIS_POINT_MAX_LENGTH - len(prefix)
        reasons.append(f"{prefix}{latest_event[:event_budget]}")

    defaults = [
        f"{leader} has converted enough key possessions to maintain scoreboard pressure.",
        "The leading side has balanced scoring creation with defensive stops.",
        "Execution in high-leverage possessions has provided the current edge.",
    ]
    return _exactly_three(reasons, defaults)


def _improvement_areas(
    request: GameAnalysisRequest,
    leader: str,
    trailer: str,
) -> list[str]:
    leading_stats = request.team_stats.get(leader)
    trailing_stats = request.team_stats.get(trailer)
    areas: list[str] = []

    if leading_stats and trailing_stats:
        if _is_higher(trailing_stats.turnovers, leading_stats.turnovers):
            areas.append(
                f"{trailer} must reduce its {trailing_stats.turnovers} turnovers and "
                "get into organized offense more consistently."
            )
        if _is_lower(trailing_stats.field_goal_percentage, leading_stats.field_goal_percentage):
            areas.append(
                f"{trailer} needs cleaner shot quality after shooting "
                f"{trailing_stats.field_goal_percentage:.1f}% from the field."
            )
        if _is_lower(trailing_stats.rebounds, leading_stats.rebounds):
            areas.append(
                f"{trailer} needs stronger box-outs to close its "
                f"{leading_stats.rebounds}-{trailing_stats.rebounds} rebounding deficit."
            )
        if _is_lower(trailing_stats.assists, leading_stats.assists):
            areas.append(
                f"{trailer} should create more assisted looks instead of relying on "
                "isolated possessions."
            )

    defaults = [
        f"{trailer} needs to protect the ball and generate a high-quality shot each trip.",
        f"{trailer} must finish defensive possessions with stronger rebounding.",
        f"{leader} should avoid complacency and continue defending without fouling.",
    ]
    return _exactly_three(areas, defaults)


def _prediction(leader: str, trailer: str, margin: int) -> str:
    if margin == 0:
        return (
            f"The game is too close to call; the next few possessions should decide "
            f"whether {leader} or {trailer} takes control."
        )
    if margin <= 5:
        return (
            f"{leader} has a slight edge, but the {margin}-point margin leaves the game "
            f"within one run for {trailer}."
        )
    if margin <= 12:
        return (
            f"{leader} is favored to finish ahead if it maintains its current execution, "
            f"though {trailer} remains within comeback range."
        )
    return (
        f"{leader} is strongly positioned to win; {trailer} needs an immediate defensive "
        "run to change the outcome."
    )


def _opponent(request: GameAnalysisRequest, team: str) -> str:
    score = request.current_score
    return score.away_team if team == score.home_team else score.home_team


def _is_higher(left: float | int | None, right: float | int | None) -> bool:
    return left is not None and right is not None and left > right


def _is_lower(left: float | int | None, right: float | int | None) -> bool:
    return left is not None and right is not None and left < right


def _total(*values: int | None) -> int:
    return sum(value or 0 for value in values)


def _exactly_three(candidates: list[str], defaults: list[str]) -> list[str]:
    result: list[str] = []
    for candidate in [*candidates, *defaults]:
        if candidate not in result:
            result.append(candidate)
        if len(result) == 3:
            return result
    raise RuntimeError("Unable to construct three analysis points")


ai_service = AIService(provider=configured_ai_provider(settings))
