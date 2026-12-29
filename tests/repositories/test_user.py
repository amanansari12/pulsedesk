"""Tests for the UserRepository."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User
from app.repositories.user import UserRepository


@pytest.fixture
def mock_session() -> AsyncMock:
    """Provide a mocked asynchronous database session."""

    return AsyncMock(spec=AsyncSession)


@pytest.mark.asyncio
async def test_get_by_id_returns_user(mock_session: AsyncMock) -> None:
    """Test retrieving an existing user by their UUID."""

    user_id = uuid4()

    user = User(
        id=user_id,
        email="aman@example.com",
        password_hash="hashed_password",
        full_name="Aman",
    )

    result = MagicMock()
    result.scalar_one_or_none.return_value = user

    mock_session.execute.return_value = result

    repository = UserRepository(mock_session)

    actual = await repository.get_by_id(user_id)

    assert actual is user
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none_when_user_does_not_exist(
    mock_session: AsyncMock,
) -> None:
    """Test retrieving a user that does not exist by UUID."""

    user_id = uuid4()

    result = MagicMock()
    result.scalar_one_or_none.return_value = None

    mock_session.execute.return_value = result

    repository = UserRepository(mock_session)

    actual = await repository.get_by_id(user_id)

    assert actual is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_email_returns_user(mock_session: AsyncMock) -> None:
    """Test retrieving an existing user by their email address."""

    email = "aman@example.com"

    user = User(
        id=uuid4(),
        email=email,
        password_hash="hashed_password",
        full_name="Aman",
    )

    result = MagicMock()
    result.scalar_one_or_none.return_value = user

    mock_session.execute.return_value = result

    repository = UserRepository(mock_session)

    actual = await repository.get_by_email(email)

    assert actual is user
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_email_returns_none_when_user_does_not_exist(
    mock_session: AsyncMock,
) -> None:
    """Test retrieving a user that does not exist by email."""

    email = "unknown@example.com"

    result = MagicMock()
    result.scalar_one_or_none.return_value = None

    mock_session.execute.return_value = result

    repository = UserRepository(mock_session)

    actual = await repository.get_by_email(email)

    assert actual is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_user(mock_session: AsyncMock) -> None:
    """Test creating a user."""

    user = User(
        id=uuid4(),
        email="newuser@example.com",
        password_hash="hashed_password",
        full_name="New User",
    )

    repository = UserRepository(mock_session)

    actual = await repository.create(user)

    mock_session.add.assert_called_once_with(user)
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(user)

    assert actual is user


@pytest.mark.asyncio
async def test_create_user_returns_same_instance(
    mock_session: AsyncMock,
) -> None:
    """Test that create returns the original user instance."""

    user = User(
        id=uuid4(),
        email="another@example.com",
        password_hash="hashed_password",
        full_name="Another User",
    )

    repository = UserRepository(mock_session)

    actual = await repository.create(user)

    assert actual is user


@pytest.mark.asyncio
async def test_update_user(mock_session: AsyncMock) -> None:
    """Test updating an existing user."""

    user = User(
        id=uuid4(),
        email="aman@example.com",
        password_hash="hashed_password",
        full_name="Aman",
    )

    user.full_name = "Updated Aman"

    repository = UserRepository(mock_session)

    actual = await repository.update(user)

    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(user)

    assert actual is user
    assert actual.full_name == "Updated Aman"


@pytest.mark.asyncio
async def test_delete_user(mock_session: AsyncMock) -> None:
    """Test deleting an existing user."""

    user = User(
        id=uuid4(),
        email="aman@example.com",
        password_hash="hashed_password",
        full_name="Aman",
    )

    repository = UserRepository(mock_session)

    await repository.delete(user)

    mock_session.delete.assert_awaited_once_with(user)
    mock_session.flush.assert_awaited_once()
