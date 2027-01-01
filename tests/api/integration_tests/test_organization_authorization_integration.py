"""
Integration tests for organization authorization dependencies.

These tests verify the complete FastAPI dependency chain:
access-token authentication, active-user validation,
organization membership validation, and role-based authorization.

Database repository methods and JWT decoding are mocked so that
the tests do not require external infrastructure.
"""

from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_organization_roles
from app.db.models import OrganizationMember, OrganizationRole, User
from app.db.session import get_db_session
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.user import UserRepository

# Fixed UUIDs make test requests and assertions predictable.
USER_ID = UUID("11111111-1111-1111-1111-111111111111")
ORGANIZATION_ID = UUID("22222222-2222-2222-2222-222222222222")


@pytest_asyncio.fixture
async def api_client() -> AsyncGenerator[AsyncClient]:
    """
    Create an isolated FastAPI test application.

    The application registers a protected test endpoint using the
    real organization authorization dependency.

    The database session is mocked because repository methods are
    replaced separately in individual tests.
    """

    app = FastAPI()

    # Create a mocked asynchronous database session.
    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        """Provide the mocked database session to FastAPI dependencies."""
        yield cast(AsyncSession, session)

    # Replace only the database session provider.
    app.dependency_overrides[get_db_session] = override_get_db_session

    # Protect this endpoint with the real authorization dependency.
    @app.get(
        "/organizations/{organization_id}/protected",
    )
    async def protected_endpoint(
        organization_id: UUID,
        membership: OrganizationMember = Depends(
            require_organization_roles(
                OrganizationRole.ADMIN,
            )
        ),
    ) -> dict[str, str]:
        """
        Return a successful response when organization authorization passes.

        Only ADMIN members can access this endpoint.
        """
        return {
            "message": "Access granted.",
            "role": membership.role.value,
        }

    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client
    finally:
        # Prevent dependency overrides from leaking between tests.
        app.dependency_overrides.clear()


def configure_authenticated_member(
    monkeypatch: pytest.MonkeyPatch,
    *,
    role: OrganizationRole | None,
) -> None:
    """
    Configure the mocked authentication and membership repositories.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
        role: Organization role to assign to the user.
            None means the user has no organization membership.

    This helper keeps the actual FastAPI dependency chain intact.
    Only JWT decoding and database repository operations are mocked.
    """

    # Create a lightweight user object with the attributes required
    # by get_current_user and get_current_active_user.
    user = cast(
        User,
        SimpleNamespace(
            id=USER_ID,
            is_active=True,
        ),
    )

    # Mock JWT decoding so that the supplied bearer token resolves
    # to the test user's UUID.
    monkeypatch.setattr(
        "app.api.dependencies.decode_token",
        lambda token, expected_type: {
            "sub": str(USER_ID),
        },
    )

    # Mock the user lookup performed by get_current_user.
    monkeypatch.setattr(
        UserRepository,
        "get_by_id",
        AsyncMock(return_value=user),
    )

    # Build the membership object when a role is provided.
    membership = None

    if role is not None:
        membership = cast(
            OrganizationMember,
            SimpleNamespace(
                user_id=USER_ID,
                organization_id=ORGANIZATION_ID,
                role=role,
            ),
        )

    # Mock the organization membership lookup.
    monkeypatch.setattr(
        OrganizationMemberRepository,
        "get_by_user_and_organization",
        AsyncMock(return_value=membership),
    )


@pytest.mark.asyncio
async def test_authenticated_admin_member_gets_access(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that an authenticated ADMIN member can access the endpoint.

    Expected dependency flow:
        Authentication -> Active user -> Membership -> ADMIN role
    """

    configure_authenticated_member(
        monkeypatch,
        role=OrganizationRole.ADMIN,
    )

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/protected",
        headers={
            "Authorization": "Bearer test-access-token",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "message": "Access granted.",
        "role": OrganizationRole.ADMIN.value,
    }


@pytest.mark.asyncio
async def test_non_member_receives_404(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that a user without organization membership receives 404.

    Returning 404 prevents users from discovering organizations
    to which they do not belong.
    """

    configure_authenticated_member(
        monkeypatch,
        role=None,
    )

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/protected",
        headers={
            "Authorization": "Bearer test-access-token",
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Organization not found."


@pytest.mark.asyncio
async def test_member_with_insufficient_role_receives_403(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that an authenticated member with CUSTOMER role receives 403.

    The user belongs to the organization, so membership validation
    succeeds. However, CUSTOMER is not allowed to access this endpoint.
    """

    configure_authenticated_member(
        monkeypatch,
        role=OrganizationRole.CUSTOMER,
    )

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/protected",
        headers={
            "Authorization": "Bearer test-access-token",
        },
    )

    assert response.status_code == 403
    assert response.json()["detail"] == ("Insufficient organization permissions.")


@pytest.mark.asyncio
async def test_member_with_required_role_gets_access(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify that a member with the required ADMIN role gets access.

    This explicitly verifies that FastAPI resolves the organization ID
    from the URL and passes the membership through the dependency chain.
    """

    configure_authenticated_member(
        monkeypatch,
        role=OrganizationRole.ADMIN,
    )

    response = await api_client.get(
        f"/organizations/{ORGANIZATION_ID}/protected",
        headers={
            "Authorization": "Bearer test-access-token",
        },
    )

    assert response.status_code == 200
    assert response.json()["role"] == OrganizationRole.ADMIN.value
