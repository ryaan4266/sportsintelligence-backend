from datetime import date, datetime, timezone

import pytest
from sqlalchemy import insert

from app.database import Base
from scripts.prepare_ncaa_demo import DEMO_TABLES, _export_query, _local_url


@pytest.mark.parametrize(("url", "demo"), [
    ("postgresql://localhost/athena_sports", True),
    ("postgresql://localhost/athena_demo_example", False),
    ("postgresql://example.test/athena_demo_example", True),
    ("postgresql://localhost/athena_demo_example?host=example.test", True),
])
def test_demo_rejects_nonlocal_and_wrong_database_targets(url, demo):
    with pytest.raises(ValueError, match="Expected a local PostgreSQL URL"):
        _local_url(url, demo=demo)


def test_demo_keeps_only_sanitized_referenced_provenance(db_session):
    tables = Base.metadata.tables
    runs = tables["ncaa_data_sync_runs"]
    athletes = tables["ncaa_athletes"]
    identities = tables["ncaa_external_player_identities"]
    timestamp = datetime(2026, 12, 3, tzinfo=timezone.utc)
    db_session.execute(insert(runs), [
        {
            "id": run_id,
            "idempotency_key": f"operator-fixture-{run_id}",
            "provider": "cbbd",
            "dataset": "games",
            "status": status,
            "request_count": 2,
            "error_message": "private operator fixture",
            "started_at": timestamp,
            "completed_at": timestamp,
        }
        for run_id, status in [(1, "succeeded"), (2, "failed"), (3, "succeeded")]
    ])
    db_session.execute(insert(athletes), {
        "id": 1, "display_name": "Demo Fixture", "date_of_birth": date(2000, 1, 1),
    })
    db_session.execute(insert(identities), [
        {
            "id": identity_id, "athlete_id": 1, "provider": "cbbd",
            "provider_player_id": f"provider-fixture-{identity_id}",
            "provider_source_id": f"source-fixture-{identity_id}",
            "last_sync_run_id": identity_id,
        }
        for identity_id in (1, 2)
    ])

    exported = [t for t in Base.metadata.sorted_tables if t.name in DEMO_TABLES]
    run_rows = db_session.execute(_export_query(runs, exported).order_by(runs.c.id)).mappings().all()
    assert [(r["id"], r["idempotency_key"], r["status"]) for r in run_rows] == [
        (1, "demo-run-1", "succeeded"), (2, "demo-run-2", "failed"),
    ]
    assert all(r["completed_at"] is not None for r in run_rows)
    assert {"request_count", "error_message"}.isdisjoint(run_rows[0])

    identity_rows = db_session.execute(
        _export_query(identities, exported).order_by(identities.c.id)
    ).mappings().all()
    assert [(r["provider_player_id"], r["athlete_id"], r["last_sync_run_id"]) for r in identity_rows] == [
        ("demo-player-1", 1, 1), ("demo-player-2", 1, 2),
    ]
    assert "provider_source_id" not in identity_rows[0]
    assert "date_of_birth" not in _export_query(athletes, exported).selected_columns
    assert {"users", "ncaa_watchlist_entries", "ncaa_sync_discrepancies", "players"}.isdisjoint(DEMO_TABLES)
