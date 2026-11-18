from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from app.models import Game, Player, PlayerGameStat, Team
from app.providers.nba.base import NBAProvider
from app.providers.nba.current_teams import CURRENT_NBA_TEAM_ABBREVIATIONS
from app.providers.nba.types import (
    ProviderGame,
    ProviderPlayer,
    ProviderPlayerGameStat,
    ProviderTeam,
)
from app.queries.nba_sync import (
    games_by_external_id,
    players_by_external_id,
    stats_by_player_game,
    teams_by_abbreviation,
    teams_by_external_id,
)


MAX_SYNC_RANGE_DAYS = 31


class NBASyncError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SyncResult:
    created: int = 0
    updated: int = 0
    skipped: int = 0


class NBASyncService:
    def __init__(self, provider: NBAProvider) -> None:
        self.provider = provider

    def sync_teams(self, db: Session) -> SyncResult:
        provider_teams = self.provider.get_teams()
        incoming = _current_nba_teams(provider_teams)
        _ensure_unique_ids(incoming)
        _ensure_unique_team_abbreviations(incoming)
        try:
            existing_by_external_id = teams_by_external_id(db, self.provider.name)
            existing_by_abbreviation = teams_by_abbreviation(
                db,
                {item.abbreviation for item in incoming},
            )
            created = updated = 0
            skipped = len(provider_teams) - len(incoming)
            for item in incoming:
                team = existing_by_external_id.get(item.external_id)
                abbreviation_match = existing_by_abbreviation.get(item.abbreviation)

                if team is not None:
                    if abbreviation_match is not None and abbreviation_match.id != team.id:
                        raise _team_abbreviation_collision(item, abbreviation_match)
                    previous_abbreviation = team.abbreviation
                    if _update_team(team, item):
                        updated += 1
                    else:
                        skipped += 1
                    if previous_abbreviation != item.abbreviation:
                        if existing_by_abbreviation.get(previous_abbreviation) is team:
                            del existing_by_abbreviation[previous_abbreviation]
                        existing_by_abbreviation[item.abbreviation] = team
                    continue

                if abbreviation_match is None:
                    team = Team(
                        provider=self.provider.name,
                        external_id=item.external_id,
                        name=item.name,
                        city=item.city,
                        abbreviation=item.abbreviation,
                        conference=item.conference,
                        division=item.division,
                    )
                    db.add(team)
                    existing_by_external_id[item.external_id] = team
                    existing_by_abbreviation[item.abbreviation] = team
                    created += 1
                    continue

                if (
                    abbreviation_match.provider is not None
                    or abbreviation_match.external_id is not None
                ):
                    raise _team_abbreviation_collision(item, abbreviation_match)

                abbreviation_match.provider = self.provider.name
                abbreviation_match.external_id = item.external_id
                _update_team(abbreviation_match, item)
                existing_by_external_id[item.external_id] = abbreviation_match
                updated += 1
            db.commit()
            return SyncResult(created, updated, skipped)
        except Exception:
            db.rollback()
            raise

    def sync_players(self, db: Session) -> SyncResult:
        catalog = self.provider.get_players()
        return self._sync_players(
            db,
            catalog.players,
            authoritative_activity=False,
        )

    def sync_active_players(self, db: Session) -> SyncResult:
        snapshot = self.provider.get_active_players()
        if not snapshot.verified_complete:
            raise NBASyncError(
                "refusing to update rosters from an unverified player snapshot"
            )
        incoming = snapshot.players
        _ensure_unique_ids(incoming)
        if not incoming:
            raise NBASyncError(
                "refusing to deactivate rosters from an empty player response"
            )
        return self._sync_players(
            db,
            incoming,
            authoritative_activity=True,
        )

    def _sync_players(
        self,
        db: Session,
        incoming: Sequence[ProviderPlayer],
        *,
        authoritative_activity: bool,
    ) -> SyncResult:
        _ensure_unique_ids(incoming)
        try:
            teams = teams_by_external_id(db, self.provider.name)
            existing = players_by_external_id(db, self.provider.name)
            seen_ids: set[str] = set()
            created = updated = skipped = 0

            for item in incoming:
                seen_ids.add(item.external_id)
                first_name = _normalize_provider_name(item.first_name)
                last_name = _normalize_provider_name(item.last_name)
                if (
                    isinstance(first_name, str)
                    and isinstance(last_name, str)
                    and not first_name
                    and not last_name
                ):
                    # Keep the external ID in authoritative-snapshot bookkeeping,
                    # but never create or degrade an identity with no usable name.
                    skipped += 1
                    continue
                if item.team_external_id is not None and item.team_external_id not in teams:
                    skipped += 1
                    continue
                team_id = (
                    teams[item.team_external_id].id
                    if item.team_external_id is not None
                    else None
                )
                player = existing.get(item.external_id)
                if player is None:
                    activity_status = (
                        "verified_active" if item.is_active else "verified_inactive"
                    ) if authoritative_activity else "unverified"
                    db.add(
                        Player(
                            provider=self.provider.name,
                            external_id=item.external_id,
                            team_id=team_id,
                            first_name=first_name,
                            last_name=last_name,
                            position=item.position,
                            jersey_number=item.jersey_number,
                            is_active=(item.is_active if authoritative_activity else False),
                            activity_status=activity_status,
                        )
                    )
                    created += 1
                elif _update_player(
                    player,
                    item,
                    team_id,
                    update_activity=authoritative_activity,
                ):
                    updated += 1
                else:
                    skipped += 1

            if authoritative_activity:
                for external_id, player in existing.items():
                    if external_id not in seen_ids:
                        if _assign_changes(
                            player,
                            is_active=False,
                            activity_status="verified_inactive",
                        ):
                            updated += 1

                verified_at = datetime.now(timezone.utc)
                for team in teams.values():
                    team.roster_verified_at = verified_at

            db.commit()
            return SyncResult(created, updated, skipped)
        except Exception:
            db.rollback()
            raise

    def sync_games(self, db: Session, start_date: date, end_date: date) -> SyncResult:
        validate_date_range(start_date, end_date)
        incoming = self.provider.get_games(start_date, end_date)
        _ensure_unique_ids(incoming)
        try:
            teams = teams_by_external_id(db, self.provider.name)
            existing = games_by_external_id(
                db,
                self.provider.name,
                {item.external_id for item in incoming},
            )
            created = updated = skipped = 0
            for item in incoming:
                home_team = teams.get(item.home_team_external_id)
                away_team = teams.get(item.away_team_external_id)
                if home_team is None or away_team is None:
                    skipped += 1
                    continue
                game = existing.get(item.external_id)
                if game is None:
                    db.add(
                        Game(
                            provider=self.provider.name,
                            external_id=item.external_id,
                            home_team_id=home_team.id,
                            away_team_id=away_team.id,
                            home_score=item.home_score,
                            away_score=item.away_score,
                            game_date=item.game_date,
                            status=item.status,
                            period=item.period,
                            clock=item.clock,
                            is_postponed=item.is_postponed,
                            provider_updated_at=item.fetched_at,
                        )
                    )
                    created += 1
                elif _update_game(game, item, home_team.id, away_team.id):
                    updated += 1
                else:
                    skipped += 1
            db.commit()
            return SyncResult(created, updated, skipped)
        except Exception:
            db.rollback()
            raise

    def sync_game_stats(
        self,
        db: Session,
        start_date: date,
        end_date: date,
    ) -> SyncResult:
        validate_date_range(start_date, end_date)
        incoming = self.provider.get_player_game_stats(start_date, end_date)
        _ensure_unique_stat_keys(incoming)
        try:
            players = players_by_external_id(
                db,
                self.provider.name,
                {item.player_external_id for item in incoming},
            )
            games = games_by_external_id(
                db,
                self.provider.name,
                {item.game_external_id for item in incoming},
            )
            teams = teams_by_external_id(db, self.provider.name)
            existing = stats_by_player_game(
                db,
                {player.id for player in players.values()},
                {game.id for game in games.values()},
            )
            created = updated = skipped = 0
            for item in incoming:
                player = players.get(item.player_external_id)
                game = games.get(item.game_external_id)
                team = teams.get(item.team_external_id)
                if player is None or game is None or team is None:
                    skipped += 1
                    continue
                if team.id not in {game.home_team_id, game.away_team_id}:
                    skipped += 1
                    continue
                key = (player.id, game.id)
                stat = existing.get(key)
                if stat is None:
                    stat = PlayerGameStat(
                        player_id=player.id,
                        game_id=game.id,
                        team_id=team.id,
                        points=item.points,
                        rebounds=item.rebounds,
                        assists=item.assists,
                        steals=item.steals,
                        blocks=item.blocks,
                        turnovers=item.turnovers,
                        minutes=item.minutes,
                    )
                    db.add(stat)
                    existing[key] = stat
                    created += 1
                elif _update_stat(stat, item, team.id):
                    updated += 1
                else:
                    skipped += 1
            db.commit()
            return SyncResult(created, updated, skipped)
        except Exception:
            db.rollback()
            raise


def _update_team(team: Team, item: ProviderTeam) -> bool:
    return _assign_changes(
        team,
        name=item.name,
        city=item.city,
        abbreviation=item.abbreviation,
        conference=item.conference,
        division=item.division,
    )


def _current_nba_teams(items: Sequence[ProviderTeam]) -> list[ProviderTeam]:
    current_teams: list[ProviderTeam] = []
    for item in items:
        abbreviation = item.abbreviation.strip().upper()
        if abbreviation in CURRENT_NBA_TEAM_ABBREVIATIONS:
            current_teams.append(replace(item, abbreviation=abbreviation))
    return current_teams


def _ensure_unique_team_abbreviations(items: Sequence[ProviderTeam]) -> None:
    abbreviations = [item.abbreviation for item in items]
    if len(abbreviations) != len(set(abbreviations)):
        raise NBASyncError("NBA provider returned duplicate current-team abbreviations")


def _team_abbreviation_collision(
    incoming: ProviderTeam,
    existing: Team,
) -> NBASyncError:
    owner = existing.provider or "an incomplete provider identity"
    return NBASyncError(
        f"cannot synchronize {incoming.abbreviation}: abbreviation is already owned "
        f"by {owner}"
    )


def _update_player(
    player: Player,
    item: ProviderPlayer,
    team_id: int | None,
    *,
    update_activity: bool,
) -> bool:
    values: dict[str, object] = {
        "team_id": team_id,
        # Partial provider records may legitimately contain one name. Preserve
        # each existing usable component instead of replacing it with whitespace.
        "first_name": _provider_name_update(item.first_name, player.first_name),
        "last_name": _provider_name_update(item.last_name, player.last_name),
        "position": item.position,
        "jersey_number": item.jersey_number,
    }
    if update_activity:
        values["is_active"] = item.is_active
        values["activity_status"] = (
            "verified_active" if item.is_active else "verified_inactive"
        )
    return _assign_changes(player, **values)


def _update_game(
    game: Game,
    item: ProviderGame,
    home_team_id: int,
    away_team_id: int,
) -> bool:
    return _assign_changes(
        game,
        home_team_id=home_team_id,
        away_team_id=away_team_id,
        home_score=item.home_score,
        away_score=item.away_score,
        game_date=item.game_date,
        status=item.status,
        period=item.period,
        clock=item.clock,
        is_postponed=item.is_postponed,
        provider_updated_at=item.fetched_at,
    )


def _update_stat(
    stat: PlayerGameStat,
    item: ProviderPlayerGameStat,
    team_id: int,
) -> bool:
    return _assign_changes(
        stat,
        team_id=team_id,
        points=item.points,
        rebounds=item.rebounds,
        assists=item.assists,
        steals=item.steals,
        blocks=item.blocks,
        turnovers=item.turnovers,
        minutes=item.minutes,
    )


def _assign_changes(record: object, **values: object) -> bool:
    changed = False
    for attribute, value in values.items():
        if not _values_equal(getattr(record, attribute), value):
            setattr(record, attribute, value)
            changed = True
    return changed


def _values_equal(current: object, incoming: object) -> bool:
    if isinstance(current, datetime) and isinstance(incoming, datetime):
        current_aware = (
            current.replace(tzinfo=timezone.utc) if current.tzinfo is None else current
        )
        incoming_aware = (
            incoming.replace(tzinfo=timezone.utc) if incoming.tzinfo is None else incoming
        )
        return current_aware.astimezone(timezone.utc) == incoming_aware.astimezone(
            timezone.utc
        )
    return current == incoming


def _normalize_provider_name(value: str) -> str:
    # Runtime provider validation normally guarantees strings. Returning an
    # invalid value unchanged preserves the database constraint as the final
    # atomic guard for custom provider implementations.
    return value.strip() if isinstance(value, str) else value


def _provider_name_update(incoming: str, current: str) -> str:
    normalized = _normalize_provider_name(incoming)
    if isinstance(normalized, str) and not normalized:
        return current
    return normalized


def _ensure_unique_ids(
    items: Sequence[ProviderTeam | ProviderPlayer | ProviderGame],
) -> None:
    identifiers = [item.external_id for item in items]
    if len(identifiers) != len(set(identifiers)):
        raise NBASyncError("NBA provider returned duplicate external identifiers")


def _ensure_unique_stat_keys(items: Sequence[ProviderPlayerGameStat]) -> None:
    keys = [(item.player_external_id, item.game_external_id) for item in items]
    if len(keys) != len(set(keys)):
        raise NBASyncError("NBA provider returned duplicate player/game statistics")


def validate_date_range(start_date: date, end_date: date) -> None:
    if end_date < start_date:
        raise NBASyncError("end date must not be before start date")
    if (end_date - start_date).days + 1 > MAX_SYNC_RANGE_DAYS:
        raise NBASyncError(f"date range must not exceed {MAX_SYNC_RANGE_DAYS} days")
