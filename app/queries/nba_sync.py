from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Game, Player, PlayerGameStat, Team


def teams_by_external_id(db: Session, provider: str) -> dict[str, Team]:
    teams = db.scalars(select(Team).where(Team.provider == provider)).all()
    return {team.external_id: team for team in teams if team.external_id is not None}


def teams_by_abbreviation(
    db: Session,
    abbreviations: set[str],
) -> dict[str, Team]:
    if not abbreviations:
        return {}
    teams = db.scalars(
        select(Team).where(Team.abbreviation.in_(abbreviations))
    ).all()
    return {team.abbreviation: team for team in teams}


def players_by_external_id(
    db: Session,
    provider: str,
    external_ids: set[str] | None = None,
) -> dict[str, Player]:
    statement = select(Player).where(Player.provider == provider)
    if external_ids is not None:
        if not external_ids:
            return {}
        statement = statement.where(Player.external_id.in_(external_ids))
    players = db.scalars(statement).all()
    return {
        player.external_id: player
        for player in players
        if player.external_id is not None
    }


def games_by_external_id(
    db: Session,
    provider: str,
    external_ids: set[str] | None = None,
) -> dict[str, Game]:
    statement = select(Game).where(Game.provider == provider)
    if external_ids is not None:
        if not external_ids:
            return {}
        statement = statement.where(Game.external_id.in_(external_ids))
    games = db.scalars(statement).all()
    return {
        game.external_id: game for game in games if game.external_id is not None
    }


def stats_by_player_game(
    db: Session,
    player_ids: set[int],
    game_ids: set[int],
) -> dict[tuple[int, int], PlayerGameStat]:
    if not player_ids or not game_ids:
        return {}
    stats = db.scalars(
        select(PlayerGameStat).where(
            PlayerGameStat.player_id.in_(player_ids),
            PlayerGameStat.game_id.in_(game_ids),
        )
    ).all()
    return {(stat.player_id, stat.game_id): stat for stat in stats}
