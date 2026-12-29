"""REPOSITORY FOR TICKET-TAG ASSOCIATION DATABASE OPERATIONS."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.ticket_tag import TicketTag


class TicketTagRepository:
    """HANDLE DATABASE OPERATIONS RELATED TO TICKET-TAG ASSOCIATIONS."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_ticket(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> list[TicketTag]:
        """RETRIEVE ALL TAG ASSOCIATIONS BELONGING TO A TICKET."""

        result = await self.session.execute(
            select(TicketTag).where(
                TicketTag.ticket_id == ticket_id,
                TicketTag.organization_id == organization_id,
            )
        )

        return list(result.scalars().all())

    async def get_by_ticket_and_tag(
        self,
        ticket_id: UUID,
        tag_id: UUID,
        organization_id: UUID,
    ) -> TicketTag | None:
        """RETRIEVE A SPECIFIC TICKET-TAG ASSOCIATION."""

        result = await self.session.execute(
            select(TicketTag).where(
                TicketTag.ticket_id == ticket_id,
                TicketTag.tag_id == tag_id,
                TicketTag.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def create(self, ticket_tag: TicketTag) -> TicketTag:
        """CREATE A NEW TICKET-TAG ASSOCIATION."""

        self.session.add(ticket_tag)

        await self.session.flush()

        return ticket_tag

    async def delete(self, ticket_tag: TicketTag) -> None:
        """DELETE AN EXISTING TICKET-TAG ASSOCIATION."""

        await self.session.delete(ticket_tag)

        await self.session.flush()
