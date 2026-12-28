"""
SLA breach model for PulseDesk.

This module records when tickets fail to meet
their first-response or resolution deadlines.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SLABreach(Base):
    """
    Records when a ticket fails to meet an applicable SLA deadline.

    Each record identifies the affected ticket, the type of SLA breach,
    and the timestamp when the breach occurred.

    A unique constraint on ticket_id and breach_type prevents duplicate
    records for the same type of breach on a ticket.
    """

    __tablename__ = "sla_breaches"

    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "ticket_id"],
            ["tickets.organization_id", "tickets.id"],
            name="fk_sla_breach_ticket",
        ),
        UniqueConstraint(
            "ticket_id",
            "breach_type",
            name="uq_sla_breach_ticket_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    breach_type: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )

    breached_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
