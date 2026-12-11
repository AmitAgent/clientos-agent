"""Background handler for organization research runs (4D).

Research jobs are queued with ``max_tries=1``: a retry would fetch and pay for the model again. The
run records its own failure, so the job itself only fails for a run that no longer exists.
"""

import uuid
from typing import Any

from app.core.config import get_settings
from app.integrations.llm.base import LLMError, get_llm_client
from app.integrations.search.base import SearchError, get_configured_search_provider
from app.integrations.web.fetcher import get_web_fetcher
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.models.organization_research import OrganizationResearch
from app.services.research import FINISHED, ResearchDeps, execute_research, fail_research, summary
from app.services.tenancy import get_scoped

RESEARCH_JOB = "research_organization"


@job(RESEARCH_JOB)
async def research_organization(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    session = ctx.session
    research = await get_scoped(
        session, OrganizationResearch, uuid.UUID(payload["research_id"]), ctx.job.workspace_id
    )
    if research is None:
        raise PermanentJobError("The research run no longer exists.")

    if research.status in FINISHED:
        return summary(research)  # never fetch and pay twice for one run

    settings = get_settings()
    try:
        llm = get_llm_client(settings)
    except LLMError as exc:
        research = await fail_research(session, research, str(exc))
        return summary(research)
    try:
        search = get_configured_search_provider(settings)
    except SearchError:
        search = None  # research still reads the organization's own website
    deps = ResearchDeps(
        settings=settings,
        llm=llm,
        fetcher=get_web_fetcher(),
        search=search,
        progress=ctx.set_progress,
    )
    research = await execute_research(session, research, deps)
    return summary(research)
