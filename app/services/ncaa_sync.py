from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Callable, Literal, TypeVar
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    NCAAAPPollRanking,
    NCAAAPPollSnapshot,
    NCAAAthlete,
    NCAAConference,
    NCAADataSyncRun,
    NCAAExternalPlayerIdentity,
    NCAAPlayerSeasonStat,
    NCAARosterMembership,
    NCAASeason,
    NCAATeam,
    NCAATeamSeason,
)
from app.providers.cbbd import CollegeBasketballDataClient
from app.services.ncaa_discrepancies import (
    NCAASyncError,
    SyncDiscrepancy,
    persist_sync_discrepancies,
)
from app.services.ncaa_normalization import (
    NormalizedAthlete,
    NormalizedDirectory,
    NormalizedPlayerSeasonStat,
    normalize_ap_rankings,
    normalize_directory,
    normalize_player_season_stats,
    normalize_rosters,
)

PROVIDER = "cbbd"
SUPPORTED_SEASONS = frozenset({2026, 2027})
Dataset = Literal["directory", "rosters", "player_stats", "rankings"]
DATASET_ORDER: tuple[Dataset, ...] = (
    "directory",
    "rosters",
    "player_stats",
    "rankings",
)


class NCAAIdentityConflictError(NCAASyncError):
    pass


@dataclass(frozen=True)
class SyncSummary:
    season: int
    dataset: Dataset
    status: Literal["succeeded", "failed", "skipped"]
    provider_requests: int
    records_received: int
    created: int
    updated: int
    unchanged: int
    skipped_non_division_i: int
    dry_run: bool
    error: str | None = None
    discrepancies: tuple[SyncDiscrepancy, ...] = ()

    @property
    def records_applied(self) -> int:
        return self.created + self.updated

    @property
    def discrepancy_counts(self) -> dict[str, int]:
        return dict(Counter(row.code for row in self.discrepancies))


@dataclass
class _Counts:
    received: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_non_division_i: int = 0
    discrepancies: list[SyncDiscrepancy] = field(default_factory=list)


T = TypeVar("T")


class NCAASynchronizationService:
    """Idempotent, transaction-scoped NCAA bulk synchronization."""

    def __init__(
        self,
        session: Session,
        client: CollegeBasketballDataClient,
        *,
        min_refresh_minutes: int | None = None,
    ) -> None:
        self.session = session
        self.client = client
        self.min_refresh_minutes = (
            settings.ncaa_sync_min_refresh_minutes
            if min_refresh_minutes is None
            else min_refresh_minutes
        )
        if self.min_refresh_minutes < 0:
            raise ValueError("min_refresh_minutes cannot be negative")

    def sync_season(
        self,
        season: int,
        datasets: list[Dataset] | tuple[Dataset, ...],
        *,
        dry_run: bool = False,
        force: bool = False,
    ) -> list[SyncSummary]:
        self._validate_season(season)
        requested = set(datasets)
        unknown = requested.difference(DATASET_ORDER)
        if unknown:
            raise ValueError(f"unsupported NCAA datasets: {sorted(unknown)}")
        ordered = [dataset for dataset in DATASET_ORDER if dataset in requested]
        if dry_run:
            summaries: list[SyncSummary] = []
            try:
                for dataset in ordered:
                    if not force and self._is_fresh(season, dataset):
                        summaries.append(
                            SyncSummary(
                                season=season,
                                dataset=dataset,
                                status="skipped",
                                provider_requests=0,
                                records_received=0,
                                created=0,
                                updated=0,
                                unchanged=0,
                                skipped_non_division_i=0,
                                dry_run=True,
                                discrepancies=(),
                            )
                        )
                        continue
                    started_requests = self.client.request_count
                    counts = self._process_dataset(season, dataset, None)
                    summaries.append(
                        SyncSummary(
                            season=season,
                            dataset=dataset,
                            status="succeeded",
                            provider_requests=(
                                self.client.request_count - started_requests
                            ),
                            records_received=counts.received,
                            created=counts.created,
                            updated=counts.updated,
                            unchanged=counts.unchanged,
                            skipped_non_division_i=(
                                counts.skipped_non_division_i
                            ),
                            dry_run=True,
                            discrepancies=tuple(counts.discrepancies),
                        )
                    )
                return summaries
            finally:
                self.session.rollback()
        return [
            self.sync_dataset(season, dataset, dry_run=False, force=force)
            for dataset in ordered
        ]

    def sync_dataset(
        self,
        season: int,
        dataset: Dataset,
        *,
        dry_run: bool = False,
        force: bool = False,
    ) -> SyncSummary:
        self._validate_season(season)
        if dataset not in DATASET_ORDER:
            raise ValueError(f"unsupported NCAA dataset: {dataset}")
        if not force and self._is_fresh(season, dataset):
            return SyncSummary(
                season=season,
                dataset=dataset,
                status="skipped",
                provider_requests=0,
                records_received=0,
                created=0,
                updated=0,
                unchanged=0,
                skipped_non_division_i=0,
                dry_run=dry_run,
                discrepancies=(),
            )

        started_requests = self.client.request_count
        run: NCAADataSyncRun | None = None
        if not dry_run:
            run = NCAADataSyncRun(
                idempotency_key=(
                    f"{PROVIDER}:{dataset}:{season}:"
                    f"{datetime.now(UTC).isoformat()}:{uuid4()}"
                ),
                provider=PROVIDER,
                dataset=dataset,
                season_year=season,
                status="running",
            )
            self.session.add(run)
            self.session.commit()

        try:
            counts = self._process_dataset(season, dataset, run)
            request_count = self.client.request_count - started_requests
            if dry_run:
                self.session.rollback()
            else:
                assert run is not None
                persist_sync_discrepancies(
                    self.session,
                    run,
                    counts.discrepancies,
                    season_year=season,
                )
                run.status = "succeeded"
                run.request_count = request_count
                run.records_received = counts.received
                run.records_applied = counts.created + counts.updated
                run.completed_at = datetime.now(UTC)
                self.session.commit()
            return SyncSummary(
                season=season,
                dataset=dataset,
                status="succeeded",
                provider_requests=request_count,
                records_received=counts.received,
                created=counts.created,
                updated=counts.updated,
                unchanged=counts.unchanged,
                skipped_non_division_i=counts.skipped_non_division_i,
                dry_run=dry_run,
                discrepancies=tuple(counts.discrepancies),
            )
        except Exception as exc:
            request_count = self.client.request_count - started_requests
            self.session.rollback()
            if run is not None:
                persisted_run = self.session.get(NCAADataSyncRun, run.id)
                if persisted_run is not None:
                    persisted_run.status = "failed"
                    persisted_run.request_count = request_count
                    persisted_run.error_message = _safe_error_message(exc)
                    persisted_run.completed_at = datetime.now(UTC)
                    self.session.commit()
            raise

    def _process_dataset(
        self,
        season: int,
        dataset: Dataset,
        run: NCAADataSyncRun | None,
    ) -> _Counts:
        handlers: dict[Dataset, Callable[[int, NCAADataSyncRun | None], _Counts]] = {
            "directory": self._sync_directory,
            "rosters": self._sync_rosters,
            "player_stats": self._sync_player_stats,
            "rankings": self._sync_rankings,
        }
        return handlers[dataset](season, run)

    def _sync_directory(
        self, season_year: int, run: NCAADataSyncRun | None
    ) -> _Counts:
        directory = normalize_directory(
            self.client.get_team_directory(season_year), season_year
        )
        counts = _Counts(
            received=len(directory.conferences) + len(directory.teams)
        )
        observed_at = datetime.now(UTC)
        season = self._upsert_season(directory, counts)
        conference_ids: dict[str, int] = {}

        for row in directory.conferences:
            conference = self.session.scalar(
                select(NCAAConference).where(
                    NCAAConference.provider == PROVIDER,
                    NCAAConference.provider_conference_id == row.provider_id,
                )
            )
            values = {
                "name": row.name,
                "abbreviation": row.abbreviation,
                "observed_at": observed_at,
                "last_sync_run_id": run.id if run else None,
            }
            conference, state = self._upsert(
                conference,
                NCAAConference(
                    provider=PROVIDER,
                    provider_conference_id=row.provider_id,
                    **values,
                ),
                values,
            )
            _increment(counts, state)
            self.session.flush()
            conference_ids[row.provider_id] = conference.id

        for row in directory.teams:
            team = self.session.scalar(
                select(NCAATeam).where(
                    NCAATeam.provider == PROVIDER,
                    NCAATeam.provider_team_id == row.provider_id,
                )
            )
            team_values = {
                "provider_source_id": row.provider_source_id,
                "school": row.school,
                "mascot": row.mascot,
                "abbreviation": row.abbreviation,
                "display_name": row.display_name,
                "observed_at": observed_at,
                "last_sync_run_id": run.id if run else None,
            }
            team, state = self._upsert(
                team,
                NCAATeam(
                    provider=PROVIDER,
                    provider_team_id=row.provider_id,
                    **team_values,
                ),
                team_values,
            )
            _increment(counts, state)
            self.session.flush()

            membership = self.session.scalar(
                select(NCAATeamSeason).where(
                    NCAATeamSeason.season_id == season.id,
                    NCAATeamSeason.team_id == team.id,
                )
            )
            membership_values = {
                "conference_id": conference_ids.get(row.conference_provider_id),
                "is_division_i": True,
                "directory_verified_at": observed_at,
                "observed_at": observed_at,
                "last_sync_run_id": run.id if run else None,
            }
            _, state = self._upsert(
                membership,
                NCAATeamSeason(
                    season_id=season.id,
                    team_id=team.id,
                    **membership_values,
                ),
                membership_values,
            )
            _increment(counts, state)
        return counts

    def _sync_rosters(
        self, season_year: int, run: NCAADataSyncRun | None
    ) -> _Counts:
        season, teams = self._division_i_population(season_year)
        rosters = normalize_rosters(self.client.get_rosters(season_year), season_year)
        counts = _Counts(received=sum(len(row.players) for row in rosters))
        observed_at = datetime.now(UTC)
        candidates: dict[
            tuple[int, str],
            list[
                tuple[
                    NCAATeam,
                    NormalizedAthlete,
                    NCAAExternalPlayerIdentity | None,
                ]
            ],
        ] = defaultdict(list)
        team_source_candidates: dict[int, set[str]] = defaultdict(set)
        teams_by_id: dict[int, NCAATeam] = {}
        source_claims: dict[str, str] = {}
        for roster in sorted(
            rosters,
            key=lambda row: (
                row.team_provider_id,
                row.team_provider_source_id or "",
            ),
        ):
            team = teams.get(roster.team_provider_id)
            if team is None:
                counts.skipped_non_division_i += len(roster.players)
                continue
            teams_by_id[team.id] = team
            if roster.team_provider_source_id:
                team_source_candidates[team.id].add(
                    roster.team_provider_source_id
                )
            for player in roster.players:
                identity = self._existing_identity(player)
                _validate_source_claim(
                    player,
                    source_claims,
                )
                candidates[
                    (team.id, _canonical_identity_key(identity, player))
                ].append((team, player, identity))

        safe_team_ids: set[int] = set()
        applied_identities: dict[str, NCAAExternalPlayerIdentity] = {}
        for key in sorted(candidates):
            matches = candidates[key]
            team = matches[0][0]
            players = [player for _, player, _ in matches]
            if len(matches) > 1:
                identical = _all_semantically_identical(
                    players,
                    _roster_semantic_values,
                )
                counts.discrepancies.append(
                    _canonical_collision_discrepancy(
                        dataset="rosters",
                        code=(
                            "canonical_roster_collision_deduplicated"
                            if identical
                            else "canonical_roster_collision_quarantined"
                        ),
                        severity="warning" if identical else "error",
                        message=(
                            "semantically identical roster aliases resolved to "
                            "one canonical athlete and were processed once"
                            if identical
                            else "conflicting roster aliases resolved to one "
                            "canonical athlete; the target was quarantined"
                        ),
                        team=team,
                        players=players,
                        canonical_key=key[1],
                        committed_rows=1 if identical else 0,
                    )
                )
                if not identical:
                    continue
            team, player, identity = min(
                matches,
                key=lambda match: _provider_identity_pair(match[1]),
            )
            safe_team_ids.add(team.id)
            identity = identity or applied_identities.get(player.provider_id)
            athlete, identity = self._resolve_athlete(
                player,
                identity,
                run,
                observed_at,
                counts,
            )
            applied_identities[player.provider_id] = identity
            membership = self.session.scalar(
                select(NCAARosterMembership).where(
                    NCAARosterMembership.season_id == season.id,
                    NCAARosterMembership.team_id == team.id,
                    NCAARosterMembership.athlete_id == athlete.id,
                )
            )
            values = {
                "raw_position": player.raw_position,
                "observed_at": observed_at,
                "last_sync_run_id": run.id if run else None,
            }
            _, state = self._upsert(
                membership,
                NCAARosterMembership(
                    season_id=season.id,
                    team_id=team.id,
                    athlete_id=athlete.id,
                    **values,
                ),
                values,
            )
            _increment(counts, state)

        for team_id in sorted(team_source_candidates):
            source_ids = team_source_candidates[team_id]
            team = teams_by_id[team_id]
            if len(source_ids) > 1:
                counts.discrepancies.append(
                    _roster_team_metadata_discrepancy(team, source_ids)
                )
                continue
            if team_id not in safe_team_ids:
                continue
            provider_source_id = next(iter(source_ids))
            if team.provider_source_id != provider_source_id:
                team.provider_source_id = provider_source_id
                team.observed_at = observed_at
                team.last_sync_run_id = run.id if run else None
                counts.updated += 1
        return counts

    def _sync_player_stats(
        self, season_year: int, run: NCAADataSyncRun | None
    ) -> _Counts:
        season, teams = self._division_i_population(season_year)
        rows = normalize_player_season_stats(
            self.client.get_player_season_stats(season_year), season_year
        )
        counts = _Counts(received=len(rows))
        observed_at = datetime.now(UTC)
        candidates: dict[
            tuple[int, str],
            list[
                tuple[
                    NCAATeam,
                    NormalizedPlayerSeasonStat,
                    NCAAExternalPlayerIdentity | None,
                ]
            ],
        ] = defaultdict(list)
        source_claims: dict[str, str] = {}
        for row in rows:
            team = teams.get(row.team_provider_id)
            if team is None:
                counts.skipped_non_division_i += 1
                continue
            identity = self._existing_identity(row.athlete)
            _validate_source_claim(
                row.athlete,
                source_claims,
            )
            candidates[
                (team.id, _canonical_identity_key(identity, row.athlete))
            ].append((team, row, identity))

        applied_identities: dict[str, NCAAExternalPlayerIdentity] = {}
        for key in sorted(candidates):
            matches = candidates[key]
            team = matches[0][0]
            target_rows = [row for _, row, _ in matches]
            if len(matches) > 1:
                identical = _all_semantically_identical(
                    target_rows,
                    _season_stat_semantic_values,
                )
                counts.discrepancies.append(
                    _canonical_collision_discrepancy(
                        dataset="player_stats",
                        code=(
                            "canonical_season_stat_collision_deduplicated"
                            if identical
                            else "canonical_season_stat_collision_quarantined"
                        ),
                        severity="warning" if identical else "error",
                        message=(
                            "semantically identical season-stat aliases resolved "
                            "to one canonical athlete and were processed once"
                            if identical
                            else "conflicting season-stat aliases resolved to one "
                            "canonical athlete; the target was quarantined"
                        ),
                        team=team,
                        players=[row.athlete for row in target_rows],
                        canonical_key=key[1],
                        committed_rows=1 if identical else 0,
                    )
                )
                if not identical:
                    continue
            team, row, identity = min(
                matches,
                key=lambda match: _provider_identity_pair(match[1].athlete),
            )
            identity = identity or applied_identities.get(
                row.athlete.provider_id
            )
            athlete, identity = self._resolve_athlete(
                row.athlete,
                identity,
                run,
                observed_at,
                counts,
            )
            applied_identities[row.athlete.provider_id] = identity
            stat = self.session.scalar(
                select(NCAAPlayerSeasonStat).where(
                    NCAAPlayerSeasonStat.season_id == season.id,
                    NCAAPlayerSeasonStat.team_id == team.id,
                    NCAAPlayerSeasonStat.athlete_id == athlete.id,
                )
            )
            values = _stat_values(row)
            values.update(
                raw_position=row.athlete.raw_position,
                observed_at=observed_at,
                last_sync_run_id=run.id if run else None,
            )
            _, state = self._upsert(
                stat,
                NCAAPlayerSeasonStat(
                    season_id=season.id,
                    team_id=team.id,
                    athlete_id=athlete.id,
                    **values,
                ),
                values,
            )
            _increment(counts, state)
        return counts

    def _sync_rankings(
        self, season_year: int, run: NCAADataSyncRun | None
    ) -> _Counts:
        season, teams = self._division_i_population(season_year)
        rows = normalize_ap_rankings(
            self.client.get_ap_rankings(season_year), season_year
        )
        counts = _Counts(received=len(rows))
        observed_at = datetime.now(UTC)
        snapshots: dict[tuple[str, int], NCAAAPPollSnapshot] = {}
        for row in rows:
            team = teams.get(row.team_provider_id)
            if team is None:
                counts.skipped_non_division_i += 1
                continue
            key = (row.season_type, row.week)
            snapshot = snapshots.get(key)
            if snapshot is None:
                snapshot = self.session.scalar(
                    select(NCAAAPPollSnapshot).where(
                        NCAAAPPollSnapshot.season_id == season.id,
                        NCAAAPPollSnapshot.season_type == row.season_type,
                        NCAAAPPollSnapshot.week == row.week,
                    )
                )
                snapshot_values = {
                    "poll_date": row.poll_date,
                    "observed_at": observed_at,
                    "last_sync_run_id": run.id if run else None,
                }
                snapshot, state = self._upsert(
                    snapshot,
                    NCAAAPPollSnapshot(
                        season_id=season.id,
                        season_type=row.season_type,
                        week=row.week,
                        **snapshot_values,
                    ),
                    snapshot_values,
                )
                _increment(counts, state)
                self.session.flush()
                snapshots[key] = snapshot
            ranking = self.session.scalar(
                select(NCAAAPPollRanking).where(
                    NCAAAPPollRanking.snapshot_id == snapshot.id,
                    NCAAAPPollRanking.team_id == team.id,
                )
            )
            ranking_values = {
                "ranking": row.ranking,
                "points": row.points,
                "first_place_votes": row.first_place_votes,
                "observed_at": observed_at,
                "last_sync_run_id": run.id if run else None,
            }
            _, state = self._upsert(
                ranking,
                NCAAAPPollRanking(
                    snapshot_id=snapshot.id,
                    team_id=team.id,
                    **ranking_values,
                ),
                ranking_values,
            )
            _increment(counts, state)
        return counts

    def _upsert_season(
        self, directory: NormalizedDirectory, counts: _Counts
    ) -> NCAASeason:
        season = self.session.scalar(
            select(NCAASeason).where(NCAASeason.ending_year == directory.season)
        )
        values = {"label": directory.label, "is_current": directory.season == 2027}
        season, state = self._upsert(
            season,
            NCAASeason(ending_year=directory.season, **values),
            values,
        )
        _increment(counts, state)
        self.session.flush()
        return season

    def _division_i_population(
        self, season_year: int
    ) -> tuple[NCAASeason, dict[str, NCAATeam]]:
        season = self.session.scalar(
            select(NCAASeason).where(NCAASeason.ending_year == season_year)
        )
        if season is None:
            raise NCAASyncError(
                f"Division I directory for {season_year} is missing; "
                "sync directory first"
            )
        teams = self.session.scalars(
            select(NCAATeam)
            .join(NCAATeamSeason, NCAATeamSeason.team_id == NCAATeam.id)
            .where(
                NCAATeamSeason.season_id == season.id,
                NCAATeamSeason.is_division_i.is_(True),
                NCAATeam.provider == PROVIDER,
            )
        ).all()
        if not teams:
            raise NCAASyncError(
                f"Division I directory for {season_year} is empty; sync directory first"
            )
        return season, {team.provider_team_id: team for team in teams}

    def _resolve_athlete(
        self,
        row: NormalizedAthlete,
        identity: NCAAExternalPlayerIdentity | None,
        run: NCAADataSyncRun | None,
        observed_at: datetime,
        counts: _Counts,
    ) -> tuple[NCAAAthlete, NCAAExternalPlayerIdentity]:
        if identity is None:
            athlete = NCAAAthlete(
                display_name=row.display_name,
                first_name=row.first_name,
                last_name=row.last_name,
                date_of_birth=row.date_of_birth,
            )
            self.session.add(athlete)
            self.session.flush()
            identity = NCAAExternalPlayerIdentity(
                athlete_id=athlete.id,
                provider=PROVIDER,
                provider_player_id=row.provider_id,
                provider_source_id=row.provider_source_id,
                last_sync_run_id=run.id if run else None,
                first_seen_at=observed_at,
                last_seen_at=observed_at,
            )
            self.session.add(identity)
            self.session.flush()
            counts.created += 2
            return athlete, identity

        athlete = identity.athlete
        changed = False
        athlete_values = {
            "display_name": row.display_name,
            "first_name": row.first_name,
            "last_name": row.last_name,
            "date_of_birth": row.date_of_birth,
        }
        for field, value in athlete_values.items():
            if value is not None and getattr(athlete, field) != value:
                setattr(athlete, field, value)
                changed = True
        if (
            row.provider_source_id is not None
            and identity.provider_source_id != row.provider_source_id
        ):
            identity.provider_source_id = row.provider_source_id
            changed = True
        identity.last_seen_at = observed_at
        identity.last_sync_run_id = run.id if run else None
        if changed:
            counts.updated += 1
        else:
            counts.unchanged += 1
        return athlete, identity

    def _existing_identity(
        self,
        row: NormalizedAthlete,
    ) -> NCAAExternalPlayerIdentity | None:
        by_provider_id = self.session.scalar(
            select(NCAAExternalPlayerIdentity).where(
                NCAAExternalPlayerIdentity.provider == PROVIDER,
                NCAAExternalPlayerIdentity.provider_player_id == row.provider_id,
            )
        )
        by_source_id = None
        if row.provider_source_id:
            by_source_id = self.session.scalar(
                select(NCAAExternalPlayerIdentity).where(
                    NCAAExternalPlayerIdentity.provider == PROVIDER,
                    NCAAExternalPlayerIdentity.provider_source_id
                    == row.provider_source_id,
                )
            )
        if (
            by_provider_id is not None
            and by_source_id is not None
            and by_provider_id.athlete_id != by_source_id.athlete_id
        ):
            raise NCAAIdentityConflictError(
                "provider player ID and source ID resolve to different athletes"
            )
        identity = by_provider_id or by_source_id
        if identity is not None and identity.provider_player_id != row.provider_id:
            raise NCAAIdentityConflictError(
                "provider source ID appeared with a different player ID"
            )
        return identity

    def _is_fresh(self, season: int, dataset: Dataset) -> bool:
        if self.min_refresh_minutes == 0:
            return False
        cutoff = datetime.now(UTC) - timedelta(minutes=self.min_refresh_minutes)
        return (
            self.session.scalar(
                select(NCAADataSyncRun.id)
                .where(
                    NCAADataSyncRun.provider == PROVIDER,
                    NCAADataSyncRun.dataset == dataset,
                    NCAADataSyncRun.season_year == season,
                    NCAADataSyncRun.status == "succeeded",
                    NCAADataSyncRun.completed_at >= cutoff,
                )
                .limit(1)
            )
            is not None
        )

    def _upsert(
        self,
        existing: T | None,
        new_record: T,
        values: dict[str, object],
    ) -> tuple[T, Literal["created", "updated", "unchanged"]]:
        if existing is None:
            self.session.add(new_record)
            return new_record, "created"
        changed = False
        for field, value in values.items():
            if field in {"observed_at", "last_sync_run_id"}:
                continue
            if getattr(existing, field) != value:
                setattr(existing, field, value)
                changed = True
        if "observed_at" in values and hasattr(existing, "observed_at"):
            existing.observed_at = values["observed_at"]
        if "last_sync_run_id" in values and hasattr(
            existing, "last_sync_run_id"
        ):
            existing.last_sync_run_id = values["last_sync_run_id"]
        return existing, "updated" if changed else "unchanged"

    @staticmethod
    def _validate_season(season: int) -> None:
        if season not in SUPPORTED_SEASONS:
            raise ValueError(
                f"season {season} is unsupported; choose one of "
                f"{sorted(SUPPORTED_SEASONS)}"
            )


def _increment(counts: _Counts, state: str) -> None:
    setattr(counts, state, getattr(counts, state) + 1)


def _safe_error_message(exc: Exception) -> str:
    message = f"{type(exc).__name__}: {exc}"
    return message[:2000]


def _stat_values(row: NormalizedPlayerSeasonStat) -> dict[str, object]:
    fields = (
        "games",
        "starts",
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
        "field_goal_percentage",
        "two_point_made",
        "two_point_attempted",
        "two_point_percentage",
        "three_point_made",
        "three_point_attempted",
        "three_point_percentage",
        "free_throws_made",
        "free_throws_attempted",
        "free_throw_percentage",
    )
    return {field: getattr(row, field) for field in fields}


def _canonical_identity_key(
    identity: NCAAExternalPlayerIdentity | None,
    athlete: NormalizedAthlete,
) -> str:
    if identity is not None:
        return f"athlete:{identity.athlete_id:020d}"
    return f"provider:{athlete.provider_id}"


def _provider_identity_pair(athlete: NormalizedAthlete) -> tuple[str, str]:
    return athlete.provider_id, athlete.provider_source_id or ""


def _validate_source_claim(
    athlete: NormalizedAthlete,
    source_claims: dict[str, str],
) -> None:
    source_id = athlete.provider_source_id
    if source_id is None:
        return
    prior_provider_id = source_claims.setdefault(
        source_id,
        athlete.provider_id,
    )
    if prior_provider_id != athlete.provider_id:
        raise NCAAIdentityConflictError(
            "provider source ID appeared with a different player ID"
        )


def _athlete_semantic_values(athlete: NormalizedAthlete) -> tuple[object, ...]:
    return (
        athlete.display_name,
        athlete.first_name,
        athlete.last_name,
        athlete.date_of_birth,
        athlete.raw_position,
    )


def _roster_semantic_values(athlete: NormalizedAthlete) -> tuple[object, ...]:
    return _athlete_semantic_values(athlete)


def _season_stat_semantic_values(
    row: NormalizedPlayerSeasonStat,
) -> tuple[object, ...]:
    return (
        *_athlete_semantic_values(row.athlete),
        *(value for _, value in sorted(_stat_values(row).items())),
    )


def _all_semantically_identical(
    rows: list[T],
    semantic_values: Callable[[T], object],
) -> bool:
    first = semantic_values(rows[0])
    return all(semantic_values(row) == first for row in rows[1:])


def _canonical_collision_discrepancy(
    *,
    dataset: str,
    code: str,
    severity: Literal["warning", "error"],
    message: str,
    team: NCAATeam,
    players: list[NormalizedAthlete],
    canonical_key: str,
    committed_rows: int,
) -> SyncDiscrepancy:
    identifiers = [
        {
            "provider_player_id": player.provider_id,
            "provider_source_id": player.provider_source_id,
        }
        for player in sorted(players, key=_provider_identity_pair)
    ]
    details = {
        "canonical_target": canonical_key,
        "committed_rows": str(committed_rows),
        "incoming_rows": str(len(players)),
        "provider_identifiers": json.dumps(
            identifiers,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ),
    }
    return SyncDiscrepancy(
        code=code,
        severity=severity,
        dataset=dataset,
        message=message,
        provider_team_id=team.provider_team_id,
        provider_player_id=identifiers[0]["provider_player_id"],
        details=tuple(sorted(details.items())),
    )


def _roster_team_metadata_discrepancy(
    team: NCAATeam,
    provider_source_ids: set[str],
) -> SyncDiscrepancy:
    identifiers = sorted(provider_source_ids)
    return SyncDiscrepancy(
        code="roster_team_metadata_conflict_quarantined",
        severity="error",
        dataset="rosters",
        message=(
            "incoming roster containers disagreed about team source identity; "
            "the team metadata update was quarantined"
        ),
        provider_team_id=team.provider_team_id,
        details=tuple(
            sorted(
                {
                    "committed_rows": "0",
                    "incoming_rows": str(len(identifiers)),
                    "provider_source_ids": json.dumps(
                        identifiers,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                }.items()
            )
        ),
    )
