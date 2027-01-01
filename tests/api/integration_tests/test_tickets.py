"""
Integration tests for ticket API endpoints.

These tests verify HTTP routing, request validation,
response serialization, dependency injection, rate limiting,
and delegation to TicketService.

TicketService is mocked so the tests do not require
external database or Redis infrastructure.
"""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_current_active_user,
    get_current_organization_member,
    get_rate_limiter,
    get_redis_client,
)
from app.api.exception_handlers import register_exception_handlers
from app.api.v1 import tickets as ticket_api
from app.config import settings
from app.core.rate_limiter import RateLimitDecision, RateLimiter
from app.db.models import (
    OrganizationMember,
    OrganizationRole,
    TicketPriority,
    TicketStatus,
    User,
)
from app.db.session import get_db_session
from app.schemas.ticket import TicketUpdate

# Fixed identifiers make requests and assertions predictable.
USER_ID = UUID("11111111-1111-1111-1111-111111111111")
ORGANIZATION_ID = UUID("22222222-2222-2222-2222-222222222222")
TICKET_ID = UUID("33333333-3333-3333-3333-333333333333")
ASSIGNEE_ID = UUID("44444444-4444-4444-4444-444444444444")


# ---------------------------------------------------------
# Test data factories
# ---------------------------------------------------------


def create_ticket_object() -> SimpleNamespace:
    """
    Create a ticket-like object for response serialization.

    TicketResponse uses from_attributes=True, so a SimpleNamespace
    is sufficient for testing the API response without a database.
    """

    now = datetime.now(UTC)

    return SimpleNamespace(
        id=TICKET_ID,
        organization_id=ORGANIZATION_ID,
        created_by=USER_ID,
        assigned_to=None,
        title="Payment issue",
        description="Payment was deducted but order was not created.",
        status=TicketStatus.OPEN,
        priority=TicketPriority.NORMAL,
        sla_policy_id=None,
        first_response_due_at=None,
        resolution_due_at=None,
        first_response_at=None,
        created_at=now,
        updated_at=now,
        resolved_at=None,
        deleted_at=None,
    )


def create_ticket_event_object() -> SimpleNamespace:
    """Create a ticket event-like object for response serialization."""

    return SimpleNamespace(
        id=uuid4(),
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        actor_id=USER_ID,
        event_type="ticket.created",
        event_metadata={},
        created_at=datetime.now(UTC),
    )


# ---------------------------------------------------------
# Rate limiter fixture
# ---------------------------------------------------------


@pytest.fixture
def rate_limiter() -> AsyncMock:
    """
    Provide a mocked Redis-backed rate limiter.

    Requests are allowed by default. Individual tests can
    override the decision to simulate an exceeded rate limit.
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
) -> AsyncGenerator[AsyncClient]:
    """
    Create an isolated FastAPI application for ticket API tests.

    Authentication, organization membership, database session,
    Redis, and rate limiter dependencies are overridden.

    The actual ticket API router, request validation, and
    production exception handlers remain active.
    """

    app = FastAPI()

    # Register the same exception handlers as the production app.
    register_exception_handlers(app)

    user = cast(
        User,
        SimpleNamespace(
            id=USER_ID,
            is_active=True,
        ),
    )

    membership = cast(
        OrganizationMember,
        SimpleNamespace(
            user_id=USER_ID,
            organization_id=ORGANIZATION_ID,
            role=OrganizationRole.CUSTOMER,
        ),
    )

    session = AsyncMock(spec=AsyncSession)

    # Simulate an empty cache. The endpoint should then use TicketService.
    redis_client = AsyncMock()
    redis_client.get.return_value = None

    async def override_current_active_user() -> User:
        """Return the authenticated test user."""
        return user

    async def override_get_current_organization_member() -> OrganizationMember:
        """Return the test user's organization membership."""
        return membership

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        """Provide a mocked asynchronous database session."""
        yield cast(AsyncSession, session)

    def override_get_redis_client() -> AsyncMock:
        """Return the mocked asynchronous Redis client."""
        return redis_client

    def override_get_rate_limiter() -> RateLimiter:
        """Return the mocked rate limiter."""
        return cast(RateLimiter, rate_limiter)

    # Override authentication.
    app.dependency_overrides[get_current_active_user] = override_current_active_user

    # Override organization membership.
    app.dependency_overrides[get_current_organization_member] = (
        override_get_current_organization_member
    )

    # Override database access.
    app.dependency_overrides[get_db_session] = override_get_db_session

    # Override Redis access used by the cache service.
    app.dependency_overrides[get_redis_client] = override_get_redis_client

    # Override the rate limiter used by the router dependency.
    app.dependency_overrides[get_rate_limiter] = override_get_rate_limiter

    app.include_router(
        ticket_api.router,
        prefix="/organizations",
    )

    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client

    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------
# Ticket service mock factory
# ---------------------------------------------------------


def configure_ticket_service(
    monkeypatch: pytest.MonkeyPatch,
) -> MagicMock:
    """
    Replace TicketService with a mocked service instance.

    Each endpoint test configures only the service method
    that its endpoint is expected to call.
    """

    service = MagicMock()

    service.create_ticket = AsyncMock()
    service.get_tickets = AsyncMock()
    service.get_ticket = AsyncMock()
    service.update_ticket = AsyncMock()
    service.change_ticket_status = AsyncMock()
    service.assign_ticket = AsyncMock()
    service.delete_ticket = AsyncMock()
    service.get_ticket_events = AsyncMock()

    service_class = MagicMock(return_value=service)

    monkeypatch.setattr(
        ticket_api,
        "TicketService",
        service_class,
    )

    return service


# ---------------------------------------------------------
# Create ticket tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_create_ticket_returns_created_ticket(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a valid request creates a ticket and returns HTTP 201."""

    service = configure_ticket_service(monkeypatch)
    ticket = create_ticket_object()

    service.create_ticket.return_value = ticket

    response = await api_client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets",
        json={
            "title": "Payment issue",
            "description": "Payment was deducted but order was not created.",
            "priority": TicketPriority.NORMAL.value,
        },
    )

    assert response.status_code == 201
    assert response.json()["id"] == str(TICKET_ID)
    assert response.json()["title"] == "Payment issue"

    service.create_ticket.assert_awaited_once()

    call_kwargs = service.create_ticket.await_args.kwargs

    assert call_kwargs["actor_user_id"] == USER_ID
    assert call_kwargs["organization_id"] == ORGANIZATION_ID
    assert call_kwargs["ticket_data"].title == "Payment issue"


@pytest.mark.asyncio
async def test_create_ticket_rejects_invalid_request(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that invalid ticket data receives HTTP 422."""

    service = configure_ticket_service(monkeypatch)

    response = await api_client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets",
        json={
            "title": "",
            "description": "A valid description.",
        },
    )

    assert response.status_code == 422
    service.create_ticket.assert_not_awaited()


# ---------------------------------------------------------
# Authenticated rate limiting tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_tickets_returns_429_when_rate_limit_exceeded(
    api_client: AsyncClient,
    rate_limiter: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that an authenticated request is rejected after
    exceeding the configured API rate limit.
    """

    # Configure the rate limiter to reject the request.
    rate_limiter.check.return_value = RateLimitDecision(
        allowed=False,
        limit=settings.rate_limit_per_second,
        remaining=0,
        retry_after=5,
    )

    service = configure_ticket_service(monkeypatch)

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/tickets",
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

    # The endpoint must not execute after the rate limit is exceeded.
    service.get_tickets.assert_not_awaited()


# ---------------------------------------------------------
# List tickets tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_tickets_returns_paginated_results(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that ticket listing returns the expected pagination data."""

    service = configure_ticket_service(monkeypatch)

    ticket = create_ticket_object()
    service.get_tickets.return_value = ([ticket], 21)

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/tickets",
        params={
            "status": TicketStatus.OPEN.value,
            "priority": TicketPriority.NORMAL.value,
            "page": 1,
            "limit": 20,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data["items"]) == 1
    assert data["total"] == 21
    assert data["page"] == 1
    assert data["limit"] == 20
    assert data["pages"] == 2

    service.get_tickets.assert_awaited_once()

    call_kwargs = service.get_tickets.await_args.kwargs

    assert call_kwargs["actor_user_id"] == USER_ID
    assert call_kwargs["organization_id"] == ORGANIZATION_ID
    assert call_kwargs["status"] == TicketStatus.OPEN
    assert call_kwargs["priority"] == TicketPriority.NORMAL
    assert call_kwargs["page"] == 1
    assert call_kwargs["limit"] == 20


@pytest.mark.asyncio
async def test_get_tickets_returns_zero_pages_when_empty(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an empty ticket collection reports zero pages."""

    service = configure_ticket_service(monkeypatch)
    service.get_tickets.return_value = ([], 0)

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/tickets",
    )

    assert response.status_code == 200

    data = response.json()

    assert data["items"] == []
    assert data["total"] == 0
    assert data["pages"] == 0


@pytest.mark.asyncio
async def test_get_tickets_rejects_invalid_pagination(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that invalid pagination parameters receive HTTP 422."""

    service = configure_ticket_service(monkeypatch)

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/tickets",
        params={
            "page": 0,
            "limit": 20,
        },
    )

    assert response.status_code == 422
    service.get_tickets.assert_not_awaited()


# ---------------------------------------------------------
# Retrieve individual ticket tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_ticket_returns_requested_ticket(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that an individual ticket can be retrieved."""

    service = configure_ticket_service(monkeypatch)

    ticket = create_ticket_object()
    service.get_ticket.return_value = ticket

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}",
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(TICKET_ID)
    assert response.json()["title"] == ticket.title

    service.get_ticket.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
    )


# ---------------------------------------------------------
# Update ticket tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_update_ticket_updates_ticket_information(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that ordinary ticket fields use update_ticket()."""

    service = configure_ticket_service(monkeypatch)

    ticket = create_ticket_object()
    ticket.title = "Updated payment issue"

    service.update_ticket.return_value = ticket

    response = await api_client.patch(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}",
        json={
            "title": "Updated payment issue",
        },
    )

    assert response.status_code == 200
    assert response.json()["title"] == "Updated payment issue"

    service.update_ticket.assert_awaited_once()

    call_kwargs = service.update_ticket.await_args.kwargs

    assert call_kwargs["actor_user_id"] == USER_ID
    assert call_kwargs["organization_id"] == ORGANIZATION_ID
    assert call_kwargs["ticket_id"] == TICKET_ID

    update_data = call_kwargs["ticket_data"]

    assert isinstance(update_data, TicketUpdate)
    assert update_data.title == "Updated payment issue"

    service.change_ticket_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_ticket_changes_status_separately(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that status updates use change_ticket_status().

    This ensures ticket lifecycle validation remains in the service layer.
    """

    service = configure_ticket_service(monkeypatch)

    ticket = create_ticket_object()
    ticket.status = TicketStatus.IN_PROGRESS

    service.change_ticket_status.return_value = ticket

    response = await api_client.patch(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}",
        json={
            "status": TicketStatus.IN_PROGRESS.value,
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == TicketStatus.IN_PROGRESS.value

    service.change_ticket_status.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        new_status=TicketStatus.IN_PROGRESS,
    )

    service.update_ticket.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {
            "title": "Updated title",
            "status": TicketStatus.IN_PROGRESS.value,
        },
        {
            "title": None,
        },
    ],
)
async def test_update_ticket_rejects_invalid_patch_request(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, object],
) -> None:
    """
    Verify that empty, mixed-operation, and explicit-null PATCH
    requests are rejected by the request schema.
    """

    service = configure_ticket_service(monkeypatch)

    response = await api_client.patch(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}",
        json=payload,
    )

    assert response.status_code == 422

    service.update_ticket.assert_not_awaited()
    service.change_ticket_status.assert_not_awaited()


# ---------------------------------------------------------
# Assign ticket tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_assign_ticket_assigns_agent(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that a ticket can be assigned to an organization agent."""

    service = configure_ticket_service(monkeypatch)

    ticket = create_ticket_object()
    ticket.assigned_to = ASSIGNEE_ID

    service.assign_ticket.return_value = ticket

    response = await api_client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/assign",
        json={
            "assigned_to": str(ASSIGNEE_ID),
        },
    )

    assert response.status_code == 200
    assert response.json()["assigned_to"] == str(ASSIGNEE_ID)

    service.assign_ticket.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        assignee_user_id=ASSIGNEE_ID,
    )


@pytest.mark.asyncio
async def test_assign_ticket_can_remove_assignment(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that passing null removes the ticket assignment."""

    service = configure_ticket_service(monkeypatch)

    ticket = create_ticket_object()
    ticket.assigned_to = None

    service.assign_ticket.return_value = ticket

    response = await api_client.post(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/assign",
        json={
            "assigned_to": None,
        },
    )

    assert response.status_code == 200
    assert response.json()["assigned_to"] is None

    service.assign_ticket.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        assignee_user_id=None,
    )


# ---------------------------------------------------------
# Delete ticket tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_ticket_returns_no_content(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that deleting a ticket returns HTTP 204."""

    service = configure_ticket_service(monkeypatch)

    response = await api_client.delete(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}",
    )

    assert response.status_code == 204
    assert response.content == b""

    service.delete_ticket.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
    )


# ---------------------------------------------------------
# Ticket event history tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_ticket_events_returns_event_history(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that ticket event history is returned correctly."""

    service = configure_ticket_service(monkeypatch)

    event = create_ticket_event_object()
    service.get_ticket_events.return_value = [event]

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/events",
    )

    assert response.status_code == 200

    events = response.json()

    assert len(events) == 1
    assert events[0]["ticket_id"] == str(TICKET_ID)
    assert events[0]["event_type"] == "ticket.created"

    service.get_ticket_events.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
    )


@pytest.mark.asyncio
async def test_get_ticket_events_returns_empty_list(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that tickets without events return an empty list."""

    service = configure_ticket_service(monkeypatch)
    service.get_ticket_events.return_value = []

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/events",
    )

    assert response.status_code == 200
    assert response.json() == []
