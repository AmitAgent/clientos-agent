import uuid
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from app.core.errors import AppError
from app.db.session import get_session
from app.models.audit_log import AuditLog
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.services import audit
from app.services.security import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    if credentials is None:
        raise AppError("not_authenticated", "Authentication required.", 401)
    user_id = decode_access_token(credentials.credentials, request.app.state.settings)
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError("invalid_token", "Invalid or expired token.", 401)
    request.state.user = user
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_current_member(
    request: Request,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> WorkspaceMember:
    """The caller's membership: of the workspace named in X-Workspace-Id, else their first one.

    Membership is always checked, so a workspace id of someone else is rejected. The member row
    carries the caller's role (15A) and, as ``member.workspace``, the workspace itself.
    """
    statement = (
        select(WorkspaceMember)
        .join(WorkspaceMember.workspace)
        .options(contains_eager(WorkspaceMember.workspace))
        .where(WorkspaceMember.user_id == user.id)
    )
    header = request.headers.get("X-Workspace-Id")
    if header:
        try:
            statement = statement.where(Workspace.id == uuid.UUID(header))
        except ValueError as exc:
            raise AppError("invalid_workspace", "X-Workspace-Id is not a valid id.", 400) from exc
    else:
        statement = statement.order_by(WorkspaceMember.created_at)
    member = await session.scalar(statement.limit(1))
    if member is None:
        raise AppError("no_workspace_access", "You do not have access to a workspace.", 403)
    request.state.member = member
    return member


CurrentMember = Annotated[WorkspaceMember, Depends(get_current_member)]


async def get_current_workspace(member: CurrentMember) -> Workspace:
    return member.workspace


CurrentWorkspace = Annotated[Workspace, Depends(get_current_workspace)]


async def audit_action(
    request: Request, session: AsyncSession, action: str, **fields: Any
) -> AuditLog:
    """Append an audit entry (15B) for the signed-in member's action, before the commit."""
    member: WorkspaceMember = request.state.member
    return await audit.record(
        session,
        member.workspace_id,
        action,
        actor=request.state.user,
        actor_role=member.role,
        **fields,
    )
