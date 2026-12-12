"""The two-node test graph (13A): proves checkpoints and human interrupts work here.

``prepare`` sets a value; ``approve`` stops at a human gate (``interrupt``) and resumes with the
person's answer, ``{"approved": bool, "note": str | None}``. A worker restart between the two is
harmless: the checkpoint holds the state and the gate's place.
"""

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from app.graphs.runtime import GraphContext, node
from app.graphs.state import DemoState


async def prepare(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    return {"value": int(state.get("value") or 0) + 1, "_detail": "prepared"}


async def approve(state: dict[str, Any], ctx: GraphContext) -> dict[str, Any]:
    answer = interrupt(
        {"gate": "approve", "message": "Approve the value?", "value": state["value"]}
    )
    answer = answer if isinstance(answer, dict) else {"approved": bool(answer)}
    return {"approved": bool(answer.get("approved")), "note": answer.get("note")}


def build_demo_graph(
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(DemoState)
    graph.add_node("prepare", node("prepare", prepare))
    graph.add_node("approve", node("approve", approve))
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "approve")
    graph.add_edge("approve", END)
    return graph.compile(checkpointer=checkpointer)
