"""Async unit tests for webhook background tasks."""

from datetime import UTC, datetime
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
