from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import NCAADataSyncRun, NCAASyncDiscrepancy
from app.services.ncaa_game_sync import (
    SyncDiscrepancy,
    persist_sync_discrepancies,
    sync_discrepancy_fingerprint,
)
from app.services.ncaa_sync import NCAASyncError


START = datetime(2026, 11, 17, tzinfo=UTC)
END = datetime(2026, 11, 17, 23, 59, 59, 999000, tzinfo=UTC)


def test_discrepancy_fingerprint_is_deterministic_and_content_sensitive() -> None:
    first = _discrepancy(details=(("team", "99"), ("reason", "non-D1")))
    reordered = _discrepancy(
        details=(("reason", "non-D1"), ("team", "99"))
    )
    changed = _discrepancy(provider_game_id="different-game")

    assert sync_discrepancy_fingerprint(
        first, season_year=2027
    ) == sync_discrepancy_fingerprint(reordered, season_year=2027)
    assert sync_discrepancy_fingerprint(
        first, season_year=2027
    ) != sync_discrepancy_fingerprint(changed, season_year=2027)


def test_per_run_deduplication_and_cross_run_retention(
    db_session: Session,
) -> None:
    first_run = _sync_run(db_session, "first")
    second_run = _sync_run(db_session, "second")
    discrepancy = _discrepancy()

    assert persist_sync_discrepancies(
        db_session,
        first_run,
        [discrepancy, discrepancy],
        season_year=2027,
    ) == 1
    assert persist_sync_discrepancies(
        db_session,
        first_run,
        [discrepancy],
        season_year=2027,
    ) == 0
    assert persist_sync_discrepancies(
        db_session,
        second_run,
        [discrepancy],
        season_year=2027,
    ) == 1
    db_session.commit()

    rows = db_session.scalars(
        select(NCAASyncDiscrepancy).order_by(
            NCAASyncDiscrepancy.sync_run_id
        )
    ).all()
    assert len(rows) == 2
    assert rows[0].fingerprint == rows[1].fingerprint
    assert rows[0].sync_run_id != rows[1].sync_run_id


def test_model_constraints_and_resolution_metadata(
    db_session: Session,
) -> None:
    sync_run = _sync_run(db_session, "constraints")
    row = _model_row(sync_run, fingerprint="a" * 64)
    db_session.add(row)
    db_session.commit()

    db_session.add(_model_row(sync_run, fingerprint="a" * 64))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    row.resolution_status = "resolved"
    row.resolved_at = datetime(2026, 11, 22, tzinfo=UTC)
    row.resolved_by = "operator@example.com"
    row.resolution_note = "Reviewed against the provider response."
    db_session.commit()
    assert row.resolution_status == "resolved"

    db_session.add(_model_row(sync_run, fingerprint="b" * 64, severity="fatal"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    invalid_resolution = _model_row(sync_run, fingerprint="c" * 64)
    invalid_resolution.resolved_at = datetime(2026, 11, 22, tzinfo=UTC)
    db_session.add(invalid_resolution)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    db_session.add(_model_row(sync_run, fingerprint="short"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_persisted_messages_and_evidence_are_credential_safe(
    db_session: Session,
) -> None:
    sync_run = _sync_run(db_session, "credentials")
    discrepancy = SyncDiscrepancy(
        code="provider_failure",
        severity="error",
        dataset="coverage",
        message=(
            "Authorization: Bearer message-secret\n"
            "postgresql://operator:database-secret@localhost/db"
        ),
        window_start=START,
        window_end=END,
        details=(
            ("authorization", "Bearer evidence-secret"),
            ("database_url", "postgresql://user:url-secret@localhost/db"),
        ),
    )

    persist_sync_discrepancies(
        db_session,
        sync_run,
        [discrepancy],
        season_year=2027,
    )
    db_session.commit()

    stored = db_session.scalar(select(NCAASyncDiscrepancy))
    assert stored is not None
    serialized = f"{stored.message} {stored.evidence}"
    assert "[REDACTED]" in serialized
    assert all(
        secret not in serialized
        for secret in (
            "message-secret",
            "database-secret",
            "evidence-secret",
            "url-secret",
        )
    )


def test_database_and_service_evidence_size_limits(
    db_session: Session,
) -> None:
    sync_run = _sync_run(db_session, "evidence")
    oversized_details = tuple(
        (f"field-{index}", "x" * 3_000) for index in range(10)
    )
    with pytest.raises(NCAASyncError, match="16384-byte limit"):
        persist_sync_discrepancies(
            db_session,
            sync_run,
            [
                _discrepancy(provider_game_id="valid-first"),
                _discrepancy(details=oversized_details),
            ],
            season_year=2027,
        )
    assert not any(
        isinstance(row, NCAASyncDiscrepancy) for row in db_session.new
    )

    db_session.add(
        _model_row(
            sync_run,
            fingerprint="d" * 64,
            evidence={"blob": "x" * 17_000},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_discrepancy_rows_follow_transaction_rollback(
    db_session: Session,
) -> None:
    sync_run = _sync_run(db_session, "rollback")
    persist_sync_discrepancies(
        db_session,
        sync_run,
        [_discrepancy()],
        season_year=2027,
    )
    db_session.flush()
    assert db_session.scalar(
        select(func.count(NCAASyncDiscrepancy.id))
    ) == 1

    db_session.rollback()

    assert db_session.scalar(
        select(func.count(NCAASyncDiscrepancy.id))
    ) == 0
    assert db_session.get(NCAADataSyncRun, sync_run.id) is not None


def _sync_run(session: Session, suffix: str) -> NCAADataSyncRun:
    sync_run = NCAADataSyncRun(
        idempotency_key=f"test:game-level:{suffix}",
        provider="cbbd",
        dataset="game_level",
        season_year=2027,
        window_start=START,
        window_end=END,
        status="succeeded",
    )
    session.add(sync_run)
    session.commit()
    return sync_run


def _discrepancy(
    *,
    provider_game_id: str = "500",
    details: tuple[tuple[str, str], ...] = (("team", "99"),),
) -> SyncDiscrepancy:
    return SyncDiscrepancy(
        code="non_division_i_opponent",
        severity="info",
        dataset="games",
        message="provider opponent is outside the Division I directory",
        window_start=START,
        window_end=END,
        provider_game_id=provider_game_id,
        provider_team_id="99",
        details=details,
    )


def _model_row(
    sync_run: NCAADataSyncRun,
    *,
    fingerprint: str,
    severity: str = "info",
    evidence: dict[str, str] | None = None,
) -> NCAASyncDiscrepancy:
    return NCAASyncDiscrepancy(
        sync_run_id=sync_run.id,
        fingerprint=fingerprint,
        code="test_discrepancy",
        severity=severity,
        dataset="games",
        message="test discrepancy",
        season_year=2027,
        window_start=START,
        window_end=END,
        provider_game_id="500",
        evidence=evidence or {},
    )
