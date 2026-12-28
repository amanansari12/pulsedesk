"""
Pydantic schemas for ticket events.

These schemas define the data returned when retrieving
the activity history of a support ticket.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class TicketEventResponse(BaseModel):
    """Schema for returning ticket event information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    ticket_id: UUID
    actor_id: UUID | None
    event_type: str
    event_metadata: dict[str, Any]
    created_at: datetime
