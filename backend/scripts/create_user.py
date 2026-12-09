"""Create the owner account.  Run:  make create-user"""

import asyncio
import getpass
import sys

from app.core.errors import AppError
from app.db.session import get_engine, get_sessionmaker
from app.services.auth import MIN_PASSWORD_LENGTH, create_user
from app.services.tenancy import ensure_default_workspace


async def main() -> int:
    email = input("Email: ").strip()
    full_name = input("Full name (optional): ").strip() or None
    password = getpass.getpass(f"Password (min {MIN_PASSWORD_LENGTH} characters): ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1
    try:
        async with get_sessionmaker()() as session:
            user = await create_user(session, email, password, full_name)
            workspace = await ensure_default_workspace(session, user)
    except AppError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return 1
    finally:
        await get_engine().dispose()
    print(f'Created user {user.email} ({user.id}) in workspace "{workspace.name}"')
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
