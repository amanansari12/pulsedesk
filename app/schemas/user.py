"""
Pydantic schemas for user-related operations.

These schemas define the data accepted and returned
by the PulseDesk API.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class UserCreate(BaseModel):
    """Schema for registering a new user."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=255)


class UserUpdate(BaseModel):
    """Schema for updating user profile information."""

    email: EmailStr | None = None
    full_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )

    @field_validator("email", "full_name", mode="before")
    @classmethod
    def reject_null_values(cls, value: object) -> object:
        """Prevent explicitly setting non-nullable fields to None."""
        if value is None:
            raise ValueError("Field cannot be null.")

        return value


class UserResponse(BaseModel):
    """Schema for returning user information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: EmailStr
    full_name: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
