from app.database import Base
from app.main import app


def test_only_foundation_routes_remain_public() -> None:
    paths = set(app.openapi()["paths"])

    assert {"/health", "/ready", "/auth/register", "/auth/login", "/auth/me"} <= paths
    assert not any(
        path.startswith(("/games", "/players", "/teams", "/analytics", "/ai"))
        for path in paths
    )


def test_legacy_sports_tables_remain_registered_for_migration_continuity() -> None:
    assert {"teams", "players", "games", "player_game_stats", "users"} <= set(
        Base.metadata.tables
    )


def test_ncaa_foundation_tables_are_registered_alongside_legacy_models() -> None:
    assert {
        "ncaa_ap_poll_rankings",
        "ncaa_ap_poll_snapshots",
        "ncaa_athletes",
        "ncaa_conferences",
        "ncaa_data_sync_runs",
        "ncaa_external_player_identities",
        "ncaa_games",
        "ncaa_player_game_stats",
        "ncaa_player_season_stats",
        "ncaa_roster_memberships",
        "ncaa_seasons",
        "ncaa_team_seasons",
        "ncaa_teams",
    } <= set(Base.metadata.tables)
