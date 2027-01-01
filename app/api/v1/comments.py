"""
Ticket comment API endpoints.

This module exposes HTTP endpoints for:
- Adding comments to tickets.
- Retrieving comments belonging to a ticket.

Business logic, authorization, database operations, and webhook
dispatching are delegated to the TicketCommentService.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_active_user
from app.db.models import User
from app.db.session import get_db_session
from app.schemas.ticket_comment import TicketCommentCreate, TicketCommentResponse
from app.services.ticket_comment import TicketCommentService
from app.workers.dispatcher import TaskiqJobDispatcher

# ---------------------------------------------------------
# Router and shared dependencies
# ---------------------------------------------------------

router = APIRouter()


# Reusable database session dependency.
DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]


# Reusable dependency for retrieving the authenticated user.
CurrentActiveUser = Annotated[
    User,
    Depends(get_current_active_user),
]


# ---------------------------------------------------------
# Ticket comment endpoints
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
) -> TicketCommentResponse:
    """
    Add a comment to a ticket.

    Customers can comment only on their own tickets.
    Agents and administrators can comment on any ticket
    within their organization.

    The service also creates the corresponding ticket event
    and dispatches matching webhook jobs after the transaction
    commits.

    Args:
        organization_id: UUID of the organization.
        ticket_id: UUID of the ticket receiving the comment.
        comment_data: Comment body supplied in the request.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        TicketCommentResponse: Newly created ticket comment.
    """

    # Initialize the ticket comment service.
    ticket_comment_service = TicketCommentService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    # Delegate comment creation, authorization, SLA updates,
    # event creation, and webhook dispatching to the service.
    comment = await ticket_comment_service.add_comment(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        comment_data=comment_data,
    )

    # Convert the ORM object into the response schema.
    return TicketCommentResponse.model_validate(comment)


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
    Retrieve all comments belonging to a ticket.

    Customers can retrieve comments only from their own tickets.
    Agents and administrators can retrieve comments from any
    ticket within their organization.

    Args:
        organization_id: UUID of the organization.
        ticket_id: UUID of the ticket.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        list[TicketCommentResponse]: Comments belonging to the ticket.
    """

    # Initialize the ticket comment service.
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

    # Convert each ORM comment into its response schema.
    return [TicketCommentResponse.model_validate(comment) for comment in comments]
