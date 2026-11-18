from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.models import Game, PlayerGameStat
from app.queries import (
    get_game,
    get_player,
    get_team,
    list_completed_games_for_team,
    list_player_game_stats,
)
from app.schemas import (
    GameAnalyticsResponse,
    PlayerAnalyticsLeader,
    PlayerAnalyticsResponse,
    PlayerStatLeader,
    StatCategory,
    StatisticalAdvantage,
    TeamAnalyticsResponse,
    TeamComparisonSummary,
)


AdvantageCandidate = tuple[int, int, int, PlayerGameStat, StatCategory]
MAJOR_STAT_CATEGORIES: tuple[StatCategory, ...] = (
    "points",
    "rebounds",
    "assists",
    "steals",
    "blocks",
)
RECENT_GAME_LIMIT = 5


def get_team_analytics(db: Session, team_id: int) -> TeamAnalyticsResponse:
    # TODO: Use a lightweight existence lookup when analytics traffic grows.
    get_team(db, team_id)
    games = list_completed_games_for_team(db, team_id)

    wins = 0
    losses = 0
    scored_points: list[int] = []
    allowed_points: list[int] = []

    for game in games:
        team_score, opponent_score = _score_for_team(game, team_id)
        scored_points.append(team_score)
        allowed_points.append(opponent_score)

        if team_score > opponent_score:
            wins += 1
        elif team_score < opponent_score:
            losses += 1

    games_played = len(games)
    point_differentials = [
        scored - allowed for scored, allowed in zip(scored_points, allowed_points, strict=True)
    ]

    return TeamAnalyticsResponse(
        team_id=team_id,
        games_played=games_played,
        total_wins=wins,
        total_losses=losses,
        win_percentage=_safe_average([wins], games_played),
        average_points_scored=_safe_average(scored_points),
        average_points_allowed=_safe_average(allowed_points),
        average_point_differential=_safe_average(point_differentials),
        availability="available" if games_played else "unavailable",
        availability_reason=(
            None
            if games_played
            else "No completed games with final scores are available for this team."
        ),
    )


def get_player_analytics(db: Session, player_id: int) -> PlayerAnalyticsResponse:
    # TODO: Use a lightweight existence lookup when analytics traffic grows.
    get_player(db, player_id)
    stats = list_player_game_stats(db, player_id)

    # TODO: Fetch recent stat lines with ORDER BY and LIMIT 5 at larger scale.
    recent_stats = stats[:RECENT_GAME_LIMIT]

    return PlayerAnalyticsResponse(
        player_id=player_id,
        games_played=len(stats),
        points_per_game=_stat_average(stats, "points"),
        rebounds_per_game=_stat_average(stats, "rebounds"),
        assists_per_game=_stat_average(stats, "assists"),
        steals_per_game=_stat_average(stats, "steals"),
        turnovers_per_game=_stat_average(stats, "turnovers"),
        recent_five_points_per_game=_stat_average(recent_stats, "points"),
        availability="available" if stats else "unavailable",
        availability_reason=(
            None
            if stats
            else "Player box scores are unavailable from the configured free data source."
        ),
    )


def get_game_analytics(db: Session, game_id: int) -> GameAnalyticsResponse:
    game = get_game(db, game_id)
    player_statistics_available = bool(game.player_stats)

    return GameAnalyticsResponse(
        game_id=game.id,
        top_scorer=_top_player_for_category(game.player_stats, "points"),
        biggest_individual_statistical_advantage=_biggest_statistical_advantage(
            game.player_stats
        ),
        team_comparison=_team_comparison_summary(game),
        player_statistics_available=player_statistics_available,
        player_statistics_note=(
            None
            if player_statistics_available
            else "Player box scores are unavailable for this game."
        ),
    )


def _score_for_team(game: Game, team_id: int) -> tuple[int, int]:
    if game.home_score is None or game.away_score is None:
        raise ValueError("Analytics require completed game scores")

    if game.home_team_id == team_id:
        return game.home_score, game.away_score

    if game.away_team_id == team_id:
        return game.away_score, game.home_score

    raise ValueError(f"Team {team_id} did not participate in game {game.id}")


def _safe_average(values: Sequence[int], divisor: int | None = None) -> float:
    denominator = divisor if divisor is not None else len(values)
    if denominator <= 0:
        return 0.0

    return round(sum(values) / denominator, 3)


def _stat_average(stats: Sequence[PlayerGameStat], category: StatCategory) -> float:
    # TODO: Consider database aggregation for full-history analytics at larger scale.
    return _safe_average([_stat_value(stat, category) for stat in stats])


def _stat_value(stat: PlayerGameStat, category: StatCategory) -> int:
    value = getattr(stat, category)
    return int(value)


def _top_player_for_category(
    stats: Sequence[PlayerGameStat],
    category: StatCategory,
) -> PlayerStatLeader | None:
    if not stats:
        return None

    top_stat = max(
        stats,
        key=lambda stat: (_stat_value(stat, category), -stat.player_id),
    )
    return PlayerStatLeader(
        **_player_leader(top_stat).model_dump(),
        category=category,
        value=_stat_value(top_stat, category),
    )


def _biggest_statistical_advantage(
    stats: Sequence[PlayerGameStat],
) -> StatisticalAdvantage | None:
    if not stats:
        return None

    candidates: list[AdvantageCandidate] = []
    for category_index, category in enumerate(MAJOR_STAT_CATEGORIES):
        sorted_stats = sorted(
            stats,
            key=lambda stat: (_stat_value(stat, category), -stat.player_id),
            reverse=True,
        )
        top_stat = sorted_stats[0]
        runner_up_value = (
            _stat_value(sorted_stats[1], category) if len(sorted_stats) > 1 else 0
        )
        top_value = _stat_value(top_stat, category)
        advantage = top_value - runner_up_value
        candidates.append((-category_index, advantage, top_value, top_stat, category))

    _, advantage_margin, leading_value, leading_stat, category = max(
        candidates,
        key=_advantage_sort_key,
    )

    return StatisticalAdvantage(
        category=category,
        leading_player=_player_leader(leading_stat),
        leading_value=leading_value,
        runner_up_value=leading_value - advantage_margin,
        advantage_margin=advantage_margin,
    )


def _advantage_sort_key(candidate: AdvantageCandidate) -> tuple[int, int, int, int]:
    category_priority, advantage_margin, leading_value, leading_stat, _ = candidate
    return (
        advantage_margin,
        leading_value,
        category_priority,
        -leading_stat.player_id,
    )


def _player_leader(stat: PlayerGameStat) -> PlayerAnalyticsLeader:
    return PlayerAnalyticsLeader(
        player_id=stat.player_id,
        player_name=f"{stat.player.first_name} {stat.player.last_name}",
        team_id=stat.team_id if stat.team_id is not None else stat.player.team_id,
    )


def _team_comparison_summary(game: Game) -> TeamComparisonSummary:
    home_points = game.home_score
    away_points = game.away_score
    winning_team_id: int | None = None
    final_point_differential: int | None = None

    if home_points is not None and away_points is not None:
        final_point_differential = abs(home_points - away_points)
        if home_points > away_points:
            winning_team_id = game.home_team_id
        elif away_points > home_points:
            winning_team_id = game.away_team_id

    return TeamComparisonSummary(
        home_team_id=game.home_team_id,
        away_team_id=game.away_team_id,
        home_team_points=home_points,
        away_team_points=away_points,
        winning_team_id=winning_team_id,
        final_point_differential=final_point_differential,
    )
