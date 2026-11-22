from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import secrets
import stat
import subprocess
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from app.services.ncaa_game_sync import (
    DEFAULT_GAME_RESPONSE_LIMIT,
    DEFAULT_MINIMUM_WINDOW,
    DEFAULT_PLAYER_GAME_RESPONSE_LIMIT,
    GameLevelSyncFailure,
    GameLevelSyncSummary,
    SyncDiscrepancy,
    UTCDateWindow,
    sanitize_failure_message,
    split_capped_response_window,
)
from app.services.ncaa_sync import NCAASyncError


BUNDLE_FORMAT_VERSION = 1
REPORT_FORMAT_VERSION = 1
PROVIDER = "cbbd"
MAX_DECOMPRESSED_BUNDLE_BYTES = 512 * 1024 * 1024
_ENDPOINT_SLUGS = {
    "/games": "games",
    "/games/players": "game-players",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class NCAAArtifactError(RuntimeError):
    """A controlled response-bundle or report validation failure."""


class _GameProvider(Protocol):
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
class ResponseBundleReference:
    format_version: int
    provider: str
    endpoint: str
    season: int
    start: datetime
    end: datetime
    window_inclusive: bool
    retrieved_at: datetime
    filename: str
    payload_sha256: str
    bundle_sha256: str
    container_records: int
    player_records: int
    distinct_games: int
    code_version: str


@dataclass(frozen=True)
class ReplayArtifactManifest:
    season: int
    windows: tuple[UTCDateWindow, ...]
    references: tuple[ResponseBundleReference, ...]


class CapturingGameProviderClient:
    """Capture successful game-provider responses without exposing credentials."""

    def __init__(
        self,
        client: _GameProvider,
        directory: str | Path,
        *,
        code_version: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._client = client
        self.directory = _safe_directory(directory, create=True)
        self.code_version = _required_text(code_version, "code_version")
        self._clock = clock or (lambda: datetime.now(UTC))
        self._references: dict[str, ResponseBundleReference] = {}

    @property
    def request_count(self) -> int:
        return self._client.request_count

    @property
    def bundle_references(self) -> tuple[ResponseBundleReference, ...]:
        return tuple(
            sorted(
                self._references.values(),
                key=lambda row: (row.start, row.end, row.endpoint),
            )
        )

    def get_games(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> list[dict[str, Any]]:
        return self._capture(
            "/games",
            season,
            start_date,
            end_date,
            lambda: self._client.get_games(
                season, start_date=start_date, end_date=end_date
            ),
        )

    def get_game_player_stats(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> list[dict[str, Any]]:
        return self._capture(
            "/games/players",
            season,
            start_date,
            end_date,
            lambda: self._client.get_game_player_stats(
                season, start_date=start_date, end_date=end_date
            ),
        )

    def _capture(
        self,
        endpoint: str,
        season: int,
        start: datetime,
        end: datetime,
        fetch: Callable[[], list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        normalized_start = _utc_millisecond(start, "start_date")
        normalized_end = _utc_millisecond(end, "end_date")
        target = self.directory / bundle_filename(
            endpoint, season, normalized_start, normalized_end
        )
        _require_new_target(target)
        payload = fetch()
        if not isinstance(payload, list) or not all(
            isinstance(row, dict) for row in payload
        ):
            raise NCAAArtifactError(
                f"cannot capture invalid {endpoint} response shape"
            )
        retrieved_at = _truncate_to_millisecond(
            self._clock(), "retrieved_at"
        )
        reference, compressed = _build_bundle(
            endpoint=endpoint,
            season=season,
            start=normalized_start,
            end=normalized_end,
            retrieved_at=retrieved_at,
            code_version=self.code_version,
            filename=target.name,
            payload=payload,
        )
        _atomic_create(target, compressed, mode=0o400)
        self._references[target.name] = reference
        return payload


class ReplayGameProviderClient:
    """Read verified bundles only; this class has no HTTP client or fallback."""

    request_count = 0
    sync_failure_phase = "runtime_artifact_verification"
    sync_failure_code = "runtime_artifact_verification_failed"

    def __init__(self, directory: str | Path) -> None:
        self.directory = _safe_directory(directory, create=False)
        self._preflight_references: dict[str, ResponseBundleReference] = {}
        self._runtime_references: dict[str, ResponseBundleReference] = {}
        self._manifest: ReplayArtifactManifest | None = None
        self._manifest_references: (
            dict[str, ResponseBundleReference] | None
        ) = None

    @property
    def bundle_references(self) -> tuple[ResponseBundleReference, ...]:
        references = (
            self._manifest_references
            if self._manifest_references is not None
            else self._preflight_references
        )
        return tuple(
            sorted(
                references.values(),
                key=lambda row: (row.start, row.end, row.endpoint),
            )
        )

    @property
    def runtime_bundle_references(self) -> tuple[ResponseBundleReference, ...]:
        return tuple(
            sorted(
                self._runtime_references.values(),
                key=lambda row: (row.start, row.end, row.endpoint),
            )
        )

    @property
    def manifest(self) -> ReplayArtifactManifest | None:
        return self._manifest

    def preflight(
        self,
        season: int,
        windows: Iterable[UTCDateWindow],
        *,
        game_response_limit: int = DEFAULT_GAME_RESPONSE_LIMIT,
        player_game_response_limit: int = DEFAULT_PLAYER_GAME_RESPONSE_LIMIT,
        minimum_window: timedelta = DEFAULT_MINIMUM_WINDOW,
    ) -> ReplayArtifactManifest:
        """Verify and freeze the complete deterministic replay split tree."""
        if self._manifest is not None:
            raise NCAAArtifactError("replay artifacts have already been preflighted")
        discovered: list[UTCDateWindow] = []

        def visit(window: UTCDateWindow) -> None:
            games = self._replay(
                "/games", season, window.start, window.end, preflight=True
            )
            boxes = self._replay(
                "/games/players",
                season,
                window.start,
                window.end,
                preflight=True,
            )
            discovered.append(window)
            try:
                capped = split_capped_response_window(
                    window,
                    games,
                    boxes,
                    game_response_limit=game_response_limit,
                    player_game_response_limit=player_game_response_limit,
                    minimum_window=minimum_window,
                )
            except NCAASyncError as exc:
                raise NCAAArtifactError(
                    "replay manifest cannot resolve a capped response: "
                    f"{exc}"
                ) from exc
            if capped is not None:
                for child in capped.children:
                    visit(child)

        for root in windows:
            visit(root)
        expected_filenames = tuple(
            bundle_filename(endpoint, season, window.start, window.end)
            for window in discovered
            for endpoint in ("/games", "/games/players")
        )
        references = tuple(
            sorted(
                (
                    self._preflight_references[name]
                    for name in expected_filenames
                ),
                key=lambda row: (row.start, row.end, row.endpoint),
            )
        )
        manifest = ReplayArtifactManifest(
            season=season,
            windows=tuple(discovered),
            references=references,
        )
        self._manifest = manifest
        self._manifest_references = {
            reference.filename: reference for reference in references
        }
        return manifest

    def get_games(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> list[dict[str, Any]]:
        games = self._replay("/games", season, start_date, end_date)
        self._replay("/games/players", season, start_date, end_date)
        return games

    def get_game_player_stats(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> list[dict[str, Any]]:
        return self._replay("/games/players", season, start_date, end_date)

    def verify_window(
        self,
        season: int,
        *,
        start_date: datetime,
        end_date: datetime,
    ) -> None:
        """Verify both required bundles without performing reconciliation."""
        self._replay(
            "/games", season, start_date, end_date, preflight=True
        )
        self._replay(
            "/games/players",
            season,
            start_date,
            end_date,
            preflight=True,
        )

    def _replay(
        self,
        endpoint: str,
        season: int,
        start: datetime,
        end: datetime,
        *,
        preflight: bool = False,
    ) -> list[dict[str, Any]]:
        normalized_start = _utc_millisecond(start, "start_date")
        normalized_end = _utc_millisecond(end, "end_date")
        path = self.directory / bundle_filename(
            endpoint, season, normalized_start, normalized_end
        )
        if not preflight and self._manifest_references is None:
            raise NCAAArtifactError(
                "runtime replay requires a completed artifact preflight"
            )
        if (
            not preflight
            and path.name not in self._manifest_references
        ):
            raise NCAAArtifactError(
                "runtime replay requested a bundle absent from the verified manifest"
            )
        if not path.exists():
            raise NCAAArtifactError(
                "required replay bundle is missing: " + path.name
            )
        if path.is_symlink() or not path.is_file():
            raise NCAAArtifactError("replay bundle must be a regular file")
        file_metadata = path.stat()
        if file_metadata.st_uid != os.getuid():
            raise NCAAArtifactError(
                "replay bundle must be owned by the current user"
            )
        if stat.S_IMODE(file_metadata.st_mode) & 0o077:
            raise NCAAArtifactError(
                "replay bundle permissions must not allow group or world access"
            )
        reference, payload = _load_bundle(
            path,
            expected_endpoint=endpoint,
            expected_season=season,
            expected_start=normalized_start,
            expected_end=normalized_end,
        )
        if preflight:
            self._preflight_references[path.name] = reference
        else:
            expected_reference = self._manifest_references.get(path.name)
            if expected_reference is None:
                raise NCAAArtifactError(
                    "runtime replay reference is absent from the verified manifest"
                )
            if reference != expected_reference:
                raise NCAAArtifactError(
                    "runtime replay bundle differs from the frozen manifest: "
                    + path.name
                )
            self._runtime_references[path.name] = reference
        return payload


def bundle_filename(
    endpoint: str,
    season: int,
    start: datetime,
    end: datetime,
) -> str:
    slug = _ENDPOINT_SLUGS.get(endpoint)
    if slug is None:
        raise NCAAArtifactError(f"unsupported capture endpoint {endpoint!r}")
    if isinstance(season, bool) or not isinstance(season, int) or season < 1893:
        raise NCAAArtifactError("bundle season must be a valid ending year")
    normalized_start = _utc_millisecond(start, "start")
    normalized_end = _utc_millisecond(end, "end")
    if normalized_start > normalized_end:
        raise NCAAArtifactError("bundle start must not exceed bundle end")
    return (
        f"cbbd-{slug}-s{season}-"
        f"{_filename_timestamp(normalized_start)}-"
        f"{_filename_timestamp(normalized_end)}.json.gz"
    )


def resolve_code_version(repository_root: str | Path | None = None) -> str:
    configured = os.getenv("ATHENA_CODE_VERSION", "").strip()
    if configured:
        return configured
    root = (
        Path(repository_root)
        if repository_root is not None
        else Path(__file__).resolve().parents[2]
    )
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise NCAAArtifactError(
            "code version is unavailable; set ATHENA_CODE_VERSION"
        ) from exc
    revision = _required_text(result.stdout, "code_version")
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=normal"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise NCAAArtifactError(
            "working-tree state is unavailable; set ATHENA_CODE_VERSION"
        ) from exc
    return revision + (".dirty" if status.stdout.strip() else "")


def build_discrepancy_report(
    summary: GameLevelSyncSummary,
    *,
    start: datetime,
    end: datetime,
    window_days: int,
    source_mode: str,
    code_version: str,
    bundles: tuple[ResponseBundleReference, ...] = (),
    artifact_verification_required: bool = False,
    expected_bundle_references: tuple[ResponseBundleReference, ...] | None = None,
    artifact_validation_error: str | None = None,
    reconciliation_attempted: bool = True,
) -> dict[str, Any]:
    normalized_start = _utc_millisecond(start, "start")
    normalized_end = _utc_millisecond(end, "end")
    discrepancies = sorted(
        summary.discrepancies,
        key=lambda row: (
            row.window_start,
            row.window_end,
            row.severity,
            row.code,
            row.provider_game_id or "",
            row.provider_team_id or "",
            row.provider_player_id or "",
            row.details,
        ),
    )
    severity_counts = Counter(row.severity for row in discrepancies)
    error_codes = sorted(
        {row.code for row in discrepancies if row.severity == "error"}
    )
    bundle_rows = sorted(
        bundles, key=lambda row: (row.start, row.end, row.endpoint)
    )
    expected_bundle_rows = (
        None
        if expected_bundle_references is None
        else sorted(
            expected_bundle_references,
            key=lambda row: (row.start, row.end, row.endpoint),
        )
    )
    if artifact_validation_error is not None and not artifact_verification_required:
        raise NCAAArtifactError(
            "artifact validation errors require artifact verification"
        )
    if (
        artifact_verification_required
        and artifact_validation_error is None
        and expected_bundle_rows is None
    ):
        raise NCAAArtifactError(
            "successful replay report requires a complete artifact manifest"
        )
    if (
        expected_bundle_rows is not None
        and artifact_validation_error is None
        and bundle_rows != expected_bundle_rows
    ):
        raise NCAAArtifactError(
            "successful replay report does not match the verified artifact manifest"
        )
    if artifact_validation_error is not None:
        artifact_outcome = "failed"
    elif artifact_verification_required:
        artifact_outcome = "verified"
    else:
        artifact_outcome = "not_required"
    if not reconciliation_attempted:
        reconciliation_outcome = "not_attempted"
    elif summary.applied_windows and summary.skipped_windows:
        reconciliation_outcome = "partially_reconciled"
    elif summary.applied_windows:
        reconciliation_outcome = "reconciled"
    elif summary.skipped_windows:
        reconciliation_outcome = "skipped"
    else:
        reconciliation_outcome = "no_windows_applied"
    if artifact_validation_error is not None:
        validation_outcome = "artifact_validation_failed"
    elif error_codes:
        validation_outcome = "quarantined_errors"
    elif reconciliation_outcome == "skipped":
        validation_outcome = (
            "artifacts_verified_sync_skipped"
            if artifact_verification_required
            else "sync_skipped"
        )
    else:
        validation_outcome = "validated"
    return {
        "format_version": REPORT_FORMAT_VERSION,
        "run": {
            "provider": PROVIDER,
            "dataset": "game_level",
            "season": summary.season,
            "start": _format_timestamp(normalized_start),
            "end": _format_timestamp(normalized_end),
            "window_days": window_days,
            "dry_run": summary.dry_run,
            "source_mode": _required_text(source_mode, "source_mode"),
            "code_version": _required_text(code_version, "code_version"),
        },
        "freshness": {
            "statement": (
                "Captured responses represent provider state at retrieval time; "
                "replay does not establish current-provider freshness."
            ),
            "oldest_retrieved_at": (
                _format_timestamp(min(row.retrieved_at for row in bundle_rows))
                if bundle_rows
                else None
            ),
            "newest_retrieved_at": (
                _format_timestamp(max(row.retrieved_at for row in bundle_rows))
                if bundle_rows
                else None
            ),
        },
        "artifact_verification": {
            "required": artifact_verification_required,
            "outcome": artifact_outcome,
            "manifest_complete": expected_bundle_rows is not None,
            "expected_responses": (
                len(expected_bundle_rows)
                if expected_bundle_rows is not None
                else None
            ),
            "verified_responses": len(bundle_rows),
            "error_code": (
                "artifact_validation_failed"
                if artifact_validation_error is not None
                else None
            ),
        },
        "reconciliation": {
            "attempted": reconciliation_attempted,
            "outcome": reconciliation_outcome,
            "applied_windows": summary.applied_windows,
            "skipped_windows": summary.skipped_windows,
        },
        "responses": [_serialize_reference(row) for row in bundle_rows],
        "counts": {
            "provider_requests": summary.provider_requests,
            "requested_windows": summary.requested_windows,
            "applied_windows": summary.applied_windows,
            "skipped_windows": summary.skipped_windows,
            "split_windows": summary.split_windows,
            "games_received": summary.games_received,
            "player_rows_received": summary.player_rows_received,
            "games_created": summary.games_created,
            "games_updated": summary.games_updated,
            "games_unchanged": summary.games_unchanged,
            "player_rows_created": summary.player_rows_created,
            "player_rows_updated": summary.player_rows_updated,
            "player_rows_unchanged": summary.player_rows_unchanged,
            "supporting_records_created": summary.supporting_records_created,
            "discrepancies": len(discrepancies),
            "discrepancy_codes": dict(
                sorted(Counter(row.code for row in discrepancies).items())
            ),
            "severity": dict(sorted(severity_counts.items())),
        },
        "validation": {
            "outcome": validation_outcome,
            "error_codes": error_codes,
            "has_error_discrepancies": bool(error_codes),
            "dry_run_rolled_back": summary.dry_run and reconciliation_attempted,
        },
        "discrepancies": [
            {
                "code": row.code,
                "severity": row.severity,
                "dataset": row.dataset,
                "message": row.message,
                "window_start": _format_timestamp(row.window_start),
                "window_end": _format_timestamp(row.window_end),
                "provider_game_id": row.provider_game_id,
                "provider_team_id": row.provider_team_id,
                "provider_player_id": row.provider_player_id,
                "details": dict(row.details),
            }
            for row in discrepancies
        ],
    }


def build_artifact_validation_failure_report(
    *,
    season: int,
    dry_run: bool,
    start: datetime,
    end: datetime,
    window_days: int,
    requested_windows: int,
    code_version: str,
    bundles: tuple[ResponseBundleReference, ...],
    error: NCAAArtifactError,
) -> dict[str, Any]:
    """Build a safe report for replay validation that failed before DB access."""
    normalized_start = _utc_millisecond(start, "start")
    normalized_end = _utc_millisecond(end, "end")
    message = sanitize_failure_message(error)
    summary = GameLevelSyncSummary(
        season=season,
        dry_run=dry_run,
        provider_requests=0,
        requested_windows=requested_windows,
        applied_windows=0,
        skipped_windows=0,
        split_windows=0,
        games_received=0,
        player_rows_received=0,
        games_created=0,
        games_updated=0,
        games_unchanged=0,
        player_rows_created=0,
        player_rows_updated=0,
        player_rows_unchanged=0,
        supporting_records_created=0,
        discrepancies=(
            SyncDiscrepancy(
                code="artifact_validation_failed",
                severity="error",
                dataset="coverage",
                message=message,
                window_start=normalized_start,
                window_end=normalized_end,
            ),
        ),
    )
    report = build_discrepancy_report(
        summary,
        start=normalized_start,
        end=normalized_end,
        window_days=window_days,
        source_mode="replay",
        code_version=code_version,
        bundles=bundles,
        artifact_verification_required=True,
        artifact_validation_error=message,
        reconciliation_attempted=False,
    )
    report["failure"] = {
        "code": "artifact_validation_failed",
        "phase": "artifact_preflight",
        "exception_type": type(error).__name__,
        "message": message,
        "failed_window": None,
        "reconciliation_began": False,
        "failed_window_reconciliation_began": False,
    }
    report["transactions"] = {
        "rollback_outcome": "not_attempted",
        "rollback_error": None,
        "execute_audit_may_be_retained": False,
        "execute_audit_outcome": "not_applicable",
        "audit_error": None,
        "domain_commit_state": "none_committed",
        "failed_window_activity": {
            "reconciliation_attempted": False,
            "flush_confirmed": False,
            "commit_outcome": "not_committed",
            "rollback_confirmed": False,
        },
        "completed_windows": [],
    }
    report["runtime_observations"] = []
    report["artifact_verification"]["runtime_verified_responses"] = 0
    return report


def build_synchronization_failure_report(
    failure: GameLevelSyncFailure,
    *,
    start: datetime,
    end: datetime,
    window_days: int,
    source_mode: str,
    code_version: str,
    bundles: tuple[ResponseBundleReference, ...] = (),
    runtime_observations: tuple[ResponseBundleReference, ...] = (),
    expected_bundle_references: tuple[ResponseBundleReference, ...] | None = None,
) -> dict[str, Any]:
    """Serialize a failed synchronization without implying validation success."""
    context = failure.context
    failed_start = context.failed_window_start or _utc_millisecond(start, "start")
    failed_end = context.failed_window_end or _utc_millisecond(end, "end")
    failure_discrepancy = SyncDiscrepancy(
        code=context.code,
        severity="error",
        dataset="coverage",
        message=context.original_message,
        window_start=failed_start,
        window_end=failed_end,
        details=(("failure_phase", context.phase),),
    )
    summary = replace(
        failure.partial_summary,
        discrepancies=(
            *failure.partial_summary.discrepancies,
            failure_discrepancy,
        ),
    )
    artifact_required = source_mode == "replay"
    report = build_discrepancy_report(
        summary,
        start=start,
        end=end,
        window_days=window_days,
        source_mode=source_mode,
        code_version=code_version,
        bundles=bundles,
        artifact_verification_required=artifact_required,
        expected_bundle_references=expected_bundle_references,
        reconciliation_attempted=context.reconciliation_began,
    )
    failed_window = (
        {
            "start": _format_timestamp(context.failed_window_start),
            "end": _format_timestamp(context.failed_window_end),
        }
        if context.failed_window_start is not None
        and context.failed_window_end is not None
        else None
    )
    report["failure"] = {
        "code": context.code,
        "phase": context.phase,
        "exception_type": context.original_exception_type,
        "message": context.original_message,
        "failed_window": failed_window,
        "reconciliation_began": context.reconciliation_began,
        "failed_window_reconciliation_began": (
            context.failed_window_reconciliation_began
        ),
    }
    report["artifact_verification"]["outcome"] = (
        "runtime_verification_failed"
        if context.phase == "runtime_artifact_verification"
        else report["artifact_verification"]["outcome"]
    )
    report["artifact_verification"]["runtime_verified_responses"] = len(
        runtime_observations
    )
    report["runtime_observations"] = [
        _serialize_reference(row)
        for row in sorted(
            runtime_observations,
            key=lambda row: (row.start, row.end, row.endpoint),
        )
    ]
    report["reconciliation"] = {
        "attempted": context.reconciliation_began,
        "outcome": "failed" if context.reconciliation_began else "not_attempted",
        "applied_windows": summary.applied_windows,
        "skipped_windows": summary.skipped_windows,
    }
    report["transactions"] = {
        "rollback_outcome": context.rollback_outcome,
        "rollback_error": _optional_error(
            context.rollback_error_type,
            context.rollback_error_message,
        ),
        "execute_audit_may_be_retained": (
            context.execute_audit_may_be_retained
        ),
        "execute_audit_outcome": context.execute_audit_outcome,
        "audit_error": _optional_error(
            context.audit_error_type,
            context.audit_error_message,
        ),
        "domain_commit_state": context.domain_commit_state,
        "failed_window_activity": {
            "reconciliation_attempted": (
                context.failed_window_reconciliation_began
            ),
            "flush_confirmed": False,
            "commit_outcome": (
                "unknown"
                if context.phase == "transaction_commit"
                else "not_committed"
            ),
            "rollback_confirmed": context.rollback_outcome == "succeeded",
        },
        "completed_windows": [
            {
                "start": _format_timestamp(row.window_start),
                "end": _format_timestamp(row.window_end),
                "outcome": row.outcome,
                "transaction_state": row.transaction_state,
                "records_applied": row.records_applied,
            }
            for row in context.completed_windows
        ],
    }
    report["counts"]["semantics"] = (
        "Failure-report mutation counters describe reconciliation activity "
        "observed before the exception; commit state is established only by "
        "transactions.completed_windows, failed_window_activity, and "
        "domain_commit_state."
    )
    report["validation"] = {
        "outcome": "failed",
        "error_codes": sorted(
            set(report["validation"]["error_codes"]) | {context.code}
        ),
        "has_error_discrepancies": True,
        "dry_run_rolled_back": (
            summary.dry_run and context.rollback_outcome == "succeeded"
        ),
    }
    return report


def build_command_failure_report(
    *,
    season: int,
    dry_run: bool,
    start: datetime,
    end: datetime,
    window_days: int,
    requested_windows: int,
    source_mode: str,
    code_version: str,
    code: str,
    phase: str,
    error: Exception,
    bundles: tuple[ResponseBundleReference, ...] = (),
    runtime_observations: tuple[ResponseBundleReference, ...] = (),
    expected_bundle_references: tuple[ResponseBundleReference, ...] | None = None,
) -> dict[str, Any]:
    """Report a failure outside the service-owned transaction lifecycle."""
    message = safe_failure_message(error)
    normalized_start = _utc_millisecond(start, "start")
    normalized_end = _utc_millisecond(end, "end")
    summary = GameLevelSyncSummary(
        season=season,
        dry_run=dry_run,
        provider_requests=0,
        requested_windows=requested_windows,
        applied_windows=0,
        skipped_windows=0,
        split_windows=0,
        games_received=0,
        player_rows_received=0,
        games_created=0,
        games_updated=0,
        games_unchanged=0,
        player_rows_created=0,
        player_rows_updated=0,
        player_rows_unchanged=0,
        supporting_records_created=0,
        discrepancies=(
            SyncDiscrepancy(
                code=code,
                severity="error",
                dataset="coverage",
                message=message,
                window_start=normalized_start,
                window_end=normalized_end,
                details=(("failure_phase", phase),),
            ),
        ),
    )
    artifact_required = source_mode == "replay"
    artifact_error = (
        message
        if artifact_required and expected_bundle_references is None
        else None
    )
    report = build_discrepancy_report(
        summary,
        start=normalized_start,
        end=normalized_end,
        window_days=window_days,
        source_mode=source_mode,
        code_version=code_version,
        bundles=bundles,
        artifact_verification_required=artifact_required,
        expected_bundle_references=expected_bundle_references,
        artifact_validation_error=artifact_error,
        reconciliation_attempted=False,
    )
    report["failure"] = {
        "code": code,
        "phase": phase,
        "exception_type": type(error).__name__,
        "message": message,
        "failed_window": None,
        "reconciliation_began": False,
        "failed_window_reconciliation_began": False,
    }
    report["runtime_observations"] = [
        _serialize_reference(row)
        for row in sorted(
            runtime_observations,
            key=lambda row: (row.start, row.end, row.endpoint),
        )
    ]
    report["artifact_verification"]["runtime_verified_responses"] = len(
        runtime_observations
    )
    report["transactions"] = {
        "rollback_outcome": "not_attempted",
        "rollback_error": None,
        "execute_audit_may_be_retained": False,
        "execute_audit_outcome": "not_applicable",
        "audit_error": None,
        "domain_commit_state": "unknown",
        "failed_window_activity": {
            "reconciliation_attempted": False,
            "flush_confirmed": False,
            "commit_outcome": "unknown",
            "rollback_confirmed": False,
        },
        "completed_windows": [],
    }
    report["validation"] = {
        "outcome": "failed",
        "error_codes": [code],
        "has_error_discrepancies": True,
        "dry_run_rolled_back": False,
    }
    return report


def write_discrepancy_report(path: str | Path, report: dict[str, Any]) -> Path:
    target = _safe_new_file_path(path, required_suffix=".json")
    data = json.dumps(
        report,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ).encode("utf-8") + b"\n"
    _atomic_create(target, data, mode=0o400)
    return target


def validate_new_report_path(path: str | Path) -> Path:
    """Preflight a report destination without creating the report itself."""
    return _safe_new_file_path(path, required_suffix=".json")


def _build_bundle(
    *,
    endpoint: str,
    season: int,
    start: datetime,
    end: datetime,
    retrieved_at: datetime,
    code_version: str,
    filename: str,
    payload: list[dict[str, Any]],
) -> tuple[ResponseBundleReference, bytes]:
    counts = _payload_counts(endpoint, payload)
    payload_sha256 = hashlib.sha256(_canonical_json(payload)).hexdigest()
    metadata = {
        "format_version": BUNDLE_FORMAT_VERSION,
        "provider": PROVIDER,
        "endpoint": endpoint,
        "season": season,
        "window": {
            "start": _format_timestamp(start),
            "end": _format_timestamp(end),
            "inclusive": True,
        },
        "retrieved_at": _format_timestamp(retrieved_at),
        "code_version": code_version,
        "record_counts": counts,
        "payload_sha256": payload_sha256,
    }
    envelope = {"metadata": metadata, "payload": payload}
    bundle_sha256 = hashlib.sha256(_canonical_json(envelope)).hexdigest()
    document = {
        "bundle_sha256": bundle_sha256,
        **envelope,
    }
    uncompressed = _canonical_json(document)
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0) as stream:
        stream.write(uncompressed)
    reference = ResponseBundleReference(
        format_version=BUNDLE_FORMAT_VERSION,
        provider=PROVIDER,
        endpoint=endpoint,
        season=season,
        start=start,
        end=end,
        window_inclusive=True,
        retrieved_at=retrieved_at,
        filename=filename,
        payload_sha256=payload_sha256,
        bundle_sha256=bundle_sha256,
        container_records=counts["containers"],
        player_records=counts["players"],
        distinct_games=counts["distinct_games"],
        code_version=code_version,
    )
    return reference, buffer.getvalue()


def _load_bundle(
    path: Path,
    *,
    expected_endpoint: str,
    expected_season: int,
    expected_start: datetime,
    expected_end: datetime,
) -> tuple[ResponseBundleReference, list[dict[str, Any]]]:
    try:
        with gzip.open(path, "rb") as stream:
            raw = stream.read(MAX_DECOMPRESSED_BUNDLE_BYTES + 1)
    except (OSError, EOFError) as exc:
        raise NCAAArtifactError(
            f"replay bundle is not valid gzip: {path.name}"
        ) from exc
    if len(raw) > MAX_DECOMPRESSED_BUNDLE_BYTES:
        raise NCAAArtifactError("replay bundle exceeds the decompressed size limit")
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NCAAArtifactError(
            f"replay bundle contains invalid JSON: {path.name}"
        ) from exc
    if not isinstance(document, dict) or set(document) != {
        "bundle_sha256",
        "metadata",
        "payload",
    }:
        raise NCAAArtifactError("replay bundle has an invalid envelope")
    metadata = document.get("metadata")
    payload = document.get("payload")
    bundle_sha256 = document.get("bundle_sha256")
    if not isinstance(metadata, dict) or not isinstance(payload, list) or not all(
        isinstance(row, dict) for row in payload
    ):
        raise NCAAArtifactError("replay bundle metadata or payload is malformed")
    if not isinstance(bundle_sha256, str) or not _SHA256_RE.fullmatch(
        bundle_sha256
    ):
        raise NCAAArtifactError("replay bundle checksum is malformed")
    calculated_bundle_sha256 = hashlib.sha256(
        _canonical_json({"metadata": metadata, "payload": payload})
    ).hexdigest()
    if not secrets.compare_digest(bundle_sha256, calculated_bundle_sha256):
        raise NCAAArtifactError("replay bundle checksum verification failed")
    required_metadata = {
        "format_version",
        "provider",
        "endpoint",
        "season",
        "window",
        "retrieved_at",
        "code_version",
        "record_counts",
        "payload_sha256",
    }
    if set(metadata) != required_metadata:
        raise NCAAArtifactError("replay bundle metadata fields are incomplete")
    if metadata["format_version"] != BUNDLE_FORMAT_VERSION:
        raise NCAAArtifactError("unsupported replay bundle format version")
    if metadata["provider"] != PROVIDER:
        raise NCAAArtifactError("replay bundle provider does not match CBBD")
    if metadata["endpoint"] != expected_endpoint:
        raise NCAAArtifactError("replay bundle endpoint does not match request")
    if metadata["season"] != expected_season:
        raise NCAAArtifactError("replay bundle season does not match request")
    window = metadata.get("window")
    if not isinstance(window, dict) or set(window) != {
        "start",
        "end",
        "inclusive",
    }:
        raise NCAAArtifactError("replay bundle window metadata is malformed")
    if window["inclusive"] is not True:
        raise NCAAArtifactError("replay bundle window must be inclusive")
    bundle_start = _parse_timestamp(window.get("start"), "window.start")
    bundle_end = _parse_timestamp(window.get("end"), "window.end")
    if bundle_start != expected_start or bundle_end != expected_end:
        raise NCAAArtifactError("replay bundle UTC window does not match request")
    retrieved_at = _parse_timestamp(metadata.get("retrieved_at"), "retrieved_at")
    code_version = _required_text(metadata.get("code_version"), "code_version")
    payload_sha256 = metadata.get("payload_sha256")
    if not isinstance(payload_sha256, str) or not _SHA256_RE.fullmatch(
        payload_sha256
    ):
        raise NCAAArtifactError("replay payload checksum is malformed")
    calculated_payload_sha256 = hashlib.sha256(_canonical_json(payload)).hexdigest()
    if not secrets.compare_digest(payload_sha256, calculated_payload_sha256):
        raise NCAAArtifactError("replay payload checksum verification failed")
    expected_counts = _payload_counts(expected_endpoint, payload)
    if metadata.get("record_counts") != expected_counts:
        raise NCAAArtifactError("replay bundle record counts do not match payload")
    reference = ResponseBundleReference(
        format_version=metadata["format_version"],
        provider=metadata["provider"],
        endpoint=expected_endpoint,
        season=expected_season,
        start=expected_start,
        end=expected_end,
        window_inclusive=window["inclusive"],
        retrieved_at=retrieved_at,
        filename=path.name,
        payload_sha256=payload_sha256,
        bundle_sha256=bundle_sha256,
        container_records=expected_counts["containers"],
        player_records=expected_counts["players"],
        distinct_games=expected_counts["distinct_games"],
        code_version=code_version,
    )
    return reference, payload


def _payload_counts(endpoint: str, payload: list[dict[str, Any]]) -> dict[str, int]:
    if endpoint not in _ENDPOINT_SLUGS:
        raise NCAAArtifactError(f"unsupported bundle endpoint {endpoint!r}")
    players = 0
    game_ids: set[str] = set()
    for row in payload:
        identifier = row.get("id" if endpoint == "/games" else "gameId")
        if identifier is not None:
            game_ids.add(str(identifier))
        if endpoint == "/games/players":
            raw_players = row.get("players")
            if isinstance(raw_players, list):
                players += len(raw_players)
    return {
        "containers": len(payload),
        "players": players,
        "distinct_games": len(game_ids),
    }


def _serialize_reference(row: ResponseBundleReference) -> dict[str, Any]:
    return {
        "format_version": row.format_version,
        "provider": row.provider,
        "endpoint": row.endpoint,
        "season": row.season,
        "start": _format_timestamp(row.start),
        "end": _format_timestamp(row.end),
        "window_inclusive": row.window_inclusive,
        "retrieved_at": _format_timestamp(row.retrieved_at),
        "filename": row.filename,
        "payload_sha256": row.payload_sha256,
        "bundle_sha256": row.bundle_sha256,
        "record_counts": {
            "containers": row.container_records,
            "players": row.player_records,
            "distinct_games": row.distinct_games,
        },
        "code_version": row.code_version,
    }


def _optional_error(
    error_type: str | None, message: str | None
) -> dict[str, str] | None:
    if error_type is None and message is None:
        return None
    return {
        "type": error_type or "UnknownError",
        "message": message or "error contained no message",
    }


def safe_failure_message(error: object) -> str:
    return sanitize_failure_message(error)


def _safe_directory(path: str | Path, *, create: bool) -> Path:
    candidate = Path(path)
    if any(part == ".." for part in candidate.parts):
        raise NCAAArtifactError("artifact paths cannot contain parent traversal")
    _reject_symlink_components(candidate)
    if create:
        candidate.mkdir(mode=0o700, parents=True, exist_ok=True)
    _reject_symlink_components(candidate)
    if not candidate.exists() or not candidate.is_dir():
        raise NCAAArtifactError("artifact directory does not exist")
    resolved = candidate.resolve(strict=True)
    if resolved.is_symlink():
        raise NCAAArtifactError("artifact directory cannot be a symbolic link")
    metadata = resolved.stat()
    if metadata.st_uid != os.getuid():
        raise NCAAArtifactError("artifact directory must be owned by the current user")
    if stat.S_IMODE(metadata.st_mode) & 0o022:
        raise NCAAArtifactError(
            "artifact directory cannot be group- or world-writable"
        )
    return resolved


def _reject_symlink_components(path: Path) -> None:
    absolute = path if path.is_absolute() else Path.cwd() / path
    cursor = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        cursor = cursor / part
        if cursor.is_symlink():
            raise NCAAArtifactError(
                "artifact paths cannot contain symbolic links"
            )


def _safe_new_file_path(path: str | Path, *, required_suffix: str) -> Path:
    candidate = Path(path)
    if any(part == ".." for part in candidate.parts):
        raise NCAAArtifactError("artifact paths cannot contain parent traversal")
    if candidate.suffix != required_suffix:
        raise NCAAArtifactError(
            f"artifact filename must end with {required_suffix}"
        )
    parent = _safe_directory(candidate.parent or Path("."), create=True)
    target = parent / candidate.name
    _require_new_target(target)
    return target


def _require_new_target(path: Path) -> None:
    if path.is_symlink():
        raise NCAAArtifactError("artifact target cannot be a symbolic link")
    if path.exists():
        raise NCAAArtifactError(
            "refusing to overwrite existing artifact: " + path.name
        )


def _atomic_create(path: Path, data: bytes, *, mode: int) -> None:
    _require_new_target(path)
    temporary = path.parent / f".{path.name}.{secrets.token_hex(12)}.tmp"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    file_descriptor: int | None = None
    try:
        file_descriptor = os.open(temporary, flags, 0o600)
        with os.fdopen(file_descriptor, "wb", closefd=True) as stream:
            file_descriptor = None
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode, follow_symlinks=False)
        try:
            os.link(temporary, path, follow_symlinks=False)
        except FileExistsError as exc:
            raise NCAAArtifactError(
                "refusing to overwrite existing artifact: " + path.name
            ) from exc
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError as exc:
        raise NCAAArtifactError(
            f"could not create artifact safely: {path.name}"
        ) from exc
    finally:
        if file_descriptor is not None:
            os.close(file_descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise NCAAArtifactError("artifact data is not JSON serializable") from exc


def _utc_millisecond(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise NCAAArtifactError(f"{field} must be timezone-aware")
    normalized = value.astimezone(UTC)
    if normalized.microsecond % 1_000:
        raise NCAAArtifactError(f"{field} must be aligned to milliseconds")
    return normalized


def _truncate_to_millisecond(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise NCAAArtifactError(f"{field} must be timezone-aware")
    normalized = value.astimezone(UTC)
    return normalized.replace(
        microsecond=(normalized.microsecond // 1_000) * 1_000
    )


def _format_timestamp(value: datetime) -> str:
    return _utc_millisecond(value, "timestamp").isoformat(
        timespec="milliseconds"
    ).replace("+00:00", "Z")


def _parse_timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise NCAAArtifactError(f"replay bundle {field} must be an ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise NCAAArtifactError(
            f"replay bundle {field} must be an ISO timestamp"
        ) from exc
    return _utc_millisecond(parsed, field)


def _filename_timestamp(value: datetime) -> str:
    return _format_timestamp(value).replace("-", "").replace(":", "").replace(
        ".", ""
    )


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NCAAArtifactError(f"{field} must be a non-empty string")
    return value.strip()
