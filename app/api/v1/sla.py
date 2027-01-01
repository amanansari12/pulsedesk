"""
SLA policy API endpoints.

This module exposes endpoints for viewing and updating
organization-level Service Level Agreement (SLA) policies.

All business logic, membership validation, role checks,
and database operations are delegated to SLAService.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    enforce_authenticated_rate_limit,
    get_current_active_user,
)
from app.db.models import User
from app.db.models.ticket import TicketPriority
from app.db.session import get_db_session
from app.schemas.sla_policy import SLAPolicyResponse, SLAPolicyUpdate
from app.services.sla import SLAService

# ---------------------------------------------------------
# Router and shared dependencies
# ---------------------------------------------------------

router = APIRouter(
    dependencies=[
        Depends(enforce_authenticated_rate_limit),
    ],
)


# Inject an asynchronous database session into the endpoint.
DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]


# Require the caller to be authenticated and active.
CurrentActiveUser = Annotated[
    User,
    Depends(get_current_active_user),
]


# ---------------------------------------------------------
# SLA policy endpoints
# ---------------------------------------------------------


@router.get(
    "/{organization_id}/sla-policies",
    response_model=list[SLAPolicyResponse],
    status_code=status.HTTP_200_OK,
)
async def get_sla_policies(
    organization_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> list[SLAPolicyResponse]:
    """
    Retrieve all SLA policies belonging to an organization.

    Any authenticated organization member can view the policies.
    Users who do not belong to the organization are rejected by
    the service layer.

    Args:
        organization_id: UUID of the organization.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        A list of SLA policies configured for the organization.
    """

    # Initialize the SLA service with the current database session.
    sla_service = SLAService(session)

    # Retrieve policies after the service verifies organization membership.
    policies = await sla_service.get_sla_policies(
        actor_user_id=current_user.id,
        organization_id=organization_id,
    )

    # Convert SQLAlchemy model instances into Pydantic response schemas.
    return [SLAPolicyResponse.model_validate(policy) for policy in policies]


@router.patch(
    "/{organization_id}/sla-policies/{priority}",
    response_model=SLAPolicyResponse,
    status_code=status.HTTP_200_OK,
)
async def update_sla_policy(
    organization_id: UUID,
    priority: TicketPriority,
    policy_data: SLAPolicyUpdate,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> SLAPolicyResponse:
    """
    Partially update an organization's SLA policy for a priority.

    Only organization administrators can update SLA policies.

    The request body can contain either or both supported fields:
    first_response_minutes and resolution_minutes. Fields omitted
    from the request remain unchanged.

    Args:
        organization_id: UUID of the organization.
        priority: Ticket priority whose SLA policy should be updated.
        policy_data: Fields and values to update.
        current_user: Authenticated and active user.
        session: Asynchronous database session.

    Returns:
        The updated SLA policy.
    """

    # Initialize the SLA service.
    sla_service = SLAService(session)

    # Delegate authorization, policy lookup, locking, and updating
    # to the service layer.
    updated_policy = await sla_service.update_sla_policy(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        priority=priority,
        policy_data=policy_data,
    )

    # Convert the updated SQLAlchemy model into the response schema.
    return SLAPolicyResponse.model_validate(updated_policy)
