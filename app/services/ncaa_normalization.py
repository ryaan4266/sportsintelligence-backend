from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any


class NCAADataValidationError(ValueError):
    pass


@dataclass(frozen=True)
class NormalizedConference:
    provider_id: str
    name: str
    abbreviation: str


@dataclass(frozen=True)
class NormalizedTeam:
    provider_id: str
    provider_source_id: str | None
    school: str
    mascot: str | None
    abbreviation: str | None
    display_name: str | None
    conference_provider_id: str | None


@dataclass(frozen=True)
class NormalizedDirectory:
    season: int
    label: str
    conferences: tuple[NormalizedConference, ...]
    teams: tuple[NormalizedTeam, ...]


@dataclass(frozen=True)
class NormalizedAthlete:
    provider_id: str
    provider_source_id: str | None
    display_name: str
    first_name: str | None
    last_name: str | None
    date_of_birth: date | None
    raw_position: str | None


@dataclass(frozen=True)
class NormalizedRoster:
    season: int
    team_provider_id: str
    team_provider_source_id: str | None
    players: tuple[NormalizedAthlete, ...]


@dataclass(frozen=True)
class NormalizedPlayerSeasonStat:
    season: int
    team_provider_id: str
    athlete: NormalizedAthlete
    games: int | None
    starts: int | None
    minutes: Decimal | None
    points: int | None
    rebounds: int | None
    offensive_rebounds: int | None
    defensive_rebounds: int | None
    assists: int | None
    steals: int | None
    blocks: int | None
    turnovers: int | None
    fouls: int | None
    field_goals_made: int | None
    field_goals_attempted: int | None
    field_goal_percentage: Decimal | None
    two_point_made: int | None
    two_point_attempted: int | None
    two_point_percentage: Decimal | None
    three_point_made: int | None
    three_point_attempted: int | None
    three_point_percentage: Decimal | None
    free_throws_made: int | None
    free_throws_attempted: int | None
    free_throw_percentage: Decimal | None


@dataclass(frozen=True)
class NormalizedAPPollEntry:
    season: int
    poll_type: str
    season_type: str
    week: int
    poll_date: datetime | None
    team_provider_id: str
    ranking: int | None
    points: int | None
    first_place_votes: int | None


def normalize_directory(
    payload: dict[str, Any], expected_season: int
) -> NormalizedDirectory:
    season = _required_int(payload, "season", "directory")
    if season != expected_season:
        raise NCAADataValidationError(
            f"directory season {season} does not match requested season "
            f"{expected_season}"
        )
    conference_rows = _required_list(payload, "conferences", "directory")
    team_rows = _required_list(payload, "teams", "directory")
    conferences = tuple(
        NormalizedConference(
            provider_id=str(_required_int(row, "id", "conference")),
            name=_required_string(row, "name", "conference"),
            abbreviation=_required_string(row, "abbreviation", "conference"),
        )
        for row in conference_rows
    )
    teams = tuple(
        NormalizedTeam(
            provider_id=str(_required_int(row, "id", "team")),
            provider_source_id=_optional_string(row.get("sourceId")),
            school=_required_string(row, "school", "team"),
            mascot=_optional_string(row.get("mascot")),
            abbreviation=_optional_string(row.get("abbreviation")),
            display_name=_optional_string(row.get("displayName")),
            conference_provider_id=_optional_identifier(row.get("conferenceId")),
        )
        for row in team_rows
    )
    return NormalizedDirectory(
        season=season,
        label=_required_string(payload, "seasonLabel", "directory"),
        conferences=conferences,
        teams=teams,
    )


def normalize_rosters(
    payload: list[dict[str, Any]], expected_season: int
) -> tuple[NormalizedRoster, ...]:
    normalized: list[NormalizedRoster] = []
    for row in payload:
        season = _required_int(row, "season", "roster")
        if season != expected_season:
            raise NCAADataValidationError(
                f"roster season {season} does not match requested season "
                f"{expected_season}"
            )
        players = tuple(
            _normalize_athlete(player, id_key="id", source_key="sourceId")
            for player in _required_list(row, "players", "roster")
        )
        normalized.append(
            NormalizedRoster(
                season=season,
                team_provider_id=str(_required_int(row, "teamId", "roster")),
                team_provider_source_id=_optional_string(row.get("teamSourceId")),
                players=players,
            )
        )
    return tuple(normalized)


def normalize_player_season_stats(
    payload: list[dict[str, Any]], expected_season: int
) -> tuple[NormalizedPlayerSeasonStat, ...]:
    normalized: list[NormalizedPlayerSeasonStat] = []
    for row in payload:
        season = _required_int(row, "season", "player season stat")
        if season != expected_season:
            raise NCAADataValidationError(
                f"stat season {season} does not match requested season "
                f"{expected_season}"
            )
        rebounds = _optional_dict(row.get("rebounds"), "rebounds")
        field_goals = _optional_dict(row.get("fieldGoals"), "fieldGoals")
        two_points = _optional_dict(
            row.get("twoPointFieldGoals"), "twoPointFieldGoals"
        )
        three_points = _optional_dict(
            row.get("threePointFieldGoals"), "threePointFieldGoals"
        )
        free_throws = _optional_dict(row.get("freeThrows"), "freeThrows")
        athlete = _normalize_athlete(
            row,
            id_key="athleteId",
            source_key="athleteSourceId",
        )
        normalized.append(
            NormalizedPlayerSeasonStat(
                season=season,
                team_provider_id=str(
                    _required_int(row, "teamId", "player season stat")
                ),
                athlete=athlete,
                games=_optional_int(row.get("games"), "games"),
                starts=_optional_int(row.get("starts"), "starts"),
                minutes=_optional_decimal(row.get("minutes"), "minutes"),
                points=_optional_int(row.get("points"), "points"),
                rebounds=_nested_int(rebounds, "total"),
                offensive_rebounds=_nested_int(rebounds, "offensive"),
                defensive_rebounds=_nested_int(rebounds, "defensive"),
                assists=_optional_int(row.get("assists"), "assists"),
                steals=_optional_int(row.get("steals"), "steals"),
                blocks=_optional_int(row.get("blocks"), "blocks"),
                turnovers=_optional_int(row.get("turnovers"), "turnovers"),
                fouls=_optional_int(row.get("fouls"), "fouls"),
                field_goals_made=_nested_int(field_goals, "made"),
                field_goals_attempted=_nested_int(field_goals, "attempted"),
                field_goal_percentage=_nested_decimal(field_goals, "pct"),
                two_point_made=_nested_int(two_points, "made"),
                two_point_attempted=_nested_int(two_points, "attempted"),
                two_point_percentage=_nested_decimal(two_points, "pct"),
                three_point_made=_nested_int(three_points, "made"),
                three_point_attempted=_nested_int(three_points, "attempted"),
                three_point_percentage=_nested_decimal(three_points, "pct"),
                free_throws_made=_nested_int(free_throws, "made"),
                free_throws_attempted=_nested_int(free_throws, "attempted"),
                free_throw_percentage=_nested_decimal(free_throws, "pct"),
            )
        )
    return tuple(normalized)


def normalize_ap_rankings(
    payload: list[dict[str, Any]], expected_season: int
) -> tuple[NormalizedAPPollEntry, ...]:
    normalized: list[NormalizedAPPollEntry] = []
    for row in payload:
        season = _required_int(row, "season", "AP poll")
        if season != expected_season:
            raise NCAADataValidationError(
                f"poll season {season} does not match requested season "
                f"{expected_season}"
            )
        poll_type = _normalize_ap_poll_type(
            _required_string(row, "pollType", "AP poll")
        )
        normalized.append(
            NormalizedAPPollEntry(
                season=season,
                poll_type=poll_type,
                season_type=_required_string(row, "seasonType", "AP poll"),
                week=_required_int(row, "week", "AP poll"),
                poll_date=_optional_datetime(row.get("pollDate"), "pollDate"),
                team_provider_id=str(_required_int(row, "teamId", "AP poll")),
                ranking=_optional_int(row.get("ranking"), "ranking"),
                points=_optional_int(row.get("points"), "points"),
                first_place_votes=_optional_int(
                    row.get("firstPlaceVotes"), "firstPlaceVotes"
                ),
            )
        )
    return tuple(normalized)


def _normalize_ap_poll_type(value: str) -> str:
    normalized = " ".join(value.split()).casefold()
    if normalized not in {"ap", "ap top 25"}:
        raise NCAADataValidationError(f"unexpected poll type {normalized!r}")
    return "ap"


def _normalize_athlete(
    row: dict[str, Any], *, id_key: str, source_key: str
) -> NormalizedAthlete:
    display_name = _required_string(row, "name", "athlete")
    return NormalizedAthlete(
        provider_id=str(_required_int(row, id_key, "athlete")),
        provider_source_id=_optional_string(row.get(source_key)),
        display_name=display_name,
        first_name=_optional_string(row.get("firstName")),
        last_name=_optional_string(row.get("lastName")),
        date_of_birth=_optional_date(row.get("dateOfBirth"), "dateOfBirth"),
        raw_position=_optional_string(row.get("position")),
    )


def _required_list(
    row: dict[str, Any], key: str, context: str
) -> list[dict[str, Any]]:
    value = row.get(key)
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise NCAADataValidationError(f"{context}.{key} must be a list of objects")
    return value


def _required_int(row: dict[str, Any], key: str, context: str) -> int:
    value = _optional_int(row.get(key), f"{context}.{key}")
    if value is None:
        raise NCAADataValidationError(f"{context}.{key} is required")
    return value


def _required_string(row: dict[str, Any], key: str, context: str) -> str:
    value = _optional_string(row.get(key))
    if value is None:
        raise NCAADataValidationError(f"{context}.{key} is required")
    return value


def _optional_identifier(value: object) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise NCAADataValidationError("boolean is not a valid provider identifier")
    return str(value)


def _optional_string(value: object) -> str | None:
    if value is None:
        return None
    string_value = str(value).strip()
    return string_value or None


def _optional_int(value: object, field: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise NCAADataValidationError(f"{field} must be an integer or null")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise NCAADataValidationError(f"{field} must be an integer or null") from exc


def _optional_decimal(value: object, field: str) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise NCAADataValidationError(f"{field} must be numeric or null")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise NCAADataValidationError(f"{field} must be numeric or null") from exc


def _optional_dict(value: object, field: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise NCAADataValidationError(f"{field} must be an object or null")
    return value


def _nested_int(row: dict[str, Any] | None, key: str) -> int | None:
    if row is None:
        return None
    return _optional_int(row.get(key), key)


def _nested_decimal(row: dict[str, Any] | None, key: str) -> Decimal | None:
    if row is None:
        return None
    return _optional_decimal(row.get(key), key)


def _optional_date(value: object, field: str) -> date | None:
    text = _optional_string(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise NCAADataValidationError(f"{field} must be an ISO date or null") from exc


def _optional_datetime(value: object, field: str) -> datetime | None:
    text = _optional_string(value)
    if text is None:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise NCAADataValidationError(
            f"{field} must be an ISO timestamp or null"
        ) from exc
