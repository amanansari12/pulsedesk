"""Unit tests for the asynchronous TicketService.

These tests isolate the service layer by mocking its async repositories and
JobDispatcher. Transaction ordering is checked with a small async context
manager so webhook jobs can only be enqueued after the transaction exits.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace, TracebackType
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock, call
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import OrganizationRole, TicketPriority, TicketStatus
from app.schemas.ticket import TicketCreate, TicketUpdate
from app.services.ticket import TicketService

pytestmark = pytest.mark.asyncio


_REPOSITORY_METHODS = (
    "get_by_user_and_organization",
    "get_by_priority",
    "get_by_id",
    "get_by_id_for_update",
    "get_all",
    "get_by_ticket",
    "create",
    "update",
    "soft_delete",
    "get_active_by_event",
)


def set_async_mock(
    repository: object,
    method_name: str,
    **kwargs: Any,
) -> AsyncMock:
    """Replace a typed repository method with an AsyncMock safely."""

    if method_name not in _REPOSITORY_METHODS:
        raise ValueError(f"Unsupported repository method: {method_name}")

    mocked_method = AsyncMock(**kwargs)
    setattr(repository, method_name, mocked_method)
    return mocked_method


def get_async_mock(repository: object, method_name: str) -> AsyncMock:
    """Retrieve a repository method after validating that it is mocked."""

    if method_name not in _REPOSITORY_METHODS:
        raise ValueError(f"Unsupported repository method: {method_name}")

    mocked_method = getattr(repository, method_name)
    if not isinstance(mocked_method, AsyncMock):
        raise TypeError(
            f"Expected {method_name} to be an AsyncMock, "
            f"got {type(mocked_method).__name__}."
        )

    return mocked_method


class FakeTransaction:
    """Minimal async transaction context manager used by service unit tests."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True
        return False


class FakeJobDispatcher:
    """Protocol-compatible async dispatcher with an inspectable mock."""

    def __init__(self) -> None:
        self.enqueue_webhook_delivery_mock: AsyncMock = AsyncMock()

    async def enqueue_webhook_delivery(self, delivery_id: UUID) -> None:
        await self.enqueue_webhook_delivery_mock(delivery_id)


@pytest.fixture
def ticket_service() -> tuple[TicketService, FakeTransaction, AsyncMock]:
    """Create a service with mocked repositories and an async dispatcher."""

    transaction = FakeTransaction()
    session = MagicMock(spec=AsyncSession)
    session.begin = MagicMock(return_value=transaction)

    dispatcher = FakeJobDispatcher()
    service = TicketService(
        session=session,
        job_dispatcher=dispatcher,
    )

    set_async_mock(service.membership_repository, "get_by_user_and_organization")
    set_async_mock(service.sla_policy_repository, "get_by_priority")

    set_async_mock(service.ticket_repository, "get_by_id")
    set_async_mock(service.ticket_repository, "get_by_id_for_update")
    set_async_mock(service.ticket_repository, "get_all")
    set_async_mock(service.ticket_repository, "create")
    set_async_mock(service.ticket_repository, "update")
    set_async_mock(service.ticket_repository, "soft_delete")
    set_async_mock(service.ticket_event_repository, "get_by_ticket")

    set_async_mock(service.ticket_event_repository, "create")
    set_async_mock(service.webhook_delivery_repository, "create")
    set_async_mock(
        service.webhook_endpoint_repository,
        "get_active_by_event",
        return_value=[],
    )

    return service, transaction, dispatcher.enqueue_webhook_delivery_mock


def make_membership(role: OrganizationRole) -> SimpleNamespace:
    return SimpleNamespace(role=role)


def make_policy(
    *,
    policy_id: UUID | None = None,
    first_response_minutes: int = 30,
    resolution_minutes: int = 240,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=policy_id or uuid4(),
        first_response_minutes=first_response_minutes,
        resolution_minutes=resolution_minutes,
    )


def make_ticket(
    *,
    ticket_id: UUID | None = None,
    organization_id: UUID | None = None,
    created_by: UUID | None = None,
    assigned_to: UUID | None = None,
    status: TicketStatus = TicketStatus.OPEN,
    priority: TicketPriority = TicketPriority.NORMAL,
    created_at: datetime | None = None,
    resolved_at: datetime | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=ticket_id or uuid4(),
        organization_id=organization_id or uuid4(),
        created_by=created_by or uuid4(),
        assigned_to=assigned_to,
        title="Payment was deducted but order is missing",
        description="The payment succeeded but no order was created.",
        status=status,
        priority=priority,
        sla_policy_id=uuid4(),
        first_response_due_at=None,
        resolution_due_at=None,
        first_response_at=None,
        created_at=created_at or datetime(2026, 12, 30, 9, 0, tzinfo=UTC),
        updated_at=None,
        resolved_at=resolved_at,
        deleted_at=None,
    )


def configure_event_persistence(
    service: TicketService,
    *,
    event_id: UUID | None = None,
    created_at: datetime | None = None,
) -> None:
    """Give persisted ticket events the fields assigned by the database."""

    persisted_event_id = event_id or uuid4()
    event_timestamp = created_at or datetime(2026, 12, 30, 10, 0, tzinfo=UTC)

    async def persist_event(event: Any) -> Any:
        event.id = persisted_event_id
        event.created_at = event_timestamp
        return event

    get_async_mock(
        service.ticket_event_repository, "create"
    ).side_effect = persist_event


def configure_webhooks(
    service: TicketService,
    *,
    endpoint_ids: list[UUID] | None = None,
) -> list[UUID]:
    """Configure matching endpoints and return generated delivery IDs."""

    selected_endpoint_ids = endpoint_ids or []
    endpoints = [
        SimpleNamespace(id=endpoint_id) for endpoint_id in selected_endpoint_ids
    ]
    delivery_ids: list[UUID] = []
    get_async_mock(
        service.webhook_endpoint_repository, "get_active_by_event"
    ).return_value = endpoints

    async def persist_delivery(delivery: Any) -> Any:
        delivery.id = uuid4()
        delivery_ids.append(delivery.id)
        return delivery

    get_async_mock(
        service.webhook_delivery_repository, "create"
    ).side_effect = persist_delivery
    return delivery_ids


def configure_ticket_creation(service: TicketService) -> None:
    """Persist a newly constructed Ticket by assigning its generated ID."""

    async def persist_ticket(ticket: Any) -> Any:
        ticket.id = uuid4()
        # SQLAlchemy column defaults are normally populated during INSERT/flush.
        # The unit test repository fake supplies the defaults relevant here.
        if getattr(ticket, "status", None) is None:
            ticket.status = TicketStatus.OPEN
        if not hasattr(ticket, "assigned_to"):
            ticket.assigned_to = None
        return ticket

    get_async_mock(service.ticket_repository, "create").side_effect = persist_ticket


def assert_error_code(error: Exception, expected_code: str) -> None:
    assert getattr(error, "code", None) == expected_code


# ---------------------------------------------------------------------------
# Private helper tests
# ---------------------------------------------------------------------------


async def test_get_membership_returns_membership(ticket_service: Any) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    membership = make_membership(OrganizationRole.AGENT)
    service.membership_repository.get_by_user_and_organization.return_value = membership

    result = await service._get_membership(actor_id, organization_id)

    assert result is membership
    service.membership_repository.get_by_user_and_organization.assert_awaited_once_with(
        user_id=actor_id,
        organization_id=organization_id,
    )


async def test_get_membership_raises_not_found_for_non_member(
    ticket_service: Any,
) -> None:
    service, transaction, _ = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service._get_membership(uuid4(), uuid4())

    assert_error_code(exc_info.value, "ORGANIZATION_NOT_FOUND")
    assert not transaction.committed


async def test_get_ticket_for_update_returns_ticket(ticket_service: Any) -> None:
    service, _, _ = ticket_service
    ticket = make_ticket()
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    result = await service._get_ticket_for_update(
        ticket_id=ticket.id,
        organization_id=ticket.organization_id,
    )

    assert result is ticket
    service.ticket_repository.get_by_id_for_update.assert_awaited_once_with(
        ticket_id=ticket.id,
        organization_id=ticket.organization_id,
    )


async def test_get_ticket_for_update_raises_not_found(ticket_service: Any) -> None:
    service, _, _ = ticket_service
    service.ticket_repository.get_by_id_for_update.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service._get_ticket_for_update(uuid4(), uuid4())

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")


async def test_create_webhook_deliveries_persists_one_row_per_matching_endpoint(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)
    event = SimpleNamespace(
        id=uuid4(),
        created_at=datetime(2026, 12, 30, 10, 15, tzinfo=UTC),
    )
    endpoint_ids = [uuid4(), uuid4()]
    configure_webhooks(service, endpoint_ids=endpoint_ids)
    event_data = {"changes": {"title": {"old": "Old", "new": "New"}}}

    delivery_ids = await service._create_webhook_deliveries(
        organization_id=organization_id,
        ticket=ticket,
        ticket_event=event,
        event_type="ticket.updated",
        event_data=event_data,
    )

    assert len(delivery_ids) == 2
    assert service.webhook_delivery_repository.create.await_count == 2
    created_deliveries = [
        call.args[0]
        for call in service.webhook_delivery_repository.create.await_args_list
    ]
    assert {delivery.webhook_endpoint_id for delivery in created_deliveries} == set(
        endpoint_ids
    )
    for delivery in created_deliveries:
        assert delivery.organization_id == organization_id
        assert delivery.ticket_event_id == event.id
        assert delivery.status == "pending"
        assert delivery.payload == {
            "id": str(event.id),
            "event": "ticket.updated",
            "timestamp": event.created_at.isoformat(),
            "organization_id": str(organization_id),
            "ticket_id": str(ticket.id),
            "data": event_data,
        }

    service.webhook_endpoint_repository.get_active_by_event.assert_awaited_once_with(
        organization_id=organization_id,
        event_type="ticket.updated",
    )


async def test_create_webhook_deliveries_omits_data_when_not_provided(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)
    event = SimpleNamespace(
        id=uuid4(),
        created_at=datetime(2026, 12, 30, 10, 15, tzinfo=UTC),
    )
    configure_webhooks(service, endpoint_ids=[uuid4()])

    await service._create_webhook_deliveries(
        organization_id=organization_id,
        ticket=ticket,
        ticket_event=event,
        event_type="ticket.created",
    )

    delivery = service.webhook_delivery_repository.create.await_args.args[0]
    assert "data" not in delivery.payload


async def test_dispatch_webhook_deliveries_enqueues_each_delivery(
    ticket_service: Any,
) -> None:
    service, _, enqueue = ticket_service
    delivery_ids = [uuid4(), uuid4(), uuid4()]
    ticket_id = uuid4()

    await service._dispatch_webhook_deliveries(delivery_ids, ticket_id)

    assert enqueue.await_count == len(delivery_ids)
    assert [call.args[0] for call in enqueue.await_args_list] == delivery_ids


async def test_dispatch_webhook_deliveries_swallows_enqueue_failures(
    ticket_service: Any,
) -> None:
    service, _, enqueue = ticket_service
    delivery_ids = [uuid4(), uuid4()]
    enqueue.side_effect = RuntimeError("broker unavailable")

    # A failed enqueue must not fail the ticket operation. The persisted
    # webhook_deliveries rows remain available to the scheduled sweeper.
    await service._dispatch_webhook_deliveries(delivery_ids, uuid4())

    assert enqueue.await_count == 2


# ---------------------------------------------------------------------------
# Ticket creation
# ---------------------------------------------------------------------------


async def test_create_ticket_persists_ticket_event_and_outbox_then_dispatches(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    policy_id = uuid4()
    event_id = uuid4()
    event_timestamp = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    membership = make_membership(OrganizationRole.CUSTOMER)
    policy = make_policy(
        policy_id=policy_id,
        first_response_minutes=45,
        resolution_minutes=360,
    )
    service.membership_repository.get_by_user_and_organization.return_value = membership
    service.sla_policy_repository.get_by_priority.return_value = policy
    configure_ticket_creation(service)
    configure_event_persistence(
        service,
        event_id=event_id,
        created_at=event_timestamp,
    )
    delivery_ids = configure_webhooks(
        service,
        endpoint_ids=[uuid4(), uuid4()],
    )

    async def assert_commit_before_enqueue(delivery_id: UUID) -> None:
        assert transaction.committed is True
        assert delivery_id in delivery_ids

    enqueue.side_effect = assert_commit_before_enqueue

    ticket = await service.create_ticket(
        actor_user_id=actor_id,
        organization_id=organization_id,
        ticket_data=TicketCreate(
            title="Payment issue",
            description="Payment was charged but the order is missing.",
            priority=TicketPriority.HIGH,
        ),
    )

    assert ticket.organization_id == organization_id
    assert ticket.created_by == actor_id
    assert ticket.priority == TicketPriority.HIGH
    assert ticket.sla_policy_id == policy_id
    assert ticket.first_response_due_at == ticket.created_at + timedelta(minutes=45)
    assert ticket.resolution_due_at == ticket.created_at + timedelta(minutes=360)

    service.ticket_repository.create.assert_awaited_once()
    service.ticket_event_repository.create.assert_awaited_once()
    created_event = service.ticket_event_repository.create.await_args.args[0]
    assert created_event.organization_id == organization_id
    assert created_event.ticket_id == ticket.id
    assert created_event.actor_id == actor_id
    assert created_event.event_type == "ticket.created"
    assert created_event.event_metadata == {}

    assert service.webhook_delivery_repository.create.await_count == 2
    assert enqueue.await_count == 2
    assert transaction.committed is True


async def test_create_ticket_rejects_non_customer_member(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.create_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_data=TicketCreate(
                title="Issue",
                description="Details",
                priority=TicketPriority.NORMAL,
            ),
        )

    assert_error_code(exc_info.value, "TICKET_CREATION_FORBIDDEN")
    service.sla_policy_repository.get_by_priority.assert_not_awaited()
    service.ticket_repository.create.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_create_ticket_returns_404_for_non_member(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.create_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_data=TicketCreate(
                title="Issue",
                description="Details",
                priority=TicketPriority.NORMAL,
            ),
        )

    assert_error_code(exc_info.value, "ORGANIZATION_NOT_FOUND")
    service.ticket_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_create_ticket_raises_when_sla_policy_is_missing(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )
    service.sla_policy_repository.get_by_priority.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.create_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_data=TicketCreate(
                title="Issue",
                description="Details",
                priority=TicketPriority.NORMAL,
            ),
        )

    assert_error_code(exc_info.value, "SLA_POLICY_NOT_FOUND")
    service.ticket_repository.create.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_create_ticket_does_not_dispatch_when_no_endpoint_subscribes(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )
    service.sla_policy_repository.get_by_priority.return_value = make_policy()
    configure_ticket_creation(service)
    configure_event_persistence(service)
    configure_webhooks(service, endpoint_ids=[])

    await service.create_ticket(
        actor_user_id=uuid4(),
        organization_id=uuid4(),
        ticket_data=TicketCreate(
            title="Issue",
            description="Details",
            priority=TicketPriority.NORMAL,
        ),
    )

    assert transaction.committed is True
    service.webhook_delivery_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()


# ---------------------------------------------------------------------------
# Retrieve one ticket
# ---------------------------------------------------------------------------


async def test_get_ticket_returns_ticket_for_agent(ticket_service: Any) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id.return_value = ticket

    result = await service.get_ticket(actor_id, organization_id, ticket.id)

    assert result is ticket
    service.ticket_repository.get_by_id.assert_awaited_once_with(
        ticket_id=ticket.id,
        organization_id=organization_id,
    )


async def test_get_ticket_returns_ticket_for_admin(ticket_service: Any) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.ADMIN)
    )
    service.ticket_repository.get_by_id.return_value = ticket

    result = await service.get_ticket(actor_id, organization_id, ticket.id)

    assert result is ticket


async def test_get_ticket_allows_customer_to_read_own_ticket(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    customer_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(
        organization_id=organization_id,
        created_by=customer_id,
    )
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )
    service.ticket_repository.get_by_id.return_value = ticket

    result = await service.get_ticket(customer_id, organization_id, ticket.id)

    assert result is ticket


async def test_get_ticket_hides_another_customers_ticket_as_not_found(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(
        organization_id=organization_id,
        created_by=uuid4(),
    )
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )
    service.ticket_repository.get_by_id.return_value = ticket

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_ticket(actor_id, organization_id, ticket.id)

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")


async def test_get_ticket_returns_not_found_for_missing_membership(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_ticket(uuid4(), uuid4(), uuid4())

    assert_error_code(exc_info.value, "ORGANIZATION_NOT_FOUND")
    service.ticket_repository.get_by_id.assert_not_awaited()


async def test_get_ticket_returns_not_found_for_ticket_outside_organization(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id.return_value = None
    organization_id = uuid4()
    ticket_id = uuid4()

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_ticket(uuid4(), organization_id, ticket_id)

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")
    service.ticket_repository.get_by_id.assert_awaited_once_with(
        ticket_id=ticket_id,
        organization_id=organization_id,
    )


# ---------------------------------------------------------------------------
# Retrieve paginated tickets
# ---------------------------------------------------------------------------


async def test_get_tickets_scopes_customer_results_to_actor(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    tickets = [make_ticket(created_by=actor_id)]
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )
    service.ticket_repository.get_all.return_value = (tickets, 1)

    result = await service.get_tickets(actor_id, organization_id)

    assert result == (tickets, 1)
    service.ticket_repository.get_all.assert_awaited_once_with(
        organization_id=organization_id,
        created_by=actor_id,
        status=None,
        priority=None,
        assigned_to=None,
        created_from=None,
        created_to=None,
        tag=None,
        search=None,
        page=1,
        limit=20,
    )


@pytest.mark.parametrize("role", [OrganizationRole.AGENT, OrganizationRole.ADMIN])
async def test_get_tickets_does_not_apply_customer_filter_for_staff(
    ticket_service: Any,
    role: OrganizationRole,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(role)
    )
    service.ticket_repository.get_all.return_value = ([], 0)

    await service.get_tickets(actor_id, organization_id)

    assert service.ticket_repository.get_all.await_args.kwargs["created_by"] is None


async def test_get_tickets_forwards_all_filters_and_pagination(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    assignee_id = uuid4()
    created_from = datetime(2026, 12, 1, tzinfo=UTC)
    created_to = datetime(2026, 12, 30, tzinfo=UTC)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_all.return_value = ([], 0)
    search_term = "payment issue"

    await service.get_tickets(
        actor_user_id=actor_id,
        organization_id=organization_id,
        status=TicketStatus.IN_PROGRESS,
        priority=TicketPriority.HIGH,
        assigned_to=assignee_id,
        created_from=created_from,
        created_to=created_to,
        tag="billing",
        search=search_term,
        page=3,
        limit=50,
    )

    service.ticket_repository.get_all.assert_awaited_once_with(
        organization_id=organization_id,
        created_by=None,
        status=TicketStatus.IN_PROGRESS,
        priority=TicketPriority.HIGH,
        assigned_to=assignee_id,
        created_from=created_from,
        created_to=created_to,
        tag="billing",
        search=search_term,
        page=3,
        limit=50,
    )


async def test_get_tickets_scopes_customer_search_to_actor(
    ticket_service: Any,
) -> None:
    """Test that customer searches cannot expose another customer's tickets."""

    service, _, _ = ticket_service

    customer_id = uuid4()
    organization_id = uuid4()
    search_term = "payment issue"

    tickets = [
        make_ticket(
            organization_id=organization_id,
            created_by=customer_id,
        )
    ]

    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )

    service.ticket_repository.get_all.return_value = (tickets, 1)

    result = await service.get_tickets(
        actor_user_id=customer_id,
        organization_id=organization_id,
        search=search_term,
    )

    assert result == (tickets, 1)

    service.ticket_repository.get_all.assert_awaited_once_with(
        organization_id=organization_id,
        created_by=customer_id,
        status=None,
        priority=None,
        assigned_to=None,
        created_from=None,
        created_to=None,
        tag=None,
        search=search_term,
        page=1,
        limit=20,
    )


async def test_get_tickets_returns_404_for_non_member(ticket_service: Any) -> None:
    service, _, _ = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_tickets(uuid4(), uuid4())

    assert_error_code(exc_info.value, "ORGANIZATION_NOT_FOUND")
    service.ticket_repository.get_all.assert_not_awaited()


# ---------------------------------------------------------------------------
# Update ticket fields
# ---------------------------------------------------------------------------


async def test_update_ticket_updates_fields_and_creates_audit_event(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket
    configure_event_persistence(service)
    configure_webhooks(service)

    result = await service.update_ticket(
        actor_user_id=actor_id,
        organization_id=organization_id,
        ticket_id=ticket.id,
        ticket_data=TicketUpdate(title="Updated payment issue"),
    )

    assert result is ticket
    assert ticket.title == "Updated payment issue"
    service.ticket_repository.update.assert_awaited_once_with(ticket)
    service.ticket_event_repository.create.assert_awaited_once()
    event = service.ticket_event_repository.create.await_args.args[0]
    assert event.event_type == "ticket.updated"
    assert event.organization_id == organization_id
    assert event.ticket_id == ticket.id
    assert event.actor_id == actor_id
    assert event.event_metadata == {
        "changes": {
            "title": {
                "old": "Payment was deducted but order is missing",
                "new": "Updated payment issue",
            }
        }
    }
    assert transaction.committed is True
    enqueue.assert_not_awaited()


async def test_update_ticket_is_forbidden_for_customer(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.update_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            ticket_data=TicketUpdate(title="Changed"),
        )

    assert_error_code(exc_info.value, "TICKET_UPDATE_FORBIDDEN")
    service.ticket_repository.get_by_id_for_update.assert_not_awaited()
    service.ticket_repository.update.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_update_ticket_returns_404_when_ticket_is_missing(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.update_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            ticket_data=TicketUpdate(title="Changed"),
        )

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")
    service.ticket_repository.update.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_update_ticket_with_empty_patch_is_a_no_op(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket()
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    result = await service.update_ticket(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        ticket_data=TicketUpdate(),
    )

    assert result is ticket
    service.ticket_repository.update.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    service.webhook_endpoint_repository.get_active_by_event.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.committed is True


async def test_update_ticket_with_unchanged_values_does_not_write_event(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket()
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    result = await service.update_ticket(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        ticket_data=TicketUpdate(title=ticket.title),
    )

    assert result is ticket
    service.ticket_repository.update.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.committed is True


async def test_update_ticket_priority_recalculates_sla_from_original_creation_time(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    created_at = datetime(2026, 12, 20, 8, 30, tzinfo=UTC)
    ticket = make_ticket(
        created_at=created_at,
        priority=TicketPriority.NORMAL,
    )
    policy_id = uuid4()
    new_policy = make_policy(
        policy_id=policy_id,
        first_response_minutes=20,
        resolution_minutes=180,
    )
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.ADMIN)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket
    service.sla_policy_repository.get_by_priority.return_value = new_policy
    configure_event_persistence(service)
    configure_webhooks(service)

    result = await service.update_ticket(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        ticket_data=TicketUpdate(priority=TicketPriority.HIGH),
    )

    assert result.priority == TicketPriority.HIGH
    assert result.sla_policy_id == policy_id
    assert result.first_response_due_at == created_at + timedelta(minutes=20)
    assert result.resolution_due_at == created_at + timedelta(minutes=180)
    service.sla_policy_repository.get_by_priority.assert_awaited_once_with(
        organization_id=ticket.organization_id,
        priority=TicketPriority.HIGH,
    )
    event = service.ticket_event_repository.create.await_args.args[0]
    assert event.event_type == "ticket.priority_changed"
    assert event.event_metadata["changes"]["priority"] == {
        "old": TicketPriority.NORMAL.value,
        "new": TicketPriority.HIGH.value,
    }
    assert transaction.committed is True
    enqueue.assert_not_awaited()


async def test_update_ticket_priority_change_requires_sla_policy(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket(priority=TicketPriority.NORMAL)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.sla_policy_repository.get_by_priority.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.update_ticket(
            actor_user_id=uuid4(),
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            ticket_data=TicketUpdate(priority=TicketPriority.HIGH),
        )

    assert_error_code(exc_info.value, "SLA_POLICY_NOT_FOUND")
    service.ticket_repository.update.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


# ---------------------------------------------------------------------------
# Ticket status lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old_status", "new_status", "role", "expected_event"),
    [
        (
            TicketStatus.OPEN,
            TicketStatus.IN_PROGRESS,
            OrganizationRole.AGENT,
            "ticket.status_changed",
        ),
        (
            TicketStatus.OPEN,
            TicketStatus.RESOLVED,
            OrganizationRole.AGENT,
            "ticket.resolved",
        ),
        (
            TicketStatus.IN_PROGRESS,
            TicketStatus.WAITING_FOR_CUSTOMER,
            OrganizationRole.AGENT,
            "ticket.status_changed",
        ),
        (
            TicketStatus.IN_PROGRESS,
            TicketStatus.RESOLVED,
            OrganizationRole.AGENT,
            "ticket.resolved",
        ),
        (
            TicketStatus.IN_PROGRESS,
            TicketStatus.OPEN,
            OrganizationRole.ADMIN,
            "ticket.status_changed",
        ),
        (
            TicketStatus.WAITING_FOR_CUSTOMER,
            TicketStatus.IN_PROGRESS,
            OrganizationRole.AGENT,
            "ticket.status_changed",
        ),
        (
            TicketStatus.WAITING_FOR_CUSTOMER,
            TicketStatus.RESOLVED,
            OrganizationRole.AGENT,
            "ticket.resolved",
        ),
        (
            TicketStatus.RESOLVED,
            TicketStatus.CLOSED,
            OrganizationRole.AGENT,
            "ticket.status_changed",
        ),
        (
            TicketStatus.RESOLVED,
            TicketStatus.IN_PROGRESS,
            OrganizationRole.AGENT,
            "ticket.reopened",
        ),
        (
            TicketStatus.CLOSED,
            TicketStatus.IN_PROGRESS,
            OrganizationRole.ADMIN,
            "ticket.reopened",
        ),
    ],
)
async def test_change_ticket_status_accepts_allowed_lifecycle_transition(
    ticket_service: Any,
    old_status: TicketStatus,
    new_status: TicketStatus,
    role: OrganizationRole,
    expected_event: str,
) -> None:
    service, transaction, enqueue = ticket_service
    previous_resolved_at = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    ticket = make_ticket(
        status=old_status,
        resolved_at=(
            previous_resolved_at
            if old_status in (TicketStatus.RESOLVED, TicketStatus.CLOSED)
            else None
        ),
    )
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(role)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket
    configure_event_persistence(service)
    configure_webhooks(service)

    result = await service.change_ticket_status(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        new_status=new_status,
    )

    assert result.status == new_status
    service.ticket_repository.update.assert_awaited_once_with(ticket)
    event = service.ticket_event_repository.create.await_args.args[0]
    assert event.event_type == expected_event
    assert event.event_metadata == {
        "old_status": old_status.value,
        "new_status": new_status.value,
    }
    assert transaction.committed is True
    enqueue.assert_not_awaited()

    if new_status == TicketStatus.RESOLVED:
        assert result.resolved_at is not None
        assert result.resolved_at.tzinfo is UTC
    elif expected_event == "ticket.reopened":
        assert result.resolved_at is None
    elif old_status == TicketStatus.RESOLVED and new_status == TicketStatus.CLOSED:
        assert result.resolved_at == previous_resolved_at


@pytest.mark.parametrize(
    ("old_status", "new_status"),
    [
        (TicketStatus.OPEN, TicketStatus.WAITING_FOR_CUSTOMER),
        (TicketStatus.OPEN, TicketStatus.CLOSED),
        (TicketStatus.IN_PROGRESS, TicketStatus.CLOSED),
        (TicketStatus.WAITING_FOR_CUSTOMER, TicketStatus.OPEN),
        (TicketStatus.RESOLVED, TicketStatus.OPEN),
        (TicketStatus.CLOSED, TicketStatus.RESOLVED),
        (TicketStatus.CLOSED, TicketStatus.OPEN),
    ],
)
async def test_change_ticket_status_rejects_invalid_transitions(
    ticket_service: Any,
    old_status: TicketStatus,
    new_status: TicketStatus,
) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket(status=old_status)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.ADMIN)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    with pytest.raises(ConflictError) as exc_info:
        await service.change_ticket_status(
            actor_user_id=uuid4(),
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            new_status=new_status,
        )

    assert_error_code(exc_info.value, "INVALID_TICKET_STATUS_TRANSITION")
    service.ticket_repository.update.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_agent_cannot_reopen_closed_ticket(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket(status=TicketStatus.CLOSED)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    with pytest.raises(ConflictError) as exc_info:
        await service.change_ticket_status(
            actor_user_id=uuid4(),
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            new_status=TicketStatus.IN_PROGRESS,
        )

    assert_error_code(exc_info.value, "INVALID_TICKET_STATUS_TRANSITION")
    service.ticket_repository.update.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_change_ticket_status_is_forbidden_for_customer(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.change_ticket_status(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            new_status=TicketStatus.IN_PROGRESS,
        )

    assert_error_code(exc_info.value, "TICKET_STATUS_UPDATE_FORBIDDEN")
    service.ticket_repository.get_by_id_for_update.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_change_ticket_status_returns_404_for_missing_ticket(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.change_ticket_status(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            new_status=TicketStatus.IN_PROGRESS,
        )

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")
    service.ticket_repository.update.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_change_ticket_status_same_status_is_a_no_op(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket(status=TicketStatus.IN_PROGRESS)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    result = await service.change_ticket_status(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        new_status=TicketStatus.IN_PROGRESS,
    )

    assert result is ticket
    service.ticket_repository.update.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    service.webhook_endpoint_repository.get_active_by_event.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.committed is True


# ---------------------------------------------------------------------------
# Assign and unassign ticket
# ---------------------------------------------------------------------------


async def test_assign_ticket_assigns_valid_agent_and_records_event(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    actor_id = uuid4()
    assignee_id = uuid4()
    organization_id = uuid4()
    previous_assignee_id = uuid4()
    ticket = make_ticket(
        organization_id=organization_id,
        assigned_to=previous_assignee_id,
    )
    service.membership_repository.get_by_user_and_organization.side_effect = [
        make_membership(OrganizationRole.AGENT),
        make_membership(OrganizationRole.AGENT),
    ]
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket
    configure_event_persistence(service)
    configure_webhooks(service)

    result = await service.assign_ticket(
        actor_user_id=actor_id,
        organization_id=organization_id,
        ticket_id=ticket.id,
        assignee_user_id=assignee_id,
    )

    assert result.assigned_to == assignee_id
    service.ticket_repository.update.assert_awaited_once_with(ticket)
    service.membership_repository.get_by_user_and_organization.assert_has_awaits(
        [
            call(user_id=actor_id, organization_id=organization_id),
            call(user_id=assignee_id, organization_id=organization_id),
        ]
    )
    event = service.ticket_event_repository.create.await_args.args[0]
    assert event.event_type == "ticket.assigned"
    assert event.event_metadata == {
        "old_assignee_id": str(previous_assignee_id),
        "new_assignee_id": str(assignee_id),
    }
    assert transaction.committed is True
    enqueue.assert_not_awaited()


@pytest.mark.parametrize(
    "assignee_role", [OrganizationRole.AGENT, OrganizationRole.ADMIN]
)
async def test_assign_ticket_accepts_agent_or_admin_assignee(
    ticket_service: Any,
    assignee_role: OrganizationRole,
) -> None:
    service, _, _ = ticket_service
    assignee_id = uuid4()
    ticket = make_ticket()
    service.membership_repository.get_by_user_and_organization.side_effect = [
        make_membership(OrganizationRole.ADMIN),
        make_membership(assignee_role),
    ]
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket
    configure_event_persistence(service)
    configure_webhooks(service)

    result = await service.assign_ticket(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        assignee_user_id=assignee_id,
    )

    assert result.assigned_to == assignee_id


async def test_assign_ticket_rejects_assignee_not_in_organization(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket()
    service.membership_repository.get_by_user_and_organization.side_effect = [
        make_membership(OrganizationRole.AGENT),
        None,
    ]
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    with pytest.raises(NotFoundError) as exc_info:
        await service.assign_ticket(
            actor_user_id=uuid4(),
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            assignee_user_id=uuid4(),
        )

    assert_error_code(exc_info.value, "ASSIGNEE_NOT_FOUND")
    service.ticket_repository.update.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_assign_ticket_rejects_customer_as_assignee(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket()
    service.membership_repository.get_by_user_and_organization.side_effect = [
        make_membership(OrganizationRole.AGENT),
        make_membership(OrganizationRole.CUSTOMER),
    ]
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    with pytest.raises(ConflictError) as exc_info:
        await service.assign_ticket(
            actor_user_id=uuid4(),
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            assignee_user_id=uuid4(),
        )

    assert_error_code(exc_info.value, "INVALID_TICKET_ASSIGNEE")
    service.ticket_repository.update.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_assign_ticket_is_forbidden_for_customer_actor(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.assign_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            assignee_user_id=uuid4(),
        )

    assert_error_code(exc_info.value, "TICKET_ASSIGNMENT_FORBIDDEN")
    service.ticket_repository.get_by_id_for_update.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_assign_ticket_can_unassign_current_assignee(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    previous_assignee_id = uuid4()
    ticket = make_ticket(assigned_to=previous_assignee_id)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.ADMIN)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket
    configure_event_persistence(service)
    configure_webhooks(service)

    result = await service.assign_ticket(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        assignee_user_id=None,
    )

    assert result.assigned_to is None
    event = service.ticket_event_repository.create.await_args.args[0]
    assert event.event_metadata == {
        "old_assignee_id": str(previous_assignee_id),
        "new_assignee_id": None,
    }
    assert transaction.committed is True
    enqueue.assert_not_awaited()


async def test_assign_ticket_same_assignee_is_a_no_op(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    assignee_id = uuid4()
    ticket = make_ticket(assigned_to=assignee_id)
    service.membership_repository.get_by_user_and_organization.side_effect = [
        make_membership(OrganizationRole.AGENT),
        make_membership(OrganizationRole.ADMIN),
    ]
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    result = await service.assign_ticket(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        assignee_user_id=assignee_id,
    )

    assert result is ticket
    service.ticket_repository.update.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    service.webhook_endpoint_repository.get_active_by_event.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.committed is True


async def test_assign_ticket_returns_404_for_missing_ticket(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.assign_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            assignee_user_id=uuid4(),
        )

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")
    service.ticket_repository.update.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_assign_ticket_persists_outbox_before_dispatch(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service

    actor_id = uuid4()
    assignee_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)
    endpoint_id = uuid4()

    service.membership_repository.get_by_user_and_organization.side_effect = [
        make_membership(OrganizationRole.AGENT),
        make_membership(OrganizationRole.AGENT),
    ]
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket

    configure_event_persistence(service)
    delivery_ids = configure_webhooks(
        service,
        endpoint_ids=[endpoint_id],
    )

    async def assert_commit_before_enqueue(delivery_id: UUID) -> None:
        assert transaction.committed is True
        assert delivery_id in delivery_ids

    enqueue.side_effect = assert_commit_before_enqueue

    result = await service.assign_ticket(
        actor_user_id=actor_id,
        organization_id=organization_id,
        ticket_id=ticket.id,
        assignee_user_id=assignee_id,
    )

    assert result.assigned_to == assignee_id

    service.ticket_repository.update.assert_awaited_once_with(ticket)
    service.ticket_event_repository.create.assert_awaited_once()
    service.webhook_delivery_repository.create.assert_awaited_once()

    event = service.ticket_event_repository.create.await_args.args[0]
    assert event.event_type == "ticket.assigned"

    assert transaction.committed is True
    assert enqueue.await_count == 1


# ---------------------------------------------------------------------------
# Soft-delete ticket
# ---------------------------------------------------------------------------


async def test_delete_ticket_soft_deletes_and_records_audit_event(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.ADMIN)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket

    async def soft_delete(*, ticket: Any, deleted_at: datetime) -> Any:
        ticket.deleted_at = deleted_at
        return ticket

    service.ticket_repository.soft_delete.side_effect = soft_delete
    configure_event_persistence(service)
    configure_webhooks(service)

    result = await service.delete_ticket(
        actor_user_id=actor_id,
        organization_id=organization_id,
        ticket_id=ticket.id,
    )

    assert result is ticket
    assert ticket.deleted_at is not None
    assert ticket.deleted_at.tzinfo is UTC
    service.ticket_repository.soft_delete.assert_awaited_once()
    event = service.ticket_event_repository.create.await_args.args[0]
    assert event.organization_id == organization_id
    assert event.ticket_id == ticket.id
    assert event.actor_id == actor_id
    assert event.event_type == "ticket.deleted"
    assert event.event_metadata == {"deleted_at": ticket.deleted_at.isoformat()}
    assert transaction.committed is True
    enqueue.assert_not_awaited()


async def test_delete_ticket_is_forbidden_for_agent(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.delete_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
        )

    assert_error_code(exc_info.value, "TICKET_DELETE_FORBIDDEN")
    service.ticket_repository.get_by_id_for_update.assert_not_awaited()
    service.ticket_repository.soft_delete.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_delete_ticket_is_forbidden_for_customer(ticket_service: Any) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )

    with pytest.raises(ForbiddenError) as exc_info:
        await service.delete_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
        )

    assert_error_code(exc_info.value, "TICKET_DELETE_FORBIDDEN")
    service.ticket_repository.get_by_id_for_update.assert_not_awaited()
    service.ticket_repository.soft_delete.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_delete_ticket_returns_404_for_missing_ticket(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.ADMIN)
    )
    service.ticket_repository.get_by_id_for_update.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.delete_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
        )

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")
    service.ticket_repository.soft_delete.assert_not_awaited()
    service.ticket_event_repository.create.assert_not_awaited()
    enqueue.assert_not_awaited()
    assert transaction.rolled_back is True


async def test_delete_ticket_returns_soft_deleted_record(ticket_service: Any) -> None:
    service, _, _ = ticket_service
    ticket = make_ticket()
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.ADMIN)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.soft_delete.return_value = ticket
    configure_event_persistence(service)
    configure_webhooks(service)

    result = await service.delete_ticket(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
    )

    assert result is ticket
    deleted_at = service.ticket_repository.soft_delete.await_args.kwargs["deleted_at"]
    assert deleted_at.tzinfo is UTC


# ---------------------------------------------------------------------------
# Multi-tenant, audit, and webhook transaction invariants
# ---------------------------------------------------------------------------


async def test_mutation_creates_webhook_outbox_rows_before_dispatch(
    ticket_service: Any,
) -> None:
    """Regression test for the v6 transactional outbox ordering rule."""

    service, transaction, enqueue = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)
    endpoint_id = uuid4()
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket
    configure_event_persistence(service)
    configure_webhooks(service, endpoint_ids=[endpoint_id])
    delivery_rows_created = False

    async def mark_delivery_created(delivery: Any) -> Any:
        nonlocal delivery_rows_created
        delivery.id = uuid4()
        delivery_rows_created = True
        return delivery

    service.webhook_delivery_repository.create.side_effect = mark_delivery_created

    async def assert_committed_outbox_is_dispatched(delivery_id: UUID) -> None:
        assert transaction.committed is True
        assert delivery_rows_created is True
        assert delivery_id is not None

    enqueue.side_effect = assert_committed_outbox_is_dispatched

    await service.update_ticket(
        actor_user_id=actor_id,
        organization_id=organization_id,
        ticket_id=ticket.id,
        ticket_data=TicketUpdate(title="Updated after payment review"),
    )

    service.webhook_delivery_repository.create.assert_awaited_once()
    enqueue.assert_awaited_once()
    assert transaction.committed is True


async def test_repository_reads_are_scoped_to_requested_organization(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket_id = uuid4()
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id.return_value = None

    with pytest.raises(NotFoundError):
        await service.get_ticket(actor_id, organization_id, ticket_id)

    service.ticket_repository.get_by_id.assert_awaited_once_with(
        ticket_id=ticket_id,
        organization_id=organization_id,
    )


async def test_non_member_cannot_reach_ticket_repository(ticket_service: Any) -> None:
    service, _, _ = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = None

    with pytest.raises(NotFoundError):
        await service.get_ticket(uuid4(), uuid4(), uuid4())

    service.ticket_repository.get_by_id.assert_not_awaited()


async def test_mutation_enqueue_failure_does_not_fail_ticket_update(
    ticket_service: Any,
) -> None:
    service, transaction, enqueue = ticket_service
    ticket = make_ticket()
    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id_for_update.return_value = ticket
    service.ticket_repository.update.return_value = ticket
    configure_event_persistence(service)
    configure_webhooks(service, endpoint_ids=[uuid4()])
    enqueue.side_effect = RuntimeError("Taskiq broker is unavailable")

    result = await service.update_ticket(
        actor_user_id=uuid4(),
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        ticket_data=TicketUpdate(description="Updated description"),
    )

    assert result.description == "Updated description"
    assert transaction.committed is True
    service.webhook_delivery_repository.create.assert_awaited_once()
    enqueue.assert_awaited_once()


async def test_all_reads_and_mutations_return_404_for_missing_membership(
    ticket_service: Any,
) -> None:
    """Membership absence is deliberately indistinguishable from no tenant."""

    service, _, enqueue = ticket_service
    service.membership_repository.get_by_user_and_organization.return_value = None

    with pytest.raises(NotFoundError) as create_error:
        await service.create_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_data=TicketCreate(
                title="Issue",
                description="Details",
                priority=TicketPriority.NORMAL,
            ),
        )
    assert_error_code(create_error.value, "ORGANIZATION_NOT_FOUND")

    with pytest.raises(NotFoundError) as update_error:
        await service.update_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            ticket_data=TicketUpdate(title="Changed"),
        )
    assert_error_code(update_error.value, "ORGANIZATION_NOT_FOUND")

    with pytest.raises(NotFoundError) as status_error:
        await service.change_ticket_status(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            new_status=TicketStatus.IN_PROGRESS,
        )
    assert_error_code(status_error.value, "ORGANIZATION_NOT_FOUND")

    with pytest.raises(NotFoundError) as assignment_error:
        await service.assign_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
            assignee_user_id=uuid4(),
        )
    assert_error_code(assignment_error.value, "ORGANIZATION_NOT_FOUND")

    with pytest.raises(NotFoundError) as delete_error:
        await service.delete_ticket(
            actor_user_id=uuid4(),
            organization_id=uuid4(),
            ticket_id=uuid4(),
        )
    assert_error_code(delete_error.value, "ORGANIZATION_NOT_FOUND")

    enqueue.assert_not_awaited()


# ---------------------------------------------------------------------------
# Retrieve ticket event history
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [OrganizationRole.AGENT, OrganizationRole.ADMIN],
)
async def test_get_ticket_events_allows_staff_members(
    ticket_service: Any,
    role: OrganizationRole,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket = make_ticket(organization_id=organization_id)

    events = [
        SimpleNamespace(id=uuid4(), event_type="ticket.created"),
        SimpleNamespace(id=uuid4(), event_type="ticket.updated"),
    ]

    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(role)
    )
    service.ticket_repository.get_by_id.return_value = ticket
    service.ticket_event_repository.get_by_ticket.return_value = events

    result = await service.get_ticket_events(
        actor_user_id=actor_id,
        organization_id=organization_id,
        ticket_id=ticket.id,
    )

    assert result == events

    service.ticket_event_repository.get_by_ticket.assert_awaited_once_with(
        ticket_id=ticket.id,
        organization_id=organization_id,
    )


async def test_get_ticket_events_allows_customer_to_read_own_ticket(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    customer_id = uuid4()
    organization_id = uuid4()

    ticket = make_ticket(
        organization_id=organization_id,
        created_by=customer_id,
    )
    events = [
        SimpleNamespace(id=uuid4(), event_type="ticket.created"),
    ]

    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )
    service.ticket_repository.get_by_id.return_value = ticket
    service.ticket_event_repository.get_by_ticket.return_value = events

    result = await service.get_ticket_events(
        actor_user_id=customer_id,
        organization_id=organization_id,
        ticket_id=ticket.id,
    )

    assert result == events

    service.ticket_event_repository.get_by_ticket.assert_awaited_once_with(
        ticket_id=ticket.id,
        organization_id=organization_id,
    )


async def test_get_ticket_events_hides_another_customers_ticket(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()

    ticket = make_ticket(
        organization_id=organization_id,
        created_by=uuid4(),
    )

    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.CUSTOMER)
    )
    service.ticket_repository.get_by_id.return_value = ticket

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_ticket_events(
            actor_user_id=actor_id,
            organization_id=organization_id,
            ticket_id=ticket.id,
        )

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")

    service.ticket_event_repository.get_by_ticket.assert_not_awaited()


async def test_get_ticket_events_returns_not_found_for_missing_membership(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket_id = uuid4()

    service.membership_repository.get_by_user_and_organization.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_ticket_events(
            actor_user_id=actor_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
        )

    assert_error_code(exc_info.value, "ORGANIZATION_NOT_FOUND")

    service.ticket_repository.get_by_id.assert_not_awaited()
    service.ticket_event_repository.get_by_ticket.assert_not_awaited()


async def test_get_ticket_events_returns_not_found_for_missing_ticket(
    ticket_service: Any,
) -> None:
    service, _, _ = ticket_service
    actor_id = uuid4()
    organization_id = uuid4()
    ticket_id = uuid4()

    service.membership_repository.get_by_user_and_organization.return_value = (
        make_membership(OrganizationRole.AGENT)
    )
    service.ticket_repository.get_by_id.return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_ticket_events(
            actor_user_id=actor_id,
            organization_id=organization_id,
            ticket_id=ticket_id,
        )

    assert_error_code(exc_info.value, "TICKET_NOT_FOUND")

    service.ticket_repository.get_by_id.assert_awaited_once_with(
        ticket_id=ticket_id,
        organization_id=organization_id,
    )
    service.ticket_event_repository.get_by_ticket.assert_not_awaited()
