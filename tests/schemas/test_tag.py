"""
Tests for ticket tag Pydantic schemas.

These tests verify tag creation validation and
conversion of SQLAlchemy-style objects into responses.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.tag import TagCreate, TagResponse


def test_tag_create_with_valid_name() -> None:
    """A tag should be created when a valid name is provided."""
    tag = TagCreate(name="billing")

    assert tag.name == "billing"


def test_tag_create_rejects_empty_name() -> None:
    """An empty tag name should fail minimum-length validation."""
    with pytest.raises(ValidationError):
        TagCreate(name="")


def test_tag_response_from_orm_object() -> None:
    """TagResponse should validate an object using its attributes."""
    tag_id = uuid4()
    organization_id = uuid4()

    # Simulate the attributes returned by a SQLAlchemy Tag object.
    orm_tag = SimpleNamespace(
        id=tag_id,
        organization_id=organization_id,
        name="billing",
    )

    response = TagResponse.model_validate(orm_tag)

    assert response.id == tag_id
    assert response.organization_id == organization_id
    assert response.name == "billing"


def test_tag_response_rejects_invalid_uuid() -> None:
    """TagResponse should reject invalid UUID values."""
    with pytest.raises(ValidationError):
        TagResponse.model_validate(
            {
                "id": "not-a-valid-uuid",
                "organization_id": uuid4(),
                "name": "billing",
            }
        )


def test_tag_response_requires_all_fields() -> None:
    """TagResponse should require all three model attributes."""
    with pytest.raises(ValidationError):
        TagResponse.model_validate(
            {
                "id": uuid4(),
                "name": "billing",
            }
        )
