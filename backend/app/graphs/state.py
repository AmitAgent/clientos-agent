"""Graph state (13A): ids, statuses and short reasons only. It is checkpointed after every node,
so it never holds rows, sessions, page text or model output; nodes load what they need by id.

One schema serves the research, builder and outreach graphs so the pipeline can compose them as
subgraphs that read and write the same keys. ``total=False``: a key is absent until a node sets it.
"""

from typing import Any, TypedDict


class PipelineState(TypedDict, total=False):
    workspace_id: str
    organization_id: str
    language: str  # proposal language: en or hi
    campaign_id: str | None  # without one, the pipeline ends after the builder

    product_key: str | None  # an existing product's campaign: the builder does not run

    # Research (13B)
    research_id: str
    research_status: str  # succeeded | failed
    research_error: str | None
    classified: bool
    confidence: float
    backed_claims: int
    research_outcome: str  # sufficient | insufficient
    research_reasons: list[str]
    research_review: str  # the person's answer at the review gate: continue | retry

    # Builder (13C): stage -> builder run id of its successful run
    stage_runs: dict[str, str]
    proposal_id: str
    gate_error: str | None  # why a gate was not passed; the gate asks again

    # Outreach (13E)
    target_id: str
    draft_id: str
    send_outcome: str  # denied | queued | task | sent | failed
    send_reason: str | None


class DemoState(TypedDict, total=False):
    """The two-node test graph (13A)."""

    value: int
    approved: bool
    note: str | None


def ids_only(state: dict[str, Any]) -> dict[str, Any]:
    """The state as stored on the pipeline run for people to read (it is already ids only)."""
    return {k: v for k, v in state.items() if not k.startswith("_")}
