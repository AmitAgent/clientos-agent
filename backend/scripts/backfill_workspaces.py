"""Give every user without a workspace a default one. Safe to run repeatedly."""

import asyncio

from sqlalchemy import select

from app.db.session import get_engine, get_sessionmaker
from app.models.user import User
from app.services.tenancy import ensure_default_workspace


async def main() -> None:
    async with get_sessionmaker()() as session:
        users = (await session.scalars(select(User))).all()
        for user in users:
            workspace = await ensure_default_workspace(session, user)
            print(f"{user.email}: {workspace.name} ({workspace.id})")
        if not users:
            print("No users found.")
    await get_engine().dispose()


if __name__ == "__main__":
    asyncio.run(main())
