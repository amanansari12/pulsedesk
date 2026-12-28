"""
Tests for TicketEvent Pydantic schemas.

These tests verify event data validation and conversion
from SQLAlchemy-style objects into response schemas.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.ticket_event import TicketEventResponse


def test_ticket_event_response_with_valid_data() -> None:
    """Verify that a valid ticket event can be created."""
    event_id = uuid4()
    organization_id = uuid4()
    ticket_id = uuid4()
    actor_id = uuid4()
    created_at = datetime.now(UTC)

    event = TicketEventResponse(
        id=event_id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        actor_id=actor_id,
        event_type="ticket.created",
        event_metadata={"source": "api"},
        created_at=created_at,
    )

    assert event.id == event_id
    assert event.organization_id == organization_id
    assert event.ticket_id == ticket_id
    assert event.actor_id == actor_id
    assert event.event_type == "ticket.created"
    assert event.event_metadata == {"source": "api"}
    assert event.created_at == created_at


def test_ticket_event_response_allows_null_actor() -> None:
    """Verify that system-generated events can have no actor."""
    event = TicketEventResponse(
        id=uuid4(),
        organization_id=uuid4(),
        ticket_id=uuid4(),
        actor_id=None,
        event_type="sla.breached",
        event_metadata={"breach_type": "resolution"},
        created_at=datetime.now(UTC),
    )

    assert event.actor_id is None


def test_ticket_event_response_accepts_nested_metadata() -> None:
    """Verify that event metadata supports nested JSON-compatible values."""
    metadata = {
        "old_priority": "normal",
        "new_priority": "high",
        "details": {
            "changed_by": "agent",
            "attempt": 2,
        },
    }

    event = TicketEventResponse(
        id=uuid4(),
        organization_id=uuid4(),
        ticket_id=uuid4(),
        actor_id=uuid4(),
        event_type="ticket.priority_changed",
        event_metadata=metadata,
        created_at=datetime.now(UTC),
    )

    assert event.event_metadata == metadata
    assert event.event_metadata["details"]["attempt"] == 2


def test_ticket_event_response_from_attributes() -> None:
    """Verify that an ORM-style object can be converted into a response."""

    class FakeTicketEvent:
        """Represent a SQLAlchemy-style object for schema testing."""

        def __init__(self) -> None:
            self.id = uuid4()
            self.organization_id = uuid4()
            self.ticket_id = uuid4()
            self.actor_id = None
            self.event_type = "ticket.created"
            self.event_metadata = {"source": "system"}
            self.created_at = datetime.now(UTC)

    fake_event = FakeTicketEvent()

    event = TicketEventResponse.model_validate(fake_event)

    assert event.id == fake_event.id
    assert event.organization_id == fake_event.organization_id
    assert event.ticket_id == fake_event.ticket_id
    assert event.actor_id is None
    assert event.event_type == fake_event.event_type
    assert event.event_metadata == fake_event.event_metadata


def test_ticket_event_response_rejects_missing_required_field() -> None:
    """Verify that a response cannot be created without required fields."""
    with pytest.raises(ValidationError):
        TicketEventResponse.model_validate(
            {
                "id": uuid4(),
                "organization_id": uuid4(),
                "ticket_id": uuid4(),
                "actor_id": None,
                "event_type": "ticket.created",
                "event_metadata": {"source": "api"},
            }
        )


def test_ticket_event_response_rejects_invalid_uuid() -> None:
    """Verify that invalid UUID values are rejected."""
    with pytest.raises(ValidationError):
        TicketEventResponse.model_validate(
            {
                "id": "not-a-valid-uuid",
                "organization_id": uuid4(),
                "ticket_id": uuid4(),
                "actor_id": None,
                "event_type": "ticket.created",
                "event_metadata": {},
                "created_at": datetime.now(UTC),
            }
        )
