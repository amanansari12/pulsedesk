"""Tests for SLA policy repository operations."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.sla_policy import SLAPolicy
from app.db.models.ticket import TicketPriority
from app.repositories.sla_policy import SLAPolicyRepository


@pytest.fixture
def mock_session() -> MagicMock:
    """Create a mock asynchronous database session."""

    session = MagicMock()

    # Mock the asynchronous database operations used by the repository.
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    return session


@pytest.fixture
def repository(mock_session: MagicMock) -> SLAPolicyRepository:
    """Create an SLA policy repository instance."""

    # Inject the mock session to avoid real database operations.
    return SLAPolicyRepository(mock_session)


@pytest.fixture
def sla_policy() -> MagicMock:
    """Create a mock SLA policy instance."""

    # Provide the attributes required by repository operations.
    policy = MagicMock(spec=SLAPolicy)
    policy.id = uuid4()
    policy.organization_id = uuid4()
    policy.priority = TicketPriority.HIGH
    policy.first_response_minutes = 30
    policy.resolution_minutes = 240

    return policy


@pytest.mark.asyncio
async def test_get_by_id_returns_policy(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test retrieving an SLA policy by ID within an organization."""

    # Mock the SQLAlchemy result to return the requested policy.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = sla_policy
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_id(
        policy_id=sla_policy.id,
        organization_id=sla_policy.organization_id,
    )

    assert result is sla_policy
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none_when_not_found(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test retrieving an SLA policy that does not exist."""

    # Simulate a policy that cannot be found for the given organization.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_id(
        policy_id=sla_policy.id,
        organization_id=sla_policy.organization_id,
    )

    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_priority_returns_policy(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test retrieving an organization's SLA policy by ticket priority."""

    # Mock the query result to return the matching priority policy.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = sla_policy
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_priority(
        organization_id=sla_policy.organization_id,
        priority=TicketPriority.HIGH,
    )

    assert result is sla_policy
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_priority_returns_none_when_not_found(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test retrieving an SLA policy for an unconfigured priority."""

    # Simulate an organization without a policy for this priority.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_priority(
        organization_id=sla_policy.organization_id,
        priority=TicketPriority.NORMAL,
    )

    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_priority_for_update_returns_policy(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test retrieving an SLA policy with a row-level lock."""

    # Mock the query result to return the policy being locked.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = sla_policy
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_priority_for_update(
        organization_id=sla_policy.organization_id,
        priority=TicketPriority.HIGH,
    )

    assert result is sla_policy
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_priority_for_update_returns_none_when_not_found(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test locking an SLA policy that does not exist."""

    # Simulate the absence of a policy for the requested organization.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_priority_for_update(
        organization_id=sla_policy.organization_id,
        priority=TicketPriority.HIGH,
    )

    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_all_returns_organization_policies(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test retrieving all SLA policies belonging to an organization."""

    # Mock the query result to return the organization's policies.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [sla_policy]
    mock_session.execute.return_value = mock_result

    result = await repository.get_all(
        organization_id=sla_policy.organization_id,
    )

    assert result == [sla_policy]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_all_returns_empty_list_when_no_policies(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test retrieving policies when an organization has none configured."""

    # Simulate an organization without any SLA policies.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    result = await repository.get_all(
        organization_id=sla_policy.organization_id,
    )

    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_adds_and_flushes_policy(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test creating an SLA policy."""

    result = await repository.create(sla_policy)

    # Verify that the policy is added to the current session.
    assert result is sla_policy
    mock_session.add.assert_called_once_with(sla_policy)

    # Verify that database changes are flushed and the instance refreshed.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(sla_policy)

    # Transaction ownership belongs to the service layer.
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_flushes_and_refreshes_policy(
    repository: SLAPolicyRepository,
    mock_session: MagicMock,
    sla_policy: MagicMock,
) -> None:
    """Test updating an existing SLA policy."""

    # The service modifies the policy before passing it to the repository.
    sla_policy.first_response_minutes = 15
    sla_policy.resolution_minutes = 120

    result = await repository.update(sla_policy)

    assert result is sla_policy
    assert result.first_response_minutes == 15
    assert result.resolution_minutes == 120

    # Verify the changes are flushed and the policy is refreshed.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(sla_policy)

    # The repository must not commit the transaction.
    mock_session.commit.assert_not_called()
