from __future__ import annotations

from copy import deepcopy

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    NCAAAPPollRanking,
    NCAAAPPollSnapshot,
    NCAAAthlete,
    NCAADataSyncRun,
    NCAAExternalPlayerIdentity,
    NCAAPlayerSeasonStat,
    NCAARosterMembership,
    NCAASeason,
    NCAASyncDiscrepancy,
    NCAATeam,
    NCAATeamSeason,
)
from app.services.ncaa_sync import (
    NCAAIdentityConflictError,
    NCAASynchronizationService,
)


class FakeCBBDClient:
    def __init__(self) -> None:
        self.request_count = 0
        self.fail_rosters = False
        self.rosters = _roster_payload()
        self.stats = _stats_payload()

    def get_team_directory(self, _season: int):
        self.request_count += 1
        return deepcopy(_directory_payload())

    def get_rosters(self, _season: int):
        self.request_count += 1
        if self.fail_rosters:
            raise RuntimeError("controlled roster failure")
        return deepcopy(self.rosters)

    def get_player_season_stats(self, _season: int):
        self.request_count += 1
        return deepcopy(self.stats)

    def get_ap_rankings(self, _season: int):
        self.request_count += 1
        return deepcopy(_rankings_payload())


def test_sync_is_idempotent_and_supports_required_player_cases(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    first = service.sync_season(
        2027,
        ["directory", "rosters", "player_stats", "rankings"],
        force=True,
    )

    assert [summary.status for summary in first] == ["succeeded"] * 4
    assert client.request_count == 4
    assert db_session.scalar(select(func.count(NCAATeam.id))) == 2
    assert db_session.scalar(select(func.count(NCAATeamSeason.id))) == 2
    assert db_session.scalar(select(func.count(NCAAAthlete.id))) == 3
    assert db_session.scalar(select(func.count(NCAAExternalPlayerIdentity.id))) == 3
    assert db_session.scalar(select(func.count(NCAARosterMembership.id))) == 2
    assert db_session.scalar(select(func.count(NCAAPlayerSeasonStat.id))) == 3
    assert db_session.scalar(select(func.count(NCAAAPPollRanking.id))) == 2

    roster_only = db_session.scalar(
        select(NCAAAthlete).where(NCAAAthlete.display_name == "Roster Only")
    )
    stats_only = db_session.scalar(
        select(NCAAAthlete).where(NCAAAthlete.display_name == "Stats Only")
    )
    transfer = db_session.scalar(
        select(NCAAAthlete).where(NCAAAthlete.display_name == "Transfer Player")
    )
    assert roster_only is not None and roster_only.season_stats == []
    assert stats_only is not None and stats_only.roster_memberships == []
    assert transfer is not None and len(transfer.season_stats) == 2
    assert roster_only.roster_memberships[0].raw_position is None
    assert stats_only.season_stats[0].points is None
    assert stats_only.season_stats[0].games == 0
    assert db_session.scalar(
        select(NCAAAPPollRanking.ranking).where(
            NCAAAPPollRanking.points == 2
        )
    ) is None
    assert all(summary.skipped_non_division_i >= 0 for summary in first)
    assert first[1].skipped_non_division_i == 1
    assert first[2].skipped_non_division_i == 1

    before = _entity_counts(db_session)
    second = service.sync_season(
        2027,
        ["directory", "rosters", "player_stats", "rankings"],
        force=True,
    )
    assert _entity_counts(db_session) == before
    assert all(summary.created == 0 for summary in second)


def test_sync_updates_provider_corrections_without_duplicate_rows(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_season(2027, ["directory", "player_stats"], force=True)
    original_count = db_session.scalar(select(func.count(NCAAPlayerSeasonStat.id)))

    client.stats[0]["points"] = 99
    summary = service.sync_dataset(2027, "player_stats", force=True)

    corrected = db_session.scalar(
        select(NCAAPlayerSeasonStat).where(NCAAPlayerSeasonStat.points == 99)
    )
    assert corrected is not None
    assert summary.updated >= 1
    assert (
        db_session.scalar(select(func.count(NCAAPlayerSeasonStat.id)))
        == original_count
    )


def test_ap_top_25_sync_is_idempotent_and_preserves_null_ranking(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)

    first = service.sync_dataset(2027, "rankings", force=True)
    second = service.sync_dataset(2027, "rankings", force=True)

    assert first.status == "succeeded"
    assert second.created == 0
    assert db_session.scalar(select(func.count(NCAAAPPollSnapshot.id))) == 1
    assert db_session.scalar(select(func.count(NCAAAPPollRanking.id))) == 2
    null_rank = db_session.scalar(
        select(NCAAAPPollRanking).where(NCAAAPPollRanking.points == 2)
    )
    assert null_rank is not None
    assert null_rank.ranking is None


def test_failed_dataset_rolls_back_data_and_records_failure(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    client.fail_rosters = True

    with pytest.raises(RuntimeError, match="controlled roster failure"):
        service.sync_dataset(2027, "rosters", force=True)

    assert db_session.scalar(select(func.count(NCAARosterMembership.id))) == 0
    failed = db_session.scalar(
        select(NCAADataSyncRun)
        .where(NCAADataSyncRun.dataset == "rosters")
        .order_by(NCAADataSyncRun.id.desc())
    )
    assert failed is not None
    assert failed.status == "failed"
    assert failed.request_count == 1
    assert "controlled roster failure" in (failed.error_message or "")


def test_dry_run_rolls_back_directory_and_dependent_datasets(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )

    summaries = service.sync_season(
        2027, ["directory", "rosters", "player_stats"], dry_run=True, force=True
    )

    assert len(summaries) == 3
    assert all(summary.dry_run for summary in summaries)
    assert db_session.scalar(select(func.count(NCAASeason.id))) == 0
    assert db_session.scalar(select(func.count(NCAADataSyncRun.id))) == 0


def test_recent_success_prevents_unnecessary_provider_request(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=360
    )
    service.sync_dataset(2027, "directory", force=True)
    prior_requests = client.request_count

    summary = service.sync_dataset(2027, "directory")

    assert summary.status == "skipped"
    assert summary.provider_requests == 0
    assert client.request_count == prior_requests


def test_deion_ware_identical_roster_aliases_are_order_independent_and_audited(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    athlete = _seed_dual_alias_athlete(db_session, name="Deion Ware")
    players = [
        _roster_player(700, "deion-700", "Deion Ware", "G"),
        _roster_player(701, "deion-701", "Deion Ware", "G"),
    ]
    client.rosters = [_roster(10, players)]

    first = service.sync_dataset(2027, "rosters", force=True)
    client.rosters[0]["players"].reverse()
    second = service.sync_dataset(2027, "rosters", force=True)

    memberships = db_session.scalars(
        select(NCAARosterMembership).where(
            NCAARosterMembership.athlete_id == athlete.id
        )
    ).all()
    assert len(memberships) == 1
    assert memberships[0].raw_position == "G"
    for summary in (first, second):
        assert summary.records_received == 2
        assert summary.discrepancy_counts == {
            "canonical_roster_collision_deduplicated": 1
        }
        discrepancy = summary.discrepancies[0]
        evidence = dict(discrepancy.details)
        assert evidence["incoming_rows"] == "2"
        assert evidence["committed_rows"] == "1"
        assert "deion-700" in evidence["provider_identifiers"]
        assert "deion-701" in evidence["provider_identifiers"]

    stored = db_session.scalars(
        select(NCAASyncDiscrepancy).where(
            NCAASyncDiscrepancy.code
            == "canonical_roster_collision_deduplicated"
        )
    ).all()
    assert len(stored) == 2
    assert all("deion-700" in row.evidence["provider_identifiers"] for row in stored)
    assert all("deion-701" in row.evidence["provider_identifiers"] for row in stored)


def test_conflicting_roster_aliases_quarantine_target_before_any_update(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    athlete = _seed_dual_alias_athlete(db_session, name="Collision Player")
    season = db_session.scalar(
        select(NCAASeason).where(NCAASeason.ending_year == 2027)
    )
    team = db_session.scalar(
        select(NCAATeam).where(NCAATeam.provider_team_id == "10")
    )
    assert season is not None and team is not None
    stored = NCAARosterMembership(
        season_id=season.id,
        team_id=team.id,
        athlete_id=athlete.id,
        raw_position="C",
    )
    db_session.add(stored)
    db_session.commit()
    aliases = [
        _roster_player(700, "deion-700", "Collision Player", "G"),
        _roster_player(701, "deion-701", "Collision Player", "F"),
        _roster_player(702, "distinct-702", "Distinct Player", "C"),
    ]
    client.rosters = [_roster(10, aliases)]

    first = service.sync_dataset(2027, "rosters", force=True)
    client.rosters[0]["players"] = list(reversed(aliases))
    second = service.sync_dataset(2027, "rosters", force=True)

    db_session.refresh(stored)
    assert stored.raw_position == "C"
    assert first.discrepancy_counts == second.discrepancy_counts == {
        "canonical_roster_collision_quarantined": 1
    }
    assert db_session.scalar(
        select(func.count(NCAARosterMembership.id)).where(
            NCAARosterMembership.team_id == team.id
        )
    ) == 2
    distinct = db_session.scalar(
        select(NCAAAthlete).where(NCAAAthlete.display_name == "Distinct Player")
    )
    assert distinct is not None


def test_roster_collision_cannot_indirectly_update_team_metadata(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    athlete = _seed_dual_alias_athlete(db_session, name="Collision Player")
    team = db_session.scalar(
        select(NCAATeam).where(NCAATeam.provider_team_id == "10")
    )
    assert team is not None and team.provider_source_id == "team-10"
    client.rosters = [
        {
            **_roster(
                10,
                [
                    _roster_player(700, "deion-700", "Collision Player", "G"),
                    _roster_player(701, "deion-701", "Collision Player", "F"),
                ],
            ),
            "teamSourceId": "changed-team-source",
        }
    ]

    quarantined = service.sync_dataset(2027, "rosters", force=True)

    db_session.refresh(team)
    assert team.provider_source_id == "team-10"
    assert quarantined.created == 0
    assert quarantined.updated == 0
    assert quarantined.discrepancy_counts == {
        "canonical_roster_collision_quarantined": 1
    }
    assert db_session.scalar(
        select(func.count(NCAARosterMembership.id)).where(
            NCAARosterMembership.athlete_id == athlete.id
        )
    ) == 0

    client.rosters = [
        {
            **_roster(
                10,
                [_roster_player(702, "distinct-702", "Distinct Player", "C")],
            ),
            "teamSourceId": "changed-team-source",
        }
    ]
    valid = service.sync_dataset(2027, "rosters", force=True)

    db_session.refresh(team)
    assert team.provider_source_id == "changed-team-source"
    assert valid.updated == 1
    assert db_session.scalar(
        select(func.count(NCAARosterMembership.id)).where(
            NCAARosterMembership.team_id == team.id
        )
    ) == 1


def test_conflicting_roster_team_metadata_is_fail_closed(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    team = db_session.scalar(
        select(NCAATeam).where(NCAATeam.provider_team_id == "10")
    )
    assert team is not None
    client.rosters = [
        {
            **_roster(
                10,
                [_roster_player(702, "distinct-702", "Distinct One", "G")],
            ),
            "teamSourceId": "source-a",
        },
        {
            **_roster(
                10,
                [_roster_player(703, "distinct-703", "Distinct Two", "F")],
            ),
            "teamSourceId": "source-b",
        },
    ]

    summary = service.sync_dataset(2027, "rosters", force=True)

    db_session.refresh(team)
    assert team.provider_source_id == "team-10"
    assert summary.discrepancy_counts == {
        "roster_team_metadata_conflict_quarantined": 1
    }
    assert db_session.scalar(
        select(func.count(NCAARosterMembership.id)).where(
            NCAARosterMembership.team_id == team.id
        )
    ) == 2


def test_bulk_identity_resolution_is_not_repeated_during_apply(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    original = service._existing_identity
    calls = 0

    def counted_existing_identity(row):
        nonlocal calls
        calls += 1
        return original(row)

    monkeypatch.setattr(service, "_existing_identity", counted_existing_identity)
    service.sync_dataset(2027, "rosters", force=True)
    assert calls == 2

    calls = 0
    service.sync_dataset(2027, "player_stats", force=True)
    assert calls == 3


@pytest.mark.parametrize("dataset", ["rosters", "player_stats"])
@pytest.mark.parametrize("reverse_rows", [False, True])
def test_bulk_source_claim_conflicts_fail_during_preflight_without_mutation(
    db_session: Session,
    dataset: str,
    reverse_rows: bool,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    athlete, identity = _seed_null_source_identity(db_session)
    season = db_session.scalar(
        select(NCAASeason).where(NCAASeason.ending_year == 2027)
    )
    team = db_session.scalar(
        select(NCAATeam).where(NCAATeam.provider_team_id == "10")
    )
    assert season is not None and team is not None

    if dataset == "rosters":
        stored = NCAARosterMembership(
            season_id=season.id,
            team_id=team.id,
            athlete_id=athlete.id,
            raw_position="C",
        )
        rows = [
            _roster_player(700, "shared-source", "Mutated Existing", "G"),
            _roster_player(701, "shared-source", "Other Player", "F"),
        ]
        if reverse_rows:
            rows.reverse()
        client.rosters = [
            {
                **_roster(10, rows),
                "teamSourceId": "changed-team-source",
            }
        ]
    else:
        stored = NCAAPlayerSeasonStat(
            season_id=season.id,
            team_id=team.id,
            athlete_id=athlete.id,
            raw_position="C",
            games=12,
            points=77,
        )
        rows = [
            _stat(
                10,
                700,
                "shared-source",
                "Mutated Existing",
                games=12,
                points=10,
            ),
            _stat(
                10,
                701,
                "shared-source",
                "Other Player",
                games=12,
                points=20,
            ),
        ]
        if reverse_rows:
            rows.reverse()
        client.stats = rows
    db_session.add(stored)
    db_session.commit()
    baseline = _entity_counts(db_session)

    with pytest.raises(
        NCAAIdentityConflictError,
        match="provider source ID appeared with a different player ID",
    ):
        service.sync_dataset(2027, dataset, force=True)

    db_session.expire_all()
    assert _entity_counts(db_session) == baseline
    assert db_session.get(NCAAExternalPlayerIdentity, identity.id).provider_source_id is None
    assert db_session.get(NCAAAthlete, athlete.id).display_name == "Existing Player"
    assert db_session.get(NCAATeam, team.id).provider_source_id == "team-10"
    if dataset == "rosters":
        assert db_session.get(NCAARosterMembership, stored.id).raw_position == "C"
    else:
        assert db_session.get(NCAAPlayerSeasonStat, stored.id).points == 77


@pytest.mark.parametrize("dataset", ["rosters", "player_stats"])
def test_existing_identity_null_source_is_completed_without_conflict(
    db_session: Session,
    dataset: str,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    athlete, identity = _seed_null_source_identity(db_session)
    if dataset == "rosters":
        client.rosters = [
            _roster(
                10,
                [_roster_player(700, "completed-source", "Existing Player", "G")],
            )
        ]
    else:
        client.stats = [
            _stat(
                10,
                700,
                "completed-source",
                "Existing Player",
                games=12,
                points=10,
            )
        ]

    summary = service.sync_dataset(2027, dataset, force=True)

    db_session.refresh(identity)
    assert summary.status == "succeeded"
    assert identity.provider_source_id == "completed-source"
    assert db_session.scalar(
        select(func.count(NCAAAthlete.id)).where(NCAAAthlete.id == athlete.id)
    ) == 1
    assert db_session.scalar(
        select(func.count(NCAAExternalPlayerIdentity.id)).where(
            NCAAExternalPlayerIdentity.athlete_id == athlete.id
        )
    ) == 1


def test_season_stat_alias_collisions_preserve_stored_values_and_dry_run(
    db_session: Session,
) -> None:
    client = FakeCBBDClient()
    service = NCAASynchronizationService(
        db_session, client, min_refresh_minutes=0
    )
    service.sync_dataset(2027, "directory", force=True)
    athlete = _seed_dual_alias_athlete(db_session, name="Deion Ware")
    season = db_session.scalar(
        select(NCAASeason).where(NCAASeason.ending_year == 2027)
    )
    team = db_session.scalar(
        select(NCAATeam).where(NCAATeam.provider_team_id == "10")
    )
    assert season is not None and team is not None
    stored = NCAAPlayerSeasonStat(
        season_id=season.id,
        team_id=team.id,
        athlete_id=athlete.id,
        raw_position="G",
        games=12,
        points=77,
    )
    db_session.add(stored)
    db_session.commit()
    aliases = [
        _stat(10, 700, "deion-700", "Deion Ware", games=12, points=10),
        _stat(10, 701, "deion-701", "Deion Ware", games=12, points=20),
        _stat(10, 702, "distinct-702", "Distinct Player", games=1, points=3),
    ]
    client.stats = aliases

    dry_run = service.sync_dataset(
        2027, "player_stats", dry_run=True, force=True
    )
    db_session.refresh(stored)
    assert stored.points == 77
    assert dry_run.discrepancy_counts == {
        "canonical_season_stat_collision_quarantined": 1
    }
    assert db_session.scalar(
        select(func.count(NCAASyncDiscrepancy.id)).where(
            NCAASyncDiscrepancy.code
            == "canonical_season_stat_collision_quarantined"
        )
    ) == 0

    first = service.sync_dataset(2027, "player_stats", force=True)
    client.stats = list(reversed(aliases))
    second = service.sync_dataset(2027, "player_stats", force=True)
    db_session.refresh(stored)
    assert stored.points == 77
    assert first.discrepancy_counts == second.discrepancy_counts == {
        "canonical_season_stat_collision_quarantined": 1
    }
    distinct = db_session.scalar(
        select(NCAAPlayerSeasonStat).where(NCAAPlayerSeasonStat.points == 3)
    )
    assert distinct is not None

    client.stats = [
        _stat(10, 700, "deion-700", "Deion Ware", games=12, points=77),
        _stat(10, 701, "deion-701", "Deion Ware", games=12, points=77),
    ]
    identical = service.sync_dataset(2027, "player_stats", force=True)
    assert identical.discrepancy_counts == {
        "canonical_season_stat_collision_deduplicated": 1
    }
    db_session.refresh(stored)
    assert stored.points == 77


def _entity_counts(session: Session) -> tuple[int, ...]:
    models = (
        NCAASeason,
        NCAATeam,
        NCAATeamSeason,
        NCAAAthlete,
        NCAAExternalPlayerIdentity,
        NCAARosterMembership,
        NCAAPlayerSeasonStat,
        NCAAAPPollRanking,
    )
    return tuple(session.scalar(select(func.count(model.id))) or 0 for model in models)


def _directory_payload():
    return {
        "season": 2027,
        "seasonLabel": "2026-27",
        "conferences": [
            {"id": 1, "name": "Conference One", "abbreviation": "C1"}
        ],
        "teams": [
            {
                "id": 10,
                "sourceId": "team-10",
                "school": "Alpha",
                "mascot": "Aces",
                "abbreviation": "ALP",
                "displayName": "Alpha Aces",
                "conferenceId": 1,
            },
            {
                "id": 11,
                "sourceId": "team-11",
                "school": "Beta",
                "mascot": "Bears",
                "abbreviation": "BET",
                "displayName": "Beta Bears",
                "conferenceId": 1,
            },
        ],
    }


def _roster_payload():
    return [
        {
            "season": 2027,
            "teamId": 10,
            "teamSourceId": "team-10",
            "players": [
                {
                    "id": 100,
                    "sourceId": "player-100",
                    "name": "Transfer Player",
                    "position": "G",
                },
                {
                    "id": 101,
                    "sourceId": "player-101",
                    "name": "Roster Only",
                    "position": "",
                },
            ],
        },
        {
            "season": 2027,
            "teamId": 999,
            "players": [{"id": 999, "name": "Non D1", "position": "F"}],
        },
    ]


def _stats_payload():
    return [
        _stat(10, 100, "player-100", "Transfer Player", games=20, points=40),
        _stat(11, 100, "player-100", "Transfer Player", games=2, points=4),
        _stat(10, 102, "player-102", "Stats Only", games=0, points=None),
        _stat(999, 998, "player-998", "Non D1 Stat", games=1, points=2),
    ]


def _stat(team_id, athlete_id, source_id, name, *, games, points):
    return {
        "season": 2027,
        "teamId": team_id,
        "athleteId": athlete_id,
        "athleteSourceId": source_id,
        "name": name,
        "position": None,
        "games": games,
        "starts": None,
        "minutes": None,
        "points": points,
        "rebounds": None,
        "assists": None,
        "steals": None,
        "blocks": None,
        "turnovers": None,
        "fieldGoals": None,
        "twoPointFieldGoals": None,
        "threePointFieldGoals": None,
        "freeThrows": None,
    }


def _rankings_payload():
    return [
        {
            "season": 2027,
            "seasonType": "regular",
            "week": 1,
            "pollType": "AP Top 25",
            "pollDate": None,
            "teamId": 10,
            "ranking": 1,
            "points": 25,
            "firstPlaceVotes": 2,
        },
        {
            "season": 2027,
            "seasonType": "regular",
            "week": 1,
            "pollType": "AP Top 25",
            "pollDate": None,
            "teamId": 11,
            "ranking": None,
            "points": 2,
            "firstPlaceVotes": 0,
        },
        {
            "season": 2027,
            "seasonType": "regular",
            "week": 1,
            "pollType": "AP Top 25",
            "teamId": 999,
            "ranking": 3,
            "points": 10,
            "firstPlaceVotes": 0,
        },
    ]


def _seed_dual_alias_athlete(
    session: Session,
    *,
    name: str,
) -> NCAAAthlete:
    athlete = NCAAAthlete(display_name=name)
    session.add(athlete)
    session.flush()
    session.add_all(
        [
            NCAAExternalPlayerIdentity(
                athlete_id=athlete.id,
                provider="cbbd",
                provider_player_id="700",
                provider_source_id="deion-700",
            ),
            NCAAExternalPlayerIdentity(
                athlete_id=athlete.id,
                provider="cbbd",
                provider_player_id="701",
                provider_source_id="deion-701",
            ),
        ]
    )
    session.commit()
    return athlete


def _seed_null_source_identity(
    session: Session,
) -> tuple[NCAAAthlete, NCAAExternalPlayerIdentity]:
    athlete = NCAAAthlete(display_name="Existing Player")
    session.add(athlete)
    session.flush()
    identity = NCAAExternalPlayerIdentity(
        athlete_id=athlete.id,
        provider="cbbd",
        provider_player_id="700",
        provider_source_id=None,
    )
    session.add(identity)
    session.commit()
    return athlete, identity


def _roster(team_id: int, players: list[dict]) -> dict:
    return {
        "season": 2027,
        "teamId": team_id,
        "teamSourceId": f"team-{team_id}",
        "players": players,
    }


def _roster_player(
    athlete_id: int,
    source_id: str,
    name: str,
    position: str,
) -> dict:
    return {
        "id": athlete_id,
        "sourceId": source_id,
        "name": name,
        "position": position,
    }
