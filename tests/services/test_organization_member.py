"""Unit tests for the OrganizationMemberService."""

from collections.abc import Generator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import OrganizationRole
from app.services.organization_member import OrganizationMemberService


class MockDatabaseError(Exception):
    """Simulate a database driver exception with constraint information."""

    def __init__(
        self,
        constraint_name: str | None = None,
        diagnostic_constraint_name: str | None = None,
    ) -> None:
        """Initialize the mock database error."""
        super().__init__("Simulated database constraint violation")

        self.constraint_name = constraint_name
        self.diag = SimpleNamespace(
            constraint_name=diagnostic_constraint_name,
        )


@pytest.fixture
def mock_session() -> AsyncMock:
    """Create a mocked asynchronous database session."""
    session = AsyncMock(spec=AsyncSession)

    # Mock the transaction context manager.
    transaction = MagicMock()
    transaction.__aenter__ = AsyncMock(return_value=None)
    transaction.__aexit__ = AsyncMock(return_value=False)

    session.begin.return_value = transaction

    return session


@pytest.fixture
def service_dependencies(
    mock_session: AsyncMock,
) -> Generator[dict[str, Any]]:
    """Create mocked repositories and an OrganizationMemberService."""
    with (
        patch(
            "app.services.organization_member.OrganizationMemberRepository"
        ) as membership_repository,
        patch("app.services.organization_member.UserRepository") as user_repository,
        patch(
            "app.services.organization_member.OrganizationRepository"
        ) as organization_repository,
    ):
        # Configure repository methods as AsyncMock because all repository
        # methods used by this service are asynchronous.
        membership_repository.return_value.get_by_user_and_organization = AsyncMock()
        membership_repository.return_value.get_all_by_organization = AsyncMock()
        membership_repository.return_value.get_all_by_user = AsyncMock()
        membership_repository.return_value.create = AsyncMock()
        membership_repository.return_value.update = AsyncMock()

        user_repository.return_value.get_by_email = AsyncMock()

        organization_repository.return_value.get_by_id_for_update = AsyncMock()

        service = OrganizationMemberService(mock_session)

        yield {
            "service": service,
            "membership_repository": membership_repository.return_value,
            "user_repository": user_repository.return_value,
            "organization_repository": organization_repository.return_value,
            "session": mock_session,
        }


@pytest.fixture
def add_member_dependencies(
    service_dependencies: dict[str, Any],
) -> dict[str, Any]:
    """Configure the dependencies required by add_member()."""
    organization_id = uuid4()
    actor_user_id = uuid4()
    target_user_id = uuid4()

    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]
    user_repository = service_dependencies["user_repository"]
    organization_repository = service_dependencies["organization_repository"]

    # The organization must exist for the organization-level lock.
    organization_repository.get_by_id_for_update = AsyncMock(return_value=MagicMock())

    # The actor must be an administrator.
    # The second lookup checks whether the target user is already a member.
    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[
            MagicMock(role=OrganizationRole.ADMIN),
            None,
        ]
    )

    # The user being added must already exist.
    user_repository.get_by_email = AsyncMock(return_value=MagicMock(id=target_user_id))

    return {
        **service_dependencies,
        "service": service,
        "organization_id": organization_id,
        "actor_user_id": actor_user_id,
        "target_user_id": target_user_id,
    }


# ---------------------------------------------------------------------------
# add_member() tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_add_member_success(
    add_member_dependencies: dict[str, Any],
) -> None:
    """Add an existing user to an organization successfully."""
    service = add_member_dependencies["service"]
    membership_repository = add_member_dependencies["membership_repository"]

    organization_id = add_member_dependencies["organization_id"]
    actor_user_id = add_member_dependencies["actor_user_id"]
    target_user_id = add_member_dependencies["target_user_id"]

    created_membership = MagicMock()
    membership_repository.create = AsyncMock(return_value=created_membership)

    result = await service.add_member(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        email="agent@example.com",
        role=OrganizationRole.AGENT,
    )

    assert result is created_membership

    # Verify that the correct membership was passed to the repository.
    membership_repository.create.assert_awaited_once()
    membership_argument = membership_repository.create.await_args_list[0].args[0]

    assert membership_argument.organization_id == organization_id
    assert membership_argument.user_id == target_user_id
    assert membership_argument.role == OrganizationRole.AGENT


@pytest.mark.asyncio
async def test_add_member_rejects_non_admin(
    add_member_dependencies: dict[str, Any],
) -> None:
    """Reject membership creation when the caller is not an administrator."""
    service = add_member_dependencies["service"]
    membership_repository = add_member_dependencies["membership_repository"]

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.AGENT)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.add_member(
            actor_user_id=add_member_dependencies["actor_user_id"],
            organization_id=add_member_dependencies["organization_id"],
            email="agent@example.com",
            role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "ADMIN_REQUIRED"
    membership_repository.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_member_rejects_nonexistent_user(
    add_member_dependencies: dict[str, Any],
) -> None:
    """Reject adding a user who does not exist."""
    service = add_member_dependencies["service"]
    user_repository = add_member_dependencies["user_repository"]
    membership_repository = add_member_dependencies["membership_repository"]

    user_repository.get_by_email = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.add_member(
            actor_user_id=add_member_dependencies["actor_user_id"],
            organization_id=add_member_dependencies["organization_id"],
            email="missing@example.com",
            role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "USER_NOT_FOUND"
    membership_repository.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_member_rejects_existing_membership(
    add_member_dependencies: dict[str, Any],
) -> None:
    """Reject adding a user who is already an organization member."""
    service = add_member_dependencies["service"]
    membership_repository = add_member_dependencies["membership_repository"]

    # First lookup authorizes the administrator.
    # Second lookup finds the target user's existing membership.
    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[
            MagicMock(role=OrganizationRole.ADMIN),
            MagicMock(role=OrganizationRole.AGENT),
        ]
    )

    with pytest.raises(ConflictError) as exc_info:
        await service.add_member(
            actor_user_id=add_member_dependencies["actor_user_id"],
            organization_id=add_member_dependencies["organization_id"],
            email="agent@example.com",
            role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "MEMBERSHIP_ALREADY_EXISTS"
    membership_repository.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_member_rejects_nonexistent_organization(
    add_member_dependencies: dict[str, Any],
) -> None:
    """Reject membership creation when the organization does not exist."""
    service = add_member_dependencies["service"]
    organization_repository = add_member_dependencies["organization_repository"]
    membership_repository = add_member_dependencies["membership_repository"]

    organization_repository.get_by_id_for_update = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.add_member(
            actor_user_id=add_member_dependencies["actor_user_id"],
            organization_id=add_member_dependencies["organization_id"],
            email="agent@example.com",
            role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"
    membership_repository.get_by_user_and_organization.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_member_translates_duplicate_membership_integrity_error(
    add_member_dependencies: dict[str, Any],
) -> None:
    """Translate the membership unique-constraint violation into ConflictError."""
    service = add_member_dependencies["service"]
    membership_repository = add_member_dependencies["membership_repository"]
    session = add_member_dependencies["session"]

    # Simulate a PostgreSQL unique-constraint violation.
    original_error = MockDatabaseError(
        constraint_name="uq_organization_member",
    )
    integrity_error = IntegrityError(
        "INSERT INTO organization_members",
        {},
        original_error,
    )

    membership_repository.create = AsyncMock(side_effect=integrity_error)

    with pytest.raises(ConflictError) as exc_info:
        await service.add_member(
            actor_user_id=add_member_dependencies["actor_user_id"],
            organization_id=add_member_dependencies["organization_id"],
            email="agent@example.com",
            role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "MEMBERSHIP_ALREADY_EXISTS"

    # Verify that the transaction context received the original exception.
    transaction = session.begin.return_value
    transaction.__aexit__.assert_awaited_once()

    exit_args = transaction.__aexit__.await_args.args
    assert exit_args[0] is IntegrityError
    assert exit_args[1] is integrity_error


@pytest.mark.asyncio
async def test_add_member_detects_constraint_name_from_diag(
    add_member_dependencies: dict[str, Any],
) -> None:
    """Detect the membership constraint through the driver's diagnostic object."""
    service = add_member_dependencies["service"]
    membership_repository = add_member_dependencies["membership_repository"]

    # Some database drivers expose the constraint name through .diag.
    original_error = MockDatabaseError(
        diagnostic_constraint_name="uq_organization_member",
    )
    integrity_error = IntegrityError(
        "INSERT INTO organization_members",
        {},
        original_error,
    )

    membership_repository.create = AsyncMock(side_effect=integrity_error)

    with pytest.raises(ConflictError) as exc_info:
        await service.add_member(
            actor_user_id=add_member_dependencies["actor_user_id"],
            organization_id=add_member_dependencies["organization_id"],
            email="agent@example.com",
            role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "MEMBERSHIP_ALREADY_EXISTS"


@pytest.mark.asyncio
async def test_add_member_propagates_unrelated_integrity_error(
    add_member_dependencies: dict[str, Any],
) -> None:
    """Do not misclassify unrelated database constraint violations."""
    service = add_member_dependencies["service"]
    membership_repository = add_member_dependencies["membership_repository"]
    session = add_member_dependencies["session"]

    # Simulate a foreign-key constraint violation.
    original_error = MockDatabaseError(
        constraint_name="fk_organization_members_user_id",
    )
    integrity_error = IntegrityError(
        "INSERT INTO organization_members",
        {},
        original_error,
    )

    membership_repository.create = AsyncMock(side_effect=integrity_error)

    with pytest.raises(IntegrityError) as exc_info:
        await service.add_member(
            actor_user_id=add_member_dependencies["actor_user_id"],
            organization_id=add_member_dependencies["organization_id"],
            email="agent@example.com",
            role=OrganizationRole.AGENT,
        )

    # The original database error must propagate unchanged.
    assert exc_info.value is integrity_error

    # Verify that the transaction context received the original exception.
    transaction = session.begin.return_value
    transaction.__aexit__.assert_awaited_once()

    exit_args = transaction.__aexit__.await_args.args
    assert exit_args[0] is IntegrityError
    assert exit_args[1] is integrity_error


# ---------------------------------------------------------------------------
# get_member() tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_member_success(
    service_dependencies: dict[str, Any],
) -> None:
    """Retrieve a specific member from an organization."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]

    actor_user_id = uuid4()
    target_user_id = uuid4()
    organization_id = uuid4()

    actor_membership = MagicMock(role=OrganizationRole.ADMIN)
    target_membership = MagicMock(
        user_id=target_user_id,
        organization_id=organization_id,
        role=OrganizationRole.AGENT,
    )

    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[actor_membership, target_membership]
    )

    result = await service.get_member(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        user_id=target_user_id,
    )

    assert result is target_membership
    assert membership_repository.get_by_user_and_organization.await_count == 2


@pytest.mark.asyncio
async def test_get_member_rejects_non_member(
    service_dependencies: dict[str, Any],
) -> None:
    """Hide organization details from users who are not members."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]

    membership_repository.get_by_user_and_organization = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_member(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            user_id=uuid4(),
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"

    # The target membership must not be queried after authorization fails.
    membership_repository.get_by_user_and_organization.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_member_rejects_nonexistent_target(
    service_dependencies: dict[str, Any],
) -> None:
    """Raise NotFoundError when the requested organization member does not exist."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]

    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[MagicMock(role=OrganizationRole.ADMIN), None]
    )

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_member(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            user_id=uuid4(),
        )

    assert exc_info.value.code == "ORGANIZATION_MEMBER_NOT_FOUND"


# ---------------------------------------------------------------------------
# get_organization_members() tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "actor_role",
    [
        OrganizationRole.ADMIN,
        OrganizationRole.AGENT,
    ],
)
async def test_get_organization_members_success(
    service_dependencies: dict[str, Any],
    actor_role: OrganizationRole,
) -> None:
    """Allow ADMIN and AGENT to retrieve all organization members."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]

    organization_id = uuid4()

    expected_members = [
        MagicMock(role=OrganizationRole.ADMIN),
        MagicMock(role=OrganizationRole.AGENT),
        MagicMock(role=OrganizationRole.CUSTOMER),
    ]

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=actor_role),
    )
    membership_repository.get_all_by_organization = AsyncMock(
        return_value=expected_members,
    )

    result = await service.get_organization_members(
        actor_user_id=uuid4(),
        organization_id=organization_id,
    )

    assert result == expected_members

    membership_repository.get_by_user_and_organization.assert_awaited_once()
    membership_repository.get_all_by_organization.assert_awaited_once_with(
        organization_id,
    )


@pytest.mark.asyncio
async def test_get_organization_members_rejects_customer(
    service_dependencies: dict[str, Any],
) -> None:
    """Prevent CUSTOMER members from retrieving the complete member list."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.CUSTOMER),
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.get_organization_members(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
        )

    assert exc_info.value.code == "INSUFFICIENT_PERMISSIONS"

    # The repository must not retrieve the member list.
    membership_repository.get_all_by_organization.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_organization_members_rejects_non_member(
    service_dependencies: dict[str, Any],
) -> None:
    """Prevent non-members from retrieving an organization's member list."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=None,
    )

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_organization_members(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"

    membership_repository.get_all_by_organization.assert_not_awaited()


# ---------------------------------------------------------------------------
# get_user_memberships() tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_user_memberships_success(
    service_dependencies: dict[str, Any],
) -> None:
    """Retrieve all organization memberships belonging to a user."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]

    user_id = uuid4()

    expected_memberships = [
        MagicMock(organization_id=uuid4()),
        MagicMock(organization_id=uuid4()),
    ]

    membership_repository.get_all_by_user = AsyncMock(return_value=expected_memberships)

    result = await service.get_user_memberships(user_id)

    assert result == expected_memberships
    membership_repository.get_all_by_user.assert_awaited_once_with(user_id)


@pytest.mark.asyncio
async def test_get_user_memberships_returns_empty_list(
    service_dependencies: dict[str, Any],
) -> None:
    """Return an empty list when a user has no organization memberships."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]

    user_id = uuid4()
    membership_repository.get_all_by_user = AsyncMock(return_value=[])

    result = await service.get_user_memberships(user_id)

    assert result == []
    membership_repository.get_all_by_user.assert_awaited_once_with(user_id)


# ---------------------------------------------------------------------------
# update_member_role() tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_member_role_success(
    service_dependencies: dict[str, Any],
) -> None:
    """Update an organization member's role successfully."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]
    organization_repository = service_dependencies["organization_repository"]

    organization_id = uuid4()
    target_membership = MagicMock(role=OrganizationRole.CUSTOMER)

    organization_repository.get_by_id_for_update = AsyncMock(return_value=MagicMock())

    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[
            MagicMock(role=OrganizationRole.ADMIN),
            target_membership,
        ]
    )

    updated_membership = MagicMock(role=OrganizationRole.AGENT)
    membership_repository.update = AsyncMock(return_value=updated_membership)

    result = await service.update_member_role(
        actor_user_id=uuid4(),
        organization_id=organization_id,
        user_id=uuid4(),
        new_role=OrganizationRole.AGENT,
    )

    assert result is updated_membership
    assert target_membership.role == OrganizationRole.AGENT

    membership_repository.update.assert_awaited_once_with(target_membership)

    # A non-admin target does not require the last-admin check.
    membership_repository.get_all_by_organization.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_member_role_rejects_non_admin(
    service_dependencies: dict[str, Any],
) -> None:
    """Prevent non-administrators from changing member roles."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]
    organization_repository = service_dependencies["organization_repository"]

    organization_repository.get_by_id_for_update = AsyncMock(return_value=MagicMock())

    membership_repository.get_by_user_and_organization = AsyncMock(
        return_value=MagicMock(role=OrganizationRole.AGENT)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.update_member_role(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            user_id=uuid4(),
            new_role=OrganizationRole.CUSTOMER,
        )

    assert exc_info.value.code == "ADMIN_REQUIRED"
    membership_repository.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_member_role_rejects_nonexistent_organization(
    service_dependencies: dict[str, Any],
) -> None:
    """Reject role updates when the organization does not exist."""
    service = service_dependencies["service"]
    organization_repository = service_dependencies["organization_repository"]
    membership_repository = service_dependencies["membership_repository"]

    organization_repository.get_by_id_for_update = AsyncMock(return_value=None)

    with pytest.raises(NotFoundError) as exc_info:
        await service.update_member_role(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            user_id=uuid4(),
            new_role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"
    membership_repository.get_by_user_and_organization.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_member_role_rejects_nonexistent_target(
    service_dependencies: dict[str, Any],
) -> None:
    """Reject role updates when the target is not an organization member."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]
    organization_repository = service_dependencies["organization_repository"]

    organization_repository.get_by_id_for_update = AsyncMock(return_value=MagicMock())

    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[
            MagicMock(role=OrganizationRole.ADMIN),
            None,
        ]
    )

    with pytest.raises(NotFoundError) as exc_info:
        await service.update_member_role(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            user_id=uuid4(),
            new_role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "ORGANIZATION_MEMBER_NOT_FOUND"
    membership_repository.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_member_role_prevents_last_admin_demotion(
    service_dependencies: dict[str, Any],
) -> None:
    """Prevent demotion when the target is the organization's last administrator."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]
    organization_repository = service_dependencies["organization_repository"]

    organization_repository.get_by_id_for_update = AsyncMock(return_value=MagicMock())

    target_membership = MagicMock(role=OrganizationRole.ADMIN)

    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[
            MagicMock(role=OrganizationRole.ADMIN),
            target_membership,
        ]
    )

    membership_repository.get_all_by_organization = AsyncMock(
        return_value=[target_membership]
    )

    with pytest.raises(ConflictError) as exc_info:
        await service.update_member_role(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            user_id=uuid4(),
            new_role=OrganizationRole.AGENT,
        )

    assert exc_info.value.code == "LAST_ADMIN_REQUIRED"
    membership_repository.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_member_role_allows_demotion_when_another_admin_exists(
    service_dependencies: dict[str, Any],
) -> None:
    """Allow administrator demotion when another administrator remains."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]
    organization_repository = service_dependencies["organization_repository"]

    organization_repository.get_by_id_for_update = AsyncMock(return_value=MagicMock())

    target_membership = MagicMock(role=OrganizationRole.ADMIN)
    another_admin = MagicMock(role=OrganizationRole.ADMIN)

    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[
            another_admin,
            target_membership,
        ]
    )

    membership_repository.get_all_by_organization = AsyncMock(
        return_value=[target_membership, another_admin]
    )

    membership_repository.update = AsyncMock(return_value=target_membership)

    result = await service.update_member_role(
        actor_user_id=uuid4(),
        organization_id=uuid4(),
        user_id=uuid4(),
        new_role=OrganizationRole.AGENT,
    )

    assert result is target_membership
    assert target_membership.role == OrganizationRole.AGENT

    membership_repository.update.assert_awaited_once_with(target_membership)


@pytest.mark.asyncio
async def test_update_member_role_keeps_admin_role_without_demotion_check(
    service_dependencies: dict[str, Any],
) -> None:
    """Allow an administrator to retain their existing administrator role."""
    service = service_dependencies["service"]
    membership_repository = service_dependencies["membership_repository"]
    organization_repository = service_dependencies["organization_repository"]

    organization_repository.get_by_id_for_update = AsyncMock(return_value=MagicMock())

    target_membership = MagicMock(role=OrganizationRole.ADMIN)

    membership_repository.get_by_user_and_organization = AsyncMock(
        side_effect=[
            MagicMock(role=OrganizationRole.ADMIN),
            target_membership,
        ]
    )

    membership_repository.update = AsyncMock(return_value=target_membership)

    result = await service.update_member_role(
        actor_user_id=uuid4(),
        organization_id=uuid4(),
        user_id=uuid4(),
        new_role=OrganizationRole.ADMIN,
    )

    assert result is target_membership

    # Keeping the ADMIN role should not trigger the last-admin check.
    membership_repository.get_all_by_organization.assert_not_awaited()
    membership_repository.update.assert_awaited_once_with(target_membership)
