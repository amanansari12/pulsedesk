"""
Tests for the TicketComment Pydantic schemas.

These tests verify comment creation and response validation.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.ticket_comment import TicketCommentCreate, TicketCommentResponse

# ---------------------------------------------------------
# TicketCommentCreate tests
# ---------------------------------------------------------


def test_ticket_comment_create_with_valid_data():
    """Verify that a comment can be created with valid content."""

    comment = TicketCommentCreate(
        body="Please provide your transaction ID.",
    )

    assert comment.body == "Please provide your transaction ID."


def test_ticket_comment_create_rejects_empty_body():
    """Verify that an empty comment is rejected."""

    with pytest.raises(ValidationError):
        TicketCommentCreate(body="")


# ---------------------------------------------------------
# TicketCommentResponse tests
# ---------------------------------------------------------


def test_ticket_comment_response_from_orm_object():
    """
    Verify that TicketCommentResponse can read attributes
    from an ORM-like object using from_attributes=True.
    """

    now = datetime.now(UTC)

    comment_object = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        ticket_id=uuid4(),
        author_id=uuid4(),
        body="Please provide your transaction ID.",
        created_at=now,
        updated_at=now,
    )

    comment = TicketCommentResponse.model_validate(comment_object)

    assert comment.id == comment_object.id
    assert comment.organization_id == comment_object.organization_id
    assert comment.ticket_id == comment_object.ticket_id
    assert comment.author_id == comment_object.author_id
    assert comment.body == comment_object.body
    assert comment.created_at == now
    assert comment.updated_at == now


def test_ticket_comment_response_rejects_missing_required_fields():
    """
    Verify that response validation fails when required fields
    are missing from the source object.
    """

    comment_object = SimpleNamespace(
        id=uuid4(),
        body="A comment without the required metadata.",
    )

    with pytest.raises(ValidationError):
        TicketCommentResponse.model_validate(comment_object)


def test_ticket_comment_response_rejects_invalid_uuid():
    """Verify that an invalid UUID cannot be used as the comment ID."""

    now = datetime.now(UTC)

    comment_object = SimpleNamespace(
        id="not-a-valid-uuid",
        organization_id=uuid4(),
        ticket_id=uuid4(),
        author_id=uuid4(),
        body="Test comment.",
        created_at=now,
        updated_at=now,
    )

    with pytest.raises(ValidationError):
        TicketCommentResponse.model_validate(comment_object)
