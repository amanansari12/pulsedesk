"""Tests for authentication and security utilities."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from pydantic import SecretStr

from app.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)


@pytest.fixture(autouse=True)
def configure_jwt_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure JWT settings for isolated security tests."""

    # Use a test-only signing secret instead of the application's real secret.
    monkeypatch.setattr(
        settings,
        "jwt_secret",
        SecretStr("test-secret-for-security-unit-tests-32-bytes"),
    )

    # Keep token lifetimes deterministic during testing.
    monkeypatch.setattr(settings, "access_token_expire_minutes", 15)
    monkeypatch.setattr(settings, "refresh_token_expire_days", 30)


def test_hash_password_returns_different_hash() -> None:
    """Test that password hashing produces a salted hash."""

    password = "StrongPassword123!"

    first_hash = hash_password(password)
    second_hash = hash_password(password)

    # Argon2 uses random salts, so identical passwords produce different hashes.
    assert first_hash != second_hash
    assert first_hash != password


def test_verify_password_returns_true_for_correct_password() -> None:
    """Test verifying a correct password against its hash."""

    password = "StrongPassword123!"
    hashed_password = hash_password(password)

    assert verify_password(password, hashed_password) is True


def test_verify_password_returns_false_for_incorrect_password() -> None:
    """Test rejecting an incorrect password."""

    hashed_password = hash_password("StrongPassword123!")

    assert verify_password("WrongPassword123!", hashed_password) is False


def test_create_access_token_returns_valid_jwt() -> None:
    """Test generating a valid access token."""

    user_id = uuid4()

    token = create_access_token(user_id)
    payload = decode_token(token, expected_type="access")

    assert payload["sub"] == str(user_id)
    assert payload["type"] == "access"
    assert "jti" in payload
    assert "iat" in payload
    assert "exp" in payload


def test_access_token_has_expected_expiration() -> None:
    """Test that an access token expires after the configured lifetime."""

    user_id = uuid4()

    token = create_access_token(user_id)
    payload = decode_token(token, expected_type="access")

    issued_at = datetime.fromtimestamp(payload["iat"], tz=UTC)
    expires_at = datetime.fromtimestamp(payload["exp"], tz=UTC)

    # JWT timestamps use Unix seconds, so allow a small rounding tolerance.
    actual_lifetime = expires_at - issued_at

    assert abs(actual_lifetime - timedelta(minutes=15)) <= timedelta(seconds=1)


def test_create_refresh_token_returns_valid_jwt() -> None:
    """Test generating a refresh token associated with a token family."""

    user_id = uuid4()
    family_id = uuid4()

    token = create_refresh_token(user_id, family_id)
    payload = decode_token(token, expected_type="refresh")

    assert payload["sub"] == str(user_id)
    assert payload["type"] == "refresh"
    assert payload["family_id"] == str(family_id)
    assert "jti" in payload


def test_refresh_token_has_expected_expiration() -> None:
    """Test that a refresh token expires after the configured lifetime."""

    token = create_refresh_token(uuid4(), uuid4())
    payload = decode_token(token, expected_type="refresh")

    issued_at = datetime.fromtimestamp(payload["iat"], tz=UTC)
    expires_at = datetime.fromtimestamp(payload["exp"], tz=UTC)

    actual_lifetime = expires_at - issued_at

    assert abs(actual_lifetime - timedelta(days=30)) <= timedelta(seconds=1)


def test_decode_token_rejects_wrong_token_type() -> None:
    """Test that an access token cannot be decoded as a refresh token."""

    token = create_access_token(uuid4())

    with pytest.raises(jwt.InvalidTokenError, match="Invalid token type"):
        decode_token(token, expected_type="refresh")


def test_decode_token_rejects_expired_token() -> None:
    """Test that an expired JWT is rejected."""

    now = datetime.now(UTC)

    # Create a correctly signed JWT whose expiration is in the past.
    expired_token = jwt.encode(
        {
            "sub": str(uuid4()),
            "type": "access",
            "jti": str(uuid4()),
            "iat": now - timedelta(minutes=10),
            "exp": now - timedelta(minutes=5),
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )

    with pytest.raises(jwt.ExpiredSignatureError):
        decode_token(expired_token, expected_type="access")


def test_decode_token_rejects_invalid_signature() -> None:
    """Test that a JWT signed with a different secret is rejected."""

    token = jwt.encode(
        {
            "sub": str(uuid4()),
            "type": "access",
            "jti": str(uuid4()),
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=15),
        },
        "different-test-secret-for-security-unit-tests-32-bytes",
        algorithm="HS256",
    )

    with pytest.raises(jwt.InvalidTokenError):
        decode_token(token, expected_type="access")


def test_hash_refresh_token_is_deterministic() -> None:
    """Test that identical refresh tokens produce identical hashes."""

    token = create_refresh_token(uuid4(), uuid4())

    first_hash = hash_refresh_token(token)
    second_hash = hash_refresh_token(token)

    assert first_hash == second_hash


def test_hash_refresh_token_does_not_return_original_token() -> None:
    """Test that the refresh-token hash differs from the original token."""

    token = create_refresh_token(uuid4(), uuid4())

    hashed_token = hash_refresh_token(token)

    assert hashed_token != token
    assert len(hashed_token) == 64
