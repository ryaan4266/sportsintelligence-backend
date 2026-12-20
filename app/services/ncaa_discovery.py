from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from threading import RLock
from time import monotonic

from sqlalchemy.orm import Session

from app.queries import (
    NCAAComparisonStatRow,
    get_ncaa_athlete_identity,
    list_ncaa_comparison_stat_rows,
    list_ncaa_roster_rows,
    list_ncaa_season_descriptors,
)
from app.schemas.ncaa import (
    NCAAAPContextResponse,
    NCAAAPTeamEvidenceResponse,
    NCAAAvailableSeasonResponse,
    NCAAComparisonPer40Response,
    NCAAComparisonPlayerResponse,
    NCAAComparisonPolicyResponse,
    NCAAComparisonPopulationResponse,
    NCAAComparisonShootingResponse,
    NCAAComparisonTotalsResponse,
    NCAAEligibilityResponse,
    NCAAHiddenGemResponse,
    NCAAImpactComponentResponse,
    NCAAMethodologyComponentResponse,
    NCAAMethodologyResponse,
    NCAAPagination,
    NCAAPlayerComparisonResponse,
    NCAAPlayerComparisonSelection,
    NCAAPlayerDetailResponse,
    NCAAPlayerDiscoveryPageResponse,
    NCAAPlayerDiscoveryResponse,
    NCAAPlayerRankingResponse,
    NCAARankingMetadataResponse,
    NCAARankingsResponse,
    NCAASampleConfidenceResponse,
    NCAASeasonStatisticsResponse,
    NCAAShootingLineResponse,
    NCAATeamAffiliationResponse,
)
from app.services.ncaa_impact import (
    AP_VISIBILITY_DISCLAIMER,
    EFFICIENCY_WEIGHT,
    ELIGIBILITY_PROFILES,
    HIDDEN_GEM_CONFERENCE_PERCENTILE,
    HIDDEN_GEM_IMPACT_PERCENTILE,
    METHODOLOGY_VERSION,
    MINUTE_STABILIZATION,
    RATE_COMPONENTS,
    SHOOTING_STABILIZATION,
    APPollInput,
    NCAAImpactScoringService,
    PlayerImpactResult,
    PlayerStatInput,
    SeasonImpactSnapshot,
    map_position_group,
)


SUPPORTED_SEASONS = tuple(sorted(ELIGIBILITY_PROFILES))
CACHE_TTL_SECONDS = 60.0
VALID_POSITION_GROUPS = ("Guard", "Forward", "Center", "Unknown")
COMPONENT_LABELS = {
    "scoring_rate": "Points per 40",
    "scoring_efficiency": "True shooting",
    "playmaking": "Assists per 40",
    "rebounding": "Rebounds per 40",
    "steals": "Steals per 40",
    "blocks": "Blocks per 40",
    "ball_security": "Turnovers per 40",
}
COMPONENT_ORDER = tuple(COMPONENT_LABELS)


class UnsupportedNCAASeason(ValueError):
    pass


class InvalidNCAAFilter(ValueError):
    pass


class NCAAPlayerNotFound(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class _Affiliation:
    team_id: int
    team_name: str
    conference_id: int | None
    conference_name: str | None
    jersey: str | None = None
    roster_position: str | None = None
    height_inches: int | None = None
    weight_pounds: int | None = None


@dataclass(frozen=True, slots=True)
class _SeasonPlayer:
    athlete_id: int
    display_name: str
    result: PlayerImpactResult | None
    affiliations: tuple[_Affiliation, ...]
    raw_positions: tuple[str, ...]
    position_group: str
    position_handling: str
    on_roster: bool
    stat_rows: tuple[PlayerStatInput, ...]


@dataclass(frozen=True, slots=True)
class _SeasonContext:
    snapshot: SeasonImpactSnapshot
    players: tuple[_SeasonPlayer, ...]
    players_by_id: dict[int, _SeasonPlayer]
    ap_rows: tuple[APPollInput, ...]


@dataclass(frozen=True, slots=True)
class _CachedContext:
    created_at: float
    context: _SeasonContext


class NCAAImpactReadService:
    """Frontend-facing, read-only access to cached Impact Score snapshots."""

    _cache: dict[tuple[int, int], _CachedContext] = {}
    _cache_lock = RLock()

    def __init__(self, session: Session) -> None:
        self.session = session

    @classmethod
    def clear_cache(cls) -> None:
        with cls._cache_lock:
            cls._cache.clear()

    def rankings(
        self,
        *,
        season: int,
        limit: int,
        offset: int,
        eligible_only: bool = True,
        hidden_gems_only: bool = False,
        conference: str | None = None,
        position: str | None = None,
    ) -> NCAARankingsResponse:
        context = self._context(season)
        conference_filter = self._conference_filter(context, conference)
        position_filter = self._position_filter(position)
        candidates = [
            player
            for player in context.players
            if player.result is not None
            and (not eligible_only or player.result.eligible)
            and (
                not hidden_gems_only
                or (
                    player.result.hidden_gem is not None
                    and player.result.hidden_gem.qualifies
                )
            )
            and self._matches_filters(
                player,
                conference=conference_filter,
                position=position_filter,
            )
        ]
        return NCAARankingsResponse(
            metadata=self._ranking_metadata(context.snapshot),
            items=[
                self._ranking_item(player)
                for player in candidates[offset : offset + limit]
            ],
            pagination=self._pagination(len(candidates), limit, offset),
        )

    def discover_players(
        self,
        *,
        season: int,
        limit: int,
        offset: int,
        search: str | None = None,
        eligible_only: bool = False,
        hidden_gems_only: bool = False,
        conference: str | None = None,
        position: str | None = None,
    ) -> NCAAPlayerDiscoveryPageResponse:
        context = self._context(season)
        conference_filter = self._conference_filter(context, conference)
        position_filter = self._position_filter(position)
        normalized_search = (search or "").strip().casefold()
        candidates = [
            player
            for player in context.players
            if (not normalized_search or normalized_search in player.display_name.casefold())
            and (
                not eligible_only
                or (player.result is not None and player.result.eligible)
            )
            and (
                not hidden_gems_only
                or (
                    player.result is not None
                    and player.result.hidden_gem is not None
                    and player.result.hidden_gem.qualifies
                )
            )
            and self._matches_filters(
                player,
                conference=conference_filter,
                position=position_filter,
            )
        ]
        candidates.sort(key=lambda item: (item.display_name.casefold(), item.athlete_id))
        snapshot = context.snapshot
        return NCAAPlayerDiscoveryPageResponse(
            methodology_version=METHODOLOGY_VERSION,
            season=season,
            season_status=self._season_status(season),
            data_cutoff=snapshot.metadata.data_cutoff,
            items=[
                self._discovery_item(player, season)
                for player in candidates[offset : offset + limit]
            ],
            pagination=self._pagination(len(candidates), limit, offset),
        )

    def player_detail(self, *, season: int, athlete_id: int) -> NCAAPlayerDetailResponse:
        context = self._context(season)
        player = context.players_by_id.get(athlete_id)
        if player is None:
            identity = get_ncaa_athlete_identity(self.session, athlete_id)
            if identity is None:
                raise NCAAPlayerNotFound(f"NCAA athlete {athlete_id} not found")
            raise NCAAPlayerNotFound(
                f"NCAA athlete {athlete_id} has no Division I data for season {season}"
            )
        identity = get_ncaa_athlete_identity(self.session, athlete_id)
        result = player.result
        snapshot = context.snapshot
        return NCAAPlayerDetailResponse(
            athlete_id=athlete_id,
            display_name=player.display_name,
            first_name=identity.first_name if identity else None,
            last_name=identity.last_name if identity else None,
            season=season,
            season_status=self._season_status(season),
            affiliations=self._affiliation_responses(player.affiliations),
            raw_positions=list(player.raw_positions),
            position_group=player.position_group,
            position_handling=player.position_handling,
            on_roster=player.on_roster,
            has_statistics=bool(player.stat_rows),
            statistics=self._statistics(player),
            eligible=result.eligible if result else False,
            eligibility_reasons=(
                list(result.eligibility_reasons)
                if result
                else ["no_season_statistics"]
            ),
            rank=result.rank if result else None,
            impact_score=self._number(result.impact_score) if result else None,
            impact_percentile=(
                self._number(result.impact_percentile) if result else None
            ),
            confidence=self._confidence(result),
            components=self._components(result),
            hidden_gem=self._hidden_gem(result),
            ap_context=self._ap_context(player, context.ap_rows),
            methodology_version=METHODOLOGY_VERSION,
            snapshot_id=snapshot.metadata.snapshot_id,
            data_cutoff=snapshot.metadata.data_cutoff,
        )

    def player_comparisons(
        self,
        selections: list[NCAAPlayerComparisonSelection],
    ) -> NCAAPlayerComparisonResponse:
        seasons = sorted({selection.season for selection in selections})
        contexts = {season: self._context(season) for season in seasons}
        selected_players: dict[tuple[int, int], _SeasonPlayer] = {}

        for selection in selections:
            player = contexts[selection.season].players_by_id.get(selection.athlete_id)
            if player is None:
                raise NCAAPlayerNotFound(
                    f"NCAA athlete {selection.athlete_id} has no Division I data "
                    f"for season {selection.season}"
                )
            selected_players[(selection.athlete_id, selection.season)] = player

        comparison_rows: dict[tuple[int, int], list[NCAAComparisonStatRow]] = {}
        for season in seasons:
            athlete_ids = [
                selection.athlete_id
                for selection in selections
                if selection.season == season
            ]
            for row in list_ncaa_comparison_stat_rows(
                self.session,
                season,
                athlete_ids,
            ):
                comparison_rows.setdefault((row.athlete_id, season), []).append(row)

        players = [
            self._comparison_player(
                selected_players[(selection.athlete_id, selection.season)],
                selection.season,
                contexts[selection.season],
                tuple(
                    comparison_rows.get(
                        (selection.athlete_id, selection.season),
                        [],
                    )
                ),
            )
            for selection in selections
        ]
        same_season = len(seasons) == 1
        warnings: list[str] = []
        if not same_season:
            warnings.append(
                "Impact Scores, ranks, and percentiles are season-relative and "
                "must not be compared directly across seasons."
            )
        if any(player.provisional for player in players):
            warnings.append(
                "Provisional-season statistics and rankings can change as the "
                "season sample grows."
            )
        if len({player.position_group for player in players}) > 1:
            warnings.append(
                "Position percentiles use different peer populations for players "
                "in different position groups."
            )
        if any(not player.has_statistics for player in players):
            warnings.append(
                "Roster-only athletes have no statistical or scoring comparison."
            )

        return NCAAPlayerComparisonResponse(
            methodology_version=METHODOLOGY_VERSION,
            same_season=same_season,
            policy=NCAAComparisonPolicyResponse(
                impact_score_comparison="same_season_only",
                universal_winner="not_calculated",
                null_handling="preserved",
            ),
            populations=[
                self._comparison_population(contexts[season].snapshot)
                for season in seasons
            ],
            warnings=warnings,
            players=players,
        )

    def methodology(self) -> NCAAMethodologyResponse:
        descriptors = {
            item.season: item
            for item in list_ncaa_season_descriptors(self.session)
            if item.season in SUPPORTED_SEASONS and item.stat_count > 0
        }
        components = [
            NCAAMethodologyComponentResponse(
                key=key,
                label=COMPONENT_LABELS[key],
                weight=float(
                    EFFICIENCY_WEIGHT
                    if key == "scoring_efficiency"
                    else RATE_COMPONENTS[key][1]
                ),
                direction=(
                    "higher"
                    if key == "scoring_efficiency"
                    else RATE_COMPONENTS[key][2]
                ),
            )
            for key in COMPONENT_ORDER
        ]
        return NCAAMethodologyResponse(
            methodology_version=METHODOLOGY_VERSION,
            components=components,
            minute_stabilization=float(MINUTE_STABILIZATION),
            shooting_possession_stabilization=float(SHOOTING_STABILIZATION),
            global_percentile_weight=0.75,
            position_percentile_weight=0.25,
            percentile_population=(
                "Eligible athlete-season aggregates in the same season; component "
                "percentiles exclude ineligible and unavailable-component records."
            ),
            tie_breaking=(
                "Impact Score descending, minutes descending, games descending, "
                "Athena athlete ID ascending."
            ),
            eligibility=[
                NCAAEligibilityResponse(
                    season=season,
                    minimum_games=profile.minimum_games,
                    minimum_minutes=float(profile.minimum_minutes),
                    status=self._season_status(season),
                )
                for season, profile in sorted(ELIGIBILITY_PROFILES.items())
            ],
            available_seasons=[
                NCAAAvailableSeasonResponse(
                    season=season,
                    label=descriptor.label,
                    is_current=descriptor.is_current,
                    status=self._season_status(season),
                    data_cutoff=descriptor.data_cutoff,
                )
                for season, descriptor in sorted(descriptors.items())
            ],
            hidden_gem_impact_percentile=float(HIDDEN_GEM_IMPACT_PERCENTILE),
            hidden_gem_conference_percentile=float(
                HIDDEN_GEM_CONFERENCE_PERCENTILE
            ),
            ap_visibility_disclaimer=AP_VISIBILITY_DISCLAIMER,
        )

    def _context(self, season: int) -> _SeasonContext:
        self._validate_season(season)
        bind = self.session.get_bind()
        cache_key = (id(bind), season)
        now = monotonic()
        with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached is not None and now - cached.created_at < CACHE_TTL_SECONDS:
                return cached.context
            context = self._load_context(season)
            self._cache[cache_key] = _CachedContext(now, context)
            return context

    def _load_context(self, season: int) -> _SeasonContext:
        impact_data = NCAAImpactScoringService(self.session).load_season_data(season)
        roster_rows = list_ncaa_roster_rows(self.session, season)
        results = {item.athlete_id: item for item in impact_data.snapshot.players}
        stat_rows: dict[int, list[PlayerStatInput]] = {}
        affiliations: dict[int, dict[int, _Affiliation]] = {}
        display_names: dict[int, str] = {}
        roster_ids: set[int] = set()
        roster_positions: dict[int, set[str]] = {}

        for row in impact_data.stat_rows:
            display_names[row.athlete_id] = row.display_name
            stat_rows.setdefault(row.athlete_id, []).append(row)
            affiliations.setdefault(row.athlete_id, {})[row.team_id] = _Affiliation(
                team_id=row.team_id,
                team_name=row.team_name,
                conference_id=row.conference_id,
                conference_name=row.conference_name,
            )
        for row in roster_rows:
            roster_ids.add(row.athlete_id)
            display_names[row.athlete_id] = row.display_name
            if row.raw_position and row.raw_position.strip():
                roster_positions.setdefault(row.athlete_id, set()).add(
                    row.raw_position.strip()
                )
            existing = affiliations.setdefault(row.athlete_id, {}).get(row.team_id)
            affiliations[row.athlete_id][row.team_id] = _Affiliation(
                team_id=row.team_id,
                team_name=row.team_name,
                conference_id=row.conference_id,
                conference_name=row.conference_name,
                jersey=row.jersey,
                roster_position=row.raw_position,
                height_inches=row.height_inches,
                weight_pounds=row.weight_pounds,
            ) if existing is None else replace(
                existing,
                jersey=row.jersey,
                roster_position=row.raw_position,
                height_inches=row.height_inches,
                weight_pounds=row.weight_pounds,
            )

        players: list[_SeasonPlayer] = []
        for athlete_id in sorted(set(display_names) | set(results)):
            result = results.get(athlete_id)
            raw_positions = (
                result.raw_positions
                if result is not None
                else tuple(sorted(roster_positions.get(athlete_id, set())))
            )
            if result is not None:
                position_group = result.position_group
                position_handling = result.position_handling
            else:
                position_group, position_handling = map_position_group(raw_positions)
            player = _SeasonPlayer(
                athlete_id=athlete_id,
                display_name=(
                    result.display_name
                    if result is not None
                    else display_names[athlete_id]
                ),
                result=result,
                affiliations=tuple(
                    sorted(
                        affiliations.get(athlete_id, {}).values(),
                        key=lambda item: (item.team_name.casefold(), item.team_id),
                    )
                ),
                raw_positions=raw_positions,
                position_group=position_group,
                position_handling=position_handling,
                on_roster=athlete_id in roster_ids,
                stat_rows=tuple(stat_rows.get(athlete_id, [])),
            )
            players.append(player)

        rank_key = lambda item: (
            item.result.rank if item.result and item.result.rank is not None else 10**9,
            item.athlete_id,
        )
        players.sort(key=rank_key)
        players_by_id = {player.athlete_id: player for player in players}
        return _SeasonContext(
            snapshot=impact_data.snapshot,
            players=tuple(players),
            players_by_id=players_by_id,
            ap_rows=impact_data.ap_rows,
        )

    @staticmethod
    def _validate_season(season: int) -> None:
        if season not in SUPPORTED_SEASONS:
            supported = ", ".join(str(item) for item in SUPPORTED_SEASONS)
            raise UnsupportedNCAASeason(
                f"Unsupported NCAA season {season}. Available seasons: {supported}"
            )

    @staticmethod
    def _season_status(season: int) -> str:
        return "provisional" if ELIGIBILITY_PROFILES[season].provisional else "completed"

    @staticmethod
    def _position_filter(position: str | None) -> str | None:
        normalized = (position or "").strip().casefold()
        if not normalized:
            return None
        lookup = {value.casefold(): value for value in VALID_POSITION_GROUPS}
        if normalized not in lookup:
            raise InvalidNCAAFilter(
                "Unsupported position. Use Guard, Forward, Center, or Unknown."
            )
        return lookup[normalized]

    @staticmethod
    def _conference_filter(
        context: _SeasonContext,
        conference: str | None,
    ) -> str | None:
        normalized = (conference or "").strip().casefold()
        if not normalized:
            return None
        available = {
            affiliation.conference_name.casefold(): affiliation.conference_name
            for player in context.players
            for affiliation in player.affiliations
            if affiliation.conference_name
        }
        if normalized not in available:
            raise InvalidNCAAFilter(f"Unknown conference for this season: {conference}")
        return normalized

    @staticmethod
    def _matches_filters(
        player: _SeasonPlayer,
        *,
        conference: str | None,
        position: str | None,
    ) -> bool:
        conference_matches = conference is None or any(
            affiliation.conference_name
            and affiliation.conference_name.casefold() == conference
            for affiliation in player.affiliations
        )
        position_matches = position is None or player.position_group == position
        return conference_matches and position_matches

    def _ranking_item(self, player: _SeasonPlayer) -> NCAAPlayerRankingResponse:
        result = player.result
        assert result is not None
        return NCAAPlayerRankingResponse(
            athlete_id=player.athlete_id,
            display_name=player.display_name,
            season=result.season,
            season_status=self._season_status(result.season),
            rank=result.rank,
            impact_score=self._number(result.impact_score),
            impact_percentile=self._number(result.impact_percentile),
            eligible=result.eligible,
            eligibility_reasons=list(result.eligibility_reasons),
            position_group=player.position_group,
            raw_positions=list(player.raw_positions),
            games=result.games,
            minutes=self._number(result.minutes),
            affiliations=self._affiliation_responses(player.affiliations),
            confidence=self._confidence(result),
            hidden_gem=self._hidden_gem(result),
        )

    def _discovery_item(
        self,
        player: _SeasonPlayer,
        season: int,
    ) -> NCAAPlayerDiscoveryResponse:
        ranking = self._ranking_item(player) if player.result else None
        if ranking is not None:
            return NCAAPlayerDiscoveryResponse(
                **ranking.model_dump(),
                has_statistics=True,
                on_roster=player.on_roster,
            )
        return NCAAPlayerDiscoveryResponse(
            athlete_id=player.athlete_id,
            display_name=player.display_name,
            season=season,
            season_status=self._season_status(season),
            rank=None,
            impact_score=None,
            impact_percentile=None,
            eligible=False,
            eligibility_reasons=["no_season_statistics"],
            position_group=player.position_group,
            raw_positions=list(player.raw_positions),
            games=None,
            minutes=None,
            affiliations=self._affiliation_responses(player.affiliations),
            confidence=None,
            hidden_gem=None,
            has_statistics=False,
            on_roster=True,
        )

    def _comparison_player(
        self,
        player: _SeasonPlayer,
        season: int,
        context: _SeasonContext,
        rows: tuple[NCAAComparisonStatRow, ...],
    ) -> NCAAComparisonPlayerResponse:
        result = player.result
        snapshot = context.snapshot
        return NCAAComparisonPlayerResponse(
            athlete_id=player.athlete_id,
            display_name=player.display_name,
            season=season,
            season_status=self._season_status(season),
            affiliations=self._affiliation_responses(player.affiliations),
            raw_positions=list(player.raw_positions),
            position_group=player.position_group,
            position_handling=player.position_handling,
            on_roster=player.on_roster,
            has_statistics=bool(rows),
            statistics=self._comparison_totals(rows),
            per_40=self._comparison_per_40(rows),
            shooting=self._comparison_shooting(rows, result),
            eligible=result.eligible if result else False,
            eligibility_reasons=(
                list(result.eligibility_reasons)
                if result
                else ["no_season_statistics"]
            ),
            provisional=(
                result.provisional
                if result
                else self._season_status(season) == "provisional"
            ),
            rank=result.rank if result else None,
            impact_score=self._number(result.impact_score) if result else None,
            impact_percentile=(
                self._number(result.impact_percentile) if result else None
            ),
            confidence=self._confidence(result),
            components=self._components(result),
            hidden_gem=self._hidden_gem(result),
            methodology_version=METHODOLOGY_VERSION,
            snapshot_id=snapshot.metadata.snapshot_id,
            data_cutoff=snapshot.metadata.data_cutoff,
        )

    def _comparison_population(
        self,
        snapshot: SeasonImpactSnapshot,
    ) -> NCAAComparisonPopulationResponse:
        metadata = snapshot.metadata
        return NCAAComparisonPopulationResponse(
            season=metadata.season,
            season_status=self._season_status(metadata.season),
            snapshot_id=metadata.snapshot_id,
            data_cutoff=metadata.data_cutoff,
            eligible_population=metadata.eligible_athletes,
            ineligible_population=metadata.ineligible_athletes,
            percentile_population=metadata.percentile_population,
        )

    def _comparison_totals(
        self,
        rows: tuple[NCAAComparisonStatRow, ...],
    ) -> NCAAComparisonTotalsResponse | None:
        if not rows:
            return None
        return NCAAComparisonTotalsResponse(
            games=self._strict_comparison_sum(rows, "games", integer=True),
            starts=self._strict_comparison_sum(rows, "starts", integer=True),
            minutes=self._number(self._strict_comparison_sum(rows, "minutes")),
            points=self._strict_comparison_sum(rows, "points", integer=True),
            rebounds=self._strict_comparison_sum(rows, "rebounds", integer=True),
            offensive_rebounds=self._strict_comparison_sum(
                rows, "offensive_rebounds", integer=True
            ),
            defensive_rebounds=self._strict_comparison_sum(
                rows, "defensive_rebounds", integer=True
            ),
            assists=self._strict_comparison_sum(rows, "assists", integer=True),
            steals=self._strict_comparison_sum(rows, "steals", integer=True),
            blocks=self._strict_comparison_sum(rows, "blocks", integer=True),
            turnovers=self._strict_comparison_sum(rows, "turnovers", integer=True),
            fouls=self._strict_comparison_sum(rows, "fouls", integer=True),
        )

    def _comparison_per_40(
        self,
        rows: tuple[NCAAComparisonStatRow, ...],
    ) -> NCAAComparisonPer40Response | None:
        if not rows:
            return None
        minutes = self._strict_comparison_sum(rows, "minutes")
        fields = (
            "points",
            "rebounds",
            "offensive_rebounds",
            "defensive_rebounds",
            "assists",
            "steals",
            "blocks",
            "turnovers",
            "fouls",
        )
        values: dict[str, float | None] = {}
        for field_name in fields:
            total = self._strict_comparison_sum(rows, field_name)
            rate = (
                Decimal("40") * total / minutes
                if total is not None and minutes is not None and minutes > 0
                else None
            )
            values[field_name] = self._number(rate)
        return NCAAComparisonPer40Response(**values)

    def _comparison_shooting(
        self,
        rows: tuple[NCAAComparisonStatRow, ...],
        result: PlayerImpactResult | None,
    ) -> NCAAComparisonShootingResponse | None:
        if not rows:
            return None
        efficiency = result.components.get("scoring_efficiency") if result else None
        return NCAAComparisonShootingResponse(
            field_goals=self._shooting_line(
                rows, "field_goals_made", "field_goals_attempted"
            ),
            two_point=self._shooting_line(
                rows, "two_point_made", "two_point_attempted"
            ),
            three_point=self._shooting_line(
                rows, "three_point_made", "three_point_attempted"
            ),
            free_throws=self._shooting_line(
                rows, "free_throws_made", "free_throws_attempted"
            ),
            observed_true_shooting=(
                self._number(efficiency.observed) if efficiency else None
            ),
            stabilized_true_shooting=(
                self._number(efficiency.stabilized) if efficiency else None
            ),
        )

    def _shooting_line(
        self,
        rows: tuple[NCAAComparisonStatRow, ...],
        made_field: str,
        attempted_field: str,
    ) -> NCAAShootingLineResponse:
        made = self._strict_comparison_sum(rows, made_field, integer=True)
        attempted = self._strict_comparison_sum(rows, attempted_field, integer=True)
        percentage = (
            Decimal(made) / Decimal(attempted)
            if made is not None and attempted is not None and attempted > 0
            else None
        )
        return NCAAShootingLineResponse(
            made=made,
            attempted=attempted,
            percentage=self._number(percentage),
        )

    @staticmethod
    def _strict_comparison_sum(
        rows: tuple[NCAAComparisonStatRow, ...],
        field_name: str,
        *,
        integer: bool = False,
    ):
        values = [getattr(row, field_name) for row in rows]
        if any(value is None for value in values):
            return None
        total = sum((Decimal(str(value)) for value in values), Decimal("0"))
        return int(total) if integer else total

    @staticmethod
    def _pagination(total: int, limit: int, offset: int) -> NCAAPagination:
        return NCAAPagination(
            total=total,
            limit=limit,
            offset=offset,
            has_more=offset + limit < total,
        )

    def _ranking_metadata(
        self,
        snapshot: SeasonImpactSnapshot,
    ) -> NCAARankingMetadataResponse:
        metadata = snapshot.metadata
        return NCAARankingMetadataResponse(
            methodology_version=metadata.methodology_version,
            snapshot_id=metadata.snapshot_id,
            season=metadata.season,
            season_status=self._season_status(metadata.season),
            data_cutoff=metadata.data_cutoff,
            eligible_population=metadata.eligible_athletes,
            ineligible_population=metadata.ineligible_athletes,
            percentile_population=metadata.percentile_population,
            tie_breaking=metadata.tie_breaking,
        )

    def _statistics(
        self,
        player: _SeasonPlayer,
    ) -> NCAASeasonStatisticsResponse | None:
        if not player.stat_rows:
            return None
        result = player.result
        return NCAASeasonStatisticsResponse(
            games=self._strict_sum(player.stat_rows, "games", integer=True),
            minutes=self._number(self._strict_sum(player.stat_rows, "minutes")),
            points=self._strict_sum(player.stat_rows, "points", integer=True),
            rebounds=self._strict_sum(player.stat_rows, "rebounds", integer=True),
            assists=self._strict_sum(player.stat_rows, "assists", integer=True),
            steals=self._strict_sum(player.stat_rows, "steals", integer=True),
            blocks=self._strict_sum(player.stat_rows, "blocks", integer=True),
            turnovers=self._strict_sum(player.stat_rows, "turnovers", integer=True),
            field_goals_attempted=self._strict_sum(
                player.stat_rows, "field_goals_attempted", integer=True
            ),
            free_throws_attempted=self._strict_sum(
                player.stat_rows, "free_throws_attempted", integer=True
            ),
            observed_true_shooting=(
                self._number(result.components["scoring_efficiency"].observed)
                if result
                else None
            ),
        )

    @staticmethod
    def _strict_sum(
        rows: tuple[PlayerStatInput, ...],
        field_name: str,
        *,
        integer: bool = False,
    ):
        values = [getattr(row, field_name) for row in rows]
        if any(value is None for value in values):
            return None
        total = sum((Decimal(str(value)) for value in values), Decimal("0"))
        return int(total) if integer else total

    def _components(
        self,
        result: PlayerImpactResult | None,
    ) -> list[NCAAImpactComponentResponse]:
        if result is None:
            return []
        return [
            NCAAImpactComponentResponse(
                key=key,
                label=COMPONENT_LABELS[key],
                observed=self._number(result.components[key].observed),
                baseline=self._number(result.components[key].baseline),
                stabilized=self._number(result.components[key].stabilized),
                reliability=self._number(result.components[key].reliability),
                global_percentile=self._number(
                    result.components[key].global_percentile
                ),
                position_percentile=self._number(
                    result.components[key].position_percentile
                ),
                effective_percentile=self._number(
                    result.components[key].effective_percentile
                ),
                weight=self._number(result.components[key].weight),
                contribution=self._number(result.components[key].contribution),
                direction=result.components[key].direction,
            )
            for key in COMPONENT_ORDER
        ]

    def _confidence(
        self,
        result: PlayerImpactResult | None,
    ) -> NCAASampleConfidenceResponse | None:
        if result is None:
            return None
        overall = min(result.minute_reliability, result.shooting_reliability)
        if overall >= Decimal("0.75"):
            level = "high"
        elif overall >= Decimal("0.50"):
            level = "moderate"
        else:
            level = "limited"
        return NCAASampleConfidenceResponse(
            level=level,
            overall_reliability=self._number(overall),
            minute_reliability=self._number(result.minute_reliability),
            shooting_reliability=self._number(result.shooting_reliability),
            provisional=result.provisional,
        )

    def _hidden_gem(
        self,
        result: PlayerImpactResult | None,
    ) -> NCAAHiddenGemResponse | None:
        if result is None or result.hidden_gem is None:
            return None
        assessment = result.hidden_gem
        return NCAAHiddenGemResponse(
            qualifies=assessment.qualifies,
            provisional=assessment.provisional,
            impact_percentile=self._number(assessment.impact_percentile),
            minimum_conference_percentile=self._number(
                assessment.minimum_conference_percentile
            ),
            ap_program_status=assessment.ap_program_status,
            reasons=list(assessment.reasons),
            disclaimer=assessment.disclaimer,
        )

    def _ap_context(
        self,
        player: _SeasonPlayer,
        ap_rows: tuple[APPollInput, ...],
    ) -> NCAAAPContextResponse:
        evidence: list[NCAAAPTeamEvidenceResponse] = []
        any_entry = False
        top_25 = False
        for affiliation in player.affiliations:
            rows = [row for row in ap_rows if row.team_id == affiliation.team_id]
            rankings = [row.ranking for row in rows if row.ranking is not None]
            if rows:
                any_entry = True
            if any(rank <= 25 for rank in rankings):
                top_25 = True
            evidence.append(
                NCAAAPTeamEvidenceResponse(
                    team_id=affiliation.team_id,
                    team_name=affiliation.team_name,
                    entries=len(rows),
                    best_rank=min(rankings) if rankings else None,
                    null_rank_entries=sum(row.ranking is None for row in rows),
                )
            )
        status = (
            "top_25_program"
            if top_25
            else "ap_entry_without_top_25"
            if any_entry
            else "no_ap_entry"
        )
        return NCAAAPContextResponse(
            program_status=status,
            appeared_in_top_25=top_25,
            teams=evidence,
            disclaimer=AP_VISIBILITY_DISCLAIMER,
        )

    @staticmethod
    def _affiliation_responses(
        affiliations: tuple[_Affiliation, ...],
    ) -> list[NCAATeamAffiliationResponse]:
        return [
            NCAATeamAffiliationResponse(
                team_id=item.team_id,
                team_name=item.team_name,
                conference=item.conference_name,
                jersey=item.jersey,
                roster_position=item.roster_position,
                height_inches=item.height_inches,
                weight_pounds=item.weight_pounds,
            )
            for item in affiliations
        ]

    @staticmethod
    def _number(value: Decimal | int | None) -> float | None:
        return None if value is None else round(float(value), 8)
