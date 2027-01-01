"""
Asynchronous API integration tests for ticket comment endpoints.

These tests exercise the real FastAPI comment routes using HTTPX
AsyncClient and ASGITransport.

TicketCommentService methods are mocked to isolate API behavior
from database operations and business logic, which are covered
by service-layer unit tests.

Database, authentication, cache, and rate-limiter dependencies
are overridden to avoid requiring external infrastructure.
"""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_cache_service,
    get_current_active_user,
    get_rate_limiter,
)
from app.api.exception_handlers import register_exception_handlers
from app.api.v1.comments import router as comments_router
from app.config import settings
from app.core.exceptions import NotFoundError
from app.core.rate_limiter import RateLimitDecision, RateLimiter
from app.db.models import User
from app.db.session import get_db_session
from app.schemas.ticket_comment import TicketCommentResponse
from app.services.cache import CacheService
from app.services.ticket_comment import TicketCommentService

# ---------------------------------------------------------
# Test constants
# ---------------------------------------------------------

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
ORGANIZATION_ID = UUID("22222222-2222-2222-2222-222222222222")
TICKET_ID = UUID("33333333-3333-3333-3333-333333333333")
COMMENT_ID = UUID("44444444-4444-4444-4444-444444444444")


# ---------------------------------------------------------
# Rate limiter fixture
# ---------------------------------------------------------


@pytest.fixture
def rate_limiter() -> AsyncMock:
    """
    Provide a mocked Redis-backed rate limiter.

    Requests are allowed by default.
    Individual tests can configure rate-limit decisions.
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
# Test application and fixtures
# ---------------------------------------------------------


@pytest_asyncio.fixture
async def api_client(
    rate_limiter: AsyncMock,
) -> AsyncGenerator[AsyncClient]:
    """
    Create an isolated asynchronous API test client.

    The actual comments router and production exception handlers
    are registered.

    Database, authentication, cache, and rate-limiter dependencies
    are overridden so tests do not require external infrastructure.

    Yields:
        AsyncClient: HTTP client used to send requests to FastAPI.
    """

    # Create an isolated application without the production lifespan.
    app = FastAPI()

    # Register production exception handlers.
    register_exception_handlers(app)

    # Register the actual comments router.
    app.include_router(
        comments_router,
        prefix="/api/v1/organizations",
    )

    # -----------------------------------------------------
    # Database dependency override
    # -----------------------------------------------------

    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        """Provide a mocked database session to API dependencies."""
        yield cast(AsyncSession, session)

    # -----------------------------------------------------
    # Authentication dependency override
    # -----------------------------------------------------

    current_user = cast(
        User,
        SimpleNamespace(
            id=USER_ID,
            is_active=True,
        ),
    )

    async def override_get_current_active_user() -> User:
        """Return the test user instead of performing JWT authentication."""
        return current_user

    # -----------------------------------------------------
    # Redis and cache dependency override
    # -----------------------------------------------------

    redis_mock = AsyncMock(spec=Redis)

    # Simulate a cache miss.
    redis_mock.get.return_value = None

    # Simulate successful cache writes.
    redis_mock.set.return_value = True

    # Simulate successful organization cache-version increments.
    redis_mock.incr.return_value = 1

    def override_get_cache_service() -> CacheService:
        """Return a cache service using the mocked Redis client."""

        return CacheService(
            cast(Redis, redis_mock),
        )

    # -----------------------------------------------------
    # Rate limiter dependency override
    # -----------------------------------------------------

    def override_get_rate_limiter() -> RateLimiter:
        """Return the mocked rate limiter."""

        return cast(RateLimiter, rate_limiter)

    # -----------------------------------------------------
    # Register dependency overrides
    # -----------------------------------------------------

    app.dependency_overrides[get_db_session] = override_get_db_session

    app.dependency_overrides[get_current_active_user] = override_get_current_active_user

    app.dependency_overrides[get_cache_service] = override_get_cache_service

    app.dependency_overrides[get_rate_limiter] = override_get_rate_limiter

    # -----------------------------------------------------
    # Create asynchronous HTTP client
    # -----------------------------------------------------

    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client

    finally:
        # Prevent dependency overrides from leaking into other tests.
        app.dependency_overrides.clear()


# ---------------------------------------------------------
# Shared test data fixtures
# ---------------------------------------------------------


@pytest.fixture
def comment_response() -> TicketCommentResponse:
    """Provide a valid ticket comment response object."""

    now = datetime.now(UTC)

    return TicketCommentResponse(
        id=COMMENT_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        author_id=USER_ID,
        body="Could you provide an update?",
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def valid_comment_payload() -> dict[str, str]:
    """Provide valid ticket comment creation data."""

    return {
        "body": "Could you provide an update?",
    }


# ---------------------------------------------------------
# POST /organizations/{organization_id}/tickets/{ticket_id}/comments
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_add_ticket_comment_success(
    api_client: AsyncClient,
    rate_limiter: AsyncMock,
    comment_response: TicketCommentResponse,
    valid_comment_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful ticket comment creation."""

    service_mock = AsyncMock(return_value=comment_response)

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json=valid_comment_payload,
    )

    assert response.status_code == 201

    assert response.json() == comment_response.model_dump(mode="json")

    service_mock.assert_awaited_once()

    call = service_mock.await_args

    assert call is not None

    call_kwargs = call.kwargs

    assert call_kwargs["actor_user_id"] == USER_ID
    assert call_kwargs["organization_id"] == ORGANIZATION_ID
    assert call_kwargs["ticket_id"] == TICKET_ID
    assert call_kwargs["comment_data"].body == ("Could you provide an update?")

    # Verify authenticated API rate limiting.
    rate_limiter.check.assert_awaited_once_with(
        key=f"rate_limit:user:{USER_ID}",
        limit=settings.rate_limit_per_second,
        window_seconds=settings.rate_limit_window_seconds,
    )


@pytest.mark.asyncio
async def test_add_ticket_comment_rate_limit_exceeded(
    api_client: AsyncClient,
    rate_limiter: AsyncMock,
    valid_comment_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that rate-limited comment creation returns HTTP 429."""

    rate_limiter.check.return_value = RateLimitDecision(
        allowed=False,
        limit=settings.rate_limit_per_second,
        remaining=0,
        retry_after=3,
    )

    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json=valid_comment_payload,
    )

    assert response.status_code == 429

    assert response.json() == {
        "error": {
            "code": "RATE_LIMIT_EXCEEDED",
            "message": "Too many requests. Please try again later.",
        }
    }

    assert response.headers["retry-after"] == "3"

    rate_limiter.check.assert_awaited_once()

    # Comment creation must not execute after HTTP 429.
    service_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_ticket_comment_rejects_empty_body(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an empty comment body returns HTTP 422."""

    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json={
            "body": "",
        },
    )

    assert response.status_code == 422

    service_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_ticket_comment_rejects_missing_body(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a missing comment body returns HTTP 422."""

    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json={},
    )

    assert response.status_code == 422
    service_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_ticket_comment_rejects_invalid_ticket_id(
    api_client: AsyncClient,
    valid_comment_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an invalid ticket UUID returns HTTP 422."""

    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/invalid-ticket-id/comments",
        json=valid_comment_payload,
    )

    assert response.status_code == 422
    service_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_ticket_comment_ticket_not_found(
    api_client: AsyncClient,
    valid_comment_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a nonexistent ticket returns HTTP 404."""

    service_mock = AsyncMock(
        side_effect=NotFoundError(
            "Ticket not found.",
            code="TICKET_NOT_FOUND",
        ),
    )

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json=valid_comment_payload,
    )

    assert response.status_code == 404

    assert response.json() == {
        "error": {
            "code": "TICKET_NOT_FOUND",
            "message": "Ticket not found.",
        }
    }

    service_mock.assert_awaited_once()


# ---------------------------------------------------------
# GET /organizations/{organization_id}/tickets/{ticket_id}/comments
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_ticket_comments_success(
    api_client: AsyncClient,
    rate_limiter: AsyncMock,
    comment_response: TicketCommentResponse,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful retrieval of ticket comments."""

    service_mock = AsyncMock(
        return_value=[comment_response],
    )

    monkeypatch.setattr(
        TicketCommentService,
        "get_comments",
        service_mock,
    )

    response = await api_client.get(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
    )

    assert response.status_code == 200

    assert response.json() == [
        comment_response.model_dump(mode="json"),
    ]

    service_mock.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
    )

    # Verify authenticated API rate limiting also applies to GET.
    rate_limiter.check.assert_awaited_once_with(
        key=f"rate_limit:user:{USER_ID}",
        limit=settings.rate_limit_per_second,
        window_seconds=settings.rate_limit_window_seconds,
    )


@pytest.mark.asyncio
async def test_get_ticket_comments_empty_list(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a ticket without comments returns an empty list."""

    service_mock = AsyncMock(return_value=[])

    monkeypatch.setattr(
        TicketCommentService,
        "get_comments",
        service_mock,
    )

    response = await api_client.get(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
    )

    assert response.status_code == 200
    assert response.json() == []

    service_mock.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
    )


@pytest.mark.asyncio
async def test_get_ticket_comments_ticket_not_found(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that retrieving comments for a nonexistent ticket returns 404."""

    service_mock = AsyncMock(
        side_effect=NotFoundError(
            "Ticket not found.",
            code="TICKET_NOT_FOUND",
        ),
    )

    monkeypatch.setattr(
        TicketCommentService,
        "get_comments",
        service_mock,
    )

    response = await api_client.get(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
    )

    assert response.status_code == 404

    assert response.json() == {
        "error": {
            "code": "TICKET_NOT_FOUND",
            "message": "Ticket not found.",
        }
    }

    service_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_ticket_comments_rejects_invalid_ticket_id(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an invalid ticket UUID returns HTTP 422."""

    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "get_comments",
        service_mock,
    )

    response = await api_client.get(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/invalid-ticket-id/comments",
    )

    assert response.status_code == 422
    service_mock.assert_not_awaited()
