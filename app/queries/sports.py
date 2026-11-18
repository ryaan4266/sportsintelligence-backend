from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload, with_loader_criteria

from app.models import Game, Player, PlayerGameStat, Team


class SportsRecordNotFound(LookupError):
    def __init__(self, entity_name: str, entity_id: int) -> None:
        self.entity_name = entity_name
        self.entity_id = entity_id
        super().__init__(f"{entity_name} {entity_id} not found")


@dataclass(frozen=True, slots=True)
class PlayerPage:
    items: list[Player]
    total: int


def list_teams(db: Session) -> list[Team]:
    statement = select(Team).order_by(Team.city, Team.name)
    return list(db.scalars(statement).all())


def get_team(db: Session, team_id: int) -> Team:
    statement = (
        select(Team)
        .options(
            selectinload(Team.players),
            with_loader_criteria(Player, Player.activity_status == "verified_active"),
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


def list_players(
    db: Session,
    *,
    limit: int = 50,
    offset: int = 0,
    search: str | None = None,
    team_id: int | None = None,
) -> PlayerPage:
    has_usable_name = or_(
        func.length(_without_common_whitespace(Player.first_name)) > 0,
        func.length(_without_common_whitespace(Player.last_name)) > 0,
    )
    filters = [
        Player.provider.is_not(None),
        Player.external_id.is_not(None),
        has_usable_name,
    ]
    normalized_search = search.strip() if search is not None else ""
    if normalized_search:
        escaped_search = (
            normalized_search.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped_search}%"
        full_name = Player.first_name + " " + Player.last_name
        filters.append(
            or_(
                Player.first_name.ilike(pattern, escape="\\"),
                Player.last_name.ilike(pattern, escape="\\"),
                full_name.ilike(pattern, escape="\\"),
            )
        )
    if team_id is not None:
        filters.append(Player.team_id == team_id)

    statement = (
        select(Player)
        .options(joinedload(Player.team))
        .where(*filters)
        .order_by(Player.last_name, Player.first_name, Player.id)
        .limit(limit)
        .offset(offset)
    )
    total_statement = select(func.count()).select_from(Player).where(*filters)
    return PlayerPage(
        items=list(db.scalars(statement).all()),
        total=db.scalar(total_statement) or 0,
    )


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


def list_games_between(
    db: Session,
    *,
    start_at: datetime,
    end_at: datetime,
) -> list[Game]:
    statement = (
        select(Game)
        .options(joinedload(Game.home_team), joinedload(Game.away_team))
        .where(Game.game_date >= start_at, Game.game_date < end_at)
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


def _without_common_whitespace(value):
    expression = value
    for whitespace in (" ", "\t", "\n", "\r", "\f", "\v", "\u00a0"):
        expression = func.replace(expression, whitespace, "")
    return expression
