from pathlib import Path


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
