"""Run the conversation pipeline for one inbound message (11A-11F, 12A). Payload:
``{"log_id": ...}``. Queued by the ``message.received`` hook; safe to run twice (the second run
finds the classification and stops). No LLM provider configured: rules only, and anything the
rules cannot settle is flagged for a person."""

import uuid
from typing import Any

from app.core.config import get_settings
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.llm.base import LLMClient, LLMError, get_llm_client
from app.integrations.vector.base import VectorStoreError
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.services.conversation_pipeline import process_inbound
from app.services.conversations import ConversationDeps
from app.services.identity_resolution import PROCESS_INBOUND_JOB
from app.services.knowledge import KnowledgeDeps, knowledge_deps


def conversation_deps() -> ConversationDeps:
    settings = get_settings()
    llm: LLMClient | None
    try:
        llm = get_llm_client(settings)
    except LLMError:
        llm = None
    knowledge: KnowledgeDeps | None
    try:
        knowledge = knowledge_deps(settings)
    except (EmbeddingError, VectorStoreError):
        knowledge = None
    return ConversationDeps(settings=settings, llm=llm, knowledge=knowledge)


@job(PROCESS_INBOUND_JOB)
async def process_inbound_job(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        log_id = uuid.UUID(payload["log_id"])
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("The job has no valid log_id.") from exc
    return await process_inbound(ctx.session, ctx.job.workspace_id, log_id, conversation_deps())
