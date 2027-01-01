"""
Asynchronous API integration tests for ticket comment endpoints.

These tests exercise the real FastAPI comment routes using HTTPX
AsyncClient and ASGITransport.

TicketCommentService methods are mocked to isolate API behaviour
from database operations and business logic, which are covered
by service-layer unit tests.

Database, authentication, and cache dependencies are overridden
to avoid requiring PostgreSQL, Redis, or Taskiq during API tests.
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
)
from app.api.exception_handlers import register_exception_handlers
from app.api.v1.comments import router as comments_router
from app.core.exceptions import NotFoundError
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
# Test application and fixtures
# ---------------------------------------------------------


@pytest_asyncio.fixture
async def api_client() -> AsyncGenerator[AsyncClient]:
    """
    Create an isolated asynchronous API test client.

    The actual comments router and production exception handlers
    are registered.

    Database, authentication, and cache dependencies are overridden
    so tests do not require external infrastructure.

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

    # Create a mocked asynchronous database session.
    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        """Provide a mocked database session to API dependencies."""
        yield cast(AsyncSession, session)

    # -----------------------------------------------------
    # Authentication dependency override
    # -----------------------------------------------------

    # Provide a predictable authenticated user.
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

    # Keep the object typed as AsyncMock while configuring it.
    # Casting it to Redis here would cause Pylance to interpret
    # methods such as get() as real Redis methods.
    redis_mock = AsyncMock(spec=Redis)

    # Simulate a cache miss.
    redis_mock.get.return_value = None

    # Simulate successful cache writes.
    redis_mock.set.return_value = True

    # Simulate successful organization cache-version increments.
    redis_mock.incr.return_value = 1

    # Provide a CacheService backed by mocked Redis.
    def override_get_cache_service() -> CacheService:
        """Return a cache service using the mocked Redis client."""

        return CacheService(
            cast(Redis, redis_mock),
        )

    # -----------------------------------------------------
    # Register dependency overrides
    # -----------------------------------------------------

    app.dependency_overrides[get_db_session] = override_get_db_session

    app.dependency_overrides[get_current_active_user] = override_get_current_active_user

    app.dependency_overrides[get_cache_service] = override_get_cache_service

    # -----------------------------------------------------
    # Create asynchronous HTTP client
    # -----------------------------------------------------

    # ASGITransport sends requests directly to the FastAPI app.
    # It does not automatically run the application's lifespan.
    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client

    finally:
        # Remove dependency overrides to prevent them from
        # leaking into other tests.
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
    comment_response: TicketCommentResponse,
    valid_comment_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful ticket comment creation."""

    # Arrange
    service_mock = AsyncMock(return_value=comment_response)

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    # Act
    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json=valid_comment_payload,
    )

    # Assert
    assert response.status_code == 201

    assert response.json() == comment_response.model_dump(mode="json")

    service_mock.assert_awaited_once()

    # Retrieve the recorded service call.
    call = service_mock.await_args

    assert call is not None

    # Verify the arguments passed to the service.
    call_kwargs = call.kwargs

    assert call_kwargs["actor_user_id"] == USER_ID
    assert call_kwargs["organization_id"] == ORGANIZATION_ID
    assert call_kwargs["ticket_id"] == TICKET_ID
    assert call_kwargs["comment_data"].body == "Could you provide an update?"


@pytest.mark.asyncio
async def test_add_ticket_comment_rejects_empty_body(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an empty comment body returns HTTP 422."""

    # Arrange
    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    # Act
    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json={
            "body": "",
        },
    )

    # Assert
    assert response.status_code == 422

    # FastAPI should reject invalid input before calling the service.
    service_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_ticket_comment_rejects_missing_body(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a missing comment body returns HTTP 422."""

    # Arrange
    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    # Act
    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json={},
    )

    # Assert
    assert response.status_code == 422
    service_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_ticket_comment_rejects_invalid_ticket_id(
    api_client: AsyncClient,
    valid_comment_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an invalid ticket UUID returns HTTP 422."""

    # Arrange
    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "add_comment",
        service_mock,
    )

    # Act
    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/invalid-ticket-id/comments",
        json=valid_comment_payload,
    )

    # Assert
    assert response.status_code == 422
    service_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_ticket_comment_ticket_not_found(
    api_client: AsyncClient,
    valid_comment_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a nonexistent ticket returns HTTP 404."""

    # Arrange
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

    # Act
    response = await api_client.post(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
        json=valid_comment_payload,
    )

    # Assert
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
    comment_response: TicketCommentResponse,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful retrieval of ticket comments."""

    # Arrange
    service_mock = AsyncMock(
        return_value=[comment_response],
    )

    monkeypatch.setattr(
        TicketCommentService,
        "get_comments",
        service_mock,
    )

    # Act
    response = await api_client.get(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
    )

    # Assert
    assert response.status_code == 200

    assert response.json() == [comment_response.model_dump(mode="json")]

    service_mock.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
    )


@pytest.mark.asyncio
async def test_get_ticket_comments_empty_list(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a ticket without comments returns an empty list."""

    # Arrange
    service_mock = AsyncMock(return_value=[])

    monkeypatch.setattr(
        TicketCommentService,
        "get_comments",
        service_mock,
    )

    # Act
    response = await api_client.get(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
    )

    # Assert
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

    # Arrange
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

    # Act
    response = await api_client.get(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/comments",
    )

    # Assert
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

    # Arrange
    service_mock = AsyncMock()

    monkeypatch.setattr(
        TicketCommentService,
        "get_comments",
        service_mock,
    )

    # Act
    response = await api_client.get(
        f"/api/v1/organizations/{ORGANIZATION_ID}/tickets/invalid-ticket-id/comments",
    )

    # Assert
    assert response.status_code == 422
    service_mock.assert_not_awaited()
