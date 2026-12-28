"""
Tests for webhook endpoint Pydantic schemas.

These tests verify creation, partial updates, URL validation,
ORM attribute conversion, and protection against exposing secrets.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.webhook_endpoint import (
    WebhookEndpointCreate,
    WebhookEndpointCreatedResponse,
    WebhookEndpointResponse,
    WebhookEndpointUpdate,
)


def test_webhook_endpoint_create_with_valid_data() -> None:
    """Verify that a valid webhook endpoint can be created."""
    endpoint = WebhookEndpointCreate.model_validate(
        {
            "url": "https://customer.example/webhook",
            "event_types": ["ticket.created", "ticket.resolved"],
        }
    )

    assert str(endpoint.url) == "https://customer.example/webhook"
    assert endpoint.event_types == ["ticket.created", "ticket.resolved"]


def test_webhook_endpoint_create_rejects_invalid_url() -> None:
    """Verify that an invalid URL is rejected."""
    with pytest.raises(ValidationError):
        WebhookEndpointCreate.model_validate(
            {
                "url": "not-a-valid-url",
                "event_types": ["ticket.created"],
            }
        )


def test_webhook_endpoint_create_rejects_empty_event_types() -> None:
    """Verify that at least one subscribed event is required."""
    with pytest.raises(ValidationError):
        WebhookEndpointCreate.model_validate(
            {
                "url": "https://customer.example/webhook",
                "event_types": [],
            }
        )


def test_webhook_endpoint_update_with_url_only() -> None:
    """Verify that the URL can be updated independently."""
    update = WebhookEndpointUpdate.model_validate(
        {
            "url": "https://new-customer.example/webhook",
        }
    )

    assert str(update.url) == "https://new-customer.example/webhook"
    assert update.model_dump(exclude_unset=True) == {
        "url": update.url,
    }


def test_webhook_endpoint_update_with_event_types_only() -> None:
    """Verify that event subscriptions can be updated independently."""
    update = WebhookEndpointUpdate(
        event_types=["ticket.created"],
    )

    assert update.event_types == ["ticket.created"]
    assert update.model_dump(exclude_unset=True) == {
        "event_types": ["ticket.created"],
    }


def test_webhook_endpoint_update_with_is_active_only() -> None:
    """Verify that an endpoint can be enabled or disabled independently."""
    update = WebhookEndpointUpdate(is_active=False)

    assert update.is_active is False
    assert update.model_dump(exclude_unset=True) == {
        "is_active": False,
    }


def test_webhook_endpoint_update_rejects_empty_data() -> None:
    """Verify that an empty PATCH request is rejected."""
    with pytest.raises(ValidationError):
        WebhookEndpointUpdate()


@pytest.mark.parametrize(
    "field_name",
    ["url", "event_types", "is_active"],
)
def test_webhook_endpoint_update_rejects_explicit_none(
    field_name: str,
) -> None:
    """Verify that explicitly provided null values are rejected."""
    with pytest.raises(ValidationError):
        WebhookEndpointUpdate.model_validate({field_name: None})


def test_webhook_endpoint_update_rejects_empty_event_types() -> None:
    """Verify that an update cannot remove all event subscriptions."""
    with pytest.raises(ValidationError):
        WebhookEndpointUpdate(event_types=[])


def test_webhook_endpoint_response_from_orm_object() -> None:
    """Verify that response data can be constructed from ORM attributes."""

    class FakeWebhookEndpoint:
        """Provide ORM-like attributes for response validation."""

        def __init__(self) -> None:
            self.id = uuid4()
            self.organization_id = uuid4()
            self.url = "https://customer.example/webhook"
            self.event_types = ["ticket.created", "ticket.resolved"]
            self.is_active = True
            self.created_at = datetime.now(UTC)
            self.updated_at = datetime.now(UTC)

    orm_endpoint = FakeWebhookEndpoint()

    endpoint = WebhookEndpointResponse.model_validate(orm_endpoint)

    assert endpoint.id == orm_endpoint.id
    assert endpoint.organization_id == orm_endpoint.organization_id
    assert str(endpoint.url) == orm_endpoint.url
    assert endpoint.event_types == orm_endpoint.event_types
    assert endpoint.is_active == orm_endpoint.is_active
    assert endpoint.created_at == orm_endpoint.created_at
    assert endpoint.updated_at == orm_endpoint.updated_at


def test_webhook_endpoint_response_does_not_expose_secret() -> None:
    """Verify that the response schema never exposes the encrypted secret."""
    data = {
        "id": uuid4(),
        "organization_id": uuid4(),
        "url": "https://customer.example/webhook",
        "event_types": ["ticket.created"],
        "is_active": True,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
        "secret_encrypted": "sensitive-encrypted-value",
    }

    endpoint = WebhookEndpointResponse.model_validate(data)

    assert not hasattr(endpoint, "secret_encrypted")
    assert "secret_encrypted" not in endpoint.model_dump()


def test_webhook_endpoint_response_rejects_invalid_uuid() -> None:
    """Verify that an invalid endpoint UUID is rejected."""
    data = {
        "id": "invalid-uuid",
        "organization_id": uuid4(),
        "url": "https://customer.example/webhook",
        "event_types": ["ticket.created"],
        "is_active": True,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }

    with pytest.raises(ValidationError):
        WebhookEndpointResponse.model_validate(data)


def test_webhook_endpoint_response_rejects_missing_required_field() -> None:
    """Verify that a response missing a required field is rejected."""
    data = {
        "id": uuid4(),
        "organization_id": uuid4(),
        "url": "https://customer.example/webhook",
        "event_types": ["ticket.created"],
        "is_active": True,
        "created_at": datetime.now(UTC),
        # updated_at is intentionally omitted.
    }

    with pytest.raises(ValidationError):
        WebhookEndpointResponse.model_validate(data)


def test_webhook_endpoint_created_response_includes_secret() -> None:
    """Verify that the creation response includes the one-time plaintext secret."""
    secret = "generated-webhook-signing-secret"

    endpoint = WebhookEndpointResponse.model_validate(
        {
            "id": uuid4(),
            "organization_id": uuid4(),
            "url": "https://customer.example/webhook",
            "event_types": ["ticket.created"],
            "is_active": True,
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
        }
    )

    response = WebhookEndpointCreatedResponse(
        endpoint=endpoint,
        secret=secret,
    )

    assert response.secret == secret
    assert response.endpoint.event_types == ["ticket.created"]


def test_webhook_endpoint_created_response_rejects_empty_secret() -> None:
    """Verify that a creation response cannot contain an empty secret."""
    endpoint = WebhookEndpointResponse.model_validate(
        {
            "id": uuid4(),
            "organization_id": uuid4(),
            "url": "https://customer.example/webhook",
            "event_types": ["ticket.created"],
            "is_active": True,
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
        }
    )

    with pytest.raises(ValidationError):
        WebhookEndpointCreatedResponse(
            endpoint=endpoint,
            secret="",
        )
