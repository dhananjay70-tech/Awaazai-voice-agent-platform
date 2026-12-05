"""The role -> permission matrix. Enforced by the Backend on every request; the UI only mirrors it.

                              owner  admin  member  viewer
  workspace:read                ✔      ✔      ✔       ✔
  workspace:update              ✔      ✔
  members:read                  ✔      ✔      ✔       ✔
  members:invite                ✔      ✔
  members:manage (role/remove)  ✔      ✔
  agents:read                   ✔      ✔      ✔       ✔
  agents:create                 ✔      ✔      ✔
  agents:update / agents:delete ✔      ✔      own only

Escalation rules (checked on top of the matrix):
- Only an owner can grant or remove the owner or admin role, or change/remove an owner or admin.
- An admin can invite and manage members and viewers only.
- Nobody changes their own role. The last owner can neither be demoted nor removed (transfer ownership first).
"""

PERMISSIONS: dict[str, frozenset[str]] = {
    "owner": frozenset({
        "workspace:read", "workspace:update", "members:read", "members:invite", "members:manage",
        "agents:read", "agents:create", "agents:update", "agents:delete",
    }),
    "admin": frozenset({
        "workspace:read", "workspace:update", "members:read", "members:invite", "members:manage",
        "agents:read", "agents:create", "agents:update", "agents:delete",
    }),
    "member": frozenset({"workspace:read", "members:read", "agents:read", "agents:create", "agents:update_own", "agents:delete_own"}),
    "viewer": frozenset({"workspace:read", "members:read", "agents:read"}),
}

ADMIN_MANAGEABLE = frozenset({"member", "viewer"})


def can(role: str | None, permission: str) -> bool:
    return role is not None and permission in PERMISSIONS.get(role, frozenset())


def permissions_of(role: str) -> list[str]:
    return sorted(PERMISSIONS.get(role, frozenset()))


def can_grant(actor_role: str, role: str) -> bool:
    """May someone in `actor_role` hand out `role` (invite with it, or change a member to it)?"""
    if actor_role == "owner":
        return role in PERMISSIONS
    if actor_role == "admin":
        return role in ADMIN_MANAGEABLE
    return False


def can_manage(actor_role: str, target_role: str) -> bool:
    """May someone in `actor_role` change or remove a member whose current role is `target_role`?"""
    if actor_role == "owner":
        return True
    if actor_role == "admin":
        return target_role in ADMIN_MANAGEABLE
    return False
