"""Repository for refresh token database operations."""

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import RefreshToken


class RefreshTokenRepository:
    """Handle database operations related to refresh tokens."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, token_id: UUID) -> RefreshToken | None:
        """Retrieve a refresh token by its UUID."""

        result = await self.session.execute(
            select(RefreshToken).where(RefreshToken.id == token_id),
        )

        return result.scalar_one_or_none()

    async def get_by_token_hash(self, token_hash: str) -> RefreshToken | None:
        """Retrieve a refresh token using its stored hash."""

        result = await self.session.execute(
            select(RefreshToken).where(
                RefreshToken.token_hash == token_hash,
            ),
        )

        return result.scalar_one_or_none()

    async def get_by_token_hash_for_update(
        self,
        token_hash: str,
    ) -> RefreshToken | None:
        """Retrieve and lock a refresh token for a rotation operation."""

        result = await self.session.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update(),
        )

        return result.scalar_one_or_none()

    async def get_by_family_id(
        self,
        family_id: UUID,
    ) -> list[RefreshToken]:
        """Retrieve all refresh tokens belonging to a token family."""

        result = await self.session.execute(
            select(RefreshToken)
            .where(RefreshToken.family_id == family_id)
            .order_by(
                RefreshToken.created_at.asc(),
                RefreshToken.id.asc(),
            ),
        )

        return list(result.scalars().all())

    async def get_by_family_id_for_update(
        self,
        family_id: UUID,
    ) -> list[RefreshToken]:
        """Retrieve and lock all refresh tokens belonging to a family."""

        result = await self.session.execute(
            select(RefreshToken)
            .where(RefreshToken.family_id == family_id)
            .order_by(RefreshToken.id.asc())
            .with_for_update(),
        )

        return list(result.scalars().all())

    async def create(self, token: RefreshToken) -> RefreshToken:
        """Create a new refresh token record."""

        self.session.add(token)

        await self.session.flush()
        await self.session.refresh(token)

        return token

    async def update(self, token: RefreshToken) -> RefreshToken:
        """Persist changes to an existing refresh token."""

        await self.session.flush()
        await self.session.refresh(token)

        return token

    async def revoke_family(self, family_id: UUID) -> None:
        """Revoke all active refresh tokens belonging to a token family."""

        await self.session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=func.now())
            .execution_options(synchronize_session=False),
        )

        await self.session.flush()
