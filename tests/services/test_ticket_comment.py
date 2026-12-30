"""Unit tests for the TicketCommentService."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Self, cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.db.models import OrganizationRole, Ticket, TicketComment, TicketEvent
from app.schemas.ticket_comment import TicketCommentCreate
from app.services.ticket_comment import TicketCommentService

# ======================================================================
# HELPERS
# ======================================================================


def async_mock(
    service: TicketCommentService,
    repository_name: str,
    method_name: str,
) -> AsyncMock:
    """Retrieve a mocked asynchronous method with the correct test type."""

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
def service(
    transaction: FakeTransaction,
) -> TicketCommentService:
    """Create a TicketCommentService with mocked repositories."""

    session = MagicMock(spec=AsyncSession)
    session.begin.return_value = transaction

    dispatcher = MagicMock()
    dispatcher.enqueue_webhook_delivery = AsyncMock()

    service = TicketCommentService(
        session=session,
        job_dispatcher=cast(Any, dispatcher),
    )

    mocked_service = cast(Any, service)

    mocked_service.membership_repository = MagicMock()
    mocked_service.ticket_repository = MagicMock()
    mocked_service.ticket_comment_repository = MagicMock()
    mocked_service.ticket_event_repository = MagicMock()
    mocked_service.webhook_delivery_repository = MagicMock()
    mocked_service.webhook_endpoint_repository = MagicMock()

    repository_methods = [
        (
            "membership_repository",
            ["get_by_user_and_organization"],
        ),
        (
            "ticket_repository",
            ["get_by_id", "get_by_id_for_update", "update"],
        ),
        (
            "ticket_comment_repository",
            ["create", "get_all_by_ticket"],
        ),
        (
            "ticket_event_repository",
            ["create"],
        ),
        (
            "webhook_delivery_repository",
            ["create"],
        ),
        (
            "webhook_endpoint_repository",
            ["get_active_by_event"],
        ),
    ]

    for repository_name, methods in repository_methods:
        repository = getattr(service, repository_name)

        for method_name in methods:
            setattr(repository, method_name, AsyncMock())

    async_mock(
        service,
        "webhook_endpoint_repository",
        "get_active_by_event",
    ).return_value = []

    return service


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
def ticket(
    actor_user_id: UUID,
    ticket_id: UUID,
) -> MagicMock:
    """Create a mocked ticket."""

    ticket_mock = MagicMock(spec=Ticket)
    ticket_mock.id = ticket_id
    ticket_mock.created_by = actor_user_id
    ticket_mock.first_response_at = None

    return ticket_mock


@pytest.fixture
def comment_data() -> TicketCommentCreate:
    return TicketCommentCreate(body="This is a test comment.")


def create_membership(
    role: OrganizationRole,
) -> SimpleNamespace:
    """Create a mock organization membership."""

    return SimpleNamespace(role=role)


def create_comment(
    organization_id: UUID,
    ticket_id: UUID,
    author_id: UUID,
) -> MagicMock:
    """Create a mocked ticket comment."""

    comment = MagicMock(spec=TicketComment)
    comment.id = uuid4()
    comment.organization_id = organization_id
    comment.ticket_id = ticket_id
    comment.author_id = author_id
    comment.body = "This is a test comment."

    return comment


def create_ticket_event() -> MagicMock:
    """Create a mocked ticket event."""

    event = MagicMock(spec=TicketEvent)
    event.id = uuid4()
    event.created_at = datetime.now(UTC)
    event.event_metadata = {
        "comment_id": str(uuid4()),
        "author_id": str(uuid4()),
    }

    return event


def configure_comment_creation(
    service: TicketCommentService,
    organization_id: UUID,
    ticket_id: UUID,
    actor_user_id: UUID,
) -> MagicMock:
    """Configure comment and event repository responses."""

    comment = create_comment(
        organization_id=organization_id,
        ticket_id=ticket_id,
        author_id=actor_user_id,
    )

    async_mock(
        service,
        "ticket_comment_repository",
        "create",
    ).return_value = comment

    async_mock(
        service,
        "ticket_event_repository",
        "create",
    ).return_value = create_ticket_event()

    return comment


def configure_membership(
    service: TicketCommentService,
    role: OrganizationRole,
) -> None:
    """Configure the membership repository response."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = create_membership(role)


# ======================================================================
# ADD COMMENT
# ======================================================================


@pytest.mark.asyncio
async def test_customer_can_add_comment_to_own_ticket(
    service: TicketCommentService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """Customers should be able to comment on their own tickets."""

    configure_membership(service, OrganizationRole.CUSTOMER)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    comment = configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    result = await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    assert result == comment
    assert transaction.committed is True
    assert ticket.first_response_at is None

    async_mock(
        service,
        "ticket_comment_repository",
        "create",
    ).assert_awaited_once()

    async_mock(
        service,
        "ticket_event_repository",
        "create",
    ).assert_awaited_once()

    async_mock(
        service,
        "job_dispatcher",
        "enqueue_webhook_delivery",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_customer_cannot_comment_on_another_customers_ticket(
    service: TicketCommentService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """Customers must not comment on tickets they do not own."""

    ticket.created_by = uuid4()

    configure_membership(service, OrganizationRole.CUSTOMER)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    with pytest.raises(NotFoundError):
        await service.add_comment(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            comment_data=comment_data,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_comment_repository",
        "create",
    ).assert_not_awaited()

    async_mock(
        service,
        "ticket_event_repository",
        "create",
    ).assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role",
    [
        OrganizationRole.AGENT,
        OrganizationRole.ADMIN,
    ],
)
async def test_agent_and_admin_can_add_comment(
    role: OrganizationRole,
    service: TicketCommentService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """Agents and administrators can comment on organization tickets."""

    configure_membership(service, role)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    comment = configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    result = await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    assert result == comment
    assert transaction.committed is True
    assert ticket.first_response_at is not None

    async_mock(
        service,
        "ticket_repository",
        "update",
    ).assert_awaited_once_with(ticket)


# ======================================================================
# FIRST RESPONSE TIME
# ======================================================================


@pytest.mark.asyncio
async def test_first_agent_response_sets_first_response_at(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """The first agent comment should set first_response_at."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    before = datetime.now(UTC)

    await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    after = datetime.now(UTC)

    assert ticket.first_response_at is not None
    assert before <= ticket.first_response_at <= after

    async_mock(
        service,
        "ticket_repository",
        "update",
    ).assert_awaited_once_with(ticket)


@pytest.mark.asyncio
async def test_first_admin_response_sets_first_response_at(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """The first admin comment should set first_response_at."""

    configure_membership(service, OrganizationRole.ADMIN)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    assert ticket.first_response_at is not None

    async_mock(
        service,
        "ticket_repository",
        "update",
    ).assert_awaited_once_with(ticket)


@pytest.mark.asyncio
async def test_customer_comment_does_not_set_first_response_at(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """Customer comments must not count as the first staff response."""

    configure_membership(service, OrganizationRole.CUSTOMER)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    assert ticket.first_response_at is None

    async_mock(
        service,
        "ticket_repository",
        "update",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_subsequent_agent_comment_does_not_overwrite_first_response(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """Subsequent agent comments must preserve the original timestamp."""

    original_timestamp = datetime(
        2026,
        12,
        30,
        10,
        0,
        tzinfo=UTC,
    )
    ticket.first_response_at = original_timestamp

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    assert ticket.first_response_at == original_timestamp

    async_mock(
        service,
        "ticket_repository",
        "update",
    ).assert_not_awaited()


# ======================================================================
# MEMBERSHIP AND TICKET VALIDATION
# ======================================================================


@pytest.mark.asyncio
async def test_add_comment_fails_when_actor_is_not_organization_member(
    service: TicketCommentService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    comment_data: TicketCommentCreate,
) -> None:
    """Non-members should not be able to add comments."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.add_comment(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            comment_data=comment_data,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).assert_not_awaited()

    async_mock(
        service,
        "ticket_comment_repository",
        "create",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_add_comment_fails_when_ticket_does_not_exist(
    service: TicketCommentService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    comment_data: TicketCommentCreate,
) -> None:
    """Comments cannot be added to nonexistent tickets."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.add_comment(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            comment_data=comment_data,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "ticket_comment_repository",
        "create",
    ).assert_not_awaited()


# ======================================================================
# GET COMMENTS
# ======================================================================


@pytest.mark.asyncio
async def test_get_comments_returns_ticket_comments(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
) -> None:
    """Members should retrieve comments for accessible tickets."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id",
    ).return_value = ticket

    comments = [
        create_comment(organization_id, ticket_id, actor_user_id),
        create_comment(organization_id, ticket_id, actor_user_id),
    ]

    async_mock(
        service,
        "ticket_comment_repository",
        "get_all_by_ticket",
    ).return_value = comments

    result = await service.get_comments(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
    )

    assert result == comments

    async_mock(
        service,
        "ticket_comment_repository",
        "get_all_by_ticket",
    ).assert_awaited_once_with(
        ticket_id=ticket_id,
        organization_id=organization_id,
    )


@pytest.mark.asyncio
async def test_customer_can_get_comments_on_own_ticket(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
) -> None:
    """Customers should retrieve comments on their own tickets."""

    configure_membership(service, OrganizationRole.CUSTOMER)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id",
    ).return_value = ticket

    comments = [
        create_comment(organization_id, ticket_id, actor_user_id),
    ]

    async_mock(
        service,
        "ticket_comment_repository",
        "get_all_by_ticket",
    ).return_value = comments

    result = await service.get_comments(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
    )

    assert result == comments


@pytest.mark.asyncio
async def test_customer_cannot_get_comments_on_another_customers_ticket(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
) -> None:
    """Customers must not retrieve another customer's ticket comments."""

    ticket.created_by = uuid4()

    configure_membership(service, OrganizationRole.CUSTOMER)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id",
    ).return_value = ticket

    with pytest.raises(NotFoundError):
        await service.get_comments(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
        )

    async_mock(
        service,
        "ticket_comment_repository",
        "get_all_by_ticket",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_get_comments_fails_when_actor_is_not_member(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
) -> None:
    """Non-members should not retrieve organization ticket comments."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.get_comments(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
        )

    async_mock(
        service,
        "ticket_repository",
        "get_by_id",
    ).assert_not_awaited()

    async_mock(
        service,
        "ticket_comment_repository",
        "get_all_by_ticket",
    ).assert_not_awaited()


@pytest.mark.asyncio
async def test_get_comments_fails_when_ticket_does_not_exist(
    service: TicketCommentService,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
) -> None:
    """Comments cannot be retrieved for nonexistent tickets."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id",
    ).return_value = None

    with pytest.raises(NotFoundError):
        await service.get_comments(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
        )

    async_mock(
        service,
        "ticket_comment_repository",
        "get_all_by_ticket",
    ).assert_not_awaited()


# ======================================================================
# WEBHOOK OUTBOX AND DISPATCH
# ======================================================================


@pytest.mark.asyncio
async def test_add_comment_creates_webhook_delivery(
    service: TicketCommentService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """Matching webhook deliveries should be persisted."""

    delivery_id = uuid4()
    endpoint = SimpleNamespace(id=uuid4())
    delivery = SimpleNamespace(id=delivery_id)

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    async_mock(
        service,
        "webhook_endpoint_repository",
        "get_active_by_event",
    ).return_value = [endpoint]

    async_mock(
        service,
        "webhook_delivery_repository",
        "create",
    ).return_value = delivery

    await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    async_mock(
        service,
        "webhook_endpoint_repository",
        "get_active_by_event",
    ).assert_awaited_once_with(
        organization_id=organization_id,
        event_type="ticket.comment_added",
    )

    async_mock(
        service,
        "webhook_delivery_repository",
        "create",
    ).assert_awaited_once()

    async_mock(
        service,
        "job_dispatcher",
        "enqueue_webhook_delivery",
    ).assert_awaited_once_with(delivery_id)

    assert transaction.committed is True


@pytest.mark.asyncio
async def test_webhook_dispatch_happens_after_transaction_commit(
    service: TicketCommentService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """Webhook jobs should only be dispatched after transaction commit."""

    delivery_id = uuid4()

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    endpoint = SimpleNamespace(id=uuid4())

    async_mock(
        service,
        "webhook_endpoint_repository",
        "get_active_by_event",
    ).return_value = [endpoint]

    async_mock(
        service,
        "webhook_delivery_repository",
        "create",
    ).return_value = SimpleNamespace(id=delivery_id)

    async def verify_commit(_: UUID) -> None:
        assert transaction.committed is True

    async_mock(
        service,
        "job_dispatcher",
        "enqueue_webhook_delivery",
    ).side_effect = verify_commit

    await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    async_mock(
        service,
        "job_dispatcher",
        "enqueue_webhook_delivery",
    ).assert_awaited_once_with(delivery_id)


@pytest.mark.asyncio
async def test_webhook_dispatch_failure_does_not_fail_add_comment(
    service: TicketCommentService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    ticket_id: UUID,
    ticket: MagicMock,
    comment_data: TicketCommentCreate,
) -> None:
    """A webhook enqueue failure should not fail the comment operation."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "ticket_repository",
        "get_by_id_for_update",
    ).return_value = ticket

    comment = configure_comment_creation(
        service,
        organization_id,
        ticket_id,
        actor_user_id,
    )

    delivery_id = uuid4()
    endpoint = SimpleNamespace(id=uuid4())

    async_mock(
        service,
        "webhook_endpoint_repository",
        "get_active_by_event",
    ).return_value = [endpoint]

    async_mock(
        service,
        "webhook_delivery_repository",
        "create",
    ).return_value = SimpleNamespace(id=delivery_id)

    async_mock(
        service,
        "job_dispatcher",
        "enqueue_webhook_delivery",
    ).side_effect = RuntimeError("Redis unavailable")

    result = await service.add_comment(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    assert result == comment
    assert transaction.committed is True

    async_mock(
        service,
        "webhook_delivery_repository",
        "create",
    ).assert_awaited_once()

    async_mock(
        service,
        "job_dispatcher",
        "enqueue_webhook_delivery",
    ).assert_awaited_once_with(delivery_id)
