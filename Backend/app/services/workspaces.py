"""Workspace lookups and the authorization helpers every workspace-aware route uses.

A workspace the caller does not belong to answers 404 (its existence is not revealed); a member without the needed
permission gets 403. Membership is read from the database on every request, so removing someone takes effect at once.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ForbiddenError, NotFoundError
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.services.permissions import can


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)  # SQLite returns naive datetimes


def default_workspace_name(user: User) -> str:
    base = (user.full_name or user.email.split("@")[0]).strip()[:60] or "My"
    return f"{base}'s workspace"


def add_personal_workspace(db: Session, user: User) -> Workspace:
    """Create the user's personal workspace and make them its owner (no commit: the caller's transaction owns it)."""
    workspace = Workspace(name=default_workspace_name(user), personal_owner_id=user.id, created_by=user.id)
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
    db.flush()
    return workspace


def ensure_personal_workspace(db: Session, user: User) -> Workspace:
    """The user's personal workspace, created on first use for accounts that predate workspaces."""
    workspace = db.scalar(select(Workspace).where(Workspace.personal_owner_id == user.id))
    if workspace is not None:
        return workspace
    try:
        with db.begin_nested():
            workspace = add_personal_workspace(db, user)
        db.commit()
    except IntegrityError:  # a parallel request created it first
        db.rollback()
        workspace = db.scalar(select(Workspace).where(Workspace.personal_owner_id == user.id))
    return workspace


def membership(db: Session, workspace_id: uuid.UUID, user: User) -> WorkspaceMember | None:
    return db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user.id, WorkspaceMember.status == "active"
        )
    )


def require_member(db: Session, workspace_id: uuid.UUID, user: User, permission: str | None = None, *, lock: bool = False) -> tuple[Workspace, WorkspaceMember]:
    """The workspace and the caller's membership; 404 if they are not a member, 403 if their role lacks `permission`.
    `lock=True` takes a row lock on the workspace so concurrent membership changes run one after another."""
    query = select(Workspace).where(Workspace.id == workspace_id)
    workspace = db.scalar(query.with_for_update() if lock else query)
    member = membership(db, workspace_id, user) if workspace is not None else None
    if workspace is None or member is None:
        raise NotFoundError("Workspace not found")
    if permission is not None and not can(member.role, permission):
        raise ForbiddenError()
    return workspace, member


# ------------------------------------------------------------------ invitation tokens

def new_token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits from the OS CSPRNG


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
