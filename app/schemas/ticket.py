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


from pydantic import model_validator


class TicketPatchRequest(BaseModel):
    """
    Request schema for partially updating a ticket.

    Supports updating ticket information or changing its status.

    Status changes are handled separately by TicketService
    to ensure that ticket lifecycle rules are enforced.
    """

    model_config = ConfigDict(extra="forbid")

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

    status: TicketStatus | None = None

    @model_validator(mode="after")
    def validate_patch_request(self) -> "TicketPatchRequest":
        """Validate supplied fields and prevent invalid updates."""

        supplied_fields = self.model_fields_set

        # Reject an empty PATCH request.
        if not supplied_fields:
            raise ValueError("At least one field must be provided.")

        # Prevent explicitly setting non-nullable fields to null.
        for field in ("title", "description", "priority", "status"):
            if field in supplied_fields and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")

        # Status transitions must be handled independently.
        if "status" in supplied_fields and len(supplied_fields) > 1:
            raise ValueError("Status cannot be updated together with other fields.")

        return self


class TicketAssignmentRequest(BaseModel):
    """
    Request schema for assigning or unassigning a ticket.

    Passing None removes the existing ticket assignment.
    """

    assigned_to: UUID | None


class TicketListResponse(BaseModel):
    """
    Response schema for paginated ticket listings.

    Contains the current page of tickets and pagination metadata.
    """

    items: list[TicketResponse]

    total: int
    page: int
    limit: int
    pages: int
