"""Application service for SLA policy operations."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, NotFoundError
from app.db.models.organization_member import OrganizationMember, OrganizationRole
from app.db.models.sla_policy import SLAPolicy
from app.db.models.ticket import TicketPriority
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.sla_policy import SLAPolicyRepository
from app.schemas.sla_policy import SLAPolicyUpdate


class SLAService:
    """Handle organization SLA policy retrieval and management."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.sla_policy_repository = SLAPolicyRepository(session)
        self.membership_repository = OrganizationMemberRepository(session)

    async def _get_membership(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ) -> OrganizationMember:
        """Retrieve the caller's membership within an organization."""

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
        """Retrieve the caller's membership and require ADMIN privileges."""

        membership = await self._get_membership(
            actor_user_id,
            organization_id,
        )

        if membership.role != OrganizationRole.ADMIN:
            raise ForbiddenError(
                "Only organization administrators can manage SLA policies.",
                code="ADMIN_REQUIRED",
            )

        return membership

    async def get_sla_policies(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ) -> list[SLAPolicy]:
        """Retrieve all SLA policies belonging to an organization.

        Any organization member can view the organization's SLA policies.
        """

        await self._get_membership(
            actor_user_id,
            organization_id,
        )

        return await self.sla_policy_repository.get_all(
            organization_id,
        )

    async def get_sla_policy(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        priority: TicketPriority,
    ) -> SLAPolicy:
        """Retrieve an organization's SLA policy for a given priority."""

        await self._get_membership(
            actor_user_id,
            organization_id,
        )

        policy = await self.sla_policy_repository.get_by_priority(
            organization_id=organization_id,
            priority=priority,
        )

        if policy is None:
            raise NotFoundError(
                "SLA policy not found.",
                code="SLA_POLICY_NOT_FOUND",
            )

        return policy

    async def update_sla_policy(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        priority: TicketPriority,
        policy_data: SLAPolicyUpdate,
    ) -> SLAPolicy:
        """Update an organization's SLA policy.

        Only organization administrators can update SLA policies.
        The policy is locked during the update to prevent concurrent
        modifications from overwriting each other.
        """

        async with self.session.begin():
            # 1. Verify that the caller is an organization administrator.
            await self._get_admin_membership(
                actor_user_id,
                organization_id,
            )

            # 2. Retrieve and lock the requested policy.
            policy = await self.sla_policy_repository.get_by_priority_for_update(
                organization_id=organization_id,
                priority=priority,
            )

            if policy is None:
                raise NotFoundError(
                    "SLA policy not found for the requested priority.",
                    code="SLA_POLICY_NOT_FOUND",
                )

            # 4. Apply the supplied changes.
            if policy_data.first_response_minutes is not None:
                policy.first_response_minutes = policy_data.first_response_minutes

            if policy_data.resolution_minutes is not None:
                policy.resolution_minutes = policy_data.resolution_minutes

            # 5. Persist the changes.
            policy = await self.sla_policy_repository.update(
                policy,
            )

            return policy
