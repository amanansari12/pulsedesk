"""
Pydantic schemas for SLA breaches.

These schemas define the data returned when retrieving
information about SLA breaches associated with tickets.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class SLABreachResponse(BaseModel):
    """Schema for returning SLA breach information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    ticket_id: UUID
    breach_type: str
    breached_at: datetime
    created_at: datetime
