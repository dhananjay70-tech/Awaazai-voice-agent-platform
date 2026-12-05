"""Workspaces, members and invitations.

Every endpoint checks that the caller is a member of the workspace in the URL (404 otherwise, so ids cannot be probed) and
that their ROLE has the needed permission (403 otherwise); see app/services/permissions.py for the matrix and the escalation
rules. Member changes lock the workspace row, so two simultaneous requests cannot, for example, both demote the last two owners.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentUser, DbDep, EmailSenderDep, RateLimiterDep, SettingsDep
from app.core.errors import (
    AlreadyMemberError, EmailDeliveryFailedError, EmailNotConfiguredError, ForbiddenError, InvitationExistsError, InvitationExpiredError,
    InvitationInvalidError, InvitationWrongAccountError, LastOwnerError, NotFoundError, PersonalWorkspaceError, WorkspaceLimitError,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceInvitation, WorkspaceMember
from app.schemas.workspace import (
    AcceptResult, InvitationCreate, InvitationDelivery, InvitationPreview, InvitationRead, MemberRead, MemberUpdate, TokenRequest,
    WorkspaceCreate, WorkspaceRead, WorkspaceUpdate,
)
from app.services.email import EmailDeliveryError
from app.services.permissions import can_grant, can_manage, permissions_of
from app.services.workspaces import aware, ensure_personal_workspace, hash_token, membership, new_token, require_member

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])
invitations_router = APIRouter(prefix="/invitations", tags=["workspaces"])


def _now() -> datetime:
    return datetime.now(UTC)


def _read(db: Session, workspace: Workspace, member: WorkspaceMember) -> WorkspaceRead:
    count = db.scalar(select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace.id)) or 0
    return WorkspaceRead(
        id=workspace.id, name=workspace.name, is_personal=workspace.is_personal, role=member.role,
        permissions=permissions_of(member.role), member_count=count, created_at=workspace.created_at,
    )


def _owner_count(db: Session, workspace_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner")) or 0


# ------------------------------------------------------------------ workspaces

@router.get("", response_model=list[WorkspaceRead])
def list_workspaces(db: DbDep, user: CurrentUser) -> list[WorkspaceRead]:
    """The workspaces you belong to. Your personal workspace always exists and is listed first."""
    ensure_personal_workspace(db, user)
    rows = db.execute(
        select(Workspace, WorkspaceMember).join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id, WorkspaceMember.status == "active")
        .order_by(Workspace.personal_owner_id.is_(None), Workspace.created_at)
    ).all()
    return [_read(db, workspace, member) for workspace, member in rows]


@router.get("/current", response_model=WorkspaceRead)
def current_workspace(db: DbDep, user: CurrentUser) -> WorkspaceRead:
    """Your default (personal) workspace and your membership in it."""
    workspace = ensure_personal_workspace(db, user)
    return _read(db, workspace, membership(db, workspace.id, user))


@router.post("", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
def create_workspace(payload: WorkspaceCreate, db: DbDep, user: CurrentUser, settings: SettingsDep) -> WorkspaceRead:
    """Create a team workspace; you become its owner."""
    ensure_personal_workspace(db, user)
    owned = db.scalar(select(func.count()).select_from(Workspace).where(Workspace.created_by == user.id, Workspace.personal_owner_id.is_(None))) or 0
    if owned >= settings.workspaces_max_per_user:
        raise WorkspaceLimitError()
    workspace = Workspace(name=payload.name, created_by=user.id)
    db.add(workspace)
    db.flush()
    member = WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner")
    db.add(member)
    db.commit()
    return _read(db, workspace, member)


@router.get("/{workspace_id}", response_model=WorkspaceRead)
def get_workspace(workspace_id: uuid.UUID, db: DbDep, user: CurrentUser) -> WorkspaceRead:
    workspace, member = require_member(db, workspace_id, user, "workspace:read")
    return _read(db, workspace, member)


@router.patch("/{workspace_id}", response_model=WorkspaceRead)
def rename_workspace(workspace_id: uuid.UUID, payload: WorkspaceUpdate, db: DbDep, user: CurrentUser) -> WorkspaceRead:
    workspace, member = require_member(db, workspace_id, user, "workspace:update")
    workspace.name = payload.name
    db.commit()
    return _read(db, workspace, member)


# ------------------------------------------------------------------ members

@router.get("/{workspace_id}/members", response_model=list[MemberRead])
def list_members(
    workspace_id: uuid.UUID, db: DbDep, user: CurrentUser,
    q: Annotated[str | None, Query(max_length=100)] = None,
    role: Literal["owner", "admin", "member", "viewer"] | None = None,
    member_status: Annotated[Literal["active"] | None, Query(alias="status")] = None,
) -> list[MemberRead]:
    """Only people in THIS workspace are ever listed."""
    require_member(db, workspace_id, user, "members:read")
    where = [WorkspaceMember.workspace_id == workspace_id]
    if role:
        where.append(WorkspaceMember.role == role)
    if member_status:
        where.append(WorkspaceMember.status == member_status)
    if q and q.strip():
        term = f"%{q.strip().lower().replace('%', chr(92) + '%').replace('_', chr(92) + '_')}%"
        where.append(or_(func.lower(User.email).like(term, escape="\\"), func.lower(func.coalesce(User.full_name, "")).like(term, escape="\\")))
    rows = db.execute(
        select(WorkspaceMember, User).join(User, User.id == WorkspaceMember.user_id).where(*where).order_by(WorkspaceMember.created_at, User.email)
    ).all()
    return [
        MemberRead(id=m.id, user_id=u.id, email=u.email, full_name=u.full_name, role=m.role, status=m.status, joined_at=m.created_at, is_you=u.id == user.id)
        for m, u in rows
    ]


def _target(db: Session, workspace_id: uuid.UUID, member_id: uuid.UUID) -> tuple[WorkspaceMember, User]:
    row = db.execute(
        select(WorkspaceMember, User).join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.id == member_id, WorkspaceMember.workspace_id == workspace_id)
    ).first()
    if row is None:
        raise NotFoundError("Member not found")
    return row


@router.patch("/{workspace_id}/members/{member_id}", response_model=MemberRead)
def change_role(workspace_id: uuid.UUID, member_id: uuid.UUID, payload: MemberUpdate, db: DbDep, user: CurrentUser) -> MemberRead:
    workspace, actor = require_member(db, workspace_id, user, "members:manage", lock=True)
    if workspace.is_personal:
        raise PersonalWorkspaceError()
    target, target_user = _target(db, workspace_id, member_id)
    if target.user_id == user.id:
        raise ForbiddenError("You cannot change your own role.")
    if not can_manage(actor.role, target.role) or not can_grant(actor.role, payload.role):
        raise ForbiddenError()
    if target.role == "owner" and payload.role != "owner" and _owner_count(db, workspace_id) <= 1:
        raise LastOwnerError()
    target.role = payload.role
    db.commit()
    return MemberRead(id=target.id, user_id=target_user.id, email=target_user.email, full_name=target_user.full_name, role=target.role,
                      status=target.status, joined_at=target.created_at, is_you=False)


@router.delete("/{workspace_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(workspace_id: uuid.UUID, member_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    """Remove a member, or leave the workspace yourself. Access ends with the next request."""
    workspace, actor = require_member(db, workspace_id, user, None, lock=True)
    target, _ = _target(db, workspace_id, member_id)
    if workspace.is_personal:
        raise PersonalWorkspaceError("You cannot leave your personal workspace.")
    if target.user_id != user.id:
        if not can_manage(actor.role, target.role) or actor.role not in ("owner", "admin"):
            raise ForbiddenError()
    if target.role == "owner" and _owner_count(db, workspace_id) <= 1:
        raise LastOwnerError()
    db.delete(target)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ invitations (managed by owners / admins)

def _effective(inv: WorkspaceInvitation) -> str:
    return "expired" if inv.status == "pending" and aware(inv.expires_at) <= _now() else inv.status


def _inv_read(inv: WorkspaceInvitation, inviter_name: str | None) -> dict:
    return dict(
        id=inv.id, email=inv.email, role=inv.role, status=_effective(inv), invited_by_name=inviter_name, created_at=inv.created_at,
        last_sent_at=inv.last_sent_at, expires_at=inv.expires_at, accepted_at=inv.accepted_at, send_count=inv.send_count,
    )


def _deliver(inv: WorkspaceInvitation, token: str, workspace: Workspace, inviter: User, sender, settings) -> InvitationDelivery:
    """Hand the link to the invitee by email, or (development only) to the inviter. The token exists only in this call."""
    link = f"{settings.app_base_url.rstrip('/')}/invitations/accept#token={token}"  # fragment: never sent to any server
    base = _inv_read(inv, inviter.full_name or inviter.email)
    if sender.configured:
        body = (
            f"{inviter.full_name or inviter.email} invited you to join \"{workspace.name}\" on AwaazAI as {inv.role}.\n\n"
            f"Open this link while signed in as {inv.email} to accept:\n{link}\n\n"
            f"The invitation expires on {aware(inv.expires_at):%Y-%m-%d %H:%M} UTC. If you did not expect it, ignore this email."
        )
        try:
            sender.send(inv.email, f"You're invited to {workspace.name} on AwaazAI", body)
        except EmailDeliveryError:
            raise EmailDeliveryFailedError() from None
        return InvitationDelivery(**base, delivery="email")
    return InvitationDelivery(**base, delivery="dev_link", dev_accept_url=link)


@router.post("/{workspace_id}/invitations", response_model=InvitationDelivery, status_code=status.HTTP_201_CREATED)
def create_invitation(
    workspace_id: uuid.UUID, payload: InvitationCreate, db: DbDep, user: CurrentUser, settings: SettingsDep, limiter: RateLimiterDep, sender: EmailSenderDep,
) -> InvitationDelivery:
    workspace, actor = require_member(db, workspace_id, user, "members:invite", lock=True)
    if workspace.is_personal:
        raise PersonalWorkspaceError()
    if not can_grant(actor.role, payload.role):
        raise ForbiddenError(f"As {actor.role} you cannot invite someone as {payload.role}.")
    limiter.check_invite(str(user.id))
    if not sender.configured and not settings.dev_invitation_links:
        raise EmailNotConfiguredError()  # nothing is created: an invitation nobody can receive is not "sent"
    already = db.scalar(
        select(WorkspaceMember.id).join(User, User.id == WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id, User.email == payload.email)
    )
    if already is not None:
        raise AlreadyMemberError()
    now = _now()
    db.execute(update(WorkspaceInvitation).where(
        WorkspaceInvitation.workspace_id == workspace_id, WorkspaceInvitation.email == payload.email,
        WorkspaceInvitation.status == "pending", WorkspaceInvitation.expires_at <= now,
    ).values(status="expired"))
    token = new_token()
    inv = WorkspaceInvitation(
        workspace_id=workspace_id, email=payload.email, role=payload.role, token_hash=hash_token(token), invited_by=user.id,
        created_at=now, last_sent_at=now, expires_at=now + timedelta(hours=settings.invitation_expire_hours),
    )
    db.add(inv)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise InvitationExistsError() from None
    try:
        return _deliver(inv, token, workspace, user, sender, settings)
    except EmailDeliveryFailedError:
        inv.status = "cancelled"  # it never reached anyone
        db.commit()
        raise


@router.get("/{workspace_id}/invitations", response_model=list[InvitationRead])
def list_invitations(
    workspace_id: uuid.UUID, db: DbDep, user: CurrentUser,
    invitation_status: Annotated[Literal["pending", "accepted", "cancelled", "expired"] | None, Query(alias="status")] = None,
) -> list[InvitationRead]:
    require_member(db, workspace_id, user, "members:invite")
    rows = db.execute(
        select(WorkspaceInvitation, User.full_name, User.email).outerjoin(User, User.id == WorkspaceInvitation.invited_by)
        .where(WorkspaceInvitation.workspace_id == workspace_id).order_by(WorkspaceInvitation.created_at.desc()).limit(200)
    ).all()
    out = [InvitationRead(**_inv_read(inv, name or email)) for inv, name, email in rows]
    return [i for i in out if invitation_status is None or i.status == invitation_status]


def _own_invitation(db: Session, workspace_id: uuid.UUID, invitation_id: uuid.UUID) -> WorkspaceInvitation:
    inv = db.scalar(select(WorkspaceInvitation).where(WorkspaceInvitation.id == invitation_id, WorkspaceInvitation.workspace_id == workspace_id).with_for_update())
    if inv is None:
        raise NotFoundError("Invitation not found")
    return inv


@router.post("/{workspace_id}/invitations/{invitation_id}/resend", response_model=InvitationDelivery)
def resend_invitation(
    workspace_id: uuid.UUID, invitation_id: uuid.UUID, db: DbDep, user: CurrentUser, settings: SettingsDep, limiter: RateLimiterDep, sender: EmailSenderDep,
) -> InvitationDelivery:
    """Issue a NEW token (the old link stops working), a fresh expiry, and deliver it again."""
    workspace, actor = require_member(db, workspace_id, user, "members:invite", lock=True)
    inv = _own_invitation(db, workspace_id, invitation_id)
    if inv.status in ("accepted", "cancelled") or not can_grant(actor.role, inv.role):
        if inv.status in ("accepted", "cancelled"):
            raise InvitationInvalidError("Only pending or expired invitations can be resent.")
        raise ForbiddenError()
    limiter.check_invite(str(user.id))
    if not sender.configured and not settings.dev_invitation_links:
        raise EmailNotConfiguredError()
    now = _now()
    token = new_token()
    inv.token_hash, inv.status, inv.expires_at, inv.last_sent_at, inv.send_count = hash_token(token), "pending", now + timedelta(hours=settings.invitation_expire_hours), now, inv.send_count + 1
    try:
        db.commit()
    except IntegrityError:  # a newer pending invitation for the same email exists
        db.rollback()
        raise InvitationExistsError() from None
    return _deliver(inv, token, workspace, user, sender, settings)


@router.delete("/{workspace_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_invitation(workspace_id: uuid.UUID, invitation_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    _, actor = require_member(db, workspace_id, user, "members:invite", lock=True)
    inv = _own_invitation(db, workspace_id, invitation_id)
    if inv.status == "accepted":
        raise InvitationInvalidError("This invitation was already accepted. Remove the member instead.")
    if inv.status == "pending" and not can_grant(actor.role, inv.role):
        raise ForbiddenError()
    inv.status = "cancelled"  # the old link can never be used again
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ accepting (the invitee, signed in)

def _usable(db: Session, token: str, user: User, *, lock: bool) -> tuple[WorkspaceInvitation, Workspace]:
    query = select(WorkspaceInvitation).where(WorkspaceInvitation.token_hash == hash_token(token))
    inv = db.scalar(query.with_for_update() if lock else query)
    if inv is None or inv.status in ("accepted", "cancelled"):
        raise InvitationInvalidError()
    if _effective(inv) == "expired":
        if inv.status == "pending":
            inv.status = "expired"
            db.commit()
        raise InvitationExpiredError()
    if inv.email != user.email.strip().lower():
        raise InvitationWrongAccountError()
    workspace = db.get(Workspace, inv.workspace_id)
    if workspace is None:
        raise InvitationInvalidError()
    return inv, workspace


@invitations_router.post("/lookup", response_model=InvitationPreview)
def lookup_invitation(payload: TokenRequest, db: DbDep, user: CurrentUser, limiter: RateLimiterDep) -> InvitationPreview:
    """What an invitation is for, shown on the accept screen. Only the invited account can see it."""
    limiter.check_invite_accept(str(user.id))
    inv, workspace = _usable(db, payload.token, user, lock=False)
    return InvitationPreview(
        workspace_name=workspace.name, role=inv.role, email=inv.email, expires_at=inv.expires_at,
        already_member=membership(db, workspace.id, user) is not None,
    )


@invitations_router.post("/accept", response_model=AcceptResult)
def accept_invitation(payload: TokenRequest, db: DbDep, user: CurrentUser, limiter: RateLimiterDep) -> AcceptResult:
    """Single use: the invitation is consumed in the same transaction that creates the membership."""
    limiter.check_invite_accept(str(user.id))
    inv, workspace = _usable(db, payload.token, user, lock=True)
    existing = membership(db, workspace.id, user)
    role = existing.role if existing else inv.role  # accepting never lowers or raises an existing member's role
    if existing is None:
        db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=inv.role))
    inv.status, inv.accepted_at, inv.accepted_by = "accepted", _now(), user.id
    try:
        db.commit()
    except IntegrityError:  # joined in parallel: still consume the invitation, never duplicate the membership
        db.rollback()
        inv = db.scalar(select(WorkspaceInvitation).where(WorkspaceInvitation.token_hash == hash_token(payload.token)))
        if inv is not None and inv.status == "pending":
            inv.status, inv.accepted_at, inv.accepted_by = "accepted", _now(), user.id
            db.commit()
    return AcceptResult(workspace_id=workspace.id, workspace_name=workspace.name, role=role)
