"""Tests for the OrganizationMemberRepository."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.organization_member import (
    OrganizationMember,
    OrganizationRole,
)
from app.repositories.organization_member import OrganizationMemberRepository


@pytest.fixture
def mock_session() -> MagicMock:
    """Provide a mocked asynchronous SQLAlchemy session.

    This fixture isolates repository tests from the actual database.
    """
    session = MagicMock()
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    session.delete = AsyncMock()

    return session


@pytest.fixture
def membership() -> OrganizationMember:
    """Create a sample organization membership for testing."""
    return OrganizationMember(
        organization_id=uuid4(),
        user_id=uuid4(),
        role=OrganizationRole.ADMIN,
    )


@pytest.mark.asyncio
async def test_get_by_id_returns_membership(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Return a membership when its UUID exists."""
    # Arrange: configure the query result to return the membership.
    result = MagicMock()
    result.scalar_one_or_none.return_value = membership
    mock_session.execute.return_value = result

    repository = OrganizationMemberRepository(mock_session)

    # Act: retrieve the membership by its UUID.
    retrieved_membership = await repository.get_by_id(uuid4())

    # Assert: verify the returned membership and database interaction.
    assert retrieved_membership is membership
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none_when_membership_does_not_exist(
    mock_session: MagicMock,
) -> None:
    """Return None when no membership matches the supplied UUID."""
    # Arrange: configure the query result to return no membership.
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = result

    repository = OrganizationMemberRepository(mock_session)

    # Act: attempt to retrieve a non-existent membership.
    retrieved_membership = await repository.get_by_id(uuid4())

    # Assert: no membership should be returned.
    assert retrieved_membership is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_user_and_organization_returns_membership(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Return a membership matching both user and organization IDs."""
    # Arrange: configure the query result to return the membership.
    result = MagicMock()
    result.scalar_one_or_none.return_value = membership
    mock_session.execute.return_value = result

    repository = OrganizationMemberRepository(mock_session)

    # Act: retrieve the user's membership in the organization.
    retrieved_membership = await repository.get_by_user_and_organization(
        membership.user_id,
        membership.organization_id,
    )

    # Assert: verify the correct membership is returned.
    assert retrieved_membership is membership
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_user_and_organization_returns_none_when_not_found(
    mock_session: MagicMock,
) -> None:
    """Return None when the user is not a member of the organization."""
    # Arrange: configure the query result to return no membership.
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = result

    repository = OrganizationMemberRepository(mock_session)

    # Act: search for a membership that does not exist.
    retrieved_membership = await repository.get_by_user_and_organization(
        uuid4(),
        uuid4(),
    )

    # Assert: no membership should be returned.
    assert retrieved_membership is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_all_by_organization_returns_memberships(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Return all memberships belonging to an organization."""
    # Arrange: configure the query result with organization memberships.
    result = MagicMock()
    result.scalars.return_value.all.return_value = [membership]
    mock_session.execute.return_value = result

    repository = OrganizationMemberRepository(mock_session)

    # Act: retrieve all memberships for the organization.
    memberships = await repository.get_all_by_organization(membership.organization_id)

    # Assert: verify the returned collection.
    assert memberships == [membership]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_all_by_organization_returns_empty_list_when_no_members(
    mock_session: MagicMock,
) -> None:
    """Return an empty list when an organization has no memberships."""
    # Arrange: configure the query result with an empty collection.
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = result

    repository = OrganizationMemberRepository(mock_session)

    # Act: retrieve memberships for an organization with no members.
    memberships = await repository.get_all_by_organization(uuid4())

    # Assert: the repository should return an empty list.
    assert memberships == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_all_by_user_returns_memberships(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Return all organization memberships belonging to a user."""
    # Arrange: configure the query result with user memberships.
    result = MagicMock()
    result.scalars.return_value.all.return_value = [membership]
    mock_session.execute.return_value = result

    repository = OrganizationMemberRepository(mock_session)

    # Act: retrieve all memberships for the user.
    memberships = await repository.get_all_by_user(membership.user_id)

    # Assert: verify the returned collection.
    assert memberships == [membership]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_all_by_user_returns_empty_list_when_user_has_no_memberships(
    mock_session: MagicMock,
) -> None:
    """Return an empty list when a user belongs to no organizations."""
    # Arrange: configure the query result with an empty collection.
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = result

    repository = OrganizationMemberRepository(mock_session)

    # Act: retrieve memberships for a user without memberships.
    memberships = await repository.get_all_by_user(uuid4())

    # Assert: the repository should return an empty list.
    assert memberships == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_membership(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Add, flush, and refresh a new organization membership."""
    repository = OrganizationMemberRepository(mock_session)

    # Act: create the membership.
    created_membership = await repository.create(membership)

    # Assert: verify the membership is added and refreshed.
    assert created_membership is membership
    mock_session.add.assert_called_once_with(membership)
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(membership)


@pytest.mark.asyncio
async def test_create_membership_returns_same_instance(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Return the exact ORM instance supplied to the create method."""
    repository = OrganizationMemberRepository(mock_session)

    # Act: create the membership.
    result = await repository.create(membership)

    # Assert: the original ORM instance should be returned.
    assert result is membership


@pytest.mark.asyncio
async def test_update_membership(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Flush and refresh an existing membership after modification."""
    repository = OrganizationMemberRepository(mock_session)

    # Arrange: simulate a membership role change.
    membership.role = OrganizationRole.AGENT

    # Act: persist the changes.
    updated_membership = await repository.update(membership)

    # Assert: verify the same instance is returned and refreshed.
    assert updated_membership is membership
    assert updated_membership.role == OrganizationRole.AGENT
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(membership)


@pytest.mark.asyncio
async def test_update_membership_returns_same_instance(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Return the same ORM instance supplied to the update method."""
    repository = OrganizationMemberRepository(mock_session)

    # Act: update the membership.
    result = await repository.update(membership)

    # Assert: the repository should preserve the ORM instance.
    assert result is membership


@pytest.mark.asyncio
async def test_delete_membership(
    mock_session: MagicMock,
    membership: OrganizationMember,
) -> None:
    """Delete an existing membership from the database."""
    repository = OrganizationMemberRepository(mock_session)

    # Act: delete the membership.
    await repository.delete(membership)

    # Assert: verify deletion and flushing are performed.
    mock_session.delete.assert_awaited_once_with(membership)
    mock_session.flush.assert_awaited_once()
