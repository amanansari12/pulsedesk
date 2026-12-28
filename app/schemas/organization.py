"""
Pydantic schemas for organization-related operations.

These schemas define the data accepted and returned
by the PulseDesk API.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class OrganizationCreate(BaseModel):
    """Schema for creating a new organization."""

    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=1, max_length=255)


class OrganizationUpdate(BaseModel):
    """Schema for updating organization information."""

    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )


class OrganizationResponse(BaseModel):
    """Schema for returning organization information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    created_at: datetime
    updated_at: datetime
