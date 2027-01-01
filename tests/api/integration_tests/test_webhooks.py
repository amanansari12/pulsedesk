"""
Integration tests for the webhook API.

These tests exercise the real FastAPI webhook routes using HTTPX
AsyncClient and ASGITransport.

WebhookService methods are mocked to isolate API behavior from
database operations and business logic, which are tested separately
at the service layer.

The authenticated Redis-backed rate limiter is also tested
through its FastAPI dependency.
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
from sqlalchemy.ext.asyncio import AsyncSession

import app.api.v1.webhooks as webhooks_api
from app.api.dependencies import get_current_active_user, get_rate_limiter
from app.api.exception_handlers import register_exception_handlers
from app.config import settings
from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.rate_limiter import RateLimitDecision, RateLimiter
from app.db.models import User
from app.db.session import get_db_session

# ---------------------------------------------------------
# Test constants
# ---------------------------------------------------------

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
ORGANIZATION_ID = UUID("22222222-2222-2222-2222-222222222222")
WEBHOOK_ID = UUID("33333333-3333-3333-3333-333333333333")
DELIVERY_ID = UUID("44444444-4444-4444-4444-444444444444")
TICKET_EVENT_ID = UUID("55555555-5555-5555-5555-555555555555")

BASE_URL = f"/api/v1/organizations/{ORGANIZATION_ID}/webhooks"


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
# Test application and fixtures
# ---------------------------------------------------------


@pytest_asyncio.fixture
async def api_client(
    rate_limiter: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[tuple[AsyncClient, AsyncMock]]:
    """
    Create an isolated asynchronous API test client.

    The real webhook router and exception handlers are registered.
    Authentication, database, and rate-limiter dependencies are
    overridden.

    WebhookService is replaced with an AsyncMock-backed instance
    so these tests do not require external infrastructure.

    Yields:
        tuple[AsyncClient, AsyncMock]:
            The HTTP client and mocked webhook service.
    """

    app = FastAPI()

    register_exception_handlers(app)

    app.include_router(
        webhooks_api.router,
        prefix="/api/v1/organizations",
    )

    # Provide a predictable authenticated user.
    current_user = cast(
        User,
        SimpleNamespace(
            id=USER_ID,
            is_active=True,
        ),
    )

    async def override_current_user() -> User:
        """Return the test user instead of performing JWT authentication."""
        return current_user

    # Provide a mocked asynchronous database session.
    session = AsyncMock(spec=AsyncSession)

    async def override_database_session() -> AsyncGenerator[AsyncSession]:
        """Provide the mocked session to API dependencies."""
        yield cast(AsyncSession, session)

    def override_get_rate_limiter() -> RateLimiter:
        """Return the mocked rate limiter."""
        return cast(RateLimiter, rate_limiter)

    # Replace WebhookService with a mock-backed instance.
    webhook_service = AsyncMock()

    monkeypatch.setattr(
        webhooks_api,
        "WebhookService",
        lambda session, job_dispatcher: webhook_service,
    )

    # Register dependency overrides.
    app.dependency_overrides[get_current_active_user] = override_current_user

    app.dependency_overrides[get_db_session] = override_database_session

    app.dependency_overrides[get_rate_limiter] = override_get_rate_limiter

    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client, webhook_service

    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def webhook_response() -> SimpleNamespace:
    """Return a webhook endpoint-like object for response serialization."""

    now = datetime.now(UTC)

    return SimpleNamespace(
        id=WEBHOOK_ID,
        organization_id=ORGANIZATION_ID,
        url="https://hooks.example.com/webhook",
        event_types=["ticket.created", "ticket.resolved"],
        is_active=True,
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def delivery_response() -> SimpleNamespace:
    """Return a webhook delivery-like object for response serialization."""

    now = datetime.now(UTC)

    return SimpleNamespace(
        id=DELIVERY_ID,
        organization_id=ORGANIZATION_ID,
        webhook_endpoint_id=WEBHOOK_ID,
        ticket_event_id=TICKET_EVENT_ID,
        status="failed",
        attempt_count=3,
        next_attempt_at=None,
        last_attempt_at=now,
        delivered_at=None,
        last_status_code=500,
        last_error="Remote server returned HTTP 500.",
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def valid_webhook_payload() -> dict[str, object]:
    """Return valid webhook endpoint creation data."""

    return {
        "url": "https://hooks.example.com/webhook",
        "event_types": [
            "ticket.created",
            "ticket.resolved",
        ],
    }


# ---------------------------------------------------------
# Authenticated rate limiting
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_webhook_request_returns_429_when_rate_limit_exceeded(
    api_client: tuple[AsyncClient, AsyncMock],
    rate_limiter: AsyncMock,
) -> None:
    """
    Verify that webhook requests are rejected when the
    authenticated API rate limit has been exceeded.
    """

    client, webhook_service = api_client

    rate_limiter.check.return_value = RateLimitDecision(
        allowed=False,
        limit=settings.rate_limit_per_second,
        remaining=0,
        retry_after=5,
    )

    response = await client.get(BASE_URL)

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

    # The endpoint service must not run after rate-limit rejection.
    webhook_service.get_webhooks.assert_not_awaited()


# ---------------------------------------------------------
# POST /organizations/{organization_id}/webhooks
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_create_webhook_success(
    api_client: tuple[AsyncClient, AsyncMock],
    webhook_response: SimpleNamespace,
    valid_webhook_payload: dict[str, object],
) -> None:
    """Verify successful webhook endpoint creation."""

    client, webhook_service = api_client

    webhook_service.create_webhook.return_value = (
        webhook_response,
        "one-time-signing-secret",
    )

    response = await client.post(
        BASE_URL,
        json=valid_webhook_payload,
    )

    assert response.status_code == 201

    body = response.json()

    assert body["endpoint"]["id"] == str(WEBHOOK_ID)
    assert body["endpoint"]["organization_id"] == str(ORGANIZATION_ID)
    assert body["endpoint"]["url"] == webhook_response.url
    assert body["endpoint"]["event_types"] == [
        "ticket.created",
        "ticket.resolved",
    ]
    assert body["secret"] == "one-time-signing-secret"

    webhook_service.create_webhook.assert_awaited_once()

    call = webhook_service.create_webhook.await_args
    assert call is not None

    assert call.kwargs["actor_user_id"] == USER_ID
    assert call.kwargs["organization_id"] == ORGANIZATION_ID
    assert call.kwargs["webhook_data"].event_types == [
        "ticket.created",
        "ticket.resolved",
    ]


@pytest.mark.asyncio
async def test_create_webhook_rejects_missing_url(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify that a missing webhook URL returns HTTP 422."""

    client, webhook_service = api_client

    response = await client.post(
        BASE_URL,
        json={"event_types": ["ticket.created"]},
    )

    assert response.status_code == 422
    webhook_service.create_webhook.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_webhook_rejects_empty_event_types(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify that an empty event type list returns HTTP 422."""

    client, webhook_service = api_client

    response = await client.post(
        BASE_URL,
        json={
            "url": "https://hooks.example.com/webhook",
            "event_types": [],
        },
    )

    assert response.status_code == 422
    webhook_service.create_webhook.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_webhook_forbidden(
    api_client: tuple[AsyncClient, AsyncMock],
    valid_webhook_payload: dict[str, object],
) -> None:
    """Verify that service authorization errors become HTTP 403."""

    client, webhook_service = api_client

    webhook_service.create_webhook.side_effect = ForbiddenError(
        "Only organization administrators can manage webhooks.",
        code="ADMIN_REQUIRED",
    )

    response = await client.post(
        BASE_URL,
        json=valid_webhook_payload,
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ADMIN_REQUIRED"

    webhook_service.create_webhook.assert_awaited_once()


# ---------------------------------------------------------
# GET /organizations/{organization_id}/webhooks
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_webhooks_success(
    api_client: tuple[AsyncClient, AsyncMock],
    webhook_response: SimpleNamespace,
) -> None:
    """Verify successful retrieval of organization webhooks."""

    client, webhook_service = api_client

    webhook_service.get_webhooks.return_value = [webhook_response]

    response = await client.get(BASE_URL)

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == str(WEBHOOK_ID)
    assert response.json()[0]["organization_id"] == str(ORGANIZATION_ID)

    webhook_service.get_webhooks.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
    )


@pytest.mark.asyncio
async def test_get_webhooks_returns_empty_list(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify that an organization without webhooks gets an empty list."""

    client, webhook_service = api_client

    webhook_service.get_webhooks.return_value = []

    response = await client.get(BASE_URL)

    assert response.status_code == 200
    assert response.json() == []

    webhook_service.get_webhooks.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
    )


# ---------------------------------------------------------
# PATCH /organizations/{organization_id}/webhooks/{webhook_id}
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_update_webhook_success(
    api_client: tuple[AsyncClient, AsyncMock],
    webhook_response: SimpleNamespace,
) -> None:
    """Verify successful webhook endpoint update."""

    client, webhook_service = api_client

    webhook_service.update_webhook.return_value = webhook_response

    response = await client.patch(
        f"{BASE_URL}/{WEBHOOK_ID}",
        json={"is_active": False},
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(WEBHOOK_ID)

    webhook_service.update_webhook.assert_awaited_once()

    call = webhook_service.update_webhook.await_args
    assert call is not None

    assert call.kwargs["actor_user_id"] == USER_ID
    assert call.kwargs["organization_id"] == ORGANIZATION_ID
    assert call.kwargs["webhook_id"] == WEBHOOK_ID
    assert call.kwargs["webhook_data"].is_active is False


@pytest.mark.asyncio
async def test_update_webhook_rejects_empty_update(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify that an empty update body returns HTTP 422."""

    client, webhook_service = api_client

    response = await client.patch(
        f"{BASE_URL}/{WEBHOOK_ID}",
        json={},
    )

    assert response.status_code == 422
    webhook_service.update_webhook.assert_not_awaited()


# ---------------------------------------------------------
# DELETE /organizations/{organization_id}/webhooks/{webhook_id}
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_webhook_success(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify successful webhook endpoint deactivation."""

    client, webhook_service = api_client

    response = await client.delete(
        f"{BASE_URL}/{WEBHOOK_ID}",
    )

    assert response.status_code == 204
    assert response.content == b""

    webhook_service.delete_webhook.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        webhook_id=WEBHOOK_ID,
    )


# ---------------------------------------------------------
# GET /organizations/{organization_id}/webhooks/{webhook_id}/deliveries
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_webhook_deliveries_success(
    api_client: tuple[AsyncClient, AsyncMock],
    delivery_response: SimpleNamespace,
) -> None:
    """Verify successful retrieval of webhook delivery history."""

    client, webhook_service = api_client

    webhook_service.get_deliveries.return_value = [delivery_response]

    response = await client.get(
        f"{BASE_URL}/{WEBHOOK_ID}/deliveries",
        params={"status": "failed"},
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == str(DELIVERY_ID)
    assert response.json()[0]["status"] == "failed"

    webhook_service.get_deliveries.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        webhook_id=WEBHOOK_ID,
        status="failed",
    )


@pytest.mark.asyncio
async def test_get_webhook_deliveries_rejects_invalid_status(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify that an unsupported delivery status returns HTTP 422."""

    client, webhook_service = api_client

    response = await client.get(
        f"{BASE_URL}/{WEBHOOK_ID}/deliveries",
        params={"status": "unknown"},
    )

    assert response.status_code == 422
    webhook_service.get_deliveries.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_webhook_deliveries_webhook_not_found(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify that a missing webhook endpoint returns HTTP 404."""

    client, webhook_service = api_client

    webhook_service.get_deliveries.side_effect = NotFoundError(
        "Webhook endpoint not found.",
        code="WEBHOOK_NOT_FOUND",
    )

    response = await client.get(
        f"{BASE_URL}/{WEBHOOK_ID}/deliveries",
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "WEBHOOK_NOT_FOUND"


# ---------------------------------------------------------
# POST /organizations/{organization_id}/webhooks/{webhook_id}
#      /deliveries/{delivery_id}/retry
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_retry_webhook_delivery_success(
    api_client: tuple[AsyncClient, AsyncMock],
    delivery_response: SimpleNamespace,
) -> None:
    """Verify successful manual retry request."""

    client, webhook_service = api_client

    delivery_response.status = "pending"
    delivery_response.last_error = None
    delivery_response.last_status_code = None

    webhook_service.retry_delivery.return_value = delivery_response

    response = await client.post(
        f"{BASE_URL}/{WEBHOOK_ID}/deliveries/{DELIVERY_ID}/retry",
    )

    assert response.status_code == 202
    assert response.json()["id"] == str(DELIVERY_ID)
    assert response.json()["status"] == "pending"

    webhook_service.retry_delivery.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        webhook_id=WEBHOOK_ID,
        delivery_id=DELIVERY_ID,
    )


@pytest.mark.asyncio
async def test_retry_webhook_delivery_not_found(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify that a missing delivery returns HTTP 404."""

    client, webhook_service = api_client

    webhook_service.retry_delivery.side_effect = NotFoundError(
        "Webhook delivery not found.",
        code="WEBHOOK_DELIVERY_NOT_FOUND",
    )

    response = await client.post(
        f"{BASE_URL}/{WEBHOOK_ID}/deliveries/{DELIVERY_ID}/retry",
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "WEBHOOK_DELIVERY_NOT_FOUND"


@pytest.mark.asyncio
async def test_retry_webhook_delivery_forbidden(
    api_client: tuple[AsyncClient, AsyncMock],
) -> None:
    """Verify that a non-admin retry attempt returns HTTP 403."""

    client, webhook_service = api_client

    webhook_service.retry_delivery.side_effect = ForbiddenError(
        "Only organization administrators can manage webhooks.",
        code="ADMIN_REQUIRED",
    )

    response = await client.post(
        f"{BASE_URL}/{WEBHOOK_ID}/deliveries/{DELIVERY_ID}/retry",
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ADMIN_REQUIRED"
