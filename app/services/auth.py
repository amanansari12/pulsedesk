"""Application service for user registration and authentication."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from jwt import InvalidTokenError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import ConflictError, UnauthorizedError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.db.models import RefreshToken, User
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.user import UserRepository
from app.schemas.auth import LoginRequest, TokenResponse
from app.schemas.user import UserCreate


class AuthService:
    """Handle user registration, login, refresh, and logout operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize authentication repositories."""

        self.session = session
        self.user_repository = UserRepository(session)
        self.refresh_token_repository = RefreshTokenRepository(session)

    @staticmethod
    def _decode_refresh_claims(token: str) -> tuple[UUID, UUID]:
        """Validate a refresh JWT and extract its user and family IDs."""

        try:
            # Validate the signature, expiration, required claims,
            # and token type before trusting the JWT payload.
            payload = decode_token(token, expected_type="refresh")

            # Convert the JWT string claims into UUIDs.
            user_id = UUID(payload["sub"])
            family_id = UUID(payload["family_id"])

            return user_id, family_id

        except (
            InvalidTokenError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            # Do not expose internal JWT validation details.
            raise UnauthorizedError(
                "Invalid or expired refresh token.",
                code="INVALID_REFRESH_TOKEN",
            ) from exc

    async def register(self, user_data: UserCreate) -> TokenResponse:
        """Register a new user and issue their initial token pair."""

        try:
            async with self.session.begin():
                email = str(user_data.email)

                # Check whether the email address is already registered.
                existing_user = await self.user_repository.get_by_email(email)

                if existing_user is not None:
                    raise ConflictError(
                        "A user with this email address already exists.",
                        code="USER_EMAIL_ALREADY_EXISTS",
                    )

                # Hash the password before storing the user.
                user = User(
                    email=email,
                    password_hash=hash_password(user_data.password),
                    full_name=user_data.full_name,
                )

                user = await self.user_repository.create(user)

                # Every new registration starts a separate token family.
                family_id = uuid4()

                # Generate a refresh token with the configured expiration.
                refresh_token = create_refresh_token(user.id, family_id)

                # Store the corresponding expiration in the database.
                expires_at = datetime.now(UTC) + timedelta(
                    days=settings.refresh_token_expire_days,
                )

                # Store only the token hash, never the raw refresh token.
                refresh_token_record = RefreshToken(
                    user_id=user.id,
                    family_id=family_id,
                    token_hash=hash_refresh_token(refresh_token),
                    expires_at=expires_at,
                )

                await self.refresh_token_repository.create(
                    refresh_token_record,
                )

                access_token = create_access_token(user.id)

                response = TokenResponse(
                    access_token=access_token,
                    refresh_token=refresh_token,
                )

            # The transaction commits before the token pair is returned.
            return response

        except IntegrityError as exc:
            # Handle concurrent registrations that bypass the initial check.
            raise ConflictError(
                "A user with this email address already exists.",
                code="USER_EMAIL_ALREADY_EXISTS",
            ) from exc

    async def login(self, credentials: LoginRequest) -> TokenResponse:
        """Authenticate a user and issue a new token pair."""

        async with self.session.begin():
            email = str(credentials.email)

            # Retrieve the account using the validated email address.
            user = await self.user_repository.get_by_email(email)

            # Use the same error for unknown users, incorrect passwords,
            # and inactive accounts to avoid revealing account existence.
            if (
                user is None
                or not verify_password(
                    credentials.password,
                    user.password_hash,
                )
                or not user.is_active
            ):
                raise UnauthorizedError(
                    "Invalid email or password.",
                    code="INVALID_CREDENTIALS",
                )

            # Each successful login creates a separate token family.
            family_id = uuid4()

            # Generate a refresh token with the configured expiration.
            refresh_token = create_refresh_token(user.id, family_id)

            # Store the corresponding expiration in the database.
            expires_at = datetime.now(UTC) + timedelta(
                days=settings.refresh_token_expire_days,
            )

            # Persist only the SHA-256 hash of the refresh token.
            refresh_token_record = RefreshToken(
                user_id=user.id,
                family_id=family_id,
                token_hash=hash_refresh_token(refresh_token),
                expires_at=expires_at,
            )

            await self.refresh_token_repository.create(
                refresh_token_record,
            )

            access_token = create_access_token(user.id)

            response = TokenResponse(
                access_token=access_token,
                refresh_token=refresh_token,
            )

        # Return tokens only after the database transaction commits.
        return response

    async def refresh(self, token: str) -> TokenResponse:
        """Rotate a refresh token and issue a replacement token pair."""

        # Validate the signed token before accessing the database.
        user_id, family_id = self._decode_refresh_claims(token)

        # Hash the presented token to find its database record.
        token_hash = hash_refresh_token(token)

        # These flags allow security actions to commit before raising errors.
        reuse_detected = False
        account_invalid = False
        response: TokenResponse | None = None

        async with self.session.begin():
            # Lock the token row to prevent concurrent successful rotations.
            stored_token = (
                await self.refresh_token_repository.get_by_token_hash_for_update(
                    token_hash,
                )
            )

            if stored_token is None:
                raise UnauthorizedError(
                    "Invalid or expired refresh token.",
                    code="INVALID_REFRESH_TOKEN",
                )

            # Verify that the stored record matches the signed JWT claims.
            if stored_token.user_id != user_id or stored_token.family_id != family_id:
                raise UnauthorizedError(
                    "Invalid or expired refresh token.",
                    code="INVALID_REFRESH_TOKEN",
                )

            # Reuse of a rotated token indicates possible token theft.
            if stored_token.rotated_at is not None:
                await self.refresh_token_repository.revoke_family(family_id)
                reuse_detected = True

            elif (
                stored_token.revoked_at is not None
                or stored_token.expires_at <= datetime.now(UTC)
            ):
                raise UnauthorizedError(
                    "Invalid or expired refresh token.",
                    code="INVALID_REFRESH_TOKEN",
                )

            else:
                # Verify that the account still exists and is active.
                user = await self.user_repository.get_by_id(user_id)

                if user is None or not user.is_active:
                    # Revoke all sessions belonging to an invalid account.
                    await self.refresh_token_repository.revoke_family(
                        family_id,
                    )
                    account_invalid = True

                else:
                    now = datetime.now(UTC)

                    # Mark the presented refresh token as rotated.
                    stored_token.rotated_at = now

                    await self.refresh_token_repository.update(stored_token)

                    # Generate a replacement refresh token in the existing family.
                    new_refresh_token = create_refresh_token(user_id, family_id)

                    # Store its expiration in the database.
                    expires_at = datetime.now(UTC) + timedelta(
                        days=settings.refresh_token_expire_days,
                    )

                    new_refresh_record = RefreshToken(
                        user_id=user_id,
                        family_id=family_id,
                        token_hash=hash_refresh_token(new_refresh_token),
                        expires_at=expires_at,
                    )

                    await self.refresh_token_repository.create(
                        new_refresh_record,
                    )

                    # Issue a new short-lived access token.
                    access_token = create_access_token(user_id)

                    response = TokenResponse(
                        access_token=access_token,
                        refresh_token=new_refresh_token,
                    )

        # These checks happen after the transaction exits.
        # This ensures token-family revocation is committed before an error
        # is raised to the caller.
        if reuse_detected:
            raise UnauthorizedError(
                "Refresh-token reuse detected. The token family has been revoked.",
                code="REFRESH_TOKEN_REUSE_DETECTED",
            )

        if account_invalid:
            raise UnauthorizedError(
                "The account is inactive or no longer available.",
                code="ACCOUNT_INACTIVE",
            )

        if response is None:
            raise UnauthorizedError(
                "Unable to refresh authentication tokens.",
                code="INVALID_REFRESH_TOKEN",
            )

        return response

    async def logout(self, token: str) -> None:
        """Revoke the complete refresh-token family associated with a token."""

        # Validate the signed refresh token and extract its family ID.
        _, family_id = self._decode_refresh_claims(token)

        async with self.session.begin():
            # Revoke every active token belonging to this family.
            # Repeating logout is safe because revocation is idempotent.
            await self.refresh_token_repository.revoke_family(family_id)
