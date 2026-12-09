"""Workspace helpers. Every business query must go through scoped_select / get_scoped."""

import uuid
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


def scoped_select(model: Any, workspace_id: uuid.UUID) -> Select:
    """SELECT on a tenant-scoped model, restricted to one workspace."""
    return select(model).where(model.workspace_id == workspace_id)


async def get_scoped(
    session: AsyncSession, model: Any, object_id: uuid.UUID, workspace_id: uuid.UUID
) -> Any | None:
    """Fetch one row by id inside a workspace. A row of another workspace returns None (404)."""
    return await session.scalar(scoped_select(model, workspace_id).where(model.id == object_id))


async def create_workspace(session: AsyncSession, name: str, owner: User) -> Workspace:
    workspace = Workspace(name=name)
    session.add(workspace)
    await session.flush()
    session.add(WorkspaceMember(workspace_id=workspace.id, user_id=owner.id))
    await session.commit()
    await session.refresh(workspace)
    return workspace


async def ensure_default_workspace(session: AsyncSession, user: User) -> Workspace:
    """Return the user's first workspace, creating one if they have none. Safe to re-run."""
    existing = await session.scalar(
        select(Workspace)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(WorkspaceMember.created_at)
        .limit(1)
    )
    if existing is not None:
        return existing
    return await create_workspace(session, f"{user.full_name or user.email}'s workspace", user)
