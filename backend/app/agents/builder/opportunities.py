"""Software Opportunity Generator (6E): organization-specific automation opportunities.

Input: the ranked inefficiencies (6D) and what the company can actually build, retrieved from the
approved ``capabilities`` and ``services`` knowledge through 5C (``Capability``). Output: several
opportunities, each with the problem, the proposed automation, the business value in plain language,
the modules involved, a rough effort level and labelled assumptions. Prompt ``opportunities`` v1.

Post-checks:

* An opportunity must cite at least one capability; one that cites none (outside what the company
  can build) is dropped. With no capability knowledge at all, no model is called and nothing is
  produced: the note asks for capabilities knowledge.
* It must cite at least one inefficiency that exists; otherwise it is dropped.
* Every number in its text is covered by an assumption (``label_numbers``); duplicates by title are
  dropped; at most ``MAX_OPPORTUNITIES``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from app.agents.builder.common import Assumption, BuilderContext, label_numbers, norm
from app.agents.builder.inefficiency import Finding
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "builder.opportunities"
PROMPT = ("opportunities", 1)
MAX_OPPORTUNITIES = 8
Effort = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class Capability:
    """One retrieved knowledge chunk saying what the company can build."""

    chunk_id: str
    document_id: str
    citation: str
    text: str
    score: float


class OpportunityOut(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    problem: str = Field(min_length=1, max_length=800)
    automation: str = Field(min_length=1, max_length=1000)
    business_value: str = Field(min_length=1, max_length=800)
    inefficiencies: list[int] = Field(min_length=1, description="finding numbers")
    capabilities: list[int] = Field(default_factory=list, description="capability numbers")
    modules: list[str] = Field(default_factory=list, max_length=8)
    effort: Effort = "medium"
    assumptions: list[Assumption] = Field(default_factory=list, max_length=6)


class OpportunitiesOutput(BaseModel):
    opportunities: list[OpportunityOut] = Field(default_factory=list, max_length=12)


@dataclass
class Opportunity:
    title: str
    problem: str
    automation: str
    business_value: str
    findings: list[Finding]
    capabilities: list[Capability]
    modules: list[str]
    effort: str
    assumptions: list[Assumption]


@dataclass
class Opportunities:
    opportunities: list[Opportunity] = field(default_factory=list)
    note: str | None = None
    adjustments: list[str] = field(default_factory=list)
    called_model: bool = False
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def render(
    ctx: BuilderContext, findings: Sequence[Finding], capabilities: Sequence[Capability]
) -> RenderedPrompt:
    return get_prompt(*PROMPT).render(
        organization=ctx.prompt_vars()["organization"],
        findings=[
            {
                "n": n,
                "category": f.category,
                "title": f.title,
                "description": f.description,
                "workflow": f.workflow.name,
                "workflow_status": f.workflow.status,
                "basis": f.basis,
            }
            for n, f in enumerate(findings, start=1)
        ],
        capabilities=[
            {"n": n, "citation": c.citation, "text": c.text}
            for n, c in enumerate(capabilities, start=1)
        ],
    )


def _pick(numbers: Sequence[int], items: Sequence) -> list:
    return [items[n - 1] for n in dict.fromkeys(numbers) if 1 <= n <= len(items)]


def post_check(
    output: OpportunitiesOutput,
    findings: Sequence[Finding],
    capabilities: Sequence[Capability],
) -> Opportunities:
    result = Opportunities(called_model=True)
    seen: set[str] = set()
    for item in output.opportunities:
        caps = _pick(item.capabilities, capabilities)
        if not caps:
            result.adjustments.append(f"outside the company's capabilities, dropped: {item.title}")
            continue
        linked = _pick(item.inefficiencies, findings)
        if not linked:
            result.adjustments.append(f"no valid inefficiency, dropped: {item.title}")
            continue
        key = norm(item.title)
        if key in seen or len(result.opportunities) >= MAX_OPPORTUNITIES:
            result.adjustments.append(f"duplicate or over the limit, dropped: {item.title}")
            continue
        seen.add(key)
        assumptions = list(item.assumptions)
        sources = [c.text for c in caps] + [e.text for f in linked for e in f.evidence]
        sources += [f"{a.low} {a.base} {a.high}" for f in linked for a in f.assumptions]
        labelled = label_numbers(
            [item.title, item.problem, item.automation, item.business_value], assumptions, sources
        )
        if labelled:
            result.adjustments.append(f"unlabelled figures {labelled} labelled: {item.title}")
        result.opportunities.append(
            Opportunity(
                title=item.title.strip(),
                problem=item.problem.strip(),
                automation=item.automation.strip(),
                business_value=item.business_value.strip(),
                findings=linked,
                capabilities=caps,
                modules=[m.strip() for m in item.modules if m.strip()],
                effort=item.effort,
                assumptions=assumptions,
            )
        )
    return result


async def generate_opportunities(
    llm: LLMClient,
    ctx: BuilderContext,
    findings: Sequence[Finding],
    capabilities: Sequence[Capability],
    *,
    tier: Tier = "smart",
) -> Opportunities:
    if not findings:
        return Opportunities(
            note="No inefficiencies to build on. Run the inefficiency stage first."
        )
    if not capabilities:
        return Opportunities(
            note="No approved capabilities knowledge describes what the company can build. Fill in "
            "knowledge/company/institute_os_capabilities.md and services.md, import and approve "
            "them."
        )
    structured = await run_structured(
        llm,
        OpportunitiesOutput,
        render(ctx, findings, capabilities).messages(),
        tier=tier,
        max_tokens=4000,
    )
    result = post_check(structured.value, findings, capabilities)
    result.attempts = structured.attempts
    result.usage = structured.usage
    if not result.opportunities:
        result.note = "No opportunity both fits an inefficiency and the company's capabilities."
    return result
