"""
Integration tests for SLA policy API endpoints.

These tests verify:
- Retrieving all SLA policies for an organization.
- Partially updating an SLA policy.
- Correct handling of invalid request data.
- Correct delegation from API endpoints to SLAService.

Authentication and database dependencies are overridden to keep
these tests independent of external infrastructure.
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

from app.api.dependencies import get_current_active_user
from app.api.v1.sla import router as sla_router
from app.db.models import User
from app.db.models.ticket import TicketPriority
from app.db.session import get_db_session
from app.schemas.sla_policy import SLAPolicyUpdate
from app.services.sla import SLAService

# Fixed UUIDs make requests and assertions predictable.
USER_ID = UUID("11111111-1111-1111-1111-111111111111")
ORGANIZATION_ID = UUID("22222222-2222-2222-2222-222222222222")
HIGH_POLICY_ID = UUID("33333333-3333-3333-3333-333333333333")
NORMAL_POLICY_ID = UUID("44444444-4444-4444-4444-444444444444")


def create_policy(
    *,
    policy_id: UUID,
    priority: TicketPriority,
    first_response_minutes: int,
    resolution_minutes: int,
) -> SimpleNamespace:
    """
    Create a lightweight SLA policy object for API response tests.

    The returned object contains the attributes required by
    SLAPolicyResponse and behaves like a SQLAlchemy model instance
    for Pydantic's from_attributes validation.
    """

    now = datetime.now(UTC)

    return SimpleNamespace(
        id=policy_id,
        organization_id=ORGANIZATION_ID,
        priority=priority,
        first_response_minutes=first_response_minutes,
        resolution_minutes=resolution_minutes,
        created_at=now,
        updated_at=now,
    )


@pytest_asyncio.fixture
async def api_client() -> AsyncGenerator[AsyncClient]:
    """
    Create an isolated FastAPI application for SLA API tests.

    Authentication and database dependencies are overridden.
    The actual SLA router is included so requests pass through
    FastAPI's routing and request-validation mechanisms.
    """

    app = FastAPI()

    # Mock database session. Service methods are mocked in each test.
    session = AsyncMock(spec=AsyncSession)

    # Provide a lightweight authenticated user.
    current_user = cast(
        User,
        SimpleNamespace(
            id=USER_ID,
            is_active=True,
        ),
    )

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        """Provide the mocked database session."""
        yield cast(AsyncSession, session)

    async def override_get_current_active_user() -> User:
        """Provide the authenticated test user."""
        return current_user

    # Override dependencies without changing production code.
    app.dependency_overrides[get_db_session] = override_get_db_session
    app.dependency_overrides[get_current_active_user] = override_get_current_active_user

    # Register the actual SLA API router.
    app.include_router(
        sla_router,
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
        # Avoid dependency overrides leaking into other tests.
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_get_sla_policies(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that the GET endpoint returns all organization SLA policies.
    """

    policies = [
        create_policy(
            policy_id=HIGH_POLICY_ID,
            priority=TicketPriority.HIGH,
            first_response_minutes=30,
            resolution_minutes=240,
        ),
        create_policy(
            policy_id=NORMAL_POLICY_ID,
            priority=TicketPriority.NORMAL,
            first_response_minutes=120,
            resolution_minutes=1440,
        ),
    ]

    # Mock the service method called by the GET endpoint.
    get_policies_mock = AsyncMock(return_value=policies)

    monkeypatch.setattr(
        SLAService,
        "get_sla_policies",
        get_policies_mock,
    )

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/sla-policies",
    )

    assert response.status_code == 200

    response_data = response.json()

    assert len(response_data) == 2

    assert response_data[0]["priority"] == TicketPriority.HIGH.value
    assert response_data[0]["first_response_minutes"] == 30
    assert response_data[0]["resolution_minutes"] == 240

    assert response_data[1]["priority"] == TicketPriority.NORMAL.value
    assert response_data[1]["first_response_minutes"] == 120
    assert response_data[1]["resolution_minutes"] == 1440

    get_policies_mock.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
    )


@pytest.mark.asyncio
async def test_update_sla_policy_with_both_fields(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that the PATCH endpoint updates both SLA policy fields.
    """

    updated_policy = create_policy(
        policy_id=HIGH_POLICY_ID,
        priority=TicketPriority.HIGH,
        first_response_minutes=45,
        resolution_minutes=300,
    )

    update_policy_mock = AsyncMock(return_value=updated_policy)

    monkeypatch.setattr(
        SLAService,
        "update_sla_policy",
        update_policy_mock,
    )

    response = await api_client.patch(
        (f"/organizations/{ORGANIZATION_ID}/sla-policies/{TicketPriority.HIGH.value}"),
        json={
            "first_response_minutes": 45,
            "resolution_minutes": 300,
        },
    )

    assert response.status_code == 200

    response_data = response.json()

    assert response_data["priority"] == TicketPriority.HIGH.value
    assert response_data["first_response_minutes"] == 45
    assert response_data["resolution_minutes"] == 300

    update_policy_mock.assert_awaited_once()

    # Retrieve the arguments passed to the awaited mock.
    await_call = update_policy_mock.await_args

    # Ensure the mock was actually awaited before accessing its arguments.
    assert await_call is not None

    # Extract the keyword arguments.
    call_kwargs = await_call.kwargs

    assert call_kwargs["actor_user_id"] == USER_ID
    assert call_kwargs["organization_id"] == ORGANIZATION_ID
    assert call_kwargs["priority"] == TicketPriority.HIGH

    assert isinstance(
        call_kwargs["policy_data"],
        SLAPolicyUpdate,
    )

    assert call_kwargs["policy_data"].first_response_minutes == 45
    assert call_kwargs["policy_data"].resolution_minutes == 300


@pytest.mark.asyncio
async def test_update_sla_policy_with_one_field(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that PATCH accepts a request containing only one field.

    The service is responsible for preserving the field that was
    not included in the request.
    """

    updated_policy = create_policy(
        policy_id=HIGH_POLICY_ID,
        priority=TicketPriority.HIGH,
        first_response_minutes=60,
        resolution_minutes=240,
    )

    update_policy_mock = AsyncMock(return_value=updated_policy)

    monkeypatch.setattr(
        SLAService,
        "update_sla_policy",
        update_policy_mock,
    )

    response = await api_client.patch(
        (f"/organizations/{ORGANIZATION_ID}/sla-policies/{TicketPriority.HIGH.value}"),
        json={
            "first_response_minutes": 60,
        },
    )

    assert response.status_code == 200

    response_data = response.json()

    assert response_data["first_response_minutes"] == 60
    assert response_data["resolution_minutes"] == 240

    update_policy_mock.assert_awaited_once()

    await_call = update_policy_mock.await_args

    assert await_call is not None

    policy_data = await_call.kwargs["policy_data"]

    assert policy_data.first_response_minutes == 60
    assert policy_data.resolution_minutes is None


@pytest.mark.asyncio
async def test_update_sla_policy_rejects_invalid_priority(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that an unsupported ticket priority returns HTTP 422.

    FastAPI validates the TicketPriority path parameter before
    executing the endpoint.
    """

    update_policy_mock = AsyncMock()

    monkeypatch.setattr(
        SLAService,
        "update_sla_policy",
        update_policy_mock,
    )

    response = await api_client.patch(
        f"/organizations/{ORGANIZATION_ID}/sla-policies/urgent",
        json={
            "first_response_minutes": 45,
        },
    )

    assert response.status_code == 422

    # The endpoint must not execute when path validation fails.
    update_policy_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_sla_policy_rejects_empty_body(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that PATCH rejects an empty JSON object.

    SLAPolicyUpdate requires at least one field to be provided.
    """

    update_policy_mock = AsyncMock()

    monkeypatch.setattr(
        SLAService,
        "update_sla_policy",
        update_policy_mock,
    )

    response = await api_client.patch(
        (f"/organizations/{ORGANIZATION_ID}/sla-policies/{TicketPriority.HIGH.value}"),
        json={},
    )

    assert response.status_code == 422

    update_policy_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_sla_policy_rejects_zero_minutes(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that SLA durations must be positive integers.
    """

    update_policy_mock = AsyncMock()

    monkeypatch.setattr(
        SLAService,
        "update_sla_policy",
        update_policy_mock,
    )

    response = await api_client.patch(
        (f"/organizations/{ORGANIZATION_ID}/sla-policies/{TicketPriority.HIGH.value}"),
        json={
            "first_response_minutes": 0,
        },
    )

    assert response.status_code == 422

    update_policy_mock.assert_not_awaited()
