"""Repository for SLA breach database operations."""

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.sla_breach import SLABreach


class SLABreachRepository:
    """Handle database operations related to SLA breaches."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_ticket(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> list[SLABreach]:
        """Retrieve all SLA breaches belonging to a ticket."""

        result = await self.session.execute(
            select(SLABreach)
            .where(
                SLABreach.ticket_id == ticket_id,
                SLABreach.organization_id == organization_id,
            )
            .order_by(
                SLABreach.breached_at.asc(),
                SLABreach.id.asc(),
            )
        )

        return list(result.scalars().all())

    async def get_by_id(
        self,
        breach_id: UUID,
        organization_id: UUID,
    ) -> SLABreach | None:
        """Retrieve an SLA breach by ID within an organization."""

        result = await self.session.execute(
            select(SLABreach).where(
                SLABreach.id == breach_id,
                SLABreach.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def get_by_ticket_and_type(
        self,
        ticket_id: UUID,
        breach_type: str,
        organization_id: UUID,
    ) -> SLABreach | None:
        """Retrieve an existing breach by ticket and breach type."""

        result = await self.session.execute(
            select(SLABreach).where(
                SLABreach.ticket_id == ticket_id,
                SLABreach.breach_type == breach_type,
                SLABreach.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def create(self, breach: SLABreach) -> SLABreach:
        """Create a new SLA breach record."""

        self.session.add(breach)

        await self.session.flush()
        await self.session.refresh(breach)

        return breach

    async def create_if_not_exists(
        self,
        breach: SLABreach,
    ) -> SLABreach | None:
        """Create an SLA breach only if it has not already been recorded."""

        statement = (
            insert(SLABreach)
            .values(
                id=breach.id or uuid4(),
                organization_id=breach.organization_id,
                ticket_id=breach.ticket_id,
                breach_type=breach.breach_type,
                breached_at=breach.breached_at,
            )
            .on_conflict_do_nothing(
                constraint="uq_sla_breach_ticket_type",
            )
            .returning(SLABreach)
        )

        result = await self.session.execute(statement)

        return result.scalar_one_or_none()
