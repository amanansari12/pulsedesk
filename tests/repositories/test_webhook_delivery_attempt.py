"""Tests for webhook delivery attempt repository operations."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.webhook_delivery_attempt import WebhookDeliveryAttempt
from app.repositories.webhook_delivery_attempt import WebhookDeliveryAttemptRepository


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
def repository(
    mock_session: MagicMock,
) -> WebhookDeliveryAttemptRepository:
    """Create a webhook delivery attempt repository instance."""

    # INJECT THE MOCK SESSION TO AVOID REAL DATABASE OPERATIONS.
    return WebhookDeliveryAttemptRepository(mock_session)


@pytest.fixture
def webhook_attempt() -> WebhookDeliveryAttempt:
    """Create a mock webhook delivery attempt."""

    # CREATE A MOCK ATTEMPT WITH THE REQUIRED ATTRIBUTES.
    attempt = MagicMock(spec=WebhookDeliveryAttempt)
    attempt.id = uuid4()
    attempt.delivery_id = uuid4()
    attempt.attempt_number = 1
    attempt.started_at = datetime.now(UTC)
    attempt.finished_at = None
    attempt.response_status = None
    attempt.error = None

    return attempt


@pytest.mark.asyncio
async def test_get_by_delivery_returns_attempts(
    repository: WebhookDeliveryAttemptRepository,
    mock_session: MagicMock,
    webhook_attempt: WebhookDeliveryAttempt,
) -> None:
    """Test retrieving all attempts belonging to a delivery."""

    # MOCK THE SQLALCHEMY RESULT TO RETURN ONE ATTEMPT.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [webhook_attempt]
    mock_session.execute.return_value = mock_result

    # REQUEST ATTEMPTS USING THE DELIVERY IDENTIFIER.
    result = await repository.get_by_delivery(webhook_attempt.delivery_id)

    # VERIFY THE ATTEMPT IS RETURNED.
    assert result == [webhook_attempt]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_delivery_returns_empty_list(
    repository: WebhookDeliveryAttemptRepository,
    mock_session: MagicMock,
    webhook_attempt: WebhookDeliveryAttempt,
) -> None:
    """Test retrieving attempts when a delivery has no attempt history."""

    # MOCK THE SQLALCHEMY RESULT TO RETURN NO ATTEMPTS.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    # REQUEST ATTEMPTS FOR A DELIVERY WITHOUT ATTEMPT HISTORY.
    result = await repository.get_by_delivery(webhook_attempt.delivery_id)

    # VERIFY AN EMPTY LIST IS RETURNED.
    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_attempt(
    repository: WebhookDeliveryAttemptRepository,
    mock_session: MagicMock,
    webhook_attempt: WebhookDeliveryAttempt,
) -> None:
    """Test retrieving a webhook delivery attempt by ID."""

    # MOCK THE QUERY RESULT TO RETURN THE REQUESTED ATTEMPT.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = webhook_attempt
    mock_session.execute.return_value = mock_result

    # REQUEST THE ATTEMPT USING ITS ID.
    result = await repository.get_by_id(webhook_attempt.id)

    # VERIFY THE CORRECT ATTEMPT IS RETURNED.
    assert result == webhook_attempt
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none(
    repository: WebhookDeliveryAttemptRepository,
    mock_session: MagicMock,
    webhook_attempt: WebhookDeliveryAttempt,
) -> None:
    """Test retrieving a webhook delivery attempt that does not exist."""

    # MOCK THE QUERY RESULT TO REPRESENT A MISSING ATTEMPT.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # REQUEST AN ATTEMPT THAT DOES NOT EXIST.
    result = await repository.get_by_id(webhook_attempt.id)

    # VERIFY NONE IS RETURNED.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_adds_and_flushes_attempt(
    repository: WebhookDeliveryAttemptRepository,
    mock_session: MagicMock,
    webhook_attempt: WebhookDeliveryAttempt,
) -> None:
    """Test creating a webhook delivery attempt."""

    # CREATE THE ATTEMPT THROUGH THE REPOSITORY.
    result = await repository.create(webhook_attempt)

    # VERIFY THE ATTEMPT IS ADDED TO THE SESSION.
    assert result == webhook_attempt
    mock_session.add.assert_called_once_with(webhook_attempt)

    # VERIFY THE SESSION IS FLUSHED AND THE ATTEMPT IS REFRESHED.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(webhook_attempt)

    # VERIFY THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()
