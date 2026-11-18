from collections.abc import Callable, Mapping
from datetime import date as Date
from datetime import datetime as DateTime
from datetime import time, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
import logging
import time as time_module
from typing import TypeVar

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from app.providers.nba.current_teams import CURRENT_NBA_TEAMS
from app.providers.nba.types import (
    ProviderActivePlayerSnapshot,
    ProviderGame,
    ProviderPlayer,
    ProviderPlayerCatalog,
    ProviderPlayerGameStat,
    ProviderTeam,
)


logger = logging.getLogger(__name__)
_MISSING = object()


class NBAProviderError(RuntimeError):
    """Base error for provider configuration, transport, and response failures."""


class NBAProviderConfigurationError(NBAProviderError):
    pass


class NBAProviderAuthenticationError(NBAProviderError):
    pass


class NBAProviderNotFoundError(NBAProviderError):
    pass


class NBAProviderRateLimitError(NBAProviderError):
    def __init__(self, *, retries_exhausted: int | None = None) -> None:
        message = "NBA provider rate limit exceeded"
        if retries_exhausted is not None:
            message += f" after {retries_exhausted} retries"
        super().__init__(message)


class NBAProviderUnavailableError(NBAProviderError):
    pass


class NBAProviderResponseError(NBAProviderError):
    pass


class NBAProviderEnvelopeError(NBAProviderResponseError):
    pass


class NBAProviderRecordError(NBAProviderResponseError):
    pass


class NBAProviderPaginationError(NBAProviderResponseError):
    pass


class _RawTeam(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    abbreviation: str
    city: str
    name: str
    conference: str
    division: str


class _RawPlayerTeam(BaseModel):
    """Only the team identity used when normalizing an embedded player team."""

    model_config = ConfigDict(extra="ignore")

    id: int | None = None


class _RawPlayer(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    first_name: str
    last_name: str
    position: str | None = None
    jersey_number: str | int | None = None
    team: _RawPlayerTeam | None = None
    team_id: int | None = None


class _RawGame(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    date: Date
    datetime: DateTime | None = None
    status: str
    status_state: str | None = None
    period: int = 0
    time: str | None = None
    postponed: bool = False
    home_team_score: int | None = None
    visitor_team_score: int | None = None
    home_team: _RawTeam | None = None
    visitor_team: _RawTeam | None = None
    home_team_id: int | None = None
    visitor_team_id: int | None = None


class _RawStat(BaseModel):
    model_config = ConfigDict(extra="ignore")

    min: str | int | float | None = None
    pts: int | None = None
    reb: int | None = None
    ast: int | None = None
    stl: int | None = None
    blk: int | None = None
    turnover: int | None = None
    player: _RawPlayer
    team: _RawTeam
    game: _RawGame


class _RawMeta(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    # BALLDONTLIE represents the terminal cursor as either JSON null or by
    # omitting this field. Any present, non-null cursor remains a strict integer.
    next_cursor: int | None = None
    per_page: int


RawModel = TypeVar("RawModel", bound=BaseModel)


def _response_context(path: str, page_number: int | None) -> str:
    context = f"NBA provider endpoint={path}"
    if page_number is not None:
        context += f" page={page_number}"
    return context


def _validation_field(error: ValidationError) -> tuple[str, tuple[object, ...]]:
    details = error.errors(
        include_url=False,
        include_context=False,
        include_input=False,
    )[0]
    location = tuple(details.get("loc", ()))
    field = ".".join(str(part) for part in location) or "record"
    return field, location


def _safe_validation_reason(error: ValidationError) -> str:
    details = error.errors(
        include_url=False,
        include_context=False,
        include_input=False,
    )[0]
    reason = " ".join(str(details.get("msg", "invalid value")).split())
    return reason[:160]


def _safe_player_external_id(item: object) -> str:
    if not isinstance(item, dict):
        return "unavailable"
    value = item.get("id")
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 20:
        return value
    return "unavailable"


def _record_validation_error(
    path: str,
    page_number: int | None,
    record_index: int,
    item: object,
    error: ValidationError,
    *,
    is_player: bool,
) -> str:
    field, _ = _validation_field(error)
    record_type = "player record" if is_player else "record"
    context = _response_context(path, page_number)
    identity = (
        f" external_player_id={_safe_player_external_id(item)}" if is_player else ""
    )
    return (
        f"{context} {record_type} validation failed: "
        f"record_index={record_index}{identity} field={field} "
        f"reason={_safe_validation_reason(error)}"
    )


def _value_category(value: object) -> str:
    if value is _MISSING:
        return "missing"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def _value_at_path(value: object, location: tuple[object, ...]) -> object:
    current = value
    for part in location:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and isinstance(part, int) and part < len(current):
            current = current[part]
        else:
            return _MISSING
    return current


def _pagination_error(
    path: str,
    page_number: int | None,
    field: str,
    reason: str,
    value: object = _MISSING,
) -> str:
    return (
        f"{_response_context(path, page_number)} pagination validation failed: "
        f"field={field} value_category={_value_category(value)} reason={reason}"
    )


def _pagination_validation_error(
    path: str,
    page_number: int | None,
    raw_meta: object,
    error: ValidationError,
) -> str:
    field, location = _validation_field(error)
    value = _value_at_path(raw_meta, location)
    return _pagination_error(
        path,
        page_number,
        f"meta.{field}",
        f"malformed pagination data: {_safe_validation_reason(error)}",
        value,
    )


class BalldontlieProvider:
    name = "balldontlie"
    page_size = 100
    max_pages = 1_000
    max_rate_limit_retries = 3
    max_retry_wait_seconds = 300.0

    def __init__(
        self,
        api_key: str | None,
        base_url: str = "https://api.balldontlie.io",
        timeout_seconds: float = 10.0,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time_module.sleep,
        now: Callable[[], DateTime] = lambda: DateTime.now(timezone.utc),
    ) -> None:
        if not api_key or not api_key.strip():
            raise NBAProviderConfigurationError(
                "BALLDONTLIE_API_KEY is required for NBA synchronization"
            )
        if not base_url.strip():
            raise NBAProviderConfigurationError(
                "BALLDONTLIE_BASE_URL must not be empty"
            )

        self._owns_client = client is None
        self._sleep = sleep
        self._now = now
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
        )
        self._client.headers.update(
            {"Authorization": api_key.strip(), "Accept": "application/json"}
        )

    def __enter__(self) -> "BalldontlieProvider":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def get_teams(self) -> list[ProviderTeam]:
        teams, _ = self._request_page("/v1/teams", _RawTeam)
        return _select_current_nba_teams(
            [self._normalize_team(team) for team in teams]
        )

    def get_active_players(self) -> ProviderActivePlayerSnapshot:
        players = self._request_all_pages("/v1/players/active", _RawPlayer)
        return ProviderActivePlayerSnapshot(
            players=tuple(self._normalize_player(player) for player in players),
            verified_complete=True,
        )

    def get_players(self) -> ProviderPlayerCatalog:
        # The repository's supported BALLDONTLIE contract does not document a
        # free-tier team filter for /v1/players. Keep this exhaustive rather than
        # sending an invented query parameter that could be silently ignored.
        players = self._request_all_pages("/v1/players", _RawPlayer)
        normalized = tuple(self._normalize_player(player) for player in players)
        logger.info("NBA provider normalized %d catalog players", len(normalized))
        return ProviderPlayerCatalog(players=normalized)

    def get_games(
        self,
        start_date: Date,
        end_date: Date,
        *,
        season: int | None = None,
    ) -> list[ProviderGame]:
        params: dict[str, str | int] = {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        }
        if season is not None:
            # BALLDONTLIE identifies an NBA season by its starting calendar year;
            # for example, 2026 represents the 2026-27 season.
            params["seasons[]"] = season
        games = self._request_all_pages(
            "/v1/games",
            _RawGame,
            params,
        )
        fetched_at = self._now()
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        return [self._normalize_game(game, fetched_at=fetched_at) for game in games]

    def get_player_game_stats(
        self,
        start_date: Date,
        end_date: Date,
    ) -> list[ProviderPlayerGameStat]:
        stats = self._request_all_pages(
            "/v1/stats",
            _RawStat,
            {
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
        )
        return [self._normalize_stat(stat) for stat in stats]

    def _request_all_pages(
        self,
        path: str,
        model: type[RawModel],
        params: Mapping[str, str | int] | None = None,
    ) -> list[RawModel]:
        base_params: dict[str, str | int] = dict(params or {})
        base_params["per_page"] = self.page_size
        cursor: int | None = None
        seen_cursors: set[int] = set()
        records: list[RawModel] = []
        pages_requested = 0

        while True:
            pages_requested += 1
            if pages_requested > self.max_pages:
                raise NBAProviderPaginationError(
                    _pagination_error(
                        path,
                        pages_requested,
                        "page",
                        "pagination limit exceeded",
                        pages_requested,
                    )
                )
            page_params = dict(base_params)
            if cursor is not None:
                page_params["cursor"] = cursor
            page, meta = self._request_page(
                path,
                model,
                page_params,
                require_pagination_metadata=True,
                page_number=pages_requested,
            )
            records.extend(page)
            logger.info(
                "NBA provider fetched %s page %d (%d records, %d total)",
                path,
                pages_requested,
                len(page),
                len(records),
            )
            if meta is None:  # Defensive: required metadata never returns None.
                raise NBAProviderPaginationError(
                    _pagination_error(
                        path,
                        pages_requested,
                        "meta",
                        "pagination metadata was not verified",
                    )
                )
            if meta.per_page != self.page_size:
                raise NBAProviderPaginationError(
                    _pagination_error(
                        path,
                        pages_requested,
                        "meta.per_page",
                        "unexpected pagination page size; "
                        f"expected requested size {self.page_size}",
                        meta.per_page,
                    )
                )
            next_cursor = meta.next_cursor
            if next_cursor is None:
                return records
            if next_cursor <= 0:
                raise NBAProviderPaginationError(
                    _pagination_error(
                        path,
                        pages_requested,
                        "meta.next_cursor",
                        "invalid cursor; must be a positive integer",
                        next_cursor,
                    )
                )
            if next_cursor in seen_cursors:
                raise NBAProviderPaginationError(
                    _pagination_error(
                        path,
                        pages_requested,
                        "meta.next_cursor",
                        "repeated cursor within this response stream",
                        next_cursor,
                    )
                )
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    def _request_page(
        self,
        path: str,
        model: type[RawModel],
        params: Mapping[str, str | int] | None = None,
        *,
        require_pagination_metadata: bool = False,
        page_number: int | None = None,
    ) -> tuple[list[RawModel], _RawMeta | None]:
        rate_limit_retries = 0
        while True:
            try:
                response = self._client.get(path, params=params)
            except httpx.RequestError as error:
                raise NBAProviderUnavailableError(
                    "NBA provider network request failed"
                ) from error

            if response.status_code != 429:
                break
            if rate_limit_retries >= self.max_rate_limit_retries:
                raise NBAProviderRateLimitError(
                    retries_exhausted=rate_limit_retries
                )

            rate_limit_retries += 1
            wait_seconds = self._retry_delay_seconds(
                response.headers.get("Retry-After"),
                rate_limit_retries,
            )
            logger.warning(
                "NBA provider rate limited %s; waiting %.2f seconds before retry %d/%d",
                path,
                wait_seconds,
                rate_limit_retries,
                self.max_rate_limit_retries,
            )
            self._sleep(wait_seconds)

        self._raise_for_status(response)
        try:
            payload = response.json()
        except ValueError as error:
            raise NBAProviderEnvelopeError(
                _response_context(path, page_number)
                + " response envelope validation failed: invalid JSON"
            ) from None

        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            reason = (
                "top-level value must be an object"
                if not isinstance(payload, dict)
                else "field=data must be an array"
            )
            raise NBAProviderEnvelopeError(
                _response_context(path, page_number)
                + f" response envelope validation failed: {reason}"
            )

        records: list[RawModel] = []
        for record_index, item in enumerate(payload["data"]):
            try:
                records.append(model.model_validate(item))
            except ValidationError as error:
                raise NBAProviderRecordError(
                    _record_validation_error(
                        path,
                        page_number,
                        record_index,
                        item,
                        error,
                        is_player=model is _RawPlayer,
                    )
                ) from None

        raw_meta = payload.get("meta")
        if require_pagination_metadata and not isinstance(raw_meta, dict):
            reason = (
                "missing pagination metadata"
                if "meta" not in payload
                else "pagination metadata must be an object"
            )
            raise NBAProviderPaginationError(
                _pagination_error(
                    path,
                    page_number,
                    "meta",
                    reason,
                    raw_meta if "meta" in payload else _MISSING,
                )
            )
        try:
            meta = _RawMeta.model_validate(raw_meta) if raw_meta is not None else None
        except ValidationError as error:
            raise NBAProviderPaginationError(
                _pagination_validation_error(path, page_number, raw_meta, error)
            ) from None
        return records, meta

    def _retry_delay_seconds(
        self,
        retry_after: str | None,
        retry_number: int,
    ) -> float:
        fallback = float(min(2 ** (retry_number - 1), 30))
        if retry_after is None:
            return fallback

        raw_value = retry_after.strip()
        delay: float | None = None
        try:
            delay = float(raw_value)
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(raw_value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                delay = (retry_at - self._now()).total_seconds()
            except (TypeError, ValueError, OverflowError):
                logger.warning(
                    "NBA provider returned malformed Retry-After; "
                    "using %.2f-second fallback",
                    fallback,
                )
                return fallback

        if delay is None or not 0 <= delay <= self.max_retry_wait_seconds:
            logger.warning(
                "NBA provider returned unusable Retry-After; "
                "using %.2f-second fallback",
                fallback,
            )
            return fallback
        # Even an explicit zero must yield briefly so repeated 429s cannot busy-loop.
        return max(delay, 0.1)

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        status = response.status_code
        if status in {401, 403}:
            raise NBAProviderAuthenticationError(
                "NBA provider rejected the API key or account access tier"
            )
        if status == 404:
            raise NBAProviderNotFoundError("NBA provider resource was not found")
        if status == 429:
            raise NBAProviderRateLimitError()
        if 500 <= status:
            raise NBAProviderUnavailableError(f"NBA provider failed with HTTP {status}")
        if status >= 400:
            raise NBAProviderResponseError(
                f"NBA provider rejected the request with HTTP {status}"
            )

    @staticmethod
    def _normalize_team(team: _RawTeam) -> ProviderTeam:
        return ProviderTeam(
            external_id=str(team.id),
            abbreviation=team.abbreviation.strip().upper(),
            city=team.city.strip(),
            name=team.name.strip(),
            conference=team.conference.strip(),
            division=team.division.strip(),
        )

    @staticmethod
    def _normalize_player(player: _RawPlayer) -> ProviderPlayer:
        team_id = (
            player.team.id
            if player.team is not None and player.team.id is not None
            else player.team_id
        )
        return ProviderPlayer(
            external_id=str(player.id),
            first_name=player.first_name.strip(),
            last_name=player.last_name.strip(),
            position=(player.position or "").strip().upper() or "N/A",
            jersey_number=_parse_jersey_number(player.jersey_number),
            team_external_id=str(team_id) if team_id is not None else None,
        )

    @staticmethod
    def _normalize_game(
        game: _RawGame,
        *,
        fetched_at: DateTime | None = None,
    ) -> ProviderGame:
        home_id = game.home_team.id if game.home_team is not None else game.home_team_id
        away_id = (
            game.visitor_team.id if game.visitor_team is not None else game.visitor_team_id
        )
        if home_id is None or away_id is None:
            raise NBAProviderResponseError("NBA provider game is missing a team identifier")

        status = _normalize_game_status(game)
        game_datetime = game.datetime or DateTime.combine(
            game.date,
            time.min,
            tzinfo=timezone.utc,
        )
        if game_datetime.tzinfo is None:
            game_datetime = game_datetime.replace(tzinfo=timezone.utc)
        return ProviderGame(
            external_id=str(game.id),
            home_team_external_id=str(home_id),
            away_team_external_id=str(away_id),
            home_score=game.home_team_score if status != "scheduled" else None,
            away_score=game.visitor_team_score if status != "scheduled" else None,
            game_date=game_datetime,
            status=status,
            period=game.period if game.period >= 0 else None,
            clock=(game.time or "").strip() or None,
            is_postponed=game.postponed or status == "postponed",
            fetched_at=fetched_at,
            home_team=(
                BalldontlieProvider._normalize_team(game.home_team)
                if game.home_team is not None
                else None
            ),
            away_team=(
                BalldontlieProvider._normalize_team(game.visitor_team)
                if game.visitor_team is not None
                else None
            ),
        )

    @staticmethod
    def _normalize_stat(stat: _RawStat) -> ProviderPlayerGameStat:
        return ProviderPlayerGameStat(
            player_external_id=str(stat.player.id),
            game_external_id=str(stat.game.id),
            team_external_id=str(stat.team.id),
            points=_nonnegative(stat.pts),
            rebounds=_nonnegative(stat.reb),
            assists=_nonnegative(stat.ast),
            steals=_nonnegative(stat.stl),
            blocks=_nonnegative(stat.blk),
            turnovers=_nonnegative(stat.turnover),
            minutes=_parse_minutes(stat.min),
        )


def _normalize_game_status(game: _RawGame) -> str:
    if game.status_state:
        mapping = {
            "scheduled": "scheduled",
            "in_progress": "in_progress",
            "final": "completed",
            "postponed": "postponed",
            "canceled": "canceled",
            "delayed": "delayed",
            "suspended": "suspended",
            "abandoned": "canceled",
            "unknown": "unknown",
        }
        return mapping.get(game.status_state.strip().lower(), "unknown")
    if game.postponed:
        return "postponed"
    if game.status.strip().lower() == "final":
        return "completed"
    if game.period > 0:
        return "in_progress"
    return "scheduled"


def _select_current_nba_teams(teams: list[ProviderTeam]) -> list[ProviderTeam]:
    selected: list[ProviderTeam] = []
    for canonical_team in CURRENT_NBA_TEAMS:
        matches = [team for team in teams if canonical_team.matches(team)]
        if not matches:
            raise NBAProviderResponseError(
                "NBA provider response is missing current franchise "
                f"{canonical_team.abbreviation}"
            )
        if len(matches) > 1:
            raise NBAProviderResponseError(
                "NBA provider response ambiguously identifies current franchise "
                f"{canonical_team.abbreviation}"
            )
        selected.append(matches[0])

    external_ids = [team.external_id for team in selected]
    if len(external_ids) != len(set(external_ids)):
        raise NBAProviderResponseError(
            "NBA provider reused an external identifier across current franchises"
        )
    return selected


def _parse_jersey_number(value: str | int | None) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 99 else None


def _parse_minutes(value: str | int | float | None) -> Decimal:
    if value is None or str(value).strip().upper() in {"", "-", "DNP", "N/A"}:
        return Decimal("0")
    raw = str(value).strip()
    try:
        if ":" in raw:
            minutes, seconds = raw.split(":", maxsplit=1)
            seconds_value = Decimal(seconds)
            if not 0 <= seconds_value < 60:
                raise ValueError("seconds must be between 0 and 59")
            result = Decimal(minutes) + seconds_value / Decimal(60)
        else:
            result = Decimal(raw)
    except (InvalidOperation, ValueError) as error:
        raise NBAProviderResponseError("NBA provider returned invalid minutes") from error
    if result < 0:
        raise NBAProviderResponseError("NBA provider returned negative minutes")
    return result.quantize(Decimal("0.01"))


def _nonnegative(value: int | None) -> int:
    if value is None:
        return 0
    if value < 0:
        raise NBAProviderResponseError("NBA provider returned a negative statistic")
    return value
