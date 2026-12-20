from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from app.config import settings


class CBBDError(RuntimeError):
    """Base error for controlled CollegeBasketballData failures."""


class CBBDAuthenticationError(CBBDError):
    pass


class CBBDQuotaExhaustedError(CBBDError):
    pass


class CBBDRateLimitError(CBBDQuotaExhaustedError):
    def __init__(self, retry_after: str | None = None) -> None:
        self.retry_after = retry_after
        message = "CollegeBasketballData rate limit reached"
        if retry_after:
            message += f"; retry after {retry_after}"
        super().__init__(message)


class CBBDTransportError(CBBDError):
    pass


class CBBDResponseError(CBBDError):
    def __init__(self, status_code: int, endpoint: str) -> None:
        self.status_code = status_code
        self.endpoint = endpoint
        super().__init__(
            f"CollegeBasketballData request failed with HTTP {status_code} "
            f"for {endpoint}"
        )


@dataclass(frozen=True)
class CBBDQuotaInfo:
    tier_name: str
    monthly_limit: int | None
    remaining_calls: int | None
    used_calls: int | None
    reset_at: str | None
    shared_pool: bool


class CollegeBasketballDataClient:
    """Small, non-retrying CBBD client with explicit request safeguards."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout_seconds: float | None = None,
        max_requests: int | None = None,
        quota_reserve: int | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        try:
            resolved_key = (
                settings.cbbd_api_key if api_key is None else api_key
            ).strip()
        except RuntimeError as exc:
            raise CBBDAuthenticationError(
                "CBBD_API_KEY is not configured"
            ) from exc
        if not resolved_key:
            raise CBBDAuthenticationError("CBBD_API_KEY is not configured")

        self.max_requests = (
            settings.cbbd_max_requests_per_run
            if max_requests is None
            else max_requests
        )
        self.quota_reserve = (
            settings.cbbd_quota_reserve
            if quota_reserve is None
            else quota_reserve
        )
        if self.max_requests < 1:
            raise ValueError("max_requests must be positive")
        if self.quota_reserve < 0:
            raise ValueError("quota_reserve cannot be negative")

        self.request_count = 0
        self.remaining_calls: int | None = None
        self.monthly_limit: int | None = None
        self._owns_client = http_client is None
        if http_client is None:
            self._client = httpx.Client(
                base_url=base_url or settings.cbbd_base_url,
                headers={"Authorization": f"Bearer {resolved_key}"},
                timeout=httpx.Timeout(
                    timeout_seconds or settings.cbbd_timeout_seconds
                ),
            )
        else:
            self._client = http_client
            self._client.headers["Authorization"] = f"Bearer {resolved_key}"

    def __enter__(self) -> CollegeBasketballDataClient:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def get_info(self) -> CBBDQuotaInfo:
        payload = self._get("/info", allow_at_quota=True)
        if not isinstance(payload, dict):
            raise CBBDError("CollegeBasketballData /info returned an invalid payload")
        self.monthly_limit = _optional_int(payload.get("monthlyLimit"))
        self.remaining_calls = _optional_int(payload.get("remainingCalls"))
        return CBBDQuotaInfo(
            tier_name=str(payload.get("tierName") or "unknown"),
            monthly_limit=self.monthly_limit,
            remaining_calls=self.remaining_calls,
            used_calls=_optional_int(payload.get("usedCalls")),
            reset_at=_optional_string(payload.get("resetAt")),
            shared_pool=bool(payload.get("sharedPool")),
        )

    def get_team_directory(self, season: int) -> dict[str, Any]:
        payload = self._get("/teams/directory", params={"season": season})
        if not isinstance(payload, dict):
            raise CBBDError("CBBD team directory returned an invalid payload")
        return payload

    def get_rosters(self, season: int) -> list[dict[str, Any]]:
        return self._get_list("/teams/roster", params={"season": season})

    def get_player_season_stats(self, season: int) -> list[dict[str, Any]]:
        return self._get_list("/stats/player/season", params={"season": season})

    def get_ap_rankings(self, season: int) -> list[dict[str, Any]]:
        return self._get_list(
            "/rankings", params={"season": season, "pollType": "ap"}
        )

    def get_games(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> list[dict[str, Any]]:
        return self._get_list(
            "/games",
            params=_game_query_params(season, start_date, end_date),
        )

    def get_game_player_stats(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> list[dict[str, Any]]:
        return self._get_list(
            "/games/players",
            params=_game_query_params(season, start_date, end_date),
        )

    def set_confirmed_remaining_calls(self, remaining_calls: int) -> None:
        """Reuse a quota value obtained explicitly during the same operator run."""
        if remaining_calls < 0:
            raise ValueError("remaining_calls cannot be negative")
        self.remaining_calls = remaining_calls

    def _get_list(
        self, endpoint: str, *, params: dict[str, Any]
    ) -> list[dict[str, Any]]:
        payload = self._get(endpoint, params=params)
        if not isinstance(payload, list) or not all(
            isinstance(item, dict) for item in payload
        ):
            raise CBBDError(f"CollegeBasketballData {endpoint} returned invalid data")
        return payload

    def _get(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        allow_at_quota: bool = False,
    ) -> Any:
        if self.request_count >= self.max_requests:
            raise CBBDQuotaExhaustedError(
                f"per-run CBBD request limit of {self.max_requests} reached"
            )
        if (
            not allow_at_quota
            and self.remaining_calls is not None
            and self.remaining_calls <= self.quota_reserve
        ):
            raise CBBDQuotaExhaustedError(
                "CBBD remaining-call reserve reached; synchronization stopped"
            )

        self.request_count += 1
        try:
            response = self._client.get(endpoint, params=params)
        except httpx.TimeoutException as exc:
            raise CBBDTransportError(
                f"CollegeBasketballData request timed out for {endpoint}"
            ) from exc
        except httpx.RequestError as exc:
            raise CBBDTransportError(
                f"CollegeBasketballData transport failure for {endpoint}"
            ) from exc

        previous_remaining = self.remaining_calls
        quota_header_present = self._update_quota_from_headers(response.headers)
        if (
            endpoint != "/info"
            and not quota_header_present
            and previous_remaining is not None
        ):
            self.remaining_calls = max(0, previous_remaining - 1)
        if response.status_code == 401 or response.status_code == 403:
            raise CBBDAuthenticationError(
                f"CollegeBasketballData authentication failed for {endpoint}"
            )
        if response.status_code == 429:
            self.remaining_calls = 0
            raise CBBDRateLimitError(response.headers.get("Retry-After"))
        if response.status_code >= 400:
            raise CBBDResponseError(response.status_code, endpoint)

        try:
            return response.json()
        except ValueError as exc:
            raise CBBDError(
                f"CollegeBasketballData returned invalid JSON for {endpoint}"
            ) from exc

    def _update_quota_from_headers(self, headers: httpx.Headers) -> bool:
        remaining = (
            headers.get("x-calllimit-remaining")
            or headers.get("calllimit-remaining")
            or headers.get("x-ratelimit-remaining")
            or headers.get("ratelimit-remaining")
        )
        limit = (
            headers.get("x-calllimit-limit")
            or headers.get("calllimit-limit")
            or headers.get("x-ratelimit-limit")
            or headers.get("ratelimit-limit")
        )
        parsed_remaining = _optional_int(remaining)
        parsed_limit = _optional_int(limit)
        if parsed_remaining is not None:
            self.remaining_calls = parsed_remaining
        if parsed_limit is not None:
            self.monthly_limit = parsed_limit
        return parsed_remaining is not None


def _optional_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_string(value: object) -> str | None:
    if value is None:
        return None
    string_value = str(value).strip()
    return string_value or None


def _game_query_params(
    season: int,
    start_date: datetime,
    end_date: datetime,
) -> dict[str, int | str]:
    if isinstance(season, bool) or not isinstance(season, int) or season < 1893:
        raise ValueError("season must be an integer ending year")
    start = _as_utc_datetime(start_date, "start_date")
    end = _as_utc_datetime(end_date, "end_date")
    if start > end:
        raise ValueError("start_date must be before or equal to end_date")
    return {
        "season": season,
        "startDateRange": _format_utc_datetime(start),
        "endDateRange": _format_utc_datetime(end),
    }


def _as_utc_datetime(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    normalized = value.astimezone(UTC)
    if normalized.microsecond % 1_000:
        raise ValueError(f"{field} must be aligned to milliseconds")
    return normalized


def _format_utc_datetime(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")
