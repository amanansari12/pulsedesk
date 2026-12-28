"""
Database models for PulseDesk.

This module centralizes model imports so SQLAlchemy and Alembic
can discover all registered tables through the shared Base metadata.
"""

from app.db.models.organization import Organization
from app.db.models.organization_member import OrganizationMember, OrganizationRole
from app.db.models.refresh_token import RefreshToken
from app.db.models.sla_breach import SLABreach
from app.db.models.sla_policy import SLAPolicy
from app.db.models.tag import Tag
from app.db.models.ticket import Ticket, TicketPriority, TicketStatus
from app.db.models.ticket_comment import TicketComment
from app.db.models.ticket_event import TicketEvent
from app.db.models.ticket_tag import TicketTag
from app.db.models.user import User
from app.db.models.webhook_delivery import WebhookDelivery
from app.db.models.webhook_delivery_attempt import WebhookDeliveryAttempt
from app.db.models.webhook_endpoint import WebhookEndpoint

__all__ = [
    "Organization",
    "OrganizationMember",
    "OrganizationRole",
    "RefreshToken",
    "SLABreach",
    "SLAPolicy",
    "Tag",
    "Ticket",
    "TicketComment",
    "TicketEvent",
    "TicketPriority",
    "TicketStatus",
    "TicketTag",
    "User",
    "WebhookDelivery",
    "WebhookDeliveryAttempt",
    "WebhookEndpoint",
]
