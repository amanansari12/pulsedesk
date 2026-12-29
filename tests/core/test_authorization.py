"""Tests for organization role-based authorization."""

import pytest

from app.core.authorization import (
    ROLE_PERMISSIONS,
    OrganizationPermission,
    require_permission,
)
from app.core.exceptions import ForbiddenError
from app.db.models.organization_member import OrganizationRole


@pytest.mark.parametrize(
    ("role", "expected_permissions"),
    [
        (
            OrganizationRole.ADMIN,
            frozenset(OrganizationPermission),
        ),
        (
            OrganizationRole.AGENT,
            frozenset(
                {
                    OrganizationPermission.VIEW_TICKETS,
                    OrganizationPermission.ASSIGN_TICKET,
                    OrganizationPermission.UPDATE_TICKET,
                    OrganizationPermission.ADD_COMMENT,
                    OrganizationPermission.RESOLVE_TICKET,
                }
            ),
        ),
        (
            OrganizationRole.CUSTOMER,
            frozenset(
                {
                    OrganizationPermission.CREATE_TICKET,
                    OrganizationPermission.VIEW_TICKETS,
                    OrganizationPermission.ADD_COMMENT,
                }
            ),
        ),
    ],
)
def test_role_permissions_match_expected_matrix(
    role: OrganizationRole,
    expected_permissions: frozenset[OrganizationPermission],
) -> None:
    """Ensure every role has exactly its intended permissions."""

    assert ROLE_PERMISSIONS[role] == expected_permissions


@pytest.mark.parametrize(
    ("role", "permission"),
    [(OrganizationRole.ADMIN, permission) for permission in OrganizationPermission]
    + [
        (OrganizationRole.AGENT, OrganizationPermission.VIEW_TICKETS),
        (OrganizationRole.AGENT, OrganizationPermission.ASSIGN_TICKET),
        (OrganizationRole.AGENT, OrganizationPermission.UPDATE_TICKET),
        (OrganizationRole.AGENT, OrganizationPermission.ADD_COMMENT),
        (OrganizationRole.AGENT, OrganizationPermission.RESOLVE_TICKET),
        (OrganizationRole.CUSTOMER, OrganizationPermission.CREATE_TICKET),
        (OrganizationRole.CUSTOMER, OrganizationPermission.VIEW_TICKETS),
        (OrganizationRole.CUSTOMER, OrganizationPermission.ADD_COMMENT),
    ],
)
def test_require_permission_allows_authorized_roles(
    role: OrganizationRole,
    permission: OrganizationPermission,
) -> None:
    """Ensure authorized roles can perform their permitted operations."""

    require_permission(role, permission)


@pytest.mark.parametrize(
    ("role", "permission"),
    [
        (OrganizationRole.AGENT, OrganizationPermission.MANAGE_MEMBERS),
        (OrganizationRole.AGENT, OrganizationPermission.MANAGE_ORGANIZATION),
        (OrganizationRole.AGENT, OrganizationPermission.MANAGE_SLA),
        (OrganizationRole.AGENT, OrganizationPermission.MANAGE_WEBHOOKS),
        (OrganizationRole.AGENT, OrganizationPermission.CREATE_TICKET),
        (OrganizationRole.AGENT, OrganizationPermission.DELETE_TICKET),
        (OrganizationRole.CUSTOMER, OrganizationPermission.MANAGE_MEMBERS),
        (OrganizationRole.CUSTOMER, OrganizationPermission.MANAGE_ORGANIZATION),
        (OrganizationRole.CUSTOMER, OrganizationPermission.MANAGE_SLA),
        (OrganizationRole.CUSTOMER, OrganizationPermission.MANAGE_WEBHOOKS),
        (OrganizationRole.CUSTOMER, OrganizationPermission.ASSIGN_TICKET),
        (OrganizationRole.CUSTOMER, OrganizationPermission.UPDATE_TICKET),
        (OrganizationRole.CUSTOMER, OrganizationPermission.RESOLVE_TICKET),
        (OrganizationRole.CUSTOMER, OrganizationPermission.DELETE_TICKET),
    ],
)
def test_require_permission_rejects_unauthorized_roles(
    role: OrganizationRole,
    permission: OrganizationPermission,
) -> None:
    """Ensure unauthorized roles receive a forbidden error."""

    with pytest.raises(ForbiddenError) as exc_info:
        require_permission(role, permission)

    assert exc_info.value.code == "INSUFFICIENT_PERMISSIONS"
