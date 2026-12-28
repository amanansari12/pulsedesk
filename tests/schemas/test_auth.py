"""
Tests for authentication Pydantic schemas.

These tests verify login credentials, token responses,
refresh requests, and logout requests.
"""

import pytest
from pydantic import ValidationError

from app.schemas.auth import LoginRequest, LogoutRequest, RefreshRequest, TokenResponse


def test_login_request_with_valid_data() -> None:
    """Verify that valid login credentials are accepted."""
    login = LoginRequest(
        email="user@example.com",
        password="password123",
    )

    assert str(login.email) == "user@example.com"
    assert login.password == "password123"


def test_login_request_rejects_invalid_email() -> None:
    """Verify that an incorrectly formatted email is rejected."""
    with pytest.raises(ValidationError):
        LoginRequest.model_validate(
            {
                "email": "invalid-email",
                "password": "password123",
            }
        )


@pytest.mark.parametrize(
    "password",
    ["short", "1234567"],
)
def test_login_request_rejects_short_password(password: str) -> None:
    """Verify that passwords shorter than eight characters are rejected."""
    with pytest.raises(ValidationError):
        LoginRequest.model_validate(
            {
                "email": "user@example.com",
                "password": password,
            }
        )


def test_login_request_rejects_long_password() -> None:
    """Verify that passwords longer than 128 characters are rejected."""
    with pytest.raises(ValidationError):
        LoginRequest.model_validate(
            {
                "email": "user@example.com",
                "password": "a" * 129,
            }
        )


def test_token_response_with_valid_data() -> None:
    """Verify that access and refresh tokens are returned correctly."""
    response = TokenResponse(
        access_token="access-token-value",
        refresh_token="refresh-token-value",
    )

    assert response.access_token == "access-token-value"
    assert response.refresh_token == "refresh-token-value"
    assert response.token_type == "bearer"


def test_token_response_rejects_missing_access_token() -> None:
    """Verify that an access token is required."""
    with pytest.raises(ValidationError):
        TokenResponse.model_validate(
            {
                "refresh_token": "refresh-token-value",
            }
        )


def test_token_response_rejects_missing_refresh_token() -> None:
    """Verify that a refresh token is required."""
    with pytest.raises(ValidationError):
        TokenResponse.model_validate(
            {
                "access_token": "access-token-value",
            }
        )


def test_refresh_request_with_valid_data() -> None:
    """Verify that a non-empty refresh token is accepted."""
    request = RefreshRequest(refresh_token="refresh-token-value")

    assert request.refresh_token == "refresh-token-value"


def test_refresh_request_rejects_empty_token() -> None:
    """Verify that an empty refresh token is rejected."""
    with pytest.raises(ValidationError):
        RefreshRequest.model_validate({"refresh_token": ""})


def test_logout_request_with_valid_data() -> None:
    """Verify that a non-empty refresh token is accepted for logout."""
    request = LogoutRequest(refresh_token="refresh-token-value")

    assert request.refresh_token == "refresh-token-value"


def test_logout_request_rejects_empty_token() -> None:
    """Verify that an empty refresh token is rejected."""
    with pytest.raises(ValidationError):
        LogoutRequest.model_validate({"refresh_token": ""})
