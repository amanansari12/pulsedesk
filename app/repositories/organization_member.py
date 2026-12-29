"""Repository for organization membership database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.organization_member import OrganizationMember


class OrganizationMemberRepository:
    """Handle database operations related to organization memberships."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self,
        membership_id: UUID,
    ) -> OrganizationMember | None:
        """Retrieve a membership using its UUID."""

        result = await self.session.execute(
            select(OrganizationMember).where(OrganizationMember.id == membership_id)
        )

        return result.scalar_one_or_none()

    async def get_by_user_and_organization(
        self,
        user_id: UUID,
        organization_id: UUID,
    ) -> OrganizationMember | None:
        """Retrieve a user's membership in a specific organization.

        Both identifiers are required because a user can belong to
        multiple organizations with different roles.
        """

        result = await self.session.execute(
            select(OrganizationMember).where(
                OrganizationMember.user_id == user_id,
                OrganizationMember.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def get_all_by_organization(
        self,
        organization_id: UUID,
    ) -> list[OrganizationMember]:
        """Retrieve all memberships belonging to an organization."""

        result = await self.session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id
            )
        )

        return list(result.scalars().all())

    async def get_all_by_user(
        self,
        user_id: UUID,
    ) -> list[OrganizationMember]:
        """Retrieve all organization memberships belonging to a user."""

        result = await self.session.execute(
            select(OrganizationMember).where(OrganizationMember.user_id == user_id)
        )

        return list(result.scalars().all())

    async def create(
        self,
        membership: OrganizationMember,
    ) -> OrganizationMember:
        """Create a new organization membership."""

        self.session.add(membership)

        await self.session.flush()
        await self.session.refresh(membership)

        return membership

    async def update(
        self,
        membership: OrganizationMember,
    ) -> OrganizationMember:
        """Persist changes to an existing organization membership."""

        await self.session.flush()
        await self.session.refresh(membership)

        return membership

    async def delete(
        self,
        membership: OrganizationMember,
    ) -> None:
        """Delete an organization membership from the database."""

        await self.session.delete(membership)
        await self.session.flush()
