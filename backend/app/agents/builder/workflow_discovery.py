"""Workflow Discovery Agent (6B): map an organization's departments and workflows.

Input: the ``BuilderContext`` (profile, usable research claims, industry pack). Output: departments
and workflows, each with steps (who does what, with which tool, by hand or not), citing claims.
Prompt ``workflow_discovery`` v1.

Post-checks:

* The agent never confirms anything: every workflow is ``hypothesized``. ``basis`` is ``sourced``
  only when a cited claim is sourced or confirmed; otherwise ``hypothesis``.
* Citations that name no claim are dropped; a ``pack_workflow`` id that is not in the pack is
  cleared.
* A workflow's department is added to the department list if missing; workflows with the same name
  are kept once; steps get stable keys ``s1``, ``s2``... and the workflow's actors and tools are
  collected from its steps.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.agents.builder.common import (
    BuilderContext,
    ContextClaim,
    basis_of,
    cited,
    norm,
)
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "builder.workflow_discovery"
PROMPT = ("workflow_discovery", 1)
MAX_WORKFLOWS = 12


class StepOut(BaseModel):
    description: str = Field(min_length=1, max_length=300)
    actor: str = Field(min_length=1, max_length=80)
    tool: str = Field(default="", max_length=80, description="paper, phone, WhatsApp, Excel...")
    manual: bool = True


class DepartmentOut(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)


class WorkflowOut(BaseModel):
    department: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=600)
    pack_workflow: str | None = Field(default=None, description="id of the pack workflow it fits")
    steps: list[StepOut] = Field(min_length=1, max_length=12)
    evidence: list[int] = Field(default_factory=list, description="claim numbers")


class DiscoveryOutput(BaseModel):
    departments: list[DepartmentOut] = Field(min_length=1, max_length=12)
    workflows: list[WorkflowOut] = Field(min_length=1, max_length=16)


@dataclass
class DiscoveredWorkflow:
    department: str
    name: str
    description: str
    steps: list[dict[str, object]]
    actors: list[str]
    tools: list[str]
    evidence: list[ContextClaim]
    basis: str
    pack_workflow: str | None
    status: str = "hypothesized"  # the agent never confirms


@dataclass
class Discovery:
    departments: list[dict[str, str]] = field(default_factory=list)
    workflows: list[DiscoveredWorkflow] = field(default_factory=list)
    adjustments: list[str] = field(default_factory=list)
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def render(ctx: BuilderContext) -> RenderedPrompt:
    return get_prompt(*PROMPT).render(**ctx.prompt_vars())


def post_check(output: DiscoveryOutput, ctx: BuilderContext) -> Discovery:
    claims = ctx.usable_claims()
    pack_ids = {w.id for w in ctx.pack.workflows}
    result = Discovery(
        departments=[
            {"name": d.name.strip(), "description": d.description.strip()}
            for d in output.departments
        ]
    )
    known = {norm(d["name"]) for d in result.departments}
    seen: set[str] = set()
    for item in output.workflows:
        key = norm(item.name)
        if key in seen:
            result.adjustments.append(f"duplicate workflow dropped: {item.name}")
            continue
        if len(result.workflows) >= MAX_WORKFLOWS:
            result.adjustments.append(f"workflow over the limit dropped: {item.name}")
            continue
        seen.add(key)
        evidence = cited(item.evidence, claims)
        if len(evidence) != len(set(item.evidence)):
            result.adjustments.append(f"citations to missing claims dropped: {item.name}")
        pack_workflow = item.pack_workflow if item.pack_workflow in pack_ids else None
        if item.pack_workflow and pack_workflow is None:
            result.adjustments.append(f"unknown pack workflow cleared: {item.pack_workflow}")
        if norm(item.department) not in known:
            result.departments.append({"name": item.department.strip(), "description": ""})
            known.add(norm(item.department))
        steps = [
            {
                "key": f"s{n}",
                "description": s.description.strip(),
                "actor": s.actor.strip(),
                "tool": s.tool.strip(),
                "manual": s.manual,
            }
            for n, s in enumerate(item.steps, start=1)
        ]
        actors = list(dict.fromkeys(s.actor.strip() for s in item.steps))
        tools = list(dict.fromkeys(s.tool.strip() for s in item.steps if s.tool.strip()))
        result.workflows.append(
            DiscoveredWorkflow(
                department=item.department.strip(),
                name=item.name.strip(),
                description=item.description.strip(),
                steps=steps,
                actors=actors,
                tools=tools,
                evidence=evidence,
                basis=basis_of(evidence),
                pack_workflow=pack_workflow,
            )
        )
    return result


async def discover_workflows(
    llm: LLMClient, ctx: BuilderContext, *, tier: Tier = "smart"
) -> Discovery:
    structured = await run_structured(
        llm, DiscoveryOutput, render(ctx).messages(), tier=tier, max_tokens=4000
    )
    result = post_check(structured.value, ctx)
    result.attempts = structured.attempts
    result.usage = structured.usage
    return result
