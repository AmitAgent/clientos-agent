"""Research pipeline (4D): a bounded multi-page research run for one organization.

    research = await start_research(session, workspace_id, org, user_id, settings)   # API
    await execute_research(session, research, deps)                                    # job

A run:

1. Picks the organization's domain: its website, or else one inferred by search (4B), which is
   recorded as ``domain_source="search"`` and flagged so the owner can confirm it.
2. Fetches the start page (the website) with the web fetch tool (4A), then plans the remaining
   pages from the start page's internal links and the search tool's own-site results. Only pages on
   the same domain are read. About, contact, services, admissions and similar pages come first;
   files, login, cart and legal pages are skipped.
3. Reads at most ``RESEARCH_MAX_PAGES`` pages (failed fetches count). Each page is one Org Research
   Agent extraction (4C), a child agent execution of the run's own execution. A page that cannot be
   fetched or extracted is recorded with its error and the run goes on. Running out of the daily AI
   budget stops the run early (``stop_reason="budget"``), keeping what was found.
4. Merges duplicate claims across pages: the same contact value (an email or phone number), or the
   same category and text, or the same category and excerpt, is one claim. The best copy is kept:
   sourced before unverified, then the higher confidence, then the earlier page.
5. Leaves claims that a user already reviewed (confirmed or rejected) in an earlier run alone: a
   claim found again is not stored a second time, so the review survives and a rejected claim does
   not come back.
6. Stores the claims linked to the run (``research_claims.research_id``) and to their page's
   execution, then runs the steps registered with :func:`register_research_step` (classification
   4E, validation 4F).
7. Updates the organization's profile, finishes the run and publishes ``research.completed``.

Every run is a new ``organization_research`` row; older runs and their claims are kept. A run that
finished is never executed again (a retried job returns its summary). The run fails only when no
page could be read at all, or on an unexpected error.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol
from urllib.parse import urlsplit

from sqlalchemy import ColumnElement, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.org_research.extract import (
    AGENT as EXTRACT_AGENT,
)
from app.agents.org_research.extract import (
    OrgBrief,
    PageExtraction,
    PageInput,
    contact_values,
    extract_page_claims,
    normalize_for_match,
    render,
)
from app.core.config import Settings
from app.core.events import RESEARCH_COMPLETED, dispatcher
from app.integrations.llm.base import LLMClient, LLMError
from app.integrations.search.base import SearchError, SearchProvider
from app.integrations.web.fetcher import FetchError, PageContent
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.models.organization_research import (
    OrganizationResearch,
    ResearchStatus,
    ResearchStopReason,
)
from app.models.research_claim import REVIEW_STATUSES, ResearchClaim
from app.schemas.claims import Claim
from app.services.agent_tracking import (
    AgentDisabled,
    BudgetExceeded,
    ExecutionRun,
    SessionFactory,
    track_execution,
)
from app.services.claims import ORGANIZATION, record_claims
from app.services.merge import MergeContext, register_merge_handler
from app.services.org_search import (
    OrgSearchTarget,
    canonical_url,
    find_org_pages,
    host_of,
    on_domain,
)
from app.services.tenancy import get_scoped, scoped_select

logger = logging.getLogger(__name__)

AGENT = "org_research"
ACTIVE = (ResearchStatus.QUEUED.value, ResearchStatus.RUNNING.value)
FINISHED = (ResearchStatus.SUCCEEDED.value, ResearchStatus.FAILED.value)
MAX_ERROR_LENGTH = 500

# --- Page planning ------------------------------------------------------------------------------

# Words in a URL path or link text that mark a page worth reading, with their priority.
PRIORITY_WORDS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (50, ("about", "about-us", "aboutus", "who-we-are", "overview", "profile", "history")),
    (50, ("contact", "contact-us", "contactus", "reach-us", "location", "find-us")),
    (40, ("services", "service", "courses", "course", "programs", "programmes", "academics")),
    (40, ("admission", "admissions", "enrol", "enroll", "enrolment", "apply", "appointments")),
    (30, ("departments", "facilities", "doctors", "faculty", "team", "staff", "specialities")),
    (30, ("fees", "fee", "pricing", "treatments", "classes", "curriculum", "infrastructure")),
    (10, ("gallery", "news", "events", "careers", "blog")),
)
SKIP_EXTENSIONS = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".zip", ".rar", ".doc", ".docx",
    ".xls", ".xlsx", ".ppt", ".pptx", ".mp3", ".mp4", ".avi", ".mov", ".css", ".js", ".xml",
)  # fmt: skip
SKIP_WORDS = (
    "login", "log-in", "signin", "sign-in", "signup", "register", "cart", "checkout", "account",
    "privacy", "terms", "cookie", "disclaimer", "wp-admin", "wp-login", "feed", "sitemap",
    "logout", "password", "tag", "author",
)  # fmt: skip
SOURCE_ORDER = {"website": 0, "link": 1, "search": 2}


@dataclass
class PlannedPage:
    url: str
    source: str  # website, link or search
    score: int
    order: int


def _words(text: str) -> set[str]:
    """Hyphenated words and their parts: "about-us" gives about-us, about and us."""
    words = {w for w in re.split(r"[^a-z0-9-]+", text.lower()) if w}
    return words | {part for w in words for part in w.split("-") if part}


def page_score(url: str, link_text: str = "") -> int | None:
    """Priority of a same-site page, or None when it should be skipped."""
    parts = urlsplit(url)
    path = parts.path.lower()
    if path.endswith(SKIP_EXTENSIONS):
        return None
    segments = {s for s in path.split("/") if s}
    words = segments | _words(path.replace("/", " ")) | _words(link_text)
    if words & set(SKIP_WORDS):
        return None
    score = 0
    for points, keys in PRIORITY_WORDS:
        if words & set(keys):
            score = max(score, points)
    # Shallow pages describe the organization; deep ones are usually single posts or items.
    depth = len(segments)
    return score - max(0, depth - 2) * 10


def plan_pages(
    start_url: str,
    domain: str,
    links: Sequence[dict[str, Any]],
    search_urls: Sequence[str],
    exclude: set[str],
) -> list[PlannedPage]:
    """Candidate pages after the start page, best first, de-duplicated and on ``domain`` only."""
    seen = set(exclude) | {canonical_url(start_url)}
    planned: list[PlannedPage] = []
    candidates = [(str(link.get("url", "")), str(link.get("text") or ""), "link") for link in links]
    candidates += [(url, "", "search") for url in search_urls]
    for order, (url, text, source) in enumerate(candidates):
        if not url.lower().startswith(("http://", "https://")):
            continue
        if not on_domain(host_of(url), domain):
            continue
        key = canonical_url(url)
        if key in seen:
            continue
        score = page_score(url, text)
        if score is None:
            continue
        seen.add(key)
        planned.append(PlannedPage(url, source, score, order))
    planned.sort(key=lambda p: (-p.score, SOURCE_ORDER[p.source], p.order))
    return planned


# --- Claim merging ------------------------------------------------------------------------------


def claim_keys(claim: Claim | ResearchClaim) -> set[str]:
    """Keys under which two claims count as the same fact."""
    keys = {f"{claim.category}|text|{_squash(claim.claim_text)}"}
    if claim.source_excerpt:
        keys.add(f"{claim.category}|excerpt|{_squash(claim.source_excerpt)}")
    emails, phones = contact_values(claim.claim_text)
    for value in emails:
        keys.add(f"email|{value}")
    for value in phones:
        keys.add(f"phone|{value[-10:]}")
    return keys


def _squash(text: str) -> str:
    return re.sub(r"[^\w]+", " ", normalize_for_match(text)).strip()


@dataclass
class FoundClaim:
    claim: Claim
    execution_id: uuid.UUID
    page_index: int


def _rank(found: FoundClaim) -> tuple[int, float, int]:
    sourced = 0 if found.claim.status == "sourced" else 1
    return (sourced, -(found.claim.confidence or 0.0), found.page_index)


def merge_claims(found: Sequence[FoundClaim]) -> tuple[list[FoundClaim], int]:
    """(one claim per fact, how many duplicates were folded in). Keeps first-seen order."""
    groups: list[list[FoundClaim]] = []
    index: dict[str, int] = {}
    for item in found:
        keys = claim_keys(item.claim)
        hit = next((index[k] for k in keys if k in index), None)
        if hit is None:
            hit = len(groups)
            groups.append([])
        groups[hit].append(item)
        for key in keys:
            index.setdefault(key, hit)
    kept = [min(group, key=_rank) for group in groups]
    return kept, len(found) - len(kept)


# --- Dependencies and steps ---------------------------------------------------------------------


class Fetcher(Protocol):
    async def fetch_page(self, url: str) -> PageContent: ...


@dataclass
class ResearchDeps:
    settings: Settings
    llm: LLMClient
    fetcher: Fetcher
    search: SearchProvider | None
    session_factory: SessionFactory | None = None  # for agent tracking; None means the default
    progress: Callable[[int], Awaitable[None]] | None = None


@dataclass
class StepContext:
    """What a post-extraction step (4E, 4F) gets."""

    session: AsyncSession
    research: OrganizationResearch
    organization: Organization
    profile: OrganizationProfile
    deps: ResearchDeps
    parent_execution_id: uuid.UUID
    costs: CostTally
    warnings: list[str]  # shown on the run; add to it instead of failing for a minor problem


Step = Callable[[StepContext], Awaitable[None]]
_STEPS: list[tuple[int, str, Step]] = []


def register_research_step(order: int, name: str, step: Step) -> None:
    """Run ``step`` after the claims are stored, lowest ``order`` first. A step that raises is
    recorded as a run warning; it does not fail the run (except ``BudgetExceeded``, which stops the
    remaining steps)."""
    if any(existing == name for _, existing, _ in _STEPS):
        return
    _STEPS.append((order, name, step))
    _STEPS.sort(key=lambda s: s[0])


@dataclass
class CostTally:
    llm_calls: int = 0
    llm_cost_usd: Decimal = Decimal("0")
    cost_known: bool = True

    def add(self, run: ExecutionRun | None) -> None:
        if run is None:
            return
        self.llm_calls += run.llm_calls
        self.llm_cost_usd += run.cost_usd
        self.cost_known = self.cost_known and run.cost_known


# --- Starting a run -----------------------------------------------------------------------------


class ResearchError(Exception):
    """A run cannot start or cannot go on; the message is safe to show."""


async def active_research(
    session: AsyncSession, workspace_id: uuid.UUID, organization_id: uuid.UUID
) -> OrganizationResearch | None:
    return await session.scalar(
        scoped_select(OrganizationResearch, workspace_id)
        .where(
            OrganizationResearch.organization_id == organization_id,
            OrganizationResearch.status.in_(ACTIVE),
        )
        .order_by(OrganizationResearch.created_at.desc())
        .limit(1)
    )


async def get_or_create_profile(
    session: AsyncSession, workspace_id: uuid.UUID, organization_id: uuid.UUID
) -> OrganizationProfile:
    profile = await session.scalar(
        scoped_select(OrganizationProfile, workspace_id).where(
            OrganizationProfile.organization_id == organization_id
        )
    )
    if profile is None:
        profile = OrganizationProfile(workspace_id=workspace_id, organization_id=organization_id)
        session.add(profile)
        await session.flush()
    return profile


# --- Running a run ------------------------------------------------------------------------------


def _short(exc: BaseException) -> str:
    message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
    return message[:MAX_ERROR_LENGTH]


def _page_entry(url: str, source: str) -> dict[str, Any]:
    return {
        "url": url,
        "source": source,
        "status": "pending",
        "error": None,
        "title": None,
        "claims": 0,
        "demoted": 0,
        "from_cache": False,
    }


class _Runner:
    def __init__(
        self,
        session: AsyncSession,
        research: OrganizationResearch,
        org: Organization,
        deps: ResearchDeps,
    ) -> None:
        self.session = session
        self.research = research
        self.org = org
        self.deps = deps
        self.brief = OrgBrief.from_organization(org)
        self.costs = CostTally()
        self.pages: list[dict[str, Any]] = []
        self.found: list[FoundClaim] = []
        self.warnings: list[str] = []
        self.budget_hit = False

    async def progress(self, percent: int) -> None:
        if self.deps.progress is not None:
            await self.deps.progress(percent)

    # Domain and candidates ------------------------------------------------------------------

    async def locate(self) -> tuple[str, str, list[str]]:
        """(start_url, domain, own-site search URLs)."""
        settings = self.deps.settings
        domain = self.org.normalized_domain
        start_url = self.org.website
        search_urls: list[str] = []
        if self.deps.search is not None:
            self.research.search_provider = self.deps.search.name
            try:
                result = await find_org_pages(
                    OrgSearchTarget.from_organization(self.org),
                    self.deps.search,
                    max_calls=settings.search_max_calls_per_run,
                    max_results=settings.search_max_results,
                )
            except SearchError as exc:
                self.warnings.append(f"Search failed: {_short(exc)}")
            else:
                self.research.search_calls = result.calls_made
                self.research.search_cost_usd = Decimal(str(result.estimated_cost_usd))
                self.warnings.extend(f"Search: {e}" for e in result.errors)
                if domain is None and result.inferred_domain:
                    domain = result.inferred_domain
                    self.research.domain_source = "search"
                    self.warnings.append(
                        f"The organization has no website; {domain} was inferred from search "
                        "results. Confirm it before relying on this research."
                    )
                search_urls = result.own_site_urls
        if domain is None:
            raise ResearchError(
                "The organization has no website and search found none. Add its website and run "
                "research again."
            )
        if self.research.domain_source is None:
            self.research.domain_source = "website"
        if not start_url or not on_domain(host_of(start_url), domain):
            start_url = f"https://{domain}/"
        return start_url, domain, search_urls

    # Pages ----------------------------------------------------------------------------------

    async def read_page(
        self, entry: dict[str, Any], domain: str, parent_id: uuid.UUID
    ) -> PageContent | None:
        """Fetch and extract one page, recording the outcome on ``entry``."""
        try:
            content = await self.deps.fetcher.fetch_page(entry["url"])
        except FetchError as exc:
            entry.update(status="failed", error=f"{exc.code}: {_short(exc)}")
            return None
        entry.update(title=content.title, from_cache=content.from_cache)
        if not on_domain(host_of(content.final_url), domain):
            entry.update(status="skipped", error=f"redirected off the site to {content.final_url}")
            return None

        page = PageInput(url=content.final_url, text=content.text, title=content.title)
        max_chars = self.deps.settings.research_page_max_chars
        tracked: ExecutionRun | None = None
        try:
            async with track_execution(
                self.research.workspace_id,
                EXTRACT_AGENT,
                prompt=render(self.brief, page, max_chars),
                entity=(ORGANIZATION, self.org.id),
                parent_id=parent_id,
                settings=self.deps.settings,
                session_factory=self.deps.session_factory,
            ) as run:
                tracked = run
                extraction: PageExtraction = await extract_page_claims(
                    run.llm(self.deps.llm), self.brief, page, max_chars=max_chars
                )
        except BudgetExceeded as exc:
            self.costs.add(tracked)
            entry.update(status="failed", error=_short(exc))
            self.budget_hit = True
            return content  # fetched, so its links still count; the run stops after this page
        except LLMError as exc:
            self.costs.add(tracked)
            entry.update(status="failed", error=f"extraction failed: {_short(exc)}")
            return content
        self.costs.add(tracked)
        assert tracked is not None
        index = len(self.pages) - 1
        self.found.extend(FoundClaim(c, tracked.id, index) for c in extraction.claims)
        entry.update(status="read", claims=len(extraction.claims), demoted=extraction.demoted)
        self.research.claims_demoted += extraction.demoted
        return content

    async def crawl(self, start_url: str, domain: str, search_urls: list[str], parent_id) -> None:
        cap = self.research.page_cap
        start = _page_entry(start_url, "website")
        self.pages.append(start)
        content = await self.read_page(start, domain, parent_id)
        await self.progress(10)

        links = content.links if content is not None else []
        tried = {canonical_url(start_url)}
        if content is not None:
            tried.add(canonical_url(content.final_url))
        queue = plan_pages(start_url, domain, links, search_urls, tried)
        while queue and len(self.pages) < cap and not self.budget_hit:
            planned = queue.pop(0)
            entry = _page_entry(planned.url, planned.source)
            self.pages.append(entry)
            await self.read_page(entry, domain, parent_id)
            await self.progress(10 + int(70 * len(self.pages) / cap))

        if self.budget_hit:
            self.research.stop_reason = ResearchStopReason.BUDGET.value
            self.warnings.append("The daily AI budget ran out; the run stopped early.")
        elif queue:
            self.research.stop_reason = ResearchStopReason.PAGE_CAP.value
        else:
            self.research.stop_reason = ResearchStopReason.NO_MORE_PAGES.value

    # Claims ---------------------------------------------------------------------------------

    async def store_claims(self) -> None:
        research = self.research
        research.claims_found = len(self.found)
        kept, merged = merge_claims(self.found)
        research.claims_merged = merged

        reviewed = await self.session.scalars(
            scoped_select(ResearchClaim, research.workspace_id).where(
                ResearchClaim.subject_type == ORGANIZATION,
                ResearchClaim.subject_id == self.org.id,
                ResearchClaim.status.in_(REVIEW_STATUSES),
            )
        )
        reviewed_keys: set[str] = set()
        for row in reviewed:
            reviewed_keys |= claim_keys(row)

        fresh = [f for f in kept if not (claim_keys(f.claim) & reviewed_keys)]
        research.claims_kept_reviewed = len(kept) - len(fresh)
        for found in fresh:
            (row,) = await record_claims(
                self.session,
                research.workspace_id,
                (ORGANIZATION, self.org.id),
                [found.claim],
                execution_id=found.execution_id,
            )
            row.research_id = research.id
        research.claims_count = len(fresh)
        await self.session.flush()


async def execute_research(
    session: AsyncSession, research: OrganizationResearch, deps: ResearchDeps
) -> OrganizationResearch:
    """Run ``research`` to the end and commit. Safe to call again: a finished run is left alone."""
    if research.status in FINISHED:
        return research
    org = await get_scoped(session, Organization, research.organization_id, research.workspace_id)
    if org is None:
        return await fail_research(session, research, "The organization no longer exists.")

    research.status = ResearchStatus.RUNNING.value
    research.started_at = datetime.now(UTC)
    research.page_cap = deps.settings.research_max_pages
    await session.commit()

    runner = _Runner(session, research, org, deps)
    try:
        async with track_execution(
            research.workspace_id,
            AGENT,
            entity=(ORGANIZATION, org.id),
            settings=deps.settings,
            session_factory=deps.session_factory,
        ) as parent:
            research.execution_id = parent.id
            start_url, domain, search_urls = await runner.locate()
            research.start_url, research.domain = start_url, domain
            await runner.crawl(start_url, domain, search_urls, parent.id)
            _record_pages(research, runner)
            if research.pages_fetched == 0:
                raise ResearchError(
                    "No page could be read. " + "; ".join(p["error"] or "" for p in runner.pages)
                )
            await runner.store_claims()
            profile = await get_or_create_profile(session, research.workspace_id, org.id)
            await _run_steps(
                StepContext(
                    session, research, org, profile, deps, parent.id, runner.costs, runner.warnings
                ),
                runner,
            )
            profile.latest_research_id = research.id
            profile.last_researched_at = datetime.now(UTC)
    except Exception as exc:
        kept = {name: getattr(research, name) for name in _KEPT_ON_FAILURE}
        await session.rollback()
        await session.refresh(research)
        for name, value in kept.items():
            setattr(research, name, value)
        _record_pages(research, runner)
        if isinstance(exc, ResearchError | BudgetExceeded | SearchError | AgentDisabled):
            message = _short(exc)
        else:
            logger.exception("research run %s failed", research.id)
            message = f"Unexpected error ({type(exc).__name__}). Details are in the server log."
        return await fail_research(session, research, message, runner)

    research.llm_calls = runner.costs.llm_calls
    research.llm_cost_usd = runner.costs.llm_cost_usd
    research.cost_known = runner.costs.cost_known
    research.warnings = runner.warnings
    research.status = ResearchStatus.SUCCEEDED.value
    research.finished_at = datetime.now(UTC)
    await session.commit()
    await _publish(research)
    return research


# Set during a run and worth keeping when it fails and its transaction is rolled back.
_KEPT_ON_FAILURE = (
    "execution_id",
    "start_url",
    "domain",
    "domain_source",
    "search_provider",
    "search_calls",
    "search_cost_usd",
    "claims_demoted",
    "stop_reason",
)


def _record_pages(research: OrganizationResearch, runner: _Runner) -> None:
    research.pages = [dict(p) for p in runner.pages]
    research.pages_fetched = sum(1 for p in runner.pages if p["status"] == "read")
    research.pages_failed = sum(1 for p in runner.pages if p["status"] == "failed")


def _load_builtin_steps() -> None:
    # Imported here: the steps import this module for StepContext and current_claims.
    from app.agents.org_research.classify import classify_step
    from app.services.research_contacts import contacts_step
    from app.services.research_validation import confidence_step, validate_step

    register_research_step(10, "Validation", validate_step)
    register_research_step(15, "Contacts", contacts_step)
    register_research_step(20, "Classification", classify_step)
    register_research_step(30, "Confidence", confidence_step)


async def _run_steps(ctx: StepContext, runner: _Runner) -> None:
    _load_builtin_steps()
    for _, name, step in list(_STEPS):
        try:
            await step(ctx)
        except BudgetExceeded as exc:
            runner.warnings.append(f"{name} skipped: {_short(exc)}")
            break
        except LLMError as exc:
            runner.warnings.append(f"{name} failed: {_short(exc)}")
        await ctx.session.flush()


def failed_steps(research: OrganizationResearch) -> list[str]:
    """Names of the post-extraction steps that failed or were skipped on ``research``."""
    _load_builtin_steps()
    names = [name for _, name, _ in _STEPS]
    return [n for n in names if any(w.startswith(f"{n} ") for w in research.warnings or [])]


async def rerun_step(
    session: AsyncSession, research: OrganizationResearch, name: str, deps: ResearchDeps
) -> OrganizationResearch:
    """Run one post-extraction step of a finished, successful run again (the orchestration graph
    retries a step that failed without fetching the pages again, 13B). Raises what the step
    raises; on success the step's warning is dropped and its cost added to the run. Commits."""
    _load_builtin_steps()
    step = next((s for _, n, s in _STEPS if n == name), None)
    if step is None:
        raise ResearchError(f"Unknown research step '{name}'.")
    if research.status != ResearchStatus.SUCCEEDED.value:
        raise ResearchError("Only a successful research run can run a step again.")
    org = await get_scoped(session, Organization, research.organization_id, research.workspace_id)
    if org is None:
        raise ResearchError("The organization no longer exists.")
    profile = await get_or_create_profile(session, research.workspace_id, org.id)
    costs, warnings = CostTally(), list[str]()
    async with track_execution(
        research.workspace_id,
        AGENT,
        entity=(ORGANIZATION, org.id),
        parent_id=research.execution_id,
        settings=deps.settings,
        session_factory=deps.session_factory,
    ) as parent:
        await step(StepContext(session, research, org, profile, deps, parent.id, costs, warnings))
    research.warnings = [w for w in research.warnings or [] if not w.startswith(f"{name} ")]
    research.warnings = research.warnings + warnings
    research.llm_calls += costs.llm_calls
    research.llm_cost_usd += costs.llm_cost_usd
    research.cost_known = research.cost_known and costs.cost_known
    await session.commit()
    return research


async def fail_research(
    session: AsyncSession,
    research: OrganizationResearch,
    message: str,
    runner: _Runner | None = None,
) -> OrganizationResearch:
    research.status = ResearchStatus.FAILED.value
    research.error = message[:2000]
    research.finished_at = datetime.now(UTC)
    if runner is not None:
        research.llm_calls = runner.costs.llm_calls
        research.llm_cost_usd = runner.costs.llm_cost_usd
        research.cost_known = runner.costs.cost_known
        research.warnings = runner.warnings
    await session.commit()
    await _publish(research)
    return research


async def _publish(research: OrganizationResearch) -> None:
    await dispatcher.publish(
        RESEARCH_COMPLETED,
        {
            "workspace_id": str(research.workspace_id),
            "organization_id": str(research.organization_id),
            "research_id": str(research.id),
            "status": research.status,
            "claims": research.claims_count,
            "pages_fetched": research.pages_fetched,
        },
    )


# --- Reading ------------------------------------------------------------------------------------


async def current_claims(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    organization_id: uuid.UUID,
    latest_research_id: uuid.UUID | None,
) -> list[ResearchClaim]:
    """The claims that describe the organization now: those of the latest successful run, every
    claim a user reviewed in any run, and claims that did not come from a research run."""
    conditions: list[ColumnElement[bool]] = [
        ResearchClaim.status.in_(REVIEW_STATUSES),
        ResearchClaim.research_id.is_(None),
    ]
    if latest_research_id is not None:
        conditions.append(ResearchClaim.research_id == latest_research_id)
    rows = await session.scalars(
        scoped_select(ResearchClaim, workspace_id)
        .where(
            ResearchClaim.subject_type == ORGANIZATION,
            ResearchClaim.subject_id == organization_id,
            or_(*conditions),
        )
        .order_by(ResearchClaim.category, ResearchClaim.created_at, ResearchClaim.id)
    )
    return list(rows)


def summary(research: OrganizationResearch) -> dict[str, Any]:
    return {
        "research_id": str(research.id),
        "status": research.status,
        "pages_fetched": research.pages_fetched,
        "pages_failed": research.pages_failed,
        "claims": research.claims_count,
        "stop_reason": research.stop_reason,
    }


# --- Organization merges (2G) -------------------------------------------------------------------


class ResearchRunsMergeHandler:
    """The loser's research runs move to the winner (their claims move with ClaimsMergeHandler),
    and back on revert. The winner's profile keeps pointing at its own latest run."""

    table = "organization_research"

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        rows = await ctx.session.scalars(
            scoped_select(OrganizationResearch, ctx.workspace_id).where(
                OrganizationResearch.organization_id == ctx.loser.id
            )
        )
        moved = []
        for run in rows:
            run.organization_id = ctx.winner.id
            moved.append(str(run.id))
        await ctx.session.flush()
        return {"moved": moved}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        for run_id in data.get("moved", []):
            run = await get_scoped(
                ctx.session, OrganizationResearch, uuid.UUID(run_id), ctx.workspace_id
            )
            if run is not None and run.organization_id == ctx.winner.id:
                run.organization_id = ctx.loser.id
        await ctx.session.flush()


class ProfileMergeHandler:
    """A winner without a profile takes the loser's; when both have one, each keeps its own (the
    loser's stays readable on the merged organization)."""

    table = "organization_profiles"

    async def _profile(self, ctx: MergeContext, org_id: uuid.UUID) -> OrganizationProfile | None:
        return await ctx.session.scalar(
            scoped_select(OrganizationProfile, ctx.workspace_id).where(
                OrganizationProfile.organization_id == org_id
            )
        )

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        loser = await self._profile(ctx, ctx.loser.id)
        if loser is None or await self._profile(ctx, ctx.winner.id) is not None:
            return {"moved": None}
        loser.organization_id = ctx.winner.id
        await ctx.session.flush()
        return {"moved": str(loser.id)}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        moved = data.get("moved")
        if not moved:
            return
        profile = await get_scoped(
            ctx.session, OrganizationProfile, uuid.UUID(moved), ctx.workspace_id
        )
        if profile is not None and profile.organization_id == ctx.winner.id:
            profile.organization_id = ctx.loser.id
        await ctx.session.flush()


register_merge_handler(ResearchRunsMergeHandler())
register_merge_handler(ProfileMergeHandler())
