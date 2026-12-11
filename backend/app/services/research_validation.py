"""Research validation and uncertainty handling (4F).

Two research pipeline steps (4D) and the helpers the review API uses:

``validate_step`` (before classification) checks the run's claims and writes ``flags`` on them:

* deterministic checks, per claim:
  ``excerpt_missing`` (a sourced excerpt is no longer in the cached page text),
  ``invalid_email`` and ``invalid_phone`` (a contact value that is not a valid address or number);
* contradiction rules, across the run's claims and claims a user confirmed earlier:
  ``conflicting_phone`` (more than one phone number: every one is flagged, because the rules
  cannot tell which is current), ``differs_from_record`` (the organization's saved phone is not
  among them), ``conflicting_year`` (different founding years) and ``conflicting_size`` (counts of
  the same unit more than 25% apart);
* then, when ``RESEARCH_LLM_CONTRADICTION_CHECK`` is on and there are at least two claims, one model
  call (agent ``org_research.validate``) looks for contradictions the rules cannot see
  (``contradiction``). Its answer only adds flags; a pair it names must be two different claims.

Claims a user already reviewed are compared against, but never flagged. Flags never change a
claim's status: they ask a person to look.

``confidence_step`` (after classification) records profile-level ``issues`` (``site_unreachable``,
``domain_inferred``, ``no_sourced_claims``, ``industry_unknown``) and the profile ``confidence``,
see :func:`profile_confidence`.

:func:`needs_confirmation` lists the claims a person should look at, with the reasons, and
:func:`is_stale` tells whether research is older than ``RESEARCH_STALE_AFTER_DAYS``.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import phonenumbers
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.org_research.extract import OrgBrief, excerpt_in_page, where
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, LLMError
from app.integrations.llm.structured import run_structured
from app.models.fetched_page import FetchedPage
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.models.research_claim import REVIEW_STATUSES, ResearchClaim
from app.services.agent_tracking import BudgetExceeded, ExecutionRun, track_execution
from app.services.claims import ORGANIZATION
from app.services.normalization import normalize_email

if TYPE_CHECKING:
    from app.services.research import StepContext

AGENT = "org_research.validate"
PROMPT = ("org_research_validate", 1)
SIZE_TOLERANCE = 0.25
NEEDS_CONFIDENCE_BELOW = 0.6
MAX_CLAIMS_COMPARED = 80

_EMAIL_TOKEN = re.compile(r"[^\s<>()\[\],;:\"']+@[^\s<>()\[\],;:\"']+")
_PHONE_TOKEN = re.compile(r"\+?\d[\d\s().-]{6,}\d")
_YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")
_FOUNDED = re.compile(r"\b(found|establish|estd|since|started|set up|began)", re.IGNORECASE)
_COUNT = re.compile(r"(\d[\d,]*)\s*\+?\s*([a-z]+)", re.IGNORECASE)
SIZE_UNITS = {
    "student": "students", "pupil": "students", "learner": "students", "patient": "patients",
    "employee": "employees", "staff": "employees", "teacher": "teachers", "doctor": "doctors",
    "subscriber": "subscribers", "member": "members", "bed": "beds", "branch": "branches",
    "customer": "customers",
}  # fmt: skip


# --- Flags --------------------------------------------------------------------------------------


@dataclass
class Flag:
    code: str
    message: str
    related: tuple[uuid.UUID, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "related": [str(r) for r in self.related],
        }


class FlagSet:
    """Flags per claim id, without duplicates."""

    def __init__(self) -> None:
        self.by_claim: dict[uuid.UUID, list[Flag]] = defaultdict(list)

    def add(self, claim: ResearchClaim, flag: Flag) -> None:
        if claim.status in REVIEW_STATUSES:
            return  # a person already looked at it
        existing = self.by_claim[claim.id]
        if not any(f.code == flag.code and f.related == flag.related for f in existing):
            existing.append(flag)


# --- Deterministic checks -----------------------------------------------------------------------


def email_tokens(text: str) -> list[str]:
    return [t.strip(".").lower() for t in _EMAIL_TOKEN.findall(text)]


def phone_tokens(text: str) -> list[str]:
    return [t.strip() for t in _PHONE_TOKEN.findall(text) if 7 <= len(re.sub(r"\D", "", t)) <= 15]


def valid_phone(raw: str, region: str) -> str | None:
    """E.164 form, or None when the number is not valid."""
    try:
        number = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number):
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def format_flags(claim: ResearchClaim, region: str) -> list[Flag]:
    flags = []
    for email in email_tokens(claim.claim_text):
        try:
            normalize_email(email)
        except ValueError:
            flags.append(Flag("invalid_email", f"'{email}' is not a valid email address."))
    for phone in phone_tokens(claim.claim_text):
        if valid_phone(phone, region) is None:
            flags.append(Flag("invalid_phone", f"'{phone}' is not a valid phone number."))
    return flags


def phones_of(claim: ResearchClaim, region: str) -> set[str]:
    return {p for p in (valid_phone(t, region) for t in phone_tokens(claim.claim_text)) if p}


def founding_years(claim: ResearchClaim) -> set[int]:
    if claim.category not in ("history", "identity") or not _FOUNDED.search(claim.claim_text):
        return set()
    return {int(y) for y in _YEAR.findall(claim.claim_text)}


def size_counts(claim: ResearchClaim) -> dict[str, int]:
    if claim.category not in ("size", "audience"):
        return {}
    counts = {}
    for number, word in _COUNT.findall(claim.claim_text):
        unit = SIZE_UNITS.get(_singular(word))
        if unit and number.replace(",", "").isdigit():
            counts[unit] = int(number.replace(",", ""))
    return counts


def _singular(word: str) -> str:
    word = word.lower()
    if word.endswith("ches"):
        return word[:-2]
    return word[:-1] if word.endswith("s") else word


def rule_flags(
    claims: Sequence[ResearchClaim], org: Organization, region: str, flags: FlagSet
) -> None:
    """Contradiction rules across ``claims`` (reviewed claims count as evidence)."""
    live = [c for c in claims if c.status != "rejected"]

    phones: dict[str, list[ResearchClaim]] = defaultdict(list)
    for claim in live:
        for phone in phones_of(claim, region):
            phones[phone].append(claim)
    if len(phones) > 1:
        holders = [c for group in phones.values() for c in group]
        listed = ", ".join(sorted(phones))
        for claim in holders:
            others = tuple(o.id for o in holders if o.id != claim.id)
            flags.add(
                claim,
                Flag(
                    "conflicting_phone",
                    f"{len(phones)} different phone numbers were found ({listed}); "
                    "confirm which are current.",
                    others,
                ),
            )
    if org.phone_e164 and phones and org.phone_e164 not in phones:
        for claim in (c for group in phones.values() for c in group):
            flags.add(
                claim,
                Flag(
                    "differs_from_record",
                    f"The organization's saved phone is {org.phone_e164}; the research found "
                    "another number.",
                ),
            )

    years: dict[int, list[ResearchClaim]] = defaultdict(list)
    for claim in live:
        for year in founding_years(claim):
            years[year].append(claim)
    if len(years) > 1:
        holders = [c for group in years.values() for c in group]
        listed = ", ".join(str(y) for y in sorted(years))
        for claim in holders:
            others = tuple(o.id for o in holders if o.id != claim.id)
            flags.add(
                claim, Flag("conflicting_year", f"Different founding years: {listed}.", others)
            )

    sizes: dict[str, list[tuple[int, ResearchClaim]]] = defaultdict(list)
    for claim in live:
        for unit, count in size_counts(claim).items():
            sizes[unit].append((count, claim))
    for unit, found in sizes.items():
        low, high = min(c for c, _ in found), max(c for c, _ in found)
        if high and (high - low) / high > SIZE_TOLERANCE:
            holders = [c for _, c in found]
            for claim in holders:
                others = tuple(o.id for o in holders if o.id != claim.id)
                flags.add(
                    claim,
                    Flag(
                        "conflicting_size",
                        f"Counts of {unit} disagree: {low:,} to {high:,}.",
                        others,
                    ),
                )


async def excerpt_flags(
    session: AsyncSession, claims: Sequence[ResearchClaim], flags: FlagSet
) -> None:
    """A sourced excerpt must still be in the page text the fetch tool cached."""
    urls = {c.source_url for c in claims if c.machine_status == "sourced" and c.source_url}
    if not urls:
        return
    rows = await session.scalars(
        select(FetchedPage).where((FetchedPage.url.in_(urls)) | (FetchedPage.final_url.in_(urls)))
    )
    texts: dict[str, str] = {}
    for row in rows:
        texts.setdefault(row.final_url, row.text)
        texts.setdefault(row.url, row.text)
    for claim in claims:
        if claim.machine_status != "sourced" or not claim.source_excerpt or claim.edited:
            continue
        text = texts.get(claim.source_url or "")
        if text is not None and not excerpt_in_page(claim.source_excerpt, text):
            flags.add(
                claim,
                Flag("excerpt_missing", "The quoted excerpt is not in the page as last fetched."),
            )


# --- Model check for contradictions -------------------------------------------------------------


class Contradiction(BaseModel):
    claims: list[int] = Field(min_length=2, max_length=4)
    reason: str = Field(min_length=1, max_length=300)


class ContradictionOutput(BaseModel):
    contradictions: list[Contradiction] = Field(default_factory=list, max_length=20)


def render_check(org: OrgBrief, claims: Sequence[ResearchClaim]) -> RenderedPrompt:
    return get_prompt(*PROMPT).render(
        organization={"name": org.name, "where": where(org)},
        claims=[
            {"n": n, "category": c.category, "text": c.claim_text}
            for n, c in enumerate(claims, start=1)
        ],
    )


async def model_flags(
    llm: LLMClient, org: OrgBrief, claims: Sequence[ResearchClaim], flags: FlagSet
) -> int:
    """Ask the model once for contradictions; returns how many it reported that were usable."""
    shown = list(claims)[:MAX_CLAIMS_COMPARED]
    result = await run_structured(
        llm, ContradictionOutput, render_check(org, shown).messages(), max_tokens=1500
    )
    used = 0
    for item in result.value.contradictions:
        picked = [shown[n - 1] for n in dict.fromkeys(item.claims) if 1 <= n <= len(shown)]
        if len(picked) < 2:
            continue
        used += 1
        for claim in picked:
            others = tuple(o.id for o in picked if o.id != claim.id)
            flags.add(claim, Flag("contradiction", item.reason.strip(), others))
    return used


# --- Pipeline steps -----------------------------------------------------------------------------


async def _validation_claims(ctx: StepContext) -> tuple[list[ResearchClaim], list[ResearchClaim]]:
    """(this run's claims, earlier claims a user confirmed)."""
    research = ctx.research
    rows = list(
        await ctx.session.scalars(
            select(ResearchClaim).where(
                ResearchClaim.workspace_id == research.workspace_id,
                ResearchClaim.subject_type == ORGANIZATION,
                ResearchClaim.subject_id == ctx.organization.id,
                (ResearchClaim.research_id == research.id) | (ResearchClaim.status == "confirmed"),
            )
        )
    )
    own = [r for r in rows if r.research_id == research.id]
    confirmed = [r for r in rows if r.research_id != research.id]
    return own, confirmed


async def validate_step(ctx: StepContext) -> None:
    settings = ctx.deps.settings
    own, confirmed = await _validation_claims(ctx)
    flags = FlagSet()
    region = settings.default_phone_region
    for claim in own:
        for flag in format_flags(claim, region):
            flags.add(claim, flag)
    await excerpt_flags(ctx.session, own, flags)
    rule_flags([*own, *confirmed], ctx.organization, region, flags)

    compared = [c for c in [*confirmed, *own] if c.status != "rejected"]
    if settings.research_llm_contradiction_check and len(compared) >= 2:
        brief = OrgBrief.from_organization(ctx.organization)
        tracked: ExecutionRun | None = None
        try:
            async with track_execution(
                ctx.research.workspace_id,
                AGENT,
                prompt=render_check(brief, compared[:MAX_CLAIMS_COMPARED]),
                entity=(ORGANIZATION, ctx.organization.id),
                parent_id=ctx.parent_execution_id,
                settings=settings,
                session_factory=ctx.deps.session_factory,
            ) as run:
                tracked = run
                await model_flags(run.llm(ctx.deps.llm), brief, compared, flags)
        except (LLMError, BudgetExceeded) as exc:
            # The rule checks still count; only the model's second opinion is missing.
            ctx.warnings.append(f"Contradiction check by the model skipped: {exc}")
        finally:
            ctx.costs.add(tracked)
    for claim in own:
        claim.flags = [f.as_dict() for f in flags.by_claim.get(claim.id, [])]


async def confidence_step(ctx: StepContext) -> None:
    from app.services.research import current_claims

    research, profile = ctx.research, ctx.profile
    claims = await current_claims(
        ctx.session, research.workspace_id, ctx.organization.id, research.id
    )
    start = research.pages[0] if research.pages else None
    profile.issues = research_issues(research.domain_source, start, claims, profile.industry)
    profile.confidence = profile_confidence(claims, profile.issues)
    profile.validated_at = datetime.now(UTC)


# --- Profile confidence and issues --------------------------------------------------------------

# How much each claim status counts towards the evidence score.
STATUS_WEIGHT = {
    "confirmed": 1.0,
    "sourced": 0.8,
    "inferred": 0.4,
    "assumption": 0.15,
    "unverified": 0.1,
}
COVERAGE_TARGET = 8  # sourced or confirmed claims for full coverage
ISSUE_FACTOR = {
    "site_unreachable": 0.7,
    "domain_inferred": 0.8,
    "industry_unknown": 0.85,
    "no_sourced_claims": 0.5,
}


def research_issues(
    domain_source: str | None,
    start_page: dict[str, Any] | None,
    claims: Sequence[ResearchClaim],
    industry: str | None,
) -> list[dict[str, str]]:
    issues = []
    if start_page is not None and start_page.get("status") != "read":
        issues.append(
            {
                "code": "site_unreachable",
                "message": f"The website's start page could not be read: {start_page.get('error')}",
            }
        )
    if domain_source == "search":
        issues.append(
            {
                "code": "domain_inferred",
                "message": "The website was inferred from search results. Confirm it is this "
                "organization's site.",
            }
        )
    if not any(c.status in ("sourced", "confirmed") for c in claims):
        issues.append({"code": "no_sourced_claims", "message": "No claim is backed by a source."})
    if industry in (None, "unknown"):
        issues.append(
            {"code": "industry_unknown", "message": "The industry could not be determined."}
        )
    return issues


def profile_confidence(claims: Sequence[ResearchClaim], issues: Sequence[dict[str, str]]) -> float:
    """0 to 1: how far the research can be trusted.

    ``0.6 * evidence + 0.4 * coverage``. Evidence is the mean weight of the claims that are not
    rejected: ``STATUS_WEIGHT`` by status, scaled by the claim's confidence for sourced and inferred
    claims, and halved for a flagged unreviewed claim. Coverage is the share of ``COVERAGE_TARGET``
    sourced or confirmed claims. The score is then multiplied by ``ISSUE_FACTOR`` for each issue
    and by 0.95 per flagged claim (at most down to 0.75).
    """
    live = [c for c in claims if c.status != "rejected"]
    if not live:
        return 0.0
    weights = []
    conflicts = 0
    for claim in live:
        weight = STATUS_WEIGHT.get(claim.status, 0.0)
        if claim.status in ("sourced", "inferred") and claim.confidence is not None:
            weight *= 0.5 + 0.5 * claim.confidence
        if claim.flags and claim.status not in REVIEW_STATUSES:
            weight *= 0.5
            conflicts += 1
        weights.append(weight)
    evidence = sum(weights) / len(weights)
    backed = sum(1 for c in live if c.status in ("sourced", "confirmed"))
    coverage = min(1.0, backed / COVERAGE_TARGET)
    score = 0.6 * evidence + 0.4 * coverage
    for issue in issues:
        score *= ISSUE_FACTOR.get(issue["code"], 1.0)
    score *= max(0.75, 0.95**conflicts)
    return round(max(0.0, min(1.0, score)), 2)


# --- Review helpers -----------------------------------------------------------------------------


def needs_confirmation_reasons(claim: ResearchClaim) -> list[str]:
    """Why a person should look at ``claim``; empty when nothing is pending."""
    if claim.status in REVIEW_STATUSES:
        return []
    reasons = [f["message"] for f in claim.flags or []]
    if claim.status == "unverified":
        reasons.append("Not backed by a usable source.")
    elif claim.status == "assumption":
        reasons.append("An assumption, not stated by any source.")
    elif claim.status == "inferred":
        reasons.append("Inferred from other facts, not stated directly.")
    elif claim.confidence is not None and claim.confidence < NEEDS_CONFIDENCE_BELOW:
        reasons.append(f"Low confidence ({claim.confidence:.0%}).")
    return reasons


def needs_confirmation(claims: Sequence[ResearchClaim]) -> list[tuple[ResearchClaim, list[str]]]:
    """Claims needing a person, flagged ones first."""
    pending = [(c, needs_confirmation_reasons(c)) for c in claims]
    pending = [(c, r) for c, r in pending if r]
    pending.sort(key=lambda item: (not item[0].flags, item[0].category, item[0].created_at))
    return pending


def is_stale(profile: OrganizationProfile | None, stale_after_days: int) -> bool:
    if profile is None or profile.last_researched_at is None:
        return False
    return datetime.now(UTC) - profile.last_researched_at > timedelta(days=stale_after_days)


async def refresh_confidence(
    session: AsyncSession, profile: OrganizationProfile, organization_id: uuid.UUID
) -> None:
    """Recompute the profile's confidence after a review (claims confirmed, rejected or edited)."""
    from app.services.research import current_claims

    if profile.latest_research_id is None:
        return
    claims = await current_claims(
        session, profile.workspace_id, organization_id, profile.latest_research_id
    )
    issues = [i for i in profile.issues if i["code"] != "no_sourced_claims"]
    if not any(c.status in ("sourced", "confirmed") for c in claims):
        issues.append({"code": "no_sourced_claims", "message": "No claim is backed by a source."})
    profile.issues = issues
    profile.confidence = profile_confidence(claims, issues)
