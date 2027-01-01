"""Application service for organization operations."""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.db.models import (
    Organization,
    OrganizationMember,
    OrganizationRole,
    SLAPolicy,
    TicketPriority,
)
from app.repositories.organization import OrganizationRepository
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.sla_policy import SLAPolicyRepository
from app.repositories.user import UserRepository
from app.schemas.organization import OrganizationCreate

DEFAULT_SLA_POLICIES: tuple[tuple[TicketPriority, int, int], ...] = (
    (TicketPriority.HIGH, 30, 240),
    (TicketPriority.NORMAL, 120, 1440),
)


class OrganizationService:
    """Handle organization creation and retrieval."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.organization_repository = OrganizationRepository(session)
        self.membership_repository = OrganizationMemberRepository(session)
        self.sla_policy_repository = SLAPolicyRepository(session)
        self.user_repository = UserRepository(session)

    async def create_organization(
        self,
        user_id: UUID,
        organization_data: OrganizationCreate,
    ) -> Organization:
        """Create an organization and make its creator an admin."""

        try:
            async with self.session.begin():
                user = await self.user_repository.get_by_id(user_id)

                if user is None:
                    raise NotFoundError(
                        "User not found.",
                        code="USER_NOT_FOUND",
                    )

                existing = await self.organization_repository.get_by_slug(
                    organization_data.slug,
                )

                if existing is not None:
                    raise ConflictError(
                        "An organization with this slug already exists.",
                        code="ORGANIZATION_SLUG_ALREADY_EXISTS",
                    )

                organization = Organization(
                    name=organization_data.name,
                    slug=organization_data.slug,
                )

                organization = await self.organization_repository.create(
                    organization,
                )

                membership = OrganizationMember(
                    organization_id=organization.id,
                    user_id=user_id,
                    role=OrganizationRole.ADMIN,
                )

                await self.membership_repository.create(membership)

                for (
                    priority,
                    first_response_minutes,
                    resolution_minutes,
                ) in DEFAULT_SLA_POLICIES:
                    await self.sla_policy_repository.create(
                        SLAPolicy(
                            organization_id=organization.id,
                            priority=priority,
                            first_response_minutes=first_response_minutes,
                            resolution_minutes=resolution_minutes,
                        )
                    )

            return organization

        except IntegrityError as exc:
            raise ConflictError(
                "An organization with this slug already exists.",
                code="ORGANIZATION_SLUG_ALREADY_EXISTS",
            ) from exc

    async def get_organization(
        self,
        user_id: UUID,
        organization_id: UUID,
    ) -> Organization:
        """Retrieve an organization after verifying membership."""

        membership = await self.membership_repository.get_by_user_and_organization(
            user_id,
            organization_id,
        )

        if membership is None:
            raise NotFoundError(
                "Organization not found.",
                code="ORGANIZATION_NOT_FOUND",
            )

        organization = await self.organization_repository.get_by_id(
            organization_id,
        )

        if organization is None:
            raise NotFoundError(
                "Organization not found.",
                code="ORGANIZATION_NOT_FOUND",
            )

        return organization

    async def get_user_organizations(
        self,
        user_id: UUID,
    ) -> list[Organization]:
        """Retrieve all organizations belonging to a user."""

        memberships = await self.membership_repository.get_all_by_user(
            user_id,
        )

        organizations: list[Organization] = []

        for membership in memberships:
            organization = await self.organization_repository.get_by_id(
                membership.organization_id,
            )

            if organization is not None:
                organizations.append(organization)

        return organizations
