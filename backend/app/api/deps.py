from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.session import get_session
from app.models.user import User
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
