from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from threading import RLock
import time as time_module
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models import Game, Team
from app.providers.nba import configured_nba_provider
from app.providers.nba.balldontlie import NBAProviderError
from app.providers.nba.base import NBAProvider
from app.providers.nba.types import ProviderGame, ProviderTeam
from app.queries import list_games_between
from app.schemas import (
    GameCentreGame,
    GameCentreResponse,
    ProviderGameDetailResponse,
)
from app.schemas.sports import GameCentreTeam


DEFAULT_TIMEZONE = "America/Toronto"
PROVIDER_WINDOW_DAYS = 1
NBA_SEASON_START_MONTH = 10
PLAYER_STATS_UNAVAILABLE_NOTE = (
    "BALLDONTLIE's free games endpoint does not include player box scores. "
    "Athena does not invent player statistics."
)


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    games: tuple[ProviderGame, ...]
    fetched_at: datetime


@dataclass(frozen=True, slots=True)
class _ProviderSlate:
    games: tuple[ProviderGame, ...]
    fetched_at: datetime | None
    from_cache: bool
    is_stale: bool
    warning: str | None


def nba_season_start_year(day: date) -> int:
    """Return BALLDONTLIE's starting-year identifier for an NBA season."""

    return day.year if day.month >= NBA_SEASON_START_MONTH else day.year - 1


def nba_season_label(start_year: int) -> str:
    return f"{start_year}-{str(start_year + 1)[-2:]}"


def toronto_today(now: datetime | None = None) -> date:
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(ZoneInfo(DEFAULT_TIMEZONE)).date()


def timezone_for_name(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError(f"Unknown timezone: {name}") from error


def utc_bounds_for_local_date(day: date, timezone_name: str) -> tuple[datetime, datetime]:
    local_timezone = timezone_for_name(timezone_name)
    start = datetime.combine(day, time.min, tzinfo=local_timezone)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=local_timezone)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


class GameCentreService:
    def __init__(
        self,
        provider_factory: Callable[[], NBAProvider],
        *,
        refresh_interval_seconds: float = 90.0,
        stale_after_seconds: float = 300.0,
        max_requests_per_minute: int = 4,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        monotonic: Callable[[], float] = time_module.monotonic,
    ) -> None:
        if refresh_interval_seconds < 60:
            raise ValueError("Game Centre refresh interval must be at least 60 seconds")
        if not 1 <= max_requests_per_minute <= 5:
            raise ValueError("Game Centre provider limit must be between 1 and 5 per minute")

        self.refresh_interval_seconds = refresh_interval_seconds
        self.stale_after_seconds = stale_after_seconds
        self.max_requests_per_minute = max_requests_per_minute
        self._provider_factory = provider_factory
        self._provider: NBAProvider | None = None
        self._now = now
        self._monotonic = monotonic
        self._cache: dict[tuple[date, str, int], _CacheEntry] = {}
        self._request_times: deque[float] = deque()
        self._lock = RLock()

    def close(self) -> None:
        with self._lock:
            if self._provider is not None:
                self._provider.close()
                self._provider = None

    def get_slate(
        self,
        db: Session,
        *,
        day: date,
        timezone_name: str = DEFAULT_TIMEZONE,
        limit: int = 50,
        offset: int = 0,
    ) -> GameCentreResponse:
        timezone_for_name(timezone_name)
        season = nba_season_start_year(day)
        start_at, end_at = utc_bounds_for_local_date(day, timezone_name)
        stored_games = list_games_between(db, start_at=start_at, end_at=end_at)
        provider_slate = self._get_provider_slate(day, timezone_name, season)
        items = self._merge_games(
            db,
            stored_games=stored_games,
            provider_slate=provider_slate,
            day=day,
            timezone_name=timezone_name,
        )
        total = len(items)
        page = items[offset : offset + limit]

        return GameCentreResponse(
            date=day,
            timezone=timezone_name,
            season=season,
            season_label=nba_season_label(season),
            items=page,
            total=total,
            limit=limit,
            offset=offset,
            refreshed_at=provider_slate.fetched_at,
            is_stale=provider_slate.is_stale,
            refresh_interval_seconds=round(self.refresh_interval_seconds),
            warning=provider_slate.warning,
        )

    def get_provider_game(
        self,
        db: Session,
        *,
        external_id: str,
        day: date,
        timezone_name: str = DEFAULT_TIMEZONE,
    ) -> ProviderGameDetailResponse | None:
        slate = self.get_slate(
            db,
            day=day,
            timezone_name=timezone_name,
            limit=100,
            offset=0,
        )
        for game in slate.items:
            if game.provider_external_id == external_id:
                return ProviderGameDetailResponse(
                    **game.model_dump(),
                    player_statistics_available=False,
                    player_statistics_note=PLAYER_STATS_UNAVAILABLE_NOTE,
                )
        return None

    def _get_provider_slate(
        self,
        day: date,
        timezone_name: str,
        season: int,
    ) -> _ProviderSlate:
        key = (day, timezone_name, season)
        with self._lock:
            now = self._aware_now()
            cached = self._cache.get(key)
            if cached is not None:
                age = (now - cached.fetched_at).total_seconds()
                if age < self.refresh_interval_seconds:
                    return _ProviderSlate(
                        games=cached.games,
                        fetched_at=cached.fetched_at,
                        from_cache=True,
                        is_stale=age >= self.stale_after_seconds,
                        warning=None,
                    )

            if not self._reserve_request():
                return self._fallback_slate(
                    cached,
                    "Live refresh is temporarily deferred to protect the provider's "
                    "free five-request-per-minute allowance.",
                )

            try:
                provider = self._get_provider()
                requested_games = provider.get_games(
                    day - timedelta(days=PROVIDER_WINDOW_DAYS),
                    day + timedelta(days=PROVIDER_WINDOW_DAYS),
                    season=season,
                )
                local_timezone = timezone_for_name(timezone_name)
                games = tuple(
                    game
                    for game in requested_games
                    if _aware(game.game_date).astimezone(local_timezone).date() == day
                )
                fetched_at = max(
                    (
                        _aware(game.fetched_at)
                        for game in games
                        if game.fetched_at is not None
                    ),
                    default=now,
                )
                self._cache[key] = _CacheEntry(games=games, fetched_at=fetched_at)
                return _ProviderSlate(
                    games=games,
                    fetched_at=fetched_at,
                    from_cache=False,
                    is_stale=False,
                    warning=None,
                )
            except (NBAProviderError, ValueError):
                return self._fallback_slate(
                    cached,
                    "Live provider data is temporarily unavailable. Stored or cached "
                    "game information is being shown when available.",
                )

    def _get_provider(self) -> NBAProvider:
        if self._provider is None:
            self._provider = self._provider_factory()
            # The shared Game Centre limiter owns retries. Disabling provider-level
            # retries prevents a single logical refresh from exceeding the free cap.
            if hasattr(self._provider, "max_rate_limit_retries"):
                setattr(self._provider, "max_rate_limit_retries", 0)
        return self._provider

    def _reserve_request(self) -> bool:
        current = self._monotonic()
        while self._request_times and current - self._request_times[0] >= 60:
            self._request_times.popleft()
        if len(self._request_times) >= self.max_requests_per_minute:
            return False
        self._request_times.append(current)
        return True

    def _fallback_slate(
        self,
        cached: _CacheEntry | None,
        warning: str,
    ) -> _ProviderSlate:
        return _ProviderSlate(
            games=cached.games if cached is not None else (),
            fetched_at=cached.fetched_at if cached is not None else None,
            from_cache=cached is not None,
            is_stale=True,
            warning=warning,
        )

    def _merge_games(
        self,
        db: Session,
        *,
        stored_games: list[Game],
        provider_slate: _ProviderSlate,
        day: date,
        timezone_name: str,
    ) -> list[GameCentreGame]:
        provider_ids = {game.external_id for game in provider_slate.games}
        existing_by_external: dict[str, Game] = {}
        if provider_ids:
            statement = (
                select(Game)
                .options(joinedload(Game.home_team), joinedload(Game.away_team))
                .where(
                    Game.provider == "balldontlie",
                    Game.external_id.in_(provider_ids),
                )
            )
            existing_by_external = {
                game.external_id: game
                for game in db.scalars(statement).all()
                if game.external_id is not None
            }

        team_ids = {
            team_id
            for game in provider_slate.games
            for team_id in (
                game.home_team_external_id,
                game.away_team_external_id,
            )
        }
        teams_by_external: dict[str, Team] = {}
        if team_ids:
            teams_by_external = {
                team.external_id: team
                for team in db.scalars(
                    select(Team).where(
                        Team.provider == "balldontlie",
                        Team.external_id.in_(team_ids),
                    )
                ).all()
                if team.external_id is not None
            }

        source = "provider_cache" if provider_slate.from_cache else "provider"
        merged: list[GameCentreGame] = []
        represented_database_ids: set[int] = set()
        for provider_game in provider_slate.games:
            stored = existing_by_external.get(provider_game.external_id)
            if stored is not None:
                represented_database_ids.add(stored.id)
            merged.append(
                GameCentreGame(
                    id=stored.id if stored is not None else None,
                    provider="balldontlie",
                    provider_external_id=provider_game.external_id,
                    game_date=provider_game.game_date,
                    status=provider_game.status,
                    period=provider_game.period,
                    clock=provider_game.clock,
                    is_postponed=provider_game.is_postponed,
                    home_score=provider_game.home_score,
                    away_score=provider_game.away_score,
                    home_team=_provider_team_response(
                        provider_game.home_team,
                        teams_by_external.get(provider_game.home_team_external_id),
                        provider_game.home_team_external_id,
                    ),
                    away_team=_provider_team_response(
                        provider_game.away_team,
                        teams_by_external.get(provider_game.away_team_external_id),
                        provider_game.away_team_external_id,
                    ),
                    last_refreshed_at=(
                        provider_game.fetched_at or provider_slate.fetched_at
                    ),
                    data_source=source,
                )
            )

        for stored in stored_games:
            if stored.id in represented_database_ids:
                continue
            merged.append(_database_game_response(stored))

        local_timezone = timezone_for_name(timezone_name)
        return sorted(
            (
                item
                for item in merged
                if _aware(item.game_date).astimezone(local_timezone).date() == day
            ),
            key=lambda item: (item.game_date, item.provider_external_id or "", item.id or 0),
        )

    def _aware_now(self) -> datetime:
        return _aware(self._now())


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _provider_team_response(
    provider_team: ProviderTeam | None,
    stored_team: Team | None,
    external_id: str,
) -> GameCentreTeam:
    if provider_team is not None:
        return GameCentreTeam(
            id=stored_team.id if stored_team is not None else None,
            external_id=external_id,
            name=provider_team.name,
            city=provider_team.city,
            abbreviation=provider_team.abbreviation,
        )
    if stored_team is not None:
        return GameCentreTeam(
            id=stored_team.id,
            external_id=external_id,
            name=stored_team.name,
            city=stored_team.city,
            abbreviation=stored_team.abbreviation,
        )
    return GameCentreTeam(
        external_id=external_id,
        name="Unknown team",
        city="",
        abbreviation="TBD",
    )


def _database_game_response(game: Game) -> GameCentreGame:
    return GameCentreGame(
        id=game.id,
        provider=game.provider,
        provider_external_id=game.external_id,
        game_date=game.game_date,
        status=game.status,
        period=game.period,
        clock=game.clock,
        is_postponed=game.is_postponed,
        home_score=game.home_score,
        away_score=game.away_score,
        home_team=GameCentreTeam(
            id=game.home_team.id,
            external_id=game.home_team.external_id,
            name=game.home_team.name,
            city=game.home_team.city,
            abbreviation=game.home_team.abbreviation,
        ),
        away_team=GameCentreTeam(
            id=game.away_team.id,
            external_id=game.away_team.external_id,
            name=game.away_team.name,
            city=game.away_team.city,
            abbreviation=game.away_team.abbreviation,
        ),
        last_refreshed_at=game.provider_updated_at,
        data_source="database",
    )


game_centre_service = GameCentreService(
    lambda: configured_nba_provider(settings),
    refresh_interval_seconds=settings.game_centre_refresh_seconds,
    stale_after_seconds=settings.game_centre_stale_after_seconds,
    max_requests_per_minute=settings.game_centre_provider_requests_per_minute,
)


def get_game_centre_service() -> GameCentreService:
    return game_centre_service
