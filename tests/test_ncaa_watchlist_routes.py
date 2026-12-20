from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    NCAAAthlete,
    NCAARosterMembership,
    NCAASeason,
    NCAATeam,
    NCAAWatchlistEntry,
)
from app.schemas.ncaa import (
    NCAABreakoutConfidenceResponse,
    NCAABreakoutPlayerResponse,
    NCAABreakoutTeamResponse,
)
from app.services.ncaa_breakout_discovery import (
    BreakoutReadUnavailable,
    NCAABreakoutReadService,
)
from app.services.ncaa_watchlist import save_ncaa_watchlist_entry


PASSWORD = "correct horse battery staple"


def _seed_ncaa(db: Session) -> tuple[NCAAAthlete, NCAAAthlete, NCAATeam]:
    season = NCAASeason(ending_year=2027, label="2026-27", is_current=True)
    team = NCAATeam(
        provider="cbbd",
        provider_team_id="team-1",
        school="Example State",
    )
    first = NCAAAthlete(display_name="Isaiah Brown")
    second = NCAAAthlete(display_name="Isaiah Brown")
    db.add_all([season, team, first, second])
    db.flush()
    db.add_all(
        [
            NCAARosterMembership(
                season_id=season.id,
                team_id=team.id,
                athlete_id=first.id,
            ),
            NCAARosterMembership(
                season_id=season.id,
                team_id=team.id,
                athlete_id=second.id,
            ),
        ]
    )
    db.commit()
    return first, second, team


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    register = client.post(
        "/auth/register",
        json={"email": email, "password": PASSWORD},
    )
    assert register.status_code == 201
    login = client.post(
        "/auth/login",
        json={"email": email, "password": PASSWORD},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.fixture(autouse=True)
def _clear_breakout_cache() -> None:
    NCAABreakoutReadService.clear_cache()


def test_watchlist_requires_authentication(client: TestClient) -> None:
    for method, path in (
        ("get", "/ncaa/watchlist?season=2027"),
        ("put", "/ncaa/watchlist/1"),
        ("get", "/ncaa/watchlist/1/status"),
        ("delete", "/ncaa/watchlist/1"),
    ):
        response = getattr(client, method)(path)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"


def test_save_status_list_and_remove_are_idempotent(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    athlete, _, team = _seed_ncaa(db_session)
    headers = _auth_headers(client, "owner@example.com")
    monkeypatch.setattr(
        NCAABreakoutReadService,
        "summaries_for_athletes",
        lambda self, **kwargs: {},
    )

    first = client.put(f"/ncaa/watchlist/{athlete.id}", headers=headers)
    duplicate = client.put(f"/ncaa/watchlist/{athlete.id}", headers=headers)
    assert first.status_code == 201
    assert duplicate.status_code == 200
    assert first.json() == duplicate.json()
    assert first.json()["saved"] is True

    status_response = client.get(
        f"/ncaa/watchlist/{athlete.id}/status",
        headers=headers,
    )
    assert status_response.status_code == 200
    assert status_response.json() == first.json()

    page = client.get("/ncaa/watchlist?season=2027", headers=headers)
    assert page.status_code == 200
    body = page.json()
    assert body["breakout_status"] == "available"
    assert body["pagination"] == {
        "total": 1,
        "limit": 50,
        "offset": 0,
        "has_more": False,
    }
    assert body["items"][0]["athlete_id"] == athlete.id
    assert body["items"][0]["display_name"] == "Isaiah Brown"
    assert body["items"][0]["teams"] == [
        {"team_id": team.id, "team_name": "Example State"}
    ]
    assert body["items"][0]["breakout_summary"] is None

    assert client.delete(
        f"/ncaa/watchlist/{athlete.id}", headers=headers
    ).status_code == 204
    assert client.delete(
        f"/ncaa/watchlist/{athlete.id}", headers=headers
    ).status_code == 204
    assert client.get(
        f"/ncaa/watchlist/{athlete.id}/status", headers=headers
    ).json() == {
        "athlete_id": athlete.id,
        "saved": False,
        "saved_at": None,
    }


def test_owner_isolation_and_same_name_athletes_remain_independent(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second, _ = _seed_ncaa(db_session)
    owner_a = _auth_headers(client, "owner-a@example.com")
    owner_b = _auth_headers(client, "owner-b@example.com")
    monkeypatch.setattr(
        NCAABreakoutReadService,
        "summaries_for_athletes",
        lambda self, **kwargs: {},
    )

    assert client.put(f"/ncaa/watchlist/{first.id}", headers=owner_a).status_code == 201
    assert client.put(f"/ncaa/watchlist/{second.id}", headers=owner_a).status_code == 201
    assert client.put(f"/ncaa/watchlist/{first.id}", headers=owner_b).status_code == 201

    ids_a = {
        item["athlete_id"]
        for item in client.get(
            "/ncaa/watchlist?season=2027", headers=owner_a
        ).json()["items"]
    }
    ids_b = {
        item["athlete_id"]
        for item in client.get(
            "/ncaa/watchlist?season=2027", headers=owner_b
        ).json()["items"]
    }
    assert ids_a == {first.id, second.id}
    assert ids_b == {first.id}

    assert client.delete(f"/ncaa/watchlist/{first.id}", headers=owner_b).status_code == 204
    assert client.get(
        f"/ncaa/watchlist/{first.id}/status", headers=owner_a
    ).json()["saved"] is True
    assert client.get(
        f"/ncaa/watchlist/{first.id}/status", headers=owner_b
    ).json()["saved"] is False


def test_invalid_and_missing_athletes_are_safe(
    client: TestClient,
    db_session: Session,
) -> None:
    _seed_ncaa(db_session)
    headers = _auth_headers(client, "owner@example.com")

    assert client.put("/ncaa/watchlist/0", headers=headers).status_code == 422
    missing = client.put("/ncaa/watchlist/999999", headers=headers)
    assert missing.status_code == 404
    assert "999999" in missing.json()["detail"]
    assert client.get(
        "/ncaa/watchlist/999999/status", headers=headers
    ).status_code == 404
    assert client.delete(
        "/ncaa/watchlist/999999", headers=headers
    ).status_code == 404
    assert client.get(
        "/ncaa/watchlist?season=2000", headers=headers
    ).status_code == 400


@pytest.mark.parametrize("is_demo_snapshot", [False, True])
def test_breakout_summary_is_bulk_composed_and_outage_does_not_hide_saves(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    is_demo_snapshot: bool,
) -> None:
    athlete, _, team = _seed_ncaa(db_session)
    headers = _auth_headers(client, "owner@example.com")
    assert client.put(f"/ncaa/watchlist/{athlete.id}", headers=headers).status_code == 201
    calls: list[tuple[int, ...]] = []
    latest_cutoff = datetime(2026, 12, 19, 23, 59, 59, 999999, tzinfo=timezone.utc)
    demo_cutoff = datetime(2026, 12, 13, 23, 59, 59, 999999, tzinfo=timezone.utc)
    monkeypatch.setattr(settings, "breakout_demo_snapshot", is_demo_snapshot)
    monkeypatch.setattr(
        NCAABreakoutReadService,
        "latest_complete_utc_cutoff",
        staticmethod(lambda reference_time=None: latest_cutoff),
    )

    def summaries(self, *, season: int, athlete_ids: list[int]):
        calls.append(tuple(athlete_ids))
        return {
            athlete.id: NCAABreakoutPlayerResponse(
                athlete_id=athlete.id,
                display_name=athlete.display_name,
                season=season,
                eligibility_status="ELIGIBLE",
                eligibility_class="provisional",
                score_status="SCORED",
                score=72.5,
                rank=19,
                tier="WATCH",
                provisional=True,
                standard_sample=False,
                priority_eligible=False,
                confidence=NCAABreakoutConfidenceResponse(
                    value=0.31,
                    level="medium",
                    provisional=True,
                ),
                improvement=0.1,
                current_quality=0.2,
                opportunity=0.0,
                recent_teams=[
                    NCAABreakoutTeamResponse(
                        team_id=team.id,
                        team_name=team.school,
                    )
                ],
                recent_sample=None,
                baseline_sample=None,
                primary_reason="Sustained scoring improvement",
                warnings=[],
            )
        }

    monkeypatch.setattr(NCAABreakoutReadService, "summaries_for_athletes", summaries)
    page = client.get("/ncaa/watchlist?season=2027", headers=headers)
    assert page.status_code == 200
    assert calls == [(athlete.id,)]
    summary = page.json()["items"][0]["breakout_summary"]
    assert summary["score"] == 72.5
    assert summary["confidence"]["level"] == "medium"
    assert summary["is_demo_snapshot"] is is_demo_snapshot
    expected_cutoff = demo_cutoff if is_demo_snapshot else latest_cutoff
    assert datetime.fromisoformat(summary["evaluation_cutoff"]) == expected_cutoff

    def unavailable(self, **kwargs):
        raise BreakoutReadUnavailable("do not expose raw details")

    monkeypatch.setattr(
        NCAABreakoutReadService,
        "summaries_for_athletes",
        unavailable,
    )
    degraded = client.get("/ncaa/watchlist?season=2027", headers=headers)
    assert degraded.status_code == 200
    assert degraded.json()["breakout_status"] == "temporarily_unavailable"
    assert degraded.json()["items"][0]["breakout_summary"] is None


def test_database_uniqueness_and_commit_failure_rollback(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    athlete, _, _ = _seed_ncaa(db_session)
    headers = _auth_headers(client, "owner@example.com")
    user_id = db_session.scalar(select(NCAAWatchlistEntry.owner_user_id).limit(1))
    assert user_id is None

    original_commit = db_session.commit

    def fail_commit() -> None:
        raise OperationalError("insert", {}, RuntimeError("private database detail"))

    monkeypatch.setattr(db_session, "commit", fail_commit)
    failed = client.put(f"/ncaa/watchlist/{athlete.id}", headers=headers)
    assert failed.status_code == 503
    assert failed.json() == {"detail": "Watchlist data is temporarily unavailable"}
    assert "private database detail" not in failed.text
    assert db_session.scalar(select(func.count(NCAAWatchlistEntry.id))) == 0
    monkeypatch.setattr(db_session, "commit", original_commit)

    user_id = db_session.scalar(select(NCAAWatchlistEntry.owner_user_id).limit(1))
    assert user_id is None
    from app.queries.users import get_user_by_email

    user = get_user_by_email(db_session, "owner@example.com")
    assert user is not None
    db_session.add_all(
        [
            NCAAWatchlistEntry(owner_user_id=user.id, athlete_id=athlete.id),
            NCAAWatchlistEntry(owner_user_id=user.id, athlete_id=athlete.id),
        ]
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_concurrent_duplicate_winner_is_returned_idempotently(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    athlete, _, _ = _seed_ncaa(db_session)
    from app.models import User
    import app.services.ncaa_watchlist as service

    owner = User(
        email="race-owner@example.com",
        password_hash="not-a-real-hash",
        is_active=True,
    )
    db_session.add(owner)
    db_session.flush()
    winner = NCAAWatchlistEntry(
        owner_user_id=owner.id,
        athlete_id=athlete.id,
    )
    db_session.add(winner)
    db_session.commit()
    lookups = iter((None, winner))

    monkeypatch.setattr(service, "ncaa_athlete_exists", lambda *args: True)
    monkeypatch.setattr(
        service,
        "get_ncaa_watchlist_entry",
        lambda *args: next(lookups),
    )

    def lose_unique_race() -> None:
        raise IntegrityError("insert", {}, RuntimeError("unique race"))

    monkeypatch.setattr(db_session, "commit", lose_unique_race)
    entry, created = save_ncaa_watchlist_entry(
        db_session,
        owner_user_id=owner.id,
        athlete_id=athlete.id,
    )
    assert created is False
    assert entry.id == winner.id
