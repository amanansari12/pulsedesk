"""
Organization API endpoints.

This module exposes HTTP endpoints for:
- Creating organizations.
- Listing organizations belonging to the current user.
- Retrieving organization details.
- Listing organization members.
- Adding existing users to an organization.
- Updating organization member roles.

Business logic and database operations are delegated to the
organization service layer.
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
from app.db.session import get_db_session
from app.schemas.organization import OrganizationCreate, OrganizationResponse
from app.schemas.organization_member import (
    OrganizationMemberAdd,
    OrganizationMemberResponse,
    OrganizationMemberRoleUpdate,
)
from app.services.organization import OrganizationService
from app.services.organization_member import OrganizationMemberService

# ---------------------------------------------------------
# Router and shared dependencies
# ---------------------------------------------------------

router = APIRouter(
    dependencies=[
        Depends(enforce_authenticated_rate_limit),
    ],
)


# Reusable database session dependency.
#
# FastAPI injects an AsyncSession into endpoints that declare
# this type. The session is created and closed by get_db_session.
DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]


# Reusable dependency for retrieving the authenticated,
# active user making the current request.
CurrentActiveUser = Annotated[
    User,
    Depends(get_current_active_user),
]


# ---------------------------------------------------------
# Organization endpoints
# ---------------------------------------------------------


@router.post(
    "",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_organization(
    organization_data: OrganizationCreate,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> OrganizationResponse:
    """
    Create a new organization.

    The authenticated user automatically becomes the ADMIN
    of the newly created organization.

    Args:
        organization_data: Organization name and slug supplied
            in the request body.
        current_user: Authenticated and active user.
        session: Database session.

    Returns:
        OrganizationResponse: The newly created organization.

    Raises:
        ConflictError: If the organization slug already exists.
        NotFoundError: If the authenticated user no longer exists.
    """

    # Initialize the service layer.
    organization_service = OrganizationService(session)

    # Delegate organization creation and creator membership
    # creation to the service layer.
    organization = await organization_service.create_organization(
        user_id=current_user.id,
        organization_data=organization_data,
    )

    # Return the ORM object. FastAPI uses OrganizationResponse
    # to serialize it into the HTTP response.
    return OrganizationResponse.model_validate(organization)


@router.get(
    "",
    response_model=list[OrganizationResponse],
    status_code=status.HTTP_200_OK,
)
async def get_user_organizations(
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> list[OrganizationResponse]:
    """
    Retrieve all organizations the authenticated user belongs to.

    Args:
        current_user: Authenticated and active user.
        session: Database session.

    Returns:
        list[OrganizationResponse]: Organizations associated
        with the current user.
    """

    # Initialize the organization service.
    organization_service = OrganizationService(session)

    # Retrieve organizations through the service layer.
    organizations = await organization_service.get_user_organizations(
        user_id=current_user.id,
    )

    # Convert each ORM object into its Pydantic response schema.
    return [
        OrganizationResponse.model_validate(organization)
        for organization in organizations
    ]


@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse,
    status_code=status.HTTP_200_OK,
)
async def get_organization(
    organization_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> OrganizationResponse:
    """
    Retrieve details of a specific organization.

    The service verifies that the authenticated user belongs
    to the requested organization.

    Args:
        organization_id: UUID of the requested organization.
        current_user: Authenticated and active user.
        session: Database session.

    Returns:
        OrganizationResponse: Organization details.

    Raises:
        NotFoundError: If the organization does not exist or
            the user does not belong to it.
    """

    # Initialize the organization service.
    organization_service = OrganizationService(session)

    # The service performs the membership check and retrieves
    # the organization.
    organization = await organization_service.get_organization(
        user_id=current_user.id,
        organization_id=organization_id,
    )

    return OrganizationResponse.model_validate(organization)


# ---------------------------------------------------------
# Organization membership endpoints
# ---------------------------------------------------------


@router.get(
    "/{organization_id}/members",
    response_model=list[OrganizationMemberResponse],
    status_code=status.HTTP_200_OK,
)
async def get_organization_members(
    organization_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> list[OrganizationMemberResponse]:
    """
    Retrieve all members belonging to an organization.

    Only users who belong to the requested organization
    can retrieve its membership list.

    Args:
        organization_id: UUID of the organization.
        current_user: Authenticated and active user.
        session: Database session.

    Returns:
        list[OrganizationMemberResponse]: Organization memberships.

    Raises:
        NotFoundError: If the current user does not belong
            to the requested organization.
    """

    # Initialize the membership service.
    membership_service = OrganizationMemberService(session)

    # The service verifies that the caller belongs to the
    # organization before retrieving its members.
    memberships = await membership_service.get_organization_members(
        actor_user_id=current_user.id,
        organization_id=organization_id,
    )

    # Convert membership ORM objects into response schemas.
    return [
        OrganizationMemberResponse.model_validate(membership)
        for membership in memberships
    ]


@router.post(
    "/{organization_id}/members",
    response_model=OrganizationMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_organization_member(
    organization_id: UUID,
    member_data: OrganizationMemberAdd,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> OrganizationMemberResponse:
    """
    Add an existing user to an organization.

    Only an organization ADMIN can add members.

    The target user is identified by email. The target user
    must already have a PulseDesk account.

    Args:
        organization_id: UUID of the organization.
        member_data: Email and organization role of the user
            being added.
        current_user: Authenticated and active user.
        session: Database session.

    Returns:
        OrganizationMemberResponse: Newly created membership.

    Raises:
        ForbiddenError: If the caller is not an organization ADMIN.
        NotFoundError: If the organization or target user does not exist.
        ConflictError: If the user is already a member.
    """

    # Initialize the membership service.
    membership_service = OrganizationMemberService(session)

    # Delegate authorization, user lookup, duplicate checking,
    # and membership creation to the service layer.
    membership = await membership_service.add_member(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        email=str(member_data.email),
        role=member_data.role,
    )

    return OrganizationMemberResponse.model_validate(membership)


@router.patch(
    "/{organization_id}/members/{user_id}",
    response_model=OrganizationMemberResponse,
    status_code=status.HTTP_200_OK,
)
async def update_organization_member_role(
    organization_id: UUID,
    user_id: UUID,
    role_data: OrganizationMemberRoleUpdate,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> OrganizationMemberResponse:
    """
    Update the role of an existing organization member.

    Only an organization ADMIN can change member roles.

    The service also prevents demoting the last remaining
    organization administrator.

    Args:
        organization_id: UUID of the organization.
        user_id: UUID of the member whose role is being updated.
        role_data: New organization role.
        current_user: Authenticated and active user.
        session: Database session.

    Returns:
        OrganizationMemberResponse: Updated membership.

    Raises:
        ForbiddenError: If the caller is not an organization ADMIN.
        NotFoundError: If the organization or target membership
            does not exist.
        ConflictError: If the update would remove the last ADMIN.
    """

    # Initialize the membership service.
    membership_service = OrganizationMemberService(session)

    # Delegate authorization and role-update business rules
    # to the service layer.
    membership = await membership_service.update_member_role(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        user_id=user_id,
        new_role=role_data.role,
    )

    return OrganizationMemberResponse.model_validate(membership)
