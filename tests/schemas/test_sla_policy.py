"""
Tests for SLA policy Pydantic schemas.

These tests verify partial update validation,
positive time constraints, and ORM response conversion.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.db.models.ticket import TicketPriority
from app.schemas.sla_policy import SLAPolicyResponse, SLAPolicyUpdate


def test_sla_policy_update_with_first_response_only() -> None:
    """Verify that only the first response target can be updated."""
    policy = SLAPolicyUpdate(first_response_minutes=20)

    assert policy.first_response_minutes == 20
    assert policy.resolution_minutes is None
    assert policy.model_dump(exclude_unset=True) == {"first_response_minutes": 20}


def test_sla_policy_update_with_resolution_only() -> None:
    """Verify that only the resolution target can be updated."""
    policy = SLAPolicyUpdate(resolution_minutes=180)

    assert policy.resolution_minutes == 180
    assert policy.first_response_minutes is None


def test_sla_policy_update_with_both_fields() -> None:
    """Verify that both SLA targets can be updated together."""
    policy = SLAPolicyUpdate(
        first_response_minutes=20,
        resolution_minutes=180,
    )

    assert policy.first_response_minutes == 20
    assert policy.resolution_minutes == 180


def test_sla_policy_update_rejects_empty_data() -> None:
    """Verify that an empty PATCH request is rejected."""
    with pytest.raises(ValidationError):
        SLAPolicyUpdate()


@pytest.mark.parametrize("value", [0, -1, -30])
def test_sla_policy_update_rejects_non_positive_values(value: int) -> None:
    """Verify that SLA time values must be greater than zero."""
    with pytest.raises(ValidationError):
        SLAPolicyUpdate(first_response_minutes=value)


@pytest.mark.parametrize("field", ["first_response_minutes", "resolution_minutes"])
def test_sla_policy_update_rejects_explicit_none(field: str) -> None:
    """Verify that SLA time values cannot explicitly be null."""
    with pytest.raises(ValidationError):
        SLAPolicyUpdate.model_validate({field: None})


def test_sla_policy_response_from_orm_object() -> None:
    """Verify that an ORM-style object can be converted into a response."""

    class FakeSLAPolicy:
        """Represent a SQLAlchemy-style SLA policy object."""

        def __init__(self) -> None:
            self.id = uuid4()
            self.organization_id = uuid4()
            self.priority = TicketPriority.HIGH
            self.first_response_minutes = 30
            self.resolution_minutes = 240
            self.created_at = datetime.now(UTC)
            self.updated_at = datetime.now(UTC)

    fake_policy = FakeSLAPolicy()

    policy = SLAPolicyResponse.model_validate(fake_policy)

    assert policy.id == fake_policy.id
    assert policy.organization_id == fake_policy.organization_id
    assert policy.priority == fake_policy.priority
    assert policy.first_response_minutes == fake_policy.first_response_minutes
    assert policy.resolution_minutes == fake_policy.resolution_minutes


def test_sla_policy_response_rejects_invalid_priority() -> None:
    """Verify that priorities outside TicketPriority are rejected."""
    with pytest.raises(ValidationError):
        SLAPolicyResponse.model_validate(
            {
                "id": uuid4(),
                "organization_id": uuid4(),
                "priority": "urgent",
                "first_response_minutes": 30,
                "resolution_minutes": 240,
                "created_at": datetime.now(UTC),
                "updated_at": datetime.now(UTC),
            }
        )


def test_sla_policy_response_rejects_missing_required_field() -> None:
    """Verify that a response cannot be created without required fields."""
    with pytest.raises(ValidationError):
        SLAPolicyResponse.model_validate(
            {
                "id": uuid4(),
                "organization_id": uuid4(),
                "priority": TicketPriority.HIGH,
                "first_response_minutes": 30,
                "resolution_minutes": 240,
                "created_at": datetime.now(UTC),
            }
        )
