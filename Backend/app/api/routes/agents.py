"""Agent CRUD, scoped by WORKSPACE.

An agent belongs to a workspace (its owner's personal workspace unless created in a team workspace). The caller needs an
active membership there: no membership looks like 404, and the role decides what is allowed (viewers read; members create and
change or delete their OWN agents; owners and admins manage all). Membership is checked on every request, so a removed
member loses access immediately. An older agent with no workspace yet is treated as living in its owner's personal workspace.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentUser, DbDep
from app.core.errors import AgentNameConflictError, ForbiddenError, NotFoundError
from app.models.agent import Agent
from app.models.user import User
from app.schemas.agent import AgentCreate, AgentRead, AgentUpdate
from app.services.permissions import can
from app.services.workspaces import ensure_personal_workspace, membership, require_member

router = APIRouter(prefix="/agents", tags=["agents"])


def _get_agent(db: Session, agent_id: uuid.UUID, user: User, permission: str = "agents:read") -> Agent:
    """The agent, if the caller is a member of its workspace and their role allows `permission`; otherwise 404 / 403."""
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise NotFoundError("Agent not found")
    if agent.workspace_id is None:  # an agent from before workspaces: it lives in its owner's personal workspace
        if agent.owner_id != user.id:
            raise NotFoundError("Agent not found")
        agent.workspace_id = ensure_personal_workspace(db, user).id
        db.commit()
    member = membership(db, agent.workspace_id, user)
    if member is None:
        raise NotFoundError("Agent not found")  # not your workspace: indistinguishable from "does not exist"
    if permission == "agents:read":
        allowed = can(member.role, permission)
    else:
        allowed = can(member.role, permission) or (agent.owner_id == user.id and can(member.role, f"{permission}_own"))
    if not allowed:
        raise ForbiddenError()
    return agent


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:  # unique (owner_id, name)
        db.rollback()
        raise AgentNameConflictError() from exc


@router.post("", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
def create_agent(payload: AgentCreate, db: DbDep, current_user: CurrentUser) -> Agent:
    workspace_id = payload.workspace_id or ensure_personal_workspace(db, current_user).id
    require_member(db, workspace_id, current_user, "agents:create")
    agent = Agent(
        owner_id=current_user.id,
        workspace_id=workspace_id,
        **payload.model_dump(exclude={"voice_config", "workspace_id"}),
        voice_config=payload.voice_config.model_dump(),
    )
    db.add(agent)
    _commit(db)
    db.refresh(agent)
    return agent


@router.get("", response_model=list[AgentRead])
def list_agents(
    db: DbDep,
    current_user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    workspace_id: uuid.UUID | None = None,
) -> list[Agent]:
    """The agents of one workspace (default: your personal workspace)."""
    workspace, _ = require_member(db, workspace_id or ensure_personal_workspace(db, current_user).id, current_user, "agents:read")
    scope = Agent.workspace_id == workspace.id
    if workspace.personal_owner_id == current_user.id:
        scope = or_(scope, (Agent.workspace_id.is_(None)) & (Agent.owner_id == current_user.id))
    query = (
        select(Agent)
        .where(scope)
        .order_by(Agent.created_at.desc(), Agent.id)
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(query))


@router.get("/{agent_id}", response_model=AgentRead)
def get_agent(agent_id: uuid.UUID, db: DbDep, current_user: CurrentUser) -> Agent:
    return _get_agent(db, agent_id, current_user, "agents:read")


@router.patch("/{agent_id}", response_model=AgentRead)
def update_agent(agent_id: uuid.UUID, payload: AgentUpdate, db: DbDep, current_user: CurrentUser) -> Agent:
    agent = _get_agent(db, agent_id, current_user, "agents:update")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(agent, field, value)
    _commit(db)
    db.refresh(agent)
    return agent


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent(agent_id: uuid.UUID, db: DbDep, current_user: CurrentUser) -> Response:
    agent = _get_agent(db, agent_id, current_user, "agents:delete")
    db.delete(agent)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
