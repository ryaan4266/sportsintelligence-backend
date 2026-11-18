from collections.abc import Callable
from datetime import date, datetime, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Game, Player, PlayerGameStat, Team
from app.providers.nba.balldontlie import (
    BalldontlieProvider,
    NBAProviderError,
)
from app.providers.nba.types import (
    ProviderActivePlayerSnapshot,
    ProviderGame,
    ProviderPlayer,
    ProviderPlayerCatalog,
    ProviderPlayerGameStat,
    ProviderTeam,
)
from app.services.analytics_service import get_game_analytics
from app.services.nba_sync_service import NBASyncError, NBASyncService, SyncResult


class FakeNBAProvider:
    name = "test-provider"

    def __init__(self) -> None:
        self.player_snapshot_verified = True
        self.teams = [
            ProviderTeam("10", "GSW", "Golden State", "Warriors", "West", "Pacific"),
            ProviderTeam("20", "BOS", "Boston", "Celtics", "East", "Atlantic"),
        ]
        self.players = [
            ProviderPlayer("115", "Stephen", "Curry", "G", 30, "10"),
            ProviderPlayer("116", "Free", "Agent", "N/A", None, None),
        ]
        self.games = [
            ProviderGame(
                "900",
                "10",
                "20",
                None,
                None,
                datetime(2026, 1, 2, 0, 30, tzinfo=timezone.utc),
                "scheduled",
            )
        ]
        self.stats = [
            ProviderPlayerGameStat(
                "115", "900", "10", 23, 7, 8, 1, 0, 2, Decimal("30.50")
            )
        ]

    def get_teams(self):
        return self.teams

    def get_active_players(self):
        return ProviderActivePlayerSnapshot(
            tuple(self.players),
            verified_complete=self.player_snapshot_verified,
        )

    def get_players(self):
        return ProviderPlayerCatalog(tuple(self.players))

    def get_games(self, _start_date, _end_date):
        return self.games

    def get_player_game_stats(self, _start_date, _end_date):
        return self.stats

    def close(self) -> None:
        pass


def test_team_sync_is_idempotent_and_updates(db_session: Session) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)

    first = service.sync_teams(db_session)
    second = service.sync_teams(db_session)
    provider.teams[0] = ProviderTeam(
        "10", "GSW", "San Francisco", "Warriors", "West", "Pacific"
    )
    third = service.sync_teams(db_session)

    assert (first.created, first.updated, first.skipped) == (2, 0, 0)
    assert (second.created, second.updated, second.skipped) == (0, 0, 2)
    assert (third.created, third.updated, third.skipped) == (0, 1, 1)
    teams = db_session.scalars(
        select(Team).where(Team.provider == provider.name)
    ).all()
    assert len(teams) == 2
    synced_team = next(team for team in teams if team.external_id == "10")
    assert synced_team.city == "San Francisco"


def test_team_sync_persists_only_the_30_current_nba_franchises(
    db_session: Session,
) -> None:
    expected_abbreviations = {
        "ATL", "BOS", "BKN", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GSW",
        "HOU", "IND", "LAC", "LAL", "MEM", "MIA", "MIL", "MIN", "NOP", "NYK",
        "OKC", "ORL", "PHI", "PHX", "POR", "SAC", "SAS", "TOR", "UTA", "WAS",
    }
    provider = FakeNBAProvider()
    provider.teams = [
        _provider_team(abbreviation, str(index))
        for index, abbreviation in enumerate(sorted(expected_abbreviations), start=1)
    ] + [
        _provider_team("CNS", "international-1"),
        _provider_team("LON", "exhibition-1"),
        _provider_team("MRA", "historical-1"),
    ]

    result = NBASyncService(provider).sync_teams(db_session)

    synced = db_session.scalars(
        select(Team).where(Team.provider == provider.name)
    ).all()
    assert {team.abbreviation for team in synced} == expected_abbreviations
    assert len(synced) == 30
    assert (result.created, result.updated, result.skipped) == (30, 0, 3)


def test_team_sync_adopts_matching_legacy_team_and_remains_idempotent(
    db_session: Session,
) -> None:
    legacy_team = Team(
        name="Legacy Suns",
        city="Demo Phoenix",
        abbreviation="PHX",
        conference="Demo",
        division="Demo",
    )
    db_session.add(legacy_team)
    db_session.commit()
    legacy_id = legacy_team.id
    provider = FakeNBAProvider()
    provider.teams = [
        ProviderTeam("23", "PHX", "Phoenix", "Suns", "West", "Pacific")
    ]
    service = NBASyncService(provider)

    first = service.sync_teams(db_session)
    second = service.sync_teams(db_session)
    db_session.expire_all()

    adopted = db_session.scalar(select(Team).where(Team.abbreviation == "PHX"))
    assert adopted.id == legacy_id
    assert adopted.provider == provider.name
    assert adopted.external_id == "23"
    assert (adopted.city, adopted.name) == ("Phoenix", "Suns")
    assert (adopted.conference, adopted.division) == ("West", "Pacific")
    assert (first.created, first.updated, first.skipped) == (0, 1, 0)
    assert (second.created, second.updated, second.skipped) == (0, 0, 1)


def test_team_abbreviation_owned_by_another_provider_fails_and_rolls_back(
    db_session: Session,
) -> None:
    owned_team = Team(
        name="Existing Suns",
        city="Phoenix",
        abbreviation="PHX",
        conference="West",
        division="Pacific",
        provider="other-provider",
        external_id="other-23",
    )
    db_session.add(owned_team)
    db_session.commit()
    provider = FakeNBAProvider()
    provider.teams = [
        _provider_team("ATL", "1"),
        ProviderTeam("23", "PHX", "Changed", "Name", "East", "Atlantic"),
    ]

    with pytest.raises(NBASyncError, match="PHX.*already owned by other-provider"):
        NBASyncService(provider).sync_teams(db_session)

    db_session.expire_all()
    assert db_session.scalars(
        select(Team).where(Team.provider == provider.name)
    ).all() == []
    unchanged = db_session.get(Team, owned_team.id)
    assert unchanged.provider == "other-provider"
    assert unchanged.external_id == "other-23"
    assert (unchanged.city, unchanged.name) == ("Phoenix", "Existing Suns")


def test_team_sync_ignores_only_non_nba_teams(db_session: Session) -> None:
    provider = FakeNBAProvider()
    provider.teams = [
        _provider_team("CNS", "international-1"),
        _provider_team("LON", "exhibition-1"),
    ]

    result = NBASyncService(provider).sync_teams(db_session)

    assert result == SyncResult(skipped=2)
    assert db_session.scalars(
        select(Team).where(Team.provider == provider.name)
    ).all() == []


def test_generic_team_sync_still_rejects_duplicate_current_abbreviations(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    provider.teams = [
        ProviderTeam("23", "PHX", "Phoenix", "Suns", "West", "Pacific"),
        ProviderTeam("923", "PHX", "Old Phoenix", "Suns", "West", "Pacific"),
    ]

    with pytest.raises(NBASyncError, match="duplicate current-team abbreviations"):
        NBASyncService(provider).sync_teams(db_session)

    assert db_session.scalars(
        select(Team).where(Team.provider == provider.name)
    ).all() == []


def test_verified_active_player_sync_handles_inactivation(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)

    first = service.sync_active_players(db_session)
    second = service.sync_active_players(db_session)
    provider.players = [ProviderPlayer("115", "Stephen", "Curry", "G", None, "20")]
    third = service.sync_active_players(db_session)

    assert (first.created, first.updated, first.skipped) == (2, 0, 0)
    assert (second.created, second.updated, second.skipped) == (0, 0, 2)
    assert (third.created, third.updated) == (0, 2)
    players = {
        player.external_id: player
        for player in db_session.scalars(
            select(Player).where(Player.provider == provider.name)
        )
    }
    assert players["115"].team.external_id == "20"
    assert players["115"].jersey_number is None
    assert players["116"].team_id is None
    assert players["116"].is_active is False
    assert players["115"].activity_status == "verified_active"
    assert players["116"].activity_status == "verified_inactive"
    provider_teams = db_session.scalars(
        select(Team).where(Team.provider == provider.name)
    ).all()
    assert all(team.roster_verified_at is not None for team in provider_teams)


def test_player_catalog_updates_without_inactivating_omissions(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    service.sync_active_players(db_session)
    original_ids = {
        player.external_id: player.id
        for player in db_session.scalars(
            select(Player).where(Player.provider == provider.name)
        )
    }
    provider.players = [
        ProviderPlayer("115", "Stephen", "Curry", "G", None, "20"),
        ProviderPlayer("117", "Catalog", "Free Agent", "N/A", None, None),
    ]

    first = service.sync_players(db_session)
    second = service.sync_players(db_session)
    players = {
        player.external_id: player
        for player in db_session.scalars(
            select(Player).where(Player.provider == provider.name)
        )
    }

    assert (first.created, first.updated, first.skipped) == (1, 1, 0)
    assert (second.created, second.updated, second.skipped) == (0, 0, 2)
    assert players["115"].id == original_ids["115"]
    assert players["115"].team.external_id == "20"
    assert players["115"].jersey_number is None
    assert players["115"].is_active is True
    assert players["116"].id == original_ids["116"]
    assert players["116"].is_active is True
    assert players["117"].team_id is None
    assert players["117"].jersey_number is None
    assert players["117"].is_active is False
    assert players["117"].activity_status == "unverified"


def test_player_sync_skips_unnamed_records_and_accepts_single_names(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    provider.players = [
        ProviderPlayer("empty", "", "", "N/A", None, "10"),
        ProviderPlayer("whitespace", " \t", "\n ", "N/A", None, "10"),
        ProviderPlayer("single", "Nene", "", "F", None, "10"),
    ]

    result = service.sync_players(db_session)

    synced = db_session.scalars(
        select(Player).where(Player.provider == provider.name)
    ).all()
    assert result == SyncResult(created=1, skipped=2)
    assert [(player.external_id, player.first_name, player.last_name) for player in synced] == [
        ("single", "Nene", "")
    ]


def test_player_sync_preserves_existing_names_when_provider_fields_are_empty(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    service.sync_players(db_session)

    provider.players = [
        ProviderPlayer("115", "   ", "Curry", "G", None, "10")
    ]
    first_update = service.sync_players(db_session)
    provider.players = [
        ProviderPlayer("115", "Stephen", "\t", "G", 31, "10")
    ]
    second_update = service.sync_players(db_session)

    player = db_session.scalar(
        select(Player).where(
            Player.provider == provider.name,
            Player.external_id == "115",
        )
    )
    assert first_update == SyncResult(updated=1)
    assert second_update == SyncResult(updated=1)
    assert (player.first_name, player.last_name) == ("Stephen", "Curry")
    assert player.jersey_number == 31


def test_player_catalog_skips_unknown_team_without_creating_teams(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    team_count = len(db_session.scalars(select(Team)).all())
    provider.players = [
        ProviderPlayer("999", "Unknown", "Team", "G", 1, "not-current")
    ]

    result = service.sync_players(db_session)

    assert result == SyncResult(skipped=1)
    assert len(db_session.scalars(select(Team)).all()) == team_count
    assert db_session.scalar(
        select(Player).where(Player.external_id == "999")
    ) is None


def test_game_and_stat_sync_are_idempotent_and_update(db_session: Session) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    service.sync_active_players(db_session)

    first_game = service.sync_games(db_session, date(2026, 1, 1), date(2026, 1, 2))
    second_game = service.sync_games(db_session, date(2026, 1, 1), date(2026, 1, 2))
    provider.games[0] = ProviderGame(
        "900",
        "10",
        "20",
        112,
        108,
        datetime(2026, 1, 2, 0, 30, tzinfo=timezone.utc),
        "completed",
    )
    updated_game = service.sync_games(
        db_session, date(2026, 1, 1), date(2026, 1, 2)
    )

    first_stat = service.sync_game_stats(
        db_session, date(2026, 1, 1), date(2026, 1, 2)
    )
    second_stat = service.sync_game_stats(
        db_session, date(2026, 1, 1), date(2026, 1, 2)
    )
    provider.stats[0] = ProviderPlayerGameStat(
        "115", "900", "10", 31, 7, 8, 1, 0, 2, Decimal("34.00")
    )
    updated_stat = service.sync_game_stats(
        db_session, date(2026, 1, 1), date(2026, 1, 2)
    )

    assert (first_game.created, second_game.skipped, updated_game.updated) == (1, 1, 1)
    assert (first_stat.created, second_stat.skipped, updated_stat.updated) == (1, 1, 1)
    assert db_session.scalar(
        select(Game).where(Game.provider == provider.name)
    ).status == "completed"
    stats = db_session.scalars(select(PlayerGameStat)).all()
    provider_stats = [stat for stat in stats if stat.game.provider == provider.name]
    assert len(provider_stats) == 1
    assert provider_stats[0].points == 31

    player = db_session.scalar(
        select(Player).where(Player.external_id == "115")
    )
    player.team_id = db_session.scalar(
        select(Team.id).where(Team.external_id == "20")
    )
    db_session.commit()
    assert get_game_analytics(db_session, provider_stats[0].game_id).top_scorer.team_id == (
        provider_stats[0].team_id
    )


def test_sync_skips_records_with_unresolved_dependencies(db_session: Session) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)

    assert service.sync_players(db_session).skipped == 1
    assert service.sync_games(db_session, date(2026, 1, 1), date(2026, 1, 1)).skipped == 1
    assert (
        service.sync_game_stats(db_session, date(2026, 1, 1), date(2026, 1, 1)).skipped
        == 1
    )


def test_empty_player_response_cannot_deactivate_rosters(db_session: Session) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    service.sync_active_players(db_session)
    provider.players = []

    with pytest.raises(NBASyncError, match="empty player response"):
        service.sync_active_players(db_session)

    assert all(
        player.is_active
        for player in db_session.scalars(
            select(Player).where(Player.provider == provider.name)
        )
    )


def test_unverified_nonempty_snapshot_cannot_deactivate_rosters(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    service.sync_active_players(db_session)
    provider.players = provider.players[:1]
    provider.player_snapshot_verified = False

    with pytest.raises(NBASyncError, match="unverified player snapshot"):
        service.sync_active_players(db_session)

    assert all(
        player.is_active
        for player in db_session.scalars(
            select(Player).where(Player.provider == provider.name)
        )
    )


def test_complete_multipage_roster_allows_inactivation_and_is_idempotent(
    db_session: Session,
) -> None:
    _seed_balldontlie_roster(db_session)
    provider = _balldontlie_provider(_complete_roster_handler)
    service = NBASyncService(provider)

    first = service.sync_active_players(db_session)
    second = service.sync_active_players(db_session)

    players = {
        player.external_id: player
        for player in db_session.scalars(
            select(Player).where(Player.provider == provider.name)
        )
    }
    assert (first.created, first.updated, first.skipped) == (1, 1, 1)
    assert (second.created, second.updated, second.skipped) == (0, 0, 2)
    assert players["115"].is_active is True
    assert players["116"].is_active is False
    assert players["117"].is_active is True


@pytest.mark.parametrize(
    "failure",
    [
        "missing-metadata",
        "truncated",
        "later-network",
        "repeated-cursor",
        "invalid-cursor",
    ],
)
def test_unverified_provider_retrieval_never_persists_or_deactivates(
    db_session: Session,
    failure: str,
) -> None:
    _seed_balldontlie_roster(db_session)
    before = _roster_state(db_session)
    provider = _balldontlie_provider(_failing_roster_handler(failure))

    with pytest.raises(NBAProviderError):
        NBASyncService(provider).sync_active_players(db_session)

    assert _roster_state(db_session) == before


@pytest.mark.parametrize(
    "failure",
    [
        "missing-metadata",
        "truncated",
        "later-network",
        "repeated-cursor",
        "invalid-cursor",
    ],
)
def test_incomplete_player_catalog_does_not_persist_partial_results(
    db_session: Session,
    failure: str,
) -> None:
    _seed_balldontlie_roster(db_session)
    before = _roster_state(db_session)
    provider = _balldontlie_provider(_failing_roster_handler(failure))

    with pytest.raises(NBAProviderError):
        NBASyncService(provider).sync_players(db_session)

    assert _roster_state(db_session) == before


def test_rate_limit_exhaustion_does_not_persist_partial_player_catalog(
    db_session: Session,
) -> None:
    _seed_balldontlie_roster(db_session)
    before = _roster_state(db_session)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        if request.url.params.get("cursor") is None:
            return httpx.Response(
                200,
                json={
                    "data": [_raw_player(115, "Changed", "Name")],
                    "meta": {"next_cursor": 115, "per_page": 100},
                },
            )
        return httpx.Response(429, headers={"Retry-After": "invalid"})

    provider = _balldontlie_provider(handler)
    provider._sleep = lambda _: None

    with pytest.raises(NBAProviderError, match="after 3 retries"):
        NBASyncService(provider).sync_players(db_session)

    assert requests == 5
    assert _roster_state(db_session) == before


def test_late_malformed_player_page_does_not_persist_partial_catalog(
    db_session: Session,
) -> None:
    _seed_balldontlie_roster(db_session)
    before = _roster_state(db_session)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("cursor") is None:
            return httpx.Response(
                200,
                json={
                    "data": [_raw_player(115, "Changed", "Name")],
                    "meta": {"next_cursor": 115, "per_page": 100},
                },
            )
        malformed = _raw_player(117, "Invalid", "Player")
        malformed["first_name"] = None
        return httpx.Response(
            200,
            json={
                "data": [malformed],
                "meta": {"next_cursor": None, "per_page": 100},
            },
        )

    with pytest.raises(
        NBAProviderError,
        match=r"page=2.*record_index=0.*external_player_id=117.*field=first_name",
    ):
        NBASyncService(_balldontlie_provider(handler)).sync_players(db_session)

    assert _roster_state(db_session) == before


def test_player_catalog_rolls_back_atomically_on_constraint_failure(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    provider.players = [
        ProviderPlayer("117", "Valid", "Player", "G", 1, "10"),
        ProviderPlayer(
            "118",
            None,  # type: ignore[arg-type] - exercises the database NOT NULL guard.
            "Invalid",
            "G",
            2,
            "10",
        ),
    ]

    with pytest.raises(IntegrityError):
        service.sync_players(db_session)

    assert db_session.scalars(
        select(Player).where(Player.provider == provider.name)
    ).all() == []


def test_resource_sync_rolls_back_atomically_on_constraint_failure(
    db_session: Session,
) -> None:
    provider = FakeNBAProvider()
    provider.teams = [
        ProviderTeam("10", "ATL", "First", "Team", "East", "Southeast"),
        ProviderTeam(
            "20",
            "BOS",
            None,  # type: ignore[arg-type] - exercises the database NOT NULL guard.
            "Team",
            "East",
            "Atlantic",
        ),
    ]

    with pytest.raises(IntegrityError):
        NBASyncService(provider).sync_teams(db_session)

    assert db_session.scalars(
        select(Team).where(Team.provider == provider.name)
    ).all() == []


@pytest.mark.parametrize(
    ("start_date", "end_date"),
    [
        (date(2026, 2, 1), date(2026, 1, 1)),
        (date(2026, 1, 1), date(2026, 2, 1)),
    ],
)
def test_game_sync_rejects_unsafe_date_ranges(
    db_session: Session,
    start_date: date,
    end_date: date,
) -> None:
    with pytest.raises(NBASyncError, match="date range|end date"):
        NBASyncService(FakeNBAProvider()).sync_games(db_session, start_date, end_date)


def _seed_balldontlie_roster(db_session: Session) -> None:
    provider = FakeNBAProvider()
    provider.name = "balldontlie"
    service = NBASyncService(provider)
    service.sync_teams(db_session)
    service.sync_active_players(db_session)


def _provider_team(abbreviation: str, external_id: str) -> ProviderTeam:
    return ProviderTeam(
        external_id,
        abbreviation,
        f"City {abbreviation}",
        f"Team {abbreviation}",
        "Conference",
        "Division",
    )


def _balldontlie_provider(
    handler: Callable[[httpx.Request], httpx.Response],
) -> BalldontlieProvider:
    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="https://provider.test",
    )
    return BalldontlieProvider("test-secret", client=client)


def _raw_player(player_id: int, first_name: str, last_name: str) -> dict[str, object]:
    return {
        "id": player_id,
        "first_name": first_name,
        "last_name": last_name,
        "position": "G",
        "jersey_number": "30",
        "team": {
            "id": 10,
            "conference": "West",
            "division": "Pacific",
            "city": "Golden State",
            "name": "Warriors",
            "abbreviation": "GSW",
        },
    }


def _complete_roster_handler(request: httpx.Request) -> httpx.Response:
    if request.url.params.get("cursor") is None:
        return httpx.Response(
            200,
            json={
                "data": [_raw_player(115, "Stephen", "Curry")],
                "meta": {"next_cursor": 115, "per_page": 100},
            },
        )
    return httpx.Response(
        200,
        json={
            "data": [_raw_player(117, "New", "Player")],
            "meta": {"next_cursor": None, "per_page": 100},
        },
    )


def _failing_roster_handler(
    failure: str,
) -> Callable[[httpx.Request], httpx.Response]:
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        player = _raw_player(115, "Changed", "Name")
        if failure == "missing-metadata":
            return httpx.Response(200, json={"data": [player]})
        if failure == "truncated":
            return httpx.Response(
                200,
                json={"data": [player], "meta": {"next_cursor": None}},
            )
        if failure == "invalid-cursor":
            return httpx.Response(
                200,
                json={
                    "data": [player],
                    "meta": {"next_cursor": 0, "per_page": 100},
                },
            )
        if failure == "later-network" and requests > 1:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(
            200,
            json={
                "data": [player],
                "meta": {"next_cursor": 115, "per_page": 100},
            },
        )

    return handler


def _roster_state(db_session: Session) -> list[tuple[object, ...]]:
    players = db_session.scalars(
        select(Player)
        .where(Player.provider == "balldontlie")
        .order_by(Player.external_id)
    ).all()
    return [
        (
            player.external_id,
            player.first_name,
            player.last_name,
            player.team_id,
            player.jersey_number,
            player.is_active,
        )
        for player in players
    ]
