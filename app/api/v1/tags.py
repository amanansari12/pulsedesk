"""
Ticket tag API endpoints.

This module exposes HTTP endpoints for:
- Adding organization tags to tickets.
- Removing tag associations from tickets.

Business logic, authorization, and database operations are
delegated to the service layer.

TicketTagService also handles ticket-list cache invalidation
after successful database mutations.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    CacheDependency,
    enforce_authenticated_rate_limit,
    get_current_active_user,
)
from app.db.models import User
from app.db.session import get_db_session
from app.schemas.tag import TagCreate, TagResponse
from app.services.tag import TagService
from app.services.ticket_tag import TicketTagService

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
# Add tag to ticket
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
    cache_service: CacheDependency,
) -> TagResponse:
    """
    Add an organization tag to a ticket.

    If the tag does not exist within the organization,
    the service creates it.

    If the tag already exists, the existing organization
    tag is reused.

    Only organization agents and administrators can
    manage ticket tags.

    The service is responsible for:
    - Validating organization membership and permissions.
    - Verifying that the ticket belongs to the organization.
    - Creating or retrieving the organization tag.
    - Creating the ticket-tag association.
    - Committing the database transaction.
    - Invalidating the organization's ticket-list cache
      after a successful mutation.

    Args:
        organization_id: UUID of the organization.
        ticket_id: UUID of the ticket receiving the tag.
        tag_data: Tag name supplied in the request body.
        current_user: Authenticated and active user.
        session: Asynchronous database session.
        cache_service: Cache service used to invalidate
            cached ticket-list responses.

    Returns:
        TagResponse: The organization tag associated
        with the ticket.
    """

    # Initialize the ticket-tag service with the database
    # session and shared cache service.
    ticket_tag_service = TicketTagService(
        session=session,
        cache_service=cache_service,
    )

    # Delegate authorization, tag creation or retrieval,
    # and ticket-tag association to the service layer.
    ticket_tag = await ticket_tag_service.add_tag(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_data=tag_data,
    )

    # TicketTag represents the association between a ticket
    # and a tag. It stores the tag_id rather than the complete
    # Tag object.
    #
    # Retrieve the actual organization tag to construct
    # the TagResponse returned by this endpoint.
    tag_service = TagService(session)

    tag = await tag_service.get_tag(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        tag_id=ticket_tag.tag_id,
    )

    # Convert the SQLAlchemy Tag model into the response schema.
    return TagResponse.model_validate(tag)


# ---------------------------------------------------------
# Remove tag from ticket
# ---------------------------------------------------------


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
    cache_service: CacheDependency,
) -> Response:
    """
    Remove a tag association from a ticket.

    This operation removes the association between the
    specified ticket and organization tag.

    It does not delete the organization-level tag itself.

    Only organization agents and administrators can
    manage ticket tags.

    The service is responsible for:
    - Validating organization membership and permissions.
    - Verifying that the ticket belongs to the organization.
    - Finding the ticket-tag association.
    - Removing the association.
    - Committing the database transaction.
    - Invalidating the organization's ticket-list cache
      after a successful mutation.

    Args:
        organization_id: UUID of the organization.
        ticket_id: UUID of the ticket.
        tag_id: UUID of the organization tag to remove.
        current_user: Authenticated and active user.
        session: Asynchronous database session.
        cache_service: Cache service used to invalidate
            cached ticket-list responses.

    Returns:
        Response: Empty HTTP 204 No Content response.
    """

    # Initialize the ticket-tag service with the database
    # session and shared cache service.
    ticket_tag_service = TicketTagService(
        session=session,
        cache_service=cache_service,
    )

    # Delegate authorization, association lookup, and
    # association removal to the service layer.
    await ticket_tag_service.remove_tag(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        ticket_id=ticket_id,
        tag_id=tag_id,
    )

    # Return an empty HTTP 204 response.
    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
    )
