"""Unit tests for the OrganizationService."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, call
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.db.models import Organization, OrganizationMember, OrganizationRole
from app.schemas.organization import OrganizationCreate
from app.services.organization import OrganizationService


def get_await_args(mock: AsyncMock) -> tuple[Any, ...]:
    """Return positional arguments from an awaited mock."""

    call_args = mock.await_args

    assert call_args is not None, "Expected mock to have been awaited."

    return call_args.args


@pytest.fixture
def mock_session() -> AsyncMock:
    """Provide a mocked asynchronous database session."""

    session = AsyncMock(spec=AsyncSession)

    transaction = MagicMock()
    transaction.__aenter__ = AsyncMock(return_value=None)
    transaction.__aexit__ = AsyncMock(return_value=False)

    session.begin.return_value = transaction

    return session


@pytest.fixture
def organization() -> Organization:
    """Provide a sample organization."""

    return Organization(
        id=uuid4(),
        name="PulseDesk",
        slug="pulsedesk",
    )


@pytest.fixture
def organization_data() -> OrganizationCreate:
    """Provide valid organization creation data."""

    return OrganizationCreate(
        name="PulseDesk",
        slug="pulsedesk",
    )


@pytest.fixture
def user_id():
    """Provide a sample user UUID."""

    return uuid4()


def assert_transaction_committed(mock_session: AsyncMock) -> None:
    """Verify that the transaction exited without an exception."""

    transaction = mock_session.begin.return_value

    transaction.__aexit__.assert_awaited_once_with(
        None,
        None,
        None,
    )


def assert_transaction_rolled_back(
    mock_session: AsyncMock,
    expected_exception: type[BaseException],
) -> None:
    """Verify that an exception reached the transaction context manager."""

    transaction = mock_session.begin.return_value

    transaction.__aexit__.assert_awaited_once()

    args = transaction.__aexit__.await_args.args

    assert args[0] is expected_exception
    assert args[1] is not None


# ---------------------------------------------------------
# create_organization()
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_create_organization_successfully(
    mock_session: AsyncMock,
    organization: Organization,
    organization_data: OrganizationCreate,
    user_id,
) -> None:
    """Test creating an organization and assigning its creator as admin."""

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.UserRepository",
        ) as user_repository_class,
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
        patch(
            "app.services.organization.SLAPolicyRepository",
        ) as sla_policy_repository_class,
    ):
        user_repository = user_repository_class.return_value
        user_repository.get_by_id = AsyncMock(
            return_value=MagicMock(),
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_slug = AsyncMock(
            return_value=None,
        )
        organization_repository.create = AsyncMock(
            return_value=organization,
        )

        membership_repository = membership_repository_class.return_value
        membership_repository.create = AsyncMock()

        sla_policy_repository = sla_policy_repository_class.return_value
        sla_policy_repository.create = AsyncMock()

        service = OrganizationService(mock_session)

        result = await service.create_organization(
            user_id,
            organization_data,
        )

    assert result is organization

    user_repository.get_by_id.assert_awaited_once_with(user_id)

    organization_repository.get_by_slug.assert_awaited_once_with(
        organization_data.slug,
    )

    organization_repository.create.assert_awaited_once()

    created_organization = get_await_args(
        organization_repository.create,
    )[0]

    assert created_organization.name == organization_data.name
    assert created_organization.slug == organization_data.slug

    membership_repository.create.assert_awaited_once()

    created_membership = get_await_args(
        membership_repository.create,
    )[0]

    assert isinstance(created_membership, OrganizationMember)
    assert created_membership.organization_id == organization.id
    assert created_membership.user_id == user_id
    assert created_membership.role == OrganizationRole.ADMIN

    assert sla_policy_repository.create.await_count == 2
    created_policies = [c.args[0] for c in sla_policy_repository.create.await_args_list]
    assert [
        (
            p.organization_id,
            p.priority.value,
            p.first_response_minutes,
            p.resolution_minutes,
        )
        for p in created_policies
    ] == [
        (organization.id, "high", 30, 240),
        (organization.id, "normal", 120, 1440),
    ]

    assert_transaction_committed(mock_session)


@pytest.mark.asyncio
async def test_create_organization_raises_not_found_when_user_does_not_exist(
    mock_session: AsyncMock,
    organization_data: OrganizationCreate,
    user_id,
) -> None:
    """Test organization creation when the creator does not exist."""

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.UserRepository",
        ) as user_repository_class,
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
    ):
        user_repository = user_repository_class.return_value
        user_repository.get_by_id = AsyncMock(return_value=None)

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_slug = AsyncMock()
        organization_repository.create = AsyncMock()

        membership_repository = membership_repository_class.return_value
        membership_repository.create = AsyncMock()

        service = OrganizationService(mock_session)

        with pytest.raises(NotFoundError) as exc_info:
            await service.create_organization(
                user_id,
                organization_data,
            )

    assert exc_info.value.code == "USER_NOT_FOUND"

    user_repository.get_by_id.assert_awaited_once_with(user_id)

    organization_repository.get_by_slug.assert_not_awaited()
    organization_repository.create.assert_not_awaited()
    membership_repository.create.assert_not_awaited()

    assert_transaction_rolled_back(
        mock_session,
        NotFoundError,
    )


@pytest.mark.asyncio
async def test_create_organization_rejects_existing_slug(
    mock_session: AsyncMock,
    organization: Organization,
    organization_data: OrganizationCreate,
    user_id,
) -> None:
    """Test that an existing organization slug is rejected."""

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.UserRepository",
        ) as user_repository_class,
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
    ):
        user_repository = user_repository_class.return_value
        user_repository.get_by_id = AsyncMock(
            return_value=MagicMock(),
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_slug = AsyncMock(
            return_value=organization,
        )
        organization_repository.create = AsyncMock()

        membership_repository = membership_repository_class.return_value
        membership_repository.create = AsyncMock()

        service = OrganizationService(mock_session)

        with pytest.raises(ConflictError) as exc_info:
            await service.create_organization(
                user_id,
                organization_data,
            )

    assert exc_info.value.code == "ORGANIZATION_SLUG_ALREADY_EXISTS"

    organization_repository.create.assert_not_awaited()
    membership_repository.create.assert_not_awaited()

    assert_transaction_rolled_back(
        mock_session,
        ConflictError,
    )


@pytest.mark.asyncio
async def test_create_organization_handles_duplicate_slug_integrity_error(
    mock_session: AsyncMock,
    organization_data: OrganizationCreate,
    user_id,
) -> None:
    """
    Test handling a duplicate slug caused by a concurrent request.

    The initial lookup finds no organization, but PostgreSQL rejects
    the insert because another request has already inserted that slug.
    """

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.UserRepository",
        ) as user_repository_class,
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
    ):
        user_repository = user_repository_class.return_value
        user_repository.get_by_id = AsyncMock(
            return_value=MagicMock(),
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_slug = AsyncMock(
            return_value=None,
        )
        organization_repository.create = AsyncMock(
            side_effect=IntegrityError(
                "duplicate slug",
                {},
                Exception("unique constraint violation"),
            ),
        )

        membership_repository = membership_repository_class.return_value
        membership_repository.create = AsyncMock()

        service = OrganizationService(mock_session)

        with pytest.raises(ConflictError) as exc_info:
            await service.create_organization(
                user_id,
                organization_data,
            )

    assert exc_info.value.code == "ORGANIZATION_SLUG_ALREADY_EXISTS"

    organization_repository.create.assert_awaited_once()
    membership_repository.create.assert_not_awaited()

    # The transaction receives the original database exception.
    assert_transaction_rolled_back(
        mock_session,
        IntegrityError,
    )


@pytest.mark.asyncio
async def test_create_organization_rolls_back_when_membership_creation_fails(
    mock_session: AsyncMock,
    organization: Organization,
    organization_data: OrganizationCreate,
    user_id,
) -> None:
    """Test that organization creation rolls back if membership creation fails."""

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.UserRepository",
        ) as user_repository_class,
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
    ):
        user_repository = user_repository_class.return_value
        user_repository.get_by_id = AsyncMock(
            return_value=MagicMock(),
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_slug = AsyncMock(
            return_value=None,
        )
        organization_repository.create = AsyncMock(
            return_value=organization,
        )

        membership_repository = membership_repository_class.return_value
        membership_repository.create = AsyncMock(
            side_effect=RuntimeError("Membership creation failed."),
        )

        service = OrganizationService(mock_session)

        with pytest.raises(RuntimeError):
            await service.create_organization(
                user_id,
                organization_data,
            )

    organization_repository.create.assert_awaited_once()
    membership_repository.create.assert_awaited_once()

    assert_transaction_rolled_back(
        mock_session,
        RuntimeError,
    )


# ---------------------------------------------------------
# get_organization()
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_organization_returns_organization_for_member(
    mock_session: AsyncMock,
    organization: Organization,
    user_id,
) -> None:
    """Test retrieving an organization when the user is a member."""

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
        patch(
            "app.services.organization.UserRepository",
        ),
    ):
        membership_repository = membership_repository_class.return_value
        membership_repository.get_by_user_and_organization = AsyncMock(
            return_value=MagicMock(),
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_id = AsyncMock(
            return_value=organization,
        )

        service = OrganizationService(mock_session)

        result = await service.get_organization(
            user_id,
            organization.id,
        )

    assert result is organization

    membership_repository.get_by_user_and_organization.assert_awaited_once_with(
        user_id,
        organization.id,
    )

    organization_repository.get_by_id.assert_awaited_once_with(
        organization.id,
    )


@pytest.mark.asyncio
async def test_get_organization_raises_not_found_for_non_member(
    mock_session: AsyncMock,
    organization: Organization,
    user_id,
) -> None:
    """Test that a non-member cannot retrieve an organization."""

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
        patch(
            "app.services.organization.UserRepository",
        ),
    ):
        membership_repository = membership_repository_class.return_value
        membership_repository.get_by_user_and_organization = AsyncMock(
            return_value=None,
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_id = AsyncMock()

        service = OrganizationService(mock_session)

        with pytest.raises(NotFoundError) as exc_info:
            await service.get_organization(
                user_id,
                organization.id,
            )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"

    # Do not query the organization after membership authorization fails.
    organization_repository.get_by_id.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_organization_raises_not_found_when_organization_missing(
    mock_session: AsyncMock,
    organization: Organization,
    user_id,
) -> None:
    """Test retrieval when membership exists but organization is missing."""

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
        patch(
            "app.services.organization.UserRepository",
        ),
    ):
        membership_repository = membership_repository_class.return_value
        membership_repository.get_by_user_and_organization = AsyncMock(
            return_value=MagicMock(),
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_id = AsyncMock(
            return_value=None,
        )

        service = OrganizationService(mock_session)

        with pytest.raises(NotFoundError) as exc_info:
            await service.get_organization(
                user_id,
                organization.id,
            )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"


# ---------------------------------------------------------
# get_user_organizations()
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_user_organizations_returns_empty_list(
    mock_session: AsyncMock,
    user_id,
) -> None:
    """Test retrieving organizations when the user has no memberships."""

    from unittest.mock import patch

    with (
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
        patch(
            "app.services.organization.UserRepository",
        ),
    ):
        membership_repository = membership_repository_class.return_value
        membership_repository.get_all_by_user = AsyncMock(
            return_value=[],
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_id = AsyncMock()

        service = OrganizationService(mock_session)

        result = await service.get_user_organizations(user_id)

    assert result == []

    membership_repository.get_all_by_user.assert_awaited_once_with(
        user_id,
    )

    organization_repository.get_by_id.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_user_organizations_returns_multiple_organizations(
    mock_session: AsyncMock,
    user_id,
) -> None:
    """Test retrieving all organizations associated with a user."""

    from unittest.mock import patch

    organization_one = Organization(
        id=uuid4(),
        name="Organization One",
        slug="organization-one",
    )

    organization_two = Organization(
        id=uuid4(),
        name="Organization Two",
        slug="organization-two",
    )

    membership_one = MagicMock()
    membership_one.organization_id = organization_one.id

    membership_two = MagicMock()
    membership_two.organization_id = organization_two.id

    with (
        patch(
            "app.services.organization.OrganizationRepository",
        ) as organization_repository_class,
        patch(
            "app.services.organization.OrganizationMemberRepository",
        ) as membership_repository_class,
        patch(
            "app.services.organization.UserRepository",
        ),
    ):
        membership_repository = membership_repository_class.return_value
        membership_repository.get_all_by_user = AsyncMock(
            return_value=[
                membership_one,
                membership_two,
            ],
        )

        organization_repository = organization_repository_class.return_value
        organization_repository.get_by_id = AsyncMock(
            side_effect=[
                organization_one,
                organization_two,
            ],
        )

        service = OrganizationService(mock_session)

        result = await service.get_user_organizations(user_id)

    assert result == [
        organization_one,
        organization_two,
    ]

    membership_repository.get_all_by_user.assert_awaited_once_with(
        user_id,
    )

    assert organization_repository.get_by_id.await_args_list == [
        call(organization_one.id),
        call(organization_two.id),
    ]
