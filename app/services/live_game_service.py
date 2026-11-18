from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass, field
from typing import Literal

from fastapi import WebSocket
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, with_loader_criteria
from starlette.websockets import WebSocketDisconnect

from app.config import settings
from app.models import Game, Player, Team
from app.queries import SportsRecordNotFound
from app.schemas import LiveGameUpdate, LivePlayerStatChange


logger = logging.getLogger(__name__)

DEFAULT_UPDATE_INTERVAL_SECONDS = 3.0
INITIAL_QUARTER_SECONDS = 12 * 60
FINAL_QUARTER = 4
POSSESSION_SECONDS_RANGE = (8, 24)
MOMENTUM_MIN = -100.0
MOMENTUM_MAX = 100.0
LIVE_STATUS_IN_PROGRESS = "in_progress"
LIVE_STATUS_COMPLETED = "completed"

LiveEventType = Literal[
    "made_two",
    "made_three",
    "missed_shot",
    "offensive_rebound",
    "defensive_rebound",
    "assist",
    "steal",
    "block",
    "turnover",
    "foul",
    "timeout",
]

SCORING_EVENTS: tuple[LiveEventType, ...] = ("made_two", "made_three")
NON_SCORING_EVENTS: tuple[LiveEventType, ...] = (
    "missed_shot",
    "offensive_rebound",
    "defensive_rebound",
    "assist",
    "steal",
    "block",
    "turnover",
    "foul",
    "timeout",
)


@dataclass(frozen=True)
class LivePlayer:
    id: int
    name: str
    team_id: int


@dataclass(frozen=True)
class LiveGameContext:
    game_id: int
    home_team_id: int
    away_team_id: int
    initial_home_score: int
    initial_away_score: int
    players: tuple[LivePlayer, ...]
    initial_player_stats: dict[int, dict[str, int]]


@dataclass
class PlayerLiveStats:
    points: int = 0
    rebounds: int = 0
    assists: int = 0
    steals: int = 0
    blocks: int = 0
    turnovers: int = 0


@dataclass
class LiveGameSimulation:
    context: LiveGameContext
    rng: random.Random
    quarter: int = 1
    seconds_remaining: int = INITIAL_QUARTER_SECONDS
    home_score: int = 0
    away_score: int = 0
    momentum_value: float = 0.0
    status: str = LIVE_STATUS_IN_PROGRESS
    player_stats: dict[int, PlayerLiveStats] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.home_score = self.context.initial_home_score
        self.away_score = self.context.initial_away_score
        for player in self.context.players:
            stats = self.context.initial_player_stats.get(player.id, {})
            self.player_stats[player.id] = PlayerLiveStats(
                points=stats.get("points", 0),
                rebounds=stats.get("rebounds", 0),
                assists=stats.get("assists", 0),
                steals=stats.get("steals", 0),
                blocks=stats.get("blocks", 0),
                turnovers=stats.get("turnovers", 0),
            )

    def next_update(self) -> LiveGameUpdate:
        if self.status == LIVE_STATUS_COMPLETED:
            return self._build_update("Game completed", [])

        self._advance_clock()
        if self.status == LIVE_STATUS_COMPLETED:
            return self._build_update("End of regulation", [])

        event_type = self._choose_event()
        team_id = self._choose_possession_team()
        primary_player = self._choose_player(team_id)
        supporting_player = self._choose_player(team_id, exclude_player_id=primary_player.id)

        if event_type == "made_two":
            return self._made_shot_update(team_id, primary_player, supporting_player, 2)
        elif event_type == "made_three":
            return self._made_shot_update(team_id, primary_player, supporting_player, 3)
        elif event_type == "offensive_rebound":
            return self._rebound_update(team_id, primary_player, "offensive", 4.0)
        elif event_type == "defensive_rebound":
            return self._rebound_update(team_id, primary_player, "defensive", 3.0)
        elif event_type == "assist":
            return self._single_stat_update(
                team_id,
                primary_player,
                f"{primary_player.name} created an assist chance",
                momentum=2.5,
                assists_delta=1,
            )
        elif event_type == "steal":
            return self._single_stat_update(
                team_id,
                primary_player,
                f"{primary_player.name} forced a steal",
                momentum=7.0,
                steals_delta=1,
            )
        elif event_type == "block":
            return self._single_stat_update(
                team_id,
                primary_player,
                f"{primary_player.name} blocked a shot",
                momentum=6.0,
                blocks_delta=1,
            )
        elif event_type == "turnover":
            stat_changes = self._apply_stat_change(primary_player, turnovers_delta=1)
            self._shift_momentum(self._opposing_team_id(team_id), 6.0)
            return self._build_update(
                f"{primary_player.name} committed a turnover",
                [stat_changes],
            )
        elif event_type == "foul":
            self._shift_momentum(self._opposing_team_id(team_id), 2.0)
            return self._build_update(f"{primary_player.name} was called for a foul", [])
        elif event_type == "timeout":
            self._cool_momentum()
            return self._build_update("Timeout called to slow the run", [])
        else:
            self._shift_momentum(self._opposing_team_id(team_id), 2.5)
            return self._build_update(f"{primary_player.name} missed a shot", [])

    def _made_shot_update(
        self,
        team_id: int,
        scorer: LivePlayer,
        assister: LivePlayer | None,
        points: int,
    ) -> LiveGameUpdate:
        self._add_points(team_id, points)
        stat_changes = [self._apply_stat_change(scorer, points_delta=points)]
        assist_probability = 0.68 if points == 2 else 0.74
        if assister and self.rng.random() < assist_probability:
            stat_changes.append(self._apply_stat_change(assister, assists_delta=1))

        self._shift_momentum(team_id, 8.0 if points == 2 else 11.0)
        return self._build_update(f"{scorer.name} made a {points}-pointer", stat_changes)

    def _rebound_update(
        self,
        team_id: int,
        player: LivePlayer,
        rebound_type: str,
        momentum: float,
    ) -> LiveGameUpdate:
        stat_change = self._apply_stat_change(player, rebounds_delta=1)
        self._shift_momentum(team_id, momentum)
        verb = "grabbed" if rebound_type == "offensive" else "secured"
        return self._build_update(
            f"{player.name} {verb} a {rebound_type} rebound",
            [stat_change],
        )

    def _single_stat_update(
        self,
        team_id: int,
        player: LivePlayer,
        recent_event: str,
        *,
        momentum: float,
        assists_delta: int = 0,
        steals_delta: int = 0,
        blocks_delta: int = 0,
    ) -> LiveGameUpdate:
        stat_change = self._apply_stat_change(
            player,
            assists_delta=assists_delta,
            steals_delta=steals_delta,
            blocks_delta=blocks_delta,
        )
        self._shift_momentum(team_id, momentum)
        return self._build_update(recent_event, [stat_change])

    def _build_update(
        self,
        recent_event: str,
        stat_changes: list[LivePlayerStatChange],
    ) -> LiveGameUpdate:
        return LiveGameUpdate(
            game_id=self.context.game_id,
            quarter=self.quarter,
            time_remaining=self._formatted_time_remaining(),
            home_score=self.home_score,
            away_score=self.away_score,
            recent_event=recent_event,
            momentum_value=round(self.momentum_value, 2),
            player_stat_changes=stat_changes,
            status=self.status,
        )

    def _advance_clock(self) -> None:
        if self.status == LIVE_STATUS_COMPLETED:
            return

        elapsed = self.rng.randint(*POSSESSION_SECONDS_RANGE)
        self.seconds_remaining = max(0, self.seconds_remaining - elapsed)
        if self.seconds_remaining == 0 and self.quarter < FINAL_QUARTER:
            self.quarter += 1
            self.seconds_remaining = INITIAL_QUARTER_SECONDS
        elif self.seconds_remaining == 0:
            self.status = LIVE_STATUS_COMPLETED

    def _choose_event(self) -> LiveEventType:
        if self.seconds_remaining < 120 and self.rng.random() < 0.08:
            return "timeout"
        return self.rng.choices(
            population=SCORING_EVENTS + NON_SCORING_EVENTS,
            weights=(
                0.28,
                0.12,
                0.18,
                0.08,
                0.12,
                0.05,
                0.05,
                0.04,
                0.04,
                0.03,
                0.01,
            ),
            k=1,
        )[0]

    def _choose_possession_team(self) -> int:
        lead = self.home_score - self.away_score
        home_probability = 0.5 - max(min(lead, 15), -15) / 90
        if self.rng.random() < home_probability:
            return self.context.home_team_id
        return self.context.away_team_id

    def _choose_player(
        self,
        team_id: int,
        exclude_player_id: int | None = None,
    ) -> LivePlayer:
        eligible_players = [
            player
            for player in self.context.players
            if player.team_id == team_id and player.id != exclude_player_id
        ]
        if not eligible_players:
            eligible_players = [
                player
                for player in self.context.players
                if player.id != exclude_player_id
            ]
        if not eligible_players:
            eligible_players = list(self.context.players)
        return self.rng.choice(eligible_players)

    def _add_points(self, team_id: int, points: int) -> None:
        if team_id == self.context.home_team_id:
            self.home_score += points
        else:
            self.away_score += points

    def _opposing_team_id(self, team_id: int) -> int:
        if team_id == self.context.home_team_id:
            return self.context.away_team_id
        return self.context.home_team_id

    def _shift_momentum(self, team_id: int, amount: float) -> None:
        direction = 1.0 if team_id == self.context.home_team_id else -1.0
        drift = self.rng.uniform(-1.5, 1.5)
        self.momentum_value = max(
            MOMENTUM_MIN,
            min(MOMENTUM_MAX, self.momentum_value + direction * amount + drift),
        )

    def _cool_momentum(self) -> None:
        self.momentum_value *= 0.75

    def _apply_stat_change(
        self,
        player: LivePlayer,
        *,
        points_delta: int = 0,
        rebounds_delta: int = 0,
        assists_delta: int = 0,
        steals_delta: int = 0,
        blocks_delta: int = 0,
        turnovers_delta: int = 0,
    ) -> LivePlayerStatChange:
        stats = self.player_stats[player.id]
        stats.points += points_delta
        stats.rebounds += rebounds_delta
        stats.assists += assists_delta
        stats.steals += steals_delta
        stats.blocks += blocks_delta
        stats.turnovers += turnovers_delta

        return LivePlayerStatChange(
            player_id=player.id,
            player_name=player.name,
            team_id=player.team_id,
            points_delta=points_delta,
            rebounds_delta=rebounds_delta,
            assists_delta=assists_delta,
            steals_delta=steals_delta,
            blocks_delta=blocks_delta,
            turnovers_delta=turnovers_delta,
            points_total=stats.points,
            rebounds_total=stats.rebounds,
            assists_total=stats.assists,
            steals_total=stats.steals,
            blocks_total=stats.blocks,
            turnovers_total=stats.turnovers,
        )

    def _formatted_time_remaining(self) -> str:
        minutes, seconds = divmod(self.seconds_remaining, 60)
        return f"{minutes:02d}:{seconds:02d}"


@dataclass
class ActiveLiveGame:
    simulation: LiveGameSimulation
    clients: set[WebSocket] = field(default_factory=set)
    task: asyncio.Task[None] | None = None


class LiveGameCapacityExceeded(RuntimeError):
    pass


class SimulationUnavailableError(ValueError):
    """Raised when truthful simulation inputs are not available."""

    pass


class LiveGameService:
    def __init__(
        self,
        update_interval_seconds: float = DEFAULT_UPDATE_INTERVAL_SECONDS,
        max_active_games: int = settings.live_game_max_active_games,
        max_clients_per_game: int = settings.live_game_max_clients_per_game,
        send_timeout_seconds: float = settings.live_game_send_timeout_seconds,
        allowed_origins: set[str] | None = None,
    ) -> None:
        self.update_interval_seconds = update_interval_seconds
        self.max_active_games = max_active_games
        self.max_clients_per_game = max_clients_per_game
        self.send_timeout_seconds = send_timeout_seconds
        self.allowed_origins = allowed_origins or {settings.frontend_url}
        self._active_games: dict[int, ActiveLiveGame] = {}
        self._lock = asyncio.Lock()

    @property
    def active_game_count(self) -> int:
        return len(self._active_games)

    def is_allowed_origin(self, origin: str | None) -> bool:
        if origin is None:
            return True
        return origin in self.allowed_origins

    def get_live_game_context(self, db: Session, game_id: int) -> LiveGameContext:
        statement = (
            select(Game)
            .options(
                selectinload(Game.home_team).selectinload(Team.players),
                selectinload(Game.away_team).selectinload(Team.players),
                with_loader_criteria(Player, Player.activity_status == "verified_active"),
            )
            .where(Game.id == game_id)
        )
        game = db.scalars(statement).one_or_none()
        if game is None:
            raise SportsRecordNotFound("Game", game_id)

        players = tuple(
            LivePlayer(
                id=player.id,
                name=f"{player.first_name} {player.last_name}",
                team_id=player.team_id,
            )
            for player in sorted(
                [*game.home_team.players, *game.away_team.players],
                key=lambda player: (player.team_id, player.last_name, player.first_name, player.id),
            )
        )
        participating_team_ids = {player.team_id for player in players}
        rosters_are_verified = (
            game.home_team.roster_verified_at is not None
            and game.away_team.roster_verified_at is not None
        )
        if (
            not rosters_are_verified
            or participating_team_ids != {game.home_team_id, game.away_team_id}
        ):
            raise SimulationUnavailableError(
                "Simulation unavailable because verified-current players are not "
                "available for both teams."
            )

        return LiveGameContext(
            game_id=game.id,
            home_team_id=game.home_team_id,
            away_team_id=game.away_team_id,
            # A simulation is a separate fictional run. Never use a stored real
            # game's final score or box score as mutable simulation state.
            initial_home_score=0,
            initial_away_score=0,
            players=players,
            initial_player_stats={},
        )

    async def stream_game(self, websocket: WebSocket, context: LiveGameContext) -> None:
        await websocket.accept()
        try:
            await self._connect(websocket, context)
        except LiveGameCapacityExceeded:
            await self._safe_close(websocket, code=1013)
            return

        try:
            while True:
                message = await websocket.receive()
                message_type = message.get("type")
                if message_type == "websocket.disconnect":
                    raise WebSocketDisconnect(
                        code=message.get("code", 1000),
                        reason=message.get("reason"),
                    )
                if message_type == "websocket.receive":
                    if message.get("bytes") is not None:
                        await self._safe_close(websocket, code=1003)
                        return
                    continue

                logger.warning("Unexpected websocket message type: %s", message_type)
                await self._safe_close(websocket, code=1003)
                return
        except WebSocketDisconnect:
            pass
        finally:
            await self._disconnect(websocket, context.game_id)

    async def _connect(self, websocket: WebSocket, context: LiveGameContext) -> None:
        async with self._lock:
            active_game = self._active_games.get(context.game_id)
            if active_game is None:
                if len(self._active_games) >= self.max_active_games:
                    raise LiveGameCapacityExceeded("Maximum active live games reached")
                simulation = LiveGameSimulation(
                    context=context,
                    rng=random.Random(context.game_id),
                )
                active_game = ActiveLiveGame(simulation=simulation)
                self._active_games[context.game_id] = active_game
                active_game.task = asyncio.create_task(self._run_broadcast_loop(context.game_id))

            if len(active_game.clients) >= self.max_clients_per_game:
                raise LiveGameCapacityExceeded("Maximum live game clients reached")
            active_game.clients.add(websocket)

    async def _disconnect(self, websocket: WebSocket, game_id: int) -> None:
        task_to_cancel: asyncio.Task[None] | None = None
        async with self._lock:
            active_game = self._active_games.get(game_id)
            if active_game is None:
                return

            active_game.clients.discard(websocket)
            if active_game.clients:
                return

            task_to_cancel = active_game.task
            self._active_games.pop(game_id, None)

        if task_to_cancel is not None:
            if task_to_cancel is asyncio.current_task():
                return

            task_to_cancel.cancel()
            try:
                await task_to_cancel
            except asyncio.CancelledError:
                pass

    async def _run_broadcast_loop(self, game_id: int) -> None:
        try:
            while True:
                await asyncio.sleep(self.update_interval_seconds)
                active_game = self._active_games.get(game_id)
                if active_game is None:
                    return

                update = active_game.simulation.next_update()
                await self._broadcast(game_id, update)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Live game simulation failed for game %s", game_id)
            await self._close_game(game_id, code=1011)

    async def _broadcast(self, game_id: int, update: LiveGameUpdate) -> None:
        active_game = self._active_games.get(game_id)
        if active_game is None:
            return

        stale_clients: list[WebSocket] = []
        payload = update.model_dump(mode="json")
        clients = tuple(active_game.clients)
        send_results = await asyncio.gather(
            *(self._send_update(client, payload) for client in clients),
            return_exceptions=True,
        )
        for client, result in zip(clients, send_results, strict=False):
            if result is False or isinstance(result, Exception):
                stale_clients.append(client)

        for client in stale_clients:
            await self._disconnect(client, game_id)

    async def _send_update(self, websocket: WebSocket, payload: dict[str, object]) -> bool:
        try:
            await asyncio.wait_for(
                websocket.send_json(payload),
                timeout=self.send_timeout_seconds,
            )
        except (asyncio.TimeoutError, RuntimeError, WebSocketDisconnect):
            return False
        return True

    async def shutdown(self) -> None:
        async with self._lock:
            game_ids = tuple(self._active_games)

        await asyncio.gather(
            *(self._close_game(game_id, code=1001) for game_id in game_ids),
            return_exceptions=True,
        )
        async with self._lock:
            tasks = [
                active_game.task
                for active_game in self._active_games.values()
                if active_game.task is not None
            ]

        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _close_game(self, game_id: int, code: int) -> None:
        task_to_cancel: asyncio.Task[None] | None = None
        async with self._lock:
            active_game = self._active_games.pop(game_id, None)
            if active_game is None:
                return

            clients = tuple(active_game.clients)
            active_game.clients.clear()
            task_to_cancel = active_game.task

        for client in clients:
            await self._safe_close(client, code=code)

        if task_to_cancel is not None and task_to_cancel is not asyncio.current_task():
            task_to_cancel.cancel()
            await asyncio.gather(task_to_cancel, return_exceptions=True)

    async def _safe_close(self, websocket: WebSocket, code: int) -> None:
        try:
            await websocket.close(code=code)
        except RuntimeError:
            pass


live_game_service = LiveGameService()
