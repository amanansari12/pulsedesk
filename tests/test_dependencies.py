from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.core.exceptions import NotFoundError
from app.db.models.organization_member import OrganizationMember
from app.dependencies import get_organization_membership


@pytest.mark.asyncio
async def test_get_organization_membership_returns_membership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Mock()
    user_id = uuid4()
    organization_id = uuid4()

    membership = Mock(spec=OrganizationMember)
    repository = Mock()
    repository.get_by_user_and_organization = AsyncMock(return_value=membership)

    repository_class = Mock(return_value=repository)
    monkeypatch.setattr(
        "app.dependencies.OrganizationMemberRepository",
        repository_class,
    )

    result = await get_organization_membership(
        session=session,
        user_id=user_id,
        organization_id=organization_id,
    )

    assert result is membership
    repository_class.assert_called_once_with(session)
    repository.get_by_user_and_organization.assert_awaited_once_with(
        user_id=user_id,
        organization_id=organization_id,
    )


@pytest.mark.asyncio
async def test_get_organization_membership_raises_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Mock()
    user_id = uuid4()
    organization_id = uuid4()

    repository = Mock()
    repository.get_by_user_and_organization = AsyncMock(return_value=None)

    monkeypatch.setattr(
        "app.dependencies.OrganizationMemberRepository",
        Mock(return_value=repository),
    )

    with pytest.raises(NotFoundError) as exc_info:
        await get_organization_membership(
            session=session,
            user_id=user_id,
            organization_id=organization_id,
        )

    assert exc_info.value.code == "ORGANIZATION_NOT_FOUND"
    assert exc_info.value.message == "Organization not found."
