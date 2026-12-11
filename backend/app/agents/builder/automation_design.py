"""Automation workflow designer (6H): current versus proposed steps per workflow under a blueprint.

Input: the blueprint, the accepted opportunities and the workflows they touch, with step keys.
Output: one automation per (opportunity, workflow): its trigger, who approves, and the proposed
steps, each mapping to the current steps it replaces or marked new, automated or done by a person,
and whether it is a human checkpoint. Prompt ``automation_design`` v1.

Post-checks:

* Unknown opportunity or workflow numbers drop the automation.
* ``maps_to`` keeps only real current step keys; a proposed step left with none is marked ``new``.
  So every proposed step maps to a current step or is marked new.
* Every automation has a human checkpoint. If the model gave none, a step "<approver> reviews and
  approves before anything is sent" is inserted before the first automated step that is not
  internal-only, or at the end.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from app.agents.builder.blueprint import AcceptedOpportunity
from app.agents.builder.common import BuilderContext
from app.agents.builder.inefficiency import WorkflowInput
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured
from app.schemas.builder import Blueprint

AGENT = "builder.automation_design"
PROMPT = ("automation_design", 1)


class ProposedStepOut(BaseModel):
    description: str = Field(min_length=1, max_length=300)
    actor: str = Field(min_length=1, max_length=80, description="a role, or 'System'")
    automated: bool = False
    maps_to: list[str] = Field(default_factory=list, description="current step keys it replaces")
    new: bool = False
    human_checkpoint: bool = False


class AutomationOut(BaseModel):
    opportunity: int
    workflow: int
    name: str = Field(min_length=1, max_length=200)
    trigger: str = Field(min_length=1, max_length=400)
    approver: str = Field(min_length=1, max_length=120, description="the role that approves")
    proposed_steps: list[ProposedStepOut] = Field(min_length=1, max_length=15)


class AutomationDesignOutput(BaseModel):
    automations: list[AutomationOut] = Field(min_length=1, max_length=12)


@dataclass
class DesignedAutomation:
    opportunity: AcceptedOpportunity
    workflow: WorkflowInput
    name: str
    trigger: str
    approver: str
    current_steps: list[dict[str, Any]]
    proposed_steps: list[dict[str, Any]]
    adjustments: list[str] = field(default_factory=list)


@dataclass
class AutomationDesign:
    automations: list[DesignedAutomation] = field(default_factory=list)
    adjustments: list[str] = field(default_factory=list)
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def render(
    ctx: BuilderContext,
    blueprint: Blueprint,
    opportunities: Sequence[AcceptedOpportunity],
    workflows: Sequence[WorkflowInput],
) -> RenderedPrompt:
    return get_prompt(*PROMPT).render(
        organization=ctx.prompt_vars()["organization"],
        blueprint={
            "title": blueprint.title,
            "modules": [m.name for m in blueprint.modules],
            "triggers": [t.model_dump() for t in blueprint.automation_triggers],
        },
        opportunities=[
            {"n": n, "title": o.title, "automation": o.automation}
            for n, o in enumerate(opportunities, start=1)
        ],
        workflows=[
            {
                "n": n,
                "name": w.name,
                "department": w.department,
                "status": w.status,
                "steps": list(w.steps),
            }
            for n, w in enumerate(workflows, start=1)
        ],
    )


def _checkpoint(steps: list[dict[str, Any]], approver: str) -> list[dict[str, Any]]:
    position = next((i for i, s in enumerate(steps) if s["automated"]), len(steps))
    position = min(position + 1, len(steps))
    check = {
        "description": f"{approver} reviews and approves before anything is sent",
        "actor": approver,
        "automated": False,
        "maps_to": [],
        "new": True,
        "human_checkpoint": True,
    }
    return [*steps[:position], check, *steps[position:]]


def post_check(
    output: AutomationDesignOutput,
    opportunities: Sequence[AcceptedOpportunity],
    workflows: Sequence[WorkflowInput],
) -> AutomationDesign:
    result = AutomationDesign()
    for item in output.automations:
        if not 1 <= item.opportunity <= len(opportunities) or not 1 <= item.workflow <= len(
            workflows
        ):
            result.adjustments.append(f"automation with unknown references dropped: {item.name}")
            continue
        workflow = workflows[item.workflow - 1]
        keys = workflow.step_keys()
        notes: list[str] = []
        steps: list[dict[str, Any]] = []
        for step in item.proposed_steps:
            maps_to = [k for k in dict.fromkeys(step.maps_to) if k in keys]
            if len(maps_to) != len(set(step.maps_to)):
                notes.append(f"unknown step keys removed: {step.description[:50]}")
            new = step.new or not maps_to
            if new and not step.new:
                notes.append(f"step without a current step marked new: {step.description[:50]}")
            steps.append(
                {
                    "description": step.description.strip(),
                    "actor": step.actor.strip(),
                    "automated": step.automated,
                    "maps_to": maps_to,
                    "new": new,
                    "human_checkpoint": step.human_checkpoint,
                }
            )
        if not any(s["human_checkpoint"] for s in steps):
            steps = _checkpoint(steps, item.approver.strip())
            notes.append("human checkpoint added")
        for n, row in enumerate(steps, start=1):
            row["key"] = f"p{n}"
        result.automations.append(
            DesignedAutomation(
                opportunity=opportunities[item.opportunity - 1],
                workflow=workflow,
                name=item.name.strip(),
                trigger=item.trigger.strip(),
                approver=item.approver.strip(),
                current_steps=[dict(s) for s in workflow.steps],
                proposed_steps=steps,
                adjustments=notes,
            )
        )
    return result


async def design_automations(
    llm: LLMClient,
    ctx: BuilderContext,
    blueprint: Blueprint,
    opportunities: Sequence[AcceptedOpportunity],
    workflows: Sequence[WorkflowInput],
    *,
    tier: Tier = "smart",
) -> AutomationDesign:
    if not workflows:
        return AutomationDesign(adjustments=["no workflows linked to the accepted opportunities"])
    structured = await run_structured(
        llm,
        AutomationDesignOutput,
        render(ctx, blueprint, opportunities, workflows).messages(),
        tier=tier,
        max_tokens=5000,
    )
    result = post_check(structured.value, opportunities, workflows)
    result.attempts = structured.attempts
    result.usage = structured.usage
    return result
