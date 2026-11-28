from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models import (
    NCAAAthlete,
    NCAADataSyncRun,
    NCAAExternalPlayerIdentity,
    NCAAGame,
    NCAAPlayerGameStat,
    NCAASeason,
    NCAATeam,
    NCAATeamSeason,
)
from app.services.ncaa_normalization import (
    NCAADataValidationError,
    NormalizedGame,
    NormalizedPlayerGameBox,
    NormalizedPlayerGameStat,
    normalize_games,
    normalize_player_game_stats,
)
from app.services.ncaa_discrepancies import (
    NCAASyncError,
    SyncDiscrepancy,
    persist_sync_discrepancies,
    sanitize_failure_message,
    sync_discrepancy_fingerprint,
)
from app.services.ncaa_sync import SUPPORTED_SEASONS


PROVIDER = "cbbd"
GAME_LEVEL_DATASET = "game_level"
MILLISECOND = timedelta(milliseconds=1)
DEFAULT_GAME_RESPONSE_LIMIT = 3_000
DEFAULT_PLAYER_GAME_RESPONSE_LIMIT = 1_000
DEFAULT_MINIMUM_WINDOW = timedelta(hours=1)


class GameLevelProviderClient(Protocol):
    request_count: int

    def get_games(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> list[dict[str, Any]]: ...

    def get_game_player_stats(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class UTCDateWindow:
    """An inclusive, millisecond-aligned UTC provider query window."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        for name, value in (("start", self.start), ("end", self.end)):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"window {name} must be timezone-aware")
            if value.utcoffset() != timedelta(0):
                raise ValueError(f"window {name} must be UTC")
            if value.microsecond % 1_000:
                raise ValueError(
                    f"window {name} must be aligned to provider milliseconds"
                )
        if self.start > self.end:
            raise ValueError("window start must be before or equal to window end")

    @property
    def inclusive_span(self) -> timedelta:
        return self.end - self.start + MILLISECOND

    def split(self, minimum_span: timedelta) -> tuple[UTCDateWindow, UTCDateWindow]:
        if minimum_span < MILLISECOND:
            raise ValueError("minimum_span must be at least one millisecond")
        if self.inclusive_span < minimum_span * 2:
            raise NCAASyncError(
                "provider response reached its cap at the minimum window size"
            )
        total_milliseconds = self.inclusive_span // MILLISECOND
        left_milliseconds = total_milliseconds // 2
        left_end = self.start + MILLISECOND * (left_milliseconds - 1)
        right_start = left_end + MILLISECOND
        return (
            UTCDateWindow(self.start, left_end),
            UTCDateWindow(right_start, self.end),
        )


def build_utc_windows(
    start: datetime,
    end: datetime,
    *,
    window_days: int = 14,
) -> tuple[UTCDateWindow, ...]:
    if isinstance(window_days, bool) or not 1 <= window_days <= 31:
        raise ValueError("window_days must be between 1 and 31")
    normalized_start = _require_utc_millisecond(start, "start")
    normalized_end = _require_utc_millisecond(end, "end")
    if normalized_start > normalized_end:
        raise ValueError("start must be before or equal to end")
    window_span = timedelta(days=window_days)
    windows: list[UTCDateWindow] = []
    cursor = normalized_start
    while cursor <= normalized_end:
        window_end = min(cursor + window_span - MILLISECOND, normalized_end)
        windows.append(UTCDateWindow(cursor, window_end))
        cursor = window_end + MILLISECOND
    return tuple(windows)


@dataclass(frozen=True)
class GameLevelSyncSummary:
    season: int
    dry_run: bool
    provider_requests: int
    requested_windows: int
    applied_windows: int
    skipped_windows: int
    split_windows: int
    games_received: int
    player_rows_received: int
    games_created: int
    games_updated: int
    games_unchanged: int
    player_rows_created: int
    player_rows_updated: int
    player_rows_unchanged: int
    supporting_records_created: int
    discrepancies: tuple[SyncDiscrepancy, ...]

    @property
    def discrepancy_counts(self) -> dict[str, int]:
        return dict(Counter(row.code for row in self.discrepancies))


@dataclass(frozen=True)
class SyncWindowActivity:
    window_start: datetime
    window_end: datetime
    outcome: Literal["skipped", "split", "flushed", "committed"]
    transaction_state: Literal[
        "not_started", "audit_retained", "flushed", "committed"
    ]
    records_applied: int


@dataclass(frozen=True)
class SyncFailureContext:
    code: str
    phase: str
    original_exception_type: str
    original_message: str
    failed_window_start: datetime | None
    failed_window_end: datetime | None
    reconciliation_began: bool
    failed_window_reconciliation_began: bool
    rollback_outcome: Literal["not_attempted", "succeeded", "failed"]
    rollback_error_type: str | None
    rollback_error_message: str | None
    execute_audit_may_be_retained: bool
    execute_audit_outcome: Literal[
        "not_applicable",
        "failed_recorded",
        "running_may_be_retained",
        "commit_state_unknown",
    ]
    audit_error_type: str | None
    audit_error_message: str | None
    domain_commit_state: Literal[
        "none_committed", "earlier_windows_committed", "unknown"
    ]
    completed_windows: tuple[SyncWindowActivity, ...]


class GameLevelSyncFailure(NCAASyncError):
    """Synchronization failure with bounded evidence for durable reporting."""

    def __init__(
        self,
        context: SyncFailureContext,
        partial_summary: GameLevelSyncSummary,
    ) -> None:
        self.context = context
        self.partial_summary = partial_summary
        super().__init__(
            f"{context.code} during {context.phase}: "
            f"{context.original_exception_type}: {context.original_message}"
        )


@dataclass
class _SyncExecutionState:
    current_window: UTCDateWindow | None = None
    phase: str = "initialization"
    reconciliation_began: bool = False
    current_window_reconciliation_began: bool = False
    rollback_outcome: Literal[
        "not_attempted", "succeeded", "failed"
    ] = "not_attempted"
    rollback_error_type: str | None = None
    rollback_error_message: str | None = None
    execute_audit_may_be_retained: bool = False
    execute_audit_outcome: Literal[
        "not_applicable",
        "failed_recorded",
        "running_may_be_retained",
        "commit_state_unknown",
    ] = "not_applicable"
    audit_error_type: str | None = None
    audit_error_message: str | None = None
    completed_windows: list[SyncWindowActivity] = field(default_factory=list)


@dataclass
class _Counts:
    applied_windows: int = 0
    skipped_windows: int = 0
    split_windows: int = 0
    games_received: int = 0
    player_rows_received: int = 0
    games_created: int = 0
    games_updated: int = 0
    games_unchanged: int = 0
    player_rows_created: int = 0
    player_rows_updated: int = 0
    player_rows_unchanged: int = 0
    supporting_records_created: int = 0

    @property
    def records_applied(self) -> int:
        return (
            self.games_created
            + self.games_updated
            + self.player_rows_created
            + self.player_rows_updated
        )


@dataclass(frozen=True)
class _DeduplicatedPlayers:
    players: tuple[NormalizedPlayerGameStat, ...]
    conflicting_players: tuple[NormalizedPlayerGameStat, ...]


@dataclass(frozen=True)
class CappedResponseWindow:
    endpoint: str
    records_received: int
    children: tuple[UTCDateWindow, UTCDateWindow]


def split_capped_response_window(
    window: UTCDateWindow,
    games: list[dict[str, Any]],
    player_boxes: list[dict[str, Any]],
    *,
    game_response_limit: int = DEFAULT_GAME_RESPONSE_LIMIT,
    player_game_response_limit: int = DEFAULT_PLAYER_GAME_RESPONSE_LIMIT,
    minimum_window: timedelta = DEFAULT_MINIMUM_WINDOW,
) -> CappedResponseWindow | None:
    """Return the deterministic child windows required by a capped response."""
    if game_response_limit < 1 or player_game_response_limit < 1:
        raise ValueError("provider response limits must be positive")
    if minimum_window < MILLISECOND:
        raise ValueError("minimum_window must be at least one millisecond")
    if len(games) >= game_response_limit:
        endpoint = "/games"
        records_received = len(games)
    else:
        distinct_box_games = _distinct_provider_ids(player_boxes, "gameId")
        if len(distinct_box_games) < player_game_response_limit:
            return None
        endpoint = "/games/players"
        records_received = len(distinct_box_games)
    return CappedResponseWindow(
        endpoint=endpoint,
        records_received=records_received,
        children=window.split(minimum_window),
    )


class _WindowSplitRequired(NCAASyncError):
    def __init__(self, capped: CappedResponseWindow) -> None:
        self.endpoint = capped.endpoint
        self.records_received = capped.records_received
        self.children = capped.children
        super().__init__(
            f"{capped.endpoint} response reached its documented cap "
            f"({capped.records_received}); split the UTC window"
        )


class NCAAGameSynchronizationService:
    """Bounded, idempotent NCAA game and player-box synchronization."""

    def __init__(
        self,
        session: Session,
        client: GameLevelProviderClient,
        *,
        min_refresh_minutes: int | None = None,
        game_response_limit: int = DEFAULT_GAME_RESPONSE_LIMIT,
        player_game_response_limit: int = DEFAULT_PLAYER_GAME_RESPONSE_LIMIT,
        minimum_window: timedelta = DEFAULT_MINIMUM_WINDOW,
    ) -> None:
        self.session = session
        self.client = client
        self.min_refresh_minutes = (
            settings.ncaa_sync_min_refresh_minutes
            if min_refresh_minutes is None
            else min_refresh_minutes
        )
        self.game_response_limit = game_response_limit
        self.player_game_response_limit = player_game_response_limit
        self.minimum_window = minimum_window
        if self.min_refresh_minutes < 0:
            raise ValueError("min_refresh_minutes cannot be negative")
        if self.game_response_limit < 1 or self.player_game_response_limit < 1:
            raise ValueError("provider response limits must be positive")
        if self.minimum_window < MILLISECOND:
            raise ValueError("minimum_window must be at least one millisecond")

    def sync_range(
        self,
        season: int,
        *,
        start: datetime,
        end: datetime,
        window_days: int = 14,
        dry_run: bool = False,
        force: bool = False,
    ) -> GameLevelSyncSummary:
        if season not in SUPPORTED_SEASONS:
            raise ValueError(
                f"season {season} is unsupported; choose one of "
                f"{sorted(SUPPORTED_SEASONS)}"
            )
        windows = build_utc_windows(start, end, window_days=window_days)
        counts = _Counts()
        discrepancies: list[SyncDiscrepancy] = []
        started_requests = self.client.request_count
        state = _SyncExecutionState()
        self._execution_state = state
        try:
            for window in windows:
                self._sync_window(
                    season,
                    window,
                    counts,
                    discrepancies,
                    dry_run=dry_run,
                    force=force,
                )
            summary = self._build_summary(
                season,
                dry_run,
                started_requests,
                len(windows),
                counts,
                discrepancies,
            )
            if dry_run:
                state.phase = "dry_run_rollback"
                try:
                    self.session.rollback()
                except Exception as exc:
                    state.rollback_outcome = "failed"
                    state.rollback_error_type = type(exc).__name__
                    state.rollback_error_message = _bounded_exception_message(exc)
                    raise self._build_failure(
                        exc,
                        summary,
                        dry_run=dry_run,
                        state=state,
                    ) from exc
                state.rollback_outcome = "succeeded"
            return summary
        except GameLevelSyncFailure:
            raise
        except Exception as exc:
            if state.rollback_outcome == "not_attempted":
                try:
                    self.session.rollback()
                except Exception as rollback_exc:
                    state.rollback_outcome = "failed"
                    state.rollback_error_type = type(rollback_exc).__name__
                    state.rollback_error_message = _bounded_exception_message(
                        rollback_exc
                    )
                else:
                    state.rollback_outcome = "succeeded"
            summary = self._build_summary(
                season,
                dry_run,
                started_requests,
                len(windows),
                counts,
                discrepancies,
            )
            raise self._build_failure(
                exc,
                summary,
                dry_run=dry_run,
                state=state,
            ) from exc

    def _build_summary(
        self,
        season: int,
        dry_run: bool,
        started_requests: int,
        requested_windows: int,
        counts: _Counts,
        discrepancies: list[SyncDiscrepancy],
    ) -> GameLevelSyncSummary:
        return GameLevelSyncSummary(
            season=season,
            dry_run=dry_run,
            provider_requests=self.client.request_count - started_requests,
            requested_windows=requested_windows,
            applied_windows=counts.applied_windows,
            skipped_windows=counts.skipped_windows,
            split_windows=counts.split_windows,
            games_received=counts.games_received,
            player_rows_received=counts.player_rows_received,
            games_created=counts.games_created,
            games_updated=counts.games_updated,
            games_unchanged=counts.games_unchanged,
            player_rows_created=counts.player_rows_created,
            player_rows_updated=counts.player_rows_updated,
            player_rows_unchanged=counts.player_rows_unchanged,
            supporting_records_created=counts.supporting_records_created,
            discrepancies=tuple(discrepancies),
        )

    def _build_failure(
        self,
        exc: Exception,
        summary: GameLevelSyncSummary,
        *,
        dry_run: bool,
        state: _SyncExecutionState,
    ) -> GameLevelSyncFailure:
        phase = getattr(exc, "sync_failure_phase", state.phase)
        client_code = None
        if phase == "runtime_response_verification":
            phase = getattr(self.client, "sync_failure_phase", phase)
            client_code = getattr(self.client, "sync_failure_code", None)
        code = getattr(
            exc,
            "sync_failure_code",
            client_code or {
                "audit_freshness_check": "audit_freshness_check_failed",
                "execute_audit_start": "execute_audit_start_failed",
                "runtime_response_verification": (
                    "runtime_response_verification_failed"
                ),
                "runtime_artifact_verification": (
                    "runtime_artifact_verification_failed"
                ),
                "recursive_window_synchronization": (
                    "recursive_window_synchronization_failed"
                ),
                "response_normalization": "response_normalization_failed",
                "database_reconciliation": "database_reconciliation_failed",
                "discrepancy_persistence": "discrepancy_persistence_failed",
                "dry_run_flush": "dry_run_flush_failed",
                "transaction_commit": "transaction_commit_failed",
                "execute_audit_failure_recording": (
                    "execute_audit_failure_recording_failed"
                ),
                "dry_run_rollback": "dry_run_rollback_failed",
            }.get(phase, "synchronization_failed"),
        )
        committed = any(
            activity.outcome == "committed"
            for activity in state.completed_windows
        )
        if state.rollback_outcome == "failed" or phase == "transaction_commit":
            domain_commit_state = "unknown"
        elif dry_run:
            domain_commit_state = "none_committed"
        elif committed:
            domain_commit_state = "earlier_windows_committed"
        else:
            domain_commit_state = "none_committed"
        window = state.current_window
        return GameLevelSyncFailure(
            SyncFailureContext(
                code=str(code),
                phase=str(phase),
                original_exception_type=type(exc).__name__,
                original_message=_bounded_exception_message(exc),
                failed_window_start=window.start if window else None,
                failed_window_end=window.end if window else None,
                reconciliation_began=state.reconciliation_began,
                failed_window_reconciliation_began=(
                    state.current_window_reconciliation_began
                ),
                rollback_outcome=state.rollback_outcome,
                rollback_error_type=state.rollback_error_type,
                rollback_error_message=state.rollback_error_message,
                execute_audit_may_be_retained=(
                    state.execute_audit_may_be_retained
                ),
                execute_audit_outcome=state.execute_audit_outcome,
                audit_error_type=state.audit_error_type,
                audit_error_message=state.audit_error_message,
                domain_commit_state=domain_commit_state,
                completed_windows=tuple(state.completed_windows),
            ),
            summary,
        )

    def _sync_window(
        self,
        season_year: int,
        window: UTCDateWindow,
        counts: _Counts,
        discrepancies: list[SyncDiscrepancy],
        *,
        dry_run: bool,
        force: bool,
    ) -> None:
        state = self._execution_state
        state.current_window = window
        state.current_window_reconciliation_began = False
        state.phase = "audit_freshness_check"
        if not force and self._is_fresh(season_year, window):
            counts.skipped_windows += 1
            state.completed_windows.append(
                SyncWindowActivity(
                    window_start=window.start,
                    window_end=window.end,
                    outcome="skipped",
                    transaction_state="not_started",
                    records_applied=0,
                )
            )
            return

        started_requests = self.client.request_count
        discrepancy_start = len(discrepancies)
        run = None
        try:
            if not dry_run:
                state.phase = "execute_audit_start"
                state.execute_audit_may_be_retained = True
                state.execute_audit_outcome = "commit_state_unknown"
                run = self._start_run(season_year, window)
                state.execute_audit_outcome = "running_may_be_retained"
            state.phase = "runtime_response_verification"
            raw_games = self.client.get_games(
                season_year,
                start_date=window.start,
                end_date=window.end,
            )
            raw_boxes = self.client.get_game_player_stats(
                season_year,
                start_date=window.start,
                end_date=window.end,
            )
            capped = split_capped_response_window(
                window,
                raw_games,
                raw_boxes,
                game_response_limit=self.game_response_limit,
                player_game_response_limit=self.player_game_response_limit,
                minimum_window=self.minimum_window,
            )
            if capped is not None:
                state.phase = "recursive_window_synchronization"
                raise _WindowSplitRequired(capped)

            state.phase = "response_normalization"
            games = self._normalize_game_rows(
                raw_games, season_year, window, discrepancies
            )
            boxes = self._normalize_box_rows(
                raw_boxes, season_year, window, discrepancies
            )
            counts.games_received += len(raw_games)
            raw_player_rows = _raw_player_count(raw_boxes)
            counts.player_rows_received += raw_player_rows
            applied_before = counts.records_applied
            state.phase = "database_reconciliation"
            state.reconciliation_began = True
            state.current_window_reconciliation_began = True
            self._apply_window(
                season_year,
                window,
                games,
                boxes,
                counts,
                discrepancies,
                run,
            )
            if run is not None:
                state.phase = "discrepancy_persistence"
                persist_sync_discrepancies(
                    self.session,
                    run,
                    discrepancies[discrepancy_start:],
                    season_year=season_year,
                )
                run.status = "succeeded"
                run.request_count = self.client.request_count - started_requests
                run.records_received = len(raw_games) + raw_player_rows
                run.records_applied = counts.records_applied - applied_before
                run.completed_at = datetime.now(UTC)
                state.phase = "transaction_commit"
                self.session.commit()
                state.execute_audit_may_be_retained = False
                state.execute_audit_outcome = "not_applicable"
                outcome = "committed"
                transaction_state = "committed"
            else:
                state.phase = "dry_run_flush"
                self.session.flush()
                outcome = "flushed"
                transaction_state = "flushed"
            counts.applied_windows += 1
            state.completed_windows.append(
                SyncWindowActivity(
                    window_start=window.start,
                    window_end=window.end,
                    outcome=outcome,
                    transaction_state=transaction_state,
                    records_applied=counts.records_applied - applied_before,
                )
            )
        except _WindowSplitRequired as exc:
            discrepancies.append(
                _discrepancy(
                    window,
                    code="response_cap_reached",
                    severity="warning",
                    dataset="coverage",
                    message=sanitize_failure_message(exc),
                    details={"endpoint": exc.endpoint},
                )
            )
            cleanup_succeeded = self._record_failed_run(
                run,
                started_requests,
                exc,
                state,
                season_year=season_year,
                discrepancies=discrepancies[discrepancy_start:],
            )
            if run is not None and not cleanup_succeeded:
                state.phase = "execute_audit_failure_recording"
                raise NCAASyncError(
                    "could not persist the failed split-window audit"
                ) from exc
            left, right = exc.children
            counts.split_windows += 1
            state.completed_windows.append(
                SyncWindowActivity(
                    window_start=window.start,
                    window_end=window.end,
                    outcome="split",
                    transaction_state=(
                        "audit_retained" if run is not None else "not_started"
                    ),
                    records_applied=0,
                )
            )
            self._sync_window(
                season_year,
                left,
                counts,
                discrepancies,
                dry_run=dry_run,
                force=True,
            )
            self._sync_window(
                season_year,
                right,
                counts,
                discrepancies,
                dry_run=dry_run,
                force=True,
            )
        except Exception as exc:
            self._record_failed_run(
                run,
                started_requests,
                exc,
                state,
                season_year=season_year,
                discrepancies=discrepancies[discrepancy_start:],
            )
            raise

    def _normalize_game_rows(
        self,
        rows: list[dict[str, Any]],
        season: int,
        window: UTCDateWindow,
        discrepancies: list[SyncDiscrepancy],
    ) -> tuple[NormalizedGame, ...]:
        normalized: list[NormalizedGame] = []
        for row in rows:
            try:
                game = normalize_games([row], season)[0]
                _validate_inside_window(game.start_date, window, "game")
                normalized.append(game)
            except (NCAADataValidationError, NCAASyncError) as exc:
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="invalid_game_record",
                        severity="error",
                        dataset="games",
                        message=sanitize_failure_message(exc),
                        provider_game_id=_safe_identifier(row.get("id")),
                    )
                )
        return _deduplicate_games(normalized, window, discrepancies)

    def _normalize_box_rows(
        self,
        rows: list[dict[str, Any]],
        season: int,
        window: UTCDateWindow,
        discrepancies: list[SyncDiscrepancy],
    ) -> tuple[NormalizedPlayerGameBox, ...]:
        normalized: list[NormalizedPlayerGameBox] = []
        for row in rows:
            try:
                raw_players = row.get("players")
                if not isinstance(raw_players, list) or not all(
                    isinstance(player, dict) for player in raw_players
                ):
                    raise NCAADataValidationError(
                        "player game box.players must be a list of objects"
                    )
                box = normalize_player_game_stats(
                    [{**row, "players": []}], season
                )[0]
                _validate_inside_window(box.start_date, window, "player game box")
            except (NCAADataValidationError, NCAASyncError) as exc:
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="invalid_player_box",
                        severity="error",
                        dataset="player_game_stats",
                        message=sanitize_failure_message(exc),
                        provider_game_id=_safe_identifier(row.get("gameId")),
                        provider_team_id=_safe_identifier(row.get("teamId")),
                    )
                )
                continue

            valid_players: list[NormalizedPlayerGameStat] = []
            for player in raw_players:
                try:
                    player_box = normalize_player_game_stats(
                        [{**row, "players": [player]}], season
                    )[0]
                    valid_players.append(player_box.players[0])
                except NCAADataValidationError as exc:
                    discrepancies.append(
                        _discrepancy(
                            window,
                            code="invalid_player_record",
                            severity="error",
                            dataset="player_game_stats",
                            message=sanitize_failure_message(exc),
                            provider_game_id=box.game_provider_id,
                            provider_team_id=box.team_provider_id,
                            provider_player_id=_safe_identifier(
                                player.get("athleteId")
                            ),
                        )
                    )
            normalized.append(
                replace(
                    box,
                    players=tuple(
                        sorted(
                            valid_players,
                            key=lambda player: player.athlete.provider_id,
                        )
                    ),
                )
            )
        return _deduplicate_boxes(normalized, window, discrepancies)

    def _apply_window(
        self,
        season_year: int,
        window: UTCDateWindow,
        games: tuple[NormalizedGame, ...],
        boxes: tuple[NormalizedPlayerGameBox, ...],
        counts: _Counts,
        discrepancies: list[SyncDiscrepancy],
        run: NCAADataSyncRun | None,
    ) -> None:
        season = self.session.scalar(
            select(NCAASeason).where(NCAASeason.ending_year == season_year)
        )
        if season is None:
            raise NCAASyncError(
                f"Division I directory for {season_year} is missing; "
                "sync directory first"
            )
        division_i_teams = self.session.scalars(
            select(NCAATeam)
            .join(NCAATeamSeason, NCAATeamSeason.team_id == NCAATeam.id)
            .where(
                NCAATeam.provider == PROVIDER,
                NCAATeamSeason.season_id == season.id,
                NCAATeamSeason.is_division_i.is_(True),
            )
        ).all()
        if not division_i_teams:
            raise NCAASyncError(
                f"Division I directory for {season_year} is empty; "
                "sync directory first"
            )
        quarantined_game_ids = _quarantine_empty_final_game_boxes(
            games,
            boxes,
            window,
            discrepancies,
        )
        if quarantined_game_ids:
            games = tuple(
                game
                for game in games
                if game.provider_id not in quarantined_game_ids
            )
            boxes = tuple(
                box
                for box in boxes
                if box.game_provider_id not in quarantined_game_ids
            )
        division_i_ids = {team.provider_team_id for team in division_i_teams}
        incoming_team_ids = {
            provider_id
            for game in games
            for provider_id in (
                game.home_team_provider_id,
                game.away_team_provider_id,
            )
        }
        teams = {
            team.provider_team_id: team
            for team in self.session.scalars(
                select(NCAATeam).where(
                    NCAATeam.provider == PROVIDER,
                    NCAATeam.provider_team_id.in_(incoming_team_ids),
                )
            ).all()
        }
        teams.update({team.provider_team_id: team for team in division_i_teams})
        team_ids = [team.id for team in teams.values()]
        memberships = {
            membership.team_id: membership
            for membership in self.session.scalars(
                select(NCAATeamSeason).where(
                    NCAATeamSeason.season_id == season.id,
                    NCAATeamSeason.team_id.in_(team_ids),
                )
            ).all()
        } if team_ids else {}

        existing_window_games = self.session.scalars(
            select(NCAAGame).where(
                NCAAGame.provider == PROVIDER,
                NCAAGame.season_id == season.id,
                NCAAGame.start_date >= window.start,
                NCAAGame.start_date <= window.end,
            )
        ).all()
        incoming_game_ids = {game.provider_id for game in games}
        for existing in existing_window_games:
            if (
                existing.provider_game_id not in incoming_game_ids
                and existing.provider_game_id not in quarantined_game_ids
            ):
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="historical_game_omitted",
                        severity="warning",
                        dataset="coverage",
                        message=(
                            "a previously ingested game was omitted from the "
                            "provider window; the stored row was preserved"
                        ),
                        provider_game_id=existing.provider_game_id,
                    )
                )

        existing_games = {
            game.provider_game_id: game
            for game in self.session.scalars(
                select(NCAAGame).where(
                    NCAAGame.provider == PROVIDER,
                    NCAAGame.provider_game_id.in_(incoming_game_ids),
                )
            ).all()
        } if incoming_game_ids else {}
        observed_at = datetime.now(UTC)
        stored_games: dict[str, NCAAGame] = {}
        reported_non_d1: set[str] = set()
        for row in games:
            if row.home_team_provider_id == row.away_team_provider_id:
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="ambiguous_game_teams",
                        severity="error",
                        dataset="games",
                        message="home and away provider team IDs are identical",
                        provider_game_id=row.provider_id,
                    )
                )
                continue
            game = existing_games.get(row.provider_id)
            if game is not None and game.season_id != season.id:
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="game_season_identity_conflict",
                        severity="error",
                        dataset="games",
                        message=(
                            "provider game ID is already assigned to another season"
                        ),
                        provider_game_id=row.provider_id,
                    )
                )
                continue
            if not {
                row.home_team_provider_id,
                row.away_team_provider_id,
            }.intersection(division_i_ids):
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="non_division_i_game_skipped",
                        severity="info",
                        dataset="games",
                        message=(
                            "neither participant belongs to the authoritative "
                            "Division I population"
                        ),
                        provider_game_id=row.provider_id,
                    )
                )
                continue
            home_team = self._ensure_team(
                season,
                row.home_team_provider_id,
                row.home_team_name,
                row.home_team_provider_id in division_i_ids,
                teams,
                memberships,
                counts,
                observed_at,
                run,
            )
            away_team = self._ensure_team(
                season,
                row.away_team_provider_id,
                row.away_team_name,
                row.away_team_provider_id in division_i_ids,
                teams,
                memberships,
                counts,
                observed_at,
                run,
            )
            for provider_team_id in (
                row.home_team_provider_id,
                row.away_team_provider_id,
            ):
                if (
                    provider_team_id not in division_i_ids
                    and provider_team_id not in reported_non_d1
                ):
                    reported_non_d1.add(provider_team_id)
                    discrepancies.append(
                        _discrepancy(
                            window,
                            code="non_division_i_opponent",
                            severity="info",
                            dataset="games",
                            message=(
                                "provider-backed opponent retained with a "
                                "non-Division-I season membership"
                            ),
                            provider_game_id=row.provider_id,
                            provider_team_id=provider_team_id,
                        )
                    )

            values: dict[str, object] = {
                "provider_source_id": (
                    row.provider_source_id
                    if row.provider_source_id is not None
                    else game.provider_source_id if game is not None else None
                ),
                "home_team_id": home_team.id,
                "away_team_id": away_team.id,
                "start_date": row.start_date,
                "season_type": row.season_type,
                "status": row.status,
                "neutral_site": row.neutral_site,
                "conference_game": row.conference_game,
                "home_score": row.home_score,
                "away_score": row.away_score,
                "observed_at": observed_at,
                "last_sync_run_id": run.id if run else None,
            }
            if game is None:
                game = NCAAGame(
                    provider=PROVIDER,
                    provider_game_id=row.provider_id,
                    season_id=season.id,
                    **values,
                )
                self.session.add(game)
                existing_games[row.provider_id] = game
                counts.games_created += 1
            else:
                if (
                    game.home_team_id != home_team.id
                    or game.away_team_id != away_team.id
                ):
                    discrepancies.append(
                        _discrepancy(
                            window,
                            code="provider_game_team_correction",
                            severity="warning",
                            dataset="games",
                            message=(
                                "provider changed a stored game participant; "
                                "the provider-ID keyed row was updated"
                            ),
                            provider_game_id=row.provider_id,
                        )
                    )
                state = _apply_values(game, values)
                if state == "updated":
                    counts.games_updated += 1
                else:
                    counts.games_unchanged += 1
            self.session.flush()
            stored_games[row.provider_id] = game

        self._apply_player_boxes(
            window,
            boxes,
            stored_games,
            teams,
            counts,
            discrepancies,
            observed_at,
            run,
        )

    def _ensure_team(
        self,
        season: NCAASeason,
        provider_team_id: str,
        name: str,
        is_division_i: bool,
        teams: dict[str, NCAATeam],
        memberships: dict[int, NCAATeamSeason],
        counts: _Counts,
        observed_at: datetime,
        run: NCAADataSyncRun | None,
    ) -> NCAATeam:
        team = teams.get(provider_team_id)
        if team is None:
            team = NCAATeam(
                provider=PROVIDER,
                provider_team_id=provider_team_id,
                school=name,
                display_name=name,
                observed_at=observed_at,
                last_sync_run_id=run.id if run else None,
            )
            self.session.add(team)
            self.session.flush()
            teams[provider_team_id] = team
            counts.supporting_records_created += 1
        membership = memberships.get(team.id)
        if membership is None:
            membership = NCAATeamSeason(
                season_id=season.id,
                team_id=team.id,
                is_division_i=is_division_i,
                observed_at=observed_at,
                last_sync_run_id=run.id if run else None,
            )
            self.session.add(membership)
            memberships[team.id] = membership
            counts.supporting_records_created += 1
        elif is_division_i and not membership.is_division_i:
            raise NCAASyncError(
                "game ingestion cannot promote a team into the Division I directory"
            )
        return team

    def _apply_player_boxes(
        self,
        window: UTCDateWindow,
        boxes: tuple[NormalizedPlayerGameBox, ...],
        games: dict[str, NCAAGame],
        teams: dict[str, NCAATeam],
        counts: _Counts,
        discrepancies: list[SyncDiscrepancy],
        observed_at: datetime,
        run: NCAADataSyncRun | None,
    ) -> None:
        valid_boxes: dict[
            tuple[str, str],
            tuple[NCAAGame, NCAATeam, _DeduplicatedPlayers],
        ] = {}
        for box in boxes:
            game = games.get(box.game_provider_id)
            if game is None:
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="unmatched_box_game",
                        severity="error",
                        dataset="player_game_stats",
                        message=(
                            "player box references a game that was not safely "
                            "stored for this window"
                        ),
                        provider_game_id=box.game_provider_id,
                        provider_team_id=box.team_provider_id,
                    )
                )
                continue
            home_team = next(
                (team for team in teams.values() if team.id == game.home_team_id),
                None,
            )
            away_team = next(
                (team for team in teams.values() if team.id == game.away_team_id),
                None,
            )
            if home_team is None or away_team is None:
                raise NCAASyncError("stored game participants could not be resolved")
            expected_team = home_team if box.is_home else away_team
            expected_opponent = away_team if box.is_home else home_team
            if (
                box.team_provider_id != expected_team.provider_team_id
                or box.opponent_provider_id != expected_opponent.provider_team_id
            ):
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="mismatched_box_teams",
                        severity="error",
                        dataset="player_game_stats",
                        message=(
                            "box team/opponent identities do not match the "
                            "game home/away identities"
                        ),
                        provider_game_id=box.game_provider_id,
                        provider_team_id=box.team_provider_id,
                    )
                )
                continue
            if (
                not _values_equal(box.start_date, game.start_date)
                or box.season_type != game.season_type
            ):
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="mismatched_box_context",
                        severity="error",
                        dataset="player_game_stats",
                        message=(
                            "box start date or season type does not match the game"
                        ),
                        provider_game_id=box.game_provider_id,
                        provider_team_id=box.team_provider_id,
                    )
                )
                continue
            players = _deduplicate_players(box, window, discrepancies)
            valid_boxes[(box.game_provider_id, box.team_provider_id)] = (
                game,
                expected_team,
                players,
            )

        for provider_game_id, game in games.items():
            if game.status != "final":
                continue
            participant_ids = {
                team.provider_team_id
                for team in teams.values()
                if team.id in {game.home_team_id, game.away_team_id}
            }
            for provider_team_id in participant_ids:
                if (provider_game_id, provider_team_id) not in valid_boxes:
                    discrepancies.append(
                        _discrepancy(
                            window,
                            code="missing_final_game_box",
                            severity="warning",
                            dataset="coverage",
                            message=(
                                "final game is missing a participant player box; "
                                "missing statistics remain unavailable"
                            ),
                            provider_game_id=provider_game_id,
                            provider_team_id=provider_team_id,
                        )
                    )

        game_ids = {game.id for game in games.values()}
        existing_stats = (
            self.session.scalars(
                select(NCAAPlayerGameStat).where(
                    NCAAPlayerGameStat.game_id.in_(game_ids)
                )
            ).all()
            if game_ids
            else []
        )
        missing_team_ids = {row.team_id for row in existing_stats} - {
            team.id for team in teams.values()
        }
        if missing_team_ids:
            historical_teams = self.session.scalars(
                select(NCAATeam).where(NCAATeam.id.in_(missing_team_ids))
            ).all()
            teams.update({team.provider_team_id: team for team in historical_teams})

        provider_player_ids = {
            player.athlete.provider_id
            for _, _, deduplicated in valid_boxes.values()
            for player in (
                *deduplicated.players,
                *deduplicated.conflicting_players,
            )
        }
        source_player_ids = {
            player.athlete.provider_source_id
            for _, _, deduplicated in valid_boxes.values()
            for player in (
                *deduplicated.players,
                *deduplicated.conflicting_players,
            )
            if player.athlete.provider_source_id is not None
        }
        existing_athlete_ids = {row.athlete_id for row in existing_stats}
        identity_conditions = []
        if provider_player_ids:
            identity_conditions.append(
                NCAAExternalPlayerIdentity.provider_player_id.in_(provider_player_ids)
            )
        if source_player_ids:
            identity_conditions.append(
                NCAAExternalPlayerIdentity.provider_source_id.in_(source_player_ids)
            )
        if existing_athlete_ids:
            identity_conditions.append(
                NCAAExternalPlayerIdentity.athlete_id.in_(existing_athlete_ids)
            )
        identities = []
        if identity_conditions:
            identities = self.session.scalars(
                select(NCAAExternalPlayerIdentity)
                .options(selectinload(NCAAExternalPlayerIdentity.athlete))
                .where(
                    NCAAExternalPlayerIdentity.provider == PROVIDER,
                    or_(*identity_conditions),
                )
            ).all()
        identities = sorted(
            identities,
            key=lambda identity: (
                identity.athlete_id,
                identity.provider_player_id,
            ),
        )
        identities_by_provider = {
            identity.provider_player_id: identity for identity in identities
        }
        identities_by_source = {
            identity.provider_source_id: identity
            for identity in identities
            if identity.provider_source_id is not None
        }
        identities_by_athlete: dict[int, NCAAExternalPlayerIdentity] = {}
        for identity in identities:
            identities_by_athlete.setdefault(identity.athlete_id, identity)
        stats_by_key = {
            (row.game_id, row.team_id, row.athlete_id): row
            for row in existing_stats
        }
        incoming_stat_keys: set[tuple[int, int, int]] = set()
        quarantined_stat_keys: set[tuple[int, int, int]] = set()
        valid_container_keys = {
            (game.id, team.id) for game, team, _ in valid_boxes.values()
        }

        incoming_identity_rows = sorted(
            [
                (game, team, player)
                for game, team, deduplicated in valid_boxes.values()
                for player in (
                    *deduplicated.players,
                    *deduplicated.conflicting_players,
                )
            ],
            key=lambda row: (
                row[0].provider_game_id,
                row[1].provider_team_id,
                _game_provider_identity_pair(row[2]),
            ),
        )
        sources_by_provider: dict[str, set[str]] = defaultdict(set)
        providers_by_source: dict[str, set[str]] = defaultdict(set)
        for _, _, player in incoming_identity_rows:
            provider_id = player.athlete.provider_id
            source_id = player.athlete.provider_source_id
            if source_id is not None:
                sources_by_provider[provider_id].add(source_id)
                providers_by_source[source_id].add(provider_id)
        conflicting_provider_ids = {
            provider_id
            for provider_id, source_ids in sources_by_provider.items()
            if len(source_ids) > 1
        }
        conflicting_source_ids = {
            source_id
            for source_id, provider_ids in providers_by_source.items()
            if len(provider_ids) > 1
        }
        for game, team, player in incoming_identity_rows:
            provider_id = player.athlete.provider_id
            source_id = player.athlete.provider_source_id
            reasons = []
            if provider_id in conflicting_provider_ids:
                reasons.append(
                    "provider player ID arrived with conflicting source IDs"
                )
            if source_id in conflicting_source_ids:
                reasons.append(
                    "provider source ID arrived with conflicting player IDs"
                )
            if reasons:
                discrepancies.append(
                    _identity_discrepancy(
                        window,
                        game.provider_game_id,
                        team.provider_team_id,
                        provider_id,
                        "; ".join(reasons),
                    )
                )

        canonical_groups: dict[
            tuple[int, int, str],
            list[
                tuple[
                    NCAAGame,
                    NCAATeam,
                    NormalizedPlayerGameStat,
                    NCAAExternalPlayerIdentity | None,
                ]
            ],
        ] = defaultdict(list)
        tainted_canonical_keys: set[tuple[int, int, str]] = set()

        def taint_implicated_canonical_targets(
            game: NCAAGame,
            team: NCAATeam,
            player: NormalizedPlayerGameStat,
        ) -> None:
            athlete_row = player.athlete
            implicated = {
                candidate.athlete_id: candidate
                for candidate in (
                    identities_by_provider.get(athlete_row.provider_id),
                    identities_by_source.get(athlete_row.provider_source_id)
                    if athlete_row.provider_source_id is not None
                    else None,
                )
                if candidate is not None
            }
            for candidate in implicated.values():
                group_key = (
                    game.id,
                    team.id,
                    f"athlete:{candidate.athlete_id:020d}",
                )
                canonical_groups[group_key].append(
                    (game, team, player, candidate)
                )
                tainted_canonical_keys.add(group_key)

        for game, team, deduplicated in valid_boxes.values():
            player_sets = (
                (deduplicated.players, False),
                (deduplicated.conflicting_players, True),
            )
            for players, tainted in player_sets:
                for player in players:
                    if (
                        player.athlete.provider_id in conflicting_provider_ids
                        or player.athlete.provider_source_id
                        in conflicting_source_ids
                    ):
                        taint_implicated_canonical_targets(game, team, player)
                        continue
                    identity, valid = self._preview_game_identity(
                        player,
                        identities_by_provider,
                        identities_by_source,
                        discrepancies,
                        window,
                        game.provider_game_id,
                        team.provider_team_id,
                    )
                    if not valid:
                        taint_implicated_canonical_targets(game, team, player)
                        continue
                    canonical_key = (
                        f"athlete:{identity.athlete_id:020d}"
                        if identity is not None
                        else f"provider:{player.athlete.provider_id}"
                    )
                    group_key = (game.id, team.id, canonical_key)
                    canonical_groups[group_key].append(
                        (game, team, player, identity)
                    )
                    if tainted:
                        tainted_canonical_keys.add(group_key)

        game_canonical_groups: dict[
            tuple[int, str], list[tuple[int, int, str]]
        ] = defaultdict(list)
        for group_key in canonical_groups:
            game_id, _, canonical_key = group_key
            game_canonical_groups[(game_id, canonical_key)].append(group_key)

        cross_team_canonical_keys: set[tuple[int, int, str]] = set()
        for game_canonical_key in sorted(game_canonical_groups):
            group_keys = sorted(game_canonical_groups[game_canonical_key])
            team_ids = {group_key[1] for group_key in group_keys}
            if len(team_ids) < 2:
                continue

            cross_team_canonical_keys.update(group_keys)
            matches = [
                match
                for group_key in group_keys
                for match in canonical_groups[group_key]
            ]
            game = matches[0][0]
            discrepancies.append(
                _cross_team_canonical_collision_discrepancy(
                    window,
                    game,
                    [(match[1], match[2]) for match in matches],
                    game_canonical_key[1],
                )
            )
            athlete_ids = {
                identity.athlete_id
                for *_, identity in matches
                if identity is not None
            }
            quarantined_stat_keys.update(
                (game.id, team_id, athlete_id)
                for team_id in team_ids
                for athlete_id in athlete_ids
            )

        for canonical_key in sorted(canonical_groups):
            if canonical_key in cross_team_canonical_keys:
                continue
            matches = canonical_groups[canonical_key]
            game, team = matches[0][:2]
            tainted = canonical_key in tainted_canonical_keys
            if tainted or len(matches) > 1:
                identical = _all_game_stats_semantically_identical(
                    [match[2] for match in matches]
                ) and not tainted
                discrepancies.append(
                    _game_canonical_collision_discrepancy(
                        window,
                        game,
                        team,
                        [match[2] for match in matches],
                        canonical_key[2],
                        identical=identical,
                    )
                )
                if not identical:
                    identity = next(
                        (match[3] for match in matches if match[3] is not None),
                        None,
                    )
                    if identity is not None:
                        quarantined_stat_keys.add(
                            (game.id, team.id, identity.athlete_id)
                        )
                    continue
            game, team, player, _ = min(
                matches,
                key=lambda match: _game_provider_identity_pair(match[2]),
            )
            identity, valid = self._preview_game_identity(
                player,
                identities_by_provider,
                identities_by_source,
                discrepancies,
                window,
                game.provider_game_id,
                team.provider_team_id,
            )
            if not valid:
                continue
            athlete = self._apply_game_athlete(
                player,
                identity,
                identities_by_provider,
                identities_by_source,
                counts,
                observed_at,
                run,
            )
            key = (game.id, team.id, athlete.id)
            incoming_stat_keys.add(key)
            stat = stats_by_key.get(key)
            values = _player_stat_values(
                player,
                observed_at=observed_at,
                last_sync_run_id=run.id if run else None,
            )
            if stat is None:
                stat = NCAAPlayerGameStat(
                    game_id=game.id,
                    team_id=team.id,
                    athlete_id=athlete.id,
                    **values,
                )
                self.session.add(stat)
                stats_by_key[key] = stat
                counts.player_rows_created += 1
            else:
                state = _apply_values(stat, values)
                if state == "updated":
                    counts.player_rows_updated += 1
                else:
                    counts.player_rows_unchanged += 1

        games_by_id = {game.id: game for game in games.values()}
        teams_by_id = {team.id: team for team in teams.values()}
        participant_team_ids = {
            game.id: {game.home_team_id, game.away_team_id}
            for game in games.values()
        }
        for key, existing in stats_by_key.items():
            game = games_by_id.get(existing.game_id)
            team = teams_by_id.get(existing.team_id)
            identity = identities_by_athlete.get(existing.athlete_id)
            current_team_ids = participant_team_ids.get(existing.game_id, set())
            if existing.team_id not in current_team_ids:
                current_provider_team_ids = sorted(
                    team_row.provider_team_id
                    for team_id in current_team_ids
                    if (team_row := teams_by_id.get(team_id)) is not None
                )
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="historical_player_row_nonparticipant",
                        severity="warning",
                        dataset="coverage",
                        message=(
                            "a preserved player row belongs to a team that is no "
                            "longer a game participant after a provider correction"
                        ),
                        provider_game_id=(
                            game.provider_game_id if game is not None else None
                        ),
                        provider_team_id=(
                            team.provider_team_id if team is not None else None
                        ),
                        provider_player_id=(
                            identity.provider_player_id
                            if identity is not None
                            else None
                        ),
                        details={
                            "internal_athlete_id": str(existing.athlete_id),
                            "internal_game_id": str(existing.game_id),
                            "internal_team_id": str(existing.team_id),
                            "current_provider_team_ids": ",".join(
                                current_provider_team_ids
                            ),
                        },
                    )
                )
                continue
            if (
                (existing.game_id, existing.team_id) in valid_container_keys
                and key not in incoming_stat_keys
                and key not in quarantined_stat_keys
            ):
                discrepancies.append(
                    _discrepancy(
                        window,
                        code="historical_player_row_omitted",
                        severity="warning",
                        dataset="coverage",
                        message=(
                            "a previously ingested player row was omitted from "
                            "a returned team box; the stored row was preserved"
                        ),
                        provider_game_id=(
                            game.provider_game_id if game is not None else None
                        ),
                        provider_team_id=(
                            team.provider_team_id if team is not None else None
                        ),
                        provider_player_id=(
                            identity.provider_player_id
                            if identity is not None
                            else None
                        ),
                    )
                )

    def _preview_game_identity(
        self,
        player: NormalizedPlayerGameStat,
        by_provider: dict[str, NCAAExternalPlayerIdentity],
        by_source: dict[str, NCAAExternalPlayerIdentity],
        discrepancies: list[SyncDiscrepancy],
        window: UTCDateWindow,
        provider_game_id: str,
        provider_team_id: str,
    ) -> tuple[NCAAExternalPlayerIdentity | None, bool]:
        athlete_row = player.athlete
        provider_identity = by_provider.get(athlete_row.provider_id)
        source_identity = (
            by_source.get(athlete_row.provider_source_id)
            if athlete_row.provider_source_id is not None
            else None
        )
        if (
            provider_identity is not None
            and source_identity is not None
            and provider_identity.athlete_id != source_identity.athlete_id
        ):
            discrepancies.append(
                _identity_discrepancy(
                    window,
                    provider_game_id,
                    provider_team_id,
                    athlete_row.provider_id,
                    "provider player ID and source ID resolve to different athletes",
                )
            )
            return None, False
        if (
            source_identity is not None
            and source_identity.provider_player_id != athlete_row.provider_id
        ):
            discrepancies.append(
                _identity_discrepancy(
                    window,
                    provider_game_id,
                    provider_team_id,
                    athlete_row.provider_id,
                    "provider source ID appeared with a different player ID",
                )
            )
            return None, False
        identity = provider_identity or source_identity
        if (
            identity is not None
            and identity.provider_player_id != athlete_row.provider_id
        ):
            discrepancies.append(
                _identity_discrepancy(
                    window,
                    provider_game_id,
                    provider_team_id,
                    athlete_row.provider_id,
                    "provider source ID appeared with a different player ID",
                )
            )
            return None, False
        if (
            identity is not None
            and athlete_row.provider_source_id is not None
            and identity.provider_source_id is not None
            and identity.provider_source_id != athlete_row.provider_source_id
        ):
            discrepancies.append(
                _identity_discrepancy(
                    window,
                    provider_game_id,
                    provider_team_id,
                    athlete_row.provider_id,
                    "incoming source ID differs from the stored athlete source ID",
                )
            )
            return None, False
        return identity, True

    def _apply_game_athlete(
        self,
        player: NormalizedPlayerGameStat,
        identity: NCAAExternalPlayerIdentity | None,
        by_provider: dict[str, NCAAExternalPlayerIdentity],
        by_source: dict[str, NCAAExternalPlayerIdentity],
        counts: _Counts,
        observed_at: datetime,
        run: NCAADataSyncRun | None,
    ) -> NCAAAthlete:
        athlete_row = player.athlete
        if identity is None:
            athlete = NCAAAthlete(
                display_name=athlete_row.display_name,
                first_name=athlete_row.first_name,
                last_name=athlete_row.last_name,
                date_of_birth=athlete_row.date_of_birth,
            )
            self.session.add(athlete)
            self.session.flush()
            identity = NCAAExternalPlayerIdentity(
                athlete_id=athlete.id,
                provider=PROVIDER,
                provider_player_id=athlete_row.provider_id,
                provider_source_id=athlete_row.provider_source_id,
                last_sync_run_id=run.id if run else None,
                first_seen_at=observed_at,
                last_seen_at=observed_at,
            )
            self.session.add(identity)
            self.session.flush()
            by_provider[athlete_row.provider_id] = identity
            if athlete_row.provider_source_id is not None:
                by_source[athlete_row.provider_source_id] = identity
            counts.supporting_records_created += 2
            return athlete

        athlete = identity.athlete
        for field_name, value in (
            ("display_name", athlete_row.display_name),
            ("first_name", athlete_row.first_name),
            ("last_name", athlete_row.last_name),
            ("date_of_birth", athlete_row.date_of_birth),
        ):
            if value is not None and getattr(athlete, field_name) != value:
                setattr(athlete, field_name, value)
        if (
            athlete_row.provider_source_id is not None
            and identity.provider_source_id is None
        ):
            identity.provider_source_id = athlete_row.provider_source_id
            by_source[athlete_row.provider_source_id] = identity
        identity.last_seen_at = observed_at
        identity.last_sync_run_id = run.id if run else None
        return athlete

    def _start_run(
        self, season: int, window: UTCDateWindow
    ) -> NCAADataSyncRun:
        run = NCAADataSyncRun(
            idempotency_key=(
                f"{PROVIDER}:{GAME_LEVEL_DATASET}:{season}:"
                f"{window.start.isoformat()}:{window.end.isoformat()}:{uuid4()}"
            ),
            provider=PROVIDER,
            dataset=GAME_LEVEL_DATASET,
            season_year=season,
            window_start=window.start,
            window_end=window.end,
            status="running",
        )
        self.session.add(run)
        self.session.commit()
        return run

    def _record_failed_run(
        self,
        run: NCAADataSyncRun | None,
        started_requests: int,
        exc: Exception,
        state: _SyncExecutionState,
        *,
        season_year: int,
        discrepancies: list[SyncDiscrepancy],
    ) -> bool:
        if run is None:
            return True
        state.execute_audit_may_be_retained = True
        state.execute_audit_outcome = "running_may_be_retained"
        try:
            self.session.rollback()
        except Exception as rollback_exc:
            state.rollback_outcome = "failed"
            state.rollback_error_type = type(rollback_exc).__name__
            state.rollback_error_message = _bounded_exception_message(rollback_exc)
            state.audit_error_type = type(rollback_exc).__name__
            state.audit_error_message = _bounded_exception_message(rollback_exc)
            return False
        state.rollback_outcome = "succeeded"
        try:
            persisted = self.session.get(NCAADataSyncRun, run.id)
            if persisted is None:
                state.audit_error_type = "MissingAuditRecord"
                state.audit_error_message = (
                    "the committed running audit could not be reloaded"
                )
                return False
            persisted.status = "failed"
            persisted.request_count = self.client.request_count - started_requests
            persisted.error_message = _safe_error_message(exc)
            persisted.completed_at = datetime.now(UTC)
            persist_sync_discrepancies(
                self.session,
                persisted,
                discrepancies,
                season_year=season_year,
            )
            self.session.commit()
        except Exception as audit_exc:
            state.audit_error_type = type(audit_exc).__name__
            state.audit_error_message = _bounded_exception_message(audit_exc)
            try:
                self.session.rollback()
            except Exception as rollback_exc:
                state.rollback_outcome = "failed"
                state.rollback_error_type = type(rollback_exc).__name__
                state.rollback_error_message = _bounded_exception_message(
                    rollback_exc
                )
                state.execute_audit_outcome = "commit_state_unknown"
            return False
        state.execute_audit_outcome = "failed_recorded"
        return True

    def _is_fresh(self, season: int, window: UTCDateWindow) -> bool:
        if self.min_refresh_minutes == 0:
            return False
        cutoff = datetime.now(UTC) - timedelta(minutes=self.min_refresh_minutes)
        return (
            self.session.scalar(
                select(NCAADataSyncRun.id)
                .where(
                    NCAADataSyncRun.provider == PROVIDER,
                    NCAADataSyncRun.dataset == GAME_LEVEL_DATASET,
                    NCAADataSyncRun.season_year == season,
                    NCAADataSyncRun.window_start == window.start,
                    NCAADataSyncRun.window_end == window.end,
                    NCAADataSyncRun.status == "succeeded",
                    NCAADataSyncRun.completed_at >= cutoff,
                )
                .limit(1)
            )
            is not None
        )


def _require_utc_millisecond(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field_name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    normalized = value.astimezone(UTC)
    if normalized.microsecond % 1_000:
        raise ValueError(f"{field_name} must be aligned to milliseconds")
    return normalized


def _validate_inside_window(
    value: datetime, window: UTCDateWindow, context: str
) -> None:
    if not window.start <= value <= window.end:
        raise NCAASyncError(
            f"{context} start date {value.isoformat()} falls outside the "
            "inclusive requested window"
        )


def _distinct_provider_ids(
    rows: list[dict[str, Any]], key: str
) -> set[str]:
    return {
        identifier
        for row in rows
        if (identifier := _safe_identifier(row.get(key))) is not None
    }


def _raw_player_count(rows: list[dict[str, Any]]) -> int:
    return sum(
        len(players)
        for row in rows
        if isinstance((players := row.get("players")), list)
    )


def _safe_identifier(value: object) -> str | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    return str(value)


def _quarantine_empty_final_game_boxes(
    games: tuple[NormalizedGame, ...],
    boxes: tuple[NormalizedPlayerGameBox, ...],
    window: UTCDateWindow,
    discrepancies: list[SyncDiscrepancy],
) -> set[str]:
    """Quarantine final games whose complete team-box pair has no players."""
    boxes_by_game: dict[
        str, dict[str, NormalizedPlayerGameBox]
    ] = defaultdict(dict)
    for box in boxes:
        boxes_by_game[box.game_provider_id][box.team_provider_id] = box

    quarantined: set[str] = set()
    for game in sorted(games, key=lambda row: row.provider_id):
        if game.status != "final":
            continue
        expected = {
            game.home_team_provider_id: (
                True,
                game.away_team_provider_id,
            ),
            game.away_team_provider_id: (
                False,
                game.home_team_provider_id,
            ),
        }
        if len(expected) != 2:
            continue
        game_boxes = boxes_by_game.get(game.provider_id, {})
        if set(game_boxes) != set(expected):
            continue
        if any(
            box.is_home != is_home
            or box.opponent_provider_id != opponent_id
            or not _values_equal(box.start_date, game.start_date)
            or box.season_type != game.season_type
            for team_id, (is_home, opponent_id) in expected.items()
            for box in (game_boxes[team_id],)
        ):
            continue
        if any(game_boxes[team_id].players for team_id in expected):
            continue

        quarantined.add(game.provider_id)
        discrepancies.append(
            _discrepancy(
                window,
                code="empty_final_game_boxes_quarantined",
                severity="error",
                dataset="coverage",
                message=(
                    "final game returned both participant team boxes with no "
                    "player records; the game and its stored statistics were "
                    "quarantined"
                ),
                provider_game_id=game.provider_id,
                details={
                    "committed_game_rows": "0",
                    "committed_player_rows": "0",
                    "empty_team_boxes": "2",
                    "provider_team_ids": json.dumps(
                        sorted(expected),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    "quarantined_game": "true",
                },
            )
        )
    return quarantined


def _deduplicate_games(
    rows: list[NormalizedGame],
    window: UTCDateWindow,
    discrepancies: list[SyncDiscrepancy],
) -> tuple[NormalizedGame, ...]:
    grouped: dict[str, list[NormalizedGame]] = defaultdict(list)
    for row in rows:
        grouped[row.provider_id].append(row)
    result: list[NormalizedGame] = []
    for provider_game_id in sorted(grouped):
        matches = grouped[provider_game_id]
        first = matches[0]
        if len(matches) == 1:
            result.append(first)
            continue
        if all(row == first for row in matches[1:]):
            result.append(first)
            discrepancies.append(
                _discrepancy(
                    window,
                    code="duplicate_game_deduplicated",
                    severity="warning",
                    dataset="games",
                    message="identical duplicate provider game rows were deduplicated",
                    provider_game_id=provider_game_id,
                    details={"duplicates": str(len(matches))},
                )
            )
        else:
            discrepancies.append(
                _discrepancy(
                    window,
                    code="conflicting_duplicate_game",
                    severity="error",
                    dataset="games",
                    message=(
                        "provider returned conflicting rows for one game ID; "
                        "all versions were quarantined"
                    ),
                    provider_game_id=provider_game_id,
                    details={"duplicates": str(len(matches))},
                )
            )
    return tuple(sorted(result, key=lambda row: (row.start_date, row.provider_id)))


def _deduplicate_boxes(
    rows: list[NormalizedPlayerGameBox],
    window: UTCDateWindow,
    discrepancies: list[SyncDiscrepancy],
) -> tuple[NormalizedPlayerGameBox, ...]:
    grouped: dict[tuple[str, str], list[NormalizedPlayerGameBox]] = defaultdict(list)
    for row in rows:
        grouped[(row.game_provider_id, row.team_provider_id)].append(row)
    result: list[NormalizedPlayerGameBox] = []
    for key in sorted(grouped):
        matches = grouped[key]
        first = matches[0]
        if len(matches) == 1:
            result.append(first)
            continue
        if all(row == first for row in matches[1:]):
            result.append(first)
            discrepancies.append(
                _discrepancy(
                    window,
                    code="duplicate_player_box_deduplicated",
                    severity="warning",
                    dataset="player_game_stats",
                    message="identical duplicate team boxes were deduplicated",
                    provider_game_id=key[0],
                    provider_team_id=key[1],
                    details={"duplicates": str(len(matches))},
                )
            )
        else:
            discrepancies.append(
                _discrepancy(
                    window,
                    code="conflicting_duplicate_player_box",
                    severity="error",
                    dataset="player_game_stats",
                    message=(
                        "provider returned conflicting team boxes; all versions "
                        "were quarantined"
                    ),
                    provider_game_id=key[0],
                    provider_team_id=key[1],
                    details={"duplicates": str(len(matches))},
                )
            )
    return tuple(
        sorted(
            result,
            key=lambda row: (
                row.start_date,
                row.game_provider_id,
                row.team_provider_id,
            ),
        )
    )


def _deduplicate_players(
    box: NormalizedPlayerGameBox,
    window: UTCDateWindow,
    discrepancies: list[SyncDiscrepancy],
) -> _DeduplicatedPlayers:
    grouped: dict[str, list[NormalizedPlayerGameStat]] = defaultdict(list)
    for player in box.players:
        grouped[player.athlete.provider_id].append(player)
    result: list[NormalizedPlayerGameStat] = []
    conflicting: list[NormalizedPlayerGameStat] = []
    for provider_player_id in sorted(grouped):
        matches = grouped[provider_player_id]
        first = matches[0]
        if len(matches) == 1:
            result.append(first)
            continue
        if all(row == first for row in matches[1:]):
            result.append(first)
            discrepancies.append(
                _discrepancy(
                    window,
                    code="duplicate_player_deduplicated",
                    severity="warning",
                    dataset="player_game_stats",
                    message="identical duplicate player rows were deduplicated",
                    provider_game_id=box.game_provider_id,
                    provider_team_id=box.team_provider_id,
                    provider_player_id=provider_player_id,
                    details={"duplicates": str(len(matches))},
                )
            )
        else:
            conflicting.extend(matches)
            discrepancies.append(
                _discrepancy(
                    window,
                    code="conflicting_duplicate_player",
                    severity="error",
                    dataset="player_game_stats",
                    message=(
                        "provider returned conflicting player rows; all versions "
                        "were quarantined"
                    ),
                    provider_game_id=box.game_provider_id,
                    provider_team_id=box.team_provider_id,
                    provider_player_id=provider_player_id,
                    details={"duplicates": str(len(matches))},
                )
            )
    return _DeduplicatedPlayers(
        players=tuple(result),
        conflicting_players=tuple(
            sorted(
                conflicting,
                key=lambda row: (
                    _game_provider_identity_pair(row),
                    repr(_game_stat_semantic_values(row)),
                ),
            )
        ),
    )


def _game_provider_identity_pair(
    row: NormalizedPlayerGameStat,
) -> tuple[str, str]:
    return row.athlete.provider_id, row.athlete.provider_source_id or ""


def _game_stat_semantic_values(
    row: NormalizedPlayerGameStat,
) -> tuple[object, ...]:
    athlete = row.athlete
    return (
        athlete.display_name,
        athlete.first_name,
        athlete.last_name,
        athlete.date_of_birth,
        athlete.raw_position,
        row.raw_position,
        row.starter,
        row.ejected,
        row.minutes,
        row.points,
        row.rebounds,
        row.offensive_rebounds,
        row.defensive_rebounds,
        row.assists,
        row.steals,
        row.blocks,
        row.turnovers,
        row.fouls,
        row.field_goals_made,
        row.field_goals_attempted,
        row.two_point_made,
        row.two_point_attempted,
        row.three_point_made,
        row.three_point_attempted,
        row.free_throws_made,
        row.free_throws_attempted,
    )


def _all_game_stats_semantically_identical(
    rows: list[NormalizedPlayerGameStat],
) -> bool:
    first = _game_stat_semantic_values(rows[0])
    return all(_game_stat_semantic_values(row) == first for row in rows[1:])


def _cross_team_canonical_collision_discrepancy(
    window: UTCDateWindow,
    game: NCAAGame,
    rows: list[tuple[NCAATeam, NormalizedPlayerGameStat]],
    canonical_key: str,
) -> SyncDiscrepancy:
    identifiers = [
        {
            "provider_player_id": row.athlete.provider_id,
            "provider_source_id": row.athlete.provider_source_id,
            "provider_team_id": team.provider_team_id,
        }
        for team, row in sorted(
            rows,
            key=lambda match: (
                match[0].provider_team_id,
                _game_provider_identity_pair(match[1]),
            ),
        )
    ]
    provider_team_ids = sorted(
        {identifier["provider_team_id"] for identifier in identifiers}
    )
    return _discrepancy(
        window,
        code="canonical_cross_team_game_stat_conflict_quarantined",
        severity="error",
        dataset="player_game_stats",
        message=(
            "one canonical athlete was claimed by opposing teams in the same "
            "game; every affected game-stat target was quarantined"
        ),
        provider_game_id=game.provider_game_id,
        provider_player_id=identifiers[0]["provider_player_id"],
        details={
            "canonical_target": canonical_key,
            "committed_rows": "0",
            "incoming_rows": str(len(rows)),
            "provider_identifiers": json.dumps(
                identifiers,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ),
            "provider_team_ids": json.dumps(
                provider_team_ids,
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            "quarantined_targets": str(len(provider_team_ids)),
        },
    )


def _game_canonical_collision_discrepancy(
    window: UTCDateWindow,
    game: NCAAGame,
    team: NCAATeam,
    rows: list[NormalizedPlayerGameStat],
    canonical_key: str,
    *,
    identical: bool,
) -> SyncDiscrepancy:
    identifiers = [
        {
            "provider_player_id": row.athlete.provider_id,
            "provider_source_id": row.athlete.provider_source_id,
        }
        for row in sorted(rows, key=_game_provider_identity_pair)
    ]
    return _discrepancy(
        window,
        code=(
            "canonical_game_stat_collision_deduplicated"
            if identical
            else "canonical_game_stat_collision_quarantined"
        ),
        severity="warning" if identical else "error",
        dataset="player_game_stats",
        message=(
            "semantically identical game-stat aliases resolved to one "
            "canonical athlete and were processed once"
            if identical
            else "conflicting game-stat aliases resolved to one canonical "
            "athlete; the target was quarantined"
        ),
        provider_game_id=game.provider_game_id,
        provider_team_id=team.provider_team_id,
        provider_player_id=identifiers[0]["provider_player_id"],
        details={
            "canonical_target": canonical_key,
            "committed_rows": "1" if identical else "0",
            "incoming_rows": str(len(rows)),
            "provider_identifiers": json.dumps(
                identifiers,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ),
        },
    )


def _apply_values(
    record: object,
    values: dict[str, object],
) -> Literal["updated", "unchanged"]:
    changed = False
    for field_name, value in values.items():
        if field_name in {"observed_at", "last_sync_run_id"}:
            continue
        if not _values_equal(getattr(record, field_name), value):
            setattr(record, field_name, value)
            changed = True
    for field_name in ("observed_at", "last_sync_run_id"):
        if field_name in values:
            setattr(record, field_name, values[field_name])
    return "updated" if changed else "unchanged"


def _values_equal(existing: object, incoming: object) -> bool:
    if isinstance(existing, datetime) and isinstance(incoming, datetime):
        return _as_comparable_utc(existing) == _as_comparable_utc(incoming)
    return existing == incoming


def _as_comparable_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _player_stat_values(
    row: NormalizedPlayerGameStat,
    *,
    observed_at: datetime,
    last_sync_run_id: int | None,
) -> dict[str, object]:
    fields = (
        "raw_position",
        "starter",
        "ejected",
        "minutes",
        "points",
        "rebounds",
        "offensive_rebounds",
        "defensive_rebounds",
        "assists",
        "steals",
        "blocks",
        "turnovers",
        "fouls",
        "field_goals_made",
        "field_goals_attempted",
        "two_point_made",
        "two_point_attempted",
        "three_point_made",
        "three_point_attempted",
        "free_throws_made",
        "free_throws_attempted",
    )
    values = {field_name: getattr(row, field_name) for field_name in fields}
    values.update(
        observed_at=observed_at,
        last_sync_run_id=last_sync_run_id,
    )
    return values


def _discrepancy(
    window: UTCDateWindow,
    *,
    code: str,
    severity: Literal["info", "warning", "error"],
    dataset: Literal["games", "player_game_stats", "coverage"],
    message: str,
    provider_game_id: str | None = None,
    provider_team_id: str | None = None,
    provider_player_id: str | None = None,
    details: dict[str, str] | None = None,
) -> SyncDiscrepancy:
    return SyncDiscrepancy(
        code=code,
        severity=severity,
        dataset=dataset,
        message=message,
        window_start=window.start,
        window_end=window.end,
        provider_game_id=provider_game_id,
        provider_team_id=provider_team_id,
        provider_player_id=provider_player_id,
        details=tuple(sorted((details or {}).items())),
    )


def _identity_discrepancy(
    window: UTCDateWindow,
    provider_game_id: str,
    provider_team_id: str,
    provider_player_id: str,
    message: str,
) -> SyncDiscrepancy:
    return _discrepancy(
        window,
        code="athlete_identity_conflict",
        severity="error",
        dataset="player_game_stats",
        message=message,
        provider_game_id=provider_game_id,
        provider_team_id=provider_team_id,
        provider_player_id=provider_player_id,
    )


def _safe_error_message(exc: Exception) -> str:
    return f"{type(exc).__name__}: {_bounded_exception_message(exc)}"[:2000]


def _bounded_exception_message(exc: Exception) -> str:
    return sanitize_failure_message(exc)
