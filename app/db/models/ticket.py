"""
Ticket model for PulseDesk.

This module defines support tickets created within organizations.
It also defines the available ticket statuses and priorities.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Computed,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TicketStatus(str, enum.Enum):
    """Defines the lifecycle statuses of a support ticket."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_FOR_CUSTOMER = "waiting_for_customer"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketPriority(str, enum.Enum):
    """Defines the urgency of a support ticket."""

    HIGH = "high"
    NORMAL = "normal"


class Ticket(Base):
    """Represents a customer support ticket."""

    __tablename__ = "tickets"

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_ticket_organization_id",
        ),
        ForeignKeyConstraint(
            ["organization_id", "assigned_to"],
            [
                "organization_members.organization_id",
                "organization_members.user_id",
            ],
            name="fk_ticket_assigned_member",
        ),
        Index(
            "ix_tickets_org_status_priority_created_at",
            "organization_id",
            "status",
            "priority",
            text("created_at DESC"),
        ),
        Index(
            "ix_tickets_org_assigned_to",
            "organization_id",
            "assigned_to",
        ),
        Index(
            "ix_tickets_search_vector",
            "search_vector",
            postgresql_using="gin",
        ),
        Index(
            "ix_tickets_resolution_due",
            "resolution_due_at",
            postgresql_where=text(
                "status NOT IN ('resolved', 'closed') AND deleted_at IS NULL"
            ),
        ),
        Index(
            "ix_tickets_first_response_due",
            "first_response_due_at",
            postgresql_where=text(
                "first_response_at IS NULL "
                "AND status NOT IN ('resolved', 'closed') "
                "AND deleted_at IS NULL"
            ),
        ),
    )

    # Unique identifier for each ticket.
    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    # Organization that owns this ticket.
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id"),
        nullable=False,
    )

    # User who originally created the ticket.
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )

    # Organization member currently assigned to the ticket.
    # NULL means the ticket has not been assigned yet.
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )

    # Short title describing the support issue.
    title: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    # Detailed description of the support issue.
    description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # Precomputed search representation of the ticket title and description.
    # PostgreSQL automatically updates this column when either field changes.
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            """
            setweight(
                to_tsvector('english'::regconfig, coalesce(title, '')),
                'A'
            )
            ||
            setweight(
                to_tsvector('english'::regconfig, coalesce(description, '')),
                'B'
            )
            """,
            persisted=True,
        ),
        nullable=False,
    )

    # Current lifecycle status of the ticket.
    status: Mapped[TicketStatus] = mapped_column(
        Enum(
            TicketStatus,
            name="ticket_status",
            native_enum=False,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        default=TicketStatus.OPEN,
    )

    # Urgency level of the ticket.
    priority: Mapped[TicketPriority] = mapped_column(
        Enum(
            TicketPriority,
            name="ticket_priority",
            native_enum=False,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        default=TicketPriority.NORMAL,
    )

    # SLA policy currently applied to this ticket.
    sla_policy_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sla_policies.id"),
        nullable=True,
    )

    # Deadline for the first response to the ticket.
    first_response_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Deadline for resolving the ticket.
    resolution_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Timestamp when the first response was actually sent.
    first_response_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Timestamp when the ticket was created.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # Timestamp when the ticket was last updated.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Timestamp when the ticket was resolved.
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Timestamp when the ticket was soft-deleted.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
