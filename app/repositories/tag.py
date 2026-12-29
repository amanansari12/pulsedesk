"""Repository for tag database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.tag import Tag


class TagRepository:
    """Handle database operations related to tags."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self,
        tag_id: UUID,
        organization_id: UUID,
    ) -> Tag | None:
        """Retrieve a tag by ID within an organization."""

        result = await self.session.execute(
            select(Tag).where(
                Tag.id == tag_id,
                Tag.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def get_by_name(
        self,
        name: str,
        organization_id: UUID,
    ) -> Tag | None:
        """Retrieve a tag by name within an organization."""

        result = await self.session.execute(
            select(Tag).where(
                Tag.name == name,
                Tag.organization_id == organization_id,
            )
        )

        return result.scalar_one_or_none()

    async def create(self, tag: Tag) -> Tag:
        """Create a new organization-specific tag."""

        self.session.add(tag)

        await self.session.flush()
        await self.session.refresh(tag)

        return tag

    async def update(self, tag: Tag) -> Tag:
        """Persist changes to an existing tag."""

        await self.session.flush()
        await self.session.refresh(tag)

        return tag

    async def delete(self, tag: Tag) -> None:
        """Delete a tag from the database."""

        await self.session.delete(tag)
        await self.session.flush()
