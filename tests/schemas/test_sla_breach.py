"""
Tests for SLA breach Pydantic schemas.

These tests verify response validation, UUID and datetime handling,
ORM attribute conversion, and rejection of invalid or missing data.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.sla_breach import SLABreachResponse


def test_sla_breach_response_with_valid_data() -> None:
    """Verify that a valid first-response breach can be validated."""
    breach_id = uuid4()
    organization_id = uuid4()
    ticket_id = uuid4()
    breached_at = datetime.now(UTC)
    created_at = datetime.now(UTC)

    breach = SLABreachResponse(
        id=breach_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        breach_type="first_response",
        breached_at=breached_at,
        created_at=created_at,
    )

    assert breach.id == breach_id
    assert breach.organization_id == organization_id
    assert breach.ticket_id == ticket_id
    assert breach.breach_type == "first_response"
    assert breach.breached_at == breached_at
    assert breach.created_at == created_at


@pytest.mark.parametrize(
    "breach_type",
    ["first_response", "resolution"],
)
def test_sla_breach_response_accepts_breach_types(
    breach_type: str,
) -> None:
    """Verify that both supported SLA breach types are accepted."""
    breach = SLABreachResponse(
        id=uuid4(),
        organization_id=uuid4(),
        ticket_id=uuid4(),
        breach_type=breach_type,
        breached_at=datetime.now(UTC),
        created_at=datetime.now(UTC),
    )

    assert breach.breach_type == breach_type


def test_sla_breach_response_from_orm_object() -> None:
    """Verify that Pydantic can read attributes from an ORM-like object."""

    class FakeSLABreach:
        """Provide ORM-like attributes for response validation."""

        def __init__(self) -> None:
            self.id = uuid4()
            self.organization_id = uuid4()
            self.ticket_id = uuid4()
            self.breach_type = "resolution"
            self.breached_at = datetime.now(UTC)
            self.created_at = datetime.now(UTC)

    orm_breach = FakeSLABreach()

    breach = SLABreachResponse.model_validate(orm_breach)

    assert breach.id == orm_breach.id
    assert breach.organization_id == orm_breach.organization_id
    assert breach.ticket_id == orm_breach.ticket_id
    assert breach.breach_type == orm_breach.breach_type
    assert breach.breached_at == orm_breach.breached_at
    assert breach.created_at == orm_breach.created_at


def test_sla_breach_response_rejects_invalid_uuid() -> None:
    """Verify that an invalid UUID is rejected during validation."""
    data = {
        "id": "invalid-uuid",
        "organization_id": str(uuid4()),
        "ticket_id": str(uuid4()),
        "breach_type": "first_response",
        "breached_at": datetime.now(UTC),
        "created_at": datetime.now(UTC),
    }

    with pytest.raises(ValidationError):
        SLABreachResponse.model_validate(data)


def test_sla_breach_response_rejects_missing_required_field() -> None:
    """Verify that a response without a required field is rejected."""
    data = {
        "id": uuid4(),
        "organization_id": uuid4(),
        "ticket_id": uuid4(),
        "breach_type": "first_response",
        "breached_at": datetime.now(UTC),
        # created_at is intentionally omitted.
    }

    with pytest.raises(ValidationError):
        SLABreachResponse.model_validate(data)
