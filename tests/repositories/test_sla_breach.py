"""Tests for SLA breach repository operations."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.sla_breach import SLABreach
from app.repositories.sla_breach import SLABreachRepository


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
def repository(mock_session: MagicMock) -> SLABreachRepository:
    """Create an SLA breach repository instance."""

    # INJECT THE MOCK SESSION TO AVOID REAL DATABASE OPERATIONS.
    return SLABreachRepository(mock_session)


@pytest.fixture
def sla_breach() -> SLABreach:
    """Create a mock SLA breach record."""

    # CREATE A MOCK BREACH WITH THE ATTRIBUTES REQUIRED BY THE REPOSITORY.
    breach = MagicMock(spec=SLABreach)
    breach.id = uuid4()
    breach.ticket_id = uuid4()
    breach.organization_id = uuid4()
    breach.breach_type = "first_response"
    breach.breached_at = datetime.now(UTC)

    return breach


@pytest.mark.asyncio
async def test_get_by_ticket_returns_breaches(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test retrieving all SLA breaches belonging to a ticket."""

    # MOCK THE SQLALCHEMY RESULT TO RETURN ONE SLA BREACH.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [sla_breach]
    mock_session.execute.return_value = mock_result

    # REQUEST BREACHES USING THE TICKET AND ORGANIZATION IDENTIFIERS.
    result = await repository.get_by_ticket(
        sla_breach.ticket_id,
        sla_breach.organization_id,
    )

    # VERIFY THE BREACH IS RETURNED AND THE QUERY IS EXECUTED.
    assert result == [sla_breach]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_ticket_returns_empty_list(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test retrieving breaches when a ticket has no SLA breaches."""

    # MOCK THE SQLALCHEMY RESULT TO RETURN NO BREACHES.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    # REQUEST BREACHES FOR A TICKET WITHOUT ANY RECORDED BREACHES.
    result = await repository.get_by_ticket(
        sla_breach.ticket_id,
        sla_breach.organization_id,
    )

    # VERIFY AN EMPTY LIST IS RETURNED.
    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_breach(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test retrieving an SLA breach by ID."""

    # MOCK THE QUERY RESULT TO RETURN THE REQUESTED BREACH.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = sla_breach
    mock_session.execute.return_value = mock_result

    # REQUEST THE BREACH USING ITS ID AND ORGANIZATION ID.
    result = await repository.get_by_id(
        sla_breach.id,
        sla_breach.organization_id,
    )

    # VERIFY THE CORRECT BREACH IS RETURNED.
    assert result == sla_breach
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test retrieving an SLA breach that does not exist."""

    # MOCK THE QUERY RESULT TO REPRESENT A MISSING BREACH.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # REQUEST A BREACH THAT DOES NOT EXIST.
    result = await repository.get_by_id(
        sla_breach.id,
        sla_breach.organization_id,
    )

    # VERIFY NONE IS RETURNED WHEN THE BREACH IS NOT FOUND.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_ticket_and_type_returns_breach(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test retrieving an SLA breach by ticket and breach type."""

    # MOCK THE QUERY RESULT TO RETURN AN EXISTING BREACH.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = sla_breach
    mock_session.execute.return_value = mock_result

    # REQUEST THE BREACH USING TICKET, TYPE, AND ORGANIZATION IDENTIFIERS.
    result = await repository.get_by_ticket_and_type(
        sla_breach.ticket_id,
        sla_breach.breach_type,
        sla_breach.organization_id,
    )

    # VERIFY THE EXISTING BREACH IS RETURNED.
    assert result == sla_breach
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_ticket_and_type_returns_none(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test retrieving a breach type that has not been recorded."""

    # MOCK THE QUERY RESULT TO REPRESENT A NON-EXISTING BREACH TYPE.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # REQUEST A BREACH THAT HAS NOT BEEN RECORDED FOR THE TICKET.
    result = await repository.get_by_ticket_and_type(
        sla_breach.ticket_id,
        sla_breach.breach_type,
        sla_breach.organization_id,
    )

    # VERIFY NONE IS RETURNED.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_adds_and_flushes_breach(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test creating an SLA breach record."""

    # CREATE THE SLA BREACH THROUGH THE REPOSITORY.
    result = await repository.create(sla_breach)

    # VERIFY THE BREACH IS ADDED TO THE DATABASE SESSION.
    assert result == sla_breach
    mock_session.add.assert_called_once_with(sla_breach)

    # VERIFY THE SESSION IS FLUSHED AND THE BREACH IS REFRESHED.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(sla_breach)

    # VERIFY THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_create_if_not_exists_creates_breach(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test inserting a new SLA breach."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = sla_breach
    mock_session.execute.return_value = mock_result

    result = await repository.create_if_not_exists(sla_breach)

    assert result == sla_breach
    mock_session.execute.assert_awaited_once()
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_create_if_not_exists_returns_none_for_duplicate(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test that an existing SLA breach is not inserted again."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await repository.create_if_not_exists(sla_breach)

    assert result is None
    mock_session.execute.assert_awaited_once()
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_create_if_not_exists_uses_conflict_constraint(
    repository: SLABreachRepository,
    mock_session: MagicMock,
    sla_breach: SLABreach,
) -> None:
    """Test that breach insertion uses the unique constraint."""

    from sqlalchemy.dialects import postgresql

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = sla_breach
    mock_session.execute.return_value = mock_result

    await repository.create_if_not_exists(sla_breach)

    statement = mock_session.execute.await_args.args[0]
    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "ON CONFLICT ON CONSTRAINT uq_sla_breach_ticket_type" in compiled
    assert "DO NOTHING" in compiled
    assert "RETURNING" in compiled
