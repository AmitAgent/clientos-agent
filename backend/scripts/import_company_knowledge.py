"""Import knowledge/company/*.md into a workspace's knowledge base (5E).

    make knowledge-import                    # files still containing TODO are skipped
    make knowledge-import approve=1          # also approve what was imported
    make knowledge-import w=<workspace-id>   # when there is more than one workspace

Uses the configured embedding provider and vector store (backend/.env); indexing runs here, so the
worker does not need to be running.
"""

import argparse
import asyncio
import sys
import uuid

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.vector.base import VectorStoreError
from app.models.workspace import Workspace
from app.services.company_knowledge import COMPANY_DIR, import_company_files
from app.services.knowledge import knowledge_deps


async def main(workspace: str | None, approve: bool, allow_todo: bool) -> int:
    try:
        deps = knowledge_deps(get_settings())
    except (EmbeddingError, VectorStoreError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    async with get_sessionmaker()() as session:
        if workspace:
            target = await session.get(Workspace, uuid.UUID(workspace))
            if target is None:
                print(f"error: workspace {workspace} not found", file=sys.stderr)
                return 1
        else:
            found = list(await session.scalars(select(Workspace).limit(2)))
            if len(found) != 1:
                print(
                    f"error: pass w=<workspace-id> (found {len(found)} workspaces)", file=sys.stderr
                )
                return 1
            target = found[0]
        print(f"Importing {COMPANY_DIR} into workspace '{target.name}' ({target.id})")
        print(
            f"Embeddings: {deps.embedder.name} {deps.embedder.model}; collection {deps.collection}"
        )
        try:
            results = await import_company_files(
                session, target.id, deps, approve=approve, allow_todo=allow_todo
            )
        except (EmbeddingError, VectorStoreError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    await get_engine().dispose()
    for result in results:
        detail = f"{result.chunks} chunks" if result.chunks else result.message
        print(f"  {result.outcome:<13} {result.path}  {detail}")
    if not approve and any(r.outcome in ("created", "updated") for r in results):
        print("Imported documents are not approved yet: approve them on the Knowledge page.")
    return 1 if any(r.outcome == "invalid" for r in results) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--workspace")
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--allow-todo", action="store_true")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.workspace, args.approve, args.allow_todo)))
