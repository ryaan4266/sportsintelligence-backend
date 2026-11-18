from datetime import date
from datetime import datetime, timezone
from decimal import Decimal
import logging

import httpx
import pytest

from app.providers.nba.balldontlie import (
    BalldontlieProvider,
    NBAProviderAuthenticationError,
    NBAProviderConfigurationError,
    NBAProviderEnvelopeError,
    NBAProviderNotFoundError,
    NBAProviderPaginationError,
    NBAProviderRateLimitError,
    NBAProviderRecordError,
    NBAProviderResponseError,
    NBAProviderUnavailableError,
)


TEAM = {
    "id": 10,
    "conference": "West",
    "division": "Pacific",
    "city": "Golden State",
    "name": "Warriors",
    "full_name": "Golden State Warriors",
    "abbreviation": "GSW",
}

CURRENT_TEAM_IDENTITIES = (
    ("ATL", "Atlanta", "Hawks", "East", "Southeast"),
    ("BOS", "Boston", "Celtics", "East", "Atlantic"),
    ("BKN", "Brooklyn", "Nets", "East", "Atlantic"),
    ("CHA", "Charlotte", "Hornets", "East", "Southeast"),
    ("CHI", "Chicago", "Bulls", "East", "Central"),
    ("CLE", "Cleveland", "Cavaliers", "East", "Central"),
    ("DAL", "Dallas", "Mavericks", "West", "Southwest"),
    ("DEN", "Denver", "Nuggets", "West", "Northwest"),
    ("DET", "Detroit", "Pistons", "East", "Central"),
    ("GSW", "Golden State", "Warriors", "West", "Pacific"),
    ("HOU", "Houston", "Rockets", "West", "Southwest"),
    ("IND", "Indiana", "Pacers", "East", "Central"),
    ("LAC", "LA", "Clippers", "West", "Pacific"),
    ("LAL", "Los Angeles", "Lakers", "West", "Pacific"),
    ("MEM", "Memphis", "Grizzlies", "West", "Southwest"),
    ("MIA", "Miami", "Heat", "East", "Southeast"),
    ("MIL", "Milwaukee", "Bucks", "East", "Central"),
    ("MIN", "Minnesota", "Timberwolves", "West", "Northwest"),
    ("NOP", "New Orleans", "Pelicans", "West", "Southwest"),
    ("NYK", "New York", "Knicks", "East", "Atlantic"),
    ("OKC", "Oklahoma City", "Thunder", "West", "Northwest"),
    ("ORL", "Orlando", "Magic", "East", "Southeast"),
    ("PHI", "Philadelphia", "76ers", "East", "Atlantic"),
    ("PHX", "Phoenix", "Suns", "West", "Pacific"),
    ("POR", "Portland", "Trail Blazers", "West", "Northwest"),
    ("SAC", "Sacramento", "Kings", "West", "Pacific"),
    ("SAS", "San Antonio", "Spurs", "West", "Southwest"),
    ("TOR", "Toronto", "Raptors", "East", "Atlantic"),
    ("UTA", "Utah", "Jazz", "West", "Northwest"),
    ("WAS", "Washington", "Wizards", "East", "Southeast"),
)
CURRENT_TEAM_PAYLOADS = [
    {
        "id": index,
        "abbreviation": abbreviation,
        "city": city,
        "name": name,
        "full_name": f"{city} {name}",
        "conference": conference,
        "division": division,
    }
    for index, (abbreviation, city, name, conference, division) in enumerate(
        CURRENT_TEAM_IDENTITIES,
        start=1,
    )
]


def _provider(handler, **kwargs: object) -> BalldontlieProvider:
    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="https://provider.test",
    )
    return BalldontlieProvider("test-secret", client=client, **kwargs)


def test_parses_team_response_and_sends_backend_authorization() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/teams"
        assert request.headers["Authorization"] == "test-secret"
        return httpx.Response(200, json={"data": CURRENT_TEAM_PAYLOADS})

    result = _provider(handler).get_teams()

    assert len(result) == 30
    assert {team.abbreviation for team in result} == {
        identity[0] for identity in CURRENT_TEAM_IDENTITIES
    }


def test_team_normalization_disambiguates_historical_duplicate_phx() -> None:
    historical_phx = {
        "id": 900,
        "abbreviation": "PHX",
        "city": "Phoenix",
        "name": "Suns",
        "conference": "West",
        "division": "",
    }
    international_team = {
        "id": 901,
        "abbreviation": "CNS",
        "city": "Cairns",
        "name": "Taipans",
        "conference": "International",
        "division": "",
    }
    payload = [historical_phx, *CURRENT_TEAM_PAYLOADS, international_team]

    result = _provider(
        lambda _: httpx.Response(200, json={"data": payload})
    ).get_teams()

    assert len(result) == 30
    assert len({team.abbreviation for team in result}) == 30
    phx = next(team for team in result if team.abbreviation == "PHX")
    assert phx.external_id != "900"
    assert (phx.city, phx.name, phx.conference, phx.division) == (
        "Phoenix",
        "Suns",
        "West",
        "Pacific",
    )


def test_team_disambiguation_is_independent_of_provider_response_order() -> None:
    duplicate = {
        "id": 900,
        "abbreviation": "PHX",
        "city": "Historic Phoenix",
        "name": "Suns",
        "conference": "",
        "division": "",
    }
    payload = [duplicate, *CURRENT_TEAM_PAYLOADS]

    forward = _provider(
        lambda _: httpx.Response(200, json={"data": payload})
    ).get_teams()
    reversed_result = _provider(
        lambda _: httpx.Response(200, json={"data": list(reversed(payload))})
    ).get_teams()

    assert forward == reversed_result


def test_team_normalization_rejects_a_missing_current_franchise() -> None:
    payload = [
        team for team in CURRENT_TEAM_PAYLOADS if team["abbreviation"] != "WAS"
    ]

    with pytest.raises(NBAProviderResponseError, match="missing current franchise WAS"):
        _provider(lambda _: httpx.Response(200, json={"data": payload})).get_teams()


def test_team_normalization_rejects_ambiguous_canonical_identity() -> None:
    duplicate_phx = {
        **next(
            team for team in CURRENT_TEAM_PAYLOADS if team["abbreviation"] == "PHX"
        ),
        "id": 999,
    }
    payload = [*CURRENT_TEAM_PAYLOADS, duplicate_phx]

    with pytest.raises(
        NBAProviderResponseError,
        match="ambiguously identifies current franchise PHX",
    ):
        _provider(lambda _: httpx.Response(200, json={"data": payload})).get_teams()


def test_active_player_pagination_and_nullable_jersey() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.path == "/v1/players/active"
        cursor = request.url.params.get("cursor")
        player = {
            "id": 115 if cursor is None else 116,
            "first_name": "Stephen" if cursor is None else "Free",
            "last_name": "Curry" if cursor is None else "Agent",
            "position": "G" if cursor is None else "",
            "jersey_number": "30" if cursor is None else None,
            "team": TEAM if cursor is None else None,
        }
        meta = {"next_cursor": None, "per_page": 100}
        if cursor is None:
            meta["next_cursor"] = 115
        return httpx.Response(200, json={"data": [player], "meta": meta})

    snapshot = _provider(handler).get_active_players()
    result = snapshot.players

    assert len(requests) == 2
    assert snapshot.verified_complete is True
    assert requests[0].url.params["per_page"] == "100"
    assert requests[1].url.params["cursor"] == "115"
    assert result[0].jersey_number == 30
    assert result[0].team_external_id == "10"
    assert result[1].jersey_number is None
    assert result[1].team_external_id is None
    assert result[1].position == "N/A"


def test_free_player_catalog_uses_players_endpoint_and_consumes_all_pages() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.path == "/v1/players"
        cursor = request.url.params.get("cursor")
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": 115 if cursor is None else 116,
                        "first_name": "Roster" if cursor is None else "Free",
                        "last_name": "Player" if cursor is None else "Agent",
                        "position": "G" if cursor is None else None,
                        "jersey_number": "30" if cursor is None else None,
                        "team": TEAM if cursor is None else None,
                    }
                ],
                "meta": {
                    "next_cursor": 115 if cursor is None else None,
                    "per_page": 100,
                },
            },
        )

    catalog = _provider(handler).get_players()

    assert len(requests) == 2
    assert [request.url.path for request in requests] == ["/v1/players"] * 2
    assert set(requests[0].url.params) == {"per_page"}
    assert set(requests[1].url.params) == {"per_page", "cursor"}
    assert [player.external_id for player in catalog.players] == ["115", "116"]
    assert catalog.players[0].team_external_id == "10"
    assert catalog.players[1].team_external_id is None
    assert catalog.players[1].jersey_number is None


@pytest.mark.parametrize(
    "terminal_meta",
    [
        {"per_page": 100},
        {"next_cursor": None, "per_page": 100},
    ],
    ids=["missing-next-cursor", "null-next-cursor"],
)
def test_terminal_cursor_variants_complete_and_retain_final_page_records(
    terminal_meta: dict[str, object],
) -> None:
    requests = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        player_id = 115 if requests == 1 else 116
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": player_id,
                        "first_name": "First" if requests == 1 else "Terminal",
                        "last_name": "Page" if requests == 1 else "Record",
                    }
                ],
                "meta": (
                    {"next_cursor": 115, "per_page": 100}
                    if requests == 1
                    else terminal_meta
                ),
            },
        )

    catalog = _provider(handler).get_players()

    assert requests == 2
    assert [player.external_id for player in catalog.players] == ["115", "116"]
    assert catalog.players[-1].first_name == "Terminal"


def test_player_record_error_reports_safe_page_index_identity_and_field() -> None:
    requests = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        if requests == 1:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": 115, "first_name": "Valid", "last_name": "Player"}
                    ],
                    "meta": {"next_cursor": 115, "per_page": 100},
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": 116, "first_name": "Also", "last_name": "Valid"},
                    {
                        "id": 999,
                        "first_name": None,
                        "last_name": "Authorization test-secret",
                        "debug": "test-secret",
                    },
                ],
                "meta": {"next_cursor": None, "per_page": 100},
            },
        )

    with pytest.raises(NBAProviderRecordError) as error:
        _provider(handler).get_players()

    message = str(error.value)
    assert "endpoint=/v1/players" in message
    assert "page=2" in message
    assert "record_index=1" in message
    assert "external_player_id=999" in message
    assert "field=first_name" in message
    assert "reason=" in message
    assert "Authorization" not in message
    assert "test-secret" not in message


def test_legitimate_nullable_player_fields_and_partial_team_normalize_safely() -> None:
    payload = {
        "data": [
            {
                "id": 115,
                "first_name": "Roster",
                "last_name": "Player",
                "position": None,
                "jersey_number": None,
                "team": {
                    "id": 10,
                    "city": None,
                    "name": None,
                    "conference": None,
                    "division": None,
                },
            },
            {
                "id": 116,
                "first_name": "Free",
                "last_name": "Agent",
                "team": {"id": None},
                "team_id": None,
            },
        ],
        "meta": {"next_cursor": None, "per_page": 100},
    }

    players = _provider(
        lambda _: httpx.Response(200, json=payload)
    ).get_players().players

    assert players[0].team_external_id == "10"
    assert players[0].position == "N/A"
    assert players[0].jersey_number is None
    assert players[1].team_external_id is None
    assert players[1].position == "N/A"
    assert players[1].jersey_number is None


def test_malformed_player_id_still_fails_without_echoing_value() -> None:
    payload = {
        "data": [
            {
                "id": "Authorization test-secret",
                "first_name": "Invalid",
                "last_name": "Identity",
            }
        ],
        "meta": {"next_cursor": None, "per_page": 100},
    }

    with pytest.raises(NBAProviderRecordError) as error:
        _provider(lambda _: httpx.Response(200, json=payload)).get_players()

    message = str(error.value)
    assert "field=id" in message
    assert "external_player_id=unavailable" in message
    assert "Authorization" not in message
    assert "test-secret" not in message


def test_malformed_pagination_is_specific_and_does_not_echo_value() -> None:
    payload = {
        "data": [{"id": 115, "first_name": "Test", "last_name": "Player"}],
        "meta": {
            "next_cursor": "Authorization test-secret",
            "per_page": 100,
        },
    }

    with pytest.raises(NBAProviderPaginationError) as error:
        _provider(lambda _: httpx.Response(200, json=payload)).get_players()

    message = str(error.value)
    assert "endpoint=/v1/players" in message
    assert "page=1" in message
    assert "pagination validation failed" in message
    assert "field=meta.next_cursor" in message
    assert "value_category=string" in message
    assert "Authorization" not in message
    assert "test-secret" not in message


def test_malformed_envelope_uses_envelope_specific_error() -> None:
    with pytest.raises(
        NBAProviderEnvelopeError,
        match=r"endpoint=/v1/players page=1 response envelope validation failed",
    ):
        _provider(lambda _: httpx.Response(200, json={"data": {}})).get_players()


def test_rate_limit_retry_after_retries_same_page_then_succeeds(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(
            200,
            json={
                "data": [{"id": 115, "first_name": "Test", "last_name": "Player"}],
                "meta": {"next_cursor": None, "per_page": 100},
            },
        )

    logger_name = "app.providers.nba.balldontlie"
    monkeypatch.setattr(logging.getLogger(logger_name), "disabled", False)
    with caplog.at_level(logging.INFO, logger=logger_name):
        catalog = _provider(handler, sleep=sleeps.append).get_players()

    assert [player.external_id for player in catalog.players] == ["115"]
    assert len(requests) == 2
    assert requests[0].url == requests[1].url
    assert sleeps == [2.0]
    assert "retry 1/3" in caplog.text
    assert "normalized 1 catalog players" in caplog.text
    assert "test-secret" not in caplog.text


def test_retry_after_http_date_is_supported() -> None:
    responses = 0
    sleeps: list[float] = []

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal responses
        responses += 1
        if responses == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "Thu, 03 Sep 2026 12:00:05 GMT"},
            )
        return httpx.Response(200, json={"data": CURRENT_TEAM_PAYLOADS})

    provider = _provider(
        handler,
        sleep=sleeps.append,
        now=lambda: datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc),
    )

    provider.get_teams()

    assert sleeps == [5.0]


def test_malformed_retry_after_uses_bounded_fallback(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = 0
    sleeps: list[float] = []

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal responses
        responses += 1
        if responses == 1:
            return httpx.Response(429, headers={"Retry-After": "not-a-delay"})
        return httpx.Response(200, json={"data": CURRENT_TEAM_PAYLOADS})

    logger_name = "app.providers.nba.balldontlie"
    monkeypatch.setattr(logging.getLogger(logger_name), "disabled", False)
    with caplog.at_level(logging.WARNING, logger=logger_name):
        result = _provider(handler, sleep=sleeps.append).get_teams()

    assert len(result) == 30
    assert sleeps == [1.0]
    assert "malformed Retry-After" in caplog.text
    assert "not-a-delay" not in caplog.text


def test_rate_limit_retry_exhaustion_fails_clearly_without_secret() -> None:
    requests = 0
    sleeps: list[float] = []

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(429, headers={"Retry-After": "1"})

    with pytest.raises(
        NBAProviderRateLimitError,
        match="rate limit exceeded after 3 retries",
    ) as error:
        _provider(handler, sleep=sleeps.append).get_players()

    assert requests == 4
    assert sleeps == [1.0, 1.0, 1.0]
    assert "test-secret" not in str(error.value)


def test_parses_game_and_normalizes_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["start_date"] == "2026-01-01"
        assert request.url.params["end_date"] == "2026-01-02"
        assert request.url.params["seasons[]"] == "2026"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": 900,
                        "date": "2026-01-01",
                        "datetime": "2026-01-02T00:30:00.000Z",
                        "status": "Final",
                        "status_state": "final",
                        "period": 4,
                        "time": "",
                        "home_team_score": 112,
                        "visitor_team_score": 108,
                        "home_team_id": 10,
                        "visitor_team_id": 20,
                    },
                    {
                        "id": 901,
                        "date": "2026-01-02",
                        "status": "7:00 pm ET",
                        "status_state": "scheduled",
                        "period": 0,
                        "time": None,
                        "home_team_score": 0,
                        "visitor_team_score": 0,
                        "home_team_id": 20,
                        "visitor_team_id": 10,
                    }
                ],
                "meta": {"next_cursor": None, "per_page": 100},
            },
        )

    result = _provider(
        handler,
        now=lambda: datetime(2026, 1, 2, 1, tzinfo=timezone.utc),
    ).get_games(date(2026, 1, 1), date(2026, 1, 2), season=2026)

    assert result[0].status == "completed"
    assert result[0].home_score == 112
    assert result[0].period == 4
    assert result[0].clock is None
    assert result[0].fetched_at == datetime(2026, 1, 2, 1, tzinfo=timezone.utc)
    assert result[0].game_date.isoformat() == "2026-01-02T00:30:00+00:00"
    assert result[1].status == "scheduled"
    assert result[1].home_score is None
    assert result[1].game_date.isoformat() == "2026-01-02T00:00:00+00:00"


def test_game_normalization_preserves_live_overtime_clock_and_postponement() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": 902,
                        "date": "2026-11-14",
                        "datetime": "2026-11-15T00:00:00Z",
                        "status": "OT",
                        "status_state": "in_progress",
                        "period": 5,
                        "time": "01:04",
                        "postponed": False,
                        "home_team_score": 110,
                        "visitor_team_score": 108,
                        "home_team": TEAM,
                        "visitor_team": {**TEAM, "id": 20, "abbreviation": "BOS", "city": "Boston", "name": "Celtics", "full_name": "Boston Celtics", "conference": "East", "division": "Atlantic"},
                        "home_team_id": 10,
                        "visitor_team_id": 20,
                    },
                    {
                        "id": 903,
                        "date": "2026-11-14",
                        "status": "Postponed",
                        "status_state": "postponed",
                        "period": 0,
                        "time": " ",
                        "postponed": True,
                        "home_team_score": 0,
                        "visitor_team_score": 0,
                        "home_team_id": 10,
                        "visitor_team_id": 20,
                    },
                ],
                "meta": {"next_cursor": None, "per_page": 100},
            },
        )

    result = _provider(handler).get_games(
        date(2026, 11, 14), date(2026, 11, 14), season=2026
    )

    assert (result[0].status, result[0].period, result[0].clock) == (
        "in_progress",
        5,
        "01:04",
    )
    assert result[0].home_team is not None
    assert result[0].away_team is not None
    assert result[1].status == "postponed"
    assert result[1].is_postponed is True
    assert result[1].clock is None


def test_parses_stats_and_normalizes_missing_values() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": 800,
                        "min": "30:30",
                        "pts": 23,
                        "reb": 7,
                        "ast": 1,
                        "stl": None,
                        "blk": 0,
                        "turnover": 2,
                        "player": {
                            "id": 115,
                            "first_name": "Stephen",
                            "last_name": "Curry",
                        },
                        "team": TEAM,
                        "game": {
                            "id": 900,
                            "date": "2026-01-01",
                            "status": "Final",
                        },
                    }
                ],
                "meta": {"next_cursor": None, "per_page": 100},
            },
        )

    result = _provider(handler).get_player_game_stats(
        date(2026, 1, 1), date(2026, 1, 1)
    )

    assert result[0].minutes == Decimal("30.50")
    assert result[0].team_external_id == "10"
    assert result[0].steals == 0
    assert result[0].points == 23


@pytest.mark.parametrize(
    ("status", "exception"),
    [
        (401, NBAProviderAuthenticationError),
        (403, NBAProviderAuthenticationError),
        (404, NBAProviderNotFoundError),
        (429, NBAProviderRateLimitError),
        (500, NBAProviderUnavailableError),
        (503, NBAProviderUnavailableError),
    ],
)
def test_provider_http_failures_are_typed(status: int, exception: type[Exception]) -> None:
    provider = _provider(
        lambda _: httpx.Response(status, headers={"Retry-After": "15"}),
        sleep=lambda _: None,
    )

    with pytest.raises(exception):
        provider.get_teams()


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not-json"),
        httpx.Response(200, json={"unexpected": []}),
        httpx.Response(200, json={"data": [{"id": "invalid"}]}),
    ],
)
def test_malformed_provider_responses_fail_cleanly(response: httpx.Response) -> None:
    with pytest.raises(NBAProviderResponseError):
        _provider(lambda _: response).get_teams()


def test_network_failure_is_typed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    with pytest.raises(NBAProviderUnavailableError, match="network request failed"):
        _provider(handler).get_teams()


def test_repeated_pagination_cursor_is_rejected() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": 115,
                        "first_name": "Stephen",
                        "last_name": "Curry",
                    }
                ],
                "meta": {"next_cursor": 115, "per_page": 100},
            },
        )

    with pytest.raises(NBAProviderResponseError, match="repeated cursor"):
        _provider(handler).get_active_players()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {"data": [{"id": 115, "first_name": "Test", "last_name": "Player"}]},
            "missing pagination metadata",
        ),
        (
            {
                "data": [{"id": 115, "first_name": "Test", "last_name": "Player"}],
                "meta": {"next_cursor": None},
            },
            "pagination data",
        ),
        (
            {
                "data": [{"id": 115, "first_name": "Test", "last_name": "Player"}],
                "meta": {"next_cursor": 0, "per_page": 100},
            },
            "invalid cursor",
        ),
    ],
)
def test_active_player_snapshot_rejects_unverified_pagination(
    payload: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(NBAProviderResponseError, match=message):
        _provider(lambda _: httpx.Response(200, json=payload)).get_active_players()


def test_later_page_network_failure_does_not_return_a_partial_snapshot() -> None:
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        if requests == 1:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": 115, "first_name": "Test", "last_name": "Player"}
                    ],
                    "meta": {"next_cursor": 115, "per_page": 100},
                },
            )
        raise httpx.ConnectError("offline", request=request)

    with pytest.raises(NBAProviderUnavailableError, match="network request failed"):
        _provider(handler).get_active_players()

    assert requests == 2


def test_missing_api_key_fails_only_when_provider_is_constructed() -> None:
    with pytest.raises(NBAProviderConfigurationError, match="BALLDONTLIE_API_KEY"):
        BalldontlieProvider(None)
