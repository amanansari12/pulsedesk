"""Application service for webhook endpoint operations."""

import asyncio
import ipaddress
import logging
import secrets
import socket
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from pydantic import HttpUrl
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import (
    OrganizationMember,
    OrganizationRole,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.webhook_delivery import WebhookDeliveryRepository
from app.repositories.webhook_endpoint import WebhookEndpointRepository
from app.schemas.webhook_endpoint import WebhookEndpointCreate, WebhookEndpointUpdate
from app.services.dispatcher import JobDispatcher

DeliveryStatus = Literal[
    "pending",
    "retrying",
    "delivered",
    "failed",
]

logger = logging.getLogger(__name__)


class WebhookService:
    """Manage organization webhook endpoints and delivery history."""

    def __init__(
        self,
        session: AsyncSession,
        job_dispatcher: JobDispatcher,
    ) -> None:
        self.session = session
        self.job_dispatcher = job_dispatcher

        self.endpoint_repository = WebhookEndpointRepository(session)
        self.delivery_repository = WebhookDeliveryRepository(session)
        self.membership_repository = OrganizationMemberRepository(session)

    # ---------------------------------------------------------
    # Authorization helpers
    # ---------------------------------------------------------

    async def _get_membership(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ) -> OrganizationMember:
        """Verify that the caller belongs to the organization."""

        membership = await self.membership_repository.get_by_user_and_organization(
            user_id=actor_user_id,
            organization_id=organization_id,
        )

        if membership is None:
            raise NotFoundError(
                "Organization not found.",
                code="ORGANIZATION_NOT_FOUND",
            )

        return membership

    async def _get_admin_membership(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ) -> OrganizationMember:
        """Verify that the caller is an organization administrator."""

        membership = await self._get_membership(
            actor_user_id,
            organization_id,
        )

        if membership.role != OrganizationRole.ADMIN:
            raise ForbiddenError(
                "Only organization administrators can manage webhooks.",
                code="ADMIN_REQUIRED",
            )

        return membership

    # ---------------------------------------------------------
    # Security helpers
    # ---------------------------------------------------------

    @staticmethod
    def _get_fernet() -> MultiFernet:
        """Create the Fernet encryptor used for webhook secrets."""

        encryption_key = settings.webhook_secret_encryption_key

        if encryption_key is None:
            raise RuntimeError("WEBHOOK_SECRET_ENCRYPTION_KEY is not configured.")

        # MultiFernet allows additional keys to be added later
        # when the encryption key needs to be rotated.
        return MultiFernet([Fernet(encryption_key.get_secret_value().encode("utf-8"))])

    @classmethod
    def _encrypt_secret(cls, secret: str) -> str:
        """Encrypt a webhook signing secret before database storage."""

        encrypted = cls._get_fernet().encrypt(secret.encode("utf-8"))

        return encrypted.decode("utf-8")

    @classmethod
    def _decrypt_secret(cls, encrypted_secret: str) -> str:
        """Decrypt a stored webhook signing secret."""

        try:
            decrypted = cls._get_fernet().decrypt(
                encrypted_secret.encode("utf-8"),
            )
        except InvalidToken as exc:
            raise RuntimeError("Unable to decrypt webhook signing secret.") from exc

        return decrypted.decode("utf-8")

    @staticmethod
    async def _validate_webhook_url(url: HttpUrl) -> str:
        """
        Validate a webhook URL before registering it.

        Reject non-HTTPS URLs, non-default ports and hostnames
        that resolve to non-public IP addresses.

        The worker must repeat this validation and pin the
        validated IP address when making the HTTP connection.
        """

        parsed_url = urlsplit(str(url))

        if parsed_url.scheme != "https":
            raise ValueError("Webhook URLs must use HTTPS.")

        if parsed_url.username or parsed_url.password:
            raise ValueError("Webhook URLs cannot contain credentials.")

        if parsed_url.port not in (None, 443):
            raise ValueError("Webhook URLs must use the default HTTPS port.")

        hostname = parsed_url.hostname

        if not hostname:
            raise ValueError("Webhook URL must contain a hostname.")

        try:
            addresses = await asyncio.to_thread(
                socket.getaddrinfo,
                hostname,
                443,
                socket.AF_UNSPEC,
                socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise ValueError("Webhook hostname could not be resolved.") from exc

        if not addresses:
            raise ValueError("Webhook hostname did not resolve to an IP address.")

        # Reject the hostname if ANY returned address is unsafe.
        for address_info in addresses:
            ip_address = ipaddress.ip_address(address_info[4][0])

            if not ip_address.is_global:
                raise ValueError("Webhook URL resolves to a non-public IP address.")

        return str(url)

    # ---------------------------------------------------------
    # Create webhook
    # ---------------------------------------------------------

    async def create_webhook(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        webhook_data: WebhookEndpointCreate,
    ) -> tuple[WebhookEndpoint, str]:
        """
        Register a webhook endpoint for an organization.

        The plaintext signing secret is returned only once.
        Only its encrypted representation is stored in PostgreSQL.
        """

        async with self.session.begin():
            await self._get_admin_membership(
                actor_user_id,
                organization_id,
            )

            # Validate the URL before storing it.
            validated_url = await self._validate_webhook_url(webhook_data.url)

            # Generate a cryptographically secure random secret.
            secret = secrets.token_urlsafe(32)

            # Encrypt the secret before database storage.
            encrypted_secret = self._encrypt_secret(secret)

            endpoint = WebhookEndpoint(
                organization_id=organization_id,
                url=validated_url,
                event_types=webhook_data.event_types,
                secret_encrypted=encrypted_secret,
                is_active=True,
            )

            created_endpoint = await self.endpoint_repository.create(endpoint)

            return created_endpoint, secret

    # ---------------------------------------------------------
    # Get all webhooks
    # ---------------------------------------------------------

    async def get_webhooks(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ) -> list[WebhookEndpoint]:
        """Retrieve all webhook endpoints belonging to an organization."""

        membership = await self._get_membership(
            actor_user_id,
            organization_id,
        )

        if membership.role not in (
            OrganizationRole.ADMIN,
            OrganizationRole.AGENT,
        ):
            raise ForbiddenError(
                "Only administrators and agents can view webhooks.",
                code="INSUFFICIENT_PERMISSIONS",
            )

        return await self.endpoint_repository.get_all(organization_id)

    # ---------------------------------------------------------
    # Update webhook
    # ---------------------------------------------------------

    async def update_webhook(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        webhook_id: UUID,
        webhook_data: WebhookEndpointUpdate,
    ) -> WebhookEndpoint:
        """Update an existing webhook endpoint."""

        async with self.session.begin():
            await self._get_admin_membership(
                actor_user_id,
                organization_id,
            )

            endpoint = await self.endpoint_repository.get_by_id(
                endpoint_id=webhook_id,
                organization_id=organization_id,
            )

            if endpoint is None:
                raise NotFoundError(
                    "Webhook endpoint not found.",
                    code="WEBHOOK_NOT_FOUND",
                )

            update_data = webhook_data.model_dump(exclude_unset=True)

            if "url" in update_data:
                validated_url = await self._validate_webhook_url(update_data["url"])
                endpoint.url = validated_url

            if "event_types" in update_data:
                endpoint.event_types = update_data["event_types"]

            if "is_active" in update_data:
                endpoint.is_active = update_data["is_active"]

            return await self.endpoint_repository.update(endpoint)

    # ---------------------------------------------------------
    # Delete webhook
    # ---------------------------------------------------------

    async def delete_webhook(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        webhook_id: UUID,
    ) -> None:
        """Deactivate a webhook endpoint without deleting delivery history."""

        async with self.session.begin():
            await self._get_admin_membership(
                actor_user_id,
                organization_id,
            )

            endpoint = await self.endpoint_repository.get_by_id(
                endpoint_id=webhook_id,
                organization_id=organization_id,
            )

            if endpoint is None:
                raise NotFoundError(
                    "Webhook endpoint not found.",
                    code="WEBHOOK_NOT_FOUND",
                )

            if not endpoint.is_active:
                return

            endpoint.is_active = False

            await self.endpoint_repository.update(endpoint)

    # ---------------------------------------------------------
    # Get webhook deliveries
    # ---------------------------------------------------------

    async def get_deliveries(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        webhook_id: UUID,
        status: DeliveryStatus | None = None,
    ) -> list[WebhookDelivery]:
        """Retrieve delivery history for a webhook endpoint."""

        membership = await self._get_membership(
            actor_user_id,
            organization_id,
        )

        if membership.role not in (
            OrganizationRole.ADMIN,
            OrganizationRole.AGENT,
        ):
            raise ForbiddenError(
                "Only administrators and agents can view webhook deliveries.",
                code="INSUFFICIENT_PERMISSIONS",
            )

        # First verify that the endpoint belongs to this organization.
        endpoint = await self.endpoint_repository.get_by_id(
            endpoint_id=webhook_id,
            organization_id=organization_id,
        )

        if endpoint is None:
            raise NotFoundError(
                "Webhook endpoint not found.",
                code="WEBHOOK_NOT_FOUND",
            )

        # Retrieve deliveries scoped to the same organization.
        return await self.delivery_repository.get_by_endpoint(
            endpoint_id=webhook_id,
            organization_id=organization_id,
            status=status,
        )

    # ---------------------------------------------------------
    # Manual Retry by Admin for Failed webhook deliveries
    # ---------------------------------------------------------
    async def retry_delivery(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        webhook_id: UUID,
        delivery_id: UUID,
    ) -> WebhookDelivery:
        """
        Manually retry a failed webhook delivery.

        Only organization administrators can retry deliveries.
        The delivery must belong to the specified webhook endpoint
        and organization.

        The database transaction is committed before the background
        job is dispatched. If dispatching fails, the sweeper can
        recover the pending delivery.
        """

        async with self.session.begin():
            # 1. Verify that the caller is an organization administrator.
            await self._get_admin_membership(
                actor_user_id,
                organization_id,
            )

            # 2. Retrieve the webhook endpoint within this organization.
            endpoint = await self.endpoint_repository.get_by_id(
                endpoint_id=webhook_id,
                organization_id=organization_id,
            )

            if endpoint is None:
                raise NotFoundError(
                    "Webhook endpoint not found.",
                    code="WEBHOOK_NOT_FOUND",
                )

            # 3. An inactive endpoint cannot receive webhook deliveries.
            if not endpoint.is_active:
                raise ConflictError(
                    "Cannot retry a delivery for an inactive webhook endpoint.",
                    code="WEBHOOK_INACTIVE",
                )

            # 4. Retrieve and lock the delivery.
            delivery = await self.delivery_repository.get_for_manual_retry(
                delivery_id=delivery_id,
                endpoint_id=webhook_id,
                organization_id=organization_id,
            )

            if delivery is None:
                raise NotFoundError(
                    "Webhook delivery not found.",
                    code="WEBHOOK_DELIVERY_NOT_FOUND",
                )

            # 5. Only failed deliveries can be manually retried.
            if delivery.status != "failed":
                raise ConflictError(
                    "Only failed webhook deliveries can be retried.",
                    code="WEBHOOK_DELIVERY_NOT_FAILED",
                )

            # 6. Reset the delivery state for another attempt.
            # Preserve attempt_count and the existing attempt history.
            delivery.status = "pending"
            delivery.next_attempt_at = datetime.now(UTC)
            delivery.last_error = None
            delivery.last_status_code = None
            delivery.delivered_at = None

            delivery = await self.delivery_repository.update(delivery)

        # 7. The transaction has committed. Dispatch outside it.
        try:
            await self.job_dispatcher.enqueue_webhook_delivery(delivery.id)
        except Exception:
            logger.exception(
                "Failed to enqueue manually retried webhook delivery %s. "
                "The delivery remains pending and will be recovered "
                "by the webhook delivery sweeper.",
                delivery.id,
            )

        return delivery
