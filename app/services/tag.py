"""Application service for organization-specific tag operations."""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import OrganizationRole, Tag
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.tag import TagRepository
from app.schemas.tag import TagCreate


class TagService:
    """Handle organization-specific tag creation and retrieval."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

        self.membership_repository = OrganizationMemberRepository(session)
        self.tag_repository = TagRepository(session)

    # ======================================================================
    # PRIVATE HELPERS
    # ======================================================================

    async def _get_membership(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ):
        """Retrieve the actor's membership within an organization."""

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

    async def _get_tag(
        self,
        tag_id: UUID,
        organization_id: UUID,
    ) -> Tag:
        """Retrieve a tag within the specified organization."""

        tag = await self.tag_repository.get_by_id(
            tag_id=tag_id,
            organization_id=organization_id,
        )

        if tag is None:
            raise NotFoundError(
                "Tag not found.",
                code="TAG_NOT_FOUND",
            )

        return tag

    # ======================================================================
    # CREATE TAG
    # ======================================================================

    async def create_tag(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        tag_data: TagCreate,
    ) -> Tag:
        """Create a tag within an organization.

        Only agents and administrators can create tags.

        Tag names must be unique within an organization.
        Different organizations can use the same tag name.
        """

        try:
            async with self.session.begin():
                # 1. Verify organization membership.
                membership = await self._get_membership(
                    actor_user_id=actor_user_id,
                    organization_id=organization_id,
                )

                # 2. Only agents and administrators can create tags.
                if membership.role not in (
                    OrganizationRole.AGENT,
                    OrganizationRole.ADMIN,
                ):
                    raise ForbiddenError(
                        "You do not have permission to create tags.",
                        code="TAG_CREATION_FORBIDDEN",
                    )

                # 3. Check whether the tag already exists.
                existing_tag = await self.tag_repository.get_by_name(
                    name=tag_data.name,
                    organization_id=organization_id,
                )

                if existing_tag is not None:
                    raise ConflictError(
                        "A tag with this name already exists in the organization.",
                        code="TAG_ALREADY_EXISTS",
                    )

                # 4. Create the organization-specific tag.
                tag = Tag(
                    organization_id=organization_id,
                    name=tag_data.name,
                )

                tag = await self.tag_repository.create(tag)

            return tag

        except IntegrityError as exc:
            # Handles concurrent attempts to create the same tag.
            raise ConflictError(
                "A tag with this name already exists in the organization.",
                code="TAG_ALREADY_EXISTS",
            ) from exc

    # ======================================================================
    # GET TAG
    # ======================================================================

    async def get_tag(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        tag_id: UUID,
    ) -> Tag:
        """Retrieve a tag after verifying organization membership."""

        # 1. Verify organization membership.
        await self._get_membership(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
        )

        # 2. Retrieve the tag within the organization.
        return await self._get_tag(
            tag_id=tag_id,
            organization_id=organization_id,
        )
