"""Repository for user database operations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User


class UserRepository:
    """Handle database operations related to users."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Retrieve a user by their UUID."""

        result = await self.session.execute(
            select(User).where(User.id == user_id),
        )

        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Retrieve a user by their email address."""

        result = await self.session.execute(
            select(User).where(User.email == email),
        )

        return result.scalar_one_or_none()

    async def create(self, user: User) -> User:
        """Create a new user in the database."""

        self.session.add(user)

        await self.session.flush()
        await self.session.refresh(user)

        return user

    async def update(self, user: User) -> User:
        """Persist changes to an existing user."""

        await self.session.flush()
        await self.session.refresh(user)

        return user

    async def delete(self, user: User) -> None:
        """Delete a user from the database."""

        await self.session.delete(user)
        await self.session.flush()
