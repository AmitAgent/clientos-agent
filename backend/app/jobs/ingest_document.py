"""Background ingestion of one knowledge document (5B).

Embedding or vector-store failures are retried by the job runner (up to ``JOB_MAX_TRIES``); after
the last attempt, or for a configuration error, the document is marked ``failed`` with the reason.
The job is safe to run twice: ingestion overwrites the same points.
"""

import uuid
from typing import Any

from app.core.config import get_settings
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.vector.base import VectorStoreError
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.models.knowledge_document import DocStatus, KnowledgeDocument
from app.services.knowledge import ingest_document, knowledge_deps, mark_failed
from app.services.tenancy import get_scoped

INGEST_JOB = "ingest_document"


@job(INGEST_JOB)
async def ingest_document_job(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    session = ctx.session
    document = await get_scoped(
        session, KnowledgeDocument, uuid.UUID(payload["document_id"]), ctx.job.workspace_id
    )
    if document is None:
        raise PermanentJobError("The document no longer exists.")
    if document.version != payload.get("version", document.version):
        return {"skipped": "a newer version is queued"}

    try:
        deps = knowledge_deps(get_settings())
    except (EmbeddingError, VectorStoreError) as exc:
        await mark_failed(session, document, str(exc))
        return {"status": DocStatus.FAILED.value, "error": str(exc)}

    document.status = DocStatus.INDEXING.value
    document.error = None
    await session.commit()
    await ctx.set_progress(10)
    try:
        result = await ingest_document(session, document, deps)
    except (EmbeddingError, VectorStoreError) as exc:
        await session.rollback()
        await session.refresh(document)
        if ctx.job.attempts >= ctx.job.max_tries:
            await mark_failed(session, document, str(exc))
            return {"status": DocStatus.FAILED.value, "error": str(exc)}
        raise  # the runner retries
    return {
        "status": document.status,
        "chunks": result.chunks,
        "removed": result.removed,
        "tokens": result.tokens,
        "cost_usd": result.cost_usd,
    }
