"""Conversation subgraph (13D): route each inbound message by its label.

``message.received`` (published when an inbound email or WhatsApp message is recorded) queues a
``process_inbound`` job through the event dispatcher (``identity_resolution``); the job calls
``services.conversation_pipeline.process_inbound``, which runs this graph:

    intake → route → [decline] → qualify → remember → [reply] → finish

``intake`` links the lead, classifies the message and records the classification (11A, 11B).
``route`` picks a branch from the effective label; the branch decides which optional steps run:

=========  ==================================================  =======  =====  ===================
branch     labels                                              decline  reply  what happens
=========  ==================================================  =======  =====  ===================
suppress   opt_out                                             yes      no     contact suppressed,
                                                                                lead Do not contact,
                                                                                queued sends
                                                                                cancelled
stop       not_interested                                      yes      no     lead Rejected, queued
                                                                                sends cancelled
review     complaint; opt_out or not_interested below the      yes      yes    AI paused, flagged
           confidence threshold                                                 for the owner;
                                                                                complaint handed
                                                                                over
escalate   interested, pricing_request, demo_request,          no       yes    qualified; handover
           custom_dev_request                                                   for the owner (12A,
                                                                                12C) or a draft
answer     question, other (and anything unclassified)         no       yes    reply drafted from
                                                                                approved knowledge,
                                                                                or handover
automatic  auto_reply, out_of_office, wrong_contact            no       no     recorded only
client     anything else from an active client (18H)           no       no     no qualification
                                                                                and no sales reply:
                                                                                support ticket,
                                                                                acknowledgement
                                                                                draft, owner told
=========  ==================================================  =======  =====  ===================

An opt-out from a client is still an opt-out (``suppress``); automatic replies stay
``automatic``. Every other message from an active client takes the ``client`` branch:
``route → remember → client_care → finish``.

Every branch runs ``qualify`` (escalation rules and the qualification agent decide whether the
owner must step in), ``remember`` (rolling summary) and ``finish`` (handover packets, commit,
owner notifications). The graph has no checkpointer: one message is processed in one job, and
running it again does nothing (the classification row is unique per message).
"""

from __future__ import annotations

import uuid
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from typing_extensions import TypedDict

from app.graphs.runtime import GraphContext, GraphDeps, config_for, node
from app.models.conversation import Label
from app.services import conversation_pipeline as steps
from app.services.conversations import ConversationDeps

BRANCHES: dict[str, dict[str, bool]] = {
    "suppress": {"decline": True, "reply": False},
    "stop": {"decline": True, "reply": False},
    "review": {"decline": True, "reply": True},
    "escalate": {"decline": False, "reply": True},
    "answer": {"decline": False, "reply": True},
    "automatic": {"decline": False, "reply": False},
    "client": {"decline": False, "reply": False},
}
ESCALATE = {Label.INTERESTED, Label.PRICING_REQUEST, Label.DEMO_REQUEST, Label.CUSTOM_DEV_REQUEST}
AUTOMATIC = {Label.AUTO_REPLY, Label.OUT_OF_OFFICE, Label.WRONG_CONTACT}


class ConversationState(TypedDict, total=False):
    workspace_id: str
    log_id: str
    skipped: str | None
    label: str
    branch: str
    result: dict[str, Any]


def branch_for(label: str, review: bool, client: bool = False) -> str:
    if client and label not in (Label.OPT_OUT, *AUTOMATIC):
        return "client"
    if label == Label.COMPLAINT:
        return "review"
    if label == Label.OPT_OUT:
        return "review" if review else "suppress"
    if label == Label.NOT_INTERESTED:
        return "review" if review else "stop"
    if label in ESCALATE:
        return "escalate"
    if label in AUTOMATIC:
        return "automatic"
    return "answer"


def _inbound(ctx: GraphContext) -> steps.Inbound:
    return ctx.scratch["inbound"]


def _deps(ctx: GraphContext) -> ConversationDeps:
    return ctx.scratch["deps"]


async def intake(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    found = await steps.intake(
        ctx.session, ctx.workspace_id, uuid.UUID(state["log_id"]), _deps(ctx)
    )
    if isinstance(found, dict):
        return {"skipped": found.get("skipped"), "result": found}
    ctx.scratch["inbound"] = found
    return {"label": found.label}


async def route(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    from app.services.clients import active_client

    inbound = _inbound(ctx)
    inbound.client = await active_client(ctx.session, ctx.workspace_id, inbound.org.id)
    branch = branch_for(inbound.label, inbound.review, client=inbound.client is not None)
    inbound.actions.append({"step": "route", "branch": branch, "label": inbound.label})
    return {"branch": branch}


async def decline(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    await steps.decline(ctx.session, _inbound(ctx))
    return {}


async def qualify(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    await steps.qualify(ctx.session, _inbound(ctx), _deps(ctx))
    return {}


async def remember(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    await steps.remember(ctx.session, _inbound(ctx), _deps(ctx))
    return {}


async def reply(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    await steps.reply(ctx.session, _inbound(ctx), _deps(ctx))
    return {}


async def client_care(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    await steps.client_care(ctx.session, _inbound(ctx), _deps(ctx))
    return {}


async def finish(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    return {"result": await steps.finish(ctx.session, _inbound(ctx), _deps(ctx))}


def after_intake(state: dict[str, Any]) -> str:
    return END if state.get("skipped") else "route"


def after_route(state: dict[str, Any]) -> str:
    if state["branch"] == "client":
        return "remember"  # no sales qualification for a client
    return "decline" if BRANCHES[state["branch"]]["decline"] else "qualify"


def after_remember(state: dict[str, Any]) -> str:
    if state["branch"] == "client":
        return "client_care"
    return "reply" if BRANCHES[state["branch"]]["reply"] else "finish"


def build_conversation_graph() -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(ConversationState)
    for name, fn in (
        ("intake", intake),
        ("route", route),
        ("decline", decline),
        ("qualify", qualify),
        ("remember", remember),
        ("reply", reply),
        ("client_care", client_care),
        ("finish", finish),
    ):
        graph.add_node(name, node(name, fn))
    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", after_intake, ["route", END])
    graph.add_conditional_edges("route", after_route, ["decline", "qualify", "remember"])
    graph.add_edge("decline", "qualify")
    graph.add_edge("qualify", "remember")
    graph.add_conditional_edges("remember", after_remember, ["reply", "client_care", "finish"])
    graph.add_edge("reply", "finish")
    graph.add_edge("client_care", "finish")
    graph.add_edge("finish", END)
    return graph.compile()


_GRAPH: CompiledStateGraph[Any, Any, Any, Any] | None = None


async def run_conversation(
    session: Any, workspace_id: uuid.UUID, log_id: uuid.UUID, deps: ConversationDeps
) -> dict[str, Any]:
    """Process one inbound message. Returns the label and the steps' actions (or why it was
    skipped). Commits."""
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_conversation_graph()
    ctx = GraphContext(
        session=session,
        deps=GraphDeps(settings=deps.settings, llm=deps.llm, knowledge=deps.knowledge),
        workspace_id=workspace_id,
        scratch={"deps": deps},
    )
    state = await _GRAPH.ainvoke(
        {"workspace_id": str(workspace_id), "log_id": str(log_id)}, config_for(ctx)
    )
    return dict(state.get("result") or {})
