"""Security utilities for password hashing and token management."""

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import jwt
from jwt import InvalidTokenError
from pwdlib import PasswordHash

from app.config import settings

# Use the recommended password hashing configuration from pwdlib.
# The configured algorithm is Argon2.
password_hash = PasswordHash.recommended()

TokenType = Literal["access", "refresh"]


def hash_password(password: str) -> str:
    """Hash a plain-text password using Argon2."""

    # Never store the original password in the database.
    return password_hash.hash(password)


def verify_password(
    plain_password: str,
    hashed_password: str,
) -> bool:
    """Verify a plain-text password against its stored hash."""

    # Password verification uses the hashing library.
    # Never compare a password directly with its stored hash.
    return password_hash.verify(plain_password, hashed_password)


def create_access_token(user_id: UUID) -> str:
    """Create a short-lived JWT access token."""

    now = datetime.now(UTC)

    payload = {
        "sub": str(user_id),
        "type": "access",
        "jti": str(uuid4()),
        "iat": now,
        "exp": now
        + timedelta(
            minutes=settings.access_token_expire_minutes,
        ),
    }

    return jwt.encode(
        payload,
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )


def create_refresh_token(
    user_id: UUID,
    family_id: UUID,
) -> str:
    """Create a JWT refresh token associated with a token family."""

    now = datetime.now(UTC)

    payload = {
        "sub": str(user_id),
        "type": "refresh",
        "family_id": str(family_id),
        "jti": str(uuid4()),
        "iat": now,
        "exp": now
        + timedelta(
            days=settings.refresh_token_expire_days,
        ),
    }

    return jwt.encode(
        payload,
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )


def decode_token(
    token: str,
    expected_type: TokenType,
) -> dict[str, Any]:
    """Decode and validate a JWT of the expected token type."""

    payload = jwt.decode(
        token,
        settings.jwt_secret.get_secret_value(),
        algorithms=["HS256"],
        options={
            "require": ["sub", "type", "jti", "iat", "exp"],
        },
    )

    # A validly signed access token must not be accepted as a refresh token,
    # or vice versa.
    if payload.get("type") != expected_type:
        raise InvalidTokenError("Invalid token type.")

    # Refresh tokens must identify their token family.
    if expected_type == "refresh" and not isinstance(
        payload.get("family_id"),
        str,
    ):
        raise InvalidTokenError("Refresh token family is missing.")

    return payload


def hash_refresh_token(token: str) -> str:
    """Create a deterministic SHA-256 hash of a refresh token."""

    # Refresh tokens are high-entropy signed tokens.
    # SHA-256 allows us to look them up without storing the raw token.
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
