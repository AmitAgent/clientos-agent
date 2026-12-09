import uuid
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.session import get_session
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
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
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_current_workspace(
    request: Request,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Workspace:
    """The caller's workspace: the one named in X-Workspace-Id, else their first one.

    Membership is always checked, so a workspace id of someone else is rejected.
    """
    statement = (
        select(Workspace)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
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
    workspace = await session.scalar(statement.limit(1))
    if workspace is None:
        raise AppError("no_workspace_access", "You do not have access to a workspace.", 403)
    return workspace


CurrentWorkspace = Annotated[Workspace, Depends(get_current_workspace)]
