"""Repository for webhook endpoint database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WebhookEndpoint


class WebhookEndpointRepository:
    """Handle database operations related to webhook endpoints."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self,
        endpoint_id: UUID,
        organization_id: UUID,
    ) -> WebhookEndpoint | None:
        """Retrieve a webhook endpoint within an organization."""

        result = await self.session.execute(
            select(WebhookEndpoint).where(
                WebhookEndpoint.id == endpoint_id,
                WebhookEndpoint.organization_id == organization_id,
            ),
        )

        return result.scalar_one_or_none()

    async def get_all(
        self,
        organization_id: UUID,
    ) -> list[WebhookEndpoint]:
        """Retrieve all webhook endpoints belonging to an organization."""

        result = await self.session.execute(
            select(WebhookEndpoint)
            .where(WebhookEndpoint.organization_id == organization_id)
            .order_by(
                WebhookEndpoint.created_at.asc(),
                WebhookEndpoint.id.asc(),
            ),
        )

        return list(result.scalars().all())

    async def get_active_by_event(
        self,
        organization_id: UUID,
        event_type: str,
    ) -> list[WebhookEndpoint]:
        """Retrieve active endpoints subscribed to a specific event."""

        result = await self.session.execute(
            select(WebhookEndpoint)
            .where(
                WebhookEndpoint.organization_id == organization_id,
                WebhookEndpoint.is_active.is_(True),
                WebhookEndpoint.event_types.contains([event_type]),
            )
            .order_by(
                WebhookEndpoint.created_at.asc(),
                WebhookEndpoint.id.asc(),
            ),
        )

        return list(result.scalars().all())

    async def create(
        self,
        endpoint: WebhookEndpoint,
    ) -> WebhookEndpoint:
        """Create a new webhook endpoint."""

        self.session.add(endpoint)

        await self.session.flush()
        await self.session.refresh(endpoint)

        return endpoint

    async def update(
        self,
        endpoint: WebhookEndpoint,
    ) -> WebhookEndpoint:
        """Persist changes to an existing webhook endpoint."""

        await self.session.flush()
        await self.session.refresh(endpoint)

        return endpoint

    async def delete(
        self,
        endpoint: WebhookEndpoint,
    ) -> None:
        """Delete an existing webhook endpoint."""

        await self.session.delete(endpoint)
        await self.session.flush()
