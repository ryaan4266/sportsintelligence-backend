from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Game, Player, PlayerGameStat, Team


class DemoSeedConflictError(RuntimeError):
    """The demo seed was pointed at a database containing provider data."""


def ensure_demo_seed_safe(db: Session) -> None:
    """Fail before writes when real/provider-backed sports data is present."""
    provider_records = (
        db.scalar(select(Team.id).where(Team.provider.is_not(None)).limit(1)),
        db.scalar(select(Player.id).where(Player.provider.is_not(None)).limit(1)),
        db.scalar(select(Game.id).where(Game.provider.is_not(None)).limit(1)),
    )
    if any(record_id is not None for record_id in provider_records):
        raise DemoSeedConflictError(
            "Refusing to seed fictional demo data into a database containing "
            "provider-backed sports records. Use an isolated empty database."
        )


TEAMS = [
    {
        "name": "Comets",
        "city": "Brooklyn",
        "abbreviation": "BKC",
        "conference": "Eastern",
        "division": "Atlantic",
    },
    {
        "name": "Founders",
        "city": "Philadelphia",
        "abbreviation": "PHF",
        "conference": "Eastern",
        "division": "Atlantic",
    },
    {
        "name": "Skyliners",
        "city": "Chicago",
        "abbreviation": "CHS",
        "conference": "Eastern",
        "division": "Central",
    },
    {
        "name": "Copperheads",
        "city": "Phoenix",
        "abbreviation": "PHX",
        "conference": "Western",
        "division": "Pacific",
    },
    {
        "name": "Summit",
        "city": "Denver",
        "abbreviation": "DNS",
        "conference": "Western",
        "division": "Northwest",
    },
    {
        "name": "Navigators",
        "city": "Seattle",
        "abbreviation": "SEN",
        "conference": "Western",
        "division": "Northwest",
    },
]

PLAYERS_BY_TEAM = {
    "BKC": [
        ("Miles", "Carter", "PG", 3),
        ("Andre", "Brooks", "SG", 7),
        ("Theo", "Lang", "SF", 12),
        ("Marcus", "Wynn", "PF", 21),
        ("Elijah", "Stone", "C", 44),
        ("Nolan", "Reed", "G", 1),
        ("Isaiah", "Vale", "F", 18),
        ("Caleb", "Ross", "C", 32),
    ],
    "PHF": [
        ("Jonah", "Price", "PG", 5),
        ("Darius", "Cole", "SG", 9),
        ("Micah", "Fields", "SF", 14),
        ("Aaron", "Bell", "PF", 24),
        ("Silas", "Grant", "C", 40),
        ("Malik", "Dunn", "G", 2),
        ("Wesley", "Hart", "F", 19),
        ("Owen", "Nash", "C", 35),
    ],
    "CHS": [
        ("Evan", "Miles", "PG", 4),
        ("Rafael", "King", "SG", 11),
        ("Bryce", "Porter", "SF", 15),
        ("Gavin", "Hayes", "PF", 25),
        ("Tobias", "Lane", "C", 42),
        ("Julian", "West", "G", 6),
        ("Cameron", "Moore", "F", 20),
        ("Dominic", "Gray", "C", 33),
    ],
    "PHX": [
        ("Seth", "Walker", "PG", 8),
        ("Amir", "Hughes", "SG", 13),
        ("Kellan", "Sharp", "SF", 16),
        ("Trevor", "Banks", "PF", 27),
        ("Bennett", "Fox", "C", 45),
        ("Noah", "Pierce", "G", 0),
        ("Jalen", "Cross", "F", 22),
        ("Victor", "Dean", "C", 34),
    ],
    "DNS": [
        ("Mateo", "Rivera", "PG", 10),
        ("Luca", "Bishop", "SG", 17),
        ("Finn", "Ellis", "SF", 23),
        ("Roman", "Knight", "PF", 31),
        ("Elias", "Ford", "C", 50),
        ("Kai", "Mason", "G", 6),
        ("Asher", "Blake", "F", 26),
        ("Zane", "Coleman", "C", 38),
    ],
    "SEN": [
        ("Arlo", "Foster", "PG", 2),
        ("Dante", "Sloan", "SG", 18),
        ("Quinn", "Murray", "SF", 28),
        ("Leon", "Parks", "PF", 30),
        ("Oscar", "Tate", "C", 55),
        ("Kobe", "Saunders", "G", 12),
        ("Reid", "Bennett", "F", 24),
        ("Milo", "Waters", "C", 41),
    ],
}

GAMES = [
    ("BKC", "PHF", datetime(2026, 1, 12, 0, 30, tzinfo=timezone.utc), "completed", 112, 107),
    ("CHS", "BKC", datetime(2026, 1, 15, 1, 0, tzinfo=timezone.utc), "completed", 98, 104),
    ("DNS", "SEN", datetime(2026, 1, 18, 2, 0, tzinfo=timezone.utc), "completed", 121, 116),
    ("PHX", "DNS", datetime(2026, 1, 22, 2, 30, tzinfo=timezone.utc), "completed", 109, 113),
    ("PHF", "CHS", datetime(2026, 2, 5, 0, 0, tzinfo=timezone.utc), "scheduled", None, None),
    ("SEN", "PHX", datetime(2026, 2, 8, 3, 0, tzinfo=timezone.utc), "scheduled", None, None),
]


def game_date_key(game_date: datetime) -> datetime:
    return game_date.replace(tzinfo=None)


def upsert_teams(db: Session) -> dict[str, Team]:
    teams_by_abbreviation = {
        team.abbreviation: team for team in db.scalars(select(Team)).all()
    }
    for team_data in TEAMS:
        abbreviation = team_data["abbreviation"]
        team = teams_by_abbreviation.get(abbreviation)
        if team is None:
            team = Team(**team_data)
            db.add(team)
            teams_by_abbreviation[abbreviation] = team
        else:
            if team.provider is not None or team.external_id is not None:
                raise DemoSeedConflictError(
                    f"Refusing to replace provider-backed team {abbreviation}."
                )
            for key, value in team_data.items():
                setattr(team, key, value)
    db.flush()
    return teams_by_abbreviation


def upsert_players(db: Session, teams_by_abbreviation: dict[str, Team]) -> dict[tuple[str, int], Player]:
    players_by_team_jersey = {
        (player.team.abbreviation, player.jersey_number): player
        for player in db.scalars(select(Player).join(Player.team)).all()
    }
    for abbreviation, players in PLAYERS_BY_TEAM.items():
        team = teams_by_abbreviation[abbreviation]
        for first_name, last_name, position, jersey_number in players:
            key = (abbreviation, jersey_number)
            player = players_by_team_jersey.get(key)
            if player is None:
                player = Player(
                    team_id=team.id,
                    first_name=first_name,
                    last_name=last_name,
                    position=position,
                    jersey_number=jersey_number,
                )
                db.add(player)
                players_by_team_jersey[key] = player
            else:
                if player.provider is not None or player.external_id is not None:
                    raise DemoSeedConflictError(
                        "Refusing to replace a provider-backed player with demo data."
                    )
                player.team_id = team.id
                player.first_name = first_name
                player.last_name = last_name
                player.position = position
    db.flush()
    return players_by_team_jersey


def upsert_games(db: Session, teams_by_abbreviation: dict[str, Team]) -> list[Game]:
    games_by_matchup_date = {
        (game.home_team_id, game.away_team_id, game_date_key(game.game_date)): game
        for game in db.scalars(select(Game)).all()
    }
    seeded_games: list[Game] = []
    for home_abbreviation, away_abbreviation, game_date, status, home_score, away_score in GAMES:
        home_team = teams_by_abbreviation[home_abbreviation]
        away_team = teams_by_abbreviation[away_abbreviation]
        key = (home_team.id, away_team.id, game_date_key(game_date))
        game = games_by_matchup_date.get(key)
        if game is None:
            game = Game(
                home_team_id=home_team.id,
                away_team_id=away_team.id,
                game_date=game_date,
                status=status,
                home_score=home_score,
                away_score=away_score,
            )
            db.add(game)
            games_by_matchup_date[key] = game
        else:
            if game.provider is not None or game.external_id is not None:
                raise DemoSeedConflictError(
                    "Refusing to replace a provider-backed game with demo data."
                )
            game.status = status
            game.home_score = home_score
            game.away_score = away_score
        seeded_games.append(game)
    db.flush()
    return seeded_games


def upsert_stats(db: Session, games: list[Game]) -> int:
    stats_by_player_game = {
        (stat.player_id, stat.game_id): stat
        for stat in db.scalars(select(PlayerGameStat)).all()
    }
    created_or_updated = 0
    for game in games:
        if game.status != "completed":
            continue

        participating_players = sorted(
            [*game.home_team.players[:6], *game.away_team.players[:6]],
            key=lambda player: (player.team_id, player.jersey_number),
        )
        for index, player in enumerate(participating_players):
            key = (player.id, game.id)
            points = 8 + ((index * 5 + game.id) % 24)
            rebounds = 2 + ((index * 3 + game.id) % 10)
            assists = 1 + ((index * 4 + game.id) % 9)
            stat = stats_by_player_game.get(key)
            if stat is None:
                stat = PlayerGameStat(
                    player_id=player.id,
                    game_id=game.id,
                    team_id=player.team_id,
                )
                db.add(stat)
                stats_by_player_game[key] = stat
            stat.team_id = player.team_id
            stat.points = points
            stat.rebounds = rebounds
            stat.assists = assists
            stat.steals = (index + game.id) % 4
            stat.blocks = (index * 2 + game.id) % 3
            stat.turnovers = (index + 2) % 5
            stat.minutes = Decimal("18.5") + Decimal(index % 6) * Decimal("3.25")
            created_or_updated += 1
    db.flush()
    return created_or_updated


def seed() -> None:
    with SessionLocal() as db:
        ensure_demo_seed_safe(db)
        teams_by_abbreviation = upsert_teams(db)
        players_by_team_jersey = upsert_players(db, teams_by_abbreviation)
        games = upsert_games(db, teams_by_abbreviation)
        stat_count = upsert_stats(db, games)
        db.commit()

    print(
        "Seeded sports data: "
        f"{len(teams_by_abbreviation)} teams, "
        f"{len(players_by_team_jersey)} players, "
        f"{len(games)} games, "
        f"{stat_count} completed-game stat lines."
    )


if __name__ == "__main__":
    seed()
