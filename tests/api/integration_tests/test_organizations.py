"""
Asynchronous API integration tests for organization endpoints.

These tests exercise the real FastAPI organization routes using
HTTPX AsyncClient and ASGITransport.

The database session and service methods are mocked so that these
tests focus on HTTP behavior, dependency injection, request
validation, response serialization, and exception handling.

Organization and membership business logic is tested separately
in the service-layer unit tests.

The Redis-backed authenticated API rate limiter is also mocked
through its FastAPI dependency.
"""

from collections.abc import AsyncGenerator, Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_active_user, get_rate_limiter
from app.api.exception_handlers import register_exception_handlers
from app.api.v1.router import api_router
from app.config import settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.rate_limiter import RateLimitDecision, RateLimiter
from app.db.models import OrganizationRole
from app.db.session import get_db_session
from app.services.organization import OrganizationService
from app.services.organization_member import OrganizationMemberService


def get_awaited_kwargs(mock: AsyncMock) -> Mapping[str, Any]:
    """Return keyword arguments from an awaited mock call."""

    awaited_call = mock.await_args
    assert awaited_call is not None, "Expected the mock to have been awaited."
    return awaited_call.kwargs


# ---------------------------------------------------------
# Rate limiter fixture
# ---------------------------------------------------------


@pytest.fixture
def rate_limiter() -> AsyncMock:
    """
    Provide a mocked Redis-backed rate limiter.

    Requests are allowed by default.
    Individual tests can override the rate-limit decision.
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
) -> AsyncGenerator[tuple[AsyncClient, AsyncMock]]:
    """
    Create an isolated asynchronous API test client.

    The real API routes and exception handlers are registered.
    Database, authentication, and rate-limiter dependencies
    are overridden.

    Yields:
        tuple[AsyncClient, AsyncMock]:
            The HTTP client and mocked database session.
    """

    app = FastAPI()

    # Register production exception handlers and API routes.
    register_exception_handlers(app)
    app.include_router(api_router)

    # Mock asynchronous database session.
    session = AsyncMock(spec=AsyncSession)

    # Provide a predictable authenticated user.
    current_user = SimpleNamespace(
        id=uuid4(),
        is_active=True,
    )

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        """Provide a mocked database session."""
        yield cast(AsyncSession, session)

    async def override_get_current_active_user() -> Any:
        """Provide a predictable authenticated active user."""
        return current_user

    def override_get_rate_limiter() -> RateLimiter:
        """Provide the mocked Redis-backed rate limiter."""
        return cast(RateLimiter, rate_limiter)

    # Register database dependency override.
    app.dependency_overrides[get_db_session] = override_get_db_session

    # Register authentication dependency override.
    app.dependency_overrides[get_current_active_user] = override_get_current_active_user

    # Register rate limiter dependency override.
    app.dependency_overrides[get_rate_limiter] = override_get_rate_limiter

    # Create asynchronous HTTP client.
    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client, session

    finally:
        # Prevent dependency overrides from leaking between tests.
        app.dependency_overrides.clear()


# ---------------------------------------------------------
# Shared test data fixtures
# ---------------------------------------------------------


@pytest.fixture
def organization_id() -> UUID:
    """Provide a predictable organization ID."""
    return uuid4()


@pytest.fixture
def member_user_id() -> UUID:
    """Provide a predictable organization member user ID."""
    return uuid4()


@pytest.fixture
def organization_data(
    organization_id: UUID,
) -> SimpleNamespace:
    """Provide an organization-like object for response serialization."""

    now = datetime.now(UTC)

    return SimpleNamespace(
        id=organization_id,
        name="PulseDesk Technologies",
        slug="pulsedesk-technologies",
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def membership_data(
    organization_id: UUID,
    member_user_id: UUID,
) -> SimpleNamespace:
    """Provide a membership-like object for response serialization."""

    return SimpleNamespace(
        id=uuid4(),
        organization_id=organization_id,
        user_id=member_user_id,
        role=OrganizationRole.AGENT,
        created_at=datetime.now(UTC),
    )


@pytest.fixture
def valid_organization_payload() -> dict[str, str]:
    """Provide valid organization creation data."""

    return {
        "name": "PulseDesk Technologies",
        "slug": "pulsedesk-technologies",
    }


# ---------------------------------------------------------
# POST /api/v1/organizations
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_create_organization_success(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_data: SimpleNamespace,
    valid_organization_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify successful organization creation."""

    client, _ = api_client

    create_mock = AsyncMock(return_value=organization_data)

    monkeypatch.setattr(
        OrganizationService,
        "create_organization",
        create_mock,
    )

    response = await client.post(
        "/api/v1/organizations",
        json=valid_organization_payload,
    )

    assert response.status_code == 201

    body = response.json()

    assert body["id"] == str(organization_data.id)
    assert body["name"] == "PulseDesk Technologies"
    assert body["slug"] == "pulsedesk-technologies"
    assert "created_at" in body
    assert "updated_at" in body

    create_mock.assert_awaited_once()

    received_user_id = get_awaited_kwargs(create_mock)["user_id"]
    received_data = get_awaited_kwargs(create_mock)["organization_data"]

    assert received_user_id is not None
    assert received_data.name == "PulseDesk Technologies"
    assert received_data.slug == "pulsedesk-technologies"


@pytest.mark.asyncio
async def test_create_organization_rate_limit_exceeded(
    api_client: tuple[AsyncClient, AsyncMock],
    rate_limiter: AsyncMock,
    valid_organization_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that organization creation is rejected when
    the authenticated API rate limit is exceeded.
    """

    client, _ = api_client

    # Simulate an exceeded rate limit.
    rate_limiter.check.return_value = RateLimitDecision(
        allowed=False,
        limit=settings.rate_limit_per_second,
        remaining=0,
        retry_after=5,
    )

    # Organization service must not execute.
    create_mock = AsyncMock()

    monkeypatch.setattr(
        OrganizationService,
        "create_organization",
        create_mock,
    )

    response = await client.post(
        "/api/v1/organizations",
        json=valid_organization_payload,
    )

    # Verify HTTP 429 response.
    assert response.status_code == 429

    assert response.json() == {
        "error": {
            "code": "RATE_LIMIT_EXCEEDED",
            "message": "Too many requests. Please try again later.",
        }
    }

    # Verify Retry-After header.
    assert response.headers["retry-after"] == "5"

    # Verify the rate limiter was invoked.
    rate_limiter.check.assert_awaited_once()

    rate_limit_arguments = get_awaited_kwargs(rate_limiter.check)

    assert rate_limit_arguments["key"].startswith("rate_limit:user:")

    assert rate_limit_arguments["limit"] == (settings.rate_limit_per_second)

    assert rate_limit_arguments["window_seconds"] == (
        settings.rate_limit_window_seconds
    )

    # Organization creation must not execute after HTTP 429.
    create_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_organization_rejects_duplicate_slug(
    api_client: tuple[AsyncClient, AsyncMock],
    valid_organization_payload: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify duplicate organization slugs return HTTP 409."""

    client, _ = api_client

    create_mock = AsyncMock(
        side_effect=ConflictError(
            "An organization with this slug already exists.",
            code="ORGANIZATION_SLUG_ALREADY_EXISTS",
        ),
    )

    monkeypatch.setattr(
        OrganizationService,
        "create_organization",
        create_mock,
    )

    response = await client.post(
        "/api/v1/organizations",
        json=valid_organization_payload,
    )

    assert response.status_code == 409
    create_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_organization_rejects_invalid_payload(
    api_client: tuple[AsyncClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify invalid organization data returns HTTP 422."""

    client, _ = api_client

    create_mock = AsyncMock()

    monkeypatch.setattr(
        OrganizationService,
        "create_organization",
        create_mock,
    )

    response = await client.post(
        "/api/v1/organizations",
        json={
            "name": "",
            "slug": "Invalid Slug!",
        },
    )

    assert response.status_code == 422
    create_mock.assert_not_awaited()


# ---------------------------------------------------------
# GET /api/v1/organizations
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_user_organizations_success(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_data: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the current user's organizations are returned."""

    client, _ = api_client

    get_organizations_mock = AsyncMock(
        return_value=[organization_data],
    )

    monkeypatch.setattr(
        OrganizationService,
        "get_user_organizations",
        get_organizations_mock,
    )

    response = await client.get("/api/v1/organizations")

    assert response.status_code == 200

    body = response.json()

    assert len(body) == 1
    assert body[0]["id"] == str(organization_data.id)
    assert body[0]["name"] == "PulseDesk Technologies"

    get_organizations_mock.assert_awaited_once()

    assert get_awaited_kwargs(get_organizations_mock)["user_id"] is not None


@pytest.mark.asyncio
async def test_get_user_organizations_returns_empty_list(
    api_client: tuple[AsyncClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify users without organizations receive an empty list."""

    client, _ = api_client

    get_organizations_mock = AsyncMock(return_value=[])

    monkeypatch.setattr(
        OrganizationService,
        "get_user_organizations",
        get_organizations_mock,
    )

    response = await client.get("/api/v1/organizations")

    assert response.status_code == 200
    assert response.json() == []

    get_organizations_mock.assert_awaited_once()


# ---------------------------------------------------------
# GET /api/v1/organizations/{organization_id}
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_organization_success(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    organization_data: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify an organization member can retrieve organization details."""

    client, _ = api_client

    get_organization_mock = AsyncMock(
        return_value=organization_data,
    )

    monkeypatch.setattr(
        OrganizationService,
        "get_organization",
        get_organization_mock,
    )

    response = await client.get(
        f"/api/v1/organizations/{organization_id}",
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(organization_id)
    assert response.json()["name"] == "PulseDesk Technologies"

    get_organization_mock.assert_awaited_once()

    assert get_awaited_kwargs(get_organization_mock)["user_id"] is not None
    assert (
        get_awaited_kwargs(get_organization_mock)["organization_id"] == organization_id
    )


@pytest.mark.asyncio
async def test_get_organization_returns_404_for_non_member(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a non-member cannot retrieve another organization's details."""

    client, _ = api_client

    get_organization_mock = AsyncMock(
        side_effect=NotFoundError(
            "Organization not found.",
            code="ORGANIZATION_NOT_FOUND",
        ),
    )

    monkeypatch.setattr(
        OrganizationService,
        "get_organization",
        get_organization_mock,
    )

    response = await client.get(
        f"/api/v1/organizations/{organization_id}",
    )

    assert response.status_code == 404
    get_organization_mock.assert_awaited_once()


# ---------------------------------------------------------
# GET /api/v1/organizations/{organization_id}/members
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_organization_members_success(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    membership_data: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify an authorized ADMIN or AGENT can retrieve the member list."""

    client, _ = api_client

    get_members_mock = AsyncMock(
        return_value=[membership_data],
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "get_organization_members",
        get_members_mock,
    )

    response = await client.get(
        f"/api/v1/organizations/{organization_id}/members",
    )

    assert response.status_code == 200

    body = response.json()

    assert len(body) == 1
    assert body[0]["id"] == str(membership_data.id)
    assert body[0]["organization_id"] == str(organization_id)
    assert body[0]["user_id"] == str(membership_data.user_id)
    assert body[0]["role"] == OrganizationRole.AGENT.value

    get_members_mock.assert_awaited_once()

    assert get_awaited_kwargs(get_members_mock)["organization_id"] == organization_id

    assert get_awaited_kwargs(get_members_mock)["actor_user_id"] is not None


@pytest.mark.asyncio
async def test_get_organization_members_returns_404_for_non_member(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a non-member cannot list another organization's members."""

    client, _ = api_client

    get_members_mock = AsyncMock(
        side_effect=NotFoundError(
            "Organization not found.",
            code="ORGANIZATION_NOT_FOUND",
        ),
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "get_organization_members",
        get_members_mock,
    )

    response = await client.get(
        f"/api/v1/organizations/{organization_id}/members",
    )

    assert response.status_code == 404
    get_members_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_organization_members_returns_403_for_customer(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a CUSTOMER cannot retrieve the complete organization member list."""

    client, _ = api_client

    get_members_mock = AsyncMock(
        side_effect=ForbiddenError(
            "Only administrators and agents can view organization members.",
            code="INSUFFICIENT_PERMISSIONS",
        ),
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "get_organization_members",
        get_members_mock,
    )

    response = await client.get(
        f"/api/v1/organizations/{organization_id}/members",
    )

    assert response.status_code == 403

    body = response.json()

    assert body["error"]["code"] == "INSUFFICIENT_PERMISSIONS"
    assert body["error"]["message"] == (
        "Only administrators and agents can view organization members."
    )

    get_members_mock.assert_awaited_once()


# ---------------------------------------------------------
# POST /api/v1/organizations/{organization_id}/members
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_add_organization_member_success(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    membership_data: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify an ADMIN can add an existing user to an organization."""

    client, _ = api_client

    add_member_mock = AsyncMock(
        return_value=membership_data,
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "add_member",
        add_member_mock,
    )

    response = await client.post(
        f"/api/v1/organizations/{organization_id}/members",
        json={
            "email": "agent@example.com",
            "role": "agent",
        },
    )

    assert response.status_code == 201

    body = response.json()

    assert body["id"] == str(membership_data.id)
    assert body["organization_id"] == str(organization_id)
    assert body["role"] == "agent"

    add_member_mock.assert_awaited_once()

    received_arguments = get_awaited_kwargs(add_member_mock)

    assert received_arguments["organization_id"] == organization_id
    assert received_arguments["email"] == "agent@example.com"
    assert received_arguments["role"] == OrganizationRole.AGENT
    assert received_arguments["actor_user_id"] is not None


@pytest.mark.asyncio
async def test_add_organization_member_rejects_non_admin(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a non-admin cannot add organization members."""

    client, _ = api_client

    add_member_mock = AsyncMock(
        side_effect=ForbiddenError(
            "Only organization administrators can add members.",
            code="ORGANIZATION_ADMIN_REQUIRED",
        ),
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "add_member",
        add_member_mock,
    )

    response = await client.post(
        f"/api/v1/organizations/{organization_id}/members",
        json={
            "email": "agent@example.com",
            "role": "agent",
        },
    )

    assert response.status_code == 403
    add_member_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_add_organization_member_rejects_duplicate_membership(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify adding an existing member returns HTTP 409."""

    client, _ = api_client

    add_member_mock = AsyncMock(
        side_effect=ConflictError(
            "User is already a member of this organization.",
            code="ORGANIZATION_MEMBER_ALREADY_EXISTS",
        ),
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "add_member",
        add_member_mock,
    )

    response = await client.post(
        f"/api/v1/organizations/{organization_id}/members",
        json={
            "email": "agent@example.com",
            "role": "agent",
        },
    )

    assert response.status_code == 409
    add_member_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_add_organization_member_rejects_invalid_payload(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify invalid membership data returns HTTP 422."""

    client, _ = api_client

    add_member_mock = AsyncMock()

    monkeypatch.setattr(
        OrganizationMemberService,
        "add_member",
        add_member_mock,
    )

    response = await client.post(
        f"/api/v1/organizations/{organization_id}/members",
        json={
            "email": "invalid-email",
            "role": "superadmin",
        },
    )

    assert response.status_code == 422
    add_member_mock.assert_not_awaited()


# ---------------------------------------------------------
# PATCH /api/v1/organizations/{organization_id}/members/{user_id}
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_update_organization_member_role_success(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    member_user_id: UUID,
    membership_data: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify an ADMIN can update an organization member's role."""

    client, _ = api_client

    update_role_mock = AsyncMock(
        return_value=membership_data,
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "update_member_role",
        update_role_mock,
    )

    response = await client.patch(
        f"/api/v1/organizations/{organization_id}/members/{member_user_id}",
        json={"role": "agent"},
    )

    assert response.status_code == 200

    body = response.json()

    assert body["id"] == str(membership_data.id)
    assert body["organization_id"] == str(organization_id)
    assert body["role"] == "agent"

    update_role_mock.assert_awaited_once()

    received_arguments = get_awaited_kwargs(update_role_mock)

    assert received_arguments["organization_id"] == organization_id
    assert received_arguments["user_id"] == member_user_id
    assert received_arguments["new_role"] == OrganizationRole.AGENT
    assert received_arguments["actor_user_id"] is not None


@pytest.mark.asyncio
async def test_update_organization_member_role_rejects_non_admin(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    member_user_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a non-admin cannot update member roles."""

    client, _ = api_client

    update_role_mock = AsyncMock(
        side_effect=ForbiddenError(
            "Only organization administrators can update member roles.",
            code="ORGANIZATION_ADMIN_REQUIRED",
        ),
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "update_member_role",
        update_role_mock,
    )

    response = await client.patch(
        f"/api/v1/organizations/{organization_id}/members/{member_user_id}",
        json={"role": "agent"},
    )

    assert response.status_code == 403
    update_role_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_organization_member_role_rejects_invalid_role(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    member_user_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify an invalid organization role returns HTTP 422."""

    client, _ = api_client

    update_role_mock = AsyncMock()

    monkeypatch.setattr(
        OrganizationMemberService,
        "update_member_role",
        update_role_mock,
    )

    response = await client.patch(
        f"/api/v1/organizations/{organization_id}/members/{member_user_id}",
        json={"role": "superadmin"},
    )

    assert response.status_code == 422
    update_role_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_organization_member_role_rejects_last_admin_demotion(
    api_client: tuple[AsyncClient, AsyncMock],
    organization_id: UUID,
    member_user_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the last organization ADMIN cannot be demoted."""

    client, _ = api_client

    update_role_mock = AsyncMock(
        side_effect=ConflictError(
            "The last organization administrator cannot be demoted.",
            code="LAST_ORGANIZATION_ADMIN",
        ),
    )

    monkeypatch.setattr(
        OrganizationMemberService,
        "update_member_role",
        update_role_mock,
    )

    response = await client.patch(
        f"/api/v1/organizations/{organization_id}/members/{member_user_id}",
        json={"role": "agent"},
    )

    assert response.status_code == 409
    update_role_mock.assert_awaited_once()
