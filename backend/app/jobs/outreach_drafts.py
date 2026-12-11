"""Background handler that drafts first touches for a campaign's pending targets (8E, 8F).

Queued with ``max_tries=1`` (a retry would pay for the model again). Each target is committed on
its own; failures are listed in the job result.
"""

import uuid
from typing import Any

from app.core.config import get_settings
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.llm.base import LLMError, get_llm_client
from app.integrations.vector.base import VectorStoreError
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.models.campaign import Campaign
from app.services.knowledge import KnowledgeDeps, knowledge_deps
from app.services.outreach import OutreachDeps, generate_for_campaign
from app.services.tenancy import get_scoped

OUTREACH_DRAFTS_JOB = "outreach_drafts"


@job(OUTREACH_DRAFTS_JOB)
async def outreach_drafts(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    session = ctx.session
    campaign = await get_scoped(
        session, Campaign, uuid.UUID(payload["campaign_id"]), ctx.job.workspace_id
    )
    if campaign is None:
        raise PermanentJobError("The campaign no longer exists.")
    settings = get_settings()
    try:
        llm = get_llm_client(settings)
    except LLMError as exc:
        raise PermanentJobError(str(exc)) from exc
    knowledge: KnowledgeDeps | None = None
    try:
        knowledge = knowledge_deps(settings)
    except (EmbeddingError, VectorStoreError):
        knowledge = None  # the offer then comes from accepted opportunities only
    target_ids = [uuid.UUID(t) for t in payload.get("target_ids") or []]
    user_id = uuid.UUID(payload["user_id"]) if payload.get("user_id") else None
    return await generate_for_campaign(
        session,
        campaign,
        OutreachDeps(settings=settings, llm=llm, knowledge=knowledge),
        target_ids=target_ids or None,
        user_id=user_id,
        progress=ctx.set_progress,
    )
