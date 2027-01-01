"""
Webhook endpoint model for PulseDesk.

This module defines webhook endpoints registered by organizations
to receive notifications about selected ticket events.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WebhookEndpoint(Base):
    """
    Represents a webhook endpoint registered by an organization.

    An organization can register multiple webhook endpoints.
    Each endpoint subscribes to specific events.
    """

    __tablename__ = "webhook_endpoints"

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_webhook_endpoint_organization_id",
        ),
    )

    # Unique identifier for each webhook endpoint.
    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    # Organization that owns this webhook endpoint.
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id"),
        nullable=False,
    )

    # URL where PulseDesk will send webhook notifications.
    url: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # Events this endpoint wants to receive.
    # Example: ["ticket.created", "ticket.resolved"]
    event_types: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        default=list,
    )

    # Encrypted webhook signing secret.
    # The original secret must never be stored as plain text.
    secret_encrypted: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # Whether this webhook endpoint is currently enabled.
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )

    # Timestamp when the endpoint was registered.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # Timestamp when the endpoint was last updated.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
