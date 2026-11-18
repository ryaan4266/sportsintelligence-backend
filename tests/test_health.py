from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.main import app


client = TestClient(app)


def test_health_returns_ok_status_code():
    response = client.get("/health")

    assert response.status_code == 200


def test_health_returns_service_status():
    response = client.get("/health")

    assert response.json() == {
        "status": "ok",
        "service": "Athena Sports Intelligence API",
    }


def test_readiness_checks_database(client: TestClient):
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json()["database"] == "available"


def test_readiness_returns_generic_503_when_database_fails(
    client: TestClient,
    db_session,
    monkeypatch,
):
    def fail_execute(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, RuntimeError("database unavailable"))

    monkeypatch.setattr(db_session, "execute", fail_execute)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database is not ready"}
    assert "database unavailable" not in response.text
