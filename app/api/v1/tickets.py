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

import logging
from datetime import datetime
from math import ceil
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    CacheDependency,
    enforce_authenticated_rate_limit,
    get_current_active_user,
    get_current_organization_member,
)
from app.db.models import (
    OrganizationMember,
    OrganizationRole,
    TicketPriority,
    TicketStatus,
    User,
)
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

router = APIRouter(
    dependencies=[
        Depends(enforce_authenticated_rate_limit),
    ],
)

logger = logging.getLogger(__name__)

DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]

CurrentOrganizationMember = Annotated[
    OrganizationMember,
    Depends(get_current_organization_member),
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
    cache_service: CacheDependency,
) -> TicketResponse:
    """
    Create a new support ticket.

    The service verifies organization membership and the
    caller's role, calculates SLA deadlines, creates the
    ticket event and persists matching webhook deliveries.

    Webhook jobs are dispatched after the database transaction
    commits.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
        cache_service=cache_service,
    )

    ticket = await ticket_service.create_ticket(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_data=ticket_data,
    )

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
    membership: CurrentOrganizationMember,
    session: DatabaseSession,
    cache_service: CacheDependency,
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

    Ticket-list responses are cached in Redis.

    Customers receive a user-specific cache scope because
    they can only view tickets they created.

    Agents and administrators share the organization-wide
    cache scope.
    """

    # -----------------------------------------------------
    # Step 1: Determine the visibility scope.
    # -----------------------------------------------------

    if membership.role == OrganizationRole.CUSTOMER:
        scope = f"user:{current_user.id}"
    else:
        scope = "all"

    # -----------------------------------------------------
    # Step 2: Build query parameters.
    # -----------------------------------------------------

    query_params = {
        "status": ticket_status,
        "priority": priority,
        "assigned_to": assigned_to,
        "created_from": created_from,
        "created_to": created_to,
        "tag": tag,
        "q": q,
        "page": page,
        "limit": limit,
    }

    # -----------------------------------------------------
    # Step 3: Generate the cache key.
    # -----------------------------------------------------

    cache_key = await cache_service.build_ticket_list_key(
        organization_id=organization_id,
        scope=scope,
        query_params=query_params,
    )

    # -----------------------------------------------------
    # Step 4: Read from cache when a key is available.
    # -----------------------------------------------------

    if cache_key is not None:
        cached_data = await cache_service.get_json(cache_key)

        if cached_data is not None:
            try:
                return TicketListResponse.model_validate(cached_data)

            except ValidationError:
                # Invalid cached data must not break the API.
                logger.warning(
                    "Invalid cached ticket-list response for organization %s",
                    organization_id,
                )

    # -----------------------------------------------------
    # Step 5: Retrieve tickets from PostgreSQL.
    # -----------------------------------------------------

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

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

    # -----------------------------------------------------
    # Step 6: Construct the response.
    # -----------------------------------------------------

    total_pages = ceil(total / limit) if total else 0

    response = TicketListResponse(
        items=[TicketResponse.model_validate(ticket) for ticket in tickets],
        total=total,
        page=page,
        limit=limit,
        pages=total_pages,
    )

    # -----------------------------------------------------
    # Step 7: Cache the response when Redis is available.
    # -----------------------------------------------------

    if cache_key is not None:
        await cache_service.set_json(
            cache_key,
            response.model_dump(mode="json"),
        )

    return response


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
    cache_service: CacheDependency,
) -> TicketResponse:
    """
    Partially update a ticket.

    Supports updating ticket fields or changing ticket status.

    Status changes go through change_ticket_status() to
    validate the permitted ticket lifecycle transitions.

    Other updates go through update_ticket().
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
        cache_service=cache_service,
    )

    update_data = ticket_data.model_dump(
        exclude_unset=True,
    )

    if "status" in update_data:
        ticket = await ticket_service.change_ticket_status(
            actor_user_id=current_user.id,
            organization_id=organization_id,
            ticket_id=ticket_id,
            new_status=update_data["status"],
        )

    else:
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
    cache_service: CacheDependency,
) -> TicketResponse:
    """
    Assign a ticket to an organization agent or administrator.

    Passing assigned_to as null removes the current assignment.

    The service validates that the target user belongs to
    the same organization and has an eligible role.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
        cache_service=cache_service,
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
    cache_service: CacheDependency,
) -> Response:
    """
    Soft-delete a ticket.

    The service sets deleted_at instead of physically
    removing the ticket from PostgreSQL.
    """

    ticket_service = TicketService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
        cache_service=cache_service,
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

    Customers can only access events for their own tickets.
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
