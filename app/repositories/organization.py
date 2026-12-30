"""Repository for organization database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.organization import Organization


class OrganizationRepository:
    """Handle database operations related to organizations."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self,
        organization_id: UUID,
    ) -> Organization | None:
        """Retrieve an organization by its UUID."""

        result = await self.session.execute(
            select(Organization).where(Organization.id == organization_id)
        )

        return result.scalar_one_or_none()

    async def get_by_id_for_update(
        self,
        organization_id: UUID,
    ) -> Organization | None:
        """Retrieve and lock an organization row for update."""

        result = await self.session.execute(
            select(Organization)
            .where(Organization.id == organization_id)
            .with_for_update()
        )

        return result.scalar_one_or_none()

    async def get_by_slug(
        self,
        slug: str,
    ) -> Organization | None:
        """Retrieve an organization by its unique slug."""

        result = await self.session.execute(
            select(Organization).where(Organization.slug == slug)
        )

        return result.scalar_one_or_none()

    async def create(
        self,
        organization: Organization,
    ) -> Organization:
        """Create a new organization in the database."""

        self.session.add(organization)

        await self.session.flush()
        await self.session.refresh(organization)

        return organization

    async def update(
        self,
        organization: Organization,
    ) -> Organization:
        """Persist changes to an existing organization."""

        await self.session.flush()
        await self.session.refresh(organization)

        return organization
