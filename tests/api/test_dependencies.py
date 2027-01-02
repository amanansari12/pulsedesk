"""
Unit tests for shared API dependencies.

Tests authentication, JWT validation, user retrieval,
and active account verification.
"""

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jwt import InvalidTokenError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_current_active_user,
    get_current_organization_member,
    get_current_user,
)
from app.db.models import User

# ---------------------------------------------------------
# get_current_user tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_current_user_rejects_missing_credentials() -> None:
    """Verify that requests without credentials receive HTTP 401."""

    session = AsyncMock(spec=AsyncSession)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(
            credentials=None,
            session=session,
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == ("Authentication credentials were not provided.")
    assert exc_info.value.headers == {
        "WWW-Authenticate": "Bearer",
    }


@pytest.mark.asyncio
async def test_get_current_user_rejects_invalid_token() -> None:
    """Verify that invalid JWTs receive HTTP 401."""

    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="invalid-token",
    )

    session = AsyncMock(spec=AsyncSession)

    with (
        patch(
            "app.api.dependencies.decode_token",
            side_effect=InvalidTokenError("Invalid token."),
        ),
        pytest.raises(HTTPException) as exc_info,
    ):
        await get_current_user(
            credentials=credentials,
            session=session,
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == ("Invalid or expired access token.")


@pytest.mark.asyncio
async def test_get_current_user_rejects_malformed_user_id() -> None:
    """Verify that malformed user IDs in JWT claims receive HTTP 401."""

    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="validly-signed-token",
    )

    session = AsyncMock(spec=AsyncSession)

    with (
        patch(
            "app.api.dependencies.decode_token",
            return_value={"sub": "invalid-uuid"},
        ),
        pytest.raises(HTTPException) as exc_info,
    ):
        await get_current_user(
            credentials=credentials,
            session=session,
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == ("Invalid or expired access token.")


@pytest.mark.asyncio
async def test_get_current_user_rejects_nonexistent_user() -> None:
    """Verify that tokens belonging to nonexistent users receive HTTP 401."""

    user_id = uuid4()

    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="valid-access-token",
    )

    session = AsyncMock(spec=AsyncSession)

    with (
        patch(
            "app.api.dependencies.decode_token",
            return_value={"sub": str(user_id)},
        ),
        patch(
            "app.api.dependencies.UserRepository",
        ) as repository_class,
    ):
        repository = repository_class.return_value
        repository.get_by_id = AsyncMock(return_value=None)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(
                credentials=credentials,
                session=session,
            )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "User account not found."

    repository.get_by_id.assert_awaited_once_with(user_id)


@pytest.mark.asyncio
async def test_get_current_user_returns_authenticated_user() -> None:
    """Verify that valid credentials return the corresponding user."""

    user_id = uuid4()

    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="valid-access-token",
    )

    session = AsyncMock(spec=AsyncSession)

    user = MagicMock(spec=User)
    user.id = user_id

    with (
        patch(
            "app.api.dependencies.decode_token",
            return_value={"sub": str(user_id)},
        ) as decode_token_mock,
        patch(
            "app.api.dependencies.UserRepository",
        ) as repository_class,
    ):
        repository = repository_class.return_value
        repository.get_by_id = AsyncMock(return_value=user)

        result = await get_current_user(
            credentials=credentials,
            session=session,
        )

    assert result is user

    decode_token_mock.assert_called_once_with(
        "valid-access-token",
        expected_type="access",
    )

    repository.get_by_id.assert_awaited_once_with(user_id)


# ---------------------------------------------------------
# get_current_active_user tests
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_current_active_user_rejects_inactive_user() -> None:
    """Verify that inactive users receive HTTP 403."""

    user = MagicMock(spec=User)
    user.is_active = False

    with pytest.raises(HTTPException) as exc_info:
        await get_current_active_user(
            current_user=user,
        )

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Your account is inactive."


@pytest.mark.asyncio
async def test_get_current_active_user_returns_active_user() -> None:
    """Verify that active users are allowed to proceed."""

    user = MagicMock(spec=User)
    user.is_active = True

    result = await get_current_active_user(
        current_user=user,
    )

    assert result is user


@pytest.mark.asyncio
async def test_get_current_organization_member_success() -> None:
    """Test that an existing organization member is returned."""

    user_id = uuid4()
    organization_id = uuid4()

    current_user = cast(
        User,
        SimpleNamespace(id=user_id),
    )
    membership = SimpleNamespace(
        user_id=user_id,
        organization_id=organization_id,
    )

    session = AsyncMock()

    with patch("app.api.dependencies.OrganizationMemberRepository") as mock_repository:
        repository_instance = mock_repository.return_value

        repository_instance.get_by_user_and_organization = AsyncMock(
            return_value=membership
        )

        result = await get_current_organization_member(
            organization_id=organization_id,
            current_user=current_user,
            session=session,
        )

    assert result == membership

    repository_instance.get_by_user_and_organization.assert_awaited_once_with(
        user_id=user_id,
        organization_id=organization_id,
    )


@pytest.mark.asyncio
async def test_get_current_organization_member_not_found() -> None:
    """Test that a non-member receives a 404 response."""

    user_id = uuid4()
    organization_id = uuid4()

    current_user = cast(
        User,
        SimpleNamespace(id=user_id),
    )

    session = AsyncMock()

    with patch("app.api.dependencies.OrganizationMemberRepository") as mock_repository:
        repository_instance = mock_repository.return_value

        repository_instance.get_by_user_and_organization = AsyncMock(return_value=None)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_organization_member(
                organization_id=organization_id,
                current_user=current_user,
                session=session,
            )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Organization not found."

    repository_instance.get_by_user_and_organization.assert_awaited_once_with(
        user_id=user_id,
        organization_id=organization_id,
    )
