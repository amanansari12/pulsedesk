"""Application service for ticket-tag association operations."""

import logging
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import OrganizationRole, Tag, Ticket, TicketTag
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.tag import TagRepository
from app.repositories.ticket import TicketRepository
from app.repositories.ticket_tag import TicketTagRepository
from app.schemas.tag import TagCreate
from app.services.cache import CacheService

logger = logging.getLogger(__name__)


class TicketTagService:
    """Manage tag associations for tickets within an organization."""

    def __init__(
        self,
        session: AsyncSession,
        cache_service: CacheService | None = None,
    ) -> None:
        """Initialize the service and its required repositories."""

        self.session = session
        self.cache_service = cache_service

        self.membership_repository = OrganizationMemberRepository(session)
        self.ticket_repository = TicketRepository(session)
        self.tag_repository = TagRepository(session)
        self.ticket_tag_repository = TicketTagRepository(session)

    # ======================================================================
    # PRIVATE HELPERS
    # ======================================================================

    async def _get_membership(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ):
        """Retrieve the actor's membership within an organization.

        A missing membership is treated as an inaccessible organization.
        This prevents users from discovering organizations they do not
        belong to.
        """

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

    async def _verify_tag_management_permission(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ) -> None:
        """Verify that the actor can manage ticket tags.

        Only agents and administrators can add or remove ticket tags.
        Customers are not permitted to manage ticket tags.
        """

        membership = await self._get_membership(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
        )

        if membership.role not in (
            OrganizationRole.AGENT,
            OrganizationRole.ADMIN,
        ):
            raise ForbiddenError(
                "You do not have permission to manage ticket tags.",
                code="TICKET_TAG_MANAGEMENT_FORBIDDEN",
            )

    async def _get_ticket_for_update(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> Ticket:
        """Retrieve and lock a non-deleted ticket within an organization.

        The row lock prevents concurrent ticket mutations from operating
        on the same ticket simultaneously.
        """

        ticket = await self.ticket_repository.get_by_id_for_update(
            ticket_id=ticket_id,
            organization_id=organization_id,
        )

        if ticket is None:
            raise NotFoundError(
                "Ticket not found.",
                code="TICKET_NOT_FOUND",
            )

        return ticket

    async def _get_or_create_tag(
        self,
        organization_id: UUID,
        tag_data: TagCreate,
    ) -> Tag:
        """Retrieve an existing organization tag or create a new one.

        Tag names are unique within an organization. Existing tags are
        reused instead of creating duplicate tag records.

        This method must be called inside the transaction used by the
        ticket-tag association operation.
        """

        # First check whether this organization already has the tag.
        tag = await self.tag_repository.get_by_name(
            name=tag_data.name,
            organization_id=organization_id,
        )

        if tag is not None:
            return tag

        # Create the tag when no matching tag exists.
        tag = Tag(
            organization_id=organization_id,
            name=tag_data.name,
        )

        return await self.tag_repository.create(tag)

    async def _invalidate_ticket_list_cache(
        self,
        organization_id: UUID,
    ) -> None:
        """Invalidate cached ticket lists after a tag association changes.

        Cache invalidation is best-effort. A Redis failure must not
        cause an already committed tag operation to fail.
        """

        if self.cache_service is None:
            return

        try:
            await self.cache_service.invalidate_organization(organization_id)
        except Exception:
            logger.exception(
                "Unexpected error while invalidating ticket-list cache "
                "for organization %s after tag association change.",
                organization_id,
            )

    # ======================================================================
    # ADD TAG TO TICKET
    # ======================================================================

    async def add_tag(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
        tag_data: TagCreate,
    ) -> TicketTag:
        """Add an organization tag to a ticket.

        Only agents and administrators can add tags.

        If the tag does not exist in the organization, it is created.
        If it already exists, the existing tag is reused.

        If the ticket already has the tag, the existing association
        is returned without creating a duplicate.

        The tag creation and ticket-tag association are persisted
        within the same database transaction.
        """

        try:
            async with self.session.begin():
                # 1. Verify the actor's organization membership and role.
                await self._verify_tag_management_permission(
                    actor_user_id=actor_user_id,
                    organization_id=organization_id,
                )

                # 2. Retrieve and lock the ticket.
                ticket = await self._get_ticket_for_update(
                    ticket_id=ticket_id,
                    organization_id=organization_id,
                )

                # 3. Find the organization tag or create it if missing.
                tag = await self._get_or_create_tag(
                    organization_id=organization_id,
                    tag_data=tag_data,
                )

                # 4. Check whether the association already exists.
                existing_association = (
                    await self.ticket_tag_repository.get_by_ticket_and_tag(
                        ticket_id=ticket.id,
                        tag_id=tag.id,
                        organization_id=organization_id,
                    )
                )

                if existing_association is not None:
                    return existing_association

                # 5. Create the ticket-tag association.
                ticket_tag = TicketTag(
                    organization_id=organization_id,
                    ticket_id=ticket.id,
                    tag_id=tag.id,
                )

                ticket_tag = await self.ticket_tag_repository.create(
                    ticket_tag,
                )

            # The transaction has committed successfully.
            await self._invalidate_ticket_list_cache(organization_id)

            return ticket_tag

        except IntegrityError as exc:
            # The database constraints protect against concurrent attempts
            # to create the same tag or ticket-tag association.
            raise ConflictError(
                "The tag association conflicts with existing data.",
                code="TICKET_TAG_CONFLICT",
            ) from exc

    # ======================================================================
    # REMOVE TAG FROM TICKET
    # ======================================================================

    async def remove_tag(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
        tag_id: UUID,
    ) -> None:
        """Remove a tag association from a ticket.

        Only agents and administrators can remove ticket tags.

        This operation deletes the association from ticket_tags.
        It does not delete the tag from the organization, because
        that tag may be associated with other tickets.

        Both the ticket and association are scoped by organization_id
        to prevent cross-tenant access.
        """

        async with self.session.begin():
            # 1. Verify the actor's organization membership and role.
            await self._verify_tag_management_permission(
                actor_user_id=actor_user_id,
                organization_id=organization_id,
            )

            # 2. Retrieve and lock the ticket.
            ticket = await self._get_ticket_for_update(
                ticket_id=ticket_id,
                organization_id=organization_id,
            )

            # 3. Find the association within this ticket and organization.
            ticket_tag = await self.ticket_tag_repository.get_by_ticket_and_tag(
                ticket_id=ticket.id,
                tag_id=tag_id,
                organization_id=organization_id,
            )

            if ticket_tag is None:
                raise NotFoundError(
                    "Tag association not found for this ticket.",
                    code="TICKET_TAG_NOT_FOUND",
                )

            # 4. Delete only the association.
            await self.ticket_tag_repository.delete(ticket_tag)

        # The transaction has committed successfully.
        await self._invalidate_ticket_list_cache(organization_id)
