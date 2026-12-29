"""Tests for the OrganizationRepository."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.organization import Organization
from app.repositories.organization import OrganizationRepository


@pytest.fixture
def mock_session() -> MagicMock:
    """Provide a mocked asynchronous SQLAlchemy session.

    Database operations are mocked so repository behavior can be tested
    independently of PostgreSQL.
    """
    session = MagicMock()
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    return session


@pytest.fixture
def organization() -> Organization:
    """Create an organization instance for repository tests."""
    return Organization(
        name="PulseDesk Technologies",
        slug="pulsedesk-technologies",
    )


@pytest.mark.asyncio
async def test_get_by_id_returns_organization(
    mock_session: MagicMock,
    organization: Organization,
) -> None:
    """Return the organization when its UUID exists."""
    # Arrange: configure the query result to return the organization.
    result = MagicMock()
    result.scalar_one_or_none.return_value = organization
    mock_session.execute.return_value = result

    repository = OrganizationRepository(mock_session)

    # Act: retrieve the organization by its ID.
    retrieved_organization = await repository.get_by_id(uuid4())

    # Assert: verify the returned object and database interaction.
    assert retrieved_organization is organization
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none_when_organization_does_not_exist(
    mock_session: MagicMock,
) -> None:
    """Return None when no organization matches the supplied UUID."""
    # Arrange: configure the query result to return no organization.
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = result

    repository = OrganizationRepository(mock_session)

    # Act: attempt to retrieve a non-existent organization.
    retrieved_organization = await repository.get_by_id(uuid4())

    # Assert: no organization should be returned.
    assert retrieved_organization is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_slug_returns_organization(
    mock_session: MagicMock,
    organization: Organization,
) -> None:
    """Return the organization when its slug exists."""
    # Arrange: configure the query result to return the organization.
    result = MagicMock()
    result.scalar_one_or_none.return_value = organization
    mock_session.execute.return_value = result

    repository = OrganizationRepository(mock_session)

    # Act: retrieve the organization using its unique slug.
    retrieved_organization = await repository.get_by_slug("pulsedesk-technologies")

    # Assert: verify the returned object and database interaction.
    assert retrieved_organization is organization
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_slug_returns_none_when_organization_does_not_exist(
    mock_session: MagicMock,
) -> None:
    """Return None when no organization matches the supplied slug."""
    # Arrange: configure the query result to return no organization.
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = result

    repository = OrganizationRepository(mock_session)

    # Act: attempt to retrieve an organization using an unknown slug.
    retrieved_organization = await repository.get_by_slug("unknown-organization")

    # Assert: no organization should be returned.
    assert retrieved_organization is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_organization(
    mock_session: MagicMock,
    organization: Organization,
) -> None:
    """Add, flush, and refresh a new organization."""
    repository = OrganizationRepository(mock_session)

    # Act: create the organization.
    created_organization = await repository.create(organization)

    # Assert: verify the same instance is returned and persisted operations
    # are executed in the expected order.
    assert created_organization is organization
    mock_session.add.assert_called_once_with(organization)
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(organization)


@pytest.mark.asyncio
async def test_create_organization_returns_same_instance(
    mock_session: MagicMock,
    organization: Organization,
) -> None:
    """Return the exact ORM instance supplied to the create method."""
    repository = OrganizationRepository(mock_session)

    # Act: create the organization.
    result = await repository.create(organization)

    # Assert: the repository must not create or return another instance.
    assert result is organization


@pytest.mark.asyncio
async def test_update_organization(
    mock_session: MagicMock,
    organization: Organization,
) -> None:
    """Flush and refresh an existing organization after modification."""
    repository = OrganizationRepository(mock_session)

    # Arrange: simulate changes made to an organization loaded in the session.
    organization.name = "Updated PulseDesk Technologies"

    # Act: persist the changes.
    updated_organization = await repository.update(organization)

    # Assert: verify the same instance is returned and refreshed.
    assert updated_organization is organization
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(organization)


@pytest.mark.asyncio
async def test_update_organization_returns_same_instance(
    mock_session: MagicMock,
    organization: Organization,
) -> None:
    """Return the same ORM instance supplied to the update method."""
    repository = OrganizationRepository(mock_session)

    # Act: update the organization.
    result = await repository.update(organization)

    # Assert: the repository should preserve the ORM instance.
    assert result is organization
