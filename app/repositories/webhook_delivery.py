"""Repository for webhook delivery database operations."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.webhook_delivery import WebhookDelivery


class WebhookDeliveryRepository:
    """Handle database operations related to webhook deliveries."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self,
        delivery_id: UUID,
        organization_id: UUID,
    ) -> WebhookDelivery | None:
        """Retrieve a webhook delivery by ID within an organization."""

        result = await self.session.execute(
            select(WebhookDelivery).where(
                WebhookDelivery.id == delivery_id,
                WebhookDelivery.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def get_for_manual_retry(
        self,
        delivery_id: UUID,
        endpoint_id: UUID,
        organization_id: UUID,
    ) -> WebhookDelivery | None:
        """
        Retrieve and lock a delivery before manually re-queuing it.

        The delivery must belong to the specified webhook endpoint
        and organization.

        A row-level lock prevents concurrent retry requests from
        modifying the same delivery simultaneously.

        Args:
            delivery_id: UUID of the delivery to retry.
            endpoint_id: UUID of its webhook endpoint.
            organization_id: UUID of the owning organization.

        Returns:
            The locked delivery if it belongs to the requested
            endpoint and organization, otherwise None.
        """

        result = await self.session.execute(
            select(WebhookDelivery)
            .where(
                WebhookDelivery.id == delivery_id,
                WebhookDelivery.webhook_endpoint_id == endpoint_id,
                WebhookDelivery.organization_id == organization_id,
            )
            .with_for_update()
        )

        return result.scalar_one_or_none()

    async def get_for_update(
        self,
        delivery_id: UUID,
    ) -> WebhookDelivery | None:
        """
        Retrieve and lock an eligible webhook delivery.

        The row-level lock prevents multiple workers from processing
        the same delivery concurrently.

        Args:
            delivery_id: UUID of the webhook delivery to claim.

        Returns:
            The locked delivery if it is pending or retrying.
            None if it does not exist, is already in a final state,
            or another transaction currently holds its lock.

        Note:
            The caller must execute this method inside an active
            database transaction and keep that transaction open
            while processing the delivery.
        """

        result = await self.session.execute(
            select(WebhookDelivery)
            .where(
                WebhookDelivery.id == delivery_id,
                WebhookDelivery.status.in_(("pending", "retrying")),
            )
            # Skip deliveries currently locked by another worker.
            .with_for_update(skip_locked=True)
        )

        return result.scalar_one_or_none()

    async def get_by_endpoint(
        self,
        endpoint_id: UUID,
        organization_id: UUID,
        status: str | None = None,
    ) -> list[WebhookDelivery]:
        """Retrieve deliveries for an endpoint, optionally filtering by status."""

        statement = select(WebhookDelivery).where(
            WebhookDelivery.webhook_endpoint_id == endpoint_id,
            WebhookDelivery.organization_id == organization_id,
        )

        if status is not None:
            statement = statement.where(WebhookDelivery.status == status)

        statement = statement.order_by(
            WebhookDelivery.created_at.desc(),
            WebhookDelivery.id.desc(),
        )

        result = await self.session.execute(statement)

        return list(result.scalars().all())

    async def get_due_for_sweeper(
        self,
        cutoff: datetime,
        limit: int = 100,
    ) -> list[WebhookDelivery]:
        """
        Retrieve deliveries that the scheduled sweeper should re-enqueue.

        A delivery is eligible when it is pending or retrying and its
        next_attempt_at, or created_at when next_attempt_at is NULL,
        is older than or equal to the supplied cutoff.
        """

        result = await self.session.execute(
            select(WebhookDelivery)
            .where(
                WebhookDelivery.status.in_(("pending", "retrying")),
                func.coalesce(
                    WebhookDelivery.next_attempt_at,
                    WebhookDelivery.created_at,
                )
                <= cutoff,
            )
            .order_by(
                WebhookDelivery.created_at.asc(),
                WebhookDelivery.id.asc(),
            )
            .limit(limit)
        )

        return list(result.scalars().all())

    async def create(
        self,
        delivery: WebhookDelivery,
    ) -> WebhookDelivery:
        """Create a new webhook delivery record."""

        self.session.add(delivery)

        await self.session.flush()
        await self.session.refresh(delivery)

        return delivery

    async def update(
        self,
        delivery: WebhookDelivery,
    ) -> WebhookDelivery:
        """Persist changes to an existing webhook delivery."""

        await self.session.flush()
        await self.session.refresh(delivery)

        return delivery
