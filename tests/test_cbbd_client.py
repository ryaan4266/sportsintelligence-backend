import httpx
import pytest

from app.providers.cbbd import (
    CBBDQuotaExhaustedError,
    CBBDRateLimitError,
    CBBDTransportError,
    CollegeBasketballDataClient,
)


def _client(handler, *, max_requests: int = 4, quota_reserve: int = 0):
    http_client = httpx.Client(
        base_url="https://provider.test",
        transport=httpx.MockTransport(handler),
    )
    return CollegeBasketballDataClient(
        api_key="test-secret-key",
        max_requests=max_requests,
        quota_reserve=quota_reserve,
        http_client=http_client,
    )


def test_client_authenticates_server_side_and_reads_quota() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-secret-key"
        return httpx.Response(
            200,
            json={
                "tierName": "Free",
                "monthlyLimit": 1000,
                "remainingCalls": 874,
                "usedCalls": 126,
                "resetAt": "2026-12-01T00:00:00Z",
                "sharedPool": True,
            },
        )

    client = _client(handler)
    quota = client.get_info()

    assert quota.tier_name == "Free"
    assert quota.monthly_limit == 1000
    assert quota.remaining_calls == 874
    assert quota.shared_pool is True
    assert client.request_count == 1


def test_client_does_not_retry_http_429() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "60"})

    client = _client(handler)
    with pytest.raises(CBBDRateLimitError, match="retry after 60"):
        client.get_rosters(2027)

    assert calls == 1
    assert client.request_count == 1
    assert client.remaining_calls == 0


def test_client_stops_at_configured_request_limit_and_quota_reserve() -> None:
    client = _client(
        lambda _request: httpx.Response(200, json={"season": 2027}),
        max_requests=1,
    )
    client.get_team_directory(2027)
    with pytest.raises(CBBDQuotaExhaustedError, match="per-run"):
        client.get_team_directory(2027)

    reserve_client = _client(
        lambda _request: httpx.Response(200, json=[]), quota_reserve=50
    )
    reserve_client.remaining_calls = 50
    with pytest.raises(CBBDQuotaExhaustedError, match="reserve reached"):
        reserve_client.get_rosters(2027)
    assert reserve_client.request_count == 0


def test_client_tracks_explicitly_confirmed_quota_without_headers() -> None:
    client = _client(lambda _request: httpx.Response(200, json=[]))
    client.set_confirmed_remaining_calls(100)

    client.get_rosters(2027)

    assert client.remaining_calls == 99
    assert client.request_count == 1


def test_client_reports_timeout_without_retrying_or_exposing_key() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timeout", request=request)

    client = _client(handler)
    with pytest.raises(CBBDTransportError) as error:
        client.get_ap_rankings(2027)

    assert calls == 1
    assert "test-secret-key" not in str(error.value)

