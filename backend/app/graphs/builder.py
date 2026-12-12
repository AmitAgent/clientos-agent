"""Builder subgraph (13C): the seven builder stages in order, with three human gates.

    workflows → [workflows gate] → inefficiencies → opportunities → [opportunities gate]
      → blueprint → automation → impact → proposal → [proposal gate]

Each stage node creates a builder run and executes it through ``services.builder.execute_stage``
(the same code the Builder tab's jobs run; 6M), so its prerequisites, guardrails, versioning and
agent tracking all apply. A stage that already succeeded in this thread is not run again. A stage
that fails raises ``NodeFailed``: the run stops there and a retry runs that stage again.

Gates (answers are ``Command(resume=...)`` values):

* ``workflows``: the owner confirms or rejects the discovered workflows (Builder tab), then
  answers ``{"action": "continue"}``. At least one workflow must not be rejected. Rejected
  workflows are left out of every later stage (``current_workflows`` skips them).
* ``opportunities``: the owner accepts the opportunities to build (Builder tab, or in the answer:
  ``{"accept": [ids], "reject": [ids]}``). At least one must be accepted; the blueprint and
  everything after it use the accepted set only.
* ``proposal``: the owner approves the proposal (Proposal view, where guardrail violations must be
  fixed or overridden; or ``{"approve": true}`` in the answer, which applies the same rules).

A gate whose condition is not met asks again with ``gate_error`` saying why.
"""

from __future__ import annotations

import uuid
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from app.core.errors import AppError
from app.graphs.runtime import TRANSIENT, GraphContext, NodeFailed, NodeFn, node
from app.graphs.state import PipelineState
from app.models.builder import (
    BuilderRun,
    OpportunityStatus,
    ProposalStatus,
    RunStatus,
    SolutionProposal,
    Stage,
)
from app.models.organization import Organization
from app.models.user import User
from app.schemas.builder import OpportunityReview
from app.services import builder as builder_service
from app.services import builder_review
from app.services.tenancy import get_scoped

STAGES = [s.value for s in Stage]
NO_MODEL_STAGES = {Stage.IMPACT.value}
GATE_AFTER = {
    Stage.WORKFLOWS.value: "workflows_gate",
    Stage.OPPORTUNITIES.value: "opportunities_gate",
    Stage.PROPOSAL.value: "proposal_gate",
}


async def _org(state: dict[str, Any], ctx: GraphContext) -> Organization:
    org = await get_scoped(
        ctx.session, Organization, uuid.UUID(state["organization_id"]), ctx.workspace_id
    )
    if org is None:
        raise NodeFailed("The organization no longer exists.")
    return org


async def _user(ctx: GraphContext) -> User | None:
    return await ctx.session.get(User, ctx.user_id) if ctx.user_id else None


def stage_node(stage: str) -> NodeFn:
    label = builder_service.STAGE_LABELS[stage]

    async def run_stage(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
        session = ctx.session
        runs = dict(state.get("stage_runs") or {})
        done = await session.get(BuilderRun, uuid.UUID(runs[stage])) if stage in runs else None
        if done is not None and done.status == RunStatus.SUCCEEDED.value:
            return {"_detail": f"{label} already done in this run"}
        org = await _org(state, ctx)
        reason = await builder_service.blocked_reason(session, org, stage)
        if reason is not None:
            raise NodeFailed(f"{label} cannot run: {reason}")
        active = await builder_review.active_run(session, org)
        if active is not None:
            raise NodeFailed(f"The {active.stage} stage is already running for this organization.")
        if stage == Stage.OPPORTUNITIES.value and ctx.deps.knowledge is None:
            raise NodeFailed("The knowledge base is not available (Qdrant or embeddings).")
        deps = ctx.deps.builder(
            str(state.get("language") or "en"), needs_llm=stage not in NO_MODEL_STAGES
        )
        run = BuilderRun(
            workspace_id=ctx.workspace_id,
            organization_id=org.id,
            stage=stage,
            created_by_id=ctx.user_id,
        )
        session.add(run)
        await session.commit()
        run = await builder_service.execute_stage(session, run, deps)
        if run.status != RunStatus.SUCCEEDED.value:
            raise NodeFailed(f"{label} failed: {run.error}")
        runs[stage] = str(run.id)
        update: dict[str, Any] = {"stage_runs": runs, "_detail": _summary(run)}
        if stage == Stage.PROPOSAL.value:
            proposal = await builder_service.current_one(session, org, SolutionProposal)
            if proposal is not None:
                update["proposal_id"] = str(proposal.id)
        return update

    return run_stage


def _summary(run: BuilderRun) -> str:
    counts = [f"{v} {k}" for k, v in (run.summary or {}).items() if isinstance(v, int)]
    return ", ".join(counts[:4]) or "done"


async def workflows_gate(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    org = await _org(state, ctx)
    flows = await builder_service.current_workflows(ctx.session, org, include_rejected=True)
    interrupt(
        {
            "gate": "workflows",
            "message": "Confirm or reject the discovered workflows in the Builder tab, then "
            "continue. Rejected workflows are left out of everything that follows.",
            "workflows": len(flows),
            "error": state.get("gate_error"),
            "actions": ["continue"],
        }
    )
    kept = await builder_service.current_workflows(ctx.session, org)
    if not kept:
        return {"gate_error": "Every workflow is rejected; keep at least one."}
    rejected = len(flows) - len(kept)
    return {"gate_error": None, "_detail": f"{len(kept)} workflow(s) kept, {rejected} rejected"}


async def opportunities_gate(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    org = await _org(state, ctx)
    session = ctx.session
    rows = await builder_service.current_opportunities(session, org)
    answer = interrupt(
        {
            "gate": "opportunities",
            "message": "Accept the opportunities to build (Builder tab), then continue. The "
            "blueprint and proposal use the accepted ones only.",
            "opportunities": [
                {"id": str(r.id), "title": r.title, "status": r.status} for r in rows
            ],
            "error": state.get("gate_error"),
            "actions": ["continue"],
        }
    )
    answer = answer if isinstance(answer, dict) else {}
    decisions = {str(i): OpportunityStatus.ACCEPTED.value for i in answer.get("accept") or []}
    decisions |= {str(i): OpportunityStatus.REJECTED.value for i in answer.get("reject") or []}
    if decisions:
        user = await _user(ctx)
        if user is None:
            return {"gate_error": "Decisions in the answer need the person who started the run."}
        for row in rows:
            if str(row.id) in decisions:
                builder_review.review_opportunity(
                    row, OpportunityReview.model_validate({"status": decisions[str(row.id)]}), user
                )
        await session.commit()
    accepted = [r for r in rows if r.status == OpportunityStatus.ACCEPTED.value]
    if not accepted:
        return {"gate_error": "Accept at least one opportunity."}
    return {"gate_error": None, "_detail": f"{len(accepted)} opportunity(ies) accepted"}


async def proposal_gate(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    org = await _org(state, ctx)
    session = ctx.session
    proposal = await builder_service.current_one(session, org, SolutionProposal)
    answer = interrupt(
        {
            "gate": "proposal",
            "message": "Review and approve the proposal (fix or override guardrail findings), "
            "then continue.",
            "proposal_id": str(proposal.id) if proposal else None,
            "error": state.get("gate_error"),
            "actions": ["continue", "approve"],
        }
    )
    answer = answer if isinstance(answer, dict) else {}
    proposal = await builder_service.current_one(session, org, SolutionProposal)
    if proposal is None:
        return {"gate_error": "There is no current proposal."}
    if answer.get("approve") and proposal.status == ProposalStatus.DRAFT.value:
        user = await _user(ctx)
        if user is None:
            return {"gate_error": "Approving in the answer needs the person who started the run."}
        try:
            await builder_review.transition_proposal(
                session, proposal, ProposalStatus.APPROVED.value, user
            )
            await session.commit()
        except AppError as exc:
            await session.rollback()
            return {"gate_error": exc.message}
    if proposal.status not in (ProposalStatus.APPROVED.value, ProposalStatus.SENT.value):
        return {"gate_error": "Approve the proposal first."}
    return {
        "gate_error": None,
        "proposal_id": str(proposal.id),
        "_detail": f"proposal v{proposal.version} approved",
    }


def _again_or(next_node: str, gate: str):  # noqa: ANN202
    def route(state: dict[str, Any]) -> str:
        return gate if state.get("gate_error") else next_node

    return route


def builder_graph() -> StateGraph[Any, Any, Any, Any]:
    graph = StateGraph(PipelineState)
    for stage in STAGES:
        graph.add_node(stage, node(stage, stage_node(stage)), retry_policy=TRANSIENT)
    graph.add_node("workflows_gate", node("workflows_gate", workflows_gate))
    graph.add_node("opportunities_gate", node("opportunities_gate", opportunities_gate))
    graph.add_node("proposal_gate", node("proposal_gate", proposal_gate))

    graph.add_edge(START, STAGES[0])
    for current, following in zip(STAGES, [*STAGES[1:], END], strict=True):
        gate = GATE_AFTER.get(current)
        if gate is None:
            graph.add_edge(current, following)
            continue
        graph.add_edge(current, gate)
        graph.add_conditional_edges(gate, _again_or(following, gate), [gate, following])
    return graph


def build_builder_graph(checkpointer: Any = None) -> CompiledStateGraph[Any, Any, Any, Any]:
    return builder_graph().compile(checkpointer=checkpointer)
