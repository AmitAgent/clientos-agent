"""Research subgraph (13B): research → classify → validate, and a human review when the data is
too thin.

* ``research`` runs (or reuses) an organization research run through ``services.research``: it
  fetches the pages, extracts claims and runs the post-extraction steps (validation,
  classification, confidence; 4D-4F). A run that already succeeded in this thread is not repeated.
* ``classify`` runs the classification step again when it failed on the run (the pages are not
  fetched again).
* ``validate`` runs the validation and confidence steps again when they failed, then decides:
  the research is ``sufficient`` when the run succeeded, the profile confidence is at least
  ``PIPELINE_MIN_RESEARCH_CONFIDENCE`` and at least ``PIPELINE_MIN_BACKED_CLAIMS`` claims are backed
  by a source (sourced or confirmed).
* ``review`` (insufficient data) stops at the ``research_review`` gate. A person reviews the claims
  in the Research tab and answers ``{"action": "continue"}`` (go on with what is there) or
  ``{"action": "retry"}`` (research again).
"""

from __future__ import annotations

import uuid
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from app.graphs.runtime import TRANSIENT, GraphContext, NodeFailed, node
from app.graphs.state import PipelineState
from app.models.organization import Organization
from app.models.organization_research import OrganizationResearch, ResearchStatus
from app.services import research as research_service
from app.services.tenancy import get_scoped

CLASSIFICATION = "Classification"
VALIDATION = "Validation"
CONFIDENCE = "Confidence"
BACKED = ("sourced", "confirmed")


async def _org(state: dict[str, Any], ctx: GraphContext) -> Organization:
    org = await get_scoped(
        ctx.session, Organization, uuid.UUID(state["organization_id"]), ctx.workspace_id
    )
    if org is None:
        raise NodeFailed("The organization no longer exists.")
    if org.merged_into_id is not None:
        raise NodeFailed("This organization was merged into another; run the other one.")
    return org


async def _run(state: dict[str, Any], ctx: GraphContext) -> OrganizationResearch | None:
    if not state.get("research_id"):
        return None
    return await get_scoped(
        ctx.session, OrganizationResearch, uuid.UUID(state["research_id"]), ctx.workspace_id
    )


async def research(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    if state.get("research_status") == ResearchStatus.SUCCEEDED.value and await _run(state, ctx):
        return {"_detail": "already researched in this run"}
    org = await _org(state, ctx)
    session = ctx.session
    run = await research_service.active_research(session, ctx.workspace_id, org.id)
    if run is None:
        run = OrganizationResearch(
            workspace_id=ctx.workspace_id,
            organization_id=org.id,
            created_by_id=ctx.user_id,
            page_cap=ctx.deps.settings.research_max_pages,
        )
        session.add(run)
        await session.commit()
    run = await research_service.execute_research(session, run, ctx.deps.research())
    detail = (
        f"{run.pages_fetched} page(s) read, {run.claims_count} claim(s)"
        if run.status == ResearchStatus.SUCCEEDED.value
        else f"research failed: {run.error}"
    )
    return {
        "research_id": str(run.id),
        "research_status": run.status,
        "research_error": run.error,
        "_detail": detail,
    }


async def classify(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    run = await _run(state, ctx)
    if run is None or run.status != ResearchStatus.SUCCEEDED.value:
        return {"classified": False, "_detail": "nothing to classify"}
    again = CLASSIFICATION in research_service.failed_steps(run)
    if again:
        run = await research_service.rerun_step(
            ctx.session, run, CLASSIFICATION, ctx.deps.research()
        )
    profile = await research_service.get_or_create_profile(
        ctx.session, ctx.workspace_id, run.organization_id
    )
    classified = profile.industry not in (None, "unknown")
    detail = f"industry: {profile.industry or 'unknown'}" + (" (classified again)" if again else "")
    return {"classified": classified, "_detail": detail}


async def validate(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    settings = ctx.deps.settings
    run = await _run(state, ctx)
    if run is None or run.status != ResearchStatus.SUCCEEDED.value:
        error = (run.error if run else None) or state.get("research_error") or "no research run"
        reasons = [f"Research failed: {error}"]
        return {
            "research_outcome": "insufficient",
            "research_reasons": reasons,
            "confidence": 0.0,
            "backed_claims": 0,
            "_detail": reasons[0],
        }
    failed = research_service.failed_steps(run)
    for step in (VALIDATION, CONFIDENCE):
        if step in failed or (step == CONFIDENCE and VALIDATION in failed):
            run = await research_service.rerun_step(ctx.session, run, step, ctx.deps.research())
    profile = await research_service.get_or_create_profile(
        ctx.session, ctx.workspace_id, run.organization_id
    )
    claims = await research_service.current_claims(
        ctx.session, ctx.workspace_id, run.organization_id, run.id
    )
    backed = sum(1 for c in claims if c.status in BACKED)
    confidence = float(profile.confidence or 0.0)
    reasons = []
    if confidence < settings.pipeline_min_research_confidence:
        reasons.append(
            f"Profile confidence {confidence:.0%} is below "
            f"{settings.pipeline_min_research_confidence:.0%}."
        )
    if backed < settings.pipeline_min_backed_claims:
        reasons.append(
            f"{backed} claim(s) backed by a source; at least "
            f"{settings.pipeline_min_backed_claims} needed."
        )
    outcome = "insufficient" if reasons else "sufficient"
    return {
        "research_outcome": outcome,
        "research_reasons": reasons,
        "confidence": confidence,
        "backed_claims": backed,
        "_detail": f"{outcome}: confidence {confidence:.0%}, {backed} backed claim(s)",
    }


async def review(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    answer = interrupt(
        {
            "gate": "research_review",
            "message": "The research is too thin to build on. Review the claims in the Research "
            "tab, then continue with what is there or research again.",
            "reasons": state.get("research_reasons") or [],
            "research_id": state.get("research_id"),
            "actions": ["continue", "retry"],
        }
    )
    action = (answer or {}).get("action", "continue") if isinstance(answer, dict) else "continue"
    if action == "retry":
        return {"research_review": "retry", "research_status": "retry", "_detail": "research again"}
    return {"research_review": "continue", "_detail": "continue with the research as it is"}


def after_validate(state: dict[str, Any]) -> str:
    return "review" if state.get("research_outcome") == "insufficient" else END


def after_review(state: dict[str, Any]) -> str:
    return "research" if state.get("research_review") == "retry" else END


def research_graph() -> StateGraph[Any, Any, Any, Any]:
    graph = StateGraph(PipelineState)
    graph.add_node("research", node("research", research), retry_policy=TRANSIENT)
    graph.add_node("classify", node("classify", classify), retry_policy=TRANSIENT)
    graph.add_node("validate", node("validate", validate), retry_policy=TRANSIENT)
    graph.add_node("review", node("research_review", review))
    graph.add_edge(START, "research")
    graph.add_edge("research", "classify")
    graph.add_edge("classify", "validate")
    graph.add_conditional_edges("validate", after_validate, ["review", END])
    graph.add_conditional_edges("review", after_review, ["research", END])
    return graph


def build_research_graph(checkpointer: Any = None) -> CompiledStateGraph[Any, Any, Any, Any]:
    return research_graph().compile(checkpointer=checkpointer)
