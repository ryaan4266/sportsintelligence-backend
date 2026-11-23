from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import NCAADataSyncRun, NCAASyncDiscrepancy


MAX_SYNC_DISCREPANCY_EVIDENCE_BYTES = 16_384
_SENSITIVE_ERROR_PATTERNS = (
    re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^@/\s]+@"),
    re.compile(r"(?im)(\bauthorization\b[\"']?\s*[:=]\s*)[^\r\n]+"),
    re.compile(r"(?i)(bearer\s+)[^\s,;]+"),
    re.compile(
        r"(?i)(\b(?:[a-z0-9]+[_-])*(?:api[_-]?key|access[_-]?token|token|"
        r"password|passwd|pwd|client[_-]?secret|secret(?:[_-]access[_-]key)?|"
        r"credential)(?:[_-][a-z0-9]+)*\b[\"']?\s*[:=]\s*)"
        r"[^\r\n,;}&]+"
    ),
)


class NCAASyncError(RuntimeError):
    pass


@dataclass(frozen=True)
class SyncDiscrepancy:
    code: str
    severity: Literal["info", "warning", "error"]
    dataset: str
    message: str
    window_start: datetime | None = None
    window_end: datetime | None = None
    provider_game_id: str | None = None
    provider_team_id: str | None = None
    provider_player_id: str | None = None
    details: tuple[tuple[str, str], ...] = ()


def sync_discrepancy_fingerprint(
    discrepancy: SyncDiscrepancy,
    *,
    season_year: int | None,
) -> str:
    """Return a stable content fingerprint independent of a sync run ID."""
    payload = _sync_discrepancy_payload(discrepancy, season_year=season_year)
    return hashlib.sha256(_canonical_json(payload)).hexdigest()


def persist_sync_discrepancies(
    session: Session,
    sync_run: NCAADataSyncRun,
    discrepancies: list[SyncDiscrepancy] | tuple[SyncDiscrepancy, ...],
    *,
    season_year: int | None,
) -> int:
    """Add deterministic, per-run discrepancy rows to the current transaction."""
    if sync_run.id is None:
        raise NCAASyncError("sync run must be persisted before discrepancies")
    existing = set(
        session.scalars(
            select(NCAASyncDiscrepancy.fingerprint).where(
                NCAASyncDiscrepancy.sync_run_id == sync_run.id
            )
        )
    )
    existing.update(
        row.fingerprint
        for row in session.new
        if isinstance(row, NCAASyncDiscrepancy)
        and row.sync_run_id == sync_run.id
    )
    prepared: list[tuple[str, dict[str, object]]] = []
    for discrepancy in discrepancies:
        payload = _sync_discrepancy_payload(
            discrepancy,
            season_year=season_year,
        )
        fingerprint = hashlib.sha256(_canonical_json(payload)).hexdigest()
        if fingerprint in existing:
            continue
        prepared.append((fingerprint, payload))
        existing.add(fingerprint)
    for fingerprint, payload in prepared:
        session.add(
            NCAASyncDiscrepancy(
                sync_run_id=sync_run.id,
                fingerprint=fingerprint,
                **payload,
            )
        )
    return len(prepared)


def sanitize_failure_message(error: object) -> str:
    """Return a bounded, credential-safe diagnostic or fail closed."""
    try:
        message = str(error).strip() or "exception contained no message"
        replacements = (
            r"\1[REDACTED]@",
            r"\1[REDACTED]",
            r"\1[REDACTED]",
            r"\1[REDACTED]",
        )
        for pattern, replacement in zip(
            _SENSITIVE_ERROR_PATTERNS,
            replacements,
            strict=True,
        ):
            message = pattern.sub(replacement, message)
        return message[:2000]
    except Exception:
        return "[REDACTED: error message unavailable]"


def _sync_discrepancy_payload(
    discrepancy: SyncDiscrepancy,
    *,
    season_year: int | None,
) -> dict[str, object]:
    evidence: dict[str, str] = {}
    for key, value in discrepancy.details:
        if not key or len(key) > 100:
            raise NCAASyncError(
                "sync discrepancy evidence keys must contain 1-100 characters"
            )
        if key in evidence:
            raise NCAASyncError("sync discrepancy evidence keys must be unique")
        safe_pair = sanitize_failure_message(f"{key}={value}")
        evidence[key] = safe_pair.partition("=")[2]
    if len(_canonical_json(evidence)) > MAX_SYNC_DISCREPANCY_EVIDENCE_BYTES:
        raise NCAASyncError(
            "sync discrepancy evidence exceeds the 16384-byte limit"
        )
    window_start = _optional_utc(discrepancy.window_start, "window_start")
    window_end = _optional_utc(discrepancy.window_end, "window_end")
    if (window_start is None) != (window_end is None):
        raise NCAASyncError(
            "sync discrepancy windows must be both null or both set"
        )
    if (
        window_start is not None
        and window_end is not None
        and window_start > window_end
    ):
        raise NCAASyncError(
            "sync discrepancy window start must not exceed its end"
        )
    return {
        "code": discrepancy.code,
        "severity": discrepancy.severity,
        "dataset": discrepancy.dataset,
        "message": sanitize_failure_message(discrepancy.message),
        "season_year": season_year,
        "window_start": window_start,
        "window_end": window_end,
        "provider_game_id": discrepancy.provider_game_id,
        "provider_team_id": discrepancy.provider_team_id,
        "provider_player_id": discrepancy.provider_player_id,
        "evidence": evidence,
    }


def _optional_utc(value: datetime | None, field_name: str) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise NCAASyncError(
            f"discrepancy {field_name} must be timezone-aware"
        )
    normalized = value.astimezone(UTC)
    if normalized.microsecond % 1_000:
        raise NCAASyncError(
            f"discrepancy {field_name} must be aligned to milliseconds"
        )
    return normalized


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        default=_canonical_json_default,
    ).encode("utf-8")


def _canonical_json_default(value: object) -> str:
    if isinstance(value, datetime):
        normalized = (
            value.replace(tzinfo=UTC)
            if value.tzinfo is None
            else value.astimezone(UTC)
        )
        return normalized.isoformat(timespec="milliseconds").replace(
            "+00:00", "Z"
        )
    raise TypeError(f"{type(value).__name__} is not JSON serializable")
