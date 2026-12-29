"""Tests for refresh token repository operations."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.refresh_token import RefreshToken
from app.repositories.refresh_token import RefreshTokenRepository


@pytest.fixture
def mock_session() -> MagicMock:
    """Create a mock async database session."""

    session = MagicMock()

    # MOCK ASYNC DATABASE OPERATIONS USED BY THE REPOSITORY.
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    return session


@pytest.fixture
def repository(mock_session: MagicMock) -> RefreshTokenRepository:
    """Create a refresh token repository instance."""

    # INJECT THE MOCK SESSION TO AVOID REAL DATABASE OPERATIONS.
    return RefreshTokenRepository(mock_session)


@pytest.fixture
def refresh_token() -> RefreshToken:
    """Create a mock refresh token record."""

    # CREATE A MOCK TOKEN WITH THE ATTRIBUTES REQUIRED BY THE REPOSITORY.
    token = MagicMock(spec=RefreshToken)
    token.id = uuid4()
    token.user_id = uuid4()
    token.family_id = uuid4()
    token.token_hash = "hashed_refresh_token"
    token.expires_at = datetime.now(UTC) + timedelta(days=7)
    token.rotated_at = None
    token.revoked_at = None
    token.created_at = datetime.now(UTC)

    return token


@pytest.mark.asyncio
async def test_get_by_id_returns_token(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test retrieving an existing refresh token by its UUID."""

    # MOCK THE QUERY RESULT TO RETURN THE REQUESTED TOKEN.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = refresh_token
    mock_session.execute.return_value = mock_result

    # REQUEST THE TOKEN USING ITS UUID.
    result = await repository.get_by_id(refresh_token.id)

    # VERIFY THE CORRECT TOKEN IS RETURNED.
    assert result is refresh_token
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test retrieving a refresh token that does not exist."""

    # MOCK THE QUERY RESULT TO REPRESENT A MISSING TOKEN.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # REQUEST A TOKEN THAT DOES NOT EXIST.
    result = await repository.get_by_id(refresh_token.id)

    # VERIFY NONE IS RETURNED.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_token_hash_returns_token(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test retrieving a refresh token using its stored hash."""

    # MOCK THE QUERY RESULT TO RETURN THE MATCHING TOKEN.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = refresh_token
    mock_session.execute.return_value = mock_result

    # REQUEST THE TOKEN USING ITS HASH.
    result = await repository.get_by_token_hash(refresh_token.token_hash)

    # VERIFY THE MATCHING TOKEN IS RETURNED.
    assert result is refresh_token
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_token_hash_returns_none(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
) -> None:
    """Test retrieving a refresh token with an unknown hash."""

    # MOCK THE QUERY RESULT TO REPRESENT AN UNKNOWN TOKEN HASH.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # REQUEST A TOKEN USING AN UNKNOWN HASH.
    result = await repository.get_by_token_hash("unknown_hash")

    # VERIFY NONE IS RETURNED.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_token_hash_for_update_returns_token(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test retrieving and locking a refresh token by its hash."""

    # MOCK THE QUERY RESULT TO RETURN THE MATCHING TOKEN.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = refresh_token
    mock_session.execute.return_value = mock_result

    # REQUEST THE TOKEN FOR A ROTATION OPERATION.
    result = await repository.get_by_token_hash_for_update(
        refresh_token.token_hash,
    )

    # VERIFY THE TOKEN IS RETURNED.
    assert result is refresh_token
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_token_hash_for_update_returns_none(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
) -> None:
    """Test locking a refresh token that does not exist."""

    # MOCK THE QUERY RESULT TO REPRESENT A MISSING TOKEN.
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    # REQUEST A NON-EXISTING TOKEN FOR UPDATE.
    result = await repository.get_by_token_hash_for_update("unknown_hash")

    # VERIFY NONE IS RETURNED.
    assert result is None
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_family_id_returns_tokens(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test retrieving all refresh tokens belonging to a family."""

    # MOCK THE QUERY RESULT TO RETURN TOKEN FAMILY RECORDS.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [refresh_token]
    mock_session.execute.return_value = mock_result

    # REQUEST ALL TOKENS BELONGING TO THE FAMILY.
    result = await repository.get_by_family_id(refresh_token.family_id)

    # VERIFY THE FAMILY TOKENS ARE RETURNED.
    assert result == [refresh_token]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_family_id_returns_empty_list(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test retrieving a family that contains no refresh tokens."""

    # MOCK THE QUERY RESULT TO RETURN AN EMPTY COLLECTION.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    # REQUEST TOKENS FOR A FAMILY WITHOUT RECORDS.
    result = await repository.get_by_family_id(refresh_token.family_id)

    # VERIFY AN EMPTY LIST IS RETURNED.
    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_family_id_for_update_returns_tokens(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test retrieving and locking all tokens belonging to a family."""

    # MOCK THE QUERY RESULT TO RETURN FAMILY TOKEN RECORDS.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [refresh_token]
    mock_session.execute.return_value = mock_result

    # REQUEST THE FAMILY TOKENS FOR A REVOCATION OPERATION.
    result = await repository.get_by_family_id_for_update(
        refresh_token.family_id,
    )

    # VERIFY THE FAMILY TOKENS ARE RETURNED.
    assert result == [refresh_token]
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_family_id_for_update_returns_empty_list(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test locking a family that contains no refresh tokens."""

    # MOCK THE QUERY RESULT TO RETURN NO FAMILY RECORDS.
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    # REQUEST TOKENS FOR AN EMPTY FAMILY.
    result = await repository.get_by_family_id_for_update(
        refresh_token.family_id,
    )

    # VERIFY AN EMPTY LIST IS RETURNED.
    assert result == []
    mock_session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_adds_and_flushes_token(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test creating a refresh token record."""

    # CREATE THE REFRESH TOKEN THROUGH THE REPOSITORY.
    result = await repository.create(refresh_token)

    # VERIFY THE TOKEN IS ADDED TO THE DATABASE SESSION.
    assert result is refresh_token
    mock_session.add.assert_called_once_with(refresh_token)

    # VERIFY THE SESSION IS FLUSHED AND THE TOKEN IS REFRESHED.
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(refresh_token)

    # VERIFY THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_update_flushes_and_refreshes_token(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test updating an existing refresh token record."""

    # SIMULATE A TOKEN ROTATION UPDATE.
    refresh_token.rotated_at = datetime.now(UTC)

    # UPDATE THE TOKEN THROUGH THE REPOSITORY.
    result = await repository.update(refresh_token)

    # VERIFY THE SESSION IS FLUSHED AND THE TOKEN IS REFRESHED.
    assert result is refresh_token
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(refresh_token)

    # VERIFY THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_revoke_family_executes_update_and_flushes(
    repository: RefreshTokenRepository,
    mock_session: MagicMock,
    refresh_token: RefreshToken,
) -> None:
    """Test revoking all active refresh tokens in a family."""

    # REVOKE ALL ACTIVE TOKENS BELONGING TO THE FAMILY.
    await repository.revoke_family(refresh_token.family_id)

    # VERIFY THE BULK UPDATE IS EXECUTED.
    mock_session.execute.assert_awaited_once()

    # VERIFY THE SESSION IS FLUSHED AFTER THE UPDATE.
    mock_session.flush.assert_awaited_once()

    # VERIFY THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()

    # VERIFY BULK UPDATE DOES NOT SYNCHRONIZE THE ORM IDENTITY MAP.
    statement = mock_session.execute.await_args.args[0]
    assert statement._execution_options["synchronize_session"] is False
