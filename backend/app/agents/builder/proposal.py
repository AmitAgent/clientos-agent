"""Proposal Generator (6K): a client-friendly proposal and a one-page summary.

The model writes only the narrative (summary, how the proposal helps, requirements, next steps);
everything factual is filled in from stored data, so it cannot drift:

* **current workflow**: each workflow with its steps, labelled "confirmed with you" only when the
  owner confirmed it, otherwise "to be confirmed";
* **proposed workflow**: each automation's trigger, approver and steps, with who does each step and
  the human checkpoints;
* **benefits**: the estimate's hours-per-month range (6I), always as a range with "estimated";
* **assumptions**: every estimator input with its range and basis, plus the unconfirmed workflows.

Never included: prices or the owner-only price band. Sections, in order: summary, current_workflow,
proposed_workflow, benefits, requirements, assumptions, next_steps. ``language`` "en" or "hi" sets
the section titles, fixed phrases and the language the model writes in. Prompt ``proposal`` v1.

The proposal is linted by the service (6J) after it is written; see ``services.builder``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.builder.common import BuilderContext
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "builder.proposal"
PROMPT = ("proposal", 1)
Language = Literal["en", "hi"]
SECTION_KEYS = (
    "summary",
    "current_workflow",
    "proposed_workflow",
    "benefits",
    "requirements",
    "assumptions",
    "next_steps",
)
ONE_PAGE_KEYS = ("headline", "summary", "highlights", "next_step")
# Sections about the planned system rather than the client's current work (guardrails, 6J).
FUTURE_SECTIONS = ("proposed_workflow",)

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "summary": "Summary",
        "current_workflow": "How we understand your work today",
        "proposed_workflow": "Proposed workflow",
        "benefits": "Expected benefits",
        "requirements": "What we need from you",
        "assumptions": "Assumptions",
        "next_steps": "Next steps",
        "headline": "Proposal",
        "highlights": "Highlights",
        "next_step": "Next step",
        "confirmed": "confirmed with you",
        "to_confirm": "to be confirmed",
        "unconfirmed_note": 'Workflows marked "to be confirmed" are our understanding from public '
        "information and have not been confirmed with you yet.",
        "trigger": "Starts when",
        "approver": "Approved by",
        "automated": "automated",
        "person": "by a person",
        "checkpoint": "human checkpoint",
        "hours": "Estimated time freed: {low} to {high} hours per month (most likely around "
        "{base}), based on the assumptions below. Actual results depend on how the system is used.",
        "assumption_line": "{name}: {low} to {high} {unit} (we assumed {base}; {basis})",
        "basis_confirmed": "confirmed by you",
        "basis_sourced": "from your published information",
        "basis_assumption": "an assumption to check with you",
        "modules": "Modules: {names}",
        "first_phase": "First release: {phase}",
    },
    "hi": {
        "summary": "सारांश",
        "current_workflow": "आपका वर्तमान कामकाज, जैसा हमने समझा",
        "proposed_workflow": "प्रस्तावित कार्यप्रवाह",
        "benefits": "अपेक्षित लाभ",
        "requirements": "आपसे क्या चाहिए",
        "assumptions": "मान्यताएँ",
        "next_steps": "अगले कदम",
        "headline": "प्रस्ताव",
        "highlights": "मुख्य बातें",
        "next_step": "अगला कदम",
        "confirmed": "आपके साथ पुष्टि की गई",
        "to_confirm": "to be confirmed (पुष्टि होनी बाकी)",
        "unconfirmed_note": '"to be confirmed" चिह्नित कार्यप्रवाह सार्वजनिक जानकारी से हमारी समझ हैं, '
        "आपके साथ इनकी पुष्टि अभी नहीं हुई है।",
        "trigger": "शुरू होता है जब",
        "approver": "स्वीकृति देने वाले",
        "automated": "स्वचालित",
        "person": "व्यक्ति द्वारा",
        "checkpoint": "मानवीय जाँच",
        "hours": "अनुमानित बचा समय: हर महीने {low} से {high} घंटे (सबसे संभावित लगभग {base}), नीचे दी गई "
        "मान्यताओं के आधार पर estimated। वास्तविक परिणाम उपयोग पर निर्भर करते हैं।",
        "assumption_line": "{name}: {low} से {high} {unit} (हमने {base} माना; {basis})",
        "basis_confirmed": "आपके द्वारा पुष्टि",
        "basis_sourced": "आपकी प्रकाशित जानकारी से",
        "basis_assumption": "आपके साथ जाँचने योग्य मान्यता (assumption)",
        "modules": "मॉड्यूल: {names}",
        "first_phase": "पहला चरण: {phase}",
    },
}


class OnePageOut(BaseModel):
    headline: str = Field(min_length=1, max_length=160)
    summary: str = Field(min_length=1, max_length=700)
    next_step: str = Field(min_length=1, max_length=300)


class ProposalOutput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=1500)
    current_workflow_intro: str = Field(min_length=1, max_length=600)
    proposed_workflow_intro: str = Field(min_length=1, max_length=900)
    benefits: str = Field(min_length=1, max_length=1200, description="qualitative, no numbers")
    requirements: list[str] = Field(min_length=1, max_length=10)
    next_steps: list[str] = Field(min_length=1, max_length=6)
    one_page: OnePageOut


@dataclass(frozen=True)
class ProposalWorkflow:
    name: str
    department: str
    status: str
    steps: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class ProposalAutomation:
    name: str
    workflow: str
    trigger: str
    approver: str
    proposed_steps: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class ProposalInputs:
    blueprint_title: str
    blueprint_summary: str
    modules: tuple[str, ...]
    phases: tuple[str, ...]
    out_of_scope: tuple[str, ...]
    workflows: tuple[ProposalWorkflow, ...]
    automations: tuple[ProposalAutomation, ...]
    hours_saved: dict[str, Any]
    assumptions: tuple[dict[str, Any], ...]
    opportunities: tuple[str, ...] = ()


@dataclass
class ProposalDraft:
    title: str
    sections: list[dict[str, str]]
    one_page: list[dict[str, str]]
    unconfirmed: list[str]
    language: str
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def render(ctx: BuilderContext, inputs: ProposalInputs, language: Language) -> RenderedPrompt:
    return get_prompt(*PROMPT).render(
        organization=ctx.prompt_vars()["organization"],
        language="Hindi (Devanagari script)" if language == "hi" else "English",
        blueprint={
            "title": inputs.blueprint_title,
            "summary": inputs.blueprint_summary,
            "modules": list(inputs.modules),
            "phases": list(inputs.phases),
            "out_of_scope": list(inputs.out_of_scope),
        },
        opportunities=list(inputs.opportunities),
        workflows=[
            {"name": w.name, "status": w.status, "department": w.department}
            for w in inputs.workflows
        ],
        automations=[
            {"name": a.name, "trigger": a.trigger, "approver": a.approver}
            for a in inputs.automations
        ],
    )


def _fmt(value: Any) -> str:
    number = float(value)
    return f"{number:.0f}" if number >= 10 or number.is_integer() else f"{number:.1f}"


def current_section(intro: str, inputs: ProposalInputs, t: dict[str, str]) -> str:
    lines = [intro.strip(), ""]
    for w in inputs.workflows:
        label = t["confirmed"] if w.status == "confirmed" else t["to_confirm"]
        lines.append(f"{w.name} ({w.department}; {label})")
        lines.extend(f"- {s.get('description', '')}" for s in w.steps)
        lines.append("")
    if any(w.status != "confirmed" for w in inputs.workflows):
        lines.append(t["unconfirmed_note"])
    return "\n".join(lines).strip()


def proposed_section(intro: str, inputs: ProposalInputs, t: dict[str, str]) -> str:
    lines = [intro.strip(), ""]
    for a in inputs.automations:
        lines.append(f"{a.name}")
        lines.append(f"{t['trigger']}: {a.trigger}. {t['approver']}: {a.approver}.")
        for n, step in enumerate(a.proposed_steps, start=1):
            who = t["automated"] if step.get("automated") else t["person"]
            check = f", {t['checkpoint']}" if step.get("human_checkpoint") else ""
            lines.append(f"{n}. {step.get('description', '')} ({who}{check})")
        lines.append("")
    return "\n".join(lines).strip()


def assumption_lines(inputs: ProposalInputs, t: dict[str, str]) -> list[str]:
    lines = []
    seen: set[str] = set()
    for item in inputs.assumptions:
        basis = t.get(f"basis_{item.get('basis', 'assumption')}", t["basis_assumption"])
        name = f"{item.get('applies_to', '')}: {item.get('name', '')}".strip(": ")
        line = t["assumption_line"].format(
            name=name,
            low=_fmt(item.get("low", 0)),
            high=_fmt(item.get("high", 0)),
            base=_fmt(item.get("base", 0)),
            unit=item.get("unit", ""),
            basis=basis,
        )
        if line not in seen:
            seen.add(line)
            lines.append(f"- {line}")
    return lines


def first_sentence(text: str) -> str:
    """The first sentence, ending in its own full stop (``.`` or the Devanagari ``।``)."""
    head = re.split(r"(?<=[.।])\s+", text.strip(), maxsplit=1)[0]
    return head if head.endswith((".", "।")) else head + "."


def compose(
    output: ProposalOutput, inputs: ProposalInputs, language: Language = "en"
) -> ProposalDraft:
    t = TEXT[language]
    hours = inputs.hours_saved
    hours_line = t["hours"].format(
        low=_fmt(hours.get("low", 0)),
        high=_fmt(hours.get("high", 0)),
        base=_fmt(hours.get("base", 0)),
    )
    assumptions = assumption_lines(inputs, t)
    unconfirmed = [w.name for w in inputs.workflows if w.status != "confirmed"]
    if unconfirmed:
        assumptions.append(f"- {t['unconfirmed_note']}")
    bodies = {
        "summary": output.summary.strip(),
        "current_workflow": current_section(output.current_workflow_intro, inputs, t),
        "proposed_workflow": proposed_section(output.proposed_workflow_intro, inputs, t),
        "benefits": f"{output.benefits.strip()}\n\n{hours_line}",
        "requirements": "\n".join(f"- {r.strip()}" for r in output.requirements),
        "assumptions": "\n".join(assumptions),
        "next_steps": "\n".join(f"{n}. {s.strip()}" for n, s in enumerate(output.next_steps, 1)),
    }
    sections = [{"key": k, "title": t[k], "body": bodies[k]} for k in SECTION_KEYS]
    highlights = [
        t["modules"].format(names=", ".join(inputs.modules)),
        first_sentence(hours_line),
    ]
    if inputs.phases:
        highlights.append(t["first_phase"].format(phase=inputs.phases[0]))
    one_page = [
        {"key": "headline", "title": t["headline"], "body": output.one_page.headline.strip()},
        {"key": "summary", "title": t["summary"], "body": output.one_page.summary.strip()},
        {
            "key": "highlights",
            "title": t["highlights"],
            "body": "\n".join(f"- {h}" for h in highlights),
        },
        {"key": "next_step", "title": t["next_step"], "body": output.one_page.next_step.strip()},
    ]
    return ProposalDraft(
        title=output.title.strip(),
        sections=sections,
        one_page=one_page,
        unconfirmed=unconfirmed,
        language=language,
    )


async def write_proposal(
    llm: LLMClient,
    ctx: BuilderContext,
    inputs: ProposalInputs,
    *,
    language: Language = "en",
    tier: Tier = "smart",
) -> ProposalDraft:
    structured = await run_structured(
        llm, ProposalOutput, render(ctx, inputs, language).messages(), tier=tier, max_tokens=4000
    )
    draft = compose(structured.value, inputs, language)
    draft.attempts = structured.attempts
    draft.usage = structured.usage
    return draft


def section_map(sections: Sequence[dict[str, str]]) -> dict[str, str]:
    return {s["key"]: s["body"] for s in sections}
