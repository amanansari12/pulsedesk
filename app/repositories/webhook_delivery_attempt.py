"""Repository for webhook delivery attempt database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.webhook_delivery_attempt import WebhookDeliveryAttempt


class WebhookDeliveryAttemptRepository:
    """Handle database operations related to webhook delivery attempts."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_delivery(
        self,
        delivery_id: UUID,
    ) -> list[WebhookDeliveryAttempt]:
        """Retrieve all attempts belonging to a webhook delivery."""

        result = await self.session.execute(
            select(WebhookDeliveryAttempt)
            .where(WebhookDeliveryAttempt.delivery_id == delivery_id)
            .order_by(
                WebhookDeliveryAttempt.attempt_number.asc(),
                WebhookDeliveryAttempt.id.asc(),
            )
        )

        return list(result.scalars().all())

    async def get_by_id(
        self,
        attempt_id: UUID,
    ) -> WebhookDeliveryAttempt | None:
        """Retrieve a webhook delivery attempt by ID."""

        result = await self.session.execute(
            select(WebhookDeliveryAttempt).where(
                WebhookDeliveryAttempt.id == attempt_id,
            )
        )

        return result.scalar_one_or_none()

    async def create(
        self,
        attempt: WebhookDeliveryAttempt,
    ) -> WebhookDeliveryAttempt:
        """Create a new webhook delivery attempt."""

        self.session.add(attempt)

        await self.session.flush()
        await self.session.refresh(attempt)

        return attempt
