"""Async unit tests for the WebhookService."""

from types import SimpleNamespace
from typing import Any, Self, cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import OrganizationRole, WebhookEndpoint
from app.schemas.webhook_endpoint import WebhookEndpointCreate, WebhookEndpointUpdate
from app.services.webhook import WebhookService

# ======================================================================
# HELPERS AND FIXTURES
# ======================================================================


def async_mock(
    service: WebhookService,
    repository_name: str,
    method_name: str,
) -> AsyncMock:
    """Retrieve an asynchronous repository mock."""

    repository = getattr(cast(Any, service), repository_name)
    return cast(AsyncMock, getattr(repository, method_name))


def dispatcher_mock(service: WebhookService) -> AsyncMock:
    """Retrieve the asynchronous webhook dispatcher mock."""

    return cast(
        AsyncMock,
        service.job_dispatcher.enqueue_webhook_delivery,
    )


class FakeTransaction:
    """Simulate an asynchronous database transaction."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object,
    ) -> bool:
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True

        return False


@pytest.fixture
def transaction() -> FakeTransaction:
    """Provide a fake transaction."""

    return FakeTransaction()


@pytest.fixture
def service(transaction: FakeTransaction) -> WebhookService:
    """Create a WebhookService with mocked repositories."""

    session = MagicMock(spec=AsyncSession)
    session.begin.return_value = transaction

    dispatcher = MagicMock()
    dispatcher.enqueue_webhook_delivery = AsyncMock()

    webhook_service = WebhookService(
        session=session,
        job_dispatcher=dispatcher,
    )

    mocked_service = cast(Any, webhook_service)

    mocked_service.membership_repository = MagicMock()
    mocked_service.endpoint_repository = MagicMock()
    mocked_service.delivery_repository = MagicMock()

    repository_methods = {
        "membership_repository": [
            "get_by_user_and_organization",
        ],
        "endpoint_repository": [
            "create",
            "get_by_id",
            "get_all",
            "update",
        ],
        "delivery_repository": [
            "get_by_endpoint",
            "get_for_manual_retry",
            "update",
        ],
    }

    for repository_name, methods in repository_methods.items():
        repository = getattr(webhook_service, repository_name)

        for method_name in methods:
            setattr(repository, method_name, AsyncMock())

    return webhook_service


@pytest.fixture
def actor_user_id() -> UUID:
    return uuid4()


@pytest.fixture
def organization_id() -> UUID:
    return uuid4()


@pytest.fixture
def webhook_id() -> UUID:
    return uuid4()


@pytest.fixture
def webhook_data() -> WebhookEndpointCreate:
    return WebhookEndpointCreate.model_validate(
        {
            "url": "https://example.com/webhooks",
            "event_types": ["ticket.created"],
        }
    )


def create_membership(role: OrganizationRole) -> SimpleNamespace:
    """Create a mock organization membership."""

    return SimpleNamespace(role=role)


def create_webhook_endpoint(
    organization_id: UUID,
    webhook_id: UUID,
    is_active: bool = True,
) -> MagicMock:
    """Create a mocked webhook endpoint."""

    endpoint = MagicMock(spec=WebhookEndpoint)
    endpoint.id = webhook_id
    endpoint.organization_id = organization_id
    endpoint.url = "https://example.com/webhooks"
    endpoint.event_types = ["ticket.created"]
    endpoint.is_active = is_active
    endpoint.secret_encrypted = "encrypted-secret"

    return endpoint


def create_webhook_delivery(delivery_id: UUID) -> MagicMock:
    """Create a mocked failed webhook delivery."""

    delivery = MagicMock()
    delivery.id = delivery_id
    delivery.status = "failed"
    delivery.attempt_count = 6
    delivery.last_attempt_at = None
    delivery.next_attempt_at = None
    delivery.last_error = "Connection timed out"
    delivery.last_status_code = None
    delivery.delivered_at = None

    return delivery


def configure_membership(
    service: WebhookService,
    role: OrganizationRole,
) -> None:
    """Configure the membership repository response."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = create_membership(role)


# ======================================================================
# CREATE WEBHOOK
# ======================================================================


@pytest.mark.asyncio
async def test_admin_can_create_webhook(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_data: WebhookEndpointCreate,
) -> None:
    """An administrator can create a webhook endpoint."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=uuid4(),
    )

    async_mock(
        service,
        "endpoint_repository",
        "create",
    ).return_value = endpoint

    with (
        patch.object(
            service,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value="https://example.com/webhooks",
        ),
        patch.object(
            WebhookService,
            "_encrypt_secret",
            return_value="encrypted-secret",
        ),
        patch(
            "app.services.webhook.secrets.token_urlsafe",
            return_value="plain-secret",
        ),
    ):
        result_endpoint, secret = await service.create_webhook(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_data=webhook_data,
        )

    assert result_endpoint is endpoint
    assert secret == "plain-secret"
    assert transaction.committed is True
    assert transaction.rolled_back is False

    async_mock(
        service,
        "endpoint_repository",
        "create",
    ).assert_awaited_once()

    create_mock = async_mock(
        service,
        "endpoint_repository",
        "create",
    )

    create_mock.assert_awaited_once()

    call_args = create_mock.await_args
    assert call_args is not None

    created_endpoint = call_args.args[0]

    assert created_endpoint.organization_id == organization_id
    assert created_endpoint.url == "https://example.com/webhooks"
    assert created_endpoint.event_types == ["ticket.created"]
    assert created_endpoint.secret_encrypted == "encrypted-secret"
    assert created_endpoint.is_active is True


@pytest.mark.asyncio
async def test_non_admin_cannot_create_webhook(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_data: WebhookEndpointCreate,
) -> None:
    """Only organization administrators can create webhooks."""

    configure_membership(service, OrganizationRole.AGENT)

    with pytest.raises(ForbiddenError) as exc_info:
        await service.create_webhook(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_data=webhook_data,
        )

    assert exc_info.value.code == "ADMIN_REQUIRED"
    assert transaction.rolled_back is True

    async_mock(
        service,
        "endpoint_repository",
        "create",
    ).assert_not_awaited()


# ======================================================================
# SECRET ENCRYPTION
# ======================================================================


def test_webhook_secret_can_be_encrypted_and_decrypted() -> None:
    """An encrypted webhook secret can be recovered correctly."""

    encryption_key = Fernet.generate_key().decode("utf-8")

    with patch.object(
        settings,
        "webhook_secret_encryption_key",
        SecretStr(encryption_key),
    ):
        encrypted_secret = WebhookService._encrypt_secret("test-secret")
        decrypted_secret = WebhookService._decrypt_secret(encrypted_secret)

    assert encrypted_secret != "test-secret"
    assert decrypted_secret == "test-secret"


# ======================================================================
# GET WEBHOOKS
# ======================================================================


@pytest.mark.asyncio
async def test_organization_member_can_get_webhooks(
    service: WebhookService,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """An organization member can retrieve its webhook endpoints."""

    configure_membership(service, OrganizationRole.AGENT)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    async_mock(
        service,
        "endpoint_repository",
        "get_all",
    ).return_value = [endpoint]

    result = await service.get_webhooks(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
    )

    assert result == [endpoint]

    async_mock(
        service,
        "endpoint_repository",
        "get_all",
    ).assert_awaited_once_with(organization_id)


@pytest.mark.asyncio
async def test_non_member_cannot_get_webhooks(
    service: WebhookService,
    actor_user_id: UUID,
    organization_id: UUID,
) -> None:
    """A user outside the organization cannot retrieve its webhooks."""

    async_mock(
        service,
        "membership_repository",
        "get_by_user_and_organization",
    ).return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_webhooks(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"

    async_mock(
        service,
        "endpoint_repository",
        "get_all",
    ).assert_not_awaited()


# ======================================================================
# UPDATE WEBHOOK
# ======================================================================


@pytest.mark.asyncio
async def test_admin_can_update_webhook_event_types(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """An administrator can update webhook event subscriptions."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    async_mock(
        service,
        "endpoint_repository",
        "update",
    ).return_value = endpoint

    update_data = WebhookEndpointUpdate(
        event_types=["ticket.created", "ticket.updated"],
    )

    result = await service.update_webhook(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        webhook_id=webhook_id,
        webhook_data=update_data,
    )

    assert result is endpoint
    assert endpoint.event_types == [
        "ticket.created",
        "ticket.updated",
    ]
    assert transaction.committed is True

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).assert_awaited_once_with(
        endpoint_id=webhook_id,
        organization_id=organization_id,
    )

    async_mock(
        service,
        "endpoint_repository",
        "update",
    ).assert_awaited_once_with(endpoint)


@pytest.mark.asyncio
async def test_update_webhook_fails_when_endpoint_does_not_exist(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Updating a nonexistent webhook raises NotFoundError."""

    configure_membership(service, OrganizationRole.ADMIN)

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.update_webhook(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_id=webhook_id,
            webhook_data=WebhookEndpointUpdate(
                is_active=False,
            ),
        )

    assert exc_info.value.code == "WEBHOOK_NOT_FOUND"
    assert transaction.rolled_back is True

    async_mock(
        service,
        "endpoint_repository",
        "update",
    ).assert_not_awaited()


# ======================================================================
# DELETE WEBHOOK
# ======================================================================


@pytest.mark.asyncio
async def test_admin_can_deactivate_webhook(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Deleting a webhook deactivates it instead of removing its record."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    await service.delete_webhook(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    assert endpoint.is_active is False
    assert transaction.committed is True

    async_mock(
        service,
        "endpoint_repository",
        "update",
    ).assert_awaited_once_with(endpoint)


@pytest.mark.asyncio
async def test_deactivating_inactive_webhook_does_not_update_it(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Deactivating an already inactive webhook is idempotent."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
        is_active=False,
    )

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    await service.delete_webhook(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    async_mock(
        service,
        "endpoint_repository",
        "update",
    ).assert_not_awaited()

    assert transaction.committed is True


@pytest.mark.asyncio
async def test_non_admin_cannot_deactivate_webhook(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Only administrators can deactivate webhook endpoints."""

    configure_membership(service, OrganizationRole.AGENT)

    with pytest.raises(ForbiddenError):
        await service.delete_webhook(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_id=webhook_id,
        )

    assert transaction.rolled_back is True

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).assert_not_awaited()


# ======================================================================
# GET DELIVERIES
# ======================================================================


@pytest.mark.asyncio
async def test_member_can_get_webhook_deliveries(
    service: WebhookService,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """An organization member can retrieve a webhook's delivery history."""

    configure_membership(service, OrganizationRole.AGENT)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    deliveries = [MagicMock(), MagicMock()]

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    async_mock(
        service,
        "delivery_repository",
        "get_by_endpoint",
    ).return_value = deliveries

    result = await service.get_deliveries(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        webhook_id=webhook_id,
        status="failed",
    )

    assert result == deliveries

    async_mock(
        service,
        "delivery_repository",
        "get_by_endpoint",
    ).assert_awaited_once_with(
        endpoint_id=webhook_id,
        organization_id=organization_id,
        status="failed",
    )


@pytest.mark.asyncio
async def test_get_deliveries_fails_for_webhook_outside_organization(
    service: WebhookService,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Delivery history cannot be retrieved for another organization's webhook."""

    configure_membership(service, OrganizationRole.AGENT)

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_deliveries(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_id=webhook_id,
        )

    assert exc_info.value.code == "WEBHOOK_NOT_FOUND"

    async_mock(
        service,
        "delivery_repository",
        "get_by_endpoint",
    ).assert_not_awaited()


# ===============================
# Successful Manual Retry
# ===============================


@pytest.mark.asyncio
async def test_admin_can_retry_failed_delivery(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """An administrator can manually retry a failed delivery."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    delivery_id = uuid4()
    delivery = create_webhook_delivery(delivery_id)

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    async_mock(
        service,
        "delivery_repository",
        "get_for_manual_retry",
    ).return_value = delivery

    async_mock(
        service,
        "delivery_repository",
        "update",
    ).return_value = delivery

    result = await service.retry_delivery(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        webhook_id=webhook_id,
        delivery_id=delivery_id,
    )

    assert result is delivery
    assert delivery.status == "pending"
    assert delivery.next_attempt_at is not None
    assert delivery.last_error is None
    assert delivery.last_status_code is None
    assert delivery.delivered_at is None

    # The historical attempt counter must not be reset.
    assert delivery.attempt_count == 6

    assert transaction.committed is True

    async_mock(
        service,
        "delivery_repository",
        "update",
    ).assert_awaited_once_with(delivery)

    dispatcher_mock(service).assert_awaited_once_with(delivery_id)


@pytest.mark.asyncio
async def test_non_admin_cannot_retry_delivery(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Only administrators can manually retry deliveries."""

    configure_membership(service, OrganizationRole.AGENT)

    with pytest.raises(ForbiddenError) as exc_info:
        await service.retry_delivery(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_id=webhook_id,
            delivery_id=uuid4(),
        )

    assert exc_info.value.code == "ADMIN_REQUIRED"
    assert transaction.rolled_back is True

    async_mock(
        service,
        "delivery_repository",
        "get_for_manual_retry",
    ).assert_not_awaited()

    dispatcher_mock(service).assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_fails_when_webhook_does_not_exist(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Retry fails when the webhook endpoint cannot be found."""

    configure_membership(service, OrganizationRole.ADMIN)

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.retry_delivery(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_id=webhook_id,
            delivery_id=uuid4(),
        )

    assert exc_info.value.code == "WEBHOOK_NOT_FOUND"
    assert transaction.rolled_back is True

    async_mock(
        service,
        "delivery_repository",
        "get_for_manual_retry",
    ).assert_not_awaited()

    dispatcher_mock(service).assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_fails_for_inactive_webhook(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """A delivery cannot be retried through an inactive endpoint."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
        is_active=False,
    )

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    with pytest.raises(ConflictError) as exc_info:
        await service.retry_delivery(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_id=webhook_id,
            delivery_id=uuid4(),
        )

    assert exc_info.value.code == "WEBHOOK_INACTIVE"
    assert transaction.rolled_back is True

    async_mock(
        service,
        "delivery_repository",
        "get_for_manual_retry",
    ).assert_not_awaited()

    dispatcher_mock(service).assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_fails_when_delivery_does_not_exist(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Retry fails when delivery is not found under the endpoint."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    async_mock(
        service,
        "delivery_repository",
        "get_for_manual_retry",
    ).return_value = None

    with pytest.raises(NotFoundError) as exc_info:
        await service.retry_delivery(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_id=webhook_id,
            delivery_id=uuid4(),
        )

    assert exc_info.value.code == "WEBHOOK_DELIVERY_NOT_FOUND"
    assert transaction.rolled_back is True

    async_mock(
        service,
        "delivery_repository",
        "update",
    ).assert_not_awaited()

    dispatcher_mock(service).assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_fails_when_delivery_is_not_failed(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Only failed deliveries can be manually retried."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    delivery = create_webhook_delivery(uuid4())
    delivery.status = "pending"

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    async_mock(
        service,
        "delivery_repository",
        "get_for_manual_retry",
    ).return_value = delivery

    with pytest.raises(ConflictError) as exc_info:
        await service.retry_delivery(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            webhook_id=webhook_id,
            delivery_id=delivery.id,
        )

    assert exc_info.value.code == "WEBHOOK_DELIVERY_NOT_FAILED"
    assert transaction.rolled_back is True

    async_mock(
        service,
        "delivery_repository",
        "update",
    ).assert_not_awaited()

    dispatcher_mock(service).assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_remains_committed_when_dispatch_fails(
    service: WebhookService,
    transaction: FakeTransaction,
    actor_user_id: UUID,
    organization_id: UUID,
    webhook_id: UUID,
) -> None:
    """Dispatch failure does not undo the committed delivery retry."""

    configure_membership(service, OrganizationRole.ADMIN)

    endpoint = create_webhook_endpoint(
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    delivery = create_webhook_delivery(uuid4())

    async_mock(
        service,
        "endpoint_repository",
        "get_by_id",
    ).return_value = endpoint

    async_mock(
        service,
        "delivery_repository",
        "get_for_manual_retry",
    ).return_value = delivery

    async_mock(
        service,
        "delivery_repository",
        "update",
    ).return_value = delivery

    dispatcher_mock(service).side_effect = RuntimeError(
        "Redis unavailable",
    )

    result = await service.retry_delivery(
        actor_user_id=actor_user_id,
        organization_id=organization_id,
        webhook_id=webhook_id,
        delivery_id=delivery.id,
    )

    assert result is delivery
    assert delivery.status == "pending"
    assert transaction.committed is True
    assert transaction.rolled_back is False

    dispatcher_mock(service).assert_awaited_once_with(delivery.id)
