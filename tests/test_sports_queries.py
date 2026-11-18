import pytest
from sqlalchemy.orm import Session

from app.queries import (
    SportsRecordNotFound,
    get_game,
    get_player,
    get_team,
    list_games,
    list_players,
    list_teams,
)


def test_list_teams_applies_deterministic_ordering(db_session: Session) -> None:
    teams = list_teams(db_session)

    assert [team.abbreviation for team in teams] == ["BKC", "DNS"]


def test_get_team_loads_players_in_response_order(db_session: Session) -> None:
    team = get_team(db_session, 1)

    assert [player.last_name for player in team.players] == ["Carter"]


def test_list_players_loads_team_summary_data(db_session: Session) -> None:
    page = list_players(db_session)

    assert page.items[0].team.abbreviation == "BKC"
    assert page.total == 2


def test_get_player_loads_team(db_session: Session) -> None:
    player = get_player(db_session, 1)

    assert player.team.city == "Brooklyn"


def test_player_lists_and_team_rosters_hide_inactive_players(
    db_session: Session,
) -> None:
    player = get_player(db_session, 1)
    player.is_active = False
    player.activity_status = "verified_inactive"
    db_session.commit()
    db_session.expire_all()

    page = list_players(db_session)
    assert [item.id for item in page.items] == [1, 2]
    assert page.items[0].is_active is False
    assert get_team(db_session, 1).players == []
    assert get_player(db_session, 1).last_name == "Carter"


def test_list_games_loads_teams_and_orders_by_date(db_session: Session) -> None:
    games = list_games(db_session)

    assert [game.status for game in games] == ["completed", "scheduled"]
    assert games[0].home_team.abbreviation == "BKC"
    assert games[1].home_score is None


def test_get_game_loads_stat_lines_with_players(db_session: Session) -> None:
    game = get_game(db_session, 1)

    assert game.player_stats[0].points == 24
    assert game.player_stats[0].player.last_name == "Carter"


@pytest.mark.parametrize(
    ("lookup", "entity_name"),
    [
        (get_team, "Team"),
        (get_player, "Player"),
        (get_game, "Game"),
    ],
)
def test_detail_queries_raise_domain_not_found(
    db_session: Session,
    lookup,
    entity_name: str,
) -> None:
    with pytest.raises(SportsRecordNotFound, match=f"{entity_name} 999 not found"):
        lookup(db_session, 999)
