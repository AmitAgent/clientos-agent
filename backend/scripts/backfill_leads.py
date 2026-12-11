"""Give every live organization without an active lead one (7B). Safe to run repeatedly.

Organizations with a succeeded research run start at Researched, the others at Discovered.
Usage:  make leads-backfill [w=<workspace-id>]   (every workspace when w is not given)
"""

import argparse
import asyncio
import uuid

from sqlalchemy import select

from app.db.session import get_engine, get_sessionmaker
from app.models.workspace import Workspace
from app.services.leads import backfill


async def main(workspace: str | None) -> None:
    async with get_sessionmaker()() as session:
        if workspace:
            ids = [uuid.UUID(workspace)]
        else:
            ids = list(await session.scalars(select(Workspace.id)))
        for workspace_id in ids:
            counts = await backfill(session, workspace_id)
            print(
                f"{workspace_id}: {counts['created']} leads created "
                f"({counts['researched']} at Researched)"
            )
        if not ids:
            print("No workspaces found.")
    await get_engine().dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workspace", "-w", default=None)
    asyncio.run(main(parser.parse_args().workspace))
