"""Async unit tests for the TagService."""

from types import SimpleNamespace
from typing import Any, Self, cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import OrganizationRole, Tag
from app.schemas.tag import TagCreate
from app.services.tag import TagService

# ======================================================================
# HELPERS
# ======================================================================


def async_mock(
    service: TagService,
    repository_name: str,
    method_name: str,
) -> AsyncMock:
    """Retrieve an asynchronous repository mock."""

    repository = getattr(cast(Any, service), repository_name)
    return cast(AsyncMock, getattr(repository, method_name))


class FakeTransaction:
    """Simulate an asynchronous database transaction."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object,
    ) -> bool:
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True

        return False


@pytest.fixture
def transaction() -> FakeTransaction:
    """Provide a fake transaction."""

    return FakeTransaction()


@pytest.fixture
def service(transaction: FakeTransaction) -> TagService:
    """Create a TagService with mocked repositories."""

    session = MagicMock(spec=AsyncSession)
    session.begin.return_value = transaction

    tag_service = TagService(session=session)

    mocked_service = cast(Any, tag_service)

    mocked_service.membership_repository = MagicMock()
    mocked_service.tag_repository = MagicMock()

    mocked_service.membership_repository.get_by_user_and_organization = AsyncMock()
    mocked_service.tag_repository.get_by_id = AsyncMock()
    mocked_service.tag_repository.get_by_name = AsyncMock()
    mocked_service.tag_repository.create = AsyncMock()

    return tag_service


@pytest.fixture
def actor_user_id() -> UUID:
    return uuid4()


@pytest.fixture
def organization_id() -> UUID:
    return uuid4()


@pytest.fixture
def tag_id() -> UUID:
    return uuid4()


@pytest.fixture
def tag_data() -> TagCreate:
    return TagCreate(name="billing")


def create_membership(role: OrganizationRole) -> SimpleNamespace:
    """Create a mock organization membership."""

    return SimpleNamespace(role=role)


def create_tag(
    organization_id: UUID,
    name: str = "billing",
) -> MagicMock:
    """Create a mocked tag."""

    tag = MagicMock(spec=Tag)
    tag.id = uuid4()
    tag.organization_id = organization_id
    tag.name = name

    return tag


def configure_membership(
    service: TagService,
    role: OrganizationRole,
) -> None:
    """Configure the membership repository."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = create_membership(role)


# ======================================================================
# CREATE TAG
# ======================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role",
    [
        OrganizationRole.AGENT,
        OrganizationRole.ADMIN,
    ],
)
async def test_agent_and_admin_can_create_tag(
    role: OrganizationRole,
    service: TagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_data: TagCreate,
) -> None:
    """Agents and administrators should be able to create tags."""

    configure_membership(service, role)

    tag = create_tag(
        organization_id=organization_id,
        name=tag_data.name,
    )

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).return_value = None

    async_mock(
        service,
        "tag_repository",
        "create",
    ).return_value = tag

    result = await service.create_tag(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        tag_data=tag_data,
    )

    assert result == tag
    assert transaction.committed is True
    assert transaction.rolled_back is False

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).assert_awaited_once_with(
        user_id=actor_user_id,
        organization_id=organization_id,
    )

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).assert_awaited_once_with(
        name=tag_data.name,
        organization_id=organization_id,
    )

    async_mock(
        service,
        "tag_repository",
        "create",
    ).assert_awaited_once()


@pytest.mark.asyncio
async def test_customer_cannot_create_tag(
    service: TagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_data: TagCreate,
) -> None:
    """Customers should not be allowed to create organization tags."""

    configure_membership(service, OrganizationRole.CUSTOMER)

    with pytest.raises(ForbiddenError):
        await service.create_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            tag_data=tag_data,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).assert_not_awaited()

    async_mock(
        service,
        "tag_repository",
        "create",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_create_tag_fails_when_actor_is_not_member(
    service: TagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_data: TagCreate,
) -> None:
    """Non-members should not be able to create organization tags."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.create_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            tag_data=tag_data,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).assert_not_awaited()

    async_mock(
        service,
        "tag_repository",
        "create",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_create_tag_fails_when_tag_already_exists(
    service: TagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_data: TagCreate,
) -> None:
    """A duplicate tag name should raise ConflictError."""

    configure_membership(service, OrganizationRole.AGENT)

    existing_tag = create_tag(
        organization_id=organization_id,
        name=tag_data.name,
    )

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).return_value = existing_tag

    with pytest.raises(ConflictError):
        await service.create_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            tag_data=tag_data,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "tag_repository",
        "create",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_create_tag_handles_database_unique_constraint(
    service: TagService,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_data: TagCreate,
) -> None:
    """A database uniqueness violation should raise ConflictError."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).return_value = None

    async_mock(
        service,
        "tag_repository",
        "create",
    ).side_effect = IntegrityError(
        "INSERT INTO tags",
        {},
        Exception("duplicate tag"),
    )

    with pytest.raises(ConflictError):
        await service.create_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            tag_data=tag_data,
        )

    async_mock(
        service,
        "tag_repository",
        "create",
    ).assert_awaited_once()


# ======================================================================
# GET TAG
# ======================================================================


@pytest.mark.asyncio
async def test_get_tag_returns_tag_for_organization_member(
    service: TagService,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_id: UUID,
) -> None:
    """An organization member should be able to retrieve a tag."""

    configure_membership(service, OrganizationRole.AGENT)

    tag = create_tag(organization_id=organization_id)
    tag.id = tag_id

    async_mock(
        service,
        "tag_repository",
        "get_by_id",
    ).return_value = tag

    result = await service.get_tag(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        tag_id=tag_id,
    )

    assert result == tag

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).assert_awaited_once_with(
        user_id=actor_user_id,
        organization_id=organization_id,
    )

    async_mock(
        service,
        "tag_repository",
        "get_by_id",
    ).assert_awaited_once_with(
        tag_id=tag_id,
        organization_id=organization_id,
    )


@pytest.mark.asyncio
async def test_customer_can_retrieve_tag(
    service: TagService,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_id: UUID,
) -> None:
    """Customers who belong to the organization can retrieve tags."""

    configure_membership(service, OrganizationRole.CUSTOMER)

    tag = create_tag(organization_id=organization_id)
    tag.id = tag_id

    async_mock(
        service,
        "tag_repository",
        "get_by_id",
    ).return_value = tag

    result = await service.get_tag(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        tag_id=tag_id,
    )

    assert result == tag


@pytest.mark.asyncio
async def test_get_tag_fails_when_actor_is_not_member(
    service: TagService,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_id: UUID,
) -> None:
    """Non-members should not retrieve organization tags."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.get_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            tag_id=tag_id,
        )

    async_mock(
        service,
        "tag_repository",
        "get_by_id",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_get_tag_fails_when_tag_does_not_exist(
    service: TagService,
    actor_user_id: UUID,
    organization_id: UUID,
    tag_id: UUID,
) -> None:
    """Retrieving a nonexistent tag should raise NotFoundError."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "tag_repository",
        "get_by_id",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.get_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            tag_id=tag_id,
        )

    async_mock(
        service,
        "tag_repository",
        "get_by_id",
    ).assert_awaited_once_with(
        tag_id=tag_id,
        organization_id=organization_id,
    )
