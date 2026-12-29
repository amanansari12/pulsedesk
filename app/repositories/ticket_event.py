"""Repository for ticket event database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.ticket_event import TicketEvent


class TicketEventRepository:
    """Handle database operations related to ticket events."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_ticket(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> list[TicketEvent]:
        """Retrieve all events belonging to a ticket."""

        result = await self.session.execute(
            select(TicketEvent)
            .where(
                TicketEvent.ticket_id == ticket_id,
                TicketEvent.organization_id == organization_id,
            )
            .order_by(
                TicketEvent.created_at.asc(),
                TicketEvent.id.asc(),
            )
        )

        return list(result.scalars().all())

    async def get_by_id(
        self,
        event_id: UUID,
        organization_id: UUID,
    ) -> TicketEvent | None:
        """Retrieve a ticket event by ID within an organization."""

        result = await self.session.execute(
            select(TicketEvent).where(
                TicketEvent.id == event_id,
                TicketEvent.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def create(self, event: TicketEvent) -> TicketEvent:
        """Create a new ticket event."""

        self.session.add(event)

        await self.session.flush()
        await self.session.refresh(event)

        return event
