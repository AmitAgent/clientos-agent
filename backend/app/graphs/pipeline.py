"""The organization pipeline (13E): research, builder and outreach as one checkpointed graph.

    research (subgraph, 13B) → builder (subgraph, 13C)
      → [with a campaign] outreach_draft → [draft gate] → send

A campaign for an existing product (``product_key``) goes from research straight to
``outreach_draft``: no workflows, blueprint or proposal are made for its prospects.

* ``outreach_draft`` adds the organization to the run's campaign (if it is not a target yet; the
  campaign's eligibility rules apply, 8C) and writes its first-touch draft (8E), unless a current
  draft that is not rejected exists.
* The ``draft_approval`` gate waits until the draft is approved (Campaigns, where guardrail
  findings block approval; or ``{"approve": true}`` in the answer, which applies the same rules).
  **Nothing is sent without an approved draft**, whatever ``REQUIRE_APPROVAL`` says.
* ``send`` passes the approved draft to ``dispatch_message`` (8G): the send policy (consent,
  suppression, caps, quiet hours, sender health, allow-list) decides; a refusal fails the node
  with the policy's reason, so it can be retried later (after quiet hours, for example).

Without a campaign the run ends after the proposal is approved.
"""

from __future__ import annotations

import uuid
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from sqlalchemy import select

from app.core.errors import AppError
from app.graphs.builder import builder_graph
from app.graphs.research import research_graph
from app.graphs.runtime import TRANSIENT, GraphContext, NodeFailed, node
from app.graphs.state import PipelineState
from app.models.campaign import Campaign, CampaignTarget, TargetStatus
from app.models.message_draft import DraftStatus, MessageDraft
from app.models.user import User
from app.services import campaigns, outreach
from app.services.dispatch import dispatch_message
from app.services.tenancy import get_scoped

FRESH = {DraftStatus.DRAFT.value, DraftStatus.PENDING_APPROVAL.value, DraftStatus.APPROVED.value}


async def _campaign(state: dict[str, Any], ctx: GraphContext) -> Campaign:
    campaign = await get_scoped(
        ctx.session, Campaign, uuid.UUID(str(state["campaign_id"])), ctx.workspace_id
    )
    if campaign is None:
        raise NodeFailed("The campaign no longer exists.")
    return campaign


async def _draft(state: dict[str, Any], ctx: GraphContext) -> MessageDraft | None:
    if not state.get("draft_id"):
        return None
    return await get_scoped(
        ctx.session, MessageDraft, uuid.UUID(state["draft_id"]), ctx.workspace_id
    )


async def outreach_draft(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    session = ctx.session
    campaign = await _campaign(state, ctx)
    org_id = uuid.UUID(state["organization_id"])
    statement = select(CampaignTarget).where(
        CampaignTarget.campaign_id == campaign.id, CampaignTarget.organization_id == org_id
    )
    target = await session.scalar(statement)
    if target is None:
        try:
            await campaigns.add_targets(session, campaign, organization_ids=[org_id])
        except AppError as exc:
            raise NodeFailed(exc.message) from exc
        await session.commit()
        target = await session.scalar(statement)
    if target is not None and target.status == TargetStatus.SKIPPED.value:
        # Research may have saved a contact since the target was skipped.
        await campaigns.evaluate(session, campaign, target)
        await session.commit()
    if target is None or target.status == TargetStatus.SKIPPED.value:
        why = target.skip_reason if target is not None else "it could not be added"
        raise NodeFailed(f"The organization cannot be contacted in this campaign: {why}")
    draft = await outreach.current_draft(session, target)
    if draft is not None and draft.status in FRESH | {
        DraftStatus.QUEUED.value,
        DraftStatus.SENT.value,
    }:
        return {"target_id": str(target.id), "draft_id": str(draft.id), "_detail": "draft exists"}
    try:
        draft = await outreach.draft_target(
            session, campaign, target, ctx.deps.outreach(), user_id=ctx.user_id
        )
    except AppError as exc:
        await session.rollback()
        raise NodeFailed(exc.message) from exc
    await session.commit()
    blocking = int((draft.lint or {}).get("blocking", 0))
    return {
        "target_id": str(target.id),
        "draft_id": str(draft.id),
        "_detail": f"draft v{draft.version} written, {blocking} blocking finding(s)",
    }


async def draft_gate(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    session = ctx.session
    answer = interrupt(
        {
            "gate": "draft_approval",
            "message": "Approve the first message (Campaigns → the campaign → Drafts), then "
            "continue. Nothing is sent without your approval.",
            "draft_id": state.get("draft_id"),
            "campaign_id": state.get("campaign_id"),
            "error": state.get("gate_error"),
            "actions": ["continue", "approve"],
        }
    )
    answer = answer if isinstance(answer, dict) else {}
    draft = await _draft(state, ctx)
    if draft is None:
        return {"gate_error": "The draft no longer exists."}
    # A newer version (an edit) replaces the one the gate was opened for.
    if not draft.is_current and draft.target_id:
        target = await session.get(CampaignTarget, draft.target_id)
        newer = await outreach.current_draft(session, target) if target else None
        draft = newer or draft
    if answer.get("approve") and draft.status in outreach.REVIEWABLE:
        user = await session.get(User, ctx.user_id) if ctx.user_id else None
        if user is None:
            return {"gate_error": "Approving in the answer needs the person who started the run."}
        try:
            await outreach.approve(session, draft, user)
            await session.commit()
        except AppError as exc:
            await session.rollback()
            return {"gate_error": exc.message, "draft_id": str(draft.id)}
    if draft.status != DraftStatus.APPROVED.value:
        return {
            "gate_error": f"Approve the draft first (it is {draft.status}).",
            "draft_id": str(draft.id),
        }
    return {
        "gate_error": None,
        "draft_id": str(draft.id),
        "_detail": f"draft v{draft.version} approved",
    }


async def send(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    if state.get("send_outcome") in ("queued", "sent", "task"):
        return {"_detail": f"already {state['send_outcome']}"}
    session = ctx.session
    draft = await _draft(state, ctx)
    if draft is None:
        raise NodeFailed("The draft no longer exists.")
    if draft.status != DraftStatus.APPROVED.value or not draft.is_current:
        raise NodeFailed(f"Only an approved draft is sent; this one is {draft.status}.")
    user = await session.get(User, ctx.user_id) if ctx.user_id else None
    result = await dispatch_message(
        session, draft, ctx.deps.settings, actor=user, enqueue=ctx.deps.enqueue
    )
    await session.commit()
    outcome = result.outcome
    if outcome == "denied":
        raise NodeFailed(f"The send policy refused: {result.evaluation.reason}")
    if outcome == "failed":
        error = result.log.error if result.log is not None else "unknown error"
        raise NodeFailed(f"The provider refused the message: {error}")
    return {"send_outcome": outcome, "send_reason": None, "_detail": f"message {outcome}"}


def after_research(state: dict[str, Any]) -> str:
    return "outreach_draft" if state.get("product_key") else "builder"


def after_builder(state: dict[str, Any]) -> str:
    return "outreach_draft" if state.get("campaign_id") else END


def after_draft_gate(state: dict[str, Any]) -> str:
    return "draft_gate" if state.get("gate_error") else "send"


def pipeline_graph() -> StateGraph[Any, Any, Any, Any]:
    graph = StateGraph(PipelineState)
    graph.add_node("research", research_graph().compile())
    graph.add_node("builder", builder_graph().compile())
    graph.add_node("outreach_draft", node("outreach_draft", outreach_draft), retry_policy=TRANSIENT)
    graph.add_node("draft_gate", node("draft_gate", draft_gate))
    graph.add_node("send", node("send", send))
    graph.add_edge(START, "research")
    graph.add_conditional_edges("research", after_research, ["builder", "outreach_draft"])
    graph.add_conditional_edges("builder", after_builder, ["outreach_draft", END])
    graph.add_edge("outreach_draft", "draft_gate")
    graph.add_conditional_edges("draft_gate", after_draft_gate, ["draft_gate", "send"])
    graph.add_edge("send", END)
    return graph


def build_pipeline_graph(checkpointer: Any = None) -> CompiledStateGraph[Any, Any, Any, Any]:
    return pipeline_graph().compile(checkpointer=checkpointer)
