"""
Ticket comment API endpoints.

This module exposes HTTP endpoints for:
- Adding comments to tickets.
- Retrieving comments belonging to a ticket.

Business logic, authorization, database operations, SLA updates,
ticket event creation, and webhook dispatching are delegated to
TicketCommentService.

Cache invalidation is also handled by the service after a
successful database transaction.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    CacheDependency,
    enforce_authenticated_rate_limit,
    get_current_active_user,
)
from app.db.models import User
from app.db.session import get_db_session
from app.schemas.ticket_comment import TicketCommentCreate, TicketCommentResponse
from app.services.ticket_comment import TicketCommentService
from app.workers.dispatcher import TaskiqJobDispatcher

# ---------------------------------------------------------
# Router and shared dependencies
# ---------------------------------------------------------

router = APIRouter(
    dependencies=[
        Depends(enforce_authenticated_rate_limit),
    ],
)


# Reusable dependency for retrieving the asynchronous
# database session associated with the current request.
DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]


# Reusable dependency for retrieving the authenticated
# and active user making the request.
CurrentActiveUser = Annotated[
    User,
    Depends(get_current_active_user),
]


# ---------------------------------------------------------
# Create ticket comment
# ---------------------------------------------------------


@router.post(
    "/{organization_id}/tickets/{ticket_id}/comments",
    response_model=TicketCommentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_ticket_comment(
    organization_id: UUID,
    ticket_id: UUID,
    comment_data: TicketCommentCreate,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
    cache_service: CacheDependency,
) -> TicketCommentResponse:
    """
    Add a comment to an existing ticket.

    Authorization and business rules are enforced by
    TicketCommentService.

    Customers can comment only on their own tickets.
    Agents and administrators can comment on tickets
    belonging to their organization.

    The service is responsible for:
    - Validating ticket access and permissions.
    - Creating the ticket comment.
    - Creating the corresponding ticket event.
    - Updating relevant SLA information.
    - Creating webhook delivery records.
    - Committing the database transaction.
    - Invalidating the organization's ticket-list cache.
    - Dispatching webhook jobs after the transaction commits.

    Args:
        organization_id: UUID of the organization.
        ticket_id: UUID of the ticket receiving the comment.
        comment_data: Comment content supplied in the request.
        current_user: Authenticated and active user.
        session: Asynchronous database session.
        cache_service: Cache service used to invalidate
            cached ticket-list responses after the mutation.

    Returns:
        TicketCommentResponse: Newly created ticket comment.
    """

    # Initialize the comment service with the shared
    # database session, webhook dispatcher, and cache service.
    ticket_comment_service = TicketCommentService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
        cache_service=cache_service,
    )

    # Delegate comment creation and all associated business
    # operations to the service layer.
    comment = await ticket_comment_service.add_comment(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    # Convert the returned SQLAlchemy model into the
    # Pydantic response schema.
    return TicketCommentResponse.model_validate(comment)


# ---------------------------------------------------------
# Retrieve ticket comments
# ---------------------------------------------------------


@router.get(
    "/{organization_id}/tickets/{ticket_id}/comments",
    response_model=list[TicketCommentResponse],
    status_code=status.HTTP_200_OK,
)
async def get_ticket_comments(
    organization_id: UUID,
    ticket_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> list[TicketCommentResponse]:
    """
    Retrieve all comments belonging to a specific ticket.

    Authorization and ticket visibility rules are enforced
    by TicketCommentService.

    Customers can retrieve comments only from their own tickets.
    Agents and administrators can retrieve comments from tickets
    belonging to their organization.

    This is a read-only operation, so cache invalidation is
    not required.

    Args:
        organization_id: UUID of the organization.
        ticket_id: UUID of the ticket.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        list[TicketCommentResponse]: Comments belonging
        to the requested ticket.
    """

    # Initialize the comment service.
    # No cache service is required because this endpoint
    # does not modify ticket data.
    ticket_comment_service = TicketCommentService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    # Retrieve comments through the service layer.
    comments = await ticket_comment_service.get_comments(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
    )

    # Convert each SQLAlchemy comment model into its
    # corresponding Pydantic response schema.
    return [TicketCommentResponse.model_validate(comment) for comment in comments]
