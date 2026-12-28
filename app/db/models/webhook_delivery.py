"""
Webhook delivery model for PulseDesk.

This module stores webhook delivery jobs and their current state.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WebhookDelivery(Base):
    """
    Represents one event delivery to one webhook endpoint.

    Tracks the current delivery state and retry information.
    """

    __tablename__ = "webhook_deliveries"

    __table_args__ = (
        # Ensure the endpoint belongs to the same organization.
        ForeignKeyConstraint(
            ["organization_id", "webhook_endpoint_id"],
            ["webhook_endpoints.organization_id", "webhook_endpoints.id"],
            name="fk_webhook_deliveries_endpoint_org",
        ),
        # Ensure the ticket event belongs to the same organization.
        ForeignKeyConstraint(
            ["organization_id", "ticket_event_id"],
            ["ticket_events.organization_id", "ticket_events.id"],
            name="fk_webhook_deliveries_event_org",
        ),
        # Prevent duplicate delivery of the same event to an endpoint.
        UniqueConstraint(
            "webhook_endpoint_id",
            "ticket_event_id",
            name="uq_webhook_delivery_endpoint_event",
        ),
        # Only allow the four delivery states defined in the specification.
        CheckConstraint(
            "status IN ('pending', 'retrying', 'delivered', 'failed')",
            name="ck_webhook_delivery_status",
        ),
        # Used by the scheduled sweeper to find deliveries that need processing.
        Index(
            "ix_webhook_deliveries_status_next_attempt",
            "status",
            "next_attempt_at",
        ),
    )

    # Unique identifier for this delivery.
    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    # Organization that owns this delivery.
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    # Webhook endpoint that will receive the event.
    webhook_endpoint_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    # Ticket event that triggered this delivery.
    ticket_event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    # JSON payload that will be sent to the external endpoint.
    payload: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    # Current state of the delivery.
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        server_default="pending",
    )

    # Total number of delivery attempts made so far.
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # When the next retry should happen.
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # When the most recent attempt happened.
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # When the webhook was successfully delivered.
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # HTTP status code returned by the endpoint.
    last_status_code: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # Error message from the most recent failed attempt.
    last_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # When this delivery record was created.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # When this delivery record was last updated.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
