"""Industry classification and context summary (4E).

    result = await classify_organization(llm, org_brief, claims, taxonomy)

The model sees the organization's usable claims, numbered, and the taxonomy
(``knowledge/taxonomy.yaml``). It returns an industry and sub-industry, a size range,
digital-maturity signals and a summary in two parts: **Known**, each point citing the claims that
state it, and **Assumed**, each point with the reason it is only an assumption.

Post-checks (deterministic, after the model):

* the industry and sub-industry must exist in the taxonomy, else ``unknown`` / none;
* an industry needs at least one cited claim and ``MIN_INDUSTRY_CONFIDENCE``, else ``unknown``:
  insufficient data gives "unknown", never a guess;
* a Known point whose citations do not name a usable claim moves to Assumed;
* a size range needs ``min <= max`` and a unit; without a citation its basis is ``assumed`` and its
  confidence is capped at ``UNCITED_CONFIDENCE``;
* a digital signal without a valid citation is dropped, and maturity without signals is ``unknown``.

Usable claims are those a user confirmed and those the agent sourced or inferred; unverified,
assumption and rejected claims are never shown to the model as evidence. With fewer than
``RESEARCH_CLASSIFY_MIN_CLAIMS`` usable claims no model is called and everything is ``unknown``.

:func:`classify_step` is the research pipeline step (4D) that runs it and writes the profile.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from app.agents.org_research.extract import OrgBrief, where
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured
from app.models.organization_profile import OrganizationProfile
from app.models.research_claim import ResearchClaim
from app.schemas.claims import Claim
from app.services.agent_tracking import ExecutionRun, track_execution
from app.services.claims import ORGANIZATION, record_claims
from app.services.taxonomy import UNKNOWN, Taxonomy, get_taxonomy

if TYPE_CHECKING:
    from app.services.research import StepContext

AGENT = "org_research.classify"
PROMPT = ("org_research_classify", 1)
USABLE_STATUSES = ("sourced", "inferred", "confirmed")
MIN_INDUSTRY_CONFIDENCE = 0.5
UNCITED_CONFIDENCE = 0.3
MAX_CLAIMS_SHOWN = 120
ASSUMPTION_CATEGORY = "context"
Maturity = Literal["low", "medium", "high", "unknown"]
SIZE_UNITS = (
    "students", "patients", "employees", "subscribers", "customers", "members", "beds",
    "branches", "doctors", "teachers",
)  # fmt: skip


# --- What the model returns -------------------------------------------------------------------


class SizeEstimate(BaseModel):
    min: int = Field(ge=0)
    max: int = Field(ge=0)
    unit: str = Field(min_length=1, max_length=30)
    confidence: float = Field(ge=0, le=1)
    evidence: list[int] = Field(default_factory=list, description="Numbers of the claims used.")


class DigitalSignal(BaseModel):
    signal: str = Field(min_length=1, max_length=300)
    direction: Literal["digital", "manual"]
    evidence: list[int] = Field(min_length=1)


class KnownPoint(BaseModel):
    statement: str = Field(min_length=1, max_length=400)
    evidence: list[int] = Field(min_length=1)


class AssumedPoint(BaseModel):
    statement: str = Field(min_length=1, max_length=400)
    reason: str = Field(min_length=1, max_length=300)


class ClassificationOutput(BaseModel):
    industry: str = Field(description="A taxonomy industry id, or unknown.")
    sub_industry: str | None = None
    industry_confidence: float = Field(ge=0, le=1)
    industry_evidence: list[int] = Field(default_factory=list)
    size: SizeEstimate | None = None
    digital_signals: list[DigitalSignal] = Field(default_factory=list, max_length=20)
    digital_maturity: Maturity = "unknown"
    known: list[KnownPoint] = Field(default_factory=list, max_length=12)
    assumed: list[AssumedPoint] = Field(default_factory=list, max_length=8)


# --- Result -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceClaim:
    """A claim as the classifier sees it; ``id`` is the stored claim's id, when there is one."""

    text: str
    category: str
    status: str
    id: uuid.UUID | None = None

    @classmethod
    def from_row(cls, row: ResearchClaim) -> EvidenceClaim:
        return cls(row.claim_text, row.category, row.status, row.id)


@dataclass
class Classification:
    industry: str = UNKNOWN
    sub_industry: str | None = None
    industry_confidence: float = 0.0
    industry_evidence: list[EvidenceClaim] = field(default_factory=list)
    size_min: int | None = None
    size_max: int | None = None
    size_unit: str | None = None
    size_basis: str | None = None  # sourced or assumed
    size_confidence: float | None = None
    size_evidence: list[EvidenceClaim] = field(default_factory=list)
    digital_maturity: str = "unknown"
    digital_signals: list[tuple[DigitalSignal, list[EvidenceClaim]]] = field(default_factory=list)
    known: list[tuple[str, list[EvidenceClaim]]] = field(default_factory=list)
    assumed: list[tuple[str, str]] = field(default_factory=list)
    note: str | None = None
    called_model: bool = False
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)
    adjustments: list[str] = field(default_factory=list)  # what the post-checks changed


# --- Agent --------------------------------------------------------------------------------------


def usable(claims: Sequence[EvidenceClaim]) -> list[EvidenceClaim]:
    return [c for c in claims if c.status in USABLE_STATUSES][:MAX_CLAIMS_SHOWN]


def render(org: OrgBrief, claims: Sequence[EvidenceClaim], taxonomy: Taxonomy) -> RenderedPrompt:
    return get_prompt(*PROMPT).render(
        organization={"name": org.name, "where": where(org), "website": org.website or ""},
        claims=[
            {"n": n, "category": c.category, "status": c.status, "text": c.text}
            for n, c in enumerate(claims, start=1)
        ],
        industries=taxonomy.prompt_items(),
        size_units=SIZE_UNITS,
    )


def _cited(numbers: Sequence[int], claims: Sequence[EvidenceClaim]) -> list[EvidenceClaim]:
    picked: list[EvidenceClaim] = []
    for n in numbers:
        if 1 <= n <= len(claims) and claims[n - 1] not in picked:
            picked.append(claims[n - 1])
    return picked


def post_check(
    output: ClassificationOutput, claims: Sequence[EvidenceClaim], taxonomy: Taxonomy
) -> Classification:
    result = Classification()
    notes = result.adjustments

    industry = taxonomy.get(output.industry.strip().lower())
    evidence = _cited(output.industry_evidence, claims)
    if industry is None:
        notes.append(f"industry '{output.industry}' is not in the taxonomy")
    elif industry.id != UNKNOWN and not evidence:
        notes.append(f"industry '{industry.id}' cited no claim")
        industry = None
    elif industry.id != UNKNOWN and output.industry_confidence < MIN_INDUSTRY_CONFIDENCE:
        notes.append(f"industry '{industry.id}' below confidence {MIN_INDUSTRY_CONFIDENCE}")
        industry = None
    if industry is not None and industry.id != UNKNOWN:
        result.industry = industry.id
        result.industry_confidence = output.industry_confidence
        result.industry_evidence = evidence
        sub = industry.sub(output.sub_industry)
        if output.sub_industry and sub is None:
            notes.append(f"sub-industry '{output.sub_industry}' is not under '{industry.id}'")
        result.sub_industry = sub.id if sub else None
    else:
        result.industry_confidence = 0.0 if industry is None else output.industry_confidence

    size = output.size
    if size is not None:
        unit = size.unit.strip().lower()
        if size.min > size.max:
            notes.append("size range dropped: min is above max")
        else:
            cited = _cited(size.evidence, claims)
            result.size_min, result.size_max, result.size_unit = size.min, size.max, unit
            result.size_evidence = cited
            result.size_basis = "sourced" if cited else "assumed"
            result.size_confidence = (
                size.confidence if cited else min(size.confidence, UNCITED_CONFIDENCE)
            )

    for signal in output.digital_signals:
        cited = _cited(signal.evidence, claims)
        if cited:
            result.digital_signals.append((signal, cited))
        else:
            notes.append(f"digital signal dropped, no valid citation: {signal.signal[:60]}")
    result.digital_maturity = output.digital_maturity if result.digital_signals else "unknown"

    for point in output.known:
        cited = _cited(point.evidence, claims)
        if cited:
            result.known.append((point.statement.strip(), cited))
        else:
            result.assumed.append((point.statement.strip(), "No research claim states it."))
            notes.append(f"known point moved to assumed: {point.statement[:60]}")
    result.assumed.extend((p.statement.strip(), p.reason.strip()) for p in output.assumed)
    return result


async def classify_organization(
    llm: LLMClient,
    org: OrgBrief,
    claims: Sequence[EvidenceClaim],
    *,
    taxonomy: Taxonomy | None = None,
    min_claims: int = 3,
    tier: Tier = "fast",
) -> Classification:
    taxonomy = taxonomy or get_taxonomy()
    shown = usable(claims)
    if len(shown) < min_claims:
        return Classification(
            note=f"Not enough research to classify: {len(shown)} usable claims, "
            f"{min_claims} needed. Run research again or confirm claims by hand."
        )
    rendered = render(org, shown, taxonomy)
    structured = await run_structured(
        llm, ClassificationOutput, rendered.messages(), tier=tier, max_tokens=3000
    )
    result = post_check(structured.value, shown, taxonomy)
    result.called_model = True
    result.attempts = structured.attempts
    result.usage = structured.usage
    if result.industry == UNKNOWN:
        result.note = "The claims do not show clearly what the organization does."
    return result


# --- Pipeline step ------------------------------------------------------------------------------


def _ids(claims: Sequence[EvidenceClaim]) -> list[str]:
    return [str(c.id) for c in claims if c.id is not None]


def apply_to_profile(
    profile: OrganizationProfile, result: Classification, execution_id: uuid.UUID | None
) -> None:
    profile.industry = result.industry
    profile.sub_industry = result.sub_industry
    profile.industry_confidence = result.industry_confidence
    profile.industry_evidence = _ids(result.industry_evidence)
    profile.size_min, profile.size_max = result.size_min, result.size_max
    profile.size_unit, profile.size_basis = result.size_unit, result.size_basis
    profile.size_confidence = result.size_confidence
    profile.size_evidence = _ids(result.size_evidence)
    profile.digital_maturity = result.digital_maturity
    profile.digital_signals = [
        {"signal": s.signal, "direction": s.direction, "evidence": _ids(cited)}
        for s, cited in result.digital_signals
    ]
    profile.summary_known = [
        {"statement": text, "evidence": _ids(cited)} for text, cited in result.known
    ]
    profile.summary_assumed = [{"statement": text, "reason": why} for text, why in result.assumed]
    profile.classification_note = result.note
    profile.classification_execution_id = execution_id
    profile.classified_at = datetime.now(UTC)


async def classify_step(ctx: StepContext) -> None:
    """Pipeline step: classify from the run's current claims (without flagged ones, 4F) and write
    the profile. Assumed points are also stored as ``assumption`` claims of the run."""
    from app.services.research import current_claims

    research = ctx.research
    org = ctx.organization
    rows = await current_claims(ctx.session, research.workspace_id, org.id, research.id)
    claims = [EvidenceClaim.from_row(r) for r in rows if not r.flags]
    brief = OrgBrief.from_organization(org)
    settings = ctx.deps.settings
    min_claims = settings.research_classify_min_claims

    execution_id: uuid.UUID | None = None
    if len(usable(claims)) < min_claims:
        result = await classify_organization(ctx.deps.llm, brief, claims, min_claims=min_claims)
    else:
        tracked: ExecutionRun | None = None
        try:
            async with track_execution(
                research.workspace_id,
                AGENT,
                prompt=get_prompt(*PROMPT),
                entity=(ORGANIZATION, org.id),
                parent_id=ctx.parent_execution_id,
                settings=settings,
                session_factory=ctx.deps.session_factory,
            ) as run:
                tracked = run
                result = await classify_organization(
                    run.llm(ctx.deps.llm), brief, claims, min_claims=min_claims
                )
        finally:
            ctx.costs.add(tracked)
        execution_id = tracked.id if tracked else None

    apply_to_profile(ctx.profile, result, execution_id)
    if result.assumed:
        assumptions = [
            Claim(
                claim_text=text, category=ASSUMPTION_CATEGORY, status="assumption", confidence=0.4
            )
            for text, _ in result.assumed
        ]
        stored = await record_claims(
            ctx.session,
            research.workspace_id,
            (ORGANIZATION, org.id),
            assumptions,
            execution_id=execution_id,
        )
        for row in stored:
            row.research_id = research.id
        research.claims_count += len(stored)
