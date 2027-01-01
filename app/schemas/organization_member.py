"""
Pydantic schemas for organization membership operations.

These schemas define the data accepted and returned
by organization membership API endpoints.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr

from app.db.models import OrganizationRole


class OrganizationMemberAdd(BaseModel):
    """Schema for adding an existing user to an organization."""

    email: EmailStr
    role: OrganizationRole


class OrganizationMemberRoleUpdate(BaseModel):
    """Schema for updating an organization member's role."""

    role: OrganizationRole


class OrganizationMemberResponse(BaseModel):
    """Schema for returning organization membership information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    user_id: UUID
    role: OrganizationRole
    created_at: datetime
