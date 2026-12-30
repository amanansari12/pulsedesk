"""Async unit tests for the TicketTagService."""

from types import SimpleNamespace
from typing import Any, Self, cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import OrganizationRole, Tag, Ticket, TicketTag
from app.schemas.tag import TagCreate
from app.services.ticket_tag import TicketTagService

# ======================================================================
# HELPERS
# ======================================================================


def async_mock(
    service: TicketTagService,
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
def service(transaction: FakeTransaction) -> TicketTagService:
    """Create a TicketTagService with mocked repositories."""

    session = MagicMock(spec=AsyncSession)
    session.begin.return_value = transaction

    ticket_tag_service = TicketTagService(session=session)

    mocked_service = cast(Any, ticket_tag_service)

    mocked_service.membership_repository = MagicMock()
    mocked_service.ticket_repository = MagicMock()
    mocked_service.tag_repository = MagicMock()
    mocked_service.ticket_tag_repository = MagicMock()

    repository_methods = [
        (
            "membership_repository",
            ["get_by_user_and_organization"],
        ),
        (
            "ticket_repository",
            ["get_by_id_for_update"],
        ),
        (
            "tag_repository",
            ["get_by_name", "create"],
        ),
        (
            "ticket_tag_repository",
            ["get_by_ticket_and_tag", "create", "delete"],
        ),
    ]

    for repository_name, methods in repository_methods:
        repository = getattr(ticket_tag_service, repository_name)

        for method_name in methods:
            setattr(repository, method_name, AsyncMock())

    return ticket_tag_service


@pytest.fixture
def actor_user_id() -> UUID:
    return uuid4()


@pytest.fixture
def organization_id() -> UUID:
    return uuid4()


@pytest.fixture
def ticket_id() -> UUID:
    return uuid4()


@pytest.fixture
def tag_id() -> UUID:
    return uuid4()


@pytest.fixture
def tag_data() -> TagCreate:
    return TagCreate(name="billing")


@pytest.fixture
def ticket(
    ticket_id: UUID,
    organization_id: UUID,
) -> MagicMock:
    """Create a mocked ticket."""

    ticket_mock = MagicMock(spec=Ticket)
    ticket_mock.id = ticket_id
    ticket_mock.organization_id = organization_id

    return ticket_mock


def create_membership(
    role: OrganizationRole,
) -> SimpleNamespace:
    """Create a mock organization membership."""

    return SimpleNamespace(role=role)


def create_tag(
    organization_id: UUID,
    name: str = "billing",
    tag_id: UUID | None = None,
) -> MagicMock:
    """Create a mocked organization tag."""

    tag = MagicMock(spec=Tag)
    tag.id = tag_id or uuid4()
    tag.organization_id = organization_id
    tag.name = name

    return tag


def create_ticket_tag(
    organization_id: UUID,
    ticket_id: UUID,
    tag_id: UUID,
) -> MagicMock:
    """Create a mocked ticket-tag association."""

    ticket_tag = MagicMock(spec=TicketTag)
    ticket_tag.organization_id = organization_id
    ticket_tag.ticket_id = ticket_id
    ticket_tag.tag_id = tag_id

    return ticket_tag


def configure_membership(
    service: TicketTagService,
    role: OrganizationRole,
) -> None:
    """Configure the membership repository response."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = create_membership(role)


def configure_ticket(
    service: TicketTagService,
    ticket: MagicMock,
) -> None:
    """Configure the ticket repository response."""

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket


# ======================================================================
# ADD TAG TO TICKET
# ======================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role",
    [
        OrganizationRole.AGENT,
        OrganizationRole.ADMIN,
    ],
)
async def test_agent_and_admin_can_add_existing_tag_to_ticket(
    role: OrganizationRole,
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    tag_data: TagCreate,
) -> None:
    """Agents and administrators can associate existing tags with tickets."""

    configure_membership(service, role)
    configure_ticket(service, ticket)

    tag = create_tag(
        organization_id=organization_id,
        name=tag_data.name,
    )

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).return_value = tag

    async_mock(
        service,
        "ticket_tag_repository",
        "get_by_ticket_and_tag",
    ).return_value = None

    association = create_ticket_tag(
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag.id,
    )

    async_mock(
        service,
        "ticket_tag_repository",
        "create",
    ).return_value = association

    result = await service.add_tag(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_data=tag_data,
    )

    assert result == association
    assert transaction.committed is True
    assert transaction.rolled_back is False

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
    ).assert_not_awaited()

    async_mock(
        service,
        "ticket_tag_repository",
        "create",
    ).assert_awaited_once()


@pytest.mark.asyncio
async def test_add_tag_creates_tag_when_it_does_not_exist(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    tag_data: TagCreate,
) -> None:
    """A missing organization tag should be created before association."""

    configure_membership(service, OrganizationRole.AGENT)
    configure_ticket(service, ticket)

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

    async_mock(
        service,
        "ticket_tag_repository",
        "get_by_ticket_and_tag",
    ).return_value = None

    association = create_ticket_tag(
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag.id,
    )

    async_mock(
        service,
        "ticket_tag_repository",
        "create",
    ).return_value = association

    result = await service.add_tag(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_data=tag_data,
    )

    assert result == association
    assert transaction.committed is True

    async_mock(
        service,
        "tag_repository",
        "create",
    ).assert_awaited_once()

    async_mock(
        service,
        "ticket_tag_repository",
        "create",
    ).assert_awaited_once()


@pytest.mark.asyncio
async def test_add_tag_returns_existing_association(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    tag_data: TagCreate,
) -> None:
    """Adding an already-associated tag should not create a duplicate."""

    configure_membership(service, OrganizationRole.AGENT)
    configure_ticket(service, ticket)

    tag = create_tag(
        organization_id=organization_id,
        name=tag_data.name,
    )

    existing_association = create_ticket_tag(
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag.id,
    )

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).return_value = tag

    async_mock(
        service,
        "ticket_tag_repository",
        "get_by_ticket_and_tag",
    ).return_value = existing_association

    result = await service.add_tag(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_data=tag_data,
    )

    assert result == existing_association
    assert transaction.committed is True

    async_mock(
        service,
        "ticket_tag_repository",
        "create",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_customer_cannot_add_tag_to_ticket(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_data: TagCreate,
) -> None:
    """Customers cannot manage ticket tags."""

    configure_membership(service, OrganizationRole.CUSTOMER)

    with pytest.raises(ForbiddenError):
        await service.add_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            tag_data=tag_data,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).assert_not_awaited()

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).assert_not_awaited()

    async_mock(
        service,
        "ticket_tag_repository",
        "create",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_add_tag_fails_when_actor_is_not_organization_member(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_data: TagCreate,
) -> None:
    """Non-members cannot add tags to organization tickets."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.add_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            tag_data=tag_data,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).assert_not_awaited()

    async_mock(
        service,
        "tag_repository",
        "get_by_name",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_add_tag_fails_when_ticket_does_not_exist(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_data: TagCreate,
) -> None:
    """Tags cannot be associated with nonexistent tickets."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.add_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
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
        "ticket_tag_repository",
        "create",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_add_tag_handles_database_integrity_error(
    service: TicketTagService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    tag_data: TagCreate,
) -> None:
    """Database integrity violations should raise ConflictError."""

    configure_membership(service, OrganizationRole.AGENT)
    configure_ticket(service, ticket)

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
        await service.add_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            tag_data=tag_data,
        )


# ======================================================================
# REMOVE TAG FROM TICKET
# ======================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role",
    [
        OrganizationRole.AGENT,
        OrganizationRole.ADMIN,
    ],
)
async def test_agent_and_admin_can_remove_tag_from_ticket(
    role: OrganizationRole,
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_id: UUID,
    ticket: MagicMock,
) -> None:
    """Agents and administrators can remove ticket-tag associations."""

    configure_membership(service, role)
    configure_ticket(service, ticket)

    association = create_ticket_tag(
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag_id,
    )

    async_mock(
        service,
        "ticket_tag_repository",
        "get_by_ticket_and_tag",
    ).return_value = association

    await service.remove_tag(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag_id,
    )

    assert transaction.committed is True
    assert transaction.rolled_back is False

    async_mock(
        service,
        "ticket_tag_repository",
        "get_by_ticket_and_tag",
    ).assert_awaited_once_with(
        ticket_id=ticket_id,
        tag_id=tag_id,
        organization_id=organization_id,
    )

    async_mock(
        service,
        "ticket_tag_repository",
        "delete",
    ).assert_awaited_once_with(association)


@pytest.mark.asyncio
async def test_remove_tag_does_not_delete_tag_record(
    service: TicketTagService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_id: UUID,
    ticket: MagicMock,
) -> None:
    """Removing an association must not delete the organization tag."""

    configure_membership(service, OrganizationRole.AGENT)
    configure_ticket(service, ticket)

    association = create_ticket_tag(
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag_id,
    )

    async_mock(
        service,
        "ticket_tag_repository",
        "get_by_ticket_and_tag",
    ).return_value = association

    await service.remove_tag(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag_id,
    )

    async_mock(
        service,
        "ticket_tag_repository",
        "delete",
    ).assert_awaited_once_with(association)

    cast(Any, service.tag_repository).delete.assert_not_called()


@pytest.mark.asyncio
async def test_customer_cannot_remove_tag_from_ticket(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_id: UUID,
) -> None:
    """Customers cannot remove ticket-tag associations."""

    configure_membership(service, OrganizationRole.CUSTOMER)

    with pytest.raises(ForbiddenError):
        await service.remove_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            tag_id=tag_id,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).assert_not_awaited()

    async_mock(
        service,
        "ticket_tag_repository",
        "delete",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_remove_tag_fails_when_actor_is_not_member(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_id: UUID,
) -> None:
    """Non-members cannot remove organization ticket tags."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.remove_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            tag_id=tag_id,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).assert_not_awaited()

    async_mock(
        service,
        "ticket_tag_repository",
        "delete",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_remove_tag_fails_when_ticket_does_not_exist(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_id: UUID,
) -> None:
    """A tag cannot be removed from a nonexistent ticket."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.remove_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            tag_id=tag_id,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_tag_repository",
        "delete",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_remove_tag_fails_when_association_does_not_exist(
    service: TicketTagService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    tag_id: UUID,
    ticket: MagicMock,
) -> None:
    """Removing a nonexistent association should raise NotFoundError."""

    configure_membership(service, OrganizationRole.AGENT)
    configure_ticket(service, ticket)

    async_mock(
        service,
        "ticket_tag_repository",
        "get_by_ticket_and_tag",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.remove_tag(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            tag_id=tag_id,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_tag_repository",
        "delete",
    ).assert_not_awaited()
