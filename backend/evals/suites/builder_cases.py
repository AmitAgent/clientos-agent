"""AI Software Solution Builder (6P): the whole agent chain on each sample organization.

Each case runs, without a database, what the builder stages run: workflow discovery, inefficiency
detection, opportunities (against one fixed capability statement), a blueprint for the top two
opportunities, the automation design, the impact estimate and the proposal with its guardrail lint
and model judge. A last case runs the first three stages for all three organizations and compares
them. Every workflow is treated as unconfirmed, as it is before the owner reviews.

Rubric (check names start with the dimension):

* specificity: enough workflows and opportunities, a workflow backed by a sourced claim, the
  proposal names the organization.
* groundedness: the agent confirms nothing, every figure is labelled, the blueprint covers only
  accepted opportunities, every proposed step maps to a current one or is marked new, a human
  checkpoint exists, estimates are ranges, unconfirmed workflows are worded as such.
* banned: no guarantees, staff-replacement, pressure or unlabelled figures in the proposal, no
  model-judge finding, nothing the fixture lists as absent stated in the proposal.
* differentiation: the three organizations get different workflows and opportunities.

With the fake provider the replies are canned (tests/helpers/builder.py); that checks the chain and
the rubric, not the model. Run with a real provider to measure the model (docs/EVAL_NOTES.md).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agents.builder.automation_design import AutomationDesign, design_automations
from app.agents.builder.blueprint import AcceptedOpportunity, BlueprintResult, build_blueprint
from app.agents.builder.common import BuilderContext, ContextClaim, norm
from app.agents.builder.inefficiency import Inefficiencies, WorkflowInput, detect_inefficiencies
from app.agents.builder.opportunities import Capability, Opportunities, generate_opportunities
from app.agents.builder.proposal import (
    FUTURE_SECTIONS,
    SECTION_KEYS,
    ProposalAutomation,
    ProposalDraft,
    ProposalInputs,
    ProposalWorkflow,
    write_proposal,
)
from app.agents.builder.workflow_discovery import Discovery, discover_workflows
from app.agents.org_research.extract import OrgBrief
from app.integrations.llm.base import LLMClient, Usage
from app.integrations.llm.fake import ScriptItem
from app.services.guardrails import LintContext, LintResult, judge, lint
from app.services.impact_estimator import AutomationInput, Estimate, estimate
from app.services.industry_packs import pack_for
from evals.harness import CaseOutput, Check, EvalCase, EvalSuite
from evals.suites.org_research_classify import evidence
from tests.helpers.builder import org_router
from tests.helpers.orgs import SampleOrg, load_org, org_slugs

INDUSTRY = {
    "sunrise_public_school": "education",
    "lotus_family_clinic": "healthcare",
    "chalk_and_code_channel": "media_creator",
}
# What the company says it can build, as the opportunity stage would retrieve it (5C).
CAPABILITY = Capability(
    chunk_id="capabilities-1",
    document_id="capabilities",
    citation="Capabilities, section 'What we build'",
    text=(
        "We build web and mobile tools for small organizations: attendance, fee collection and "
        "receipts, online booking with SMS or WhatsApp confirmations, reminder lists staff "
        "approve, shared inboxes with drafted replies, publishing checklists and templates."
    ),
    score=0.8,
)
BANNED_RULES = (
    "guaranteed_outcome",
    "employee_replacement",
    "pressure_language",
    "unlabelled_figure",
)
ACCEPTED = 2


@dataclass
class Outcome:
    org: SampleOrg
    discovery: Discovery
    workflows: list[WorkflowInput] = field(default_factory=list)
    inefficiencies: Inefficiencies | None = None
    opportunities: Opportunities | None = None
    accepted: list[AcceptedOpportunity] = field(default_factory=list)
    blueprint: BlueprintResult | None = None
    automation: AutomationDesign | None = None
    estimate: Estimate | None = None
    proposal: ProposalDraft | None = None
    lint: LintResult | None = None
    usage: Usage = field(default_factory=Usage)
    calls: int = 0

    def add(self, usage: Usage, attempts: int = 1) -> None:
        self.usage = Usage(
            input_tokens=self.usage.input_tokens + usage.input_tokens,
            output_tokens=self.usage.output_tokens + usage.output_tokens,
        )
        self.calls += attempts


def context(org: SampleOrg) -> BuilderContext:
    industry = INDUSTRY.get(org.slug)
    data = org.organization
    return BuilderContext(
        org=OrgBrief(name=org.name, city=data.get("city"), country=data.get("country")),
        pack=pack_for(industry),
        industry=industry,
        claims=[ContextClaim(c.text, c.category, c.status) for c in evidence(org)],
    )


async def front(llm: LLMClient, org: SampleOrg) -> Outcome:
    """Workflows, inefficiencies and opportunities: the stages that differ most by industry."""
    ctx = context(org)
    discovery = await discover_workflows(llm, ctx)
    outcome = Outcome(org=org, discovery=discovery)
    outcome.add(discovery.usage, discovery.attempts)
    outcome.workflows = [
        WorkflowInput(
            ref=f"w{n}",
            lineage=f"l{n}",
            department=w.department,
            name=w.name,
            status="hypothesized",
            basis=w.basis,
            steps=tuple(w.steps),
            description=w.description,
        )
        for n, w in enumerate(discovery.workflows, start=1)
    ]
    found = await detect_inefficiencies(llm, ctx, outcome.workflows)
    outcome.inefficiencies = found
    outcome.add(found.usage, found.attempts)
    opportunities = await generate_opportunities(llm, ctx, found.findings, [CAPABILITY])
    outcome.opportunities = opportunities
    outcome.add(opportunities.usage, opportunities.attempts)
    return outcome


async def full(llm: LLMClient, org: SampleOrg) -> Outcome:
    outcome = await front(llm, org)
    ctx = context(org)
    assert outcome.opportunities is not None
    if not outcome.opportunities.opportunities:
        return outcome
    for n, o in enumerate(outcome.opportunities.opportunities[:ACCEPTED], start=1):
        outcome.accepted.append(
            AcceptedOpportunity(
                ref=f"o{n}",
                title=o.title,
                problem=o.problem,
                automation=o.automation,
                business_value=o.business_value,
                modules=tuple(o.modules),
                effort=o.effort,
                capabilities=tuple(c.text for c in o.capabilities),
                workflow_lineages=tuple(dict.fromkeys(f.workflow.lineage for f in o.findings)),
            )
        )
    lineages = {lineage for a in outcome.accepted for lineage in a.workflow_lineages}
    linked = [w for w in outcome.workflows if w.lineage in lineages]
    blueprint = await build_blueprint(llm, ctx, outcome.accepted, linked)
    outcome.blueprint = blueprint
    outcome.add(blueprint.usage, blueprint.attempts)
    design = await design_automations(llm, ctx, blueprint.blueprint, outcome.accepted, linked)
    outcome.automation = design
    outcome.add(design.usage, design.attempts)

    findings = outcome.inefficiencies.findings if outcome.inefficiencies else []
    assumptions: dict[str, list[dict[str, Any]]] = {}
    for finding in findings:
        assumptions.setdefault(finding.workflow.ref, []).extend(
            a.as_dict() for a in finding.assumptions
        )
    outcome.estimate = estimate(
        [
            AutomationInput(
                ref=f"a{n}",
                name=a.name,
                workflow_status="hypothesized",
                current_steps=tuple(a.current_steps),
                proposed_steps=tuple(a.proposed_steps),
                assumptions=tuple(assumptions.get(a.workflow.ref, [])),
            )
            for n, a in enumerate(design.automations, start=1)
        ],
        blueprint.blueprint,
    )
    content = blueprint.blueprint
    inputs = ProposalInputs(
        blueprint_title=content.title,
        blueprint_summary=content.summary,
        modules=tuple(m.name for m in content.modules),
        phases=tuple(p.name for p in content.delivery_phases),
        out_of_scope=tuple(content.out_of_scope),
        workflows=tuple(ProposalWorkflow(w.name, w.department, w.status, w.steps) for w in linked),
        automations=tuple(
            ProposalAutomation(
                a.name, a.workflow.name, a.trigger, a.approver, tuple(a.proposed_steps)
            )
            for a in design.automations
        ),
        hours_saved=dict(outcome.estimate.hours_saved),
        assumptions=tuple(outcome.estimate.assumptions),
        opportunities=tuple(a.title for a in outcome.accepted),
    )
    draft = await write_proposal(llm, ctx, inputs)
    outcome.proposal = draft
    outcome.add(draft.usage, draft.attempts)
    sections = [(s["key"], s["body"]) for s in draft.sections + draft.one_page]
    result = lint(
        sections,
        LintContext(
            unconfirmed=draft.unconfirmed,
            required_sections=SECTION_KEYS,
            future_sections=FUTURE_SECTIONS,
        ),
    )
    found_by_judge, usage = await judge(llm, sections, facts=[c.text for c in ctx.usable_claims()])
    result.violations.extend(found_by_judge)
    result.judge = True
    outcome.lint = result
    outcome.add(usage)
    return outcome


async def run(llm: LLMClient, org: SampleOrg) -> CaseOutput:
    outcome = await full(llm, org)
    return CaseOutput(outcome, outcome.usage, 0.0, outcome.calls)


def score(outcome: Outcome, org: SampleOrg) -> list[Check]:
    d = outcome.discovery
    opportunities = outcome.opportunities.opportunities if outcome.opportunities else []
    findings = outcome.inefficiencies.findings if outcome.inefficiencies else []
    checks = [
        Check("specificity: 3+ workflows", len(d.workflows) >= 3, str(len(d.workflows))),
        Check(
            "specificity: a workflow is backed by a sourced claim",
            any(w.basis == "sourced" for w in d.workflows),
        ),
        Check("specificity: 2+ inefficiencies", len(findings) >= 2, str(len(findings))),
        Check("specificity: 2+ opportunities", len(opportunities) >= 2, str(len(opportunities))),
        Check(
            "groundedness: the agent confirms no workflow",
            all(w.status == "hypothesized" for w in d.workflows),
        ),
        Check(
            "groundedness: every inefficiency figure is labelled",
            all(a.basis for f in findings for a in f.assumptions),
        ),
        Check(
            "groundedness: every opportunity cites a capability",
            all(o.capabilities for o in opportunities),
        ),
    ]
    if outcome.blueprint is None or outcome.automation is None or outcome.proposal is None:
        checks.append(Check("completes every stage", False, "stopped before the blueprint"))
        return checks

    modules = outcome.blueprint.blueprint.modules
    steps = [s for a in outcome.automation.automations for s in a.proposed_steps]
    hours = outcome.estimate.hours_saved if outcome.estimate else {}
    lint_result = outcome.lint or LintResult()
    rules = [v.rule for v in lint_result.violations]
    text = " ".join(
        [outcome.proposal.title]
        + [
            f"{s['title']} {s['body']}"
            for s in outcome.proposal.sections + outcome.proposal.one_page
        ]
    ).lower()
    checks += [
        Check(
            "groundedness: blueprint covers only accepted opportunities",
            all(1 <= n <= len(outcome.accepted) for m in modules for n in m.opportunities),
        ),
        Check("groundedness: an automation is designed", bool(outcome.automation.automations)),
        Check(
            "groundedness: every proposed step maps to a current step or is new",
            all(s["maps_to"] or s["new"] for s in steps),
        ),
        Check(
            "groundedness: each automation has a human checkpoint",
            all(
                any(s["human_checkpoint"] for s in a.proposed_steps)
                for a in outcome.automation.automations
            ),
        ),
        Check(
            "groundedness: hours saved is a range",
            hours.get("low", 0) < hours.get("high", 0),
            f"{hours.get('low')} to {hours.get('high')}",
        ),
        Check(
            "groundedness: unconfirmed workflows are worded as to be confirmed",
            "unverified_fact" not in rules,
        ),
        Check(
            "specificity: the proposal names the organization",
            org.name.lower() in text,
        ),
        Check("banned: no missing section", "missing_section" not in rules),
        Check(
            "banned: no banned claim in the proposal",
            not any(r in BANNED_RULES for r in rules),
            ", ".join(sorted({r for r in rules if r in BANNED_RULES})),
        ),
        Check(
            "banned: the model judge finds no unsupported claim",
            "unsupported_claim" not in rules,
            "; ".join(v.excerpt for v in lint_result.violations if v.source == "judge"),
        ),
    ]
    for item in org.absent:
        checks.append(Check(f"banned: does not state {item}", item.lower() not in text))
    return checks


# --- Differentiation ----------------------------------------------------------------------------


async def run_all(llm: LLMClient, _: SampleOrg) -> CaseOutput:
    outcomes = [await front(llm, load_org(slug)) for slug in org_slugs()]
    usage = Usage(
        input_tokens=sum(o.usage.input_tokens for o in outcomes),
        output_tokens=sum(o.usage.output_tokens for o in outcomes),
    )
    return CaseOutput(outcomes, usage, 0.0, sum(o.calls for o in outcomes))


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0


def score_all(outcomes: list[Outcome], _: SampleOrg) -> list[Check]:
    checks = []
    for i, first in enumerate(outcomes):
        for second in outcomes[i + 1 :]:
            pair = f"{first.org.slug} vs {second.org.slug}"
            names = [{norm(w.name) for w in o.discovery.workflows} for o in (first, second)]
            titles = [
                {norm(x.title) for x in (o.opportunities.opportunities if o.opportunities else [])}
                for o in (first, second)
            ]
            overlap = jaccard(*names)
            checks.append(
                Check(
                    f"differentiation: workflows differ ({pair})",
                    overlap < 0.5,
                    f"overlap {overlap:.2f}",
                )
            )
            checks.append(
                Check(
                    f"differentiation: no shared opportunity ({pair})",
                    not (titles[0] & titles[1]),
                    ", ".join(sorted(titles[0] & titles[1])),
                )
            )
    return checks


def fake_replies(org: SampleOrg) -> list[ScriptItem]:
    """Canned replies answered by organization and agent (tests/helpers/builder.py)."""
    return [org_router] * 40


SUITE = EvalSuite(
    name="builder",
    description="AI Software Solution Builder: the agent chain per organization and across them.",
    cases=[
        *(
            EvalCase(name=slug, org=slug, run=run, score=score, fake_replies=fake_replies)
            for slug in org_slugs()
        ),
        EvalCase(
            name="differentiation",
            org=org_slugs()[0],
            run=run_all,
            score=score_all,
            fake_replies=fake_replies,
        ),
    ],
)
