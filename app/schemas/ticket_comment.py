"""
Pydantic schemas for ticket comments.

These schemas define the data accepted and returned
when users interact with ticket comments.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TicketCommentCreate(BaseModel):
    """Schema for creating a new ticket comment."""

    body: str = Field(min_length=1)


class TicketCommentResponse(BaseModel):
    """Schema for returning ticket comment information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    ticket_id: UUID
    author_id: UUID

    body: str

    created_at: datetime
    updated_at: datetime
