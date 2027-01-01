"""Application service for ticket comment operations."""

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.db.models import (
    OrganizationRole,
    Ticket,
    TicketComment,
    TicketEvent,
    WebhookDelivery,
)
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.ticket import TicketRepository
from app.repositories.ticket_comment import TicketCommentRepository
from app.repositories.ticket_event import TicketEventRepository
from app.repositories.webhook_delivery import WebhookDeliveryRepository
from app.repositories.webhook_endpoint import WebhookEndpointRepository
from app.schemas.ticket_comment import TicketCommentCreate
from app.services.cache import CacheService
from app.services.dispatcher import JobDispatcher

logger = logging.getLogger(__name__)


class TicketCommentService:
    """Handle ticket comments and related business operations."""

    def __init__(
        self,
        session: AsyncSession,
        job_dispatcher: JobDispatcher,
        cache_service: CacheService | None = None,
    ) -> None:
        self.session = session
        self.job_dispatcher = job_dispatcher
        self.cache_service = cache_service

        self.membership_repository = OrganizationMemberRepository(session)
        self.ticket_repository = TicketRepository(session)
        self.ticket_comment_repository = TicketCommentRepository(session)
        self.ticket_event_repository = TicketEventRepository(session)
        self.webhook_delivery_repository = WebhookDeliveryRepository(session)
        self.webhook_endpoint_repository = WebhookEndpointRepository(session)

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

    async def _get_ticket_for_update(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> Ticket:
        """Retrieve and lock a non-deleted ticket within an organization."""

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

    async def _get_ticket(
        self,
        ticket_id: UUID,
        organization_id: UUID,
    ) -> Ticket:
        """Retrieve a non-deleted ticket within an organization."""

        ticket = await self.ticket_repository.get_by_id(
            ticket_id=ticket_id,
            organization_id=organization_id,
        )

        if ticket is None:
            raise NotFoundError(
                "Ticket not found.",
                code="TICKET_NOT_FOUND",
            )

        return ticket

    async def _create_webhook_deliveries(
        self,
        organization_id: UUID,
        ticket: Ticket,
        ticket_event: TicketEvent,
    ) -> list[UUID]:
        """Persist matching webhook deliveries inside the transaction."""

        event_type = "ticket.comment_added"

        endpoints = await self.webhook_endpoint_repository.get_active_by_event(
            organization_id=organization_id,
            event_type=event_type,
        )

        payload: dict[str, object] = {
            "id": str(ticket_event.id),
            "event": event_type,
            "timestamp": ticket_event.created_at.isoformat(),
            "organization_id": str(organization_id),
            "ticket_id": str(ticket.id),
            "data": ticket_event.event_metadata,
        }

        delivery_ids: list[UUID] = []

        for endpoint in endpoints:
            delivery = WebhookDelivery(
                organization_id=organization_id,
                webhook_endpoint_id=endpoint.id,
                ticket_event_id=ticket_event.id,
                payload=payload,
                status="pending",
            )

            delivery = await self.webhook_delivery_repository.create(
                delivery,
            )

            delivery_ids.append(delivery.id)

        return delivery_ids

    async def _dispatch_webhook_deliveries(
        self,
        delivery_ids: list[UUID],
        ticket_id: UUID,
    ) -> None:
        """Dispatch webhook jobs after the database transaction commits.

        Enqueue failures are logged but do not fail the comment operation.
        The webhook delivery sweeper will recover pending deliveries.
        """

        for delivery_id in delivery_ids:
            try:
                await self.job_dispatcher.enqueue_webhook_delivery(
                    delivery_id,
                )
            except Exception:
                logger.exception(
                    "Failed to enqueue webhook delivery %s for ticket %s. "
                    "The delivery remains persisted and will be recovered "
                    "by the webhook delivery sweeper.",
                    delivery_id,
                    ticket_id,
                )

    async def _invalidate_ticket_list_cache(
        self,
        organization_id: UUID,
    ) -> None:
        """Invalidate cached ticket lists after a comment is created.

        Cache invalidation is best-effort. A Redis failure must not
        cause an already committed comment operation to fail.
        """

        if self.cache_service is None:
            return

        try:
            await self.cache_service.invalidate_organization(organization_id)
        except Exception:
            logger.exception(
                "Unexpected error while invalidating ticket-list cache "
                "for organization %s after comment creation.",
                organization_id,
            )

    # ======================================================================
    # ADD COMMENT
    # ======================================================================

    async def add_comment(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
        comment_data: TicketCommentCreate,
    ) -> TicketComment:
        """Add a comment to a ticket.

        Customers can comment only on their own tickets.
        Agents and administrators can comment on any ticket
        within their organization.

        The first-response SLA timestamp is set when an agent
        or administrator comments for the first time.

        A ticket.comment_added event and matching webhook
        delivery records are persisted in the same transaction.
        Webhook jobs are dispatched only after commit.
        """

        delivery_ids: list[UUID] = []

        async with self.session.begin():
            # 1. Verify organization membership.
            membership = await self._get_membership(
                actor_user_id=actor_user_id,
                organization_id=organization_id,
            )

            # 2. Retrieve and lock the ticket.
            ticket = await self._get_ticket_for_update(
                ticket_id=ticket_id,
                organization_id=organization_id,
            )

            # 3. Customers can only comment on their own tickets.
            if (
                membership.role == OrganizationRole.CUSTOMER
                and ticket.created_by != actor_user_id
            ):
                raise NotFoundError(
                    "Ticket not found.",
                    code="TICKET_NOT_FOUND",
                )

            # 4. Create the ticket comment.
            comment = TicketComment(
                organization_id=organization_id,
                ticket_id=ticket.id,
                author_id=actor_user_id,
                body=comment_data.body,
            )

            comment = await self.ticket_comment_repository.create(
                comment,
            )

            # 5. Set the first-response timestamp only once.
            if (
                membership.role in (OrganizationRole.AGENT, OrganizationRole.ADMIN)
                and ticket.first_response_at is None
            ):
                ticket.first_response_at = datetime.now(UTC)

                ticket = await self.ticket_repository.update(ticket)

            # 6. Create the ticket audit event.
            ticket_event = TicketEvent(
                organization_id=organization_id,
                ticket_id=ticket.id,
                actor_id=actor_user_id,
                event_type="ticket.comment_added",
                event_metadata={
                    "comment_id": str(comment.id),
                    "author_id": str(actor_user_id),
                },
            )

            ticket_event = await self.ticket_event_repository.create(
                ticket_event,
            )

            # 7. Persist matching webhook delivery records.
            delivery_ids = await self._create_webhook_deliveries(
                organization_id=organization_id,
                ticket=ticket,
                ticket_event=ticket_event,
            )

        # 8. Transaction has committed.
        # Invalidate cached ticket lists because comments participate
        # in PostgreSQL full-text ticket search.
        await self._invalidate_ticket_list_cache(organization_id)

        # 9. Dispatch webhook jobs after commit.
        await self._dispatch_webhook_deliveries(
            delivery_ids=delivery_ids,
            ticket_id=ticket.id,
        )

        return comment

        return comment

    # ======================================================================
    # GET TICKET COMMENTS
    # ======================================================================

    async def get_comments(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
    ) -> list[TicketComment]:
        """Retrieve all comments belonging to a ticket.

        Customers can only retrieve comments belonging to
        their own tickets.

        Agents and administrators can retrieve comments
        belonging to any ticket in their organization.
        """

        # 1. Verify organization membership.
        membership = await self._get_membership(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
        )

        # 2. Retrieve the ticket within the organization.
        ticket = await self._get_ticket(
            ticket_id=ticket_id,
            organization_id=organization_id,
        )

        # 3. Enforce customer ticket ownership.
        if (
            membership.role == OrganizationRole.CUSTOMER
            and ticket.created_by != actor_user_id
        ):
            raise NotFoundError(
                "Ticket not found.",
                code="TICKET_NOT_FOUND",
            )

        # 4. Retrieve comments scoped to the organization.
        return await self.ticket_comment_repository.get_all_by_ticket(
            ticket_id=ticket_id,
            organization_id=organization_id,
        )
