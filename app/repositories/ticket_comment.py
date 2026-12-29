"""Repository for ticket comment database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.ticket_comment import TicketComment


class TicketCommentRepository:
    """Handle database operations related to ticket comments."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_all_by_ticket(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> list[TicketComment]:
        """Retrieve all comments belonging to a ticket."""

        result = await self.session.execute(
            select(TicketComment)
            .where(
                TicketComment.ticket_id == ticket_id,
                TicketComment.organization_id == organization_id,
            )
            .order_by(
                TicketComment.created_at.asc(),
                TicketComment.id.asc(),
            )
        )

        return list(result.scalars().all())

    async def get_by_id(
        self,
        comment_id: UUID,
        organization_id: UUID,
    ) -> TicketComment | None:
        """Retrieve a ticket comment by ID within an organization."""

        result = await self.session.execute(
            select(TicketComment).where(
                TicketComment.id == comment_id,
                TicketComment.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def create(self, comment: TicketComment) -> TicketComment:
        """Create a new ticket comment."""

        self.session.add(comment)

        await self.session.flush()
        await self.session.refresh(comment)

        return comment
