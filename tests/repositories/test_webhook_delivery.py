"""Tests for webhook delivery repository operations."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.db.models.webhook_delivery import WebhookDelivery
from app.repositories.webhook_delivery import WebhookDeliveryRepository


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
def repository(mock_session: MagicMock) -> WebhookDeliveryRepository:
    """Create a webhook delivery repository instance."""

    # INJECT THE MOCK SESSION TO AVOID REAL DATABASE OPERATIONS.
    return WebhookDeliveryRepository(mock_session)


@pytest.fixture
def webhook_delivery() -> WebhookDelivery:
    """Create a mock webhook delivery record."""

    # CREATE A MOCK DELIVERY WITH THE ATTRIBUTES REQUIRED BY THE REPOSITORY.
    delivery = MagicMock(spec=WebhookDelivery)
    delivery.id = uuid4()
    delivery.organization_id = uuid4()
    delivery.webhook_endpoint_id = uuid4()
    delivery.ticket_event_id = uuid4()
    delivery.payload = {"event": "ticket.created"}
    delivery.status = "pending"
    delivery.attempt_count = 0
    delivery.created_at = datetime.now(UTC)
    delivery.next_attempt_at = None

    return delivery


@pytest.mark.asyncio
async def test_get_by_id_returns_delivery(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test retrieving a webhook delivery by ID."""

    # MOCK THE QUERY RESULT TO RETURN THE REQUESTED DELIVERY.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = webhook_delivery
    mock_session.execute.return_value = mock_result

    # REQUEST THE DELIVERY USING ITS ID AND ORGANIZATION ID.
    result = await repository.get_by_id(
        webhook_delivery.id,
        webhook_delivery.organization_id,
    )

    # VERIFY THE CORRECT DELIVERY IS RETURNED.
    assert result == webhook_delivery
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test retrieving a webhook delivery that does not exist."""

    # MOCK THE QUERY RESULT TO REPRESENT A MISSING DELIVERY.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # REQUEST A DELIVERY THAT DOES NOT EXIST.
    result = await repository.get_by_id(
        webhook_delivery.id,
        webhook_delivery.organization_id,
    )

    # VERIFY NONE IS RETURNED WHEN THE DELIVERY IS NOT FOUND.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_for_manual_retry_returns_delivery(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test retrieving a delivery for manual retry."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = webhook_delivery
    mock_session.execute.return_value = mock_result

    result = await repository.get_for_manual_retry(
        delivery_id=webhook_delivery.id,
        endpoint_id=webhook_delivery.webhook_endpoint_id,
        organization_id=webhook_delivery.organization_id,
    )

    assert result is webhook_delivery
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_for_manual_retry_returns_none_when_not_found(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test manual retry lookup when delivery is unavailable."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await repository.get_for_manual_retry(
        delivery_id=webhook_delivery.id,
        endpoint_id=uuid4(),
        organization_id=webhook_delivery.organization_id,
    )

    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_for_manual_retry_uses_row_lock_and_scopes_query(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test manual retry lookup uses locking and ownership filters."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = webhook_delivery
    mock_session.execute.return_value = mock_result

    await repository.get_for_manual_retry(
        delivery_id=webhook_delivery.id,
        endpoint_id=webhook_delivery.webhook_endpoint_id,
        organization_id=webhook_delivery.organization_id,
    )

    statement = mock_session.execute.await_args.args[0]

    compiled = statement.compile(
        dialect=postgresql.dialect(),
    )

    sql = str(compiled).upper()

    assert "FOR UPDATE" in sql
    assert "WEBHOOK_ENDPOINT_ID" in sql
    assert "ORGANIZATION_ID" in sql

    assert webhook_delivery.id in compiled.params.values()
    assert webhook_delivery.webhook_endpoint_id in compiled.params.values()
    assert webhook_delivery.organization_id in compiled.params.values()


@pytest.mark.asyncio
async def test_get_by_endpoint_returns_deliveries(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test retrieving all deliveries belonging to an endpoint."""

    # MOCK THE QUERY RESULT TO RETURN ONE DELIVERY.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [webhook_delivery]
    mock_session.execute.return_value = mock_result

    # REQUEST DELIVERIES WITHOUT APPLYING A STATUS FILTER.
    result = await repository.get_by_endpoint(
        webhook_delivery.webhook_endpoint_id,
        webhook_delivery.organization_id,
    )

    # VERIFY THE DELIVERY IS RETURNED.
    assert result == [webhook_delivery]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_endpoint_returns_empty_list(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test retrieving deliveries when an endpoint has none."""

    # MOCK THE QUERY RESULT TO RETURN NO DELIVERIES.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    # REQUEST DELIVERIES FOR AN ENDPOINT WITHOUT DELIVERY HISTORY.
    result = await repository.get_by_endpoint(
        webhook_delivery.webhook_endpoint_id,
        webhook_delivery.organization_id,
    )

    # VERIFY AN EMPTY LIST IS RETURNED.
    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_endpoint_with_status_returns_deliveries(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test retrieving endpoint deliveries filtered by status."""

    # MOCK THE QUERY RESULT TO RETURN A DELIVERY WITH THE REQUESTED STATUS.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [webhook_delivery]
    mock_session.execute.return_value = mock_result

    # REQUEST ONLY PENDING DELIVERIES.
    result = await repository.get_by_endpoint(
        webhook_delivery.webhook_endpoint_id,
        webhook_delivery.organization_id,
        status="pending",
    )

    # VERIFY THE MATCHING DELIVERY IS RETURNED.
    assert result == [webhook_delivery]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_due_for_sweeper_returns_deliveries(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test retrieving deliveries eligible for sweeper processing."""

    # MOCK THE QUERY RESULT TO RETURN ONE DUE DELIVERY.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [webhook_delivery]
    mock_session.execute.return_value = mock_result

    cutoff = datetime.now(UTC)

    # REQUEST DELIVERIES THAT ARE DUE FOR PROCESSING.
    result = await repository.get_due_for_sweeper(cutoff)

    # VERIFY THE DELIVERY IS RETURNED.
    assert result == [webhook_delivery]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_due_for_sweeper_returns_empty_list(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
) -> None:
    """Test sweeper retrieval when no deliveries are due."""

    # MOCK THE QUERY RESULT TO RETURN NO DUE DELIVERIES.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    cutoff = datetime.now(UTC)

    # REQUEST DELIVERIES THAT ARE DUE FOR PROCESSING.
    result = await repository.get_due_for_sweeper(cutoff)

    # VERIFY AN EMPTY LIST IS RETURNED.
    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_adds_and_flushes_delivery(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test creating a webhook delivery record."""

    # CREATE THE DELIVERY THROUGH THE REPOSITORY.
    result = await repository.create(webhook_delivery)

    # VERIFY THE DELIVERY IS ADDED TO THE SESSION.
    assert result == webhook_delivery
    mock_session.add.assert_called_once_with(webhook_delivery)

    # VERIFY THE SESSION IS FLUSHED AND THE DELIVERY IS REFRESHED.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(webhook_delivery)

    # VERIFY THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_flushes_and_refreshes_delivery(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test updating a webhook delivery record."""

    # UPDATE THE DELIVERY THROUGH THE REPOSITORY.
    result = await repository.update(webhook_delivery)

    # VERIFY THE SAME DELIVERY INSTANCE IS RETURNED.
    assert result == webhook_delivery

    # VERIFY THE SESSION IS FLUSHED AND THE DELIVERY IS REFRESHED.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(webhook_delivery)

    # VERIFY THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_get_for_update_returns_eligible_delivery(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test claiming an eligible webhook delivery."""

    # Mock PostgreSQL's query result to return the delivery.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = webhook_delivery
    mock_session.execute.return_value = mock_result

    # Attempt to claim the delivery.
    result = await repository.get_for_update(webhook_delivery.id)

    # Verify the eligible delivery is returned.
    assert result == webhook_delivery
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_for_update_returns_none_when_unavailable(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test claiming a delivery that is unavailable or ineligible."""

    # Simulate PostgreSQL returning no matching unlocked row.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # Attempt to claim the unavailable delivery.
    result = await repository.get_for_update(webhook_delivery.id)

    # Verify no delivery is returned.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_for_update_uses_skip_locked(
    repository: WebhookDeliveryRepository,
    mock_session: MagicMock,
    webhook_delivery: WebhookDelivery,
) -> None:
    """Test that delivery claiming uses PostgreSQL row locking."""

    # Prepare a mocked query result.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = webhook_delivery
    mock_session.execute.return_value = mock_result

    # Execute the repository method.
    await repository.get_for_update(webhook_delivery.id)

    # Retrieve the SQLAlchemy statement passed to execute().
    statement = mock_session.execute.await_args.args[0]

    # Compile the statement using PostgreSQL's SQL dialect.
    compiled_statement = statement.compile(
        dialect=postgresql.dialect(),
    )

    sql = str(compiled_statement).upper()

    # Verify PostgreSQL row locking and skip-locked behaviour.
    assert "FOR UPDATE" in sql
    assert "SKIP LOCKED" in sql

    # Verify only pending and retrying deliveries are eligible.
    assert "STATUS IN" in sql
    # Verify that only pending and retrying deliveries are eligible.

    status_values = next(
        value for value in compiled_statement.params.values() if isinstance(value, list)
    )

    assert status_values == ["pending", "retrying"]
