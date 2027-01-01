"""Tests for the AuthService."""

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, UnauthorizedError
from app.db.models import RefreshToken, User
from app.schemas.auth import LoginRequest
from app.schemas.user import UserCreate
from app.services.auth import AuthService


def get_call_args(mock: MagicMock) -> tuple[Any, ...]:
    """Return positional arguments from a synchronous mock call."""

    call = mock.call_args
    assert call is not None, "Expected mock to have been called."
    return call.args


def get_await_args(mock: AsyncMock) -> tuple[Any, ...]:
    """Return positional arguments from an asynchronous mock call."""

    call = mock.await_args
    assert call is not None, "Expected mock to have been awaited."
    return call.args


@pytest.fixture
def mock_session() -> AsyncMock:
    """Provide a mocked asynchronous SQLAlchemy session."""

    # AuthService uses session.begin() as an asynchronous context manager.
    # Mock its entry and exit methods so tests can exercise transaction
    # boundaries without connecting to a real database.
    session = AsyncMock(spec=AsyncSession)

    transaction = MagicMock()
    transaction.__aenter__ = AsyncMock(return_value=None)
    transaction.__aexit__ = AsyncMock(return_value=False)

    session.begin.return_value = transaction

    return session


@pytest.fixture
def user() -> User:
    """Provide a sample ORM user for authentication tests."""

    # Use a real User model instance so the service receives an object
    # with the same attributes as a user returned by the repository.
    return User(
        id=uuid4(),
        email="aman@example.com",
        password_hash="hashed_password",
        full_name="Aman",
        is_active=True,
    )


@pytest.fixture
def user_data() -> UserCreate:
    """Provide valid user registration input."""

    # Keep the registration payload valid according to the Pydantic schema.
    return UserCreate(
        email="aman@example.com",
        password="StrongPassword123",
        full_name="Aman",
    )


@pytest.mark.asyncio
async def test_register_creates_user_and_initial_tokens(
    mock_session: AsyncMock,
    user: User,
    user_data: UserCreate,
) -> None:
    """Test successful registration and initial token creation."""

    # Replace repositories and security functions with mocks.
    # This isolates AuthService business logic from database access
    # and cryptographic implementation details.
    with (
        patch("app.services.auth.UserRepository") as user_repository_class,
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.hash_password",
            return_value="hashed_password",
        ) as hash_password_mock,
        patch(
            "app.services.auth.create_refresh_token",
            return_value="raw-refresh-token",
        ) as create_refresh_token_mock,
        patch(
            "app.services.auth.hash_refresh_token",
            return_value="hashed-refresh-token",
        ) as hash_refresh_token_mock,
        patch(
            "app.services.auth.create_access_token",
            return_value="access-token",
        ) as create_access_token_mock,
    ):
        # Configure the user repository to simulate a new email address.
        user_repository = user_repository_class.return_value
        user_repository.get_by_email = AsyncMock(return_value=None)

        # Simulate successful persistence and return the created user.
        user_repository.create = AsyncMock(return_value=user)

        # Configure refresh-token persistence.
        refresh_repository = refresh_repository_class.return_value
        refresh_repository.create = AsyncMock()

        service = AuthService(mock_session)

        # Execute the registration operation.
        response = await service.register(user_data)

    # Verify that the service checks for an existing email first.
    user_repository.get_by_email.assert_awaited_once_with(
        "aman@example.com",
    )

    # Verify that the submitted password is hashed before persistence.
    hash_password_mock.assert_called_once_with(user_data.password)

    # Inspect the User instance passed to the repository.
    created_user = get_await_args(user_repository.create)[0]

    assert created_user.email == "aman@example.com"
    assert created_user.password_hash == "hashed_password"
    assert created_user.full_name == "Aman"

    # A new registration must start a new refresh-token family.
    create_refresh_token_mock.assert_called_once()
    refresh_token_args = get_call_args(create_refresh_token_mock)
    assert refresh_token_args[0] == user.id

    # Inspect the database record created for the refresh token.
    refresh_record = get_await_args(refresh_repository.create)[0]

    # The refresh-token record must belong to the newly registered user.
    assert refresh_record.user_id == user.id

    # The token family ID must match the family embedded in the JWT.
    assert refresh_record.family_id == refresh_token_args[1]

    # Only the token hash is persisted in the database.
    # The raw refresh token must never be stored directly.
    assert refresh_record.token_hash == "hashed-refresh-token"
    hash_refresh_token_mock.assert_called_once_with("raw-refresh-token")

    # The stored refresh token must have an expiration timestamp.
    assert refresh_record.expires_at is not None

    # Verify that the response contains the issued token pair.
    create_access_token_mock.assert_called_once_with(user.id)

    assert response.access_token == "access-token"
    assert response.refresh_token == "raw-refresh-token"
    assert response.token_type == "bearer"

    # User creation and refresh-token persistence must share a transaction.
    mock_session.begin.assert_called_once()


@pytest.mark.asyncio
async def test_register_raises_conflict_for_existing_email(
    mock_session: AsyncMock,
    user: User,
    user_data: UserCreate,
) -> None:
    """Test registration when the email address is already registered."""

    with (
        patch("app.services.auth.UserRepository") as user_repository_class,
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
    ):
        # Simulate an existing account returned by the email lookup.
        user_repository = user_repository_class.return_value
        user_repository.get_by_email = AsyncMock(return_value=user)
        user_repository.create = AsyncMock()

        refresh_repository = refresh_repository_class.return_value
        refresh_repository.create = AsyncMock()

        service = AuthService(mock_session)

        # Registration must stop and raise a service-level conflict.
        with pytest.raises(ConflictError) as exc_info:
            await service.register(user_data)

    assert exc_info.value.code == "USER_EMAIL_ALREADY_EXISTS"

    # No user or refresh-token record should be created for an
    # email address that already belongs to another account.
    user_repository.create.assert_not_awaited()
    refresh_repository.create.assert_not_awaited()

    mock_session.begin.assert_called_once()


@pytest.mark.asyncio
async def test_register_handles_duplicate_email_integrity_error(
    mock_session: AsyncMock,
    user_data: UserCreate,
) -> None:
    """Test handling a database uniqueness violation during registration."""

    with (
        patch("app.services.auth.UserRepository") as user_repository_class,
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
    ):
        # Simulate the initial lookup finding no existing account.
        user_repository = user_repository_class.return_value
        user_repository.get_by_email = AsyncMock(return_value=None)

        # Simulate the database rejecting the insert because another
        # concurrent request registered the same email first.
        user_repository.create = AsyncMock(
            side_effect=IntegrityError(
                "duplicate email",
                {},
                Exception("unique constraint violation"),
            ),
        )

        refresh_repository = refresh_repository_class.return_value
        refresh_repository.create = AsyncMock()

        service = AuthService(mock_session)

        # Translate the raw SQLAlchemy exception into an application conflict.
        with pytest.raises(ConflictError) as exc_info:
            await service.register(user_data)

    assert exc_info.value.code == "USER_EMAIL_ALREADY_EXISTS"

    # User insertion was attempted, but the database rejected it.
    user_repository.create.assert_awaited_once()

    # Refresh-token persistence must not happen after user insertion fails.
    refresh_repository.create.assert_not_awaited()

    # The failed registration transaction must be rolled back.
    mock_session.begin.assert_called_once()


@pytest.fixture
def login_credentials() -> LoginRequest:
    """Provide valid login credentials."""

    return LoginRequest(
        email="aman@example.com",
        password="StrongPassword123",
    )


@pytest.mark.asyncio
async def test_login_successfully_authenticates_user(
    mock_session: AsyncMock,
    user: User,
    login_credentials: LoginRequest,
) -> None:
    """Test successful authentication and initial token issuance."""

    with (
        patch("app.services.auth.UserRepository") as user_repository_class,
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.verify_password",
            return_value=True,
        ) as verify_password_mock,
        patch(
            "app.services.auth.create_refresh_token",
            return_value="raw-refresh-token",
        ) as create_refresh_token_mock,
        patch(
            "app.services.auth.hash_refresh_token",
            return_value="hashed-refresh-token",
        ) as hash_refresh_token_mock,
        patch(
            "app.services.auth.create_access_token",
            return_value="access-token",
        ) as create_access_token_mock,
    ):
        # Simulate finding an existing account by email.
        user_repository = user_repository_class.return_value
        user_repository.get_by_email = AsyncMock(return_value=user)

        # Simulate successful persistence of the refresh-token record.
        refresh_repository = refresh_repository_class.return_value
        refresh_repository.create = AsyncMock()

        service = AuthService(mock_session)

        response = await service.login(login_credentials)

    user_repository.get_by_email.assert_awaited_once_with(
        "aman@example.com",
    )

    # Password verification must use the submitted password and stored hash.
    verify_password_mock.assert_called_once_with(
        login_credentials.password,
        user.password_hash,
    )

    # A new login must generate a separate refresh-token family.
    create_refresh_token_mock.assert_called_once()
    refresh_token_args = get_call_args(create_refresh_token_mock)
    assert refresh_token_args[0] == user.id

    # Verify that only the hash of the refresh token is persisted.
    hash_refresh_token_mock.assert_called_once_with("raw-refresh-token")

    refresh_record = get_await_args(refresh_repository.create)[0]

    assert refresh_record.user_id == user.id
    assert refresh_record.family_id == refresh_token_args[1]
    assert refresh_record.token_hash == "hashed-refresh-token"
    assert refresh_record.expires_at is not None

    # Verify that the client receives the access and refresh tokens.
    create_access_token_mock.assert_called_once_with(user.id)

    assert response.access_token == "access-token"
    assert response.refresh_token == "raw-refresh-token"
    assert response.token_type == "bearer"

    mock_session.begin.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("account_exists", "password_matches", "account_active"),
    [
        (False, False, False),
        (True, False, True),
        (True, True, False),
    ],
    ids=[
        "unknown-email",
        "incorrect-password",
        "inactive-account",
    ],
)
async def test_login_rejects_invalid_credentials(
    mock_session: AsyncMock,
    user: User,
    login_credentials: LoginRequest,
    account_exists: bool,
    password_matches: bool,
    account_active: bool,
) -> None:
    """Test that invalid credentials and inactive accounts are rejected."""

    # Configure the account state for the current parameterized scenario.
    user.is_active = account_active
    account = user if account_exists else None

    with (
        patch("app.services.auth.UserRepository") as user_repository_class,
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.verify_password",
            return_value=password_matches,
        ) as verify_password_mock,
        patch("app.services.auth.create_refresh_token") as create_refresh_mock,
        patch("app.services.auth.create_access_token") as create_access_mock,
    ):
        user_repository = user_repository_class.return_value
        user_repository.get_by_email = AsyncMock(return_value=account)

        refresh_repository = refresh_repository_class.return_value
        refresh_repository.create = AsyncMock()

        service = AuthService(mock_session)

        with pytest.raises(UnauthorizedError) as exc_info:
            await service.login(login_credentials)

    assert exc_info.value.code == "INVALID_CREDENTIALS"

    # No refresh-token record or JWT should be created after authentication fails.
    refresh_repository.create.assert_not_awaited()
    create_refresh_mock.assert_not_called()
    create_access_mock.assert_not_called()

    # Password verification is skipped when no account exists.
    if account_exists:
        verify_password_mock.assert_called_once_with(
            login_credentials.password,
            user.password_hash,
        )
    else:
        verify_password_mock.assert_not_called()

    mock_session.begin.assert_called_once()


@pytest.mark.asyncio
async def test_refresh_successfully_rotates_token(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test successful refresh-token rotation."""

    family_id = uuid4()

    # Create an existing database record for the presented refresh token.
    stored_token = RefreshToken(
        id=uuid4(),
        user_id=user.id,
        family_id=family_id,
        token_hash="old-token-hash",
        expires_at=datetime.now(UTC) + timedelta(days=10),
        rotated_at=None,
        revoked_at=None,
    )

    with (
        patch("app.services.auth.UserRepository") as user_repository_class,
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.decode_token",
            return_value={
                "sub": str(user.id),
                "family_id": str(family_id),
                "type": "refresh",
            },
        ),
        patch(
            "app.services.auth.create_refresh_token",
            return_value="new-refresh-token",
        ) as create_refresh_token_mock,
        patch(
            "app.services.auth.hash_refresh_token",
            side_effect=[
                "old-token-hash",
                "new-token-hash",
            ],
        ),
        patch(
            "app.services.auth.create_access_token",
            return_value="new-access-token",
        ) as create_access_token_mock,
    ):
        user_repository = user_repository_class.return_value
        user_repository.get_by_id = AsyncMock(return_value=user)

        refresh_repository = refresh_repository_class.return_value
        refresh_repository.get_by_token_hash_for_update = AsyncMock(
            return_value=stored_token,
        )
        refresh_repository.update = AsyncMock(return_value=stored_token)
        refresh_repository.create = AsyncMock()
        refresh_repository.revoke_family = AsyncMock()

        service = AuthService(mock_session)

        response = await service.refresh("old-refresh-token")

    # The presented token must be retrieved under a row lock.
    refresh_repository.get_by_token_hash_for_update.assert_awaited_once_with(
        "old-token-hash",
    )

    # The original token must be marked as rotated.
    assert stored_token.rotated_at is not None
    refresh_repository.update.assert_awaited_once_with(stored_token)

    # The replacement must retain the original token family.
    create_refresh_token_mock.assert_called_once_with(
        user.id,
        family_id,
    )

    new_record = get_await_args(refresh_repository.create)[0]

    assert new_record.user_id == user.id
    assert new_record.family_id == family_id
    assert new_record.token_hash == "new-token-hash"
    assert new_record.expires_at is not None

    # A new access token must be issued for the authenticated user.
    create_access_token_mock.assert_called_once_with(user.id)

    assert response.access_token == "new-access-token"
    assert response.refresh_token == "new-refresh-token"

    # Successful rotation must not revoke the token family.
    refresh_repository.revoke_family.assert_not_awaited()

    mock_session.begin.assert_called_once()


@pytest.mark.asyncio
async def test_refresh_rejects_unknown_token(
    mock_session: AsyncMock,
) -> None:
    """Test refreshing with a token that has no database record."""

    user_id = uuid4()
    family_id = uuid4()

    with (
        patch("app.services.auth.UserRepository"),
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.decode_token",
            return_value={
                "sub": str(user_id),
                "family_id": str(family_id),
                "type": "refresh",
            },
        ),
        patch(
            "app.services.auth.hash_refresh_token",
            return_value="unknown-token-hash",
        ),
    ):
        refresh_repository = refresh_repository_class.return_value
        refresh_repository.get_by_token_hash_for_update = AsyncMock(
            return_value=None,
        )
        refresh_repository.create = AsyncMock()
        refresh_repository.revoke_family = AsyncMock()

        service = AuthService(mock_session)

        with pytest.raises(UnauthorizedError) as exc_info:
            await service.refresh("unknown-refresh-token")

    assert exc_info.value.code == "INVALID_REFRESH_TOKEN"

    # No token should be created or revoked for an unknown record.
    refresh_repository.create.assert_not_awaited()
    refresh_repository.revoke_family.assert_not_awaited()


@pytest.mark.asyncio
async def test_refresh_rejects_already_revoked_token(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test that a revoked token cannot be refreshed."""

    family_id = uuid4()

    stored_token = RefreshToken(
        id=uuid4(),
        user_id=user.id,
        family_id=family_id,
        token_hash="revoked-token-hash",
        expires_at=datetime.now(UTC) + timedelta(days=10),
        rotated_at=None,
        revoked_at=datetime.now(UTC),
    )

    with (
        patch("app.services.auth.UserRepository"),
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.decode_token",
            return_value={
                "sub": str(user.id),
                "family_id": str(family_id),
                "type": "refresh",
            },
        ),
        patch(
            "app.services.auth.hash_refresh_token",
            return_value="revoked-token-hash",
        ),
    ):
        refresh_repository = refresh_repository_class.return_value
        refresh_repository.get_by_token_hash_for_update = AsyncMock(
            return_value=stored_token,
        )
        refresh_repository.create = AsyncMock()
        refresh_repository.revoke_family = AsyncMock()

        service = AuthService(mock_session)

        with pytest.raises(UnauthorizedError) as exc_info:
            await service.refresh("revoked-refresh-token")

    assert exc_info.value.code == "INVALID_REFRESH_TOKEN"

    refresh_repository.create.assert_not_awaited()
    refresh_repository.revoke_family.assert_not_awaited()


@pytest.mark.asyncio
async def test_refresh_rejects_expired_database_token(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test that a token expired in the database cannot be refreshed."""

    family_id = uuid4()

    stored_token = RefreshToken(
        id=uuid4(),
        user_id=user.id,
        family_id=family_id,
        token_hash="expired-token-hash",
        expires_at=datetime.now(UTC) - timedelta(days=1),
        rotated_at=None,
        revoked_at=None,
    )

    with (
        patch("app.services.auth.UserRepository"),
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.decode_token",
            return_value={
                "sub": str(user.id),
                "family_id": str(family_id),
                "type": "refresh",
            },
        ),
        patch(
            "app.services.auth.hash_refresh_token",
            return_value="expired-token-hash",
        ),
    ):
        refresh_repository = refresh_repository_class.return_value
        refresh_repository.get_by_token_hash_for_update = AsyncMock(
            return_value=stored_token,
        )
        refresh_repository.create = AsyncMock()
        refresh_repository.revoke_family = AsyncMock()

        service = AuthService(mock_session)

        with pytest.raises(UnauthorizedError) as exc_info:
            await service.refresh("expired-refresh-token")

    assert exc_info.value.code == "INVALID_REFRESH_TOKEN"

    refresh_repository.create.assert_not_awaited()
    refresh_repository.revoke_family.assert_not_awaited()


@pytest.mark.asyncio
async def test_refresh_detects_reuse_and_revokes_token_family(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test that reuse of a rotated token revokes its entire family."""

    family_id = uuid4()

    # A non-null rotated_at indicates that this token has already been used.
    stored_token = RefreshToken(
        id=uuid4(),
        user_id=user.id,
        family_id=family_id,
        token_hash="reused-token-hash",
        expires_at=datetime.now(UTC) + timedelta(days=10),
        rotated_at=datetime.now(UTC) - timedelta(minutes=1),
        revoked_at=None,
    )

    with (
        patch("app.services.auth.UserRepository"),
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.decode_token",
            return_value={
                "sub": str(user.id),
                "family_id": str(family_id),
                "type": "refresh",
            },
        ),
        patch(
            "app.services.auth.hash_refresh_token",
            return_value="reused-token-hash",
        ),
    ):
        refresh_repository = refresh_repository_class.return_value
        refresh_repository.get_by_token_hash_for_update = AsyncMock(
            return_value=stored_token,
        )
        refresh_repository.create = AsyncMock()
        refresh_repository.revoke_family = AsyncMock()

        service = AuthService(mock_session)

        with pytest.raises(UnauthorizedError) as exc_info:
            await service.refresh("reused-refresh-token")

    assert exc_info.value.code == "REFRESH_TOKEN_REUSE_DETECTED"

    # Every active token in the family must be revoked.
    refresh_repository.revoke_family.assert_awaited_once_with(family_id)

    # A reused token must never produce another token pair.
    refresh_repository.create.assert_not_awaited()

    # The transaction must exit before the service raises the error.
    # This allows the family revocation to commit.
    mock_session.begin.return_value.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
async def test_refresh_revokes_family_for_inactive_account(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test that an inactive account cannot continue its refresh session."""

    family_id = uuid4()
    user.is_active = False

    stored_token = RefreshToken(
        id=uuid4(),
        user_id=user.id,
        family_id=family_id,
        token_hash="inactive-account-token-hash",
        expires_at=datetime.now(UTC) + timedelta(days=10),
        rotated_at=None,
        revoked_at=None,
    )

    with (
        patch("app.services.auth.UserRepository") as user_repository_class,
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.decode_token",
            return_value={
                "sub": str(user.id),
                "family_id": str(family_id),
                "type": "refresh",
            },
        ),
        patch(
            "app.services.auth.hash_refresh_token",
            return_value="inactive-account-token-hash",
        ),
    ):
        user_repository = user_repository_class.return_value
        user_repository.get_by_id = AsyncMock(return_value=user)

        refresh_repository = refresh_repository_class.return_value
        refresh_repository.get_by_token_hash_for_update = AsyncMock(
            return_value=stored_token,
        )
        refresh_repository.create = AsyncMock()
        refresh_repository.revoke_family = AsyncMock()

        service = AuthService(mock_session)

        with pytest.raises(UnauthorizedError) as exc_info:
            await service.refresh("inactive-account-refresh-token")

    assert exc_info.value.code == "ACCOUNT_INACTIVE"

    # Revoking the family prevents an inactive account from continuing
    # to use any refresh token belonging to this login session.
    refresh_repository.revoke_family.assert_awaited_once_with(family_id)

    refresh_repository.create.assert_not_awaited()

    # The revocation transaction must finish before the error is raised.
    mock_session.begin.return_value.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
async def test_refresh_rejects_invalid_jwt(
    mock_session: AsyncMock,
) -> None:
    """Test that an invalidly signed refresh token is rejected."""

    from jwt import InvalidTokenError

    with (
        patch("app.services.auth.UserRepository"),
        patch("app.services.auth.RefreshTokenRepository"),
        patch(
            "app.services.auth.decode_token",
            side_effect=InvalidTokenError("Invalid signature."),
        ),
    ):
        service = AuthService(mock_session)

        with pytest.raises(UnauthorizedError) as exc_info:
            await service.refresh("invalid-jwt")

    assert exc_info.value.code == "INVALID_REFRESH_TOKEN"

    # Invalid JWTs must be rejected before opening a database transaction.
    mock_session.begin.assert_not_called()


@pytest.mark.asyncio
async def test_logout_revokes_entire_token_family(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test that logout revokes every active token in a family."""

    family_id = uuid4()

    with (
        patch("app.services.auth.UserRepository"),
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.decode_token",
            return_value={
                "sub": str(user.id),
                "family_id": str(family_id),
                "type": "refresh",
            },
        ),
    ):
        refresh_repository = refresh_repository_class.return_value
        refresh_repository.revoke_family = AsyncMock()

        service = AuthService(mock_session)

        await service.logout("valid-refresh-token")

    # Logout must revoke the complete family, not just the presented token.
    refresh_repository.revoke_family.assert_awaited_once_with(family_id)

    mock_session.begin.assert_called_once()


@pytest.mark.asyncio
async def test_logout_rejects_invalid_refresh_token(
    mock_session: AsyncMock,
) -> None:
    """Test that logout rejects an invalid refresh token."""

    from jwt import InvalidTokenError

    with (
        patch("app.services.auth.UserRepository"),
        patch(
            "app.services.auth.RefreshTokenRepository",
        ) as refresh_repository_class,
        patch(
            "app.services.auth.decode_token",
            side_effect=InvalidTokenError("Invalid signature."),
        ),
    ):
        refresh_repository = refresh_repository_class.return_value
        refresh_repository.revoke_family = AsyncMock()

        service = AuthService(mock_session)

        with pytest.raises(UnauthorizedError) as exc_info:
            await service.logout("invalid-refresh-token")

    assert exc_info.value.code == "INVALID_REFRESH_TOKEN"

    # An invalid token must not be allowed to trigger family revocation.
    refresh_repository.revoke_family.assert_not_awaited()

    mock_session.begin.assert_not_called()
