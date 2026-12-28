"""
Pydantic schemas for ticket tags.

These schemas define the data accepted and returned
when managing organization-specific ticket tags.
"""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TagCreate(BaseModel):
    """Schema for creating a new ticket tag."""

    name: str = Field(min_length=1)


class TagResponse(BaseModel):
    """Schema for returning ticket tag information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
