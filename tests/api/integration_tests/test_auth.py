"""
Asynchronous API integration tests for authentication endpoints.

These tests exercise the real FastAPI authentication routes using
HTTPX AsyncClient and ASGITransport.

AuthService methods are mocked to isolate API behaviour from database
and business logic, which are covered by service-layer unit tests.
"""

from collections.abc import AsyncGenerator
from typing import cast
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.exception_handlers import register_exception_handlers
from app.api.v1.router import api_router
from app.core.exceptions import ConflictError, UnauthorizedError
from app.db.session import get_db_session
from app.schemas.auth import TokenResponse
from app.services.auth import AuthService

# ---------------------------------------------------------
# Test application and fixtures
# ---------------------------------------------------------


@pytest_asyncio.fixture
async def api_client() -> AsyncGenerator[tuple[AsyncClient, AsyncMock]]:
    """
    Create an isolated asynchronous API test client.

    The real authentication router and exception handlers are registered.
    The database dependency is overridden with a mocked session.

    This avoids connecting to PostgreSQL or starting Redis and Taskiq.

    Yields:
        tuple[AsyncClient, AsyncMock]:
            The asynchronous HTTP client and mocked database session.
    """

    # Create an isolated application without the production lifespan.
    app = FastAPI()

    # Register production exception handlers and API routes.
    register_exception_handlers(app)
    app.include_router(api_router)

    # Create a mocked asynchronous database session.
    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        """
        Provide the mocked database session to API dependencies.

        Cast the mock to AsyncSession at the dependency boundary because
        AsyncMock is a test double rather than a real database session.
        """
        yield cast(AsyncSession, session)

    # Replace the real database dependency for this test application.
    app.dependency_overrides[get_db_session] = override_get_db_session

    # ASGITransport sends requests directly to the FastAPI application.
    transport = ASGITransport(app=app)

    try:
        # Use AsyncClient so all HTTP requests are awaited.
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client, session
    finally:
        # Always remove dependency overrides after the test finishes.
        app.dependency_overrides.clear()


@pytest.fixture
def token_response() -> TokenResponse:
    """Provide predictable tokens for successful authentication tests."""

    return TokenResponse(
        access_token="test-access-token",
        refresh_token="test-refresh-token",
        token_type="bearer",
    )


@pytest.fixture
def valid_registration_payload() -> dict[str, str]:
    """Provide valid registration data."""

    return {
        "email": "aman@example.com",
        "password": "StrongPassword123",
        "full_name": "Aman",
    }


@pytest.fixture
def valid_login_payload() -> dict[str, str]:
    """Provide valid login credentials."""

    return {
        "email": "aman@example.com",
        "password": "StrongPassword123",
    }


@pytest.fixture
def valid_refresh_payload() -> dict[str, str]:
    """Provide a valid refresh-token request body."""

    return {
        "refresh_token": "test-refresh-token",
    }


# ---------------------------------------------------------
# POST /api/v1/auth/register
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_register_success(
    api_client: tuple[AsyncClient, AsyncMock],
    token_response: TokenResponse,
    valid_registration_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful registration and token response."""

    client, _ = api_client

    register_mock = AsyncMock(return_value=token_response)
    monkeypatch.setattr(AuthService, "register", register_mock)

    response = await client.post(
        "/api/v1/auth/register",
        json=valid_registration_payload,
    )

    assert response.status_code == 201
    assert response.json() == {
        "access_token": "test-access-token",
        "refresh_token": "test-refresh-token",
        "token_type": "bearer",
    }

    register_mock.assert_awaited_once()

    # Read the validated request schema passed to the service.
    received_user_data = register_mock.await_args_list[0].args[0]

    assert str(received_user_data.email) == "aman@example.com"
    assert received_user_data.password == "StrongPassword123"
    assert received_user_data.full_name == "Aman"


@pytest.mark.asyncio
async def test_register_duplicate_email(
    api_client: tuple[AsyncClient, AsyncMock],
    valid_registration_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that duplicate registration returns HTTP 409."""

    client, _ = api_client

    register_mock = AsyncMock(
        side_effect=ConflictError(
            "A user with this email address already exists.",
            code="USER_EMAIL_ALREADY_EXISTS",
        ),
    )

    monkeypatch.setattr(AuthService, "register", register_mock)

    response = await client.post(
        "/api/v1/auth/register",
        json=valid_registration_payload,
    )

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "USER_EMAIL_ALREADY_EXISTS",
            "message": "A user with this email address already exists.",
        }
    }

    register_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_register_rejects_invalid_request_data(
    api_client: tuple[AsyncClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that invalid registration input returns HTTP 422."""

    client, _ = api_client

    register_mock = AsyncMock()
    monkeypatch.setattr(AuthService, "register", register_mock)

    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "not-an-email",
            "password": "short",
            "full_name": "Aman",
        },
    )

    assert response.status_code == 422
    register_mock.assert_not_awaited()


# ---------------------------------------------------------
# POST /api/v1/auth/login
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_login_success(
    api_client: tuple[AsyncClient, AsyncMock],
    token_response: TokenResponse,
    valid_login_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful login and token response."""

    client, _ = api_client

    login_mock = AsyncMock(return_value=token_response)
    monkeypatch.setattr(AuthService, "login", login_mock)

    response = await client.post(
        "/api/v1/auth/login",
        json=valid_login_payload,
    )

    assert response.status_code == 200
    assert response.json() == {
        "access_token": "test-access-token",
        "refresh_token": "test-refresh-token",
        "token_type": "bearer",
    }

    login_mock.assert_awaited_once()

    # Verify the validated login schema passed to AuthService.
    credentials = login_mock.await_args_list[0].args[0]

    assert str(credentials.email) == "aman@example.com"
    assert credentials.password == "StrongPassword123"


@pytest.mark.asyncio
async def test_login_rejects_invalid_credentials(
    api_client: tuple[AsyncClient, AsyncMock],
    valid_login_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that invalid login credentials return HTTP 401."""

    client, _ = api_client

    login_mock = AsyncMock(
        side_effect=UnauthorizedError(
            "Invalid email or password.",
            code="INVALID_CREDENTIALS",
        ),
    )

    monkeypatch.setattr(AuthService, "login", login_mock)

    response = await client.post(
        "/api/v1/auth/login",
        json=valid_login_payload,
    )

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "INVALID_CREDENTIALS",
            "message": "Invalid email or password.",
        }
    }

    login_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_login_rejects_invalid_request_data(
    api_client: tuple[AsyncClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that invalid login input returns HTTP 422."""

    client, _ = api_client

    login_mock = AsyncMock()
    monkeypatch.setattr(AuthService, "login", login_mock)

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "invalid-email",
            "password": "short",
        },
    )

    assert response.status_code == 422
    login_mock.assert_not_awaited()


# ---------------------------------------------------------
# POST /api/v1/auth/refresh
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_success(
    api_client: tuple[AsyncClient, AsyncMock],
    token_response: TokenResponse,
    valid_refresh_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful refresh-token rotation through the API."""

    client, _ = api_client

    refresh_mock = AsyncMock(return_value=token_response)
    monkeypatch.setattr(AuthService, "refresh", refresh_mock)

    response = await client.post(
        "/api/v1/auth/refresh",
        json=valid_refresh_payload,
    )

    assert response.status_code == 200
    assert response.json() == {
        "access_token": "test-access-token",
        "refresh_token": "test-refresh-token",
        "token_type": "bearer",
    }

    refresh_mock.assert_awaited_once_with("test-refresh-token")


@pytest.mark.asyncio
async def test_refresh_rejects_invalid_refresh_token(
    api_client: tuple[AsyncClient, AsyncMock],
    valid_refresh_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an invalid refresh token returns HTTP 401."""

    client, _ = api_client

    refresh_mock = AsyncMock(
        side_effect=UnauthorizedError(
            "Invalid or expired refresh token.",
            code="INVALID_REFRESH_TOKEN",
        ),
    )

    monkeypatch.setattr(AuthService, "refresh", refresh_mock)

    response = await client.post(
        "/api/v1/auth/refresh",
        json=valid_refresh_payload,
    )

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "INVALID_REFRESH_TOKEN",
            "message": "Invalid or expired refresh token.",
        }
    }

    refresh_mock.assert_awaited_once_with("test-refresh-token")


@pytest.mark.asyncio
async def test_refresh_rejects_missing_refresh_token(
    api_client: tuple[AsyncClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a missing refresh token returns HTTP 422."""

    client, _ = api_client

    refresh_mock = AsyncMock()
    monkeypatch.setattr(AuthService, "refresh", refresh_mock)

    response = await client.post(
        "/api/v1/auth/refresh",
        json={},
    )

    assert response.status_code == 422
    refresh_mock.assert_not_awaited()


# ---------------------------------------------------------
# POST /api/v1/auth/logout
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_logout_success(
    api_client: tuple[AsyncClient, AsyncMock],
    valid_refresh_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful logout and HTTP 204 response."""

    client, _ = api_client

    logout_mock = AsyncMock(return_value=None)
    monkeypatch.setattr(AuthService, "logout", logout_mock)

    response = await client.post(
        "/api/v1/auth/logout",
        json=valid_refresh_payload,
    )

    assert response.status_code == 204
    assert response.content == b""

    logout_mock.assert_awaited_once_with("test-refresh-token")


@pytest.mark.asyncio
async def test_logout_rejects_invalid_refresh_token(
    api_client: tuple[AsyncClient, AsyncMock],
    valid_refresh_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that logout with an invalid token returns HTTP 401."""

    client, _ = api_client

    logout_mock = AsyncMock(
        side_effect=UnauthorizedError(
            "Invalid or expired refresh token.",
            code="INVALID_REFRESH_TOKEN",
        ),
    )

    monkeypatch.setattr(AuthService, "logout", logout_mock)

    response = await client.post(
        "/api/v1/auth/logout",
        json=valid_refresh_payload,
    )

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "INVALID_REFRESH_TOKEN",
            "message": "Invalid or expired refresh token.",
        }
    }

    logout_mock.assert_awaited_once_with("test-refresh-token")


@pytest.mark.asyncio
async def test_logout_rejects_missing_refresh_token(
    api_client: tuple[AsyncClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a missing refresh token returns HTTP 422."""

    client, _ = api_client

    logout_mock = AsyncMock()
    monkeypatch.setattr(AuthService, "logout", logout_mock)

    response = await client.post(
        "/api/v1/auth/logout",
        json={},
    )

    assert response.status_code == 422
    logout_mock.assert_not_awaited()
