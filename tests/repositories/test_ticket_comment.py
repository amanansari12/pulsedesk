"""Tests for TicketCommentRepository."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.ticket_comment import TicketComment
from app.repositories.ticket_comment import TicketCommentRepository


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
def ticket_comment() -> MagicMock:
    """Provide a mock ticket comment instance."""

    instance = MagicMock(spec=TicketComment)
    instance.id = uuid4()
    instance.organization_id = uuid4()
    instance.ticket_id = uuid4()
    instance.author_id = uuid4()
    instance.body = "I need assistance with my billing."

    return instance


@pytest.mark.asyncio
async def test_get_all_by_ticket_returns_comments(
    mock_session: MagicMock,
    ticket_comment: MagicMock,
) -> None:
    """Test retrieving all comments belonging to a ticket."""

    # TEST THAT COMMENTS FOR THE REQUESTED TICKET ARE RETURNED.

    result = MagicMock()
    result.scalars.return_value.all.return_value = [ticket_comment]
    mock_session.execute.return_value = result

    repository = TicketCommentRepository(mock_session)

    comments = await repository.get_all_by_ticket(
        ticket_id=ticket_comment.ticket_id,
        organization_id=ticket_comment.organization_id,
    )

    assert comments == [ticket_comment]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_all_by_ticket_returns_empty_list(
    mock_session: MagicMock,
    ticket_comment: MagicMock,
) -> None:
    """Test retrieving comments when a ticket has no comments."""

    # TEST THAT AN EMPTY LIST IS RETURNED WHEN NO COMMENTS MATCH.

    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = result

    repository = TicketCommentRepository(mock_session)

    comments = await repository.get_all_by_ticket(
        ticket_id=ticket_comment.ticket_id,
        organization_id=ticket_comment.organization_id,
    )

    assert comments == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_comment(
    mock_session: MagicMock,
    ticket_comment: MagicMock,
) -> None:
    """Test retrieving a comment by ID within an organization."""

    # TEST THAT A COMMENT IS RETURNED WHEN ITS ID AND ORGANIZATION MATCH.

    result = MagicMock()
    result.scalar_one_or_none.return_value = ticket_comment
    mock_session.execute.return_value = result

    repository = TicketCommentRepository(mock_session)

    retrieved_comment = await repository.get_by_id(
        comment_id=ticket_comment.id,
        organization_id=ticket_comment.organization_id,
    )

    assert retrieved_comment is ticket_comment
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none_when_not_found(
    mock_session: MagicMock,
    ticket_comment: MagicMock,
) -> None:
    """Test retrieving a comment that does not exist."""

    # TEST THAT NONE IS RETURNED WHEN THE COMMENT CANNOT BE FOUND.

    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = result

    repository = TicketCommentRepository(mock_session)

    retrieved_comment = await repository.get_by_id(
        comment_id=ticket_comment.id,
        organization_id=ticket_comment.organization_id,
    )

    assert retrieved_comment is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_ticket_comment(
    mock_session: MagicMock,
    ticket_comment: MagicMock,
) -> None:
    """Test creating a new ticket comment."""

    # TEST THAT A COMMENT IS ADDED, FLUSHED, AND REFRESHED WITHOUT COMMITTING.

    repository = TicketCommentRepository(mock_session)

    created_comment = await repository.create(ticket_comment)

    assert created_comment is ticket_comment
    mock_session.add.assert_called_once_with(ticket_comment)
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(ticket_comment)
    mock_session.commit.assert_not_called()
