"""
Tests for the Organization Pydantic schemas.

These tests verify that:
1. Organization creation accepts valid data.
2. Invalid input is rejected by Pydantic.
3. Organization updates support partial updates.
4. Organization responses can be created from ORM-like objects.
5. UUID and datetime fields are handled correctly.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.organization import (
    OrganizationCreate,
    OrganizationResponse,
    OrganizationUpdate,
)


def test_organization_create_valid_data() -> None:
    """
    Test that OrganizationCreate accepts valid input.

    We provide a valid organization name and slug.
    Pydantic should validate both fields and create
    an OrganizationCreate object successfully.
    """

    organization = OrganizationCreate(
        name="Acme Corporation",
        slug="acme-corporation",
    )

    # Verify that the values were stored correctly.
    assert organization.name == "Acme Corporation"
    assert organization.slug == "acme-corporation"


@pytest.mark.parametrize(
    "field,value",
    [
        ("name", ""),
        ("slug", ""),
        ("name", "a" * 256),
        ("slug", "a" * 256),
    ],
)
def test_organization_create_invalid_data(
    field: str,
    value: str,
) -> None:
    """
    Test that OrganizationCreate rejects invalid input.

    We test two validation rules:
    - Empty strings must be rejected because min_length=1.
    - Strings longer than 255 characters must be rejected
      because max_length=255.

    parametrize runs this same test with four different inputs.
    """

    # Start with otherwise valid organization data.
    data = {
        "name": "Acme Corporation",
        "slug": "acme-corporation",
    }

    # Replace one field with the invalid value for this test case.
    data[field] = value

    # Pydantic should raise ValidationError for invalid input.
    with pytest.raises(ValidationError):
        OrganizationCreate(**data)


def test_organization_update_partial_data() -> None:
    """
    Test that OrganizationUpdate supports partial updates.

    A client may want to update only the organization name
    without changing its slug.

    The unspecified slug should remain None.
    """

    organization = OrganizationUpdate(
        name="Updated Organization",
    )

    # Verify that the provided field contains the new value.
    assert organization.name == "Updated Organization"

    # Verify that the omitted field defaults to None.
    assert organization.slug is None


def test_organization_update_empty_data() -> None:
    """
    Test that OrganizationUpdate accepts an empty payload.

    This verifies that both fields are optional.
    The API/service layer will later decide how to handle
    an update request containing no changes.
    """

    organization = OrganizationUpdate()

    assert organization.name is None
    assert organization.slug is None


def test_organization_response_from_orm_object() -> None:
    """
    Test that OrganizationResponse can read attributes
    from an object instead of requiring a dictionary.

    This verifies ConfigDict(from_attributes=True).

    SimpleNamespace acts as a lightweight ORM-like object.
    We do not need a real database connection for this test.
    """

    # Generate sample values for the response fields.
    now = datetime.now(UTC)
    organization_id = uuid4()

    # Create an object with attributes similar to our
    # SQLAlchemy Organization model.
    orm_object = SimpleNamespace(
        id=organization_id,
        name="Acme Corporation",
        slug="acme-corporation",
        created_at=now,
        updated_at=now,
    )

    # Convert the object into an OrganizationResponse.
    organization = OrganizationResponse.model_validate(orm_object)

    # Verify that Pydantic correctly read each attribute.
    assert organization.id == organization_id
    assert organization.name == "Acme Corporation"
    assert organization.slug == "acme-corporation"
    assert organization.created_at == now
    assert organization.updated_at == now
