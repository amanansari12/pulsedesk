"""TESTS FOR TICKET-TAG REPOSITORY OPERATIONS."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.ticket_tag import TicketTag
from app.repositories.ticket_tag import TicketTagRepository


@pytest.fixture
def mock_session() -> MagicMock:
    """CREATE A MOCK ASYNC DATABASE SESSION."""

    session = MagicMock()
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.delete = AsyncMock()

    return session


@pytest.fixture
def repository(mock_session: MagicMock) -> TicketTagRepository:
    """CREATE A TICKET-TAG REPOSITORY INSTANCE."""

    return TicketTagRepository(mock_session)


@pytest.fixture
def ticket_tag() -> TicketTag:
    """CREATE A MOCK TICKET-TAG ASSOCIATION."""

    association = MagicMock(spec=TicketTag)
    association.ticket_id = uuid4()
    association.tag_id = uuid4()
    association.organization_id = uuid4()

    return association


@pytest.mark.asyncio
async def test_get_by_ticket_returns_associations(
    repository: TicketTagRepository,
    mock_session: MagicMock,
    ticket_tag: TicketTag,
) -> None:
    """TEST RETRIEVING ALL TAG ASSOCIATIONS FOR A TICKET."""

    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [ticket_tag]
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_ticket(
        ticket_tag.ticket_id,
        ticket_tag.organization_id,
    )

    assert result == [ticket_tag]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_ticket_returns_empty_list(
    repository: TicketTagRepository,
    mock_session: MagicMock,
    ticket_tag: TicketTag,
) -> None:
    """Test retrieving Tag association when none exist."""

    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_ticket(
        ticket_tag.ticket_id,
        ticket_tag.organization_id,
    )

    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_ticket_and_tag_returns_association(
    repository: TicketTagRepository,
    mock_session: MagicMock,
    ticket_tag: TicketTag,
) -> None:
    """Test retrieving a specific ticket-tag association."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = ticket_tag
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_ticket_and_tag(
        ticket_tag.ticket_id,
        ticket_tag.tag_id,
        ticket_tag.organization_id,
    )

    assert result == ticket_tag
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_ticket_and_tag_returns_none(
    repository: TicketTagRepository,
    mock_session: MagicMock,
    ticket_tag: TicketTag,
) -> None:
    """Test retreiving an association that does not exist"""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await repository.get_by_ticket_and_tag(
        ticket_tag.ticket_id,
        ticket_tag.tag_id,
        ticket_tag.organization_id,
    )

    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_adds_and_flushes_association(
    repository: TicketTagRepository,
    mock_session: MagicMock,
    ticket_tag: TicketTag,
) -> None:
    """Test creating a ticket-tag association"""

    result = await repository.create(ticket_tag)

    assert result == ticket_tag
    mock_session.add.assert_called_once_with(ticket_tag)
    mock_session.flush.assert_awaited_once()
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_delete_removes_association(
    repository: TicketTagRepository,
    mock_session: MagicMock,
    ticket_tag: TicketTag,
) -> None:
    """Test Deleting a ticket-tag association."""

    await repository.delete(ticket_tag)

    mock_session.delete.assert_awaited_once_with(ticket_tag)
    mock_session.flush.assert_awaited_once()
    mock_session.commit.assert_not_called()
