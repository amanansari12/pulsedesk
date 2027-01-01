"""
Integration tests for ticket tag API endpoints.

These tests exercise the real FastAPI ticket-tag routes using
FastAPI TestClient.

TicketTagService and TagService are mocked to isolate API behavior
from database operations and business logic, which are covered
by service-layer unit tests.

Database, authentication, cache, and rate-limiter dependencies are
overridden so tests do not require PostgreSQL, Redis, or Taskiq.
"""

from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.v1.tags as tags_api
from app.api.dependencies import (
    get_cache_service,
    get_current_active_user,
    get_rate_limiter,
)
from app.api.exception_handlers import register_exception_handlers
from app.config import settings
from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.rate_limiter import RateLimitDecision, RateLimiter
from app.db.session import get_db_session
from app.services.cache import CacheService

# ---------------------------------------------------------
# Test constants
# ---------------------------------------------------------

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
ORGANIZATION_ID = UUID("22222222-2222-2222-2222-222222222222")
TICKET_ID = UUID("33333333-3333-3333-3333-333333333333")
TAG_ID = UUID("44444444-4444-4444-4444-444444444444")


# ---------------------------------------------------------
# Test application factory
# ---------------------------------------------------------


def build_test_client(
    monkeypatch: pytest.MonkeyPatch,
    rate_limiter: AsyncMock | None = None,
) -> tuple[TestClient, AsyncMock, AsyncMock]:
    """
    Create an isolated test application for ticket-tag endpoints.

    The actual ticket-tag router and production exception handlers
    are registered.

    Database, authentication, cache, and rate-limiter dependencies
    are overridden. TicketTagService and TagService are mocked so that
    tests focus on HTTP behavior and request/response handling.

    Args:
        monkeypatch: Pytest monkeypatch fixture used to replace
            service constructors.
        rate_limiter: Optional mocked rate limiter. A default allowing
            limiter is created when one is not supplied.

    Returns:
        tuple:
            - TestClient for sending HTTP requests.
            - Mocked TicketTagService.
            - Mocked TagService.
    """

    app = FastAPI()
    register_exception_handlers(app)

    app.include_router(
        tags_api.router,
        prefix="/organizations",
        tags=["Ticket Tags"],
    )

    # Provide a predictable authenticated user.
    current_user = SimpleNamespace(
        id=USER_ID,
        is_active=True,
    )

    async def override_current_user() -> SimpleNamespace:
        """Return the test user instead of performing JWT authentication."""
        return current_user

    app.dependency_overrides[get_current_active_user] = override_current_user

    async def override_database_session() -> AsyncGenerator[object]:
        """Provide a placeholder database session for mocked services."""
        yield object()

    app.dependency_overrides[get_db_session] = override_database_session

    # The test application does not run the production lifespan, so
    # provide a mocked cache service instead of accessing app.state.redis.
    cache_service_mock = AsyncMock(spec=CacheService)

    def override_cache_service() -> AsyncMock:
        """Provide a mocked cache service without connecting to Redis."""
        return cache_service_mock

    app.dependency_overrides[get_cache_service] = override_cache_service

    # Supply a mocked rate limiter independently from the cache service.
    if rate_limiter is None:
        rate_limiter = AsyncMock(spec=RateLimiter)
        rate_limiter.check.return_value = RateLimitDecision(
            allowed=True,
            limit=settings.rate_limit_per_second,
            remaining=settings.rate_limit_per_second - 1,
            retry_after=0,
        )

    def override_rate_limiter() -> RateLimiter:
        """Provide the mocked authenticated API rate limiter."""
        return cast(RateLimiter, rate_limiter)

    app.dependency_overrides[get_rate_limiter] = override_rate_limiter

    # Mock TicketTagService.
    ticket_tag_service = AsyncMock()

    def mock_ticket_tag_service(
        *,
        session: object,
        cache_service: CacheService,
    ) -> AsyncMock:
        """Return the mocked TicketTagService."""
        return ticket_tag_service

    monkeypatch.setattr(
        tags_api,
        "TicketTagService",
        mock_ticket_tag_service,
    )

    # Mock TagService.
    tag_service = AsyncMock()

    def mock_tag_service(session: object) -> AsyncMock:
        """Return the mocked TagService."""
        return tag_service

    monkeypatch.setattr(
        tags_api,
        "TagService",
        mock_tag_service,
    )

    return (
        TestClient(app),
        ticket_tag_service,
        tag_service,
    )


# ---------------------------------------------------------
# Shared test fixtures
# ---------------------------------------------------------


@pytest.fixture
def tag_response() -> SimpleNamespace:
    """Return a tag-like object for response serialization."""

    return SimpleNamespace(
        id=TAG_ID,
        organization_id=ORGANIZATION_ID,
        name="bug",
    )


@pytest.fixture
def ticket_tag_association() -> SimpleNamespace:
    """Return a ticket-tag association-like object."""

    return SimpleNamespace(
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        tag_id=TAG_ID,
    )


# ---------------------------------------------------------
# Authenticated rate limiting
# ---------------------------------------------------------


def test_add_tag_to_ticket_rate_limit_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that tag mutations are rejected after the rate limit is exceeded."""

    rate_limiter = AsyncMock(spec=RateLimiter)
    rate_limiter.check.return_value = RateLimitDecision(
        allowed=False,
        limit=settings.rate_limit_per_second,
        remaining=0,
        retry_after=5,
    )

    client, ticket_tag_service, tag_service = build_test_client(
        monkeypatch,
        rate_limiter=rate_limiter,
    )

    response = client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags",
        json={"name": "bug"},
    )

    assert response.status_code == 429
    assert response.json() == {
        "error": {
            "code": "RATE_LIMIT_EXCEEDED",
            "message": "Too many requests. Please try again later.",
        }
    }
    assert response.headers["retry-after"] == "5"

    rate_limiter.check.assert_awaited_once_with(
        key=f"rate_limit:user:{USER_ID}",
        limit=settings.rate_limit_per_second,
        window_seconds=settings.rate_limit_window_seconds,
    )

    ticket_tag_service.add_tag.assert_not_awaited()
    tag_service.get_tag.assert_not_awaited()


# ---------------------------------------------------------
# ADD TAG TO TICKET
# ---------------------------------------------------------


def test_add_tag_to_ticket_success(
    monkeypatch: pytest.MonkeyPatch,
    tag_response: SimpleNamespace,
    ticket_tag_association: SimpleNamespace,
) -> None:
    """Verify that an authorized user can add a tag to a ticket."""

    client, ticket_tag_service, tag_service = build_test_client(monkeypatch)

    ticket_tag_service.add_tag.return_value = ticket_tag_association
    tag_service.get_tag.return_value = tag_response

    response = client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags",
        json={"name": "bug"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": str(TAG_ID),
        "organization_id": str(ORGANIZATION_ID),
        "name": "bug",
    }

    ticket_tag_service.add_tag.assert_awaited_once()
    add_tag_call = ticket_tag_service.add_tag.await_args
    assert add_tag_call is not None

    assert add_tag_call.kwargs["actor_user_id"] == USER_ID
    assert add_tag_call.kwargs["organization_id"] == ORGANIZATION_ID
    assert add_tag_call.kwargs["ticket_id"] == TICKET_ID
    assert add_tag_call.kwargs["tag_data"].name == "bug"

    tag_service.get_tag.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        tag_id=TAG_ID,
    )


def test_add_tag_to_ticket_invalid_empty_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an empty tag name is rejected by request validation."""

    client, ticket_tag_service, tag_service = build_test_client(monkeypatch)

    response = client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags",
        json={"name": ""},
    )

    assert response.status_code == 422
    ticket_tag_service.add_tag.assert_not_awaited()
    tag_service.get_tag.assert_not_awaited()


def test_add_tag_to_ticket_missing_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a request without a tag name is rejected."""

    client, ticket_tag_service, tag_service = build_test_client(monkeypatch)

    response = client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags",
        json={},
    )

    assert response.status_code == 422
    ticket_tag_service.add_tag.assert_not_awaited()
    tag_service.get_tag.assert_not_awaited()


def test_add_tag_to_ticket_invalid_ticket_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an invalid ticket UUID is rejected."""

    client, ticket_tag_service, tag_service = build_test_client(monkeypatch)

    response = client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/invalid-uuid/tags",
        json={"name": "bug"},
    )

    assert response.status_code == 422
    ticket_tag_service.add_tag.assert_not_awaited()
    tag_service.get_tag.assert_not_awaited()


def test_add_tag_to_ticket_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a missing ticket returns HTTP 404."""

    client, ticket_tag_service, tag_service = build_test_client(monkeypatch)

    ticket_tag_service.add_tag.side_effect = NotFoundError(
        "Ticket not found.",
        code="TICKET_NOT_FOUND",
    )

    response = client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags",
        json={"name": "bug"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TICKET_NOT_FOUND"
    tag_service.get_tag.assert_not_awaited()


def test_add_tag_to_ticket_forbidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a customer cannot manage ticket tags."""

    client, ticket_tag_service, tag_service = build_test_client(monkeypatch)

    ticket_tag_service.add_tag.side_effect = ForbiddenError(
        "You do not have permission to manage ticket tags.",
        code="TICKET_TAG_MANAGEMENT_FORBIDDEN",
    )

    response = client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags",
        json={"name": "bug"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "TICKET_TAG_MANAGEMENT_FORBIDDEN"
    tag_service.get_tag.assert_not_awaited()


# ---------------------------------------------------------
# REMOVE TAG FROM TICKET
# ---------------------------------------------------------


def test_remove_tag_from_ticket_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an authorized user can remove a ticket tag."""

    client, ticket_tag_service, _ = build_test_client(monkeypatch)

    response = client.delete(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags/{TAG_ID}",
    )

    assert response.status_code == 204
    assert response.content == b""

    ticket_tag_service.remove_tag.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        tag_id=TAG_ID,
    )


def test_remove_tag_from_ticket_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a missing ticket-tag association returns HTTP 404."""

    client, ticket_tag_service, _ = build_test_client(monkeypatch)

    ticket_tag_service.remove_tag.side_effect = NotFoundError(
        "Tag association not found for this ticket.",
        code="TICKET_TAG_NOT_FOUND",
    )

    response = client.delete(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags/{TAG_ID}",
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TICKET_TAG_NOT_FOUND"


def test_remove_tag_from_ticket_invalid_tag_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an invalid tag UUID is rejected."""

    client, ticket_tag_service, _ = build_test_client(monkeypatch)

    response = client.delete(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags/invalid-uuid",
    )

    assert response.status_code == 422
    ticket_tag_service.remove_tag.assert_not_awaited()
