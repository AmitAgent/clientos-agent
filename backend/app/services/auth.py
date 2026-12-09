from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.user import User
from app.services.security import DUMMY_HASH, hash_password, verify_password

MIN_PASSWORD_LENGTH = 10


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == normalize_email(email)))


async def create_user(
    session: AsyncSession, email: str, password: str, full_name: str | None = None
) -> User:
    email = normalize_email(email)
    if "@" not in email or len(email) > 320:
        raise AppError("invalid_email", "Enter a valid email address.", 422)
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AppError(
            "weak_password", f"Password must be at least {MIN_PASSWORD_LENGTH} characters.", 422
        )
    if await get_user_by_email(session, email):
        raise AppError("email_taken", "A user with this email already exists.", 409)
    user = User(email=email, password_hash=hash_password(password), full_name=full_name)
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def authenticate(session: AsyncSession, email: str, password: str) -> User:
    """Return the user, or raise one generic 401 for every kind of failure."""
    user = await get_user_by_email(session, email)
    password_ok = verify_password(user.password_hash if user else DUMMY_HASH, password)
    if user is None or not password_ok or not user.is_active:
        raise AppError("invalid_credentials", "Invalid email or password.", 401)
    return user
