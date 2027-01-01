"""
Tests for the Ticket Pydantic schemas.

These tests verify that ticket creation, updates, partial
updates, assignments, paginated responses, and ticket
responses accept valid data and reject invalid data.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.db.models.ticket import TicketPriority, TicketStatus
from app.schemas.ticket import (
    TicketAssignmentRequest,
    TicketCreate,
    TicketListResponse,
    TicketPatchRequest,
    TicketResponse,
    TicketUpdate,
)

# ---------------------------------------------------------
# Shared test helpers
# ---------------------------------------------------------


def create_ticket_response_object() -> SimpleNamespace:
    """Create an ORM-like object for TicketResponse tests."""

    now = datetime.now(UTC)

    return SimpleNamespace(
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


# ---------------------------------------------------------
# TicketCreate tests
# ---------------------------------------------------------


def test_ticket_create_with_valid_data() -> None:
    """Verify that a ticket can be created with valid input."""

    ticket = TicketCreate(
        title="Payment issue",
        description="Payment was deducted but order was not created.",
        priority=TicketPriority.HIGH,
    )

    assert ticket.title == "Payment issue"
    assert ticket.description == "Payment was deducted but order was not created."
    assert ticket.priority == TicketPriority.HIGH


def test_ticket_create_uses_default_priority() -> None:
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
def test_ticket_create_rejects_invalid_title(title: str) -> None:
    """Verify that empty and oversized ticket titles are rejected."""

    with pytest.raises(ValidationError):
        TicketCreate(
            title=title,
            description="A valid description.",
        )


def test_ticket_create_rejects_empty_description() -> None:
    """Verify that a ticket cannot be created without a description."""

    with pytest.raises(ValidationError):
        TicketCreate(
            title="Payment issue",
            description="",
        )


def test_ticket_create_rejects_invalid_priority() -> None:
    """Verify that priority must match a defined enum value."""

    with pytest.raises(ValidationError):
        TicketCreate.model_validate(
            {
                "title": "Payment issue",
                "description": "Payment was deducted.",
                "priority": "URGENT",
            }
        )


# ---------------------------------------------------------
# TicketUpdate tests
# ---------------------------------------------------------


def test_ticket_update_with_partial_data() -> None:
    """Verify that individual ticket fields can be updated."""

    ticket = TicketUpdate(title="Updated payment issue")

    assert ticket.title == "Updated payment issue"
    assert ticket.description is None
    assert ticket.priority is None


def test_ticket_update_with_empty_data() -> None:
    """Verify that an empty service update object is accepted."""

    ticket = TicketUpdate()

    assert ticket.title is None
    assert ticket.description is None
    assert ticket.priority is None


def test_ticket_update_rejects_empty_title() -> None:
    """Verify that an explicitly empty title is rejected."""

    with pytest.raises(ValidationError):
        TicketUpdate(title="")


def test_ticket_update_rejects_empty_description() -> None:
    """Verify that an explicitly empty description is rejected."""

    with pytest.raises(ValidationError):
        TicketUpdate(description="")


def test_ticket_update_rejects_oversized_title() -> None:
    """Verify that an oversized title is rejected during updates."""

    with pytest.raises(ValidationError):
        TicketUpdate(title="A" * 256)


def test_ticket_update_distinguishes_unset_fields() -> None:
    """
    Verify that exclude_unset=True only returns fields supplied
    by the client.
    """

    ticket = TicketUpdate(title="Updated title")

    update_data = ticket.model_dump(exclude_unset=True)

    assert update_data == {"title": "Updated title"}


def test_ticket_update_preserves_explicit_none() -> None:
    """
    Verify that an explicitly supplied None is different from
    a field that was not supplied.
    """

    ticket = TicketUpdate(description=None)

    update_data = ticket.model_dump(exclude_unset=True)

    assert update_data == {"description": None}


# ---------------------------------------------------------
# TicketPatchRequest tests
# ---------------------------------------------------------


def test_ticket_patch_with_title() -> None:
    """Verify that a title can be partially updated."""

    ticket = TicketPatchRequest(title="Updated payment issue")

    assert ticket.title == "Updated payment issue"
    assert ticket.model_dump(exclude_unset=True) == {
        "title": "Updated payment issue",
    }


def test_ticket_patch_with_description() -> None:
    """Verify that a description can be partially updated."""

    ticket = TicketPatchRequest(
        description="Updated payment description.",
    )

    assert ticket.description == "Updated payment description."


def test_ticket_patch_with_priority() -> None:
    """Verify that priority can be updated independently."""

    ticket = TicketPatchRequest(priority=TicketPriority.HIGH)

    assert ticket.priority == TicketPriority.HIGH


def test_ticket_patch_with_status() -> None:
    """Verify that status can be updated independently."""

    ticket = TicketPatchRequest(status=TicketStatus.IN_PROGRESS)

    assert ticket.status == TicketStatus.IN_PROGRESS


def test_ticket_patch_rejects_empty_request() -> None:
    """Verify that an empty PATCH request is rejected."""

    with pytest.raises(ValidationError):
        TicketPatchRequest()


@pytest.mark.parametrize(
    "field_name",
    [
        "title",
        "description",
        "priority",
        "status",
    ],
)
def test_ticket_patch_rejects_explicit_none(
    field_name: str,
) -> None:
    """Verify that explicitly setting a non-nullable field to None fails."""

    with pytest.raises(ValidationError):
        TicketPatchRequest.model_validate(
            {
                field_name: None,
            }
        )


@pytest.mark.parametrize(
    "title",
    [
        "",
        "A" * 256,
    ],
)
def test_ticket_patch_rejects_invalid_title(title: str) -> None:
    """Verify that invalid ticket titles are rejected during PATCH."""

    with pytest.raises(ValidationError):
        TicketPatchRequest(title=title)


def test_ticket_patch_rejects_empty_description() -> None:
    """Verify that an empty description is rejected during PATCH."""

    with pytest.raises(ValidationError):
        TicketPatchRequest(description="")


def test_ticket_patch_rejects_invalid_priority() -> None:
    """Verify that an undefined priority is rejected during PATCH."""

    with pytest.raises(ValidationError):
        TicketPatchRequest.model_validate(
            {
                "priority": "URGENT",
            }
        )


def test_ticket_patch_rejects_invalid_status() -> None:
    """Verify that an undefined status is rejected during PATCH."""

    with pytest.raises(ValidationError):
        TicketPatchRequest.model_validate(
            {
                "status": "INVALID",
            }
        )


def test_ticket_patch_rejects_multiple_fields_with_status() -> None:
    """
    Verify that status cannot be updated together with
    title, description, or priority.
    """

    with pytest.raises(ValidationError):
        TicketPatchRequest(
            title="Updated title",
            status=TicketStatus.IN_PROGRESS,
        )


def test_ticket_patch_allows_multiple_non_status_fields() -> None:
    """Verify that ordinary ticket fields can be updated together."""

    ticket = TicketPatchRequest(
        title="Updated title",
        description="Updated description.",
        priority=TicketPriority.HIGH,
    )

    assert ticket.title == "Updated title"
    assert ticket.description == "Updated description."
    assert ticket.priority == TicketPriority.HIGH


def test_ticket_patch_rejects_unknown_fields() -> None:
    """Verify that additional request fields are forbidden."""

    with pytest.raises(ValidationError):
        TicketPatchRequest.model_validate(
            {
                "title": "Updated title",
                "unknown_field": "unexpected value",
            }
        )


def test_ticket_patch_exclude_unset_preserves_supplied_fields() -> None:
    """
    Verify that only explicitly supplied fields are included
    in the PATCH update dictionary.
    """

    ticket = TicketPatchRequest(
        title="Updated title",
        priority=TicketPriority.HIGH,
    )

    update_data = ticket.model_dump(exclude_unset=True)

    assert update_data == {
        "title": "Updated title",
        "priority": TicketPriority.HIGH,
    }


# ---------------------------------------------------------
# TicketAssignmentRequest tests
# ---------------------------------------------------------


def test_ticket_assignment_with_valid_user_id() -> None:
    """Verify that a ticket can be assigned using a UUID."""

    assignee_id = uuid4()

    assignment = TicketAssignmentRequest(
        assigned_to=assignee_id,
    )

    assert assignment.assigned_to == assignee_id


def test_ticket_assignment_accepts_none() -> None:
    """Verify that None can be used to remove a ticket assignment."""

    assignment = TicketAssignmentRequest(
        assigned_to=None,
    )

    assert assignment.assigned_to is None


def test_ticket_assignment_rejects_invalid_uuid() -> None:
    """Verify that an invalid assignee UUID is rejected."""

    with pytest.raises(ValidationError):
        TicketAssignmentRequest.model_validate(
            {
                "assigned_to": "invalid-uuid",
            }
        )


def test_ticket_assignment_requires_assigned_to_field() -> None:
    """Verify that the assignment field must be explicitly provided."""

    with pytest.raises(ValidationError):
        TicketAssignmentRequest.model_validate({})


# ---------------------------------------------------------
# TicketResponse tests
# ---------------------------------------------------------


def test_ticket_response_from_orm_object() -> None:
    """
    Verify that TicketResponse reads attributes from an
    ORM-like object using from_attributes=True.
    """

    ticket_object = create_ticket_response_object()

    ticket = TicketResponse.model_validate(ticket_object)

    assert ticket.id == ticket_object.id
    assert ticket.organization_id == ticket_object.organization_id
    assert ticket.created_by == ticket_object.created_by
    assert ticket.assigned_to == ticket_object.assigned_to
    assert ticket.title == ticket_object.title
    assert ticket.status == TicketStatus.OPEN
    assert ticket.priority == TicketPriority.HIGH


def test_ticket_response_accepts_nullable_fields() -> None:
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


def test_ticket_response_rejects_missing_required_fields() -> None:
    """Verify that required ticket response fields cannot be omitted."""

    with pytest.raises(ValidationError):
        TicketResponse.model_validate({})


# ---------------------------------------------------------
# TicketListResponse tests
# ---------------------------------------------------------


def test_ticket_list_response_with_valid_data() -> None:
    """Verify that a paginated ticket response accepts valid data."""

    ticket_object = create_ticket_response_object()
    ticket = TicketResponse.model_validate(ticket_object)

    response = TicketListResponse(
        items=[ticket],
        total=21,
        page=1,
        limit=20,
        pages=2,
    )

    assert len(response.items) == 1
    assert response.items[0].id == ticket.id
    assert response.total == 21
    assert response.page == 1
    assert response.limit == 20
    assert response.pages == 2


def test_ticket_list_response_accepts_empty_items() -> None:
    """Verify that a paginated response can contain no tickets."""

    response = TicketListResponse(
        items=[],
        total=0,
        page=1,
        limit=20,
        pages=0,
    )

    assert response.items == []
    assert response.total == 0
    assert response.pages == 0


def test_ticket_list_response_accepts_multiple_items() -> None:
    """Verify that multiple ticket responses can be included."""

    first_ticket = TicketResponse.model_validate(create_ticket_response_object())
    second_ticket = TicketResponse.model_validate(create_ticket_response_object())

    response = TicketListResponse(
        items=[first_ticket, second_ticket],
        total=2,
        page=1,
        limit=20,
        pages=1,
    )

    assert len(response.items) == 2
    assert response.items[0].id != response.items[1].id


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("total", "invalid"),
        ("page", "invalid"),
        ("limit", "invalid"),
        ("pages", "invalid"),
    ],
)
def test_ticket_list_response_rejects_invalid_metadata(
    field_name: str,
    value: str,
) -> None:
    """Verify that pagination metadata must contain valid integers."""

    with pytest.raises(ValidationError):
        TicketListResponse.model_validate(
            {
                "items": [],
                "total": 0,
                "page": 1,
                "limit": 20,
                "pages": 0,
                field_name: value,
            }
        )


def test_ticket_list_response_rejects_missing_metadata() -> None:
    """Verify that all pagination metadata fields are required."""

    with pytest.raises(ValidationError):
        TicketListResponse.model_validate(
            {
                "items": [],
            }
        )
