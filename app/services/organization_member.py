"""Application service for organization membership operations."""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import Organization, OrganizationMember, OrganizationRole
from app.repositories.organization import OrganizationRepository
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.user import UserRepository


class OrganizationMemberService:
    """Handle organization membership and role management."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.organization_repository = OrganizationRepository(session)
        self.membership_repository = OrganizationMemberRepository(session)
        self.user_repository = UserRepository(session)

    async def _lock_organization(
        self,
        organization_id: UUID,
    ) -> Organization:
        """Lock an organization row to serialize membership mutations."""

        organization = await self.organization_repository.get_by_id_for_update(
            organization_id,
        )

        if organization is None:
            raise NotFoundError(
                "Organization not found.",
                code="ORGANIZATION_NOT_FOUND",
            )

        return organization

    async def _get_admin_membership(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ) -> OrganizationMember:
        """Retrieve the caller's membership and require ADMIN privileges."""

        membership = await self.membership_repository.get_by_user_and_organization(
            actor_user_id,
            organization_id,
        )

        if membership is None:
            raise NotFoundError(
                "Organization not found.",
                code="ORGANIZATION_NOT_FOUND",
            )

        if membership.role != OrganizationRole.ADMIN:
            raise ForbiddenError(
                "Only organization administrators can manage memberships.",
                code="ADMIN_REQUIRED",
            )

        return membership

    async def add_member(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        email: str,
        role: OrganizationRole,
    ) -> OrganizationMember:
        """Add an existing user to an organization."""

        try:
            async with self.session.begin():
                await self._lock_organization(organization_id)

                await self._get_admin_membership(
                    actor_user_id,
                    organization_id,
                )

                user = await self.user_repository.get_by_email(email)

                if user is None:
                    raise NotFoundError(
                        "User not found.",
                        code="USER_NOT_FOUND",
                    )

                existing_membership = (
                    await self.membership_repository.get_by_user_and_organization(
                        user.id,
                        organization_id,
                    )
                )

                if existing_membership is not None:
                    raise ConflictError(
                        "User is already a member of this organization.",
                        code="MEMBERSHIP_ALREADY_EXISTS",
                    )

                membership = OrganizationMember(
                    organization_id=organization_id,
                    user_id=user.id,
                    role=role,
                )

                return await self.membership_repository.create(membership)

        except IntegrityError as exc:
            original_error = exc.orig

            # asyncpg exposes constraint_name directly.
            constraint_name = getattr(
                original_error,
                "constraint_name",
                None,
            )

            # Also support drivers that expose it through .diag.
            if constraint_name is None:
                diagnostic = getattr(original_error, "diag", None)
                constraint_name = getattr(
                    diagnostic,
                    "constraint_name",
                    None,
                )

            if constraint_name == "uq_organization_member":
                raise ConflictError(
                    "User is already a member of this organization.",
                    code="MEMBERSHIP_ALREADY_EXISTS",
                ) from exc

            # Preserve unrelated database errors.
            raise

    async def get_member(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        user_id: UUID,
    ) -> OrganizationMember:
        """Retrieve a member within an organization."""

        actor_membership = (
            await self.membership_repository.get_by_user_and_organization(
                actor_user_id,
                organization_id,
            )
        )

        if actor_membership is None:
            raise NotFoundError(
                "Organization not found.",
                code="ORGANIZATION_NOT_FOUND",
            )

        membership = await self.membership_repository.get_by_user_and_organization(
            user_id,
            organization_id,
        )

        if membership is None:
            raise NotFoundError(
                "Organization member not found.",
                code="ORGANIZATION_MEMBER_NOT_FOUND",
            )

        return membership

    async def get_organization_members(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
    ) -> list[OrganizationMember]:
        """Retrieve all members belonging to an organization.

        Only ADMIN and AGENT members can view the complete
        organization membership list.
        """

        actor_membership = (
            await self.membership_repository.get_by_user_and_organization(
                actor_user_id,
                organization_id,
            )
        )

        # First, verify that the caller belongs to the organization.
        if actor_membership is None:
            raise NotFoundError(
                "Organization not found.",
                code="ORGANIZATION_NOT_FOUND",
            )

        # Only ADMIN and AGENT can view all organization members.
        allowed_roles = {
            OrganizationRole.ADMIN,
            OrganizationRole.AGENT,
        }

        if actor_membership.role not in allowed_roles:
            raise ForbiddenError(
                "Only administrators and agents can view organization members.",
                code="INSUFFICIENT_PERMISSIONS",
            )

        return await self.membership_repository.get_all_by_organization(
            organization_id,
        )

    async def get_user_memberships(
        self,
        user_id: UUID,
    ) -> list[OrganizationMember]:
        """Retrieve all organization memberships belonging to a user."""

        return await self.membership_repository.get_all_by_user(user_id)

    async def update_member_role(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        user_id: UUID,
        new_role: OrganizationRole,
    ) -> OrganizationMember:
        """Update a member's role while preserving an organization admin."""

        async with self.session.begin():
            # Serialize membership mutations for this organization.
            await self._lock_organization(organization_id)

            # Verify the caller is still an administrator.
            await self._get_admin_membership(
                actor_user_id,
                organization_id,
            )

            # Retrieve the target membership.
            membership = await self.membership_repository.get_by_user_and_organization(
                user_id,
                organization_id,
            )

            if membership is None:
                raise NotFoundError(
                    "Organization member not found.",
                    code="ORGANIZATION_MEMBER_NOT_FOUND",
                )

            # Prevent demotion of the last remaining administrator.
            if (
                membership.role == OrganizationRole.ADMIN
                and new_role != OrganizationRole.ADMIN
            ):
                memberships = await self.membership_repository.get_all_by_organization(
                    organization_id,
                )

                admin_count = sum(
                    member.role == OrganizationRole.ADMIN for member in memberships
                )

                if admin_count <= 1:
                    raise ConflictError(
                        "An organization must have at least one administrator.",
                        code="LAST_ADMIN_REQUIRED",
                    )

            # Apply and persist the role change.
            membership.role = new_role

            return await self.membership_repository.update(membership)
