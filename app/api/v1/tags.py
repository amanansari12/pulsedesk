"""
Ticket tag API endpoints.

This module exposes endpoints for adding and removing tags
from tickets within an organization.

Business logic and database operations are delegated to
the ticket-tag service layer.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_active_user
from app.db.models import User
from app.db.session import get_db_session
from app.schemas.tag import TagCreate, TagResponse
from app.services.tag import TagService
from app.services.ticket_tag import TicketTagService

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
# Ticket tag endpoints
# ---------------------------------------------------------


@router.post(
    "/{organization_id}/tickets/{ticket_id}/tags",
    response_model=TagResponse,
    status_code=status.HTTP_200_OK,
)
async def add_tag_to_ticket(
    organization_id: UUID,
    ticket_id: UUID,
    tag_data: TagCreate,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> TagResponse:
    """
    Add an organization tag to a ticket.

    If the tag does not exist in the organization, the service
    creates it. If it already exists, the existing tag is reused.

    Only organization agents and administrators can manage
    ticket tags.

    Args:
        organization_id: UUID of the organization.
        ticket_id: UUID of the ticket receiving the tag.
        tag_data: Tag name supplied in the request body.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        TagResponse: The tag added to the ticket.
    """

    # Initialize the ticket-tag service.
    ticket_tag_service = TicketTagService(session)

    # Add the tag to the ticket.
    #
    # The service verifies organization membership and role,
    # checks that the ticket belongs to the organization,
    # and creates or reuses the organization tag.
    ticket_tag = await ticket_tag_service.add_tag(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_data=tag_data,
    )

    # TicketTag stores the association IDs, not the Tag object.
    # Retrieve the actual tag so that we can return TagResponse.
    tag_service = TagService(session)

    tag = await tag_service.get_tag(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        tag_id=ticket_tag.tag_id,
    )

    return TagResponse.model_validate(tag)


@router.delete(
    "/{organization_id}/tickets/{ticket_id}/tags/{tag_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_tag_from_ticket(
    organization_id: UUID,
    ticket_id: UUID,
    tag_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> Response:
    """
    Remove a tag association from a ticket.

    This operation removes the association between the ticket
    and the tag. It does not delete the organization-level tag.

    Only organization agents and administrators can manage
    ticket tags.

    Args:
        organization_id: UUID of the organization.
        ticket_id: UUID of the ticket.
        tag_id: UUID of the tag to remove.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        Response: Empty HTTP 204 No Content response.
    """

    # Initialize the ticket-tag service.
    ticket_tag_service = TicketTagService(session)

    # Delegate authorization, ticket lookup, association lookup,
    # and association deletion to the service layer.
    await ticket_tag_service.remove_tag(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag_id,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)
