"""
Tests for the Ticket Pydantic schemas.

These tests verify that ticket creation, updates, and API
responses accept valid data and reject invalid data.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.db.models.ticket import TicketPriority, TicketStatus
from app.schemas.ticket import TicketCreate, TicketResponse, TicketUpdate

# ---------------------------------------------------------
# TicketCreate tests
# ---------------------------------------------------------


def test_ticket_create_with_valid_data():
    """Verify that a ticket can be created with valid input."""

    ticket = TicketCreate(
        title="Payment issue",
        description="Payment was deducted but order was not created.",
        priority=TicketPriority.HIGH,
    )

    assert ticket.title == "Payment issue"
    assert ticket.description == "Payment was deducted but order was not created."
    assert ticket.priority == TicketPriority.HIGH


def test_ticket_create_uses_default_priority():
    """Verify that priority defaults to NORMAL when not provided."""

    ticket = TicketCreate(
        title="Login issue",
        description="Unable to log into my account.",
    )

    assert ticket.priority == TicketPriority.NORMAL


@pytest.mark.parametrize(
    "title",
    [
        "",
        "A" * 256,
    ],
)
def test_ticket_create_rejects_invalid_title(title: str):
    """Verify that empty and oversized ticket titles are rejected."""

    with pytest.raises(ValidationError):
        TicketCreate(
            title=title,
            description="A valid description.",
        )


def test_ticket_create_rejects_empty_description():
    """Verify that a ticket cannot be created without a description."""

    with pytest.raises(ValidationError):
        TicketCreate(
            title="Payment issue",
            description="",
        )


def test_ticket_create_rejects_invalid_priority():
    """Verify that priority must match one of the defined enum values."""

    with pytest.raises(ValidationError):
        TicketCreate(
            title="Payment issue",
            description="Payment was deducted.",
            priority="URGENT",
        )


# ---------------------------------------------------------
# TicketUpdate tests
# ---------------------------------------------------------


def test_ticket_update_with_partial_data():
    """Verify that individual ticket fields can be updated."""

    ticket = TicketUpdate(title="Updated payment issue")

    assert ticket.title == "Updated payment issue"
    assert ticket.description is None
    assert ticket.priority is None


def test_ticket_update_with_empty_data():
    """Verify that an empty update object is accepted."""

    ticket = TicketUpdate()

    assert ticket.title is None
    assert ticket.description is None
    assert ticket.priority is None


def test_ticket_update_rejects_empty_title():
    """Verify that an explicitly empty title is rejected."""

    with pytest.raises(ValidationError):
        TicketUpdate(title="")


def test_ticket_update_rejects_empty_description():
    """Verify that an explicitly empty description is rejected."""

    with pytest.raises(ValidationError):
        TicketUpdate(description="")


def test_ticket_update_rejects_oversized_title():
    """Verify that an oversized title is rejected during updates."""

    with pytest.raises(ValidationError):
        TicketUpdate(title="A" * 256)


def test_ticket_update_distinguishes_unset_fields():
    """
    Verify that exclude_unset=True only returns fields supplied
    by the client, even when other fields have default None values.
    """

    ticket = TicketUpdate(title="Updated title")

    update_data = ticket.model_dump(exclude_unset=True)

    assert update_data == {"title": "Updated title"}


def test_ticket_update_preserves_explicit_none():
    """
    Verify that an explicitly supplied None is different from
    a field that was not supplied.

    The service layer must decide whether explicit None is allowed
    before applying an update to the database.
    """

    ticket = TicketUpdate(description=None)

    update_data = ticket.model_dump(exclude_unset=True)

    assert update_data == {"description": None}


# ---------------------------------------------------------
# TicketResponse tests
# ---------------------------------------------------------


def test_ticket_response_from_orm_object():
    """
    Verify that TicketResponse can read attributes from an
    ORM-like object using from_attributes=True.
    """

    now = datetime.now(UTC)

    ticket_object = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        created_by=uuid4(),
        assigned_to=uuid4(),
        title="Payment issue",
        description="Payment was deducted but order was not created.",
        status=TicketStatus.OPEN,
        priority=TicketPriority.HIGH,
        sla_policy_id=uuid4(),
        first_response_due_at=now,
        resolution_due_at=now,
        first_response_at=None,
        created_at=now,
        updated_at=now,
        resolved_at=None,
        deleted_at=None,
    )

    ticket = TicketResponse.model_validate(ticket_object)

    assert ticket.id == ticket_object.id
    assert ticket.organization_id == ticket_object.organization_id
    assert ticket.created_by == ticket_object.created_by
    assert ticket.title == ticket_object.title
    assert ticket.status == TicketStatus.OPEN
    assert ticket.priority == TicketPriority.HIGH


def test_ticket_response_accepts_nullable_fields():
    """
    Verify that optional database fields can contain None.

    A new ticket may not yet have an assignee, SLA policy,
    first response, resolution timestamp, or deletion timestamp.
    """

    now = datetime.now(UTC)

    ticket_object = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        created_by=uuid4(),
        assigned_to=None,
        title="New support ticket",
        description="I need help with my account.",
        status=TicketStatus.OPEN,
        priority=TicketPriority.NORMAL,
        sla_policy_id=None,
        first_response_due_at=None,
        resolution_due_at=None,
        first_response_at=None,
        created_at=now,
        updated_at=now,
        resolved_at=None,
        deleted_at=None,
    )

    ticket = TicketResponse.model_validate(ticket_object)

    assert ticket.assigned_to is None
    assert ticket.sla_policy_id is None
    assert ticket.first_response_due_at is None
    assert ticket.resolution_due_at is None
    assert ticket.first_response_at is None
    assert ticket.resolved_at is None
    assert ticket.deleted_at is None
