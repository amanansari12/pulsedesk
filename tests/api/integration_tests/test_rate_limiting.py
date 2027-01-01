"""
Integration tests for PulseDesk API rate limiting.

These tests verify:
- Authenticated API requests within the configured limit.
- HTTP 429 responses when authenticated API limits are exceeded.
- Per-user rate-limit isolation.
- Authenticated API fail-open behavior when Redis is unavailable.
- HTTP 429 responses when login attempts exceed the limit.
- Login fail-closed behavior when Redis is unavailable.

The real FastAPI routes and exception handlers are used.
Database and Redis dependencies are mocked.
"""

from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_rate_limiter
from app.api.exception_handlers import register_exception_handlers
from app.api.v1.router import api_router
from app.config import settings
from app.core.rate_limiter import RateLimitDecision, RateLimiter
from app.db.models import User
from app.db.session import get_db_session
from app.services.auth import AuthService
from app.services.organization import OrganizationService

# ---------------------------------------------------------
# Test constants
# ---------------------------------------------------------

USER_ID = UUID("11111111-1111-4111-8111-111111111111")

SECOND_USER_ID = UUID("22222222-2222-4222-8222-222222222222")

TEST_ACCESS_TOKEN = "test-access-token"


# ---------------------------------------------------------
# Rate limiter fixture
# ---------------------------------------------------------


@pytest.fixture
def rate_limiter() -> AsyncMock:
    """
    Provide a mocked Redis-backed rate limiter.

    Requests are allowed by default.
    Individual tests configure rate-limit decisions
    and Redis failures as required.
    """

    limiter = AsyncMock(spec=RateLimiter)

    limiter.check.return_value = RateLimitDecision(
        allowed=True,
        limit=settings.rate_limit_per_second,
        remaining=settings.rate_limit_per_second - 1,
        retry_after=0,
    )

    return limiter


# ---------------------------------------------------------
# API client fixture
# ---------------------------------------------------------


@pytest_asyncio.fixture
async def api_client(
    rate_limiter: AsyncMock,
) -> AsyncGenerator[tuple[AsyncClient, AsyncMock, SimpleNamespace]]:
    """
    Create an isolated asynchronous API test client.

    The real API router and exception handlers are registered.

    PostgreSQL and Redis dependencies are overridden.

    Authentication returns a lightweight active test user,
    allowing authenticated rate-limiting behavior to be tested
    without requiring JWT generation or database queries.
    """

    app = FastAPI()

    # Register production exception handlers.
    register_exception_handlers(app)

    # Register the complete production API router.
    app.include_router(api_router)

    # Create a mocked asynchronous database session.
    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        """Provide the mocked database session."""
        yield cast(AsyncSession, session)

    app.dependency_overrides[get_db_session] = override_get_db_session

    # Create an authenticated test user.
    current_user = SimpleNamespace(
        id=USER_ID,
        is_active=True,
    )

    async def override_get_current_user() -> User:
        """Return the authenticated test user."""
        return cast(User, current_user)

    app.dependency_overrides[get_current_user] = override_get_current_user

    # Override the Redis-backed rate limiter.
    app.dependency_overrides[get_rate_limiter] = lambda: cast(RateLimiter, rate_limiter)

    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client, rate_limiter, current_user

    finally:
        # Prevent dependency overrides from leaking between tests.
        app.dependency_overrides.clear()


# ---------------------------------------------------------
# Authenticated API rate-limiting tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_authenticated_api_request_within_limit_is_allowed(
    api_client: tuple[AsyncClient, AsyncMock, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that authenticated API requests within the configured
    rate limit are allowed.
    """

    client, rate_limiter, current_user = api_client

    get_organizations_mock = AsyncMock(return_value=[])

    monkeypatch.setattr(
        OrganizationService,
        "get_user_organizations",
        get_organizations_mock,
    )

    response = await client.get(
        "/api/v1/organizations",
        headers={
            "Authorization": f"Bearer {TEST_ACCESS_TOKEN}",
        },
    )

    assert response.status_code == 200
    assert response.json() == []

    # Verify the correct user-specific Redis key.
    rate_limiter.check.assert_awaited_once_with(
        key=f"rate_limit:user:{current_user.id}",
        limit=settings.rate_limit_per_second,
        window_seconds=settings.rate_limit_window_seconds,
    )

    # Verify that the endpoint executed.
    get_organizations_mock.assert_awaited_once_with(
        user_id=current_user.id,
    )


@pytest.mark.asyncio
async def test_authenticated_api_request_exceeding_limit_returns_429(
    api_client: tuple[AsyncClient, AsyncMock, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that authenticated API requests exceeding the configured
    limit receive HTTP 429 Too Many Requests.
    """

    client, rate_limiter, current_user = api_client

    rate_limiter.check.return_value = RateLimitDecision(
        allowed=False,
        limit=settings.rate_limit_per_second,
        remaining=0,
        retry_after=2,
    )

    get_organizations_mock = AsyncMock(return_value=[])

    monkeypatch.setattr(
        OrganizationService,
        "get_user_organizations",
        get_organizations_mock,
    )

    response = await client.get(
        "/api/v1/organizations",
        headers={
            "Authorization": f"Bearer {TEST_ACCESS_TOKEN}",
        },
    )

    assert response.status_code == 429

    assert response.json() == {
        "error": {
            "code": "RATE_LIMIT_EXCEEDED",
            "message": "Too many requests. Please try again later.",
        }
    }

    assert response.headers["retry-after"] == "2"

    rate_limiter.check.assert_awaited_once_with(
        key=f"rate_limit:user:{current_user.id}",
        limit=settings.rate_limit_per_second,
        window_seconds=settings.rate_limit_window_seconds,
    )

    # Business logic must not execute after HTTP 429.
    get_organizations_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_authenticated_api_rate_limit_is_per_user(
    api_client: tuple[AsyncClient, AsyncMock, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that different authenticated users receive
    independent rate-limit buckets.

    The same endpoint is called by two different users.
    Their Redis keys must not be shared.
    """

    client, rate_limiter, current_user = api_client

    get_organizations_mock = AsyncMock(return_value=[])

    monkeypatch.setattr(
        OrganizationService,
        "get_user_organizations",
        get_organizations_mock,
    )

    # First user's request.
    current_user.id = USER_ID

    first_response = await client.get(
        "/api/v1/organizations",
        headers={
            "Authorization": f"Bearer {TEST_ACCESS_TOKEN}",
        },
    )

    # Second user's request.
    current_user.id = SECOND_USER_ID

    second_response = await client.get(
        "/api/v1/organizations",
        headers={
            "Authorization": f"Bearer {TEST_ACCESS_TOKEN}",
        },
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 200

    assert rate_limiter.check.await_count == 2

    first_call = rate_limiter.check.await_args_list[0]
    second_call = rate_limiter.check.await_args_list[1]

    first_key = first_call.kwargs["key"]
    second_key = second_call.kwargs["key"]

    assert first_key == f"rate_limit:user:{USER_ID}"
    assert second_key == f"rate_limit:user:{SECOND_USER_ID}"

    assert first_key != second_key

    assert get_organizations_mock.await_count == 2


@pytest.mark.asyncio
async def test_authenticated_api_rate_limiter_fails_open_when_redis_unavailable(
    api_client: tuple[AsyncClient, AsyncMock, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that authenticated API requests remain available
    when Redis is unavailable.

    PulseDesk's authenticated API limiter intentionally
    fails open.
    """

    client, rate_limiter, current_user = api_client

    rate_limiter.check.side_effect = RedisError(
        "Redis connection failed",
    )

    get_organizations_mock = AsyncMock(return_value=[])

    monkeypatch.setattr(
        OrganizationService,
        "get_user_organizations",
        get_organizations_mock,
    )

    response = await client.get(
        "/api/v1/organizations",
        headers={
            "Authorization": f"Bearer {TEST_ACCESS_TOKEN}",
        },
    )

    assert response.status_code == 200
    assert response.json() == []

    rate_limiter.check.assert_awaited_once_with(
        key=f"rate_limit:user:{current_user.id}",
        limit=settings.rate_limit_per_second,
        window_seconds=settings.rate_limit_window_seconds,
    )

    # Business logic must continue despite Redis failure.
    get_organizations_mock.assert_awaited_once_with(
        user_id=current_user.id,
    )


# ---------------------------------------------------------
# Login rate-limiting tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_login_request_exceeding_limit_returns_429(
    api_client: tuple[AsyncClient, AsyncMock, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that login requests exceeding the configured
    IP-and-email rate limit receive HTTP 429.
    """

    client, rate_limiter, _ = api_client

    rate_limiter.check.return_value = RateLimitDecision(
        allowed=False,
        limit=settings.login_rate_limit_attempts,
        remaining=0,
        retry_after=30,
    )

    login_mock = AsyncMock()

    monkeypatch.setattr(
        AuthService,
        "login",
        login_mock,
    )

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "aman@example.com",
            "password": "StrongPassword123",
        },
    )

    assert response.status_code == 429

    assert response.json() == {
        "error": {
            "code": "RATE_LIMIT_EXCEEDED",
            "message": "Too many login attempts. Please try again later.",
        }
    }

    assert response.headers["retry-after"] == "30"

    rate_limiter.check.assert_awaited_once()

    rate_limit_arguments = rate_limiter.check.await_args.kwargs

    assert rate_limit_arguments["key"].startswith("rate_limit:login:")

    assert rate_limit_arguments["key"].endswith(":aman@example.com")

    assert rate_limit_arguments["limit"] == (settings.login_rate_limit_attempts)

    assert rate_limit_arguments["window_seconds"] == (
        settings.login_rate_limit_window_seconds
    )

    # AuthService must never execute after HTTP 429.
    login_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_login_rate_limiter_fails_closed_when_redis_unavailable(
    api_client: tuple[AsyncClient, AsyncMock, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that login is blocked when Redis is unavailable.

    The login limiter intentionally fails closed to protect
    against password-guessing attacks.
    """

    client, rate_limiter, _ = api_client

    rate_limiter.check.side_effect = RedisError(
        "Redis connection failed",
    )

    login_mock = AsyncMock()

    monkeypatch.setattr(
        AuthService,
        "login",
        login_mock,
    )

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "aman@example.com",
            "password": "StrongPassword123",
        },
    )

    assert response.status_code == 503

    assert response.json() == {
        "error": {
            "code": "HTTP_ERROR",
            "message": "Login service temporarily unavailable.",
        }
    }

    rate_limiter.check.assert_awaited_once()

    # Authentication must not execute if Redis is unavailable.
    login_mock.assert_not_awaited()
