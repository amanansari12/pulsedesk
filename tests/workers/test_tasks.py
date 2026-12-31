"""Async unit tests for webhook background tasks."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest

from app.workers import tasks


class FakeTransaction:
    """Simulate an asynchronous database transaction."""

    def __init__(self) -> None:
        self.active = False

    async def __aenter__(self) -> Self:
        self.active = True
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object,
    ) -> bool:
        self.active = False
        return False


@pytest.fixture
def worker_context(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Create a webhook worker with mocked database dependencies."""

    delivery_id = uuid4()
    organization_id = uuid4()
    endpoint_id = uuid4()

    delivery = SimpleNamespace(
        id=delivery_id,
        organization_id=organization_id,
        webhook_endpoint_id=endpoint_id,
        payload={"event": "ticket.created", "ticket_id": "123"},
        status="pending",
        attempt_count=0,
        next_attempt_at=None,
        last_attempt_at=None,
        delivered_at=None,
        last_status_code=None,
        last_error=None,
    )

    endpoint = SimpleNamespace(
        id=endpoint_id,
        organization_id=organization_id,
        url="https://example.com/webhooks",
        secret_encrypted="encrypted-secret",
        is_active=True,
    )

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    transaction = FakeTransaction()
    session.begin.return_value = transaction

    delivery_repository = MagicMock()
    delivery_repository.get_for_update = AsyncMock(return_value=delivery)

    endpoint_repository = MagicMock()
    endpoint_repository.get_by_id = AsyncMock(return_value=endpoint)

    attempt_repository = MagicMock()
    attempt_repository.create = AsyncMock()

    monkeypatch.setattr(
        tasks,
        "async_session_factory",
        lambda: session,
    )
    monkeypatch.setattr(
        tasks,
        "WebhookDeliveryRepository",
        lambda session: delivery_repository,
    )
    monkeypatch.setattr(
        tasks,
        "WebhookEndpointRepository",
        lambda session: endpoint_repository,
    )
    monkeypatch.setattr(
        tasks,
        "WebhookDeliveryAttemptRepository",
        lambda session: attempt_repository,
    )

    return SimpleNamespace(
        delivery=delivery,
        endpoint=endpoint,
        session=session,
        transaction=transaction,
        delivery_repository=delivery_repository,
        endpoint_repository=endpoint_repository,
        attempt_repository=attempt_repository,
    )


async def run_webhook_task(delivery_id: Any) -> None:
    """Execute the webhook task directly."""

    await tasks.send_webhook(delivery_id=str(delivery_id))


# ======================================================================
# SUCCESSFUL DELIVERY
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_successful_delivery(
    worker_context: SimpleNamespace,
) -> None:
    """A successful HTTP response marks the delivery as delivered."""

    context = worker_context

    response = MagicMock(spec=httpx.Response)
    response.status_code = 200

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(
                b'{"event":"ticket.created"}',
                {"Content-Type": "application/json"},
            ),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            return_value=response,
        ) as send_mock,
    ):
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "delivered"
    assert context.delivery.delivered_at is not None
    assert context.delivery.next_attempt_at is None
    assert context.delivery.attempt_count == 1
    assert context.delivery.last_status_code == 200
    assert context.delivery.last_error is None

    send_mock.assert_awaited_once()
    context.attempt_repository.create.assert_awaited_once()


@pytest.mark.asyncio
async def test_send_webhook_records_attempt_details(
    worker_context: SimpleNamespace,
) -> None:
    """The worker records the correct attempt number and timestamps."""

    context = worker_context

    response = MagicMock(spec=httpx.Response)
    response.status_code = 200

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(b"{}", {}),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            return_value=response,
        ),
    ):
        await run_webhook_task(context.delivery.id)

    context.attempt_repository.create.assert_awaited_once()

    call_args = context.attempt_repository.create.await_args
    assert call_args is not None

    attempt = call_args.args[0]

    assert attempt.delivery_id == context.delivery.id
    assert attempt.attempt_number == 1
    assert attempt.started_at is not None
    assert attempt.finished_at is not None
    assert attempt.started_at <= attempt.finished_at
    assert attempt.response_status == 200
    assert attempt.error is None


# ======================================================================
# PERMANENT HTTP FAILURE
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_permanent_http_failure(
    worker_context: SimpleNamespace,
) -> None:
    """A permanent 4xx response marks the delivery as failed."""

    context = worker_context

    response = MagicMock(spec=httpx.Response)
    response.status_code = 400

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(b"{}", {}),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            return_value=response,
        ),
    ):
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "failed"
    assert context.delivery.attempt_count == 1
    assert context.delivery.last_status_code == 400
    assert context.delivery.last_error == "Webhook returned HTTP 400."
    assert context.delivery.next_attempt_at is None

    context.attempt_repository.create.assert_awaited_once()


# ======================================================================
# TEMPORARY HTTP FAILURE
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_temporary_http_failure(
    worker_context: SimpleNamespace,
) -> None:
    """A 5xx response schedules another delivery attempt."""

    context = worker_context

    response = MagicMock(spec=httpx.Response)
    response.status_code = 503

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(b"{}", {}),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            return_value=response,
        ),
    ):
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "retrying"
    assert context.delivery.attempt_count == 1
    assert context.delivery.last_status_code == 503
    assert context.delivery.last_error == "Webhook returned HTTP 503."
    assert context.delivery.next_attempt_at is not None
    assert context.delivery.next_attempt_at > datetime.now(UTC)

    context.attempt_repository.create.assert_awaited_once()


@pytest.mark.parametrize("status_code", [408, 429])
@pytest.mark.asyncio
async def test_send_webhook_retryable_http_status(
    worker_context: SimpleNamespace,
    status_code: int,
) -> None:
    """HTTP 408 and 429 responses schedule another attempt."""

    context = worker_context

    response = MagicMock(spec=httpx.Response)
    response.status_code = status_code

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(b"{}", {}),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            return_value=response,
        ),
    ):
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "retrying"
    assert context.delivery.attempt_count == 1
    assert context.delivery.last_status_code == status_code
    assert context.delivery.next_attempt_at is not None

    context.attempt_repository.create.assert_awaited_once()


# ======================================================================
# REQUEST TIMEOUT
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_timeout_schedules_retry(
    worker_context: SimpleNamespace,
) -> None:
    """A request timeout schedules another attempt."""

    context = worker_context

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(b"{}", {}),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            side_effect=httpx.TimeoutException("Request timed out"),
        ),
    ):
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "retrying"
    assert context.delivery.attempt_count == 1
    assert context.delivery.last_error == "Request timed out"
    assert context.delivery.next_attempt_at is not None

    context.attempt_repository.create.assert_awaited_once()


# ======================================================================
# NETWORK FAILURE
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_network_error_schedules_retry(
    worker_context: SimpleNamespace,
) -> None:
    """A network error schedules another attempt."""

    context = worker_context

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(b"{}", {}),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            side_effect=httpx.ConnectError("Connection failed"),
        ),
    ):
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "retrying"
    assert context.delivery.attempt_count == 1
    assert context.delivery.last_error == "Connection failed"
    assert context.delivery.next_attempt_at is not None

    context.attempt_repository.create.assert_awaited_once()


# ======================================================================
# INVALID WEBHOOK URL
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_invalid_url_marks_delivery_failed(
    worker_context: SimpleNamespace,
) -> None:
    """An unsafe webhook URL causes a permanent delivery failure."""

    context = worker_context

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            side_effect=ValueError("Webhook URLs must use HTTPS."),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
        ) as send_mock,
    ):
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "failed"
    assert context.delivery.attempt_count == 1
    assert context.delivery.last_error == "Webhook URLs must use HTTPS."
    assert context.delivery.next_attempt_at is None

    send_mock.assert_not_awaited()
    context.attempt_repository.create.assert_awaited_once()


# ======================================================================
# MAXIMUM ATTEMPT LIMIT
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_fails_after_maximum_attempts(
    worker_context: SimpleNamespace,
) -> None:
    """A delivery becomes failed when the maximum attempt count is reached."""

    context = worker_context
    context.delivery.attempt_count = tasks.MAX_WEBHOOK_ATTEMPTS - 1

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(b"{}", {}),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            side_effect=httpx.ConnectError("Connection failed"),
        ),
    ):
        await run_webhook_task(context.delivery.id)

    assert context.delivery.attempt_count == tasks.MAX_WEBHOOK_ATTEMPTS
    assert context.delivery.status == "failed"
    assert context.delivery.next_attempt_at is None

    context.attempt_repository.create.assert_awaited_once()


# ======================================================================
# UNAVAILABLE ENDPOINT
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_fails_when_endpoint_is_missing(
    worker_context: SimpleNamespace,
) -> None:
    """A missing endpoint causes the delivery to fail."""

    context = worker_context
    context.endpoint_repository.get_by_id.return_value = None

    with patch.object(
        tasks,
        "_send_webhook_request",
        new_callable=AsyncMock,
    ) as send_mock:
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "failed"
    assert context.delivery.last_error == "Webhook endpoint is unavailable."

    send_mock.assert_not_awaited()
    context.attempt_repository.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_send_webhook_fails_when_endpoint_is_inactive(
    worker_context: SimpleNamespace,
) -> None:
    """An inactive endpoint causes the delivery to fail."""

    context = worker_context
    context.endpoint.is_active = False

    with patch.object(
        tasks,
        "_send_webhook_request",
        new_callable=AsyncMock,
    ) as send_mock:
        await run_webhook_task(context.delivery.id)

    assert context.delivery.status == "failed"
    assert context.delivery.last_error == "Webhook endpoint is unavailable."

    send_mock.assert_not_awaited()
    context.attempt_repository.create.assert_not_awaited()


# ======================================================================
# DELIVERY NOT FOUND
# ======================================================================


@pytest.mark.asyncio
async def test_send_webhook_returns_when_delivery_is_not_found(
    worker_context: SimpleNamespace,
) -> None:
    """The worker does nothing when the delivery cannot be claimed."""

    context = worker_context
    context.delivery_repository.get_for_update.return_value = None

    await run_webhook_task(context.delivery.id)

    context.endpoint_repository.get_by_id.assert_not_awaited()
    context.attempt_repository.create.assert_not_awaited()


# ======================================================================
# HMAC SIGNATURE
# ======================================================================


def test_generate_signature_returns_valid_hmac() -> None:
    """The generated signature matches the expected HMAC-SHA256 digest."""

    secret = "test-secret"
    timestamp = "1735550000"
    raw_body = b'{"event":"ticket.created"}'

    signature = tasks._generate_signature(
        secret=secret,
        timestamp=timestamp,
        raw_body=raw_body,
    )

    import hashlib
    import hmac

    signed_payload = timestamp.encode("utf-8") + b"." + raw_body

    expected_signature = hmac.new(
        secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()

    assert signature == expected_signature


def test_generate_signature_changes_when_body_changes() -> None:
    """Different request bodies produce different signatures."""

    signature_one = tasks._generate_signature(
        secret="test-secret",
        timestamp="1735550000",
        raw_body=b'{"event":"ticket.created"}',
    )

    signature_two = tasks._generate_signature(
        secret="test-secret",
        timestamp="1735550000",
        raw_body=b'{"event":"ticket.updated"}',
    )

    assert signature_one != signature_two


# ======================================================================
# RETRY STATUS CLASSIFICATION
# ======================================================================


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (200, False),
        (400, False),
        (401, False),
        (404, False),
        (408, True),
        (429, True),
        (500, True),
        (502, True),
        (503, True),
    ],
)
def test_is_retryable_status(
    status_code: int,
    expected: bool,
) -> None:
    """HTTP response codes are classified correctly."""

    assert tasks._is_retryable_status(status_code) is expected


@pytest.mark.asyncio
async def test_send_webhook_records_attempt_inside_transaction(
    worker_context: SimpleNamespace,
) -> None:
    """Attempt history is recorded inside the database transaction."""

    context = worker_context

    response = MagicMock(spec=httpx.Response)
    response.status_code = 200

    async def create_attempt(_: Any) -> None:
        assert context.transaction.active is True

    context.attempt_repository.create.side_effect = create_attempt

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value=context.endpoint.url,
        ),
        patch.object(
            tasks,
            "_prepare_webhook_request",
            return_value=(b"{}", {}),
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            return_value=response,
        ),
    ):
        await run_webhook_task(context.delivery.id)

    context.attempt_repository.create.assert_awaited_once()
    assert context.transaction.active is False


# ======================================================================
# WEBHOOK DELIVERY SWEEPER
# ======================================================================


@pytest.mark.asyncio
async def test_sweeper_does_nothing_when_no_deliveries_are_due(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sweeper does not enqueue jobs when no deliveries are due."""

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    session.begin.return_value = FakeTransaction()

    delivery_repository = MagicMock()
    delivery_repository.get_due_for_sweeper = AsyncMock(return_value=[])

    monkeypatch.setattr(
        tasks,
        "async_session_factory",
        lambda: session,
    )
    monkeypatch.setattr(
        tasks,
        "WebhookDeliveryRepository",
        lambda session: delivery_repository,
    )

    enqueue_mock = AsyncMock()
    monkeypatch.setattr(tasks.send_webhook, "kiq", enqueue_mock)

    await tasks.sweep_stuck_deliveries()

    delivery_repository.get_due_for_sweeper.assert_awaited_once()
    enqueue_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_sweeper_enqueues_all_due_deliveries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sweeper enqueues every delivery returned by the repository."""

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    session.begin.return_value = FakeTransaction()

    delivery_one = SimpleNamespace(id=uuid4())
    delivery_two = SimpleNamespace(id=uuid4())

    delivery_repository = MagicMock()
    delivery_repository.get_due_for_sweeper = AsyncMock(
        return_value=[delivery_one, delivery_two],
    )

    monkeypatch.setattr(
        tasks,
        "async_session_factory",
        lambda: session,
    )
    monkeypatch.setattr(
        tasks,
        "WebhookDeliveryRepository",
        lambda session: delivery_repository,
    )

    enqueue_mock = AsyncMock()
    monkeypatch.setattr(tasks.send_webhook, "kiq", enqueue_mock)

    await tasks.sweep_stuck_deliveries()

    assert enqueue_mock.await_count == 2

    enqueue_mock.assert_any_await(
        delivery_id=str(delivery_one.id),
    )
    enqueue_mock.assert_any_await(
        delivery_id=str(delivery_two.id),
    )


@pytest.mark.asyncio
async def test_sweeper_continues_when_one_enqueue_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One failed enqueue does not prevent other deliveries from being queued."""

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    session.begin.return_value = FakeTransaction()

    delivery_one = SimpleNamespace(id=uuid4())
    delivery_two = SimpleNamespace(id=uuid4())
    delivery_three = SimpleNamespace(id=uuid4())

    delivery_repository = MagicMock()
    delivery_repository.get_due_for_sweeper = AsyncMock(
        return_value=[
            delivery_one,
            delivery_two,
            delivery_three,
        ],
    )

    monkeypatch.setattr(
        tasks,
        "async_session_factory",
        lambda: session,
    )
    monkeypatch.setattr(
        tasks,
        "WebhookDeliveryRepository",
        lambda session: delivery_repository,
    )

    enqueue_mock = AsyncMock(
        side_effect=[
            None,
            RuntimeError("Redis is unavailable."),
            None,
        ],
    )
    monkeypatch.setattr(tasks.send_webhook, "kiq", enqueue_mock)

    await tasks.sweep_stuck_deliveries()

    # All three deliveries should have been attempted.
    assert enqueue_mock.await_count == 3


@pytest.mark.parametrize(
    ("first_response_at", "first_response_due_at", "resolution_due_at", "expected"),
    [
        # Both deadlines are overdue.
        (
            None,
            datetime(2026, 12, 30, tzinfo=UTC),
            datetime(2026, 12, 30, tzinfo=UTC),
            ["first_response", "resolution"],
        ),
        # Only first response is overdue.
        (
            None,
            datetime(2026, 12, 30, tzinfo=UTC),
            datetime(2027, 1, 2, tzinfo=UTC),
            ["first_response"],
        ),
        # Only resolution is overdue.
        (
            None,
            datetime(2027, 1, 2, tzinfo=UTC),
            datetime(2026, 12, 30, tzinfo=UTC),
            ["resolution"],
        ),
        # First response was already recorded.
        (
            datetime(2026, 12, 30, tzinfo=UTC),
            datetime(2026, 12, 30, tzinfo=UTC),
            datetime(2027, 1, 2, tzinfo=UTC),
            [],
        ),
        # Neither deadline is overdue.
        (None, datetime(2027, 1, 2, tzinfo=UTC), datetime(2027, 1, 2, tzinfo=UTC), []),
    ],
)
def test_get_sla_breach_types(
    first_response_at: datetime | None,
    first_response_due_at: datetime,
    resolution_due_at: datetime,
    expected: list[str],
) -> None:
    """Identify overdue SLA types independently."""

    ticket = MagicMock()
    ticket.first_response_at = first_response_at
    ticket.first_response_due_at = first_response_due_at
    ticket.resolution_due_at = resolution_due_at

    current_time = datetime(2026, 12, 31, tzinfo=UTC)

    result = tasks._get_sla_breach_types(ticket, current_time)

    assert result == expected


# =========================================================================
# SLA Breach test
# =========================================================================


@pytest.fixture
def sla_worker_context(
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    """Create an SLA breach worker with mocked database dependencies."""

    organization_id = uuid4()
    ticket_id = uuid4()
    event_id = uuid4()

    current_time = datetime.now(UTC)

    ticket = SimpleNamespace(
        id=ticket_id,
        organization_id=organization_id,
        first_response_at=None,
        first_response_due_at=current_time - timedelta(minutes=10),
        resolution_due_at=None,
    )

    ticket_event = SimpleNamespace(
        id=event_id,
        created_at=current_time,
    )

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)

    transaction = FakeTransaction()
    session.begin.return_value = transaction

    ticket_repository = MagicMock()
    ticket_repository.get_overdue_for_sla_check = AsyncMock(
        return_value=[ticket],
    )

    sla_breach_repository = MagicMock()
    sla_breach_repository.create_if_not_exists = AsyncMock(
        side_effect=lambda breach: breach,
    )

    ticket_event_repository = MagicMock()
    ticket_event_repository.create = AsyncMock(
        return_value=ticket_event,
    )

    webhook_endpoint_repository = MagicMock()
    webhook_endpoint_repository.get_active_by_event = AsyncMock(
        return_value=[],
    )

    webhook_delivery_repository = MagicMock()
    webhook_delivery_repository.create = AsyncMock()

    dispatcher = MagicMock()
    dispatcher.enqueue_webhook_delivery = AsyncMock()

    monkeypatch.setattr(
        tasks,
        "async_session_factory",
        lambda: session,
    )
    monkeypatch.setattr(
        tasks,
        "TicketRepository",
        lambda session: ticket_repository,
    )
    monkeypatch.setattr(
        tasks,
        "SLABreachRepository",
        lambda session: sla_breach_repository,
    )
    monkeypatch.setattr(
        tasks,
        "TicketEventRepository",
        lambda session: ticket_event_repository,
    )
    monkeypatch.setattr(
        tasks,
        "WebhookEndpointRepository",
        lambda session: webhook_endpoint_repository,
    )
    monkeypatch.setattr(
        tasks,
        "WebhookDeliveryRepository",
        lambda session: webhook_delivery_repository,
    )
    monkeypatch.setattr(
        tasks,
        "TaskiqJobDispatcher",
        lambda: dispatcher,
    )

    return SimpleNamespace(
        ticket=ticket,
        ticket_event=ticket_event,
        session=session,
        transaction=transaction,
        ticket_repository=ticket_repository,
        sla_breach_repository=sla_breach_repository,
        ticket_event_repository=ticket_event_repository,
        webhook_endpoint_repository=webhook_endpoint_repository,
        webhook_delivery_repository=webhook_delivery_repository,
        dispatcher=dispatcher,
    )


@pytest.mark.asyncio
async def test_sla_breach_is_recorded_without_webhook_endpoint(
    sla_worker_context: SimpleNamespace,
) -> None:
    """An SLA breach is recorded even when no webhook endpoint exists."""

    context = sla_worker_context

    await tasks.check_sla_breaches()

    # The overdue ticket should be retrieved.
    context.ticket_repository.get_overdue_for_sla_check.assert_awaited_once()

    # The SLA breach should be recorded.
    context.sla_breach_repository.create_if_not_exists.assert_awaited_once()

    # The ticket event should still be created.
    context.ticket_event_repository.create.assert_awaited_once()

    # The worker should check for subscribed webhook endpoints.
    context.webhook_endpoint_repository.get_active_by_event.assert_awaited_once_with(
        organization_id=context.ticket.organization_id,
        event_type="ticket.sla_breached",
    )

    # No endpoint means no webhook delivery.
    context.webhook_delivery_repository.create.assert_not_awaited()

    # Consequently, no webhook job should be dispatched.
    context.dispatcher.enqueue_webhook_delivery.assert_not_awaited()


@pytest.mark.asyncio
async def test_sla_worker_skips_existing_breach(
    sla_worker_context: SimpleNamespace,
) -> None:
    """An existing SLA breach does not create duplicate events or deliveries."""

    context = sla_worker_context

    context.sla_breach_repository.create_if_not_exists.side_effect = None
    context.sla_breach_repository.create_if_not_exists.return_value = None

    await tasks.check_sla_breaches()

    context.sla_breach_repository.create_if_not_exists.assert_awaited_once()

    # Existing breach means no new event should be created.
    context.ticket_event_repository.create.assert_not_awaited()

    # No event means no webhook lookup or delivery.
    context.webhook_endpoint_repository.get_active_by_event.assert_not_awaited()
    context.webhook_delivery_repository.create.assert_not_awaited()

    # No delivery means no job should be dispatched.
    context.dispatcher.enqueue_webhook_delivery.assert_not_awaited()


@pytest.mark.asyncio
async def test_sla_worker_dispatches_webhook_after_commit(
    sla_worker_context: SimpleNamespace,
) -> None:
    """Webhook delivery jobs are dispatched after the transaction commits."""

    context = sla_worker_context

    endpoint = SimpleNamespace(
        id=uuid4(),
        organization_id=context.ticket.organization_id,
    )

    delivery = SimpleNamespace(id=uuid4())

    context.webhook_endpoint_repository.get_active_by_event.return_value = [
        endpoint,
    ]

    async def create_delivery(webhook_delivery: Any) -> SimpleNamespace:
        return delivery

    context.webhook_delivery_repository.create.side_effect = create_delivery

    async def enqueue_delivery(delivery_id: Any) -> None:
        assert context.transaction.active is False

    context.dispatcher.enqueue_webhook_delivery.side_effect = enqueue_delivery

    await tasks.check_sla_breaches()

    context.webhook_delivery_repository.create.assert_awaited_once()

    context.dispatcher.enqueue_webhook_delivery.assert_awaited_once_with(
        delivery.id,
    )

    assert context.transaction.active is False


@pytest.mark.asyncio
async def test_sla_worker_dispatches_to_all_webhook_endpoints(
    sla_worker_context: SimpleNamespace,
) -> None:
    """A breach creates and dispatches deliveries for all active endpoints."""

    context = sla_worker_context

    endpoint_one = SimpleNamespace(
        id=uuid4(),
        organization_id=context.ticket.organization_id,
    )
    endpoint_two = SimpleNamespace(
        id=uuid4(),
        organization_id=context.ticket.organization_id,
    )

    delivery_one = SimpleNamespace(id=uuid4())
    delivery_two = SimpleNamespace(id=uuid4())

    context.webhook_endpoint_repository.get_active_by_event.return_value = [
        endpoint_one,
        endpoint_two,
    ]

    context.webhook_delivery_repository.create.side_effect = [
        delivery_one,
        delivery_two,
    ]

    await tasks.check_sla_breaches()

    # Both webhook deliveries should be created.
    assert context.webhook_delivery_repository.create.await_count == 2

    # Both delivery jobs should be dispatched.
    assert context.dispatcher.enqueue_webhook_delivery.await_count == 2

    context.dispatcher.enqueue_webhook_delivery.assert_any_await(
        delivery_one.id,
    )
    context.dispatcher.enqueue_webhook_delivery.assert_any_await(
        delivery_two.id,
    )


@pytest.mark.asyncio
async def test_sla_worker_continues_when_webhook_enqueue_fails(
    sla_worker_context: SimpleNamespace,
) -> None:
    """One enqueue failure does not prevent other deliveries from being dispatched."""

    context = sla_worker_context

    endpoint_one = SimpleNamespace(
        id=uuid4(),
        organization_id=context.ticket.organization_id,
    )
    endpoint_two = SimpleNamespace(
        id=uuid4(),
        organization_id=context.ticket.organization_id,
    )

    delivery_one = SimpleNamespace(id=uuid4())
    delivery_two = SimpleNamespace(id=uuid4())

    context.webhook_endpoint_repository.get_active_by_event.return_value = [
        endpoint_one,
        endpoint_two,
    ]

    context.webhook_delivery_repository.create.side_effect = [
        delivery_one,
        delivery_two,
    ]

    context.dispatcher.enqueue_webhook_delivery.side_effect = [
        None,
        RuntimeError("Redis is unavailable."),
    ]

    await tasks.check_sla_breaches()

    # Both delivery records must be created.
    assert context.webhook_delivery_repository.create.await_count == 2

    # Both enqueue attempts must happen despite the second failure.
    assert context.dispatcher.enqueue_webhook_delivery.await_count == 2

    context.dispatcher.enqueue_webhook_delivery.assert_any_await(
        delivery_one.id,
    )
    context.dispatcher.enqueue_webhook_delivery.assert_any_await(
        delivery_two.id,
    )

    # The database transaction must already be committed.
    assert context.transaction.active is False


@pytest.mark.asyncio
async def test_sla_worker_records_both_breach_types(
    sla_worker_context: SimpleNamespace,
) -> None:
    """Both overdue SLA deadlines create separate breach records and events."""

    context = sla_worker_context

    context.ticket.resolution_due_at = datetime.now(UTC) - timedelta(minutes=20)

    await tasks.check_sla_breaches()

    # Both SLA breach records should be created.
    assert context.sla_breach_repository.create_if_not_exists.await_count == 2

    breach_calls = context.sla_breach_repository.create_if_not_exists.await_args_list

    breach_types = {call.args[0].breach_type for call in breach_calls}

    assert breach_types == {"first_response", "resolution"}

    # Each new breach creates its own ticket event.
    assert context.ticket_event_repository.create.await_count == 2
