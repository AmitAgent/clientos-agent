"""The caller's workspace and its members (15A)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentMember, audit_action
from app.core.permissions import Authorized, Role, permissions_for
from app.db.session import get_session
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.schemas.workspace import CurrentWorkspaceRead, MemberCreate, MemberRead, MemberUpdate
from app.services import members as members_service

router = APIRouter(prefix="/workspaces", tags=["workspaces"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


def _member_read(member: WorkspaceMember, user: User) -> MemberRead:
    return MemberRead(
        id=member.id,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=Role(member.role),
        created_at=member.created_at,
    )


@router.get("/current", response_model=CurrentWorkspaceRead)
async def current_workspace(member: CurrentMember) -> CurrentWorkspaceRead:
    return CurrentWorkspaceRead(
        id=member.workspace.id,
        name=member.workspace.name,
        role=Role(member.role),
        permissions=sorted(p.value for p in permissions_for(member.role)),
    )


@router.get("/current/members", response_model=list[MemberRead])
async def list_members(member: CurrentMember, session: Session) -> list[MemberRead]:
    rows = await members_service.list_members(session, member.workspace_id)
    return [_member_read(m, u) for m, u in rows]


@router.post("/current/members", response_model=MemberRead, status_code=201)
async def add_member(
    body: MemberCreate, request: Request, member: CurrentMember, session: Session
) -> MemberRead:
    added, user = await members_service.add_member(session, member, body.email, body.role)
    await audit_action(
        request,
        session,
        "member.add",
        target_type="workspace_member",
        target_id=added.id,
        details={"email": user.email, "role": added.role},
    )
    await session.commit()
    await session.refresh(added)
    return _member_read(added, user)


@router.patch("/current/members/{member_id}", response_model=MemberRead)
async def change_role(
    member_id: uuid.UUID,
    body: MemberUpdate,
    request: Request,
    member: CurrentMember,
    session: Session,
) -> MemberRead:
    changed, previous = await members_service.change_role(session, member, member_id, body.role)
    await audit_action(
        request,
        session,
        "member.role_change",
        target_type="workspace_member",
        target_id=changed.id,
        details={"from": previous, "to": changed.role},
    )
    await session.commit()
    await session.refresh(changed)
    user = await session.get(User, changed.user_id)
    assert user is not None
    return _member_read(changed, user)


@router.delete("/current/members/{member_id}", status_code=204)
async def remove_member(
    member_id: uuid.UUID, request: Request, member: CurrentMember, session: Session
) -> None:
    removed = await members_service.remove_member(session, member, member_id)
    await audit_action(
        request,
        session,
        "member.remove",
        target_type="workspace_member",
        target_id=removed.id,
        details={"user_id": str(removed.user_id), "role": removed.role},
    )
    await session.commit()
