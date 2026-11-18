from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.providers.nba.balldontlie import NBAProviderUnavailableError
from app.providers.nba.types import ProviderGame, ProviderTeam
from app.services.game_centre_service import (
    GameCentreService,
    get_game_centre_service,
    nba_season_start_year,
    toronto_today,
    utc_bounds_for_local_date,
)


HOME = ProviderTeam("10", "TOR", "Toronto", "Raptors", "East", "Atlantic")
AWAY = ProviderTeam("20", "BOS", "Boston", "Celtics", "East", "Atlantic")


class FakeGameProvider:
    name = "balldontlie"

    def __init__(self, games: list[ProviderGame]) -> None:
        self.games = games
        self.calls: list[tuple[date, date, int | None]] = []
        self.error: Exception | None = None
        self.closed = False

    def get_games(
        self,
        start_date: date,
        end_date: date,
        *,
        season: int | None = None,
    ) -> list[ProviderGame]:
        self.calls.append((start_date, end_date, season))
        if self.error is not None:
            raise self.error
        return self.games

    def close(self) -> None:
        self.closed = True


def game(
    external_id: str,
    tipoff: datetime,
    status: str,
    *,
    period: int | None = None,
    clock: str | None = None,
    postponed: bool = False,
    home_score: int | None = None,
    away_score: int | None = None,
    fetched_at: datetime | None = None,
) -> ProviderGame:
    return ProviderGame(
        external_id=external_id,
        home_team_external_id=HOME.external_id,
        away_team_external_id=AWAY.external_id,
        home_score=home_score,
        away_score=away_score,
        game_date=tipoff,
        status=status,
        period=period,
        clock=clock,
        is_postponed=postponed,
        fetched_at=fetched_at or datetime(2026, 11, 14, 12, tzinfo=timezone.utc),
        home_team=HOME,
        away_team=AWAY,
    )


def service(
    provider: FakeGameProvider,
    *,
    now=lambda: datetime(2026, 11, 14, 12, tzinfo=timezone.utc),
    monotonic=lambda: 0.0,
    requests_per_minute: int = 4,
) -> GameCentreService:
    return GameCentreService(
        lambda: provider,
        refresh_interval_seconds=60,
        stale_after_seconds=120,
        max_requests_per_minute=requests_per_minute,
        now=now,
        monotonic=monotonic,
    )


def test_season_and_toronto_boundary_helpers() -> None:
    assert nba_season_start_year(date(2026, 11, 14)) == 2026
    assert nba_season_start_year(date(2027, 9, 30)) == 2026
    assert nba_season_start_year(date(2027, 10, 1)) == 2027
    assert toronto_today(datetime(2026, 11, 14, 3, 30, tzinfo=timezone.utc)) == date(
        2026, 11, 13
    )
    assert utc_bounds_for_local_date(date(2026, 11, 14), "America/Toronto") == (
        datetime(2026, 11, 14, 5, tzinfo=timezone.utc),
        datetime(2026, 11, 15, 5, tzinfo=timezone.utc),
    )


def test_slate_filters_toronto_date_preserves_states_and_paginates(
    db_session: Session,
) -> None:
    provider = FakeGameProvider(
        [
            game("previous-local-day", datetime(2026, 11, 14, 4, 30, tzinfo=timezone.utc), "completed"),
            game("scheduled", datetime(2026, 11, 14, 18, tzinfo=timezone.utc), "scheduled"),
            game("live", datetime(2026, 11, 14, 20, tzinfo=timezone.utc), "in_progress", period=3, clock="02:41", home_score=81, away_score=79),
            game("overtime", datetime(2026, 11, 14, 22, tzinfo=timezone.utc), "completed", period=5, clock=None, home_score=121, away_score=119),
            game("postponed", datetime(2026, 11, 15, 1, tzinfo=timezone.utc), "postponed", postponed=True),
        ]
    )

    slate = service(provider).get_slate(
        db_session,
        day=date(2026, 11, 14),
        limit=2,
        offset=1,
    )

    assert provider.calls == [(date(2026, 11, 13), date(2026, 11, 15), 2026)]
    assert slate.total == 4
    assert (slate.limit, slate.offset) == (2, 1)
    assert [item.provider_external_id for item in slate.items] == ["live", "overtime"]
    assert slate.items[0].period == 3
    assert slate.items[0].clock == "02:41"
    assert slate.items[1].period == 5
    assert slate.items[1].clock is None


def test_cache_prevents_duplicate_calls_and_stale_fallback_survives_failure(
    db_session: Session,
) -> None:
    clock = {
        "now": datetime(2026, 11, 14, 12, tzinfo=timezone.utc),
        "monotonic": 0.0,
    }
    provider = FakeGameProvider(
        [game("live", datetime(2026, 11, 14, 20, tzinfo=timezone.utc), "in_progress")]
    )
    centre = service(
        provider,
        now=lambda: clock["now"],
        monotonic=lambda: clock["monotonic"],
    )

    first = centre.get_slate(db_session, day=date(2026, 11, 14))
    cached = centre.get_slate(db_session, day=date(2026, 11, 14))
    assert len(provider.calls) == 1
    assert first.items[0].data_source == "provider"
    assert cached.items[0].data_source == "provider_cache"

    clock["now"] += timedelta(seconds=180)
    clock["monotonic"] = 180.0
    provider.error = NBAProviderUnavailableError("offline")
    fallback = centre.get_slate(db_session, day=date(2026, 11, 14))

    assert len(provider.calls) == 2
    assert fallback.total == 1
    assert fallback.is_stale is True
    assert fallback.warning is not None
    assert fallback.items[0].data_source == "provider_cache"


def test_global_rate_limit_defers_refresh_without_calling_provider(
    db_session: Session,
) -> None:
    provider = FakeGameProvider([])
    centre = service(provider, requests_per_minute=1)

    centre.get_slate(db_session, day=date(2026, 11, 14))
    deferred = centre.get_slate(db_session, day=date(2026, 11, 15))

    assert len(provider.calls) == 1
    assert deferred.is_stale is True
    assert deferred.warning is not None
    assert "five-request-per-minute" in deferred.warning


def test_game_centre_routes_return_contract_and_provider_detail(
    client: TestClient,
) -> None:
    provider = FakeGameProvider(
        [
            game(
                "provider-900",
                datetime(2026, 11, 14, 20, tzinfo=timezone.utc),
                "in_progress",
                period=2,
                clock="04:12",
                home_score=50,
                away_score=48,
            )
        ]
    )
    centre = service(provider)
    app.dependency_overrides[get_game_centre_service] = lambda: centre
    try:
        response = client.get(
            "/games/centre",
            params={"date": "2026-11-14", "timezone": "America/Toronto"},
        )
        detail = client.get(
            "/games/provider/provider-900",
            params={"date": "2026-11-14", "timezone": "America/Toronto"},
        )
    finally:
        app.dependency_overrides.pop(get_game_centre_service, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["season"] == 2026
    assert payload["season_label"] == "2026-27"
    assert payload["total"] == 1
    assert payload["items"][0]["home_team"]["name"] == "Raptors"
    assert detail.status_code == 200
    assert detail.json()["player_statistics_available"] is False
    assert "does not include player box scores" in detail.json()["player_statistics_note"]


def test_game_centre_route_rejects_unknown_timezone(client: TestClient) -> None:
    provider = FakeGameProvider([])
    app.dependency_overrides[get_game_centre_service] = lambda: service(provider)
    try:
        response = client.get(
            "/games/centre",
            params={"date": "2026-11-14", "timezone": "Not/A-Timezone"},
        )
    finally:
        app.dependency_overrides.pop(get_game_centre_service, None)

    assert response.status_code == 422
    assert "Unknown timezone" in response.json()["detail"]
