from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.errors import AppError
from app.db.session import get_session
from app.schemas.auth import LoginRequest, TokenResponse, UserRead
from app.services.auth import authenticate
from app.services.security import create_access_token

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TokenResponse:
    # 14F: refuse before checking the password once an email or address has too many failures.
    limiter = request.app.state.login_limiter
    email_key = f"email:{body.email.strip().lower()}"
    client_key = f"ip:{request.client.host if request.client else 'unknown'}"
    limiter.check(email_key, client_key)
    try:
        user = await authenticate(session, body.email, body.password)
    except AppError:
        limiter.failed(email_key, client_key)
        raise
    limiter.succeeded(email_key)
    settings = request.app.state.settings
    return TokenResponse(
        access_token=create_access_token(user.id, settings),
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get("/me", response_model=UserRead)
async def me(user: CurrentUser) -> UserRead:
    return UserRead.model_validate(user)
