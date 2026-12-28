"""
Pydantic schemas for webhook endpoints.

These schemas validate webhook endpoint creation and updates,
and define the information returned by the API.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


class WebhookEndpointCreate(BaseModel):
    """Schema for registering a new webhook endpoint."""

    url: HttpUrl
    event_types: list[str] = Field(min_length=1)


class WebhookEndpointUpdate(BaseModel):
    """Schema for partially updating a webhook endpoint."""

    url: HttpUrl | None = None
    event_types: list[str] | None = Field(default=None, min_length=1)
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_update_fields(self) -> "WebhookEndpointUpdate":
        """Reject empty updates and explicitly provided null values."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")

        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")

        return self


class WebhookEndpointResponse(BaseModel):
    """Schema for returning webhook endpoint information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    url: HttpUrl
    event_types: list[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime


class WebhookEndpointCreatedResponse(BaseModel):
    """Response returned once after registering a webhook endpoint."""

    endpoint: WebhookEndpointResponse
    secret: str = Field(min_length=1)
