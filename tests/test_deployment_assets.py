from pathlib import Path

from fastapi.testclient import TestClient

from app.config import settings
from app.main import create_app


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def test_docker_runtime_honors_host_port_and_health_checks_it() -> None:
    dockerfile = (REPOSITORY_ROOT / "Dockerfile").read_text()

    assert '${PORT:-8000}' in dockerfile
    assert "os.getenv('PORT', '8000')" in dockerfile


def test_private_data_is_excluded_from_docker_build_context() -> None:
    ignored = {
        line.strip()
        for line in (REPOSITORY_ROOT / ".dockerignore").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }

    assert {
        "var",
        "ncaa-response-captures",
        "ncaa-sync-reports",
        "backups",
        "postgres-backups",
        "postgresql-backups",
        "*.backup",
        "*.dump",
        "*.sql",
    } <= ignored


def test_public_demo_exposes_only_public_routes(monkeypatch) -> None:
    monkeypatch.setattr(settings, "public_accounts_enabled", False)
    monkeypatch.setattr(settings, "frontend_url", "https://athena.example.test")

    with TestClient(create_app()) as client:
        assert client.post("/auth/register", json={}).status_code == 404
        assert client.post("/auth/login", json={}).status_code == 404
        assert client.get("/ncaa/watchlist?season=2027").status_code == 404
        paths = client.get("/openapi.json").json()["paths"]
        assert not any(path.startswith(("/auth/", "/ncaa/watchlist")) for path in paths)
        assert {"/health", "/ncaa/players", "/ncaa/rankings", "/ncaa/breakouts"} <= paths.keys()
        assert "post" in paths["/ncaa/player-comparisons"]

        headers = {
            "Origin": settings.frontend_url,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        }
        allowed = client.options("/ncaa/player-comparisons", headers=headers)
        assert allowed.status_code == 200
        assert allowed.headers["Access-Control-Allow-Origin"] == settings.frontend_url
        assert "Access-Control-Allow-Credentials" not in allowed.headers

        headers["Origin"] = "https://other.example.test"
        denied = client.options("/ncaa/player-comparisons", headers=headers)
        assert denied.status_code == 400
        assert "Access-Control-Allow-Origin" not in denied.headers
