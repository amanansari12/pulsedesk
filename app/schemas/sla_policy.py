"""
Pydantic schemas for SLA policies.

These schemas validate partial SLA policy updates
and define the data returned by the API.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db.models.ticket import TicketPriority


class SLAPolicyUpdate(BaseModel):
    """Schema for partially updating an SLA policy."""

    first_response_minutes: int | None = Field(default=None, gt=0)
    resolution_minutes: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_at_least_one_field(self) -> "SLAPolicyUpdate":
        """Reject empty updates and explicitly provided null values."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")

        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")

        return self


class SLAPolicyResponse(BaseModel):
    """Schema for returning SLA policy information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    priority: TicketPriority
    first_response_minutes: int
    resolution_minutes: int
    created_at: datetime
    updated_at: datetime
