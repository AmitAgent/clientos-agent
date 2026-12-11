"""Page claim extraction (4C): turn the text of one web page into sourced claims.

    result = await extract_page_claims(llm, OrgBrief.from_organization(org), page)
    result.claims      # list[Claim], ready for services.claims.record_claims
    result.demoted     # how many the post-check demoted to "unverified"

The model returns facts that the page states, each with a verbatim ``excerpt``. The agent, not the
model, sets ``source_url`` (the page) and the status, after a post-check:

* the excerpt must literally appear in the page text. Whitespace, letter case and typographic
  quotes and dashes are ignored, nothing else: a paraphrase does not pass;
* the excerpt must be at least ``MIN_EXCERPT_CHARS`` long, so a lone word cannot vouch for a claim;
* every email address and phone number in the claim text must appear in the page, so a contact
  detail is never invented.

A claim that passes is ``sourced``. One that fails is kept, demoted to ``unverified``, with its
confidence capped at ``DEMOTED_CONFIDENCE`` and the failed excerpt dropped (an invented quote must
never be shown as a quote); ``source_url`` stays as the page the model said it came from.

Only the first ``max_chars`` characters of the page are sent to the model
(``RESEARCH_PAGE_MAX_CHARS``); excerpts are still checked against the whole text.

:func:`run_page_extraction` wraps one extraction in agent tracking (3D, agent
``org_research.extract``) and stores the claims (3E) linked to the execution.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Literal, get_args

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured
from app.models.organization import Organization
from app.models.research_claim import ResearchClaim
from app.schemas.claims import Claim
from app.services.agent_tracking import SessionFactory, track_execution
from app.services.claims import ORGANIZATION, record_claims

AGENT = "org_research.extract"
PROMPT = ("org_research", 1)
MIN_EXCERPT_CHARS = 8
DEMOTED_CONFIDENCE = 0.3
DEFAULT_MAX_CHARS = 12_000
MAX_CLAIMS_PER_PAGE = 40

# What a page claim can be about. The prompt lists the same values with a description each.
ClaimCategory = Literal[
    "identity",  # name, type of organization, tagline
    "services",  # what it offers: classes, treatments, courses, products
    "departments",  # wings, branches, departments, teams
    "contact",  # phone, email, address, contact form, social handles
    "location",  # city, campus, branches' locations
    "digital_tools",  # software, apps, online forms, payment portals it uses
    "size",  # students, patients, staff, beds, subscribers, branches
    "audience",  # who it serves
    "people",  # named leaders or staff, with their role
    "affiliation",  # boards, accreditations, registrations, partners
    "history",  # founding year, milestones
    "operations",  # how work is done: paper forms, cash counters, phone bookings
]
CATEGORIES: tuple[str, ...] = get_args(ClaimCategory)

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# A phone number: an optional +, then at least 8 digits with spaces, dots, dashes or brackets.
_PHONE = re.compile(r"\+?\d[\d\s().-]{6,}\d")
_TRANSLATE = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "–": "-",
        "—": "-",
        " ": " ",
    }
)


# --- What the model returns -------------------------------------------------------------------


class ExtractedClaim(BaseModel):
    claim: str = Field(min_length=1, max_length=500, description="One short fact, in English.")
    category: ClaimCategory
    excerpt: str = Field(
        min_length=1,
        max_length=1000,
        description="The exact sentence or line from the page stating the fact, copied verbatim.",
    )
    confidence: float = Field(ge=0, le=1, description="How clearly the page states it.")


class PageExtractionOutput(BaseModel):
    claims: list[ExtractedClaim] = Field(max_length=MAX_CLAIMS_PER_PAGE)


# --- Inputs and result --------------------------------------------------------------------------


@dataclass(frozen=True)
class OrgBrief:
    """What the prompt is told about the organization, so it reports facts about the right one."""

    name: str
    city: str | None = None
    country: str | None = None
    website: str | None = None

    @classmethod
    def from_organization(cls, org: Organization) -> OrgBrief:
        return cls(name=org.name, city=org.city, country=org.country, website=org.website)


@dataclass(frozen=True)
class PageInput:
    url: str
    text: str
    title: str | None = None


@dataclass
class PageExtraction:
    url: str
    claims: list[Claim]
    demoted: int = 0
    truncated: bool = False
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)
    cost_usd: float | None = 0.0
    problems: list[str] = field(default_factory=list)  # why each demoted claim was demoted


# --- Post-check ---------------------------------------------------------------------------------


def normalize_for_match(text: str) -> str:
    """Case, whitespace, and typographic quotes and dashes ignored; every other character kept."""
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE)
    return " ".join(text.casefold().split())


def excerpt_in_page(excerpt: str, page_text: str) -> bool:
    needle = normalize_for_match(excerpt)
    return len(needle) >= MIN_EXCERPT_CHARS and needle in normalize_for_match(page_text)


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def contact_values(text: str) -> tuple[list[str], list[str]]:
    """(emails, phone digit strings) mentioned in ``text``."""
    emails = [e.lower().rstrip(".") for e in _EMAIL.findall(text)]
    phones = [d for d in (_digits(p) for p in _PHONE.findall(text)) if 8 <= len(d) <= 15]
    return emails, phones


def invented_contacts(claim_text: str, page_text: str) -> list[str]:
    """Emails and phone numbers in the claim that the page does not contain."""
    emails, phones = contact_values(claim_text)
    page_lower = page_text.lower()
    page_digits = _digits(page_text)
    missing = [e for e in emails if e not in page_lower]
    # A phone matches when its last 8 digits are on the page: "+91 612 555 0142" and "0612 5550142"
    # are the same number written two ways.
    missing += [p for p in phones if p[-8:] not in page_digits]
    return missing


def check_claim(item: ExtractedClaim, page: PageInput) -> tuple[Claim, str | None]:
    """The stored claim and, when it was demoted, why."""
    problem: str | None = None
    if not excerpt_in_page(item.excerpt, page.text):
        problem = "excerpt not found on the page"
    else:
        missing = invented_contacts(item.claim, page.text)
        if missing:
            problem = f"not on the page: {', '.join(missing)}"
    if problem is None:
        claim = Claim(
            claim_text=item.claim,
            category=item.category,
            status="sourced",
            confidence=item.confidence,
            source_url=page.url,
            source_excerpt=item.excerpt.strip(),
        )
    else:
        claim = Claim(
            claim_text=item.claim,
            category=item.category,
            status="unverified",
            confidence=min(item.confidence, DEMOTED_CONFIDENCE),
            source_url=page.url,
            source_excerpt=None,
        )
    return claim, problem


# --- Agent --------------------------------------------------------------------------------------


def where(org: OrgBrief) -> str:
    """ " (Patna, IN)" or ""."""
    place = ", ".join(p for p in (org.city, org.country) if p)
    return f" ({place})" if place else ""


def render(org: OrgBrief, page: PageInput, max_chars: int = DEFAULT_MAX_CHARS) -> RenderedPrompt:
    text = page.text[:max_chars]
    return get_prompt(*PROMPT).render(
        organization={"name": org.name, "where": where(org)},
        page={"url": page.url, "title": page.title or "", "text": text},
        truncated=len(page.text) > max_chars,
        categories=CATEGORIES,
    )


async def extract_page_claims(
    llm: LLMClient,
    org: OrgBrief,
    page: PageInput,
    *,
    tier: Tier = "fast",
    max_chars: int = DEFAULT_MAX_CHARS,
) -> PageExtraction:
    """Claims stated on one page, post-checked. An empty page gives no claims and no LLM call."""
    if not page.text.strip():
        return PageExtraction(url=page.url, claims=[])
    rendered = render(org, page, max_chars)
    result = await run_structured(
        llm, PageExtractionOutput, rendered.messages(), tier=tier, max_tokens=4096
    )
    claims: list[Claim] = []
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    for item in result.value.claims:
        key = (item.category, normalize_for_match(item.claim))
        if key in seen:
            continue  # the same fact twice on one page
        seen.add(key)
        claim, problem = check_claim(item, page)
        claims.append(claim)
        if problem:
            problems.append(f"{item.claim[:80]}: {problem}")
    return PageExtraction(
        url=page.url,
        claims=claims,
        demoted=len(problems),
        truncated=len(page.text) > max_chars,
        attempts=result.attempts,
        usage=result.usage,
        cost_usd=result.cost_usd,
        problems=problems,
    )


@dataclass
class TrackedExtraction:
    extraction: PageExtraction
    execution_id: uuid.UUID
    rows: list[ResearchClaim]


async def run_page_extraction(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    organization_id: uuid.UUID,
    llm: LLMClient,
    org: OrgBrief,
    page: PageInput,
    *,
    parent_execution_id: uuid.UUID | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    session_factory: SessionFactory | None = None,
) -> TrackedExtraction:
    """Extract one page as a tracked agent execution and store its claims (flushed, not committed).

    Raises what the agent raises (``LLMError``, ``BudgetExceeded``); the execution row records it.
    """
    rendered = render(org, page, max_chars)
    async with track_execution(
        workspace_id,
        AGENT,
        prompt=rendered,
        entity=(ORGANIZATION, organization_id),
        parent_id=parent_execution_id,
        session_factory=session_factory,
    ) as run:
        extraction = await extract_page_claims(run.llm(llm), org, page, max_chars=max_chars)
    rows = await record_claims(
        session,
        workspace_id,
        (ORGANIZATION, organization_id),
        extraction.claims,
        execution_id=run.id,
    )
    return TrackedExtraction(extraction, run.id, rows)
