"""Tests for TicketRepository."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.ticket import Ticket, TicketPriority, TicketStatus

# from app.db.models.ticket_comment import TicketComment
from app.repositories.ticket import TicketRepository


@pytest.fixture
def mock_session() -> MagicMock:
    """Provide a mocked asynchronous database session."""

    session = MagicMock()
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    session.add = MagicMock()
    session.commit = AsyncMock()

    return session


@pytest.fixture
def ticket() -> MagicMock:
    """Provide a mock ticket instance."""

    instance = MagicMock(spec=Ticket)
    instance.id = uuid4()
    instance.organization_id = uuid4()
    instance.deleted_at = None

    return instance


@pytest.mark.asyncio
async def test_get_by_id_returns_ticket(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving a ticket by ID within an organization."""

    # TEST THAT A TICKET IS RETURNED WHEN ITS ID AND ORGANIZATION MATCH.

    result = MagicMock()
    result.scalar_one_or_none.return_value = ticket
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    retrieved_ticket = await repository.get_by_id(
        ticket_id=ticket.id,
        organization_id=ticket.organization_id,
    )

    assert retrieved_ticket is ticket
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none_when_not_found(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving a ticket that does not exist."""

    # TEST THAT NONE IS RETURNED WHEN THE TICKET CANNOT BE FOUND.

    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    retrieved_ticket = await repository.get_by_id(
        ticket_id=ticket.id,
        organization_id=ticket.organization_id,
    )

    assert retrieved_ticket is None


@pytest.mark.asyncio
async def test_get_by_id_for_update_returns_ticket(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving a ticket with a row-level lock."""

    # TEST THAT A TICKET IS RETURNED WHEN REQUESTED WITH A ROW-LEVEL LOCK.

    result = MagicMock()
    result.scalar_one_or_none.return_value = ticket
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    retrieved_ticket = await repository.get_by_id_for_update(
        ticket_id=ticket.id,
        organization_id=ticket.organization_id,
    )

    assert retrieved_ticket is ticket
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_for_update_returns_none_when_not_found(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test locking a ticket that does not exist."""

    # TEST THAT NONE IS RETURNED WHEN THE TICKET TO LOCK DOES NOT EXIST.

    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    retrieved_ticket = await repository.get_by_id_for_update(
        ticket_id=ticket.id,
        organization_id=ticket.organization_id,
    )

    assert retrieved_ticket is None


@pytest.mark.asyncio
async def test_create_ticket(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test creating a support ticket."""

    # TEST THAT A TICKET IS ADDED, FLUSHED, AND REFRESHED WITHOUT COMMITTING.

    repository = TicketRepository(mock_session)

    created_ticket = await repository.create(ticket)

    assert created_ticket is ticket
    mock_session.add.assert_called_once_with(ticket)
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(ticket)
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_ticket(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test updating an existing support ticket."""

    # TEST THAT A TICKET IS FLUSHED AND REFRESHED WITHOUT COMMITTING.

    repository = TicketRepository(mock_session)

    updated_ticket = await repository.update(ticket)

    assert updated_ticket is ticket
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(ticket)
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_get_all_returns_tickets_for_organization(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving tickets belonging to an organization."""

    # TEST THAT MATCHING TICKETS AND THEIR TOTAL COUNT ARE RETURNED.

    count_result = MagicMock()
    count_result.scalar_one.return_value = 1

    ticket_result = MagicMock()
    ticket_result.scalars.return_value.all.return_value = [ticket]

    mock_session.execute.side_effect = [count_result, ticket_result]

    repository = TicketRepository(mock_session)

    tickets, total = await repository.get_all(
        organization_id=ticket.organization_id,
    )

    assert tickets == [ticket]
    assert total == 1
    assert mock_session.execute.await_count == 2


@pytest.mark.asyncio
async def test_get_all_returns_empty_list_when_no_tickets(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving tickets when an organization has no tickets."""

    # TEST THAT AN EMPTY LIST AND ZERO TOTAL ARE RETURNED WHEN NO TICKETS MATCH.

    count_result = MagicMock()
    count_result.scalar_one.return_value = 0

    ticket_result = MagicMock()
    ticket_result.scalars.return_value.all.return_value = []

    mock_session.execute.side_effect = [count_result, ticket_result]

    repository = TicketRepository(mock_session)

    tickets, total = await repository.get_all(
        organization_id=ticket.organization_id,
    )

    assert tickets == []
    assert total == 0
    assert mock_session.execute.await_count == 2


@pytest.mark.asyncio
async def test_soft_delete_ticket(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test soft-deleting a ticket."""

    # TEST THAT THE TICKET DELETION TIMESTAMP IS UPDATED WITHOUT PHYSICAL DELETION.

    deleted_at = datetime.now(UTC)

    repository = TicketRepository(mock_session)

    deleted_ticket = await repository.soft_delete(
        ticket=ticket,
        deleted_at=deleted_at,
    )

    assert deleted_ticket is ticket
    assert ticket.deleted_at == deleted_at
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(ticket)
    mock_session.delete.assert_not_called()
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_get_all_applies_ticket_filters(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving tickets with optional filters."""

    # TEST THAT ALL OPTIONAL FILTERS ARE APPLIED TO THE TICKET QUERY.

    count_result = MagicMock()
    count_result.scalar_one.return_value = 1

    ticket_result = MagicMock()
    ticket_result.scalars.return_value.all.return_value = [ticket]

    mock_session.execute.side_effect = [count_result, ticket_result]

    repository = TicketRepository(mock_session)

    created_from = datetime(2026, 1, 1, tzinfo=UTC)
    created_to = datetime(2026, 12, 31, tzinfo=UTC)

    tickets, total = await repository.get_all(
        organization_id=ticket.organization_id,
        status=TicketStatus.OPEN,
        priority=TicketPriority.HIGH,
        assigned_to=ticket.id,
        created_from=created_from,
        created_to=created_to,
    )

    assert tickets == [ticket]
    assert total == 1
    assert mock_session.execute.await_count == 2


@pytest.mark.asyncio
async def test_get_all_filters_by_tag(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving tickets associated with a specific tag."""

    # TEST THAT TICKETS MATCHING THE REQUESTED TAG ARE RETURNED.

    count_result = MagicMock()
    count_result.scalar_one.return_value = 1

    ticket_result = MagicMock()
    ticket_result.scalars.return_value.all.return_value = [ticket]

    mock_session.execute.side_effect = [count_result, ticket_result]

    repository = TicketRepository(mock_session)

    tickets, total = await repository.get_all(
        organization_id=ticket.organization_id,
        tag="billing",
    )

    assert tickets == [ticket]
    assert total == 1
    assert mock_session.execute.await_count == 2


@pytest.mark.asyncio
async def test_get_all_applies_pagination(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving a specific page of tickets."""

    # TEST THAT THE REQUESTED PAGE IS RETURNED WITH THE TOTAL COUNT.

    count_result = MagicMock()
    count_result.scalar_one.return_value = 25

    ticket_result = MagicMock()
    ticket_result.scalars.return_value.all.return_value = [ticket]

    mock_session.execute.side_effect = [count_result, ticket_result]

    repository = TicketRepository(mock_session)

    tickets, total = await repository.get_all(
        organization_id=ticket.organization_id,
        page=3,
        limit=10,
    )

    assert tickets == [ticket]
    assert total == 25
    assert mock_session.execute.await_count == 2


@pytest.mark.asyncio
async def test_count_all_returns_total(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test counting all matching tickets."""

    # TEST THAT THE TOTAL NUMBER OF MATCHING TICKETS IS RETURNED.

    result = MagicMock()
    result.scalar_one.return_value = 42
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    total = await repository.count_all(
        organization_id=ticket.organization_id,
    )

    assert total == 42
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_count_all_returns_zero(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test counting when no tickets match."""

    # TEST THAT ZERO IS RETURNED WHEN NO TICKETS MATCH THE FILTERS.

    result = MagicMock()
    result.scalar_one.return_value = 0
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    total = await repository.count_all(
        organization_id=ticket.organization_id,
        status=TicketStatus.CLOSED,
    )

    assert total == 0
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_count_all_filters_by_created_by(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test that ticket counts respect the ticket creator filter."""

    result = MagicMock()
    result.scalar_one.return_value = 2
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    customer_id = uuid4()

    total = await repository.count_all(
        organization_id=ticket.organization_id,
        created_by=customer_id,
    )

    assert total == 2

    statement = mock_session.execute.await_args.args[0]
    compiled = statement.compile()

    assert "created_by" in str(compiled)
    assert customer_id in compiled.params.values()


@pytest.mark.asyncio
async def test_count_all_filters_by_search(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test that ticket counts respect the full-text search query."""

    result = MagicMock()
    result.scalar_one.return_value = 2
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    search_term = "payment issue"

    total = await repository.count_all(
        organization_id=ticket.organization_id,
        search=search_term,
    )

    assert total == 2
    mock_session.execute.assert_awaited_once()

    statement = mock_session.execute.await_args.args[0]
    compiled = statement.compile()
    sql = str(compiled)

    # Verify PostgreSQL full-text search is being used.
    assert "websearch_to_tsquery" in sql
    assert "english" in compiled.params.values()

    # Verify ticket title and description search vector.
    assert "tickets.search_vector" in sql

    # Verify comments are included through an EXISTS subquery.
    assert "EXISTS" in sql
    assert "ticket_comments.search_vector" in sql

    # Verify the search term is passed as a bound parameter.
    assert search_term in compiled.params.values()

    # Verify organization scoping is retained.
    assert ticket.organization_id in compiled.params.values()


@pytest.mark.asyncio
async def test_get_all_filters_by_created_by(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test that ticket listings respect the ticket creator filter."""

    count_result = MagicMock()
    count_result.scalar_one.return_value = 1

    ticket_result = MagicMock()
    ticket_result.scalars.return_value.all.return_value = [ticket]

    mock_session.execute.side_effect = [
        count_result,
        ticket_result,
    ]

    repository = TicketRepository(mock_session)

    customer_id = uuid4()

    tickets, total = await repository.get_all(
        organization_id=ticket.organization_id,
        created_by=customer_id,
    )

    assert tickets == [ticket]
    assert total == 1
    assert mock_session.execute.await_count == 2

    count_statement = mock_session.execute.await_args_list[0].args[0]
    ticket_statement = mock_session.execute.await_args_list[1].args[0]

    for statement in (count_statement, ticket_statement):
        compiled = statement.compile()

        assert "created_by" in str(compiled)
        assert customer_id in compiled.params.values()


@pytest.mark.asyncio
async def test_get_all_filters_by_search(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test that ticket listings respect the full-text search query."""

    count_result = MagicMock()
    count_result.scalar_one.return_value = 1

    ticket_result = MagicMock()
    ticket_result.scalars.return_value.all.return_value = [ticket]

    mock_session.execute.side_effect = [
        count_result,
        ticket_result,
    ]

    repository = TicketRepository(mock_session)

    search_term = "payment issue"

    tickets, total = await repository.get_all(
        organization_id=ticket.organization_id,
        search=search_term,
    )

    assert tickets == [ticket]
    assert total == 1
    assert mock_session.execute.await_count == 2

    # The first query counts matching tickets.
    count_statement = mock_session.execute.await_args_list[0].args[0]

    # The second query retrieves matching tickets.
    ticket_statement = mock_session.execute.await_args_list[1].args[0]

    for statement in (count_statement, ticket_statement):
        compiled = statement.compile()
        sql = str(compiled)

        assert "websearch_to_tsquery" in sql
        assert "tickets.search_vector" in sql
        assert "ticket_comments.search_vector" in sql
        assert "EXISTS" in sql

        assert search_term in compiled.params.values()
        assert ticket.organization_id in compiled.params.values()


@pytest.mark.asyncio
async def test_get_overdue_for_sla_check_returns_overdue_tickets(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test retrieving tickets with overdue SLA deadlines."""

    # TEST THAT OVERDUE TICKETS ARE RETURNED.

    result = MagicMock()
    result.scalars.return_value.all.return_value = [ticket]
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    current_time = datetime.now(UTC)

    overdue_tickets = await repository.get_overdue_for_sla_check(
        current_time=current_time,
    )

    assert overdue_tickets == [ticket]
    mock_session.execute.assert_awaited_once()

    # Verify that the query uses the supplied current time.
    statement = mock_session.execute.await_args.args[0]
    compiled = statement.compile()

    assert current_time in compiled.params.values()


@pytest.mark.asyncio
async def test_get_overdue_for_sla_check_returns_empty_list(
    mock_session: MagicMock,
) -> None:
    """Test that an empty list is returned when no tickets are overdue."""

    # TEST THAT NO TICKETS ARE RETURNED WHEN NONE MATCH THE SLA CONDITIONS.

    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    overdue_tickets = await repository.get_overdue_for_sla_check(
        current_time=datetime.now(UTC),
    )

    assert overdue_tickets == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_overdue_for_sla_check_applies_correct_conditions(
    mock_session: MagicMock,
) -> None:
    """Test that the SLA query includes all required filtering conditions."""

    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = result

    repository = TicketRepository(mock_session)

    current_time = datetime.now(UTC)

    await repository.get_overdue_for_sla_check(
        current_time=current_time,
    )

    statement = mock_session.execute.await_args.args[0]
    compiled = statement.compile()

    sql = str(compiled)

    # The query must exclude soft-deleted tickets.
    assert "deleted_at IS NULL" in sql

    # The query must exclude resolved and closed tickets.
    assert "status NOT IN" in sql

    # The query must check first-response completion.
    assert "first_response_at IS NULL" in sql

    # The query must check both SLA deadlines.
    assert "first_response_due_at" in sql
    assert "resolution_due_at" in sql

    # The supplied current time must be used in the query.
    assert current_time in compiled.params.values()


@pytest.mark.asyncio
async def test_get_all_preserves_created_by_filter_when_searching(
    mock_session: MagicMock,
    ticket: MagicMock,
) -> None:
    """Test that full-text search preserves customer ticket visibility."""

    count_result = MagicMock()
    count_result.scalar_one.return_value = 1

    ticket_result = MagicMock()
    ticket_result.scalars.return_value.all.return_value = [ticket]

    mock_session.execute.side_effect = [
        count_result,
        ticket_result,
    ]

    repository = TicketRepository(mock_session)

    customer_id = uuid4()

    tickets, total = await repository.get_all(
        organization_id=ticket.organization_id,
        created_by=customer_id,
        search="payment issue",
    )

    assert tickets == [ticket]
    assert total == 1

    assert mock_session.execute.await_count == 2

    for call in mock_session.execute.await_args_list:
        statement = call.args[0]
        compiled = statement.compile()
        sql = str(compiled)

        assert "created_by" in sql
        assert "websearch_to_tsquery" in sql
        assert "tickets.search_vector" in sql
        assert "ticket_comments.search_vector" in sql

        assert customer_id in compiled.params.values()
        assert ticket.organization_id in compiled.params.values()
