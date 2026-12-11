"""Software Solution Builder (6G): a customized software blueprint for the accepted opportunities.

Input: the accepted opportunities only (numbered), the workflows they touch and the capability
knowledge they cite. Output: a ``schemas.builder.Blueprint`` (modules, key screens, data entities,
user roles, integrations, automation triggers, delivery phases, risks, out of scope), validated
against the schema by the structured output layer (3B): a missing required section is an invalid
answer, repaired up to twice and then an error. Prompt ``blueprint`` v1.

Post-checks keep the blueprint to the accepted opportunities: opportunity numbers that are not
accepted ones are removed (a module left with none is dropped); screens, entities, triggers and
phases that name a module that does not exist are dropped or pruned. If that empties a required
section the blueprint is rejected (``BlueprintInvalid``), never stored half-empty.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.agents.builder.common import BuilderContext, norm
from app.agents.builder.inefficiency import WorkflowInput
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, LLMError, Tier, Usage
from app.integrations.llm.structured import run_structured
from app.schemas.builder import Blueprint

AGENT = "builder.blueprint"
PROMPT = ("blueprint", 1)


class BlueprintInvalid(LLMError):
    """The blueprint lost a required section to the post-checks."""


@dataclass(frozen=True)
class AcceptedOpportunity:
    ref: str
    title: str
    problem: str
    automation: str
    business_value: str
    modules: tuple[str, ...]
    effort: str
    capabilities: tuple[str, ...]  # capability texts
    workflow_lineages: tuple[str, ...] = ()


@dataclass
class BlueprintResult:
    blueprint: Blueprint
    opportunity_refs: list[str]
    adjustments: list[str] = field(default_factory=list)
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def render(
    ctx: BuilderContext,
    opportunities: Sequence[AcceptedOpportunity],
    workflows: Sequence[WorkflowInput],
) -> RenderedPrompt:
    return get_prompt(*PROMPT).render(
        organization=ctx.prompt_vars()["organization"],
        opportunities=[
            {
                "n": n,
                "title": o.title,
                "problem": o.problem,
                "automation": o.automation,
                "modules": list(o.modules),
                "effort": o.effort,
                "capabilities": list(o.capabilities),
            }
            for n, o in enumerate(opportunities, start=1)
        ],
        workflows=[
            {"name": w.name, "department": w.department, "status": w.status, "steps": list(w.steps)}
            for w in workflows
        ],
    )


def post_check(blueprint: Blueprint, accepted: int) -> tuple[Blueprint, list[str]]:
    notes: list[str] = []
    data: dict[str, Any] = blueprint.model_dump()
    modules = []
    for module in data["modules"]:
        kept = [n for n in module["opportunities"] if 1 <= n <= accepted]
        if kept != module["opportunities"]:
            notes.append(f"non-accepted opportunities removed from module {module['name']}")
        if not kept:
            notes.append(f"module covering no accepted opportunity dropped: {module['name']}")
            continue
        modules.append({**module, "opportunities": kept})
    data["modules"] = modules
    names = {norm(m["name"]) for m in modules}

    def keep(section: str) -> None:
        items = [i for i in data[section] if norm(i["module"]) in names]
        if len(items) != len(data[section]):
            notes.append(f"{section} for unknown modules dropped")
        data[section] = items

    for section in ("key_screens", "data_entities", "automation_triggers"):
        keep(section)
    phases = []
    for phase in data["delivery_phases"]:
        kept_modules = [m for m in phase["modules"] if norm(m) in names]
        if kept_modules:
            phases.append({**phase, "modules": kept_modules})
        else:
            notes.append(f"phase without known modules dropped: {phase['name']}")
    data["delivery_phases"] = phases
    try:
        return Blueprint.model_validate(data), notes
    except ValidationError as exc:
        raise BlueprintInvalid(
            "The blueprint lost a required section after its references were checked: "
            + "; ".join(sorted({str(e["loc"][0]) for e in exc.errors()}))
        ) from exc


async def build_blueprint(
    llm: LLMClient,
    ctx: BuilderContext,
    opportunities: Sequence[AcceptedOpportunity],
    workflows: Sequence[WorkflowInput],
    *,
    tier: Tier = "smart",
) -> BlueprintResult:
    if not opportunities:
        raise ValueError("a blueprint needs at least one accepted opportunity")
    structured = await run_structured(
        llm,
        Blueprint,
        render(ctx, opportunities, workflows).messages(),
        tier=tier,
        max_tokens=6000,
    )
    blueprint, notes = post_check(structured.value, len(opportunities))
    used = sorted({n for m in blueprint.modules for n in m.opportunities})
    missing = [o.title for n, o in enumerate(opportunities, start=1) if n not in used]
    if missing:
        notes.append(f"accepted opportunities without a module: {missing}")
    return BlueprintResult(
        blueprint=blueprint,
        opportunity_refs=[o.ref for o in opportunities],
        adjustments=notes,
        attempts=structured.attempts,
        usage=structured.usage,
    )
