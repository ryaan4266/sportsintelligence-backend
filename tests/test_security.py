from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.config import settings
from app.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_password_hashing_and_verification() -> None:
    password = "a secure passphrase"
    first_hash = hash_password(password)
    second_hash = hash_password(password)

    assert first_hash != password
    assert first_hash != second_hash
    assert verify_password(password, first_hash) is True
    assert verify_password("incorrect password", first_hash) is False
    assert verify_password(password, "not-a-valid-hash") is False


def test_valid_access_token_contains_and_decodes_subject() -> None:
    token = create_access_token(42)
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )

    assert payload["sub"] == "42"
    assert "exp" in payload
    assert decode_access_token(token) == 42


@pytest.mark.parametrize("token", ["not-a-jwt", "one.two.three"])
def test_malformed_access_token_is_rejected(token: str) -> None:
    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


def test_expired_access_token_is_rejected() -> None:
    token = create_access_token(42, expires_delta=timedelta(seconds=-1))

    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


def test_invalid_signature_is_rejected() -> None:
    token = jwt.encode(
        {"sub": "42", "iat": 1_700_000_000, "exp": 4_102_444_800},
        "a-different-signing-secret",
        algorithm="HS256",
    )

    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


def test_tampered_token_is_rejected() -> None:
    token = create_access_token(42)
    encoded_payload = token.split(".")[1]
    replacement = "A" if encoded_payload[-1] != "A" else "B"
    tampered = token.replace(encoded_payload, encoded_payload[:-1] + replacement)

    with pytest.raises(InvalidTokenError):
        decode_access_token(tampered)


def test_token_without_subject_is_rejected() -> None:
    token = jwt.encode(
        {"iat": 1_700_000_000, "exp": 4_102_444_800},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


def test_token_without_issued_at_is_rejected() -> None:
    token = jwt.encode(
        {
            "sub": "42",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    with pytest.raises(InvalidTokenError):
        decode_access_token(token)
