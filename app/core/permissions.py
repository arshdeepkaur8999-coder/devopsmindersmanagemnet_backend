from enum import StrEnum


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class Permission(StrEnum):
    WORKSPACE_READ = "workspace:read"
    WORKSPACE_SETTINGS = "workspace:settings"
    MEMBERS_MANAGE = "members:manage"
    CONTENT_WRITE = "content:write"
    RESEARCH_WRITE = "research:write"
    CONTENT_APPROVE = "content:approve"
    LEADS_MANAGE = "leads:manage"
    INTEGRATIONS_MANAGE = "integrations:manage"
    BILLING_MANAGE = "billing:manage"


_VIEWER = {Permission.WORKSPACE_READ}
_EDITOR = _VIEWER | {Permission.CONTENT_WRITE, Permission.RESEARCH_WRITE}
_ADMIN = _EDITOR | {
    Permission.WORKSPACE_SETTINGS,
    Permission.MEMBERS_MANAGE,
    Permission.CONTENT_APPROVE,
    Permission.LEADS_MANAGE,
    Permission.INTEGRATIONS_MANAGE,
}
_OWNER = _ADMIN | {Permission.BILLING_MANAGE}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: frozenset(_VIEWER),
    Role.EDITOR: frozenset(_EDITOR),
    Role.ADMIN: frozenset(_ADMIN),
    Role.OWNER: frozenset(_OWNER),
}


def has_permission(role: Role | str, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS.get(Role(role), frozenset())
