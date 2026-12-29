"""Role-based authorization rules for organization resources."""

from enum import Enum

from app.core.exceptions import ForbiddenError
from app.db.models.organization_member import OrganizationRole


class OrganizationPermission(str, Enum):
    """Actions that can be performed within an organization."""

    MANAGE_MEMBERS = "manage_members"
    MANAGE_ORGANIZATION = "manage_organization"
    MANAGE_SLA = "manage_sla"
    MANAGE_WEBHOOKS = "manage_webhooks"
    CREATE_TICKET = "create_ticket"
    VIEW_TICKETS = "view_tickets"
    ASSIGN_TICKET = "assign_ticket"
    UPDATE_TICKET = "update_ticket"
    ADD_COMMENT = "add_comment"
    RESOLVE_TICKET = "resolve_ticket"
    DELETE_TICKET = "delete_ticket"


ROLE_PERMISSIONS: dict[OrganizationRole, frozenset[OrganizationPermission]] = {
    OrganizationRole.ADMIN: frozenset(OrganizationPermission),
    OrganizationRole.AGENT: frozenset(
        {
            OrganizationPermission.VIEW_TICKETS,
            OrganizationPermission.ASSIGN_TICKET,
            OrganizationPermission.UPDATE_TICKET,
            OrganizationPermission.ADD_COMMENT,
            OrganizationPermission.RESOLVE_TICKET,
        }
    ),
    OrganizationRole.CUSTOMER: frozenset(
        {
            OrganizationPermission.CREATE_TICKET,
            OrganizationPermission.VIEW_TICKETS,
            OrganizationPermission.ADD_COMMENT,
        }
    ),
}


def require_permission(
    role: OrganizationRole,
    permission: OrganizationPermission,
) -> None:
    """Raise ForbiddenError when a role lacks the requested permission."""

    if permission not in ROLE_PERMISSIONS[role]:
        raise ForbiddenError(
            message="You do not have permission to perform this operation.",
            code="INSUFFICIENT_PERMISSIONS",
        )
