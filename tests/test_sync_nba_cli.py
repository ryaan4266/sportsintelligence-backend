from contextlib import nullcontext

import pytest

from app.config import settings
from app.services.nba_sync_service import SyncResult
import scripts.sync_nba_data as sync_cli
from scripts.sync_nba_data import build_parser, main


def test_games_command_requires_a_bounded_date_range() -> None:
    with pytest.raises(SystemExit) as error:
        build_parser().parse_args(["games"])

    assert error.value.code == 2


def test_sync_command_rejects_invalid_date_format() -> None:
    with pytest.raises(SystemExit) as error:
        build_parser().parse_args(
            ["stats", "--start-date", "01/01/2026", "--end-date", "2026-01-02"]
        )

    assert error.value.code == 2


def test_sync_command_rejects_unbounded_range_before_provider_setup(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(
        ["games", "--start-date", "2026-01-01", "--end-date", "2026-02-01"]
    )

    assert result == 1
    assert "date range must not exceed" in capsys.readouterr().out


def test_sync_command_fails_cleanly_when_api_key_is_missing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(settings, "balldontlie_api_key", None)

    result = main(["teams"])

    assert result == 1
    output = capsys.readouterr().out
    assert "BALLDONTLIE_API_KEY is required" in output
    assert "Authorization" not in output


def test_players_command_dispatches_to_free_catalog_sync(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[str] = []

    class FakeProvider:
        def close(self) -> None:
            calls.append("close")

    class FakeSyncService:
        def __init__(self, provider: FakeProvider) -> None:
            self.provider = provider

        def sync_players(self, _db: object) -> SyncResult:
            calls.append("catalog")
            return SyncResult(created=2)

        def sync_active_players(self, _db: object) -> SyncResult:
            raise AssertionError("players CLI must not use the paid active endpoint")

    monkeypatch.setattr(sync_cli, "configured_nba_provider", lambda _: FakeProvider())
    monkeypatch.setattr(sync_cli, "NBASyncService", FakeSyncService)
    monkeypatch.setattr(sync_cli, "SessionLocal", lambda: nullcontext(object()))

    result = main(["players"])

    assert result == 0
    assert calls == ["catalog", "close"]
    assert "players: created=2 updated=0 skipped=0" in capsys.readouterr().out
