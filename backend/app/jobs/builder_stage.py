"""Background handler for one builder stage run (6M).

Builder jobs are queued with ``max_tries=1``: a retry would pay for the model again. The run records
its own failure, so the job itself only fails for a run that no longer exists.
"""

import uuid
from typing import Any

from app.core.config import get_settings
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.llm.base import LLMClient, LLMError, get_llm_client
from app.integrations.vector.base import VectorStoreError
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.models.builder import BuilderRun, Stage
from app.services.builder import ACTIVE, BuilderDeps, execute_stage, finish
from app.services.knowledge import KnowledgeDeps, knowledge_deps
from app.services.tenancy import get_scoped

BUILDER_JOB = "builder_stage"
NO_MODEL_STAGES = {Stage.IMPACT.value}


def run_summary(run: BuilderRun) -> dict[str, Any]:
    return {
        "run_id": str(run.id),
        "stage": run.stage,
        "status": run.status,
        "artifact_version": run.artifact_version,
        "error": run.error,
    }


@job(BUILDER_JOB)
async def builder_stage(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    session = ctx.session
    run = await get_scoped(session, BuilderRun, uuid.UUID(payload["run_id"]), ctx.job.workspace_id)
    if run is None:
        raise PermanentJobError("The builder run no longer exists.")
    if run.status not in ACTIVE:
        return run_summary(run)  # never pay twice for one run

    settings = get_settings()
    llm: LLMClient | None = None
    if run.stage not in NO_MODEL_STAGES:
        try:
            llm = get_llm_client(settings)
        except LLMError as exc:
            run = await finish(session, run, error=str(exc))
            return run_summary(run)
    knowledge: KnowledgeDeps | None = None
    if run.stage == Stage.OPPORTUNITIES.value:
        try:
            knowledge = knowledge_deps(settings)
        except (EmbeddingError, VectorStoreError) as exc:
            run = await finish(session, run, error=f"The knowledge base is not available: {exc}")
            return run_summary(run)
    await ctx.set_progress(10)
    run = await execute_stage(
        session,
        run,
        BuilderDeps(
            settings=settings,
            llm=llm,
            knowledge=knowledge,
            language=str(payload.get("language") or "en"),
        ),
    )
    return run_summary(run)
