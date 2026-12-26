"""Agent management (14C): the 13 agents, their per-workspace configuration, and applying it.

Every agent run happens in a background job (or a pipeline run, which is a job). When a job starts,
``active(session, workspace_id)`` loads the workspace's configuration into a context variable
(``core/agent_overrides.py``) for the duration of the job:

* **enabled**: ``track_execution`` refuses a disabled agent before any model call (the execution is
  recorded as ``blocked``) with ``AgentDisabled``, whose message names the agent and where to turn
  it on; research, builder stages, drafts and classification record that message as their error.
  Lead discovery, which calls no model, is refused by its job.
* **model tier** and **temperature**: every call through the tracked client uses them instead of the
  call's own.
* **prompt versions**: ``get_prompt`` loads the pinned version instead of the one the agent asks for
  (only versions that exist can be pinned).
* **autonomy**: ``draft_only`` is the only level in the MVP (every message waits for approval).

Changes apply from the next job; a running job keeps the configuration it started with.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agent_overrides import AgentOverride, Overrides, current, for_key
from app.core.errors import AppError
from app.core.prompts import default_registry
from app.models.agent_configuration import AgentConfiguration
from app.services.agent_tracking import AgentDisabled
from app.services.tenancy import scoped_select

TIERS = ("fast", "smart")
AUTONOMY_LEVELS = ("draft_only",)


@dataclass(frozen=True)
class AgentSpec:
    key: str
    name: str
    description: str
    subphases: str
    executions: tuple[str, ...] = ()  # agent names on agent_executions rows
    prompts: tuple[str, ...] = ()
    uses_llm: bool = True
    built: bool = True


AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec(
        "lead_discovery",
        "Lead Discovery Agent",
        "Finds organizations through the discovery provider (Google Places or the fake).",
        "2H-2J",
        uses_llm=False,
    ),
    AgentSpec(
        "organization_research",
        "Organization Research Agent",
        "Reads an organization's website, extracts sourced claims, validates and classifies them.",
        "4C-4F",
        ("org_research", "org_research.extract", "org_research.validate", "org_research.classify"),
        ("org_research", "org_research_validate", "org_research_classify"),
    ),
    AgentSpec(
        "workflow_discovery",
        "Workflow Discovery Agent",
        "Hypothesizes how the organization works, department by department.",
        "6B",
        ("builder.workflow_discovery",),
        ("workflow_discovery",),
    ),
    AgentSpec(
        "inefficiency_detection",
        "Inefficiency Detection Agent",
        "Finds manual, repeated and error-prone steps in the kept workflows.",
        "6D",
        ("builder.inefficiency",),
        ("inefficiency",),
    ),
    AgentSpec(
        "solution_builder",
        "Software Solution Builder",
        "Proposes opportunities, the software blueprint and the automation design.",
        "6E, 6G, 6H",
        ("builder.opportunities", "builder.blueprint", "builder.automation_design"),
        ("opportunities", "blueprint", "automation_design"),
    ),
    AgentSpec(
        "workload_impact",
        "Workload Impact Analyzer",
        "Estimates hours saved as low, base and high ranges from stated assumptions.",
        "6I",
        uses_llm=False,
    ),
    AgentSpec(
        "proposal_generator",
        "Proposal Generator",
        "Writes the proposal narrative and checks it against the guardrails.",
        "6J, 6K",
        ("builder.proposal", "builder.guardrail_judge"),
        ("proposal", "guardrail_judge"),
    ),
    AgentSpec(
        "outreach",
        "Outreach Agent",
        "Writes first messages grounded in research and the approved offer.",
        "8E",
        ("outreach.first_touch",),
        ("outreach_first_touch", "outreach_product_intro"),
    ),
    AgentSpec(
        "voice_conversation",
        "Voice Conversation Agent",
        "AI voice calls with strict compliance gates.",
        "16C-16E",
        built=False,
    ),
    AgentSpec(
        "conversation_intelligence",
        "Conversation Intelligence Agent",
        "Classifies replies, keeps the conversation summary and drafts grounded answers.",
        "11B, 11D, 11E",
        ("conversation.classify", "conversation.summarize", "conversation.respond"),
        ("conversation_classify", "conversation_summary", "conversation_reply"),
    ),
    AgentSpec(
        "lead_qualification",
        "Lead Qualification Agent",
        "Decides when the owner must step in.",
        "12A",
        ("conversation.qualify",),
        ("conversation_qualify",),
    ),
    AgentSpec(
        "human_handover",
        "Human Handover Agent",
        "Briefs the owner with everything needed in one view.",
        "12C",
        ("conversation.handover",),
        ("conversation_handover",),
    ),
    AgentSpec(
        "client_success",
        "Client Success Agent",
        "Summarizes each client's history with citations and suggests improvements.",
        "18G",
        ("client_success.summary",),
        ("client_success_summary",),
    ),
)
BY_KEY = {a.key: a for a in AGENTS}


def spec(key: str) -> AgentSpec:
    found = BY_KEY.get(key)
    if found is None:
        raise AppError("agent_not_found", "Agent not found.", 404)
    return found


async def configurations(
    session: AsyncSession, workspace_id: uuid.UUID, *, seed: bool = False
) -> dict[str, AgentConfiguration]:
    """The workspace's rows by agent key; ``seed`` adds the defaults for built agents first."""
    rows = {
        r.agent: r for r in await session.scalars(scoped_select(AgentConfiguration, workspace_id))
    }
    if seed:
        missing = [a for a in AGENTS if a.built and a.key not in rows]
        for agent in missing:
            row = AgentConfiguration(workspace_id=workspace_id, agent=agent.key)
            session.add(row)
            rows[agent.key] = row
        if missing:
            await session.flush()
    return rows


def override_of(agent: AgentSpec, row: AgentConfiguration | None) -> AgentOverride:
    if row is None:
        return AgentOverride(key=agent.key, name=agent.name)
    return AgentOverride(
        key=agent.key,
        name=agent.name,
        enabled=row.enabled,
        tier=row.model_tier,
        temperature=row.temperature,
        prompt_versions={k: int(v) for k, v in (row.prompt_versions or {}).items()},
    )


async def load(session: AsyncSession, workspace_id: uuid.UUID) -> Overrides:
    rows = await configurations(session, workspace_id)
    by_key, by_execution, prompts = {}, {}, {}
    for agent in AGENTS:
        found = override_of(agent, rows.get(agent.key))
        by_key[agent.key] = found
        for name in agent.executions:
            by_execution[name] = found
        prompts.update(found.prompt_versions)
    return Overrides(by_execution=by_execution, by_key=by_key, prompts=prompts)


@contextmanager
def applied(overrides: Overrides) -> Iterator[Overrides]:
    """Apply loaded overrides until the block ends (the job runner loads them before it commits
    the job as running, so the handler starts outside a transaction as before)."""
    token = current.set(overrides)
    try:
        yield overrides
    finally:
        current.reset(token)


@asynccontextmanager
async def active(session: AsyncSession, workspace_id: uuid.UUID) -> AsyncIterator[Overrides]:
    """Apply the workspace's agent configuration until the block ends."""
    with applied(await load(session, workspace_id)) as overrides:
        yield overrides


def require_enabled(key: str) -> None:
    """Raise ``AgentDisabled`` when the agent is off in the configuration in force."""
    found = for_key(key)
    if found is not None and not found.enabled:
        raise AgentDisabled(found.name)


def validate_update(agent: AgentSpec, body: dict[str, Any]) -> None:
    if not agent.built:
        raise AppError("agent_unavailable", f"The {agent.name} is not built yet.", 409)
    tier = body.get("model_tier")
    if tier is not None and (not agent.uses_llm or tier not in TIERS):
        raise AppError("invalid_tier", "The model tier must be fast or smart.", 422)
    autonomy = body.get("autonomy")
    if autonomy is not None and autonomy not in AUTONOMY_LEVELS:
        raise AppError(
            "invalid_autonomy", "Only draft_only is available: every message waits for you.", 422
        )
    registry = default_registry()
    for name, version in (body.get("prompt_versions") or {}).items():
        if name not in agent.prompts:
            raise AppError("invalid_prompt", f"{name} is not a prompt of this agent.", 422)
        if int(version) not in registry.versions(name):
            raise AppError("invalid_prompt", f"{name} has no version {version}.", 422)


async def update(
    session: AsyncSession, workspace_id: uuid.UUID, key: str, body: dict[str, Any]
) -> AgentConfiguration:
    agent = spec(key)
    validate_update(agent, body)
    rows = await configurations(session, workspace_id, seed=True)
    row = rows[key]
    for field in ("enabled", "model_tier", "temperature", "autonomy"):
        if field in body:
            setattr(row, field, body[field])
    if "prompt_versions" in body:
        row.prompt_versions = {k: int(v) for k, v in (body["prompt_versions"] or {}).items()}
    await session.flush()
    return row
