from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import app.auth as auth_dependency
import app.queries.users as user_queries
import app.routes.auth as auth_routes
from app.config import settings
from app.models import User
from app.queries import authenticate_user, get_user_by_email
from app.security import create_access_token, verify_password


REGISTER_PAYLOAD = {"email": "Fan@Example.com", "password": "correct horse battery staple"}


def register_user(client: TestClient) -> dict[str, object]:
    response = client.post("/auth/register", json=REGISTER_PAYLOAD)
    assert response.status_code == 201
    return response.json()


def login_user(client: TestClient) -> dict[str, str]:
    response = client.post("/auth/login", json=REGISTER_PAYLOAD)
    assert response.status_code == 200
    return response.json()


def test_successful_registration_returns_only_safe_normalized_user_fields(
    client: TestClient,
    db_session: Session,
) -> None:
    body = register_user(client)

    assert body["id"] >= 1
    assert body["email"] == "fan@example.com"
    assert body["is_active"] is True
    assert isinstance(body["created_at"], str)
    assert set(body) == {"id", "email", "is_active", "created_at"}

    stored_user = get_user_by_email(db_session, "FAN@example.COM")
    assert stored_user is not None
    assert stored_user.password_hash != REGISTER_PAYLOAD["password"]
    assert verify_password(REGISTER_PAYLOAD["password"], stored_user.password_hash)


@pytest.mark.parametrize("duplicate_email", ["Fan@Example.com", "  FAN@example.COM  "])
def test_duplicate_registration_is_rejected_case_insensitively(
    client: TestClient,
    duplicate_email: str,
) -> None:
    register_user(client)

    response = client.post(
        "/auth/register",
        json={"email": duplicate_email, "password": "another valid password"},
    )

    assert response.status_code == 409
    assert "password" not in response.text.casefold()


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("not-an-email", "valid password"),
        ("fan@example.com", "short"),
        ("fan@example.com", "x" * 129),
    ],
)
def test_registration_rejects_invalid_or_unbounded_input(
    client: TestClient,
    email: str,
    password: str,
) -> None:
    response = client.post("/auth/register", json={"email": email, "password": password})

    assert response.status_code == 422


def test_valid_login_returns_bearer_access_token(client: TestClient) -> None:
    register_user(client)

    body = login_user(client)

    assert body["access_token"]
    assert body["token_type"] == "bearer"
    assert set(body) == {"access_token", "token_type"}


def test_login_normalizes_email(client: TestClient) -> None:
    register_user(client)

    response = client.post(
        "/auth/login",
        json={"email": "  FAN@EXAMPLE.COM ", "password": REGISTER_PAYLOAD["password"]},
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "fan@example.com", "password": "incorrect password"},
        {"email": "missing@example.com", "password": "incorrect password"},
    ],
)
def test_login_failure_is_generic(client: TestClient, payload: dict[str, str]) -> None:
    register_user(client)

    response = client.post("/auth/login", json=payload)

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid email or password"}
    assert response.headers["www-authenticate"] == "Bearer"


def test_nonexistent_user_still_performs_argon2_verification(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verified_hashes: list[str] = []
    real_verify_password = user_queries.verify_password

    def record_verification(password: str, password_hash: str) -> bool:
        verified_hashes.append(password_hash)
        return real_verify_password(password, password_hash)

    monkeypatch.setattr(user_queries, "verify_password", record_verification)

    assert authenticate_user(db_session, "missing@example.com", "incorrect password") is None
    assert len(verified_hashes) == 1
    assert verified_hashes[0].startswith("$argon2id$")


def test_inactive_user_cannot_log_in(client: TestClient, db_session: Session) -> None:
    register_user(client)
    user = get_user_by_email(db_session, REGISTER_PAYLOAD["email"])
    assert user is not None
    user.is_active = False
    db_session.commit()

    response = client.post("/auth/login", json=REGISTER_PAYLOAD)

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid email or password"}


def test_me_returns_safe_authenticated_user(client: TestClient) -> None:
    registered = register_user(client)
    token = login_user(client)["access_token"]

    response = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json() == registered
    assert "password" not in response.text.casefold()


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer malformed-token"},
        {"Authorization": "Basic not-supported"},
    ],
)
def test_me_rejects_missing_or_invalid_credentials(
    client: TestClient,
    headers: dict[str, str],
) -> None:
    response = client.get("/auth/me", headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert "secret" not in response.text.casefold()


def test_me_rejects_expired_token(client: TestClient) -> None:
    token = create_access_token(1, expires_delta=timedelta(seconds=-1))

    response = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_me_rejects_forged_tampered_and_incomplete_tokens(
    client: TestClient,
) -> None:
    registered = register_user(client)
    now = datetime.now(timezone.utc)
    valid = create_access_token(registered["id"])
    header, payload, signature = valid.split(".")
    tampered_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
    tampered = ".".join((header, payload, tampered_signature))
    forged = jwt.encode(
        {
            "sub": str(registered["id"]),
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        "wrong-secret-key-that-is-long-enough-for-this-test",
        algorithm=settings.jwt_algorithm,
    )
    missing_issued_at = jwt.encode(
        {
            "sub": str(registered["id"]),
            "exp": now + timedelta(minutes=5),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    for token in (tampered, forged, missing_issued_at):
        response = client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.json() == {"detail": "Could not validate credentials"}


def test_me_rejects_token_for_nonexistent_user(client: TestClient) -> None:
    token = create_access_token(999_999)

    response = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_me_rejects_inactive_user(client: TestClient, db_session: Session) -> None:
    registered = register_user(client)
    user = db_session.get(User, registered["id"])
    assert user is not None
    user.is_active = False
    db_session.commit()
    token = create_access_token(user.id)

    response = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_auth_responses_do_not_expose_security_values(client: TestClient) -> None:
    register_response = client.post("/auth/register", json=REGISTER_PAYLOAD)
    login_response = client.post("/auth/login", json=REGISTER_PAYLOAD)
    combined = register_response.text + login_response.text

    assert REGISTER_PAYLOAD["password"] not in combined
    assert "$argon2" not in combined


def _private_database_error() -> OperationalError:
    return OperationalError(
        "statement containing email and password_hash",
        {"email": REGISTER_PAYLOAD["email"], "password_hash": "private-hash"},
        RuntimeError("private database detail"),
    )


def _assert_sanitized_unavailable(response) -> None:
    assert response.status_code == 503
    assert response.json() == {
        "detail": "Authentication service is temporarily unavailable"
    }
    body = response.text.casefold()
    for secret in (
        REGISTER_PAYLOAD["email"].casefold(),
        REGISTER_PAYLOAD["password"].casefold(),
        "password_hash",
        "private-hash",
        "private database detail",
    ):
        assert secret not in body


def test_register_database_failure_rolls_back_and_is_sanitized(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rollbacks = 0
    real_rollback = db_session.rollback

    def record_rollback() -> None:
        nonlocal rollbacks
        rollbacks += 1
        real_rollback()

    def fail_create(*_args, **_kwargs):
        raise _private_database_error()

    monkeypatch.setattr(db_session, "rollback", record_rollback)
    monkeypatch.setattr(auth_routes, "create_user", fail_create)

    response = client.post("/auth/register", json=REGISTER_PAYLOAD)

    _assert_sanitized_unavailable(response)
    assert rollbacks == 1


def test_login_database_failure_rolls_back_and_is_sanitized(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rollbacks = 0
    real_rollback = db_session.rollback

    def record_rollback() -> None:
        nonlocal rollbacks
        rollbacks += 1
        real_rollback()

    def fail_authenticate(*_args, **_kwargs):
        raise _private_database_error()

    monkeypatch.setattr(db_session, "rollback", record_rollback)
    monkeypatch.setattr(auth_routes, "authenticate_user", fail_authenticate)

    response = client.post("/auth/login", json=REGISTER_PAYLOAD)

    _assert_sanitized_unavailable(response)
    assert rollbacks == 1


def test_current_user_database_failure_rolls_back_and_is_sanitized(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register_user(client)
    token = login_user(client)["access_token"]
    rollbacks = 0
    real_rollback = db_session.rollback

    def record_rollback() -> None:
        nonlocal rollbacks
        rollbacks += 1
        real_rollback()

    def fail_lookup(*_args, **_kwargs):
        raise _private_database_error()

    monkeypatch.setattr(db_session, "rollback", record_rollback)
    monkeypatch.setattr(auth_dependency, "get_user_by_id", fail_lookup)

    response = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    _assert_sanitized_unavailable(response)
    assert rollbacks == 1
