from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload, with_loader_criteria

from app.models import Game, Player, PlayerGameStat, Team


class SportsRecordNotFound(LookupError):
    def __init__(self, entity_name: str, entity_id: int) -> None:
        self.entity_name = entity_name
        self.entity_id = entity_id
        super().__init__(f"{entity_name} {entity_id} not found")


def list_teams(db: Session) -> list[Team]:
    statement = select(Team).order_by(Team.city, Team.name)
    return list(db.scalars(statement).all())


def get_team(db: Session, team_id: int) -> Team:
    statement = (
        select(Team)
        .options(
            selectinload(Team.players),
            with_loader_criteria(Player, Player.is_active.is_(True)),
        )
        .where(Team.id == team_id)
    )
    team = db.scalars(statement).one_or_none()
    if team is None:
        raise SportsRecordNotFound("Team", team_id)

    team.players.sort(key=lambda player: (player.last_name, player.first_name, player.id))
    return team


def list_completed_games_for_team(db: Session, team_id: int) -> list[Game]:
    statement = (
        select(Game)
        .options(joinedload(Game.home_team), joinedload(Game.away_team))
        .where(
            (Game.home_team_id == team_id) | (Game.away_team_id == team_id),
            Game.status == "completed",
            Game.home_score.is_not(None),
            Game.away_score.is_not(None),
        )
        .order_by(Game.game_date, Game.id)
    )
    return list(db.scalars(statement).all())


def list_players(db: Session) -> list[Player]:
    statement = (
        select(Player)
        .options(joinedload(Player.team))
        .where(Player.is_active.is_(True))
        .order_by(Player.last_name, Player.first_name, Player.id)
    )
    return list(db.scalars(statement).all())


def get_player(db: Session, player_id: int) -> Player:
    statement = (
        select(Player)
        .options(joinedload(Player.team))
        .where(Player.id == player_id)
    )
    player = db.scalars(statement).one_or_none()
    if player is None:
        raise SportsRecordNotFound("Player", player_id)

    return player


def list_player_game_stats(db: Session, player_id: int) -> list[PlayerGameStat]:
    statement = (
        select(PlayerGameStat)
        .join(PlayerGameStat.game)
        .options(joinedload(PlayerGameStat.game), joinedload(PlayerGameStat.player))
        .where(PlayerGameStat.player_id == player_id)
        .order_by(Game.game_date.desc(), Game.id.desc())
    )
    return list(db.scalars(statement).all())


def list_games(db: Session) -> list[Game]:
    statement = (
        select(Game)
        .options(joinedload(Game.home_team), joinedload(Game.away_team))
        .order_by(Game.game_date, Game.id)
    )
    return list(db.scalars(statement).all())


def get_game(db: Session, game_id: int) -> Game:
    statement = (
        select(Game)
        .options(
            joinedload(Game.home_team),
            joinedload(Game.away_team),
            selectinload(Game.player_stats)
            .joinedload(PlayerGameStat.player)
            .joinedload(Player.team),
        )
        .where(Game.id == game_id)
    )
    game = db.scalars(statement).one_or_none()
    if game is None:
        raise SportsRecordNotFound("Game", game_id)

    game.player_stats.sort(
        key=lambda stat: (
            _stat_team_id(stat) is None,
            _stat_team_id(stat) or 0,
            stat.player.last_name,
            stat.player_id,
        )
    )
    return game


def _stat_team_id(stat: PlayerGameStat) -> int | None:
    return stat.team_id if stat.team_id is not None else stat.player.team_id
