"""Tests for ticket event repository operations."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.ticket_event import TicketEvent
from app.repositories.ticket_event import TicketEventRepository


@pytest.fixture
def mock_session() -> MagicMock:
    """Create a mock async database session."""

    session = MagicMock()

    # MOCK ASYNC DATABASE OPERATIONS USED BY THE REPOSITORY.
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    return session


@pytest.fixture
def repository(mock_session: MagicMock) -> TicketEventRepository:
    """Create a ticket event repository instance."""

    # INJECT THE MOCK SESSION TO AVOID REAL DATABASE OPERATIONS.
    return TicketEventRepository(mock_session)


@pytest.fixture
def ticket_event() -> TicketEvent:
    """Create a mock ticket event."""

    # CREATE A MOCK EVENT WITH THE ATTRIBUTES REQUIRED BY THE REPOSITORY.
    event = MagicMock(spec=TicketEvent)
    event.id = uuid4()
    event.ticket_id = uuid4()
    event.organization_id = uuid4()
    event.event_type = "ticket.created"
    event.event_metadata = {}

    return event


@pytest.mark.asyncio
async def test_get_by_ticket_returns_events(
    repository: TicketEventRepository,
    mock_session: MagicMock,
    ticket_event: TicketEvent,
) -> None:
    """Test retrieving all events belonging to a ticket."""

    # MOCK THE SQLALCHEMY RESULT TO RETURN ONE TICKET EVENT.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [ticket_event]
    mock_session.execute.return_value = mock_result

    # REQUEST EVENTS USING THE TICKET AND ORGANIZATION IDENTIFIERS.
    result = await repository.get_by_ticket(
        ticket_event.ticket_id,
        ticket_event.organization_id,
    )

    # VERIFY THE EVENT IS RETURNED AND THE DATABASE QUERY IS EXECUTED.
    assert result == [ticket_event]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_ticket_returns_empty_list(
    repository: TicketEventRepository,
    mock_session: MagicMock,
    ticket_event: TicketEvent,
) -> None:
    """Test retrieving events when a ticket has no events."""

    # MOCK THE SQLALCHEMY RESULT TO RETURN NO EVENTS.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    # REQUEST EVENTS FOR A TICKET WITHOUT ANY RECORDED EVENTS.
    result = await repository.get_by_ticket(
        ticket_event.ticket_id,
        ticket_event.organization_id,
    )

    # VERIFY AN EMPTY LIST IS RETURNED INSTEAD OF AN ERROR.
    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_event(
    repository: TicketEventRepository,
    mock_session: MagicMock,
    ticket_event: TicketEvent,
) -> None:
    """Test retrieving a ticket event by ID."""

    # MOCK THE QUERY RESULT TO RETURN THE REQUESTED EVENT.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = ticket_event
    mock_session.execute.return_value = mock_result

    # REQUEST THE EVENT USING ITS ID AND ORGANIZATION ID.
    result = await repository.get_by_id(
        ticket_event.id,
        ticket_event.organization_id,
    )

    # VERIFY THE CORRECT EVENT IS RETURNED.
    assert result == ticket_event
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none(
    repository: TicketEventRepository,
    mock_session: MagicMock,
    ticket_event: TicketEvent,
) -> None:
    """Test retrieving a ticket event that does not exist."""

    # MOCK THE QUERY RESULT TO REPRESENT AN EVENT THAT WAS NOT FOUND.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # REQUEST AN EVENT THAT DOES NOT EXIST.
    result = await repository.get_by_id(
        ticket_event.id,
        ticket_event.organization_id,
    )

    # VERIFY THE REPOSITORY RETURNS NONE WHEN NO EVENT IS FOUND.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_adds_and_flushes_event(
    repository: TicketEventRepository,
    mock_session: MagicMock,
    ticket_event: TicketEvent,
) -> None:
    """Test creating a ticket event."""

    # CREATE THE EVENT THROUGH THE REPOSITORY.
    result = await repository.create(ticket_event)

    # VERIFY THE EVENT IS ADDED TO THE SESSION.
    assert result == ticket_event
    mock_session.add.assert_called_once_with(ticket_event)

    # VERIFY THE SESSION IS FLUSHED AND THE EVENT IS REFRESHED.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(ticket_event)

    # VERIFY THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()
