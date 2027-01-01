"""
Pydantic schemas for webhook delivery information.

These schemas define the information returned by the
webhook delivery history and retry API endpoints.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

DeliveryStatus = Literal[
    "pending",
    "retrying",
    "delivered",
    "failed",
]


class WebhookDeliveryResponse(BaseModel):
    """Schema for returning webhook delivery information."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    webhook_endpoint_id: UUID
    ticket_event_id: UUID

    status: DeliveryStatus
    attempt_count: int

    next_attempt_at: datetime | None
    last_attempt_at: datetime | None
    delivered_at: datetime | None

    last_status_code: int | None
    last_error: str | None

    created_at: datetime
    updated_at: datetime
