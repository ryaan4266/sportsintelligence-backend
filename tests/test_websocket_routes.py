import asyncio
import random
import time

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from app.services.live_game_service import (
    ActiveLiveGame,
    DEFAULT_UPDATE_INTERVAL_SECONDS,
    LiveGameContext,
    LiveGameService,
    LiveGameSimulation,
    LivePlayer,
    live_game_service,
)
from app.models import Player
from app.schemas import LiveGameUpdate


@pytest.fixture(autouse=True)
def fast_live_updates() -> None:
    original_interval = live_game_service.update_interval_seconds
    original_max_active_games = live_game_service.max_active_games
    original_max_clients_per_game = live_game_service.max_clients_per_game
    live_game_service.update_interval_seconds = 0.02
    yield
    live_game_service.update_interval_seconds = original_interval
    live_game_service.max_active_games = original_max_active_games
    live_game_service.max_clients_per_game = original_max_clients_per_game


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


def test_live_game_stream_sends_typed_updates(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]

    with client.websocket_connect(f"/ws/games/{game_id}") as websocket:
        update = websocket.receive_json()

    assert update["game_id"] == game_id
    assert update["quarter"] == 1
    assert ":" in update["time_remaining"]
    assert update["home_score"] >= 0
    assert update["away_score"] >= 0
    assert update["recent_event"]
    assert -100 <= update["momentum_value"] <= 100
    assert "player_stat_changes" in update
    assert update["status"] in {"in_progress", "completed"}
    assert update["data_kind"] == "simulation"
    assert update["is_simulated"] is True


def test_multiple_clients_receive_same_game_stream(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]

    with (
        client.websocket_connect(f"/ws/games/{game_id}") as first_websocket,
        client.websocket_connect(f"/ws/games/{game_id}") as second_websocket,
    ):
        first_update = first_websocket.receive_json()
        second_update = second_websocket.receive_json()

        assert first_update["game_id"] == game_id
        assert second_update["game_id"] == game_id
        assert live_game_service.active_game_count == 1

    assert live_game_service.active_game_count == 0


def test_multiple_games_stream_concurrently(client: TestClient) -> None:
    games = client.get("/games").json()
    first_game_id = games[0]["id"]
    second_game_id = games[1]["id"]

    with (
        client.websocket_connect(f"/ws/games/{first_game_id}") as first_websocket,
        client.websocket_connect(f"/ws/games/{second_game_id}") as second_websocket,
    ):
        first_update = first_websocket.receive_json()
        second_update = second_websocket.receive_json()

        assert first_update["game_id"] == first_game_id
        assert second_update["game_id"] == second_game_id
        assert live_game_service.active_game_count == 2

    assert live_game_service.active_game_count == 0


def test_live_game_disconnect_cycle_cleans_up_resources(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]

    with client.websocket_connect(f"/ws/games/{game_id}") as websocket:
        websocket.receive_json()
        assert live_game_service.active_game_count == 1

    assert live_game_service.active_game_count == 0

    with client.websocket_connect(f"/ws/games/{game_id}") as websocket:
        update = websocket.receive_json()

    assert update["game_id"] == game_id
    assert live_game_service.active_game_count == 0


def test_live_game_updates_respect_configured_interval(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]
    start = time.monotonic()

    with client.websocket_connect(f"/ws/games/{game_id}") as websocket:
        websocket.receive_json()

    elapsed = time.monotonic() - start
    assert elapsed >= live_game_service.update_interval_seconds
    assert DEFAULT_UPDATE_INTERVAL_SECONDS == 3.0


def test_live_game_rejects_invalid_game_ids(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as disconnect:
        with client.websocket_connect("/ws/games/999"):
            pass

    assert disconnect.value.code == 1008


def test_simulation_reports_unavailable_without_verified_rosters(
    client: TestClient,
    db_session: Session,
) -> None:
    for player in db_session.query(Player).all():
        player.activity_status = "unverified"
    db_session.commit()
    game_id = client.get("/games").json()[0]["id"]

    with client.websocket_connect(f"/ws/games/{game_id}") as websocket:
        message = websocket.receive_json()
        assert message == {
            "type": "simulation_unavailable",
            "detail": (
                "Simulation unavailable because verified-current players are not "
                "available for both teams."
            ),
            "data_kind": "simulation",
            "is_simulated": True,
        }
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_json()

    assert disconnect.value.code == 1008


def test_simulation_context_does_not_reuse_stored_final_score(
    db_session: Session,
) -> None:
    context = live_game_service.get_live_game_context(db_session, 1)

    assert context.initial_home_score == 0
    assert context.initial_away_score == 0
    assert context.initial_player_stats == {}


def test_live_game_rejects_disallowed_origins(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]

    with pytest.raises(WebSocketDisconnect) as disconnect:
        with client.websocket_connect(
            f"/ws/games/{game_id}",
            headers={"origin": "https://attacker.example"},
        ):
            pass

    assert disconnect.value.code == 1008


def test_live_game_rejects_when_active_game_limit_is_reached(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]
    live_game_service.max_active_games = 0

    with client.websocket_connect(f"/ws/games/{game_id}") as websocket:
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_json()

    assert disconnect.value.code == 1013
    assert live_game_service.active_game_count == 0


def test_live_game_rejects_binary_messages(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]

    with client.websocket_connect(f"/ws/games/{game_id}") as websocket:
        websocket.send_bytes(b"not-json-control")
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_json()

    assert disconnect.value.code == 1003


def test_live_game_shutdown_cleans_up_active_streams(client: TestClient) -> None:
    game_id = client.get("/games").json()[0]["id"]

    with client.websocket_connect(f"/ws/games/{game_id}") as websocket:
        websocket.receive_json()
        assert live_game_service.active_game_count == 1

        anyio.run(live_game_service.shutdown)
        assert live_game_service.active_game_count == 0


@pytest.mark.anyio
async def test_slow_send_times_out_without_blocking_other_clients() -> None:
    service = LiveGameService(send_timeout_seconds=0.01)
    slow_websocket = SlowWebSocket()
    fast_websocket = FastWebSocket()
    payload = _live_update().model_dump(mode="json")

    results = await asyncio.gather(
        service._send_update(slow_websocket, payload),
        service._send_update(fast_websocket, payload),
    )

    assert results == [False, True]
    assert fast_websocket.sent_payloads == [payload]


@pytest.mark.anyio
async def test_stale_clients_are_removed_after_failed_broadcast() -> None:
    service = LiveGameService(send_timeout_seconds=0.01)
    simulation = LiveGameSimulation(context=_live_context(), rng=random.Random(1))
    failing_websocket = FailingWebSocket()
    service._active_games[1] = ActiveLiveGame(
        simulation=simulation,
        clients={failing_websocket},
    )

    await service._broadcast(1, _live_update())

    assert service.active_game_count == 0


def test_simulation_stops_scoring_after_regulation_ends() -> None:
    simulation = LiveGameSimulation(context=_live_context(), rng=random.Random(1))
    simulation.quarter = 4
    simulation.seconds_remaining = 1
    home_score = simulation.home_score
    away_score = simulation.away_score

    completed_update = simulation.next_update()
    later_update = simulation.next_update()

    assert completed_update.status == "completed"
    assert later_update.status == "completed"
    assert later_update.home_score == home_score
    assert later_update.away_score == away_score
    assert later_update.player_stat_changes == []


class FastWebSocket:
    def __init__(self) -> None:
        self.sent_payloads: list[dict[str, object]] = []

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent_payloads.append(payload)


class SlowWebSocket:
    async def send_json(self, payload: dict[str, object]) -> None:
        await asyncio.sleep(1)


class FailingWebSocket:
    async def send_json(self, payload: dict[str, object]) -> None:
        raise RuntimeError("client disconnected")


def _live_context() -> LiveGameContext:
    return LiveGameContext(
        game_id=1,
        home_team_id=1,
        away_team_id=2,
        initial_home_score=10,
        initial_away_score=9,
        players=(
            LivePlayer(id=1, name="Home Guard", team_id=1),
            LivePlayer(id=2, name="Away Guard", team_id=2),
        ),
        initial_player_stats={},
    )


def _live_update() -> LiveGameUpdate:
    return LiveGameUpdate(
        game_id=1,
        quarter=1,
        time_remaining="11:45",
        home_score=10,
        away_score=9,
        recent_event="Home Guard made a 2-pointer",
        momentum_value=5,
        player_stat_changes=[],
        status="in_progress",
    )
