"""TESTS FOR TAG REPOSITORY DATABASE OPERATIONS."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.db.models.tag import Tag
from app.repositories.tag import TagRepository


@pytest.fixture
def mock_session() -> MagicMock:
    """CREATE A MOCK ASYNC DATABASE SESSION."""

    session = MagicMock()
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    session.delete = AsyncMock()

    return session


@pytest.fixture
def tag() -> Tag:
    """CREATE A MOCK TAG INSTANCE."""

    mock_tag = MagicMock(spec=Tag)
    mock_tag.id = uuid4()
    mock_tag.organization_id = uuid4()
    mock_tag.name = "billing"

    return mock_tag


@pytest.fixture
def tag_repository(mock_session: MagicMock) -> TagRepository:
    """CREATE A TAG REPOSITORY INSTANCE."""

    return TagRepository(mock_session)


# ---------------------------------------------------------------------------
# GET BY ID TESTS
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_by_id_returns_tag(
    tag_repository: TagRepository,
    mock_session: MagicMock,
    tag: Tag,
) -> None:
    """TEST THAT GET_BY_ID RETURNS THE MATCHING TAG."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = tag
    mock_session.execute.return_value = mock_result

    result = await tag_repository.get_by_id(
        tag_id=tag.id,
        organization_id=tag.organization_id,
    )

    assert result is tag
    mock_session.execute.assert_awaited_once()
    mock_result.scalar_one_or_none.assert_called_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none(
    tag_repository: TagRepository,
    mock_session: MagicMock,
) -> None:
    """TEST THAT GET_BY_ID RETURNS NONE WHEN TAG DOES NOT EXIST."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await tag_repository.get_by_id(
        tag_id=uuid4(),
        organization_id=uuid4(),
    )

    assert result is None
    mock_session.execute.assert_awaited_once()
    mock_result.scalar_one_or_none.assert_called_once()


# ---------------------------------------------------------------------------
# GET BY NAME TESTS
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_by_name_returns_tag(
    tag_repository: TagRepository,
    mock_session: MagicMock,
    tag: Tag,
) -> None:
    """TEST THAT GET_BY_NAME RETURNS THE MATCHING TAG."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = tag
    mock_session.execute.return_value = mock_result

    result = await tag_repository.get_by_name(
        name=tag.name,
        organization_id=tag.organization_id,
    )

    assert result is tag
    mock_session.execute.assert_awaited_once()
    mock_result.scalar_one_or_none.assert_called_once()


@pytest.mark.asyncio
async def test_get_by_name_returns_none(
    tag_repository: TagRepository,
    mock_session: MagicMock,
) -> None:
    """TEST THAT GET_BY_NAME RETURNS NONE WHEN TAG DOES NOT EXIST."""

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await tag_repository.get_by_name(
        name="nonexistent",
        organization_id=uuid4(),
    )

    assert result is None
    mock_session.execute.assert_awaited_once()
    mock_result.scalar_one_or_none.assert_called_once()


# ---------------------------------------------------------------------------
# CREATE TESTS
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_tag(
    tag_repository: TagRepository,
    mock_session: MagicMock,
    tag: Tag,
) -> None:
    """TEST THAT CREATE ADDS, FLUSHES, AND REFRESHES THE TAG."""

    result = await tag_repository.create(tag)

    assert result is tag
    mock_session.add.assert_called_once_with(tag)
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(tag)

    # ENSURE THAT THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()


# ---------------------------------------------------------------------------
# UPDATE TESTS
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_tag(
    tag_repository: TagRepository,
    mock_session: MagicMock,
    tag: Tag,
) -> None:
    """TEST THAT UPDATE FLUSHES AND REFRESHES THE MODIFIED TAG."""

    # SIMULATE A CHANGE MADE BY THE SERVICE LAYER.
    tag.name = "payments"

    result = await tag_repository.update(tag)

    assert result is tag
    assert tag.name == "payments"
    mock_session.flush.assert_awaited_once()
    mock_session.refresh.assert_awaited_once_with(tag)

    # ENSURE THAT THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()


# ---------------------------------------------------------------------------
# DELETE TESTS
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_tag(
    tag_repository: TagRepository,
    mock_session: MagicMock,
    tag: Tag,
) -> None:
    """TEST THAT DELETE MARKS THE TAG FOR DELETION AND FLUSHES."""

    result = await tag_repository.delete(tag)

    assert result is None
    mock_session.delete.assert_awaited_once_with(tag)
    mock_session.flush.assert_awaited_once()

    # ENSURE THAT THE REPOSITORY DOES NOT COMMIT THE TRANSACTION.
    mock_session.commit.assert_not_called()
