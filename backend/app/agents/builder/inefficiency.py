"""Inefficiency Detection Agent (6D): find repetitive, manual or bottleneck steps in workflows.

Input: the organization's current workflows that are not rejected (confirmed and hypothesized), with
their steps, plus the research claims. Output: findings, each in one category (manual repetition,
bottleneck, communication gap, duplicate data entry), pointing at the workflow and the steps it is
about, citing claims, with frequency and effort as labelled assumptions. Prompt ``inefficiency`` v1.

Post-checks: findings on an unknown workflow are dropped; unknown step keys are dropped (a finding
with none left is dropped); ``basis`` is ``sourced`` only with a cited sourced claim; every number
in
the title or description is covered by an assumption (``label_numbers``).

Ranking is deterministic (``rank_findings``): confirmed workflows first, then sourced findings, then
by category weight; so findings for confirmed workflows always rank above those from hypothesized
ones.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.builder.common import (
    Assumption,
    BuilderContext,
    ContextClaim,
    basis_of,
    cited,
    label_numbers,
)
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "builder.inefficiency"
PROMPT = ("inefficiency", 1)
Category = Literal["manual_repetition", "bottleneck", "communication_gap", "duplicate_data_entry"]
CATEGORY_WEIGHT: dict[str, float] = {
    "bottleneck": 0.9,
    "manual_repetition": 0.8,
    "duplicate_data_entry": 0.7,
    "communication_gap": 0.6,
}


@dataclass(frozen=True)
class WorkflowInput:
    """A workflow as the later stages see it. ``ref`` is the stored row's id (as text)."""

    ref: str
    lineage: str
    department: str
    name: str
    status: str  # confirmed or hypothesized
    basis: str
    steps: tuple[dict[str, Any], ...]
    description: str = ""

    def step_keys(self) -> set[str]:
        return {str(s["key"]) for s in self.steps}


class FindingOut(BaseModel):
    workflow: int = Field(description="workflow number")
    steps: list[str] = Field(min_length=1, description="step keys such as s2")
    category: Category
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=800)
    evidence: list[int] = Field(default_factory=list, description="claim numbers")
    assumptions: list[Assumption] = Field(default_factory=list, max_length=6)


class InefficiencyOutput(BaseModel):
    findings: list[FindingOut] = Field(default_factory=list, max_length=20)


@dataclass
class Finding:
    workflow: WorkflowInput
    step_keys: list[str]
    category: str
    title: str
    description: str
    evidence: list[ContextClaim]
    basis: str
    assumptions: list[Assumption]
    rank_score: float = 0.0
    rank: int = 0


@dataclass
class Inefficiencies:
    findings: list[Finding] = field(default_factory=list)
    adjustments: list[str] = field(default_factory=list)
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def render(ctx: BuilderContext, workflows: Sequence[WorkflowInput]) -> RenderedPrompt:
    return get_prompt(*PROMPT).render(
        **ctx.prompt_vars(),
        workflows=[
            {
                "n": n,
                "department": w.department,
                "name": w.name,
                "status": w.status,
                "basis": w.basis,
                "steps": list(w.steps),
            }
            for n, w in enumerate(workflows, start=1)
        ],
    )


def rank_score(finding: Finding) -> float:
    score = CATEGORY_WEIGHT.get(finding.category, 0.5)
    if finding.basis == "sourced":
        score += 1.0
    if finding.workflow.status == "confirmed":
        score += 10.0  # confirmed workflows always come first
    return round(score, 4)


def rank_findings(findings: list[Finding]) -> list[Finding]:
    for finding in findings:
        finding.rank_score = rank_score(finding)
    ordered = sorted(findings, key=lambda f: (-f.rank_score, f.workflow.name, f.title))
    for n, finding in enumerate(ordered, start=1):
        finding.rank = n
    return ordered


def post_check(
    output: InefficiencyOutput, ctx: BuilderContext, workflows: Sequence[WorkflowInput]
) -> Inefficiencies:
    claims = ctx.usable_claims()
    result = Inefficiencies()
    for item in output.findings:
        if not 1 <= item.workflow <= len(workflows):
            result.adjustments.append(f"finding on unknown workflow {item.workflow} dropped")
            continue
        workflow = workflows[item.workflow - 1]
        if workflow.status == "rejected":
            result.adjustments.append(f"finding on rejected workflow dropped: {item.title}")
            continue
        keys = [k for k in dict.fromkeys(item.steps) if k in workflow.step_keys()]
        if not keys:
            result.adjustments.append(f"finding without valid steps dropped: {item.title}")
            continue
        evidence = cited(item.evidence, claims)
        assumptions = list(item.assumptions)
        labelled = label_numbers(
            [item.title, item.description], assumptions, [c.text for c in evidence]
        )
        if labelled:
            result.adjustments.append(f"unlabelled figures {labelled} labelled: {item.title}")
        result.findings.append(
            Finding(
                workflow=workflow,
                step_keys=keys,
                category=item.category,
                title=item.title.strip(),
                description=item.description.strip(),
                evidence=evidence,
                basis=basis_of(evidence),
                assumptions=assumptions,
            )
        )
    result.findings = rank_findings(result.findings)
    return result


async def detect_inefficiencies(
    llm: LLMClient,
    ctx: BuilderContext,
    workflows: Sequence[WorkflowInput],
    *,
    tier: Tier = "smart",
) -> Inefficiencies:
    usable = [w for w in workflows if w.status != "rejected"]
    if not usable:
        return Inefficiencies(adjustments=["no workflows to analyse"])
    structured = await run_structured(
        llm, InefficiencyOutput, render(ctx, usable).messages(), tier=tier, max_tokens=4000
    )
    result = post_check(structured.value, ctx, usable)
    result.attempts = structured.attempts
    result.usage = structured.usage
    return result
