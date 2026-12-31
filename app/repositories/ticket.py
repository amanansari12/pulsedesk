"""Repository for ticket database operations."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.tag import Tag
from app.db.models.ticket import Ticket, TicketPriority, TicketStatus
from app.db.models.ticket_comment import TicketComment
from app.db.models.ticket_tag import TicketTag


class TicketRepository:
    """Handle database operations related to support tickets."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> Ticket | None:
        """Retrieve a non-deleted ticket within an organization."""

        result = await self.session.execute(
            select(Ticket).where(
                Ticket.id == ticket_id,
                Ticket.organization_id == organization_id,
                Ticket.deleted_at.is_(None),
            )
        )

        return result.scalar_one_or_none()

    async def get_by_id_for_update(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> Ticket | None:
        """Retrieve and lock a non-deleted ticket within an organization."""

        result = await self.session.execute(
            select(Ticket)
            .where(
                Ticket.id == ticket_id,
                Ticket.organization_id == organization_id,
                Ticket.deleted_at.is_(None),
            )
            .with_for_update()
        )

        return result.scalar_one_or_none()

    async def create(self, ticket: Ticket) -> Ticket:
        """Create a new support ticket."""

        self.session.add(ticket)

        await self.session.flush()
        await self.session.refresh(ticket)

        return ticket

    async def update(self, ticket: Ticket) -> Ticket:
        """Persist changes to an existing support ticket."""

        await self.session.flush()
        await self.session.refresh(ticket)

        return ticket

    async def soft_delete(
        self,
        ticket: Ticket,
        deleted_at: datetime,
    ) -> Ticket:
        """Soft-delete a ticket by setting its deletion timestamp."""

        ticket.deleted_at = deleted_at

        await self.session.flush()
        await self.session.refresh(ticket)

        return ticket

    # ======================================================================
    #    FILTERING AND PAGINATION
    # ======================================================================

    def _build_filtered_query(
        self,
        organization_id: UUID,
        *,
        created_by: UUID | None = None,
        status: TicketStatus | None = None,
        priority: TicketPriority | None = None,
        assigned_to: UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        tag: str | None = None,
        search: str | None = None,
    ):
        """Build a ticket query with organization and optional filters."""

        query = select(Ticket).where(
            Ticket.organization_id == organization_id,
            Ticket.deleted_at.is_(None),
        )

        if created_by is not None:
            query = query.where(Ticket.created_by == created_by)

        if status is not None:
            query = query.where(Ticket.status == status)

        if priority is not None:
            query = query.where(Ticket.priority == priority)

        if assigned_to is not None:
            query = query.where(Ticket.assigned_to == assigned_to)

        if created_from is not None:
            query = query.where(Ticket.created_at >= created_from)

        if created_to is not None:
            query = query.where(Ticket.created_at <= created_to)

        if tag is not None:
            tag_exists = exists(
                select(1)
                .select_from(TicketTag)
                .join(
                    Tag,
                    (Tag.id == TicketTag.tag_id)
                    & (Tag.organization_id == TicketTag.organization_id),
                )
                .where(
                    TicketTag.ticket_id == Ticket.id,
                    TicketTag.organization_id == organization_id,
                    Tag.name == tag,
                )
            )

            query = query.where(tag_exists)

        if search is not None:
            # Convert the user's search text into a PostgreSQL tsquery.
            search_query = func.websearch_to_tsquery("english", search)

            # Check whether the ticket title or description matches.
            ticket_matches = Ticket.search_vector.op("@@")(search_query)

            # Check whether at least one comment on this ticket matches.
            comment_matches = exists(
                select(1)
                .select_from(TicketComment)
                .where(
                    TicketComment.ticket_id == Ticket.id,
                    TicketComment.organization_id == Ticket.organization_id,
                    TicketComment.search_vector.op("@@")(search_query),
                )
            )

            # A ticket matches when its own content OR one of its comments matches.
            query = query.where(
                or_(
                    ticket_matches,
                    comment_matches,
                )
            )

        return query

    async def count_all(
        self,
        organization_id: UUID,
        *,
        created_by: UUID | None = None,
        status: TicketStatus | None = None,
        priority: TicketPriority | None = None,
        assigned_to: UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        tag: str | None = None,
        search: str | None = None,
    ) -> int:
        """Count tickets matching the provided filters."""

        query = self._build_filtered_query(
            organization_id,
            created_by=created_by,
            status=status,
            priority=priority,
            assigned_to=assigned_to,
            created_from=created_from,
            created_to=created_to,
            tag=tag,
            search=search,
        )

        count_query = select(func.count()).select_from(query.subquery())

        result = await self.session.execute(count_query)

        return result.scalar_one()

    async def get_all(
        self,
        organization_id: UUID,
        *,
        created_by: UUID | None = None,
        status: TicketStatus | None = None,
        priority: TicketPriority | None = None,
        assigned_to: UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        tag: str | None = None,
        page: int = 1,
        limit: int = 20,
        search: str | None = None,
    ) -> tuple[list[Ticket], int]:
        """Retrieve filtered and paginated tickets for an organization."""

        total = await self.count_all(
            organization_id,
            created_by=created_by,
            status=status,
            priority=priority,
            assigned_to=assigned_to,
            created_from=created_from,
            created_to=created_to,
            tag=tag,
            search=search,
        )

        query = self._build_filtered_query(
            organization_id,
            created_by=created_by,
            status=status,
            priority=priority,
            assigned_to=assigned_to,
            created_from=created_from,
            created_to=created_to,
            tag=tag,
            search=search,
        )

        offset = (page - 1) * limit

        query = (
            query.order_by(Ticket.created_at.desc(), Ticket.id.desc())
            .offset(offset)
            .limit(limit)
        )

        result = await self.session.execute(query)
        tickets = list(result.scalars().all())

        return tickets, total

    async def get_overdue_for_sla_check(
        self,
        current_time: datetime,
    ) -> list[Ticket]:
        """Retrieve active tickets with at least one overdue SLA deadline."""

        result = await self.session.execute(
            select(Ticket)
            .where(
                # Ignore tickets that have been soft-deleted.
                Ticket.deleted_at.is_(None),
                # Resolved and closed tickets no longer need SLA checks.
                Ticket.status.notin_(
                    [
                        TicketStatus.RESOLVED,
                        TicketStatus.CLOSED,
                    ]
                ),
                # A ticket is overdue if either SLA deadline has passed.
                or_(
                    # First response is overdue and no response exists.
                    (
                        Ticket.first_response_at.is_(None)
                        & (Ticket.first_response_due_at < current_time)
                    ),
                    # Resolution deadline has passed.
                    Ticket.resolution_due_at < current_time,
                ),
            )
            .order_by(
                Ticket.created_at.asc(),
                Ticket.id.asc(),
            )
        )

        return list(result.scalars().all())
