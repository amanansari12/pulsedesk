"""Application service for support ticket operations."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import (
    OrganizationRole,
    Ticket,
    TicketEvent,
    TicketPriority,
    TicketStatus,
    WebhookDelivery,
)
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.sla_policy import SLAPolicyRepository
from app.repositories.ticket import TicketRepository
from app.repositories.ticket_event import TicketEventRepository
from app.repositories.webhook_delivery import WebhookDeliveryRepository
from app.repositories.webhook_endpoint import WebhookEndpointRepository
from app.schemas.ticket import TicketCreate, TicketUpdate
from app.services.cache import CacheService
from app.services.dispatcher import JobDispatcher

logger = logging.getLogger(__name__)


class TicketService:
    """Handle ticket creation and related business operations."""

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
        self.sla_policy_repository = SLAPolicyRepository(session)
        self.ticket_repository = TicketRepository(session)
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
        """Retrieve and lock a ticket within an organization."""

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

    async def _create_webhook_deliveries(
        self,
        organization_id: UUID,
        ticket: Ticket,
        ticket_event: TicketEvent,
        event_type: str,
        event_data: dict[str, object] | None = None,
    ) -> list[UUID]:
        """Persist webhook deliveries for all matching active endpoints.

        This method must be called inside the transaction that persists
        the corresponding ticket mutation and ticket event.
        """

        endpoints = await self.webhook_endpoint_repository.get_active_by_event(
            organization_id=organization_id,
            event_type=event_type,
        )

        delivery_ids: list[UUID] = []

        payload: dict[str, object] = {
            "id": str(ticket_event.id),
            "event": event_type,
            "timestamp": ticket_event.created_at.isoformat(),
            "organization_id": str(organization_id),
            "ticket_id": str(ticket.id),
        }

        if event_data is not None:
            payload["data"] = event_data

        for endpoint in endpoints:
            delivery = WebhookDelivery(
                organization_id=organization_id,
                webhook_endpoint_id=endpoint.id,
                ticket_event_id=ticket_event.id,
                payload=payload,
                status="pending",
            )

            delivery = await self.webhook_delivery_repository.create(delivery)
            delivery_ids.append(delivery.id)

        return delivery_ids

    async def _dispatch_webhook_deliveries(
        self,
        delivery_ids: list[UUID],
        ticket_id: UUID,
    ) -> None:
        """Enqueue persisted webhook deliveries after transaction commit.

        Enqueue failures do not fail the business operation.
        The webhook delivery sweeper recovers pending deliveries.
        """

        for delivery_id in delivery_ids:
            try:
                await self.job_dispatcher.enqueue_webhook_delivery(delivery_id)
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
        """Invalidate cached ticket lists after a successful mutation.

        Cache invalidation is best-effort. A Redis failure must not
        cause an already committed ticket operation to fail.
        """

        if self.cache_service is None:
            return

        try:
            await self.cache_service.invalidate_organization(organization_id)
        except Exception:
            logger.exception(
                "Unexpected error while invalidating ticket-list cache "
                "for organization %s.",
                organization_id,
            )

    # ======================================================================
    # TICKET CREATION
    # ======================================================================

    async def create_ticket(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_data: TicketCreate,
    ) -> Ticket:
        """Create a ticket and dispatch its webhook deliveries after commit."""

        delivery_ids: list[UUID] = []

        async with self.session.begin():
            # 1. Verify organization membership.
            membership = await self._get_membership(
                actor_user_id,
                organization_id,
            )

            # 2. Only customers can create support tickets.
            if membership.role != OrganizationRole.CUSTOMER:
                raise ForbiddenError(
                    "Only customers can create support tickets.",
                    code="TICKET_CREATION_FORBIDDEN",
                )

            # 3. Retrieve the organization's SLA policy.
            sla_policy = await self.sla_policy_repository.get_by_priority(
                organization_id=organization_id,
                priority=ticket_data.priority,
            )

            if sla_policy is None:
                raise NotFoundError(
                    "SLA policy not found for the requested priority.",
                    code="SLA_POLICY_NOT_FOUND",
                )

            # 4. Calculate SLA deadlines in UTC.
            now = datetime.now(UTC)

            first_response_due_at = now + timedelta(
                minutes=sla_policy.first_response_minutes,
            )

            resolution_due_at = now + timedelta(
                minutes=sla_policy.resolution_minutes,
            )

            # 5. Create the ticket.
            ticket = Ticket(
                organization_id=organization_id,
                created_by=actor_user_id,
                title=ticket_data.title,
                description=ticket_data.description,
                priority=ticket_data.priority,
                sla_policy_id=sla_policy.id,
                first_response_due_at=first_response_due_at,
                resolution_due_at=resolution_due_at,
                created_at=now,
            )

            ticket = await self.ticket_repository.create(ticket)

            # 6. Create the audit event.
            ticket_event = TicketEvent(
                organization_id=organization_id,
                ticket_id=ticket.id,
                actor_id=actor_user_id,
                event_type="ticket.created",
                event_metadata={},
            )

            ticket_event = await self.ticket_event_repository.create(ticket_event)

            # 7. Persist matching webhook deliveries.
            delivery_ids = await self._create_webhook_deliveries(
                organization_id=organization_id,
                ticket=ticket,
                ticket_event=ticket_event,
                event_type="ticket.created",
            )

        # Transaction has committed.
        await self._invalidate_ticket_list_cache(organization_id)

        # Dispatch jobs after commit.
        await self._dispatch_webhook_deliveries(
            delivery_ids,
            ticket.id,
        )

        return ticket

    # ======================================================================
    # RETRIEVE SINGLE TICKET
    # ======================================================================

    async def get_ticket(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
    ) -> Ticket:
        """Retrieve a ticket while enforcing organization and customer access."""

        membership = await self._get_membership(
            actor_user_id,
            organization_id,
        )

        ticket = await self.ticket_repository.get_by_id(
            ticket_id=ticket_id,
            organization_id=organization_id,
        )

        if ticket is None:
            raise NotFoundError(
                "Ticket not found.",
                code="TICKET_NOT_FOUND",
            )

        # Customers can only access tickets they created.
        if (
            membership.role == OrganizationRole.CUSTOMER
            and ticket.created_by != actor_user_id
        ):
            raise NotFoundError(
                "Ticket not found.",
                code="TICKET_NOT_FOUND",
            )

        return ticket

    # ======================================================================
    # GET TICKET HISTORY
    # ======================================================================

    async def get_ticket_events(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
    ) -> list[TicketEvent]:
        """Retrieve ticket event history with organization and ownership checks."""

        membership = await self._get_membership(
            actor_user_id,
            organization_id,
        )

        ticket = await self.ticket_repository.get_by_id(
            ticket_id=ticket_id,
            organization_id=organization_id,
        )

        if ticket is None:
            raise NotFoundError(
                "Ticket not found.",
                code="TICKET_NOT_FOUND",
            )

        # Customers can only access events for tickets they created.
        if (
            membership.role == OrganizationRole.CUSTOMER
            and ticket.created_by != actor_user_id
        ):
            raise NotFoundError(
                "Ticket not found.",
                code="TICKET_NOT_FOUND",
            )

        return await self.ticket_event_repository.get_by_ticket(
            ticket_id=ticket_id,
            organization_id=organization_id,
        )

    # ======================================================================
    # RETRIEVE PAGINATED TICKETS
    # ======================================================================

    async def get_tickets(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        *,
        status: TicketStatus | None = None,
        priority: TicketPriority | None = None,
        assigned_to: UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        tag: str | None = None,
        search: str | None = None,
        page: int = 1,
        limit: int = 20,
    ) -> tuple[list[Ticket], int]:
        """Retrieve paginated tickets with organization and role visibility."""

        membership = await self._get_membership(
            actor_user_id,
            organization_id,
        )

        # Customers can only see their own tickets.
        created_by: UUID | None = None

        if membership.role == OrganizationRole.CUSTOMER:
            created_by = actor_user_id

        tickets, total = await self.ticket_repository.get_all(
            organization_id=organization_id,
            created_by=created_by,
            status=status,
            priority=priority,
            assigned_to=assigned_to,
            created_from=created_from,
            created_to=created_to,
            tag=tag,
            search=search,
            page=page,
            limit=limit,
        )

        return tickets, total

    # ======================================================================
    # UPDATE TICKET
    # ======================================================================

    async def update_ticket(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
        ticket_data: TicketUpdate,
    ) -> Ticket:
        """Update ticket information and dispatch webhooks after commit."""

        delivery_ids: list[UUID] = []

        async with self.session.begin():
            # 1. Verify membership.
            membership = await self._get_membership(
                actor_user_id,
                organization_id,
            )

            if membership.role not in (
                OrganizationRole.AGENT,
                OrganizationRole.ADMIN,
            ):
                raise ForbiddenError(
                    "You do not have permission to update tickets.",
                    code="TICKET_UPDATE_FORBIDDEN",
                )

            # 2. Retrieve and lock ticket.
            ticket = await self._get_ticket_for_update(
                ticket_id,
                organization_id,
            )

            # 3. Extract explicitly provided fields.
            update_data = ticket_data.model_dump(
                exclude_unset=True,
                exclude_none=True,
            )

            if not update_data:
                return ticket

            # 4. Check priority change.
            priority_changed = (
                "priority" in update_data and update_data["priority"] != ticket.priority
            )

            # 5. Recalculate SLA deadlines if priority changes.
            if priority_changed:
                new_priority = update_data["priority"]

                sla_policy = await self.sla_policy_repository.get_by_priority(
                    organization_id=organization_id,
                    priority=new_priority,
                )

                if sla_policy is None:
                    raise NotFoundError(
                        "SLA policy not found for the requested priority.",
                        code="SLA_POLICY_NOT_FOUND",
                    )

                ticket.sla_policy_id = sla_policy.id

                ticket.first_response_due_at = ticket.created_at + timedelta(
                    minutes=sla_policy.first_response_minutes,
                )

                ticket.resolution_due_at = ticket.created_at + timedelta(
                    minutes=sla_policy.resolution_minutes,
                )

            # 6. Apply changes and build audit metadata.
            changed_fields: dict[str, dict[str, str | None]] = {}

            for field, new_value in update_data.items():
                old_value = getattr(ticket, field)

                if old_value == new_value:
                    continue

                if field == "priority":
                    changed_fields[field] = {
                        "old": old_value.value,
                        "new": new_value.value,
                    }
                else:
                    changed_fields[field] = {
                        "old": old_value,
                        "new": new_value,
                    }

                setattr(ticket, field, new_value)

            if not changed_fields:
                return ticket

            # 7. Persist ticket changes.
            ticket = await self.ticket_repository.update(ticket)

            # 8. Create audit event.
            event_type = (
                "ticket.priority_changed" if priority_changed else "ticket.updated"
            )

            ticket_event = TicketEvent(
                organization_id=organization_id,
                ticket_id=ticket.id,
                actor_id=actor_user_id,
                event_type=event_type,
                event_metadata={
                    "changes": changed_fields,
                },
            )

            ticket_event = await self.ticket_event_repository.create(ticket_event)

            # 9. Create webhook deliveries.
            delivery_ids = await self._create_webhook_deliveries(
                organization_id=organization_id,
                ticket=ticket,
                ticket_event=ticket_event,
                event_type=event_type,
                event_data={
                    "changes": changed_fields,
                },
            )

        # Transaction has committed.
        await self._invalidate_ticket_list_cache(organization_id)

        # Dispatch only after commit.
        await self._dispatch_webhook_deliveries(
            delivery_ids,
            ticket.id,
        )

        return ticket

    # ======================================================================
    # CHANGE TICKET STATUS
    # ======================================================================

    async def change_ticket_status(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
        new_status: TicketStatus,
    ) -> Ticket:
        """Change ticket status while enforcing lifecycle rules."""

        delivery_ids: list[UUID] = []

        async with self.session.begin():
            # 1. Verify membership.
            membership = await self._get_membership(
                actor_user_id,
                organization_id,
            )

            if membership.role not in (
                OrganizationRole.AGENT,
                OrganizationRole.ADMIN,
            ):
                raise ForbiddenError(
                    "You do not have permission to change ticket status.",
                    code="TICKET_STATUS_UPDATE_FORBIDDEN",
                )

            # 2. Retrieve and lock ticket.
            ticket = await self._get_ticket_for_update(
                ticket_id,
                organization_id,
            )

            current_status = ticket.status

            if current_status == new_status:
                return ticket

            # 3. Define permitted transitions.
            allowed_transitions: dict[
                TicketStatus,
                set[TicketStatus],
            ] = {
                TicketStatus.OPEN: {
                    TicketStatus.IN_PROGRESS,
                    TicketStatus.RESOLVED,
                },
                TicketStatus.IN_PROGRESS: {
                    TicketStatus.WAITING_FOR_CUSTOMER,
                    TicketStatus.RESOLVED,
                    TicketStatus.OPEN,
                },
                TicketStatus.WAITING_FOR_CUSTOMER: {
                    TicketStatus.IN_PROGRESS,
                    TicketStatus.RESOLVED,
                },
                TicketStatus.RESOLVED: {
                    TicketStatus.CLOSED,
                    TicketStatus.IN_PROGRESS,
                },
                TicketStatus.CLOSED: set(),
            }

            # 4. Admin-only reopening of closed tickets.
            is_admin_reopening_closed_ticket = (
                current_status == TicketStatus.CLOSED
                and new_status == TicketStatus.IN_PROGRESS
                and membership.role == OrganizationRole.ADMIN
            )

            is_allowed = (
                new_status in allowed_transitions[current_status]
                or is_admin_reopening_closed_ticket
            )

            if not is_allowed:
                raise ConflictError(
                    (
                        f"Cannot transition ticket from "
                        f"{current_status.value} to {new_status.value}."
                    ),
                    code="INVALID_TICKET_STATUS_TRANSITION",
                )

            # 5. Determine whether the ticket is reopening.
            is_reopening = (
                current_status == TicketStatus.RESOLVED
                and new_status == TicketStatus.IN_PROGRESS
            ) or is_admin_reopening_closed_ticket

            # 6. Update resolution timestamp.
            if new_status == TicketStatus.RESOLVED:
                ticket.resolved_at = datetime.now(UTC)
            elif is_reopening:
                ticket.resolved_at = None

            ticket.status = new_status

            if is_reopening:
                event_type = "ticket.reopened"
            elif new_status == TicketStatus.RESOLVED:
                event_type = "ticket.resolved"
            else:
                event_type = "ticket.status_changed"

            # 7. Persist changes.
            ticket = await self.ticket_repository.update(ticket)

            # 8. Create audit event.
            event_data: dict[str, object] = {
                "old_status": current_status.value,
                "new_status": new_status.value,
            }

            ticket_event = TicketEvent(
                organization_id=organization_id,
                ticket_id=ticket.id,
                actor_id=actor_user_id,
                event_type=event_type,
                event_metadata=event_data,
            )

            ticket_event = await self.ticket_event_repository.create(ticket_event)

            # 9. Create webhook deliveries.
            delivery_ids = await self._create_webhook_deliveries(
                organization_id=organization_id,
                ticket=ticket,
                ticket_event=ticket_event,
                event_type=event_type,
                event_data=event_data,
            )

        # Transaction has committed.
        await self._invalidate_ticket_list_cache(organization_id)

        # Dispatch after commit.
        await self._dispatch_webhook_deliveries(
            delivery_ids,
            ticket.id,
        )

        return ticket

    # ======================================================================
    # ASSIGN / UNASSIGN TICKET
    # ======================================================================

    async def assign_ticket(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
        assignee_user_id: UUID | None,
    ) -> Ticket:
        """Assign or unassign a ticket within an organization.

        Only agents and administrators can manage ticket assignments.
        An assignee must be an agent or administrator in the same
        organization. Passing None removes the current assignment.
        """

        delivery_ids: list[UUID] = []

        async with self.session.begin():
            # 1. Verify actor membership.
            membership = await self._get_membership(
                actor_user_id,
                organization_id,
            )

            if membership.role not in (
                OrganizationRole.AGENT,
                OrganizationRole.ADMIN,
            ):
                raise ForbiddenError(
                    "You do not have permission to assign tickets.",
                    code="TICKET_ASSIGNMENT_FORBIDDEN",
                )

            # 2. Retrieve and lock ticket.
            ticket = await self._get_ticket_for_update(
                ticket_id,
                organization_id,
            )

            # 3. Validate assignee membership and role.
            if assignee_user_id is not None:
                assignee_membership = (
                    await self.membership_repository.get_by_user_and_organization(
                        user_id=assignee_user_id,
                        organization_id=organization_id,
                    )
                )

                if assignee_membership is None:
                    raise NotFoundError(
                        "Assignee not found in this organization.",
                        code="ASSIGNEE_NOT_FOUND",
                    )

                if assignee_membership.role not in (
                    OrganizationRole.AGENT,
                    OrganizationRole.ADMIN,
                ):
                    raise ConflictError(
                        "Tickets can only be assigned to agents or administrators.",
                        code="INVALID_TICKET_ASSIGNEE",
                    )

            # 4. Avoid unnecessary writes.
            previous_assignee = ticket.assigned_to

            if previous_assignee == assignee_user_id:
                return ticket

            # 5. Update ticket assignment.
            ticket.assigned_to = assignee_user_id

            ticket = await self.ticket_repository.update(ticket)

            # 6. Create audit event.
            ticket_event = TicketEvent(
                organization_id=organization_id,
                ticket_id=ticket.id,
                actor_id=actor_user_id,
                event_type="ticket.assigned",
                event_metadata={
                    "old_assignee_id": (
                        str(previous_assignee)
                        if previous_assignee is not None
                        else None
                    ),
                    "new_assignee_id": (
                        str(assignee_user_id) if assignee_user_id is not None else None
                    ),
                },
            )

            ticket_event = await self.ticket_event_repository.create(ticket_event)

            # 7. Create webhook deliveries.
            delivery_ids = await self._create_webhook_deliveries(
                organization_id=organization_id,
                ticket=ticket,
                ticket_event=ticket_event,
                event_type="ticket.assigned",
                event_data={
                    "old_assignee_id": (
                        str(previous_assignee)
                        if previous_assignee is not None
                        else None
                    ),
                    "new_assignee_id": (
                        str(assignee_user_id) if assignee_user_id is not None else None
                    ),
                },
            )

        # Transaction has committed.
        await self._invalidate_ticket_list_cache(organization_id)

        # Dispatch after commit.
        await self._dispatch_webhook_deliveries(
            delivery_ids,
            ticket.id,
        )

        return ticket

    # ======================================================================
    # SOFT DELETE TICKET
    # ======================================================================

    async def delete_ticket(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        ticket_id: UUID,
    ) -> Ticket:
        """Soft-delete a ticket. Only organization administrators can do so.

        The ticket remains in the database so its audit history and
        related records are preserved.
        """

        delivery_ids: list[UUID] = []

        async with self.session.begin():
            # 1. Verify membership.
            membership = await self._get_membership(
                actor_user_id,
                organization_id,
            )

            if membership.role != OrganizationRole.ADMIN:
                raise ForbiddenError(
                    "Only organization administrators can delete tickets.",
                    code="TICKET_DELETE_FORBIDDEN",
                )

            # 2. Retrieve and lock ticket.
            ticket = await self._get_ticket_for_update(
                ticket_id,
                organization_id,
            )

            # 3. Soft-delete ticket.
            deleted_at = datetime.now(UTC)

            ticket = await self.ticket_repository.soft_delete(
                ticket=ticket,
                deleted_at=deleted_at,
            )

            # 4. Create audit event.
            ticket_event = TicketEvent(
                organization_id=organization_id,
                ticket_id=ticket.id,
                actor_id=actor_user_id,
                event_type="ticket.deleted",
                event_metadata={
                    "deleted_at": deleted_at.isoformat(),
                },
            )

            ticket_event = await self.ticket_event_repository.create(ticket_event)

            # 5. Create webhook deliveries.
            delivery_ids = await self._create_webhook_deliveries(
                organization_id=organization_id,
                ticket=ticket,
                ticket_event=ticket_event,
                event_type="ticket.deleted",
                event_data={
                    "deleted_at": deleted_at.isoformat(),
                },
            )

        # Transaction has committed.
        await self._invalidate_ticket_list_cache(organization_id)

        # Dispatch after commit.
        await self._dispatch_webhook_deliveries(
            delivery_ids,
            ticket.id,
        )

        return ticket
