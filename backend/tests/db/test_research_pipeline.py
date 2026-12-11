"""Research pipeline (4D): page planning, the run itself, merging, re-runs, the job and the API."""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.org_research.extract import excerpt_in_page
from app.core.config import get_settings
from app.core.events import RESEARCH_COMPLETED, dispatcher
from app.db.session import get_session
from app.integrations.llm.base import TierModel
from app.integrations.search.base import SearchHit
from app.integrations.search.fake import FakeSearchProvider
from app.integrations.web.fetcher import FetchError
from app.jobs.runner import process_job
from app.main import create_app
from app.models.agent_execution import AgentExecution
from app.models.job import Job
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.models.organization_research import OrganizationResearch
from app.models.research_claim import ResearchClaim
from app.schemas.claims import Claim
from app.services import research as research_service
from app.services.auth import create_user
from app.services.research import (
    ResearchDeps,
    claim_keys,
    current_claims,
    execute_research,
    merge_claims,
    page_score,
    plan_pages,
)
from app.services.security import create_access_token
from app.services.tenancy import create_workspace
from evals.suites.org_research_extract import page_reply
from tests.helpers.orgs import load_org
from tests.helpers.research import SiteFetcher, site_llm

SCHOOL = load_org("sunrise_public_school")


# --- Fixtures -----------------------------------------------------------------------------------


@pytest.fixture
def sessions(db_session):
    connection = db_session.bind

    def factory():
        return AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )

    return factory


@pytest.fixture
async def tenant(db_session):
    user = await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    ws_a = await create_workspace(db_session, "A", user)
    ws_b = await create_workspace(db_session, "B", user)
    token = create_access_token(user.id, get_settings())

    def headers(workspace):
        return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace.id)}

    return SimpleNamespace(
        user=user, a=ws_a.id, b=ws_b.id, headers_a=headers(ws_a), headers_b=headers(ws_b)
    )


@pytest.fixture
async def school(db_session, tenant):
    org = Organization(
        workspace_id=tenant.a,
        name=SCHOOL.name,
        normalized_name="sunrise public school",
        website=SCHOOL.website,
        normalized_domain="sunrise-school.example",
        city="Patna",
        country="IN",
    )
    db_session.add(org)
    await db_session.commit()
    return org


@pytest.fixture
def events():
    seen = []

    def handler(payload):
        seen.append(payload)

    dispatcher.subscribe(RESEARCH_COMPLETED, handler)
    yield seen
    dispatcher.unsubscribe(RESEARCH_COMPLETED, handler)


def settings(**overrides):
    values = {"research_max_pages": 8, "research_llm_contradiction_check": False, **overrides}
    return get_settings().model_copy(update=values)


def deps(sessions, *, llm=None, fetcher=None, search=None, **overrides):
    return ResearchDeps(
        settings=settings(**overrides),
        llm=llm or site_llm(SCHOOL, page_reply, other=no_answer),
        fetcher=fetcher or SiteFetcher(SCHOOL),
        search=search,
        session_factory=sessions,
    )


def no_answer(messages):
    """Steps after extraction (4E, 4F) get a reply that keeps them quiet in pipeline tests."""
    return json.dumps({"refusal": "not under test"})


async def new_run(db_session, org) -> OrganizationResearch:
    run = OrganizationResearch(workspace_id=org.workspace_id, organization_id=org.id)
    db_session.add(run)
    await db_session.commit()
    return run


async def claims_of(db_session, run):
    rows = await db_session.scalars(
        select(ResearchClaim)
        .where(ResearchClaim.research_id == run.id)
        .execution_options(populate_existing=True)
    )
    return list(rows)


# --- Page planning ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://s.example/about-us", 50),
        ("https://s.example/contact", 50),
        ("https://s.example/admissions", 40),
        ("https://s.example/academics/curriculum", 40),
        ("https://s.example/random", 0),
        ("https://s.example/news/2026/05/sports-day", -10),  # news, but deep
        ("https://s.example/files/brochure.pdf", None),
        ("https://s.example/parent-login", None),
        ("https://s.example/privacy-policy", None),
    ],
)
def test_page_score(url, expected):
    assert page_score(url) == expected


def test_plan_keeps_the_site_dedupes_and_orders_by_priority():
    links = [
        {"url": "https://www.s.example/gallery", "text": "Gallery"},
        {"url": "https://s.example/page-7", "text": "Contact us"},  # link text counts too
        {"url": "https://s.example/about/", "text": "About"},
        {"url": "https://other.example/about", "text": "Partner"},
        {"url": "mailto:office@s.example", "text": "Mail"},
        {"url": "https://s.example/", "text": "Home"},  # the start page itself
    ]
    search = ["https://s.example/about", "https://s.example/admissions", "https://m.s.example/x"]
    planned = plan_pages("https://s.example", "s.example", links, search, set())
    assert [p.url for p in planned] == [
        "https://s.example/page-7",
        "https://s.example/about/",
        "https://s.example/admissions",
        "https://www.s.example/gallery",
        "https://m.s.example/x",
    ]
    assert [p.source for p in planned][:3] == ["link", "link", "search"]


# --- Merging ------------------------------------------------------------------------------------


def found(text, category="contact", excerpt=None, status="sourced", confidence=0.9, page=0):
    claim = Claim(
        claim_text=text,
        category=category,
        status=status,
        confidence=confidence,
        source_url="https://s.example/" if status == "sourced" else None,
        source_excerpt=excerpt,
    )
    return research_service.FoundClaim(claim, uuid.uuid4(), page)


def test_merge_folds_the_same_fact_from_different_pages():
    items = [
        found("Phone is +91 612 555 0142.", page=0, confidence=0.6),
        found("Call the office on 0612 555 0142", page=1),  # same number, other wording
        found("Phone: +91 612 555 0142 (office).", page=2),
        found("Offers Nursery to Class 10.", "services", page=0),
        found("offers nursery to class 10", "services", page=3),  # same text
        found("Offers Nursery to Class 10.", "audience", page=0),  # other category: kept
    ]
    kept, merged = merge_claims(items)
    assert merged == 3 and len(kept) == 3
    assert kept[0].page_index == 1  # higher confidence wins over the earlier page
    assert claim_keys(items[0].claim) & claim_keys(items[1].claim)


def test_merge_prefers_sourced_over_unverified():
    guess = found("Phone +91 612 555 0142", status="unverified", confidence=0.3)
    kept, _ = merge_claims([guess, found("Phone +91 612 555 0142")])
    assert kept[0].claim.status == "sourced"


# --- Running ------------------------------------------------------------------------------------


async def test_fixture_run_reads_the_site_and_stores_sourced_claims(
    db_session, school, sessions, events
):
    run = await new_run(db_session, school)
    fetcher = SiteFetcher(SCHOOL)
    await execute_research(db_session, run, deps(sessions, fetcher=fetcher))

    assert run.status == "succeeded", run.error
    assert (run.start_url, run.domain, run.domain_source) == (
        SCHOOL.website,
        "sunrise-school.example",
        "website",
    )
    # Index first, then by priority; the PDF, login page and other site are never fetched.
    assert [p["url"].rsplit("/", 1)[-1] for p in run.pages] == [
        "sunrise-school.example",
        "about",
        "contact",
        "admissions",
    ]
    assert fetcher.fetched == [p["url"] for p in run.pages]
    assert run.pages_fetched == 4 and run.pages_failed == 0
    assert run.stop_reason == "no_more_pages"

    claims = await claims_of(db_session, run)
    assert len(claims) == run.claims_count == run.claims_found - run.claims_merged
    assert {c.status for c in claims} == {"sourced"}
    for claim in claims:
        page = SiteFetcher(SCHOOL).name_of(claim.source_url)
        assert excerpt_in_page(claim.source_excerpt, SCHOOL.pages[page])
    texts = " ".join(c.claim_text for c in claims)
    for fact in SCHOOL.expected:
        assert fact.contains in texts

    profile = await db_session.scalar(
        select(OrganizationProfile).where(OrganizationProfile.organization_id == school.id)
    )
    assert profile.latest_research_id == run.id and profile.last_researched_at
    assert events[-1] == {
        "workspace_id": str(school.workspace_id),
        "organization_id": str(school.id),
        "research_id": str(run.id),
        "status": "succeeded",
        "claims": run.claims_count,
        "pages_fetched": 4,
    }


async def test_run_records_cost_and_agent_executions(db_session, school, sessions):
    priced = site_llm(SCHOOL, page_reply, other=no_answer)
    priced.models = {"fast": TierModel("fake-fast", 1.0, 2.0), "smart": TierModel("s", 0, 0)}
    run = await new_run(db_session, school)
    await execute_research(db_session, run, deps(sessions, llm=priced))

    executions = list(
        await db_session.scalars(
            select(AgentExecution).where(AgentExecution.entity_id == school.id)
        )
    )
    parent = next(e for e in executions if e.agent == "org_research")
    children = [e for e in executions if e.agent == "org_research.extract"]
    assert run.execution_id == parent.id and len(children) == 4
    assert all(c.parent_id == parent.id and c.prompt_name == "org_research" for c in children)
    # Every child counts: four extractions and the classification step (4E).
    others = [e for e in executions if e.parent_id == parent.id]
    assert {e.agent for e in others} == {"org_research.extract", "org_research.classify"}
    assert run.llm_calls == sum(e.llm_calls for e in others) == 5
    assert run.llm_cost_usd == sum((e.cost_usd for e in others), Decimal("0")) > 0
    claim = (await claims_of(db_session, run))[0]
    assert claim.execution_id in {c.id for c in children}


async def test_run_stops_at_the_page_cap(db_session, school, sessions):
    run = await new_run(db_session, school)
    await execute_research(db_session, run, deps(sessions, research_max_pages=2))
    assert run.status == "succeeded" and len(run.pages) == 2 and run.stop_reason == "page_cap"


async def test_a_failing_page_does_not_fail_the_run(db_session, school, sessions):
    fetcher = SiteFetcher(
        SCHOOL, fail={"about": FetchError("timeout", "about timed out.", SCHOOL.page_url("about"))}
    )
    llm = site_llm(SCHOOL, page_reply, other=no_answer, overrides={"contact": "not json"})
    run = await new_run(db_session, school)
    await execute_research(db_session, run, deps(sessions, llm=llm, fetcher=fetcher))

    assert run.status == "succeeded"
    by_page = {p["url"].rsplit("/", 1)[-1]: p for p in run.pages}
    assert by_page["about"]["status"] == "failed" and "timeout" in by_page["about"]["error"]
    assert by_page["contact"]["status"] == "failed"
    assert "extraction failed" in by_page["contact"]["error"]
    assert by_page["admissions"]["status"] == "read" and by_page["admissions"]["claims"] > 0
    assert (run.pages_fetched, run.pages_failed) == (2, 2)


async def test_run_fails_when_no_page_can_be_read(db_session, school, sessions, events):
    error = FetchError("dns_error", "No such host.", SCHOOL.website)
    fetcher = SiteFetcher(SCHOOL, fail=dict.fromkeys(SCHOOL.pages, error))
    run = await new_run(db_session, school)
    await execute_research(db_session, run, deps(sessions, fetcher=fetcher))
    assert run.status == "failed" and "No page could be read" in run.error
    assert run.domain == "sunrise-school.example" and run.pages_failed == 1
    assert events[-1]["status"] == "failed"


async def test_budget_running_out_stops_the_run_but_keeps_what_was_found(
    db_session, school, sessions
):
    # 1 USD per token: the first page uses up a 1 USD budget, so the second is refused.
    priced = site_llm(SCHOOL, page_reply, other=no_answer)
    priced.models = {"fast": TierModel("fake-fast", 1e6, 2e6), "smart": TierModel("s", 1e6, 2e6)}
    run = await new_run(db_session, school)
    await execute_research(
        db_session, run, deps(sessions, llm=priced, workspace_daily_ai_budget=1.0)
    )
    assert run.status == "succeeded"
    assert run.stop_reason == "budget" and any("budget" in w for w in run.warnings)
    assert run.pages_fetched == 1 and run.pages[1]["status"] == "failed"
    assert len(run.pages) == 2 and run.claims_count > 0


async def test_finished_run_is_never_executed_again(db_session, school, sessions):
    run = await new_run(db_session, school)
    await execute_research(db_session, run, deps(sessions))
    fetcher = SiteFetcher(SCHOOL)
    await execute_research(db_session, run, deps(sessions, fetcher=fetcher))
    assert fetcher.fetched == []


async def test_rerun_keeps_previous_runs_and_reviews(db_session, school, sessions):
    first = await new_run(db_session, school)
    await execute_research(db_session, first, deps(sessions))
    old_claims = await claims_of(db_session, first)
    confirmed = next(c for c in old_claims if c.category == "affiliation")
    rejected = next(c for c in old_claims if c.category == "history")
    for claim, status in ((confirmed, "confirmed"), (rejected, "rejected")):
        claim.status = status
        claim.reviewed_at = datetime.now(UTC)
    await db_session.commit()

    second = await new_run(db_session, school)
    await execute_research(db_session, second, deps(sessions))
    assert second.status == "succeeded" and second.claims_kept_reviewed == 2
    new_claims = await claims_of(db_session, second)
    assert len(new_claims) == len(old_claims) - 2
    assert all(c.category not in {"affiliation", "history"} for c in new_claims)

    # The first run and its claims are still there.
    runs = list(
        await db_session.scalars(
            select(OrganizationResearch).where(OrganizationResearch.organization_id == school.id)
        )
    )
    assert len(runs) == 2 and len(await claims_of(db_session, first)) == len(old_claims)

    # The current view: the latest run's claims plus the reviews from before.
    current = await current_claims(db_session, school.workspace_id, school.id, second.id)
    assert {c.id for c in current} == {c.id for c in new_claims} | {confirmed.id, rejected.id}


async def test_without_a_website_search_infers_the_domain(db_session, tenant, sessions):
    org = Organization(
        workspace_id=tenant.a,
        name=SCHOOL.name,
        normalized_name="sunrise public school",
        city="Patna",
    )
    db_session.add(org)
    await db_session.commit()
    hits = [
        SearchHit("https://directory.example/listing/sunrise", "Sunrise - reviews", "", 1),
        SearchHit(f"{SCHOOL.website}/admissions", "Admissions | Sunrise", "", 2),
    ]
    search = FakeSearchProvider({'"Sunrise Public School" Patna': hits})
    run = await new_run(db_session, org)
    await execute_research(db_session, run, deps(sessions, search=search))

    assert run.status == "succeeded"
    assert (run.domain, run.domain_source) == ("sunrise-school.example", "search")
    assert run.start_url == "https://sunrise-school.example/"
    assert any("inferred" in w for w in run.warnings)
    assert run.search_provider == "fake" and run.search_calls == 2
    assert "https://sunrise-school.example/admissions" in [p["url"] for p in run.pages]


async def test_without_a_website_or_search_the_run_fails(db_session, tenant, sessions):
    org = Organization(workspace_id=tenant.a, name="Nowhere", normalized_name="nowhere")
    db_session.add(org)
    await db_session.commit()
    run = await new_run(db_session, org)
    await execute_research(db_session, run, deps(sessions, search=FakeSearchProvider({})))
    assert run.status == "failed" and "no website" in run.error


# --- Job and API --------------------------------------------------------------------------------


@pytest.fixture
def api_app(db_session):
    application = create_app()

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    return application


@pytest.fixture
async def client(api_app):
    transport = httpx.ASGITransport(app=api_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def worker(monkeypatch, sessions):
    """The job's real dependencies replaced by the fixture site, a scripted model, no search."""
    monkeypatch.setattr("app.services.jobs._enqueue_with_arq", _no_queue)
    monkeypatch.setattr(
        "app.jobs.research_organization.get_llm_client",
        lambda settings: site_llm(SCHOOL, page_reply, other=no_answer),
    )
    monkeypatch.setattr(
        "app.jobs.research_organization.get_web_fetcher", lambda: SiteFetcher(SCHOOL)
    )
    monkeypatch.setattr(
        "app.jobs.research_organization.get_configured_search_provider",
        lambda settings: FakeSearchProvider({}),
    )
    monkeypatch.setattr("app.services.agent_tracking.get_sessionmaker", lambda: sessions)


async def _no_queue(job_id):
    return None


async def test_api_starts_a_run_that_the_job_completes(client, db_session, tenant, school, worker):
    base = f"/organizations/{school.id}/research"
    resp = await client.post(base, headers=tenant.headers_a)
    assert resp.status_code == 202, resp.text
    run = resp.json()
    assert run["status"] == "queued" and run["status_message"].startswith("Waiting")

    again = await client.post(base, headers=tenant.headers_a)
    assert again.status_code == 409 and again.json()["error"]["code"] == "research_running"

    job_id = (await db_session.get(OrganizationResearch, uuid.UUID(run["id"]))).job_id
    assert await process_job(db_session, job_id, 1) == "succeeded"

    overview = (await client.get(base, headers=tenant.headers_a)).json()
    assert overview["active_run"] is None and overview["latest_run"]["status"] == "succeeded"
    assert overview["profile"]["latest_research_id"] == run["id"]
    assert overview["claims_total"] > 0
    assert overview["latest_run"]["status_message"].startswith("Done. 4 of 4 pages read")

    detail = (await client.get(f"{base}/runs/{run['id']}", headers=tenant.headers_a)).json()
    assert [p["status"] for p in detail["pages"]] == ["read"] * 4
    claims = (await client.get(f"{base}/claims", headers=tenant.headers_a)).json()
    assert claims["total"] == overview["claims_total"]
    assert all(c["research_id"] == run["id"] for c in claims["items"])

    rerun = await client.post(base, headers=tenant.headers_a)
    assert rerun.status_code == 202
    runs = (await client.get(f"{base}/runs", headers=tenant.headers_a)).json()
    # Both runs are kept. (Inside one test transaction they share created_at, so no order check.)
    assert run["id"] in {r["id"] for r in runs} and len(runs) == 2


async def test_api_is_workspace_scoped(client, tenant, school, worker):
    base = f"/organizations/{school.id}/research"
    for method, path in (("post", ""), ("get", ""), ("get", "/runs"), ("get", "/claims")):
        resp = await getattr(client, method)(base + path, headers=tenant.headers_b)
        assert resp.status_code == 404, (method, path)
    resp = await client.get(f"{base}/runs/{uuid.uuid4()}", headers=tenant.headers_a)
    assert resp.status_code == 404


async def test_api_shows_a_crashed_job_as_failed(client, db_session, tenant, school, worker):
    base = f"/organizations/{school.id}/research"
    run = (await client.post(base, headers=tenant.headers_a)).json()
    research = await db_session.get(OrganizationResearch, uuid.UUID(run["id"]))
    job = await db_session.get(Job, research.job_id)
    job.status, job.error = "failed", "worker crashed"
    await db_session.commit()
    latest = (await client.get(base, headers=tenant.headers_a)).json()["latest_run"]
    assert latest["status"] == "failed" and latest["error"] == "worker crashed"
    assert (await client.post(base, headers=tenant.headers_a)).status_code == 202


async def test_api_refuses_merged_organizations(client, db_session, tenant, school, worker):
    other = Organization(workspace_id=tenant.a, name="Old", normalized_name="old")
    db_session.add(other)
    await db_session.flush()
    other.merged_into_id = school.id
    await db_session.commit()
    resp = await client.post(f"/organizations/{other.id}/research", headers=tenant.headers_a)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "organization_merged"


async def test_research_follows_an_organization_merge_and_its_undo(
    client, db_session, tenant, school, sessions
):
    loser = Organization(
        workspace_id=tenant.a,
        name="Sunrise School Patna",
        normalized_name="sunrise school patna",
        website="https://sunrise-old.example",
        normalized_domain="sunrise-old.example",
    )
    db_session.add(loser)
    await db_session.commit()
    run = await new_run(db_session, loser)
    profile = OrganizationProfile(
        workspace_id=tenant.a, organization_id=loser.id, latest_research_id=run.id
    )
    db_session.add(profile)
    await db_session.commit()

    resp = await client.post(
        f"/organizations/{school.id}/merge",
        json={"loser_id": str(loser.id)},
        headers=tenant.headers_a,
    )
    assert resp.status_code == 200, resp.text
    await db_session.refresh(run)
    await db_session.refresh(profile)
    assert run.organization_id == school.id and profile.organization_id == school.id

    merge_id = resp.json()["merge"]["id"]
    resp = await client.post(f"/organizations/merges/{merge_id}/revert", headers=tenant.headers_a)
    assert resp.status_code == 200, resp.text
    await db_session.refresh(run)
    await db_session.refresh(profile)
    assert run.organization_id == loser.id and profile.organization_id == loser.id
