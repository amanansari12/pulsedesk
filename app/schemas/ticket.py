"""
Pydantic schemas for ticket-related operations.

These schemas define the data accepted and returned
by the PulseDesk API.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.ticket import TicketPriority, TicketStatus


class TicketCreate(BaseModel):
    """Schema for creating a new support ticket."""

    title: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1)
    priority: TicketPriority = TicketPriority.NORMAL


class TicketUpdate(BaseModel):
    """Schema for updating editable ticket information."""

    title: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    description: str | None = Field(
        default=None,
        min_length=1,
    )
    priority: TicketPriority | None = None


class TicketResponse(BaseModel):
    """Schema for returning ticket information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    created_by: UUID
    assigned_to: UUID | None

    title: str
    description: str

    status: TicketStatus
    priority: TicketPriority

    sla_policy_id: UUID | None
    first_response_due_at: datetime | None
    resolution_due_at: datetime | None
    first_response_at: datetime | None

    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    deleted_at: datetime | None
