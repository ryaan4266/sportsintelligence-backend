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
