"""
Tests for organization membership Pydantic schemas.

These tests verify that valid organization roles are accepted
and invalid role values are rejected.
"""

from typing import cast

import pytest
from pydantic import ValidationError

from app.db.models import OrganizationRole
from app.schemas.organization_member import (
    OrganizationMemberAdd,
    OrganizationMemberRoleUpdate,
)

# ---------------------------------------------------------
# OrganizationMemberAdd Tests
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [
        OrganizationRole.ADMIN,
        OrganizationRole.AGENT,
        OrganizationRole.CUSTOMER,
    ],
)
def test_organization_member_add_accepts_valid_roles(
    role: OrganizationRole,
) -> None:
    """Adding a member should accept all supported organization roles."""

    member = OrganizationMemberAdd(
        email="agent@example.com",
        role=role,
    )

    assert member.email == "agent@example.com"
    assert member.role == role


@pytest.mark.parametrize(
    "role",
    [
        "owner",
        "manager",
        "superadmin",
        "invalid",
        "",
    ],
)
def test_organization_member_add_rejects_invalid_roles(
    role: str,
) -> None:
    """Adding a member should reject unsupported organization roles."""

    with pytest.raises(ValidationError):
        OrganizationMemberAdd(
            email="agent@example.com",
            role=cast(OrganizationRole, role),
        )


# ---------------------------------------------------------
# OrganizationMemberRoleUpdate Tests
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [
        OrganizationRole.ADMIN,
        OrganizationRole.AGENT,
        OrganizationRole.CUSTOMER,
    ],
)
def test_organization_member_role_update_accepts_valid_roles(
    role: OrganizationRole,
) -> None:
    """Role updates should accept all supported organization roles."""

    update = OrganizationMemberRoleUpdate(
        role=role,
    )

    assert update.role == role


@pytest.mark.parametrize(
    "role",
    [
        "owner",
        "manager",
        "superadmin",
        "invalid",
        "",
    ],
)
def test_organization_member_role_update_rejects_invalid_roles(
    role: str,
) -> None:
    """Role updates should reject unsupported organization roles."""

    with pytest.raises(ValidationError):
        OrganizationMemberRoleUpdate(
            role=cast(OrganizationRole, role),
        )
