"""Application service for user profile and account operations."""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.db.models import User
from app.repositories.user import UserRepository
from app.schemas.user import UserUpdate


class UserService:
    """Handle user retrieval, profile updates, and account deactivation."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.user_repository = UserRepository(session)

    async def get_user_by_id(self, user_id: UUID) -> User:
        """Retrieve a user by UUID."""

        user = await self.user_repository.get_by_id(user_id)

        if user is None:
            raise NotFoundError(
                "User not found.",
                code="USER_NOT_FOUND",
            )

        return user

    async def get_user_by_email(self, email: str) -> User:
        """Retrieve a user by email address."""

        user = await self.user_repository.get_by_email(email)

        if user is None:
            raise NotFoundError(
                "User not found.",
                code="USER_NOT_FOUND",
            )

        return user

    async def update_user(
        self,
        user_id: UUID,
        user_data: UserUpdate,
    ) -> User:
        """Update a user's profile information."""

        update_data = user_data.model_dump(exclude_unset=True)

        try:
            async with self.session.begin():
                user = await self.get_user_by_id(user_id)

                if not update_data:
                    return user

                for field, value in update_data.items():
                    setattr(user, field, value)

                return await self.user_repository.update(user)

        except IntegrityError as exc:
            raise ConflictError(
                "A user with this email address already exists.",
                code="USER_EMAIL_ALREADY_EXISTS",
            ) from exc

    async def deactivate_user(self, user_id: UUID) -> User:
        """Deactivate a user without deleting their account."""

        async with self.session.begin():
            user = await self.get_user_by_id(user_id)

            if not user.is_active:
                return user

            user.is_active = False

            return await self.user_repository.update(user)
