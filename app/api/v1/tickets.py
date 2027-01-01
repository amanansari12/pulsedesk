"""
Ticket API endpoints.

This module exposes HTTP endpoints for:
- Creating tickets.
- Listing tickets with filtering, search and pagination.
- Retrieving individual tickets.
- Updating ticket information and status.
- Assigning tickets.
- Soft-deleting tickets.
- Retrieving ticket event history.

All business logic is delegated to TicketService.
"""

from datetime import datetime
from math import ceil
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_active_user
from app.db.models import TicketPriority, TicketStatus, User
from app.db.session import get_db_session
from app.schemas.ticket import (
    TicketAssignmentRequest,
    TicketCreate,
    TicketListResponse,
    TicketPatchRequest,
    TicketResponse,
    TicketUpdate,
)
from app.schemas.ticket_event import TicketEventResponse
from app.services.ticket import TicketService
from app.workers.dispatcher import TaskiqJobDispatcher

# ---------------------------------------------------------
# Router and shared dependencies
# ---------------------------------------------------------

router = APIRouter()


DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]

CurrentActiveUser = Annotated[
    User,
    Depends(get_current_active_user),
]


# ---------------------------------------------------------
# Ticket creation
# ---------------------------------------------------------


@router.post(
    "/{organization_id}/tickets",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_ticket(
    organization_id: UUID,
    ticket_data: TicketCreate,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> TicketResponse:
    """
    Create a new support ticket.

    The service verifies organization membership and the
    caller's role, calculates SLA deadlines, creates the
    ticket event and persists matching webhook deliveries.

    Webhook jobs are dispatched after the database transaction
    commits.

    Args:
        organization_id: Organization that owns the ticket.
        ticket_data: Ticket title, description and priority.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        TicketResponse: Newly created ticket.

    Raises:
        NotFoundError: If the organization is inaccessible
            or the required SLA policy does not exist.
        ForbiddenError: If the user's role cannot create tickets.
    """

    # Initialize the ticket service.
    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    # Delegate ticket creation and all related business logic.
    ticket = await ticket_service.create_ticket(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_data=ticket_data,
    )

    # Convert the SQLAlchemy model into its response schema.
    return TicketResponse.model_validate(ticket)


# ---------------------------------------------------------
# List tickets
# ---------------------------------------------------------


@router.get(
    "/{organization_id}/tickets",
    response_model=TicketListResponse,
    status_code=status.HTTP_200_OK,
)
async def get_tickets(
    organization_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
    ticket_status: Annotated[
        TicketStatus | None,
        Query(alias="status"),
    ] = None,
    priority: TicketPriority | None = None,
    assigned_to: UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    tag: str | None = None,
    q: Annotated[
        str | None,
        Query(min_length=1, max_length=200),
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> TicketListResponse:
    """
    Retrieve organization tickets with filtering and pagination.

    Supported filters:
    - status
    - priority
    - assigned_to
    - created_from
    - created_to
    - tag
    - q (full-text search)

    Customers can only see their own tickets.
    Agents and administrators can see all organization tickets.

    Args:
        organization_id: Organization being queried.
        current_user: Authenticated and active user.
        session: Asynchronous database session.
        ticket_status: Optional ticket status filter.
        priority: Optional priority filter.
        assigned_to: Optional assignee filter.
        created_from: Optional starting creation timestamp.
        created_to: Optional ending creation timestamp.
        tag: Optional tag-name filter.
        q: Optional PostgreSQL full-text search query.
        page: Requested page number.
        limit: Number of tickets per page.

    Returns:
        TicketListResponse: Paginated ticket collection.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    # Retrieve the filtered tickets and total matching count.
    tickets, total = await ticket_service.get_tickets(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        status=ticket_status,
        priority=priority,
        assigned_to=assigned_to,
        created_from=created_from,
        created_to=created_to,
        tag=tag,
        search=q,
        page=page,
        limit=limit,
    )

    # Calculate how many pages are needed for all matching tickets.
    total_pages = ceil(total / limit) if total else 0

    return TicketListResponse(
        items=[TicketResponse.model_validate(ticket) for ticket in tickets],
        total=total,
        page=page,
        limit=limit,
        pages=total_pages,
    )


# ---------------------------------------------------------
# Retrieve an individual ticket
# ---------------------------------------------------------


@router.get(
    "/{organization_id}/tickets/{ticket_id}",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
)
async def get_ticket(
    organization_id: UUID,
    ticket_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> TicketResponse:
    """
    Retrieve a specific ticket.

    The service checks organization membership and ensures
    customers can only access tickets they created.

    Args:
        organization_id: Organization owning the ticket.
        ticket_id: UUID of the requested ticket.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        TicketResponse: Requested ticket.

    Raises:
        NotFoundError: If the ticket does not exist,
            belongs to another organization, or is not
            visible to the current customer.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    ticket = await ticket_service.get_ticket(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
    )

    return TicketResponse.model_validate(ticket)


# ---------------------------------------------------------
# Update ticket
# ---------------------------------------------------------


@router.patch(
    "/{organization_id}/tickets/{ticket_id}",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
)
async def update_ticket(
    organization_id: UUID,
    ticket_id: UUID,
    ticket_data: TicketPatchRequest,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> TicketResponse:
    """
    Partially update a ticket.

    The endpoint supports two types of operations:

    1. Update title, description or priority.
    2. Change ticket status.

    Status changes use change_ticket_status(), which
    validates the permitted ticket lifecycle transitions.

    Other updates use update_ticket().

    The request schema prevents both operations from being
    submitted together, ensuring that one service transaction
    handles each request.

    Args:
        organization_id: Organization owning the ticket.
        ticket_id: Ticket being updated.
        ticket_data: Fields to update.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        TicketResponse: Updated ticket.

    Raises:
        ForbiddenError: If the user cannot update tickets.
        NotFoundError: If the ticket cannot be found.
        ConflictError: If the requested status transition
            is invalid.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    # Extract only fields explicitly supplied by the client.
    update_data = ticket_data.model_dump(
        exclude_unset=True,
    )

    if "status" in update_data:
        # Status changes must go through the lifecycle validator.
        ticket = await ticket_service.change_ticket_status(
            actor_user_id=current_user.id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            new_status=update_data["status"],
        )

    else:
        # Convert the API request into the existing service schema.
        service_data = TicketUpdate.model_validate(update_data)

        ticket = await ticket_service.update_ticket(
            actor_user_id=current_user.id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            ticket_data=service_data,
        )

    return TicketResponse.model_validate(ticket)


# ---------------------------------------------------------
# Assign ticket
# ---------------------------------------------------------


@router.post(
    "/{organization_id}/tickets/{ticket_id}/assign",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
)
async def assign_ticket(
    organization_id: UUID,
    ticket_id: UUID,
    assignment_data: TicketAssignmentRequest,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> TicketResponse:
    """
    Assign a ticket to an organization agent or administrator.

    Passing assigned_to as null removes the current assignment.

    The service validates that the target user:
    - Belongs to the same organization.
    - Has the AGENT or ADMIN role.

    Args:
        organization_id: Organization owning the ticket.
        ticket_id: Ticket being assigned.
        assignment_data: Target user UUID or null.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        TicketResponse: Ticket with updated assignment.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    ticket = await ticket_service.assign_ticket(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        assignee_user_id=assignment_data.assigned_to,
    )

    return TicketResponse.model_validate(ticket)


# ---------------------------------------------------------
# Delete ticket
# ---------------------------------------------------------


@router.delete(
    "/{organization_id}/tickets/{ticket_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_ticket(
    organization_id: UUID,
    ticket_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> Response:
    """
    Soft-delete a ticket.

    Only organization administrators can delete tickets.

    The service sets deleted_at rather than physically
    removing the ticket from PostgreSQL.

    Args:
        organization_id: Organization owning the ticket.
        ticket_id: Ticket to delete.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        Response: HTTP 204 No Content.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    await ticket_service.delete_ticket(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
    )

    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
    )


# ---------------------------------------------------------
# Ticket event history
# ---------------------------------------------------------


@router.get(
    "/{organization_id}/tickets/{ticket_id}/events",
    response_model=list[TicketEventResponse],
    status_code=status.HTTP_200_OK,
)
async def get_ticket_events(
    organization_id: UUID,
    ticket_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> list[TicketEventResponse]:
    """
    Retrieve the audit history of a ticket.

    Events include:
    - ticket.created
    - ticket.assigned
    - ticket.status_changed
    - ticket.priority_changed
    - ticket.comment_added
    - ticket.resolved
    - ticket.reopened
    - ticket.deleted

    Customers can only access events for their own tickets.

    Args:
        organization_id: Organization owning the ticket.
        ticket_id: Ticket whose events are requested.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        list[TicketEventResponse]: Ticket event history.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    events = await ticket_service.get_ticket_events(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
    )

    return [TicketEventResponse.model_validate(event) for event in events]
