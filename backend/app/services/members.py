"""Workspace members and their roles (15A).

Rules: only an owner may make someone an owner or change or remove an owner, and a workspace
always keeps at least one owner. Members are existing users (``make create-user``); there are no
email invitations yet.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.permissions import Role
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.services.auth import get_user_by_email


async def list_members(
    session: AsyncSession, workspace_id: uuid.UUID
) -> list[tuple[WorkspaceMember, User]]:
    rows = await session.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.created_at)
    )
    return [(m, u) for m, u in rows.all()]


async def _owner_count(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.role == Role.OWNER.value,
            )
        )
        or 0
    )


async def _get_member(
    session: AsyncSession, workspace_id: uuid.UUID, member_id: uuid.UUID
) -> WorkspaceMember:
    member = await session.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.id == member_id, WorkspaceMember.workspace_id == workspace_id
        )
    )
    if member is None:
        raise AppError("member_not_found", "Member not found.", 404)
    return member


def _check_owner_rule(actor: WorkspaceMember, *roles: str) -> None:
    if Role.OWNER.value in roles and actor.role != Role.OWNER.value:
        raise AppError(
            "owner_only", "Only an owner can grant, change or remove the owner role.", 403
        )


async def add_member(
    session: AsyncSession, actor: WorkspaceMember, email: str, role: Role
) -> tuple[WorkspaceMember, User]:
    _check_owner_rule(actor, role.value)
    user = await get_user_by_email(session, email)
    if user is None:
        raise AppError("user_not_found", "No user has this email. Create the account first.", 404)
    exists = await session.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == actor.workspace_id, WorkspaceMember.user_id == user.id
        )
    )
    if exists:
        raise AppError("already_member", "This user is already a member.", 409)
    member = WorkspaceMember(workspace_id=actor.workspace_id, user_id=user.id, role=role.value)
    session.add(member)
    await session.flush()
    return member, user


async def change_role(
    session: AsyncSession, actor: WorkspaceMember, member_id: uuid.UUID, role: Role
) -> tuple[WorkspaceMember, str]:
    """Returns the member and its previous role."""
    member = await _get_member(session, actor.workspace_id, member_id)
    previous = member.role
    _check_owner_rule(actor, previous, role.value)
    if previous == Role.OWNER.value and role != Role.OWNER:
        if await _owner_count(session, actor.workspace_id) <= 1:
            raise AppError("last_owner", "A workspace needs at least one owner.", 409)
    member.role = role.value
    await session.flush()
    return member, previous


async def remove_member(
    session: AsyncSession, actor: WorkspaceMember, member_id: uuid.UUID
) -> WorkspaceMember:
    member = await _get_member(session, actor.workspace_id, member_id)
    _check_owner_rule(actor, member.role)
    if member.role == Role.OWNER.value and await _owner_count(session, actor.workspace_id) <= 1:
        raise AppError("last_owner", "A workspace needs at least one owner.", 409)
    await session.delete(member)
    await session.flush()
    return member
