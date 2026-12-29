"""Tests for the UserService."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.db.models import User
from app.schemas.user import UserUpdate
from app.services.user import UserService


@pytest.fixture
def mock_session() -> AsyncMock:
    """Provide a mocked asynchronous database session."""

    # Mock AsyncSession so tests do not require a real database connection.
    session = AsyncMock(spec=AsyncSession)

    # session.begin() returns an asynchronous context manager.
    # Mock its entry and exit methods to simulate transaction boundaries.
    transaction = MagicMock()
    transaction.__aenter__ = AsyncMock(return_value=None)
    transaction.__aexit__ = AsyncMock(return_value=False)

    session.begin.return_value = transaction

    return session


@pytest.fixture
def user() -> User:
    """Provide a sample user for service tests."""

    # Use a real ORM instance to verify that the service
    # correctly modifies user attributes.
    return User(
        id=uuid4(),
        email="aman@example.com",
        password_hash="hashed_password",
        full_name="Aman",
        is_active=True,
    )


def configure_user_result(
    mock_session: AsyncMock,
    user: User | None,
) -> None:
    """Configure the mocked database query result."""

    # SQLAlchemy execute() returns a result object.
    # scalar_one_or_none() extracts the User instance or None.
    result = MagicMock()
    result.scalar_one_or_none.return_value = user

    mock_session.execute.return_value = result


@pytest.mark.asyncio
async def test_get_user_by_id_returns_user(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test retrieving an existing user by UUID."""

    configure_user_result(mock_session, user)

    service = UserService(mock_session)

    actual = await service.get_user_by_id(user.id)

    # The service should return the exact ORM instance retrieved by the repository.
    assert actual is user

    # Verify that the repository executed the database query.
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_user_by_id_raises_not_found(
    mock_session: AsyncMock,
) -> None:
    """Test retrieving a nonexistent user by UUID."""

    # Simulate a database query that finds no matching user.
    configure_user_result(mock_session, None)

    service = UserService(mock_session)

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_user_by_id(uuid4())

    # Verify the service raises the expected application-level error code.
    assert exc_info.value.code == "USER_NOT_FOUND"


@pytest.mark.asyncio
async def test_get_user_by_email_returns_user(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test retrieving an existing user by email address."""

    configure_user_result(mock_session, user)

    service = UserService(mock_session)

    actual = await service.get_user_by_email(user.email)

    # Verify that the retrieved user is returned without unnecessary conversion.
    assert actual is user
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_user_by_email_raises_not_found(
    mock_session: AsyncMock,
) -> None:
    """Test retrieving a nonexistent user by email address."""

    configure_user_result(mock_session, None)

    service = UserService(mock_session)

    with pytest.raises(NotFoundError) as exc_info:
        await service.get_user_by_email("unknown@example.com")

    assert exc_info.value.code == "USER_NOT_FOUND"


@pytest.mark.asyncio
async def test_update_user_updates_full_name(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test updating a user's full name."""

    configure_user_result(mock_session, user)

    service = UserService(mock_session)

    actual = await service.update_user(
        user.id,
        UserUpdate(full_name="Updated Aman"),
    )

    # Verify that the existing ORM instance was modified.
    assert actual is user
    assert actual.full_name == "Updated Aman"

    # Verify that the operation entered a transaction.
    mock_session.begin.assert_called_once()

    # Repository update() should flush and refresh the modified user.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(user)


@pytest.mark.asyncio
async def test_update_user_updates_email(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test updating a user's email address."""

    configure_user_result(mock_session, user)

    service = UserService(mock_session)

    actual = await service.update_user(
        user.id,
        UserUpdate(email="updated@example.com"),
    )

    assert actual.email == "updated@example.com"

    # Profile modifications must execute inside a transaction.
    mock_session.begin.assert_called_once()


@pytest.mark.asyncio
async def test_update_user_with_empty_data_does_not_modify_user(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test that an empty PATCH payload leaves the user unchanged."""

    configure_user_result(mock_session, user)

    service = UserService(mock_session)

    actual = await service.update_user(
        user.id,
        UserUpdate(),
    )

    # An empty PATCH payload must not overwrite existing profile fields.
    assert actual is user
    assert actual.full_name == "Aman"
    assert actual.email == "aman@example.com"

    # The service still enters its transaction, but does not persist changes.
    mock_session.begin.assert_called_once()
    mock_session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_user_raises_not_found(
    mock_session: AsyncMock,
) -> None:
    """Test updating a nonexistent user."""

    configure_user_result(mock_session, None)

    service = UserService(mock_session)

    with pytest.raises(NotFoundError):
        await service.update_user(
            uuid4(),
            UserUpdate(full_name="Updated Aman"),
        )

    # The update operation must still establish its transaction boundary.
    mock_session.begin.assert_called_once()


@pytest.mark.asyncio
async def test_update_user_raises_conflict_on_duplicate_email(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test handling a duplicate email database constraint violation."""

    configure_user_result(mock_session, user)

    # Simulate PostgreSQL rejecting an email that violates the unique constraint.
    mock_session.flush.side_effect = IntegrityError(
        "duplicate email",
        {},
        Exception("unique constraint violation"),
    )

    service = UserService(mock_session)

    with pytest.raises(ConflictError) as exc_info:
        await service.update_user(
            user.id,
            UserUpdate(email="existing@example.com"),
        )

    # The database exception should be translated into a service-level conflict.
    assert exc_info.value.code == "USER_EMAIL_ALREADY_EXISTS"


@pytest.mark.asyncio
async def test_deactivate_user(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test deactivating an active user."""

    configure_user_result(mock_session, user)

    service = UserService(mock_session)

    actual = await service.deactivate_user(user.id)

    # Deactivation should update the account status without deleting the user.
    assert actual is user
    assert actual.is_active is False

    mock_session.begin.assert_called_once()
    mock_session.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_deactivate_already_inactive_user(
    mock_session: AsyncMock,
    user: User,
) -> None:
    """Test deactivating a user who is already inactive."""

    # Set the initial state to inactive.
    user.is_active = False
    configure_user_result(mock_session, user)

    service = UserService(mock_session)

    actual = await service.deactivate_user(user.id)

    # Deactivation is idempotent: repeating it should not cause another update.
    assert actual is user
    assert actual.is_active is False

    mock_session.begin.assert_called_once()
    mock_session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_deactivate_user_raises_not_found(
    mock_session: AsyncMock,
) -> None:
    """Test deactivating a nonexistent user."""

    configure_user_result(mock_session, None)

    service = UserService(mock_session)

    with pytest.raises(NotFoundError):
        await service.deactivate_user(uuid4())

    # Verify that the deactivation operation established a transaction.
    mock_session.begin.assert_called_once()
