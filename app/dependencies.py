"""FastAPI dependencies for shared application-level operations."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.db.models.organization_member import OrganizationMember
from app.db.models.user import User
from app.repositories.organization_member import OrganizationMemberRepository


async def get_organization_membership(
    session: AsyncSession,
    user_id: UUID,
    organization_id: UUID,
) -> OrganizationMember:
    """Retrieve a user's membership in an organization.

    Raises:
        NotFoundError: If the user is not a member of the organization.
    """

    membership_repository = OrganizationMemberRepository(session)

    membership = await membership_repository.get_by_user_and_organization(
        user_id=user_id,
        organization_id=organization_id,
    )

    if membership is None:
        raise NotFoundError(
            message="Organization not found.",
            code="ORGANIZATION_NOT_FOUND",
        )

    return membership
