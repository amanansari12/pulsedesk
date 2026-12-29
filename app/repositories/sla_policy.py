"""Repository for SLA policy database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.sla_policy import SLAPolicy
from app.db.models.ticket import TicketPriority


class SLAPolicyRepository:
    """Handle database operations related to SLA policies."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self,
        policy_id: UUID,
        organization_id: UUID,
    ) -> SLAPolicy | None:
        """Retrieve an SLA policy by ID within an organization."""

        result = await self.session.execute(
            select(SLAPolicy).where(
                SLAPolicy.id == policy_id,
                SLAPolicy.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def get_by_priority(
        self,
        organization_id: UUID,
        priority: TicketPriority,
    ) -> SLAPolicy | None:
        """Retrieve an organization's SLA policy by ticket priority."""

        result = await self.session.execute(
            select(SLAPolicy).where(
                SLAPolicy.organization_id == organization_id,
                SLAPolicy.priority == priority,
            )
        )

        return result.scalar_one_or_none()

    async def get_by_priority_for_update(
        self,
        organization_id: UUID,
        priority: TicketPriority,
    ) -> SLAPolicy | None:
        """Retrieve and lock an SLA policy before modification."""

        result = await self.session.execute(
            select(SLAPolicy)
            .where(
                SLAPolicy.organization_id == organization_id,
                SLAPolicy.priority == priority,
            )
            .with_for_update()
        )

        return result.scalar_one_or_none()

    async def get_all(
        self,
        organization_id: UUID,
    ) -> list[SLAPolicy]:
        """Retrieve all SLA policies belonging to an organization."""

        result = await self.session.execute(
            select(SLAPolicy)
            .where(SLAPolicy.organization_id == organization_id)
            .order_by(SLAPolicy.priority)
        )

        return list(result.scalars().all())

    async def create(
        self,
        policy: SLAPolicy,
    ) -> SLAPolicy:
        """Create a new SLA policy."""

        self.session.add(policy)

        await self.session.flush()
        await self.session.refresh(policy)

        return policy

    async def update(
        self,
        policy: SLAPolicy,
    ) -> SLAPolicy:
        """Persist changes to an existing SLA policy."""

        await self.session.flush()
        await self.session.refresh(policy)

        return policy
