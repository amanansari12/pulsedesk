"""Unit tests for the SLAService."""

from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, NotFoundError
from app.db.models import OrganizationRole, TicketPriority
from app.schemas.sla_policy import SLAPolicyUpdate
from app.services.sla import SLAService


@pytest.fixture
def mock_session() -> AsyncMock:
    """Create a mocked asynchronous database session."""
    session = AsyncMock(spec=AsyncSession)

    transaction = MagicMock()
    transaction.__aenter__ = AsyncMock(return_value=None)
    transaction.__aexit__ = AsyncMock(return_value=False)

    session.begin.return_value = transaction

    return session


@pytest.fixture
def service_dependencies(
    mock_session: AsyncMock,
) -> Generator[dict[str, Any]]:
    """Create mocked repositories and an SLAService."""
    with (
        patch("app.services.sla.SLAPolicyRepository") as sla_repository_class,
        patch(
            "app.services.sla.OrganizationMemberRepository"
        ) as membership_repository_class,
    ):
        sla_repository = sla_repository_class.return_value
        membership_repository = membership_repository_class.return_value

        sla_repository.get_all = AsyncMock()
        sla_repository.get_by_priority = AsyncMock()
        sla_repository.get_by_priority_for_update = AsyncMock()
        sla_repository.update = AsyncMock()

        membership_repository.get_by_user_and_organization = AsyncMock()

        service = SLAService(mock_session)

        yield {
            "service": service,
            "sla_repository": sla_repository,
            "membership_repository": membership_repository,
            "session": mock_session,
        }


def assert_transaction_committed(session: AsyncMock) -> None:
    """Verify that the transaction completed without an exception."""
    transaction = session.begin.return_value

    transaction.__aexit__.assert_awaited_once_with(
        None,
        None,
        None,
    )


def assert_transaction_rolled_back(
    session: AsyncMock,
    expected_exception: type[BaseException],
) -> None:
    """Verify that an exception was passed to the transaction manager."""
    transaction = session.begin.return_value

    transaction.__aexit__.assert_awaited_once()

    args = transaction.__aexit__.await_args.args

    assert args[0] is expected_exception
    assert args[1] is not None


# ---------------------------------------------------------
# get_sla_policies()
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_sla_policies_returns_policies_for_admin(
    service_dependencies: dict[str, Any],
) -> None:
    """Allow an administrator to retrieve organization SLA policies."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]

    actor_user_id = uuid4()
    organization_id = uuid4()

    expected_policies = [
        MagicMock(priority=TicketPriority.HIGH),
        MagicMock(priority=TicketPriority.NORMAL),
    ]

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.ADMIN)
    )
    sla_repository.get_all = AsyncMock(return_value=expected_policies)

    result = await service.get_sla_policies(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
    )

    assert result == expected_policies

    membership_repository.get_by_user_and_organization.assert_awaited_once_with(
        user_id=actor_user_id,
        organization_id=organization_id,
    )
    sla_repository.get_all.assert_awaited_once_with(organization_id)


@pytest.mark.asyncio
async def test_get_sla_policies_allows_agent(
    service_dependencies: dict[str, Any],
) -> None:
    """Allow an agent to view organization SLA policies."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]

    organization_id = uuid4()

    expected_policies = [MagicMock()]

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.AGENT)
    )
    sla_repository.get_all = AsyncMock(return_value=expected_policies)

    result = await service.get_sla_policies(
        actor_user_id=uuid4(),
        organization_id=organization_id,
    )

    assert result == expected_policies
    sla_repository.get_all.assert_awaited_once_with(organization_id)


@pytest.mark.asyncio
async def test_get_sla_policies_rejects_non_member(
    service_dependencies: dict[str, Any],
) -> None:
    """Prevent a non-member from viewing organization SLA policies."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]

    membership_repository.get_by_user_and_organization = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_sla_policies(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"
    sla_repository.get_all.assert_not_awaited()


# ---------------------------------------------------------
# get_sla_policy()
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_sla_policy_returns_policy(
    service_dependencies: dict[str, Any],
) -> None:
    """Retrieve an SLA policy by organization and priority."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]

    actor_user_id = uuid4()
    organization_id = uuid4()
    expected_policy = MagicMock(priority=TicketPriority.HIGH)

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.ADMIN)
    )
    sla_repository.get_by_priority = AsyncMock(return_value=expected_policy)

    result = await service.get_sla_policy(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        priority=TicketPriority.HIGH,
    )

    assert result is expected_policy

    sla_repository.get_by_priority.assert_awaited_once_with(
        organization_id=organization_id,
        priority=TicketPriority.HIGH,
    )


@pytest.mark.asyncio
async def test_get_sla_policy_rejects_non_member(
    service_dependencies: dict[str, Any],
) -> None:
    """Prevent a non-member from retrieving an organization's SLA policy."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]

    membership_repository.get_by_user_and_organization = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_sla_policy(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            priority=TicketPriority.HIGH,
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"
    sla_repository.get_by_priority.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_sla_policy_raises_not_found_when_policy_missing(
    service_dependencies: dict[str, Any],
) -> None:
    """Raise NotFoundError when the requested priority has no SLA policy."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]

    organization_id = uuid4()

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.AGENT)
    )
    sla_repository.get_by_priority = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_sla_policy(
            actor_user_id=uuid4(),
            organization_id=organization_id,
            priority=TicketPriority.HIGH,
        )

    assert exc_info.value.code == "SLA_POLICY_NOT_FOUND"


# ---------------------------------------------------------
# update_sla_policy()
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_update_sla_policy_successfully(
    service_dependencies: dict[str, Any],
) -> None:
    """Allow an administrator to update an SLA policy."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]
    session = service_dependencies["session"]

    actor_user_id = uuid4()
    organization_id = uuid4()

    policy = MagicMock(
        first_response_minutes=30,
        resolution_minutes=240,
    )

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.ADMIN)
    )
    sla_repository.get_by_priority_for_update = AsyncMock(return_value=policy)
    sla_repository.update = AsyncMock(return_value=policy)

    update_data = SLAPolicyUpdate(
        first_response_minutes=45,
    )

    result = await service.update_sla_policy(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        priority=TicketPriority.HIGH,
        policy_data=update_data,
    )

    assert result is policy
    assert policy.first_response_minutes == 45

    # The field not included in the PATCH request must remain unchanged.
    assert policy.resolution_minutes == 240

    membership_repository.get_by_user_and_organization.assert_awaited_once_with(
        user_id=actor_user_id,
        organization_id=organization_id,
    )

    sla_repository.get_by_priority_for_update.assert_awaited_once_with(
        organization_id=organization_id,
        priority=TicketPriority.HIGH,
    )

    sla_repository.update.assert_awaited_once_with(policy)

    assert_transaction_committed(session)


@pytest.mark.asyncio
async def test_update_sla_policy_updates_both_fields(
    service_dependencies: dict[str, Any],
) -> None:
    """Update both response and resolution targets."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]

    organization_id = uuid4()

    policy = MagicMock(
        first_response_minutes=30,
        resolution_minutes=240,
    )

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.ADMIN)
    )
    sla_repository.get_by_priority_for_update = AsyncMock(return_value=policy)
    sla_repository.update = AsyncMock(return_value=policy)

    update_data = SLAPolicyUpdate(
        first_response_minutes=60,
        resolution_minutes=480,
    )

    result = await service.update_sla_policy(
        actor_user_id=uuid4(),
        organization_id=organization_id,
        priority=TicketPriority.HIGH,
        policy_data=update_data,
    )

    assert result is policy
    assert policy.first_response_minutes == 60
    assert policy.resolution_minutes == 480


@pytest.mark.asyncio
async def test_update_sla_policy_rejects_non_admin(
    service_dependencies: dict[str, Any],
) -> None:
    """Prevent agents from modifying SLA policies."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]
    session = service_dependencies["session"]

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.AGENT)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.update_sla_policy(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            priority=TicketPriority.HIGH,
            policy_data=SLAPolicyUpdate(first_response_minutes=45),
        )

    assert exc_info.value.code == "ADMIN_REQUIRED"

    sla_repository.get_by_priority_for_update.assert_not_awaited()
    sla_repository.update.assert_not_awaited()

    assert_transaction_rolled_back(session, ForbiddenError)


@pytest.mark.asyncio
async def test_update_sla_policy_rejects_non_member(
    service_dependencies: dict[str, Any],
) -> None:
    """Prevent a non-member from modifying an organization's SLA policy."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]
    session = service_dependencies["session"]

    membership_repository.get_by_user_and_organization = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.update_sla_policy(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            priority=TicketPriority.HIGH,
            policy_data=SLAPolicyUpdate(first_response_minutes=45),
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"

    sla_repository.get_by_priority_for_update.assert_not_awaited()
    sla_repository.update.assert_not_awaited()

    assert_transaction_rolled_back(session, NotFoundError)


@pytest.mark.asyncio
async def test_update_sla_policy_raises_not_found_when_policy_missing(
    service_dependencies: dict[str, Any],
) -> None:
    """Reject updates when the requested SLA policy does not exist."""
    service = service_dependencies["service"]
    sla_repository = service_dependencies["sla_repository"]
    membership_repository = service_dependencies["membership_repository"]
    session = service_dependencies["session"]

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.ADMIN)
    )
    sla_repository.get_by_priority_for_update = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.update_sla_policy(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            priority=TicketPriority.HIGH,
            policy_data=SLAPolicyUpdate(first_response_minutes=45),
        )

    assert exc_info.value.code == "SLA_POLICY_NOT_FOUND"

    sla_repository.update.assert_not_awaited()

    assert_transaction_rolled_back(session, NotFoundError)
