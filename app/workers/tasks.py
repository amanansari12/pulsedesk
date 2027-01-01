"""
Background tasks for PulseDesk.

This module contains Taskiq tasks responsible for processing
webhook deliveries and other scheduled background operations.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import random
import socket
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from app.db.models import (
    Ticket,
    WebhookDelivery,
    WebhookDeliveryAttempt,
    WebhookEndpoint,
)
from app.db.models.sla_breach import SLABreach

# from app.db.models.ticket import Ticket
from app.db.models.ticket_event import TicketEvent
from app.db.session import async_session_factory
from app.repositories.sla_breach import SLABreachRepository
from app.repositories.ticket import TicketRepository
from app.repositories.ticket_event import TicketEventRepository
from app.repositories.webhook_delivery import WebhookDeliveryRepository
from app.repositories.webhook_delivery_attempt import WebhookDeliveryAttemptRepository
from app.repositories.webhook_endpoint import WebhookEndpointRepository
from app.services.webhook import WebhookService
from app.workers.broker import broker
from app.workers.dispatcher import TaskiqJobDispatcher

# One initial attempt plus five retries.
MAX_WEBHOOK_ATTEMPTS = 6

# Maximum time allowed for an HTTP webhook request.
WEBHOOK_REQUEST_TIMEOUT = 10.0

# Maximum delay between attempts, before applying jitter.
MAX_RETRY_DELAY_SECONDS = 3600

logger = logging.getLogger(__name__)


def _generate_signature(
    secret: str,
    timestamp: str,
    raw_body: bytes,
) -> str:
    """
    Generate the HMAC-SHA256 signature for a webhook request.

    The timestamp and exact serialized request body are signed
    together so the receiver can verify the request's integrity.

    Args:
        secret: Decrypted webhook signing secret.
        timestamp: Unix timestamp represented as a string.
        raw_body: Exact bytes that will be sent in the HTTP request.

    Returns:
        Hexadecimal HMAC-SHA256 digest.
    """

    signed_payload = timestamp.encode("utf-8") + b"." + raw_body

    return hmac.new(
        secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()


def _calculate_retry_delay(attempt_number: int) -> timedelta:
    """
    Calculate an exponential retry delay with jitter.

    The delay doubles after each failed attempt, up to the
    configured maximum. Random jitter prevents many deliveries
    from retrying at exactly the same time.

    Args:
        attempt_number: The attempt that just failed.

    Returns:
        Time interval to wait before the next attempt.
    """

    base_delay = min(
        2 ** (attempt_number - 1),
        MAX_RETRY_DELAY_SECONDS,
    )

    # Apply jitter between 50% and 100% of the calculated delay.
    jittered_delay = random.uniform(base_delay * 0.5, base_delay)

    return timedelta(seconds=jittered_delay)


async def _resolve_public_ip(hostname: str) -> str:
    """
    Resolve a hostname and validate its resolved IP addresses.

    Every returned address is checked. If any address is not
    globally routable, the hostname is rejected.

    The validated address is not pinned to the HTTPX connection.
    HTTPX performs its own DNS resolution when sending the request.

    Args:
        hostname: Hostname extracted from the webhook URL.

    Returns:
        One validated public IP address as a string.

    Raises:
        ValueError: If DNS resolution fails or any address is unsafe.
    """

    try:
        # DNS resolution is blocking, so execute it in a worker thread
        # to avoid blocking the asyncio event loop.
        addresses = await asyncio.to_thread(
            socket.getaddrinfo,
            hostname,
            443,
            socket.AF_UNSPEC,
            socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise ValueError("Webhook hostname could not be resolved.") from exc

    if not addresses:
        raise ValueError("Webhook hostname did not resolve to an IP address.")

    # Collect unique validated IP addresses.
    validated_ips: list[str] = []

    for address_info in addresses:
        ip_address = ipaddress.ip_address(address_info[4][0])

        # Reject the entire hostname if any DNS result is unsafe.
        if not ip_address.is_global:
            raise ValueError("Webhook hostname resolves to a non-public IP address.")

        ip_string = str(ip_address)

        if ip_string not in validated_ips:
            validated_ips.append(ip_string)

    # Return one of the validated addresses.
    return validated_ips[0]


async def _validate_webhook_url(url: str) -> str:
    """
        Validate a webhook URL before sending an HTTP request.

    Only HTTPS URLs using the default port are allowed.
    The hostname must resolve exclusively to public IP addresses.

    Note:
        HTTPX independently resolves the hostname when connecting,
        so this validation does not completely prevent DNS rebinding.

    Args:
        url: Webhook endpoint URL.

    Returns:
        The validated URL.

    Raises:
        ValueError: If the URL is invalid or resolves to an unsafe IP.
    """

    parsed_url = urlsplit(url)

    # Only allow HTTPS connections.
    if parsed_url.scheme != "https":
        raise ValueError("Webhook URLs must use HTTPS.")

    # Reject URLs containing usernames or passwords.
    if parsed_url.username or parsed_url.password:
        raise ValueError("Webhook URLs cannot contain credentials.")

    # Only allow the default HTTPS port.
    if parsed_url.port not in (None, 443):
        raise ValueError("Webhook URLs must use port 443.")

    hostname = parsed_url.hostname

    if not hostname:
        raise ValueError("Webhook URL must contain a hostname.")

    # Verify that the hostname resolves to public IP addresses.
    await _resolve_public_ip(hostname)

    return url


def _prepare_webhook_request(
    delivery_id: UUID,
    payload: dict[str, Any],
    endpoint: WebhookEndpoint,
) -> tuple[bytes, dict[str, str]]:
    """
    Prepare the webhook request body and authentication headers.

    The payload is converted into JSON bytes, and an HMAC
    signature is generated using the endpoint's decrypted secret.

    Args:
        delivery_id: UUID of the webhook delivery.
        payload: Event data to send to the customer.
        endpoint: Webhook endpoint configuration.

    Returns:
        A tuple containing the serialized request body and headers.
    """

    # Convert the payload into JSON bytes.
    raw_body = json.dumps(
        payload,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")

    # Retrieve the original signing secret.
    secret = WebhookService._decrypt_secret(endpoint.secret_encrypted)

    # Generate a timestamp for replay protection.
    timestamp = str(int(datetime.now(UTC).timestamp()))

    # Sign the timestamp and exact request body.
    signature = _generate_signature(
        secret,
        timestamp,
        raw_body,
    )

    # Prepare the HTTP headers.
    headers = {
        "Content-Type": "application/json",
        "X-PulseDesk-Delivery-Id": str(delivery_id),
        "X-PulseDesk-Timestamp": timestamp,
        "X-PulseDesk-Signature": f"sha256={signature}",
    }

    return raw_body, headers


async def _send_webhook_request(
    url: str,
    raw_body: bytes,
    headers: dict[str, str],
) -> httpx.Response:
    """
    Send a webhook request to the configured endpoint.

    Args:
        url: Validated webhook endpoint URL.
        raw_body: Serialized JSON request body.
        headers: HTTP headers containing the HMAC signature.

    Returns:
        HTTP response received from the webhook endpoint.

    Raises:
        httpx.TimeoutException: If the request times out.
        httpx.RequestError: If the HTTP request fails.
    """

    async with httpx.AsyncClient(
        timeout=WEBHOOK_REQUEST_TIMEOUT,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        response = await client.post(
            url,
            content=raw_body,
            headers=headers,
        )

        return response


async def _record_delivery_attempt(
    attempt_repository: WebhookDeliveryAttemptRepository,
    delivery: WebhookDelivery,
    started_at: datetime,
    response_status: int | None,
    error: str | None,
) -> None:
    """
    Save the result of one webhook delivery attempt.

    Updates both the attempt history and the main delivery record.
    """

    finished_at = datetime.now(UTC)
    attempt_number = delivery.attempt_count + 1

    # Create a record for this individual attempt.
    attempt = WebhookDeliveryAttempt(
        delivery_id=delivery.id,
        attempt_number=attempt_number,
        started_at=started_at,
        finished_at=finished_at,
        response_status=response_status,
        error=error,
    )

    await attempt_repository.create(attempt)

    # Update the main delivery record.
    delivery.attempt_count = attempt_number
    delivery.last_attempt_at = started_at
    delivery.last_status_code = response_status
    delivery.last_error = error


def _is_retryable_status(status_code: int) -> bool:
    """
    Check whether an HTTP response represents a temporary failure.

    408 (Request Timeout), 429 (Too Many Requests), and
    all 5xx server errors are considered retryable.

    Other 4xx responses are treated as permanent failures.
    """

    return status_code in (408, 429) or status_code >= 500


@broker.task  # Registers the function as a Taskiq task, then then returns methods such as kiq
async def send_webhook(delivery_id: str) -> None:
    """
    Process one webhook delivery.

    Retrieves and locks the delivery from PostgreSQL, validates the
    endpoint, sends the HTTP request, records the attempt and updates
    the delivery status.

    Temporary failures are scheduled for retry using PostgreSQL's
    next_attempt_at field. A separate sweeper will redispatch
    deliveries when their retry time is due.
    """

    async with async_session_factory() as session, session.begin():
        # Create repositories using the current database session.

        # Finds and updates deliveries
        delivery_repository = WebhookDeliveryRepository(session)
        # Finds webhook endpoints
        endpoint_repository = WebhookEndpointRepository(session)
        # Saves attempt history
        attempt_repository = WebhookDeliveryAttemptRepository(session)

        # Retrieve and lock the delivery.
        delivery = await delivery_repository.get_for_update(UUID(delivery_id))

        # No delivery means it is already being processed or finished.
        if delivery is None:
            return

        # Retrieve the endpoint associated with this delivery.
        endpoint = await endpoint_repository.get_by_id(
            endpoint_id=delivery.webhook_endpoint_id,
            organization_id=delivery.organization_id,
        )

        if endpoint is None or not endpoint.is_active:
            delivery.status = "failed"
            delivery.last_error = "Webhook endpoint is unavailable."
            return

        response_status = None
        error = None

        started_at = datetime.now(UTC)

        try:
            # Validate the URL before making the request.
            validated_url = await _validate_webhook_url(endpoint.url)

            # Prepare the request body and authentication headers.
            raw_body, headers = _prepare_webhook_request(
                delivery_id=delivery.id,
                payload=delivery.payload,
                endpoint=endpoint,
            )

            # Send the webhook.
            response = await _send_webhook_request(
                url=validated_url,
                raw_body=raw_body,
                headers=headers,
            )

            response_status = response.status_code

            if 200 <= response_status < 300:
                delivery.status = "delivered"
                delivery.delivered_at = datetime.now(UTC)
                delivery.next_attempt_at = None

            elif _is_retryable_status(response_status):
                error = f"Webhook returned HTTP {response_status}."

            else:
                error = f"Webhook returned HTTP {response_status}."
                delivery.status = "failed"

        except (httpx.TimeoutException, httpx.RequestError) as exc:
            error = str(exc)

        except ValueError as exc:
            # Invalid or unsafe webhook URLs are permanent failures.
            error = str(exc)
            delivery.status = "failed"

        # Record this attempt in PostgreSQL.
        await _record_delivery_attempt(
            attempt_repository=attempt_repository,
            delivery=delivery,
            started_at=started_at,
            response_status=response_status,
            error=error,
        )

        # Handle temporary failures.
        if error is not None and delivery.status != "failed":
            if delivery.attempt_count >= MAX_WEBHOOK_ATTEMPTS:
                delivery.status = "failed"
            else:
                delivery.status = "retrying"
                delivery.next_attempt_at = datetime.now(UTC) + _calculate_retry_delay(
                    delivery.attempt_count
                )


@broker.task(
    schedule=[
        {
            "cron": "*/2 * * * *",
            "schedule_id": "sweep-stuck-webhook-deliveries",
        }
    ],
)
async def sweep_stuck_deliveries() -> None:
    """
    Re-enqueue webhook deliveries that are due but have not progressed.

    The sweeper checks PostgreSQL for pending or retrying deliveries
    that are at least two minutes overdue.

    It then enqueues each delivery using the existing send_webhook task.
    """

    # Consider deliveries that are at least two minutes overdue.
    cutoff = datetime.now(UTC) - timedelta(minutes=2)

    # Read eligible deliveries from PostgreSQL.
    async with async_session_factory() as session, session.begin():
        delivery_repository = WebhookDeliveryRepository(session)

        deliveries = await delivery_repository.get_due_for_sweeper(
            cutoff=cutoff,
            limit=100,
        )

        # Extract IDs while the database session is still available.
        # We only need IDs to enqueue the jobs.
        delivery_ids = [str(delivery.id) for delivery in deliveries]

    # The database session and transaction are now closed.
    # Enqueue each delivery separately through the existing worker task.
    for delivery_id in delivery_ids:
        try:
            await send_webhook.kiq(delivery_id=delivery_id)

        except Exception:
            # One enqueue failure should not stop the remaining deliveries.
            logger.exception(
                "Failed to enqueue webhook delivery.",
                extra={"delivery_id": delivery_id},
            )


# =========================================================================
# SCHEDULER FOR - SLA Breaches
# =========================================================================


def _get_sla_breach_types(
    ticket: Ticket,
    current_time: datetime,
) -> list[str]:
    """Identify all SLA deadlines that a ticket has exceeded."""

    breach_types: list[str] = []

    # First-response SLA is breached only if no response was recorded.
    if (
        ticket.first_response_at is None
        and ticket.first_response_due_at is not None
        and ticket.first_response_due_at < current_time
    ):
        breach_types.append("first_response")

    # Resolution SLA is checked independently of first response.
    if ticket.resolution_due_at is not None and ticket.resolution_due_at < current_time:
        breach_types.append("resolution")

    return breach_types


@broker.task(
    schedule=[
        {
            "cron": "*/5 * * * *",
            "schedule_id": "check-sla-breaches-every-five-minutes",
        }
    ],
)
async def check_sla_breaches() -> None:
    """Find overdue tickets and record each SLA breach once."""

    current_time = datetime.now(UTC)

    delivery_jobs: list[tuple[UUID, UUID]] = []

    async with async_session_factory() as session, session.begin():
        # Initialize repositories using the current database session.
        ticket_repository = TicketRepository(session)
        sla_breach_repository = SLABreachRepository(session)
        ticket_event_repository = TicketEventRepository(session)
        webhook_endpoint_repository = WebhookEndpointRepository(session)
        webhook_delivery_repository = WebhookDeliveryRepository(session)

        # Find tickets with at least one overdue SLA deadline.
        overdue_tickets = await ticket_repository.get_overdue_for_sla_check(
            current_time=current_time,
        )

        for ticket in overdue_tickets:
            # A ticket can have both first-response and resolution breaches.
            breach_types = _get_sla_breach_types(
                ticket=ticket,
                current_time=current_time,
            )

            for breach_type in breach_types:
                # Attempt to insert the breach atomically.
                breach = SLABreach(
                    organization_id=ticket.organization_id,
                    ticket_id=ticket.id,
                    breach_type=breach_type,
                    breached_at=current_time,
                )

                created_breach = await sla_breach_repository.create_if_not_exists(
                    breach
                )

                # Another execution may have already recorded this breach.
                if created_breach is None:
                    continue

                # Record a system-generated ticket event.
                event_type = "ticket.sla_breached"

                event_data: dict[str, object] = {
                    "breach_type": breach_type,
                    "breached_at": current_time.isoformat(),
                }

                ticket_event = TicketEvent(
                    organization_id=ticket.organization_id,
                    ticket_id=ticket.id,
                    actor_id=None,
                    event_type=event_type,
                    event_metadata=event_data,
                )

                ticket_event = await ticket_event_repository.create(ticket_event)

                # Find active webhook endpoints subscribed to this event.
                endpoints = await webhook_endpoint_repository.get_active_by_event(
                    organization_id=ticket.organization_id,
                    event_type=event_type,
                )

                # Create one delivery for every matching endpoint.
                payload: dict[str, object] = {
                    "id": str(ticket_event.id),
                    "event": event_type,
                    "timestamp": ticket_event.created_at.isoformat(),
                    "organization_id": str(ticket.organization_id),
                    "ticket_id": str(ticket.id),
                    "data": event_data,
                }

                for endpoint in endpoints:
                    delivery = WebhookDelivery(
                        organization_id=ticket.organization_id,
                        webhook_endpoint_id=endpoint.id,
                        ticket_event_id=ticket_event.id,
                        payload=payload,
                        status="pending",
                    )

                    delivery = await webhook_delivery_repository.create(delivery)

                    # Save IDs for dispatch after the transaction commits.
                    delivery_jobs.append((delivery.id, ticket.id))

    # The transaction has committed. Dispatch webhook jobs now.
    dispatcher = TaskiqJobDispatcher()

    for delivery_id, ticket_id in delivery_jobs:
        try:
            await dispatcher.enqueue_webhook_delivery(delivery_id)

        except Exception:
            logger.exception(
                "Failed to enqueue SLA breach webhook delivery %s for ticket %s. "
                "The delivery will be recovered by the webhook sweeper.",
                delivery_id,
                ticket_id,
            )
