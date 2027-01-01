"""Integration tests for the ticket tags API."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.v1.tags as tags_api
from app.api.dependencies import get_current_active_user
from app.api.exception_handlers import register_exception_handlers
from app.core.exceptions import ForbiddenError, NotFoundError
from app.db.session import get_db_session

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
ORGANIZATION_ID = UUID("22222222-2222-2222-2222-222222222222")
TICKET_ID = UUID("33333333-3333-3333-3333-333333333333")
TAG_ID = UUID("44444444-4444-4444-4444-444444444444")


def build_test_client(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, AsyncMock, AsyncMock]:
    """Create an isolated test app with mocked tag services."""

    app = FastAPI()

    register_exception_handlers(app)

    app.include_router(
        tags_api.router,
        prefix="/organizations",
        tags=["Ticket Tags"],
    )

    # Mock the authenticated user.
    current_user = SimpleNamespace(
        id=USER_ID,
        is_active=True,
    )

    async def override_current_user():
        return current_user

    app.dependency_overrides[get_current_active_user] = override_current_user

    # The endpoint only needs a session object because service
    # constructors and database operations are mocked.
    async def override_database_session():
        yield object()

    app.dependency_overrides[get_db_session] = override_database_session

    # Mock TicketTagService.
    ticket_tag_service = AsyncMock()

    monkeypatch.setattr(
        tags_api,
        "TicketTagService",
        lambda session: ticket_tag_service,
    )

    # Mock TagService.
    tag_service = AsyncMock()

    monkeypatch.setattr(
        tags_api,
        "TagService",
        lambda session: tag_service,
    )

    return (
        TestClient(app),
        ticket_tag_service,
        tag_service,
    )


@pytest.fixture
def tag_response():
    """Return a tag-like object for response serialization."""

    return SimpleNamespace(
        id=TAG_ID,
        organization_id=ORGANIZATION_ID,
        name="bug",
    )


@pytest.fixture
def ticket_tag_association():
    """Return a ticket-tag association-like object."""

    return SimpleNamespace(
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        tag_id=TAG_ID,
    )


# ======================================================================
# ADD TAG TO TICKET
# ======================================================================


def test_add_tag_to_ticket_success(
    monkeypatch: pytest.MonkeyPatch,
    tag_response,
    ticket_tag_association,
):
    """An authorized user can add a tag to a ticket."""

    client, ticket_tag_service, tag_service = build_test_client(
        monkeypatch,
    )

    ticket_tag_service.add_tag.return_value = ticket_tag_association
    tag_service.get_tag.return_value = tag_response

    response = client.post(
        (f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags"),
        json={"name": "bug"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": str(TAG_ID),
        "organization_id": str(ORGANIZATION_ID),
        "name": "bug",
    }

    ticket_tag_service.add_tag.assert_awaited_once()

    add_tag_call = ticket_tag_service.add_tag.await_args
    assert add_tag_call is not None

    assert add_tag_call.kwargs["actor_user_id"] == USER_ID
    assert add_tag_call.kwargs["organization_id"] == ORGANIZATION_ID
    assert add_tag_call.kwargs["ticket_id"] == TICKET_ID
    assert add_tag_call.kwargs["tag_data"].name == "bug"

    tag_service.get_tag.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        tag_id=TAG_ID,
    )


def test_add_tag_to_ticket_invalid_empty_name(
    monkeypatch: pytest.MonkeyPatch,
):
    """An empty tag name is rejected by request validation."""

    client, ticket_tag_service, tag_service = build_test_client(
        monkeypatch,
    )

    response = client.post(
        (f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags"),
        json={"name": ""},
    )

    assert response.status_code == 422
    ticket_tag_service.add_tag.assert_not_awaited()
    tag_service.get_tag.assert_not_awaited()


def test_add_tag_to_ticket_missing_name(
    monkeypatch: pytest.MonkeyPatch,
):
    """A request without a tag name is rejected."""

    client, ticket_tag_service, tag_service = build_test_client(
        monkeypatch,
    )

    response = client.post(
        (f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags"),
        json={},
    )

    assert response.status_code == 422
    ticket_tag_service.add_tag.assert_not_awaited()
    tag_service.get_tag.assert_not_awaited()


def test_add_tag_to_ticket_invalid_ticket_id(
    monkeypatch: pytest.MonkeyPatch,
):
    """An invalid ticket UUID is rejected."""

    client, ticket_tag_service, tag_service = build_test_client(
        monkeypatch,
    )

    response = client.post(
        (f"/organizations/{ORGANIZATION_ID}/tickets/invalid-uuid/tags"),
        json={"name": "bug"},
    )

    assert response.status_code == 422
    ticket_tag_service.add_tag.assert_not_awaited()
    tag_service.get_tag.assert_not_awaited()


def test_add_tag_to_ticket_not_found(
    monkeypatch: pytest.MonkeyPatch,
):
    """A missing ticket is reported as not found."""

    client, ticket_tag_service, tag_service = build_test_client(
        monkeypatch,
    )

    ticket_tag_service.add_tag.side_effect = NotFoundError(
        "Ticket not found.",
        code="TICKET_NOT_FOUND",
    )

    response = client.post(
        (f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags"),
        json={"name": "bug"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TICKET_NOT_FOUND"

    tag_service.get_tag.assert_not_awaited()


def test_add_tag_to_ticket_forbidden(
    monkeypatch: pytest.MonkeyPatch,
):
    """A customer cannot manage ticket tags."""

    client, ticket_tag_service, tag_service = build_test_client(
        monkeypatch,
    )

    ticket_tag_service.add_tag.side_effect = ForbiddenError(
        "You do not have permission to manage ticket tags.",
        code="TICKET_TAG_MANAGEMENT_FORBIDDEN",
    )

    response = client.post(
        (f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags"),
        json={"name": "bug"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "TICKET_TAG_MANAGEMENT_FORBIDDEN"

    tag_service.get_tag.assert_not_awaited()


# ======================================================================
# REMOVE TAG FROM TICKET
# ======================================================================


def test_remove_tag_from_ticket_success(
    monkeypatch: pytest.MonkeyPatch,
):
    """An authorized user can remove a tag from a ticket."""

    client, ticket_tag_service, _ = build_test_client(
        monkeypatch,
    )

    response = client.delete(
        (f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags/{TAG_ID}"),
    )

    assert response.status_code == 204
    assert response.content == b""

    ticket_tag_service.remove_tag.assert_awaited_once_with(
        actor_user_id=USER_ID,
        organization_id=ORGANIZATION_ID,
        ticket_id=TICKET_ID,
        tag_id=TAG_ID,
    )


def test_remove_tag_from_ticket_not_found(
    monkeypatch: pytest.MonkeyPatch,
):
    """A missing ticket-tag association returns 404."""

    client, ticket_tag_service, _ = build_test_client(
        monkeypatch,
    )

    ticket_tag_service.remove_tag.side_effect = NotFoundError(
        "Tag association not found for this ticket.",
        code="TICKET_TAG_NOT_FOUND",
    )

    response = client.delete(
        (f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags/{TAG_ID}"),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TICKET_TAG_NOT_FOUND"


def test_remove_tag_from_ticket_invalid_tag_id(
    monkeypatch: pytest.MonkeyPatch,
):
    """An invalid tag UUID is rejected."""

    client, ticket_tag_service, _ = build_test_client(
        monkeypatch,
    )

    response = client.delete(
        (f"/organizations/{ORGANIZATION_ID}/tickets/{TICKET_ID}/tags/invalid-uuid"),
    )

    assert response.status_code == 422
    ticket_tag_service.remove_tag.assert_not_awaited()
