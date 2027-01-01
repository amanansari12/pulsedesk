from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.api.dependencies import require_organization_roles
from app.db.models import OrganizationMember, OrganizationRole


@pytest.mark.asyncio
async def test_require_organization_roles_allowed() -> None:
    """Test that a user with an allowed role gets access."""

    membership = cast(
        OrganizationMember,
        SimpleNamespace(role=OrganizationRole.ADMIN),
    )

    role_checker = require_organization_roles(
        OrganizationRole.ADMIN,
    )

    result = await role_checker(membership)

    assert result == membership


@pytest.mark.asyncio
async def test_require_organization_roles_forbidden() -> None:
    """Test that a user with an unallowed role gets 403."""

    membership = cast(
        OrganizationMember,
        SimpleNamespace(role=OrganizationRole.CUSTOMER),
    )

    role_checker = require_organization_roles(
        OrganizationRole.ADMIN,
    )

    with pytest.raises(HTTPException) as exc_info:
        await role_checker(membership)

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Insufficient organization permissions."


@pytest.mark.asyncio
async def test_require_organization_roles_multiple_allowed() -> None:
    """Test that multiple roles can be allowed."""

    membership = cast(
        OrganizationMember,
        SimpleNamespace(role=OrganizationRole.AGENT),
    )

    role_checker = require_organization_roles(
        OrganizationRole.ADMIN,
        OrganizationRole.AGENT,
    )

    result = await role_checker(membership)

    assert result == membership


@pytest.mark.asyncio
async def test_require_organization_roles_multiple_forbidden() -> None:
    """Test that roles outside the allowed list are rejected."""

    membership = cast(
        OrganizationMember,
        SimpleNamespace(role=OrganizationRole.CUSTOMER),
    )

    role_checker = require_organization_roles(
        OrganizationRole.ADMIN,
        OrganizationRole.AGENT,
    )

    with pytest.raises(HTTPException) as exc_info:
        await role_checker(membership)

    assert exc_info.value.status_code == 403
