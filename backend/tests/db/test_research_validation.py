"""Classification in the pipeline (4E) and validation, review and staleness (4F)."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session
from app.integrations.llm.base import LLMUnavailable
from app.integrations.web.fetcher import FetchError
from app.main import create_app
from app.models.agent_execution import AgentExecution
from app.models.fetched_page import FetchedPage
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.models.organization_research import OrganizationResearch
from app.models.research_claim import ResearchClaim
from app.services.auth import create_user
from app.services.research import ResearchDeps, execute_research
from app.services.research_validation import (
    FlagSet,
    excerpt_flags,
    format_flags,
    profile_confidence,
)
from app.services.security import create_access_token
from app.services.tenancy import create_workspace
from evals.suites.org_research_extract import page_reply
from tests.helpers.orgs import load_org
from tests.helpers.research import SiteFetcher, site_llm

SCHOOL = load_org("sunrise_public_school")
CLAIM_LINE = re.compile(r"^(\d+)\. \[(\w+)(?:, \w+)?\] (.*)$", re.MULTILINE)
SECOND_PHONE_PAGE = "Branch office\n\nPhone: +91 612 555 0199\nOpen on weekdays."
SECOND_PHONE_REPLY = json.dumps(
    {
        "claims": [
            {
                "claim": "Branch office phone is +91 612 555 0199.",
                "category": "contact",
                "excerpt": "Phone: +91 612 555 0199",
                "confidence": 0.9,
            }
        ]
    }
)


def numbered(messages):
    return [(int(n), cat, text) for n, cat, text in CLAIM_LINE.findall(messages[-1].content)]


def classifier(industry="education", contradictions=None):
    """Answers the classification prompt from its numbered claims, and the contradiction check
    with ``contradictions`` (lists of claim phrases)."""

    def answer(messages):
        claims = numbered(messages)
        if "List the contradictions." in messages[-1].content:
            pairs = []
            for phrases in contradictions or []:
                picked = [n for n, _, text in claims if any(p in text for p in phrases)]
                pairs.append({"claims": picked, "reason": "They disagree."})
            return json.dumps({"contradictions": pairs})
        services = [n for n, cat, _ in claims if cat == "services"]
        manual = [n for n, cat, _ in claims if cat == "operations"]
        return json.dumps(
            {
                "industry": industry,
                "sub_industry": "k12_school",
                "industry_confidence": 0.9,
                "industry_evidence": services,
                "digital_signals": [
                    {"signal": "Paper forms", "direction": "manual", "evidence": manual[:1]}
                ],
                "digital_maturity": "low",
                "known": [
                    {"statement": "A school from Nursery to Class 10.", "evidence": services}
                ],
                "assumed": [{"statement": "Keeps paper registers.", "reason": "Not stated."}],
            }
        )

    return answer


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


def make_deps(sessions, *, llm=None, fetcher=None, check=False, **overrides):
    settings = get_settings().model_copy(
        update={"research_llm_contradiction_check": check, **overrides}
    )
    return ResearchDeps(
        settings=settings,
        llm=llm or site_llm(SCHOOL, page_reply, other=classifier()),
        fetcher=fetcher or SiteFetcher(SCHOOL),
        search=None,
        session_factory=sessions,
    )


async def research(db_session, org, deps) -> OrganizationResearch:
    run = OrganizationResearch(workspace_id=org.workspace_id, organization_id=org.id)
    db_session.add(run)
    await db_session.commit()
    return await execute_research(db_session, run, deps)


async def run_claims(db_session, run):
    return list(
        await db_session.scalars(
            select(ResearchClaim)
            .where(ResearchClaim.research_id == run.id)
            .execution_options(populate_existing=True)
        )
    )


async def profile_of(db_session, org):
    return await db_session.scalar(
        select(OrganizationProfile)
        .where(OrganizationProfile.organization_id == org.id)
        .execution_options(populate_existing=True)
    )


def two_phones():
    fetcher = SiteFetcher(SCHOOL, extra={"branch": SECOND_PHONE_PAGE})
    llm = site_llm(SCHOOL, page_reply, other=classifier(), overrides={"branch": SECOND_PHONE_REPLY})
    return fetcher, llm


# --- Classification in the pipeline (4E) --------------------------------------------------------


async def test_pipeline_classifies_and_writes_the_profile(db_session, school, sessions):
    run = await research(db_session, school, make_deps(sessions))
    assert run.status == "succeeded" and run.warnings == []
    profile = await profile_of(db_session, school)
    assert (profile.industry, profile.sub_industry) == ("education", "k12_school")
    assert profile.industry_confidence == 0.9 and profile.digital_maturity == "low"
    claims = await run_claims(db_session, run)
    by_id = {str(c.id): c for c in claims}
    assert {by_id[i].category for i in profile.industry_evidence} == {"services"}
    assert profile.summary_known[0]["evidence"] == profile.industry_evidence
    assert profile.summary_assumed == [
        {"statement": "Keeps paper registers.", "reason": "Not stated."}
    ]
    assert profile.classified_at and profile.classification_execution_id

    # The assumed point is also a claim with the Assumption status, so it can be reviewed.
    (assumption,) = [c for c in claims if c.status == "assumption"]
    assert (assumption.category, assumption.claim_text) == ("context", "Keeps paper registers.")
    execution = await db_session.get(AgentExecution, profile.classification_execution_id)
    assert (execution.agent, execution.parent_id) == ("org_research.classify", run.execution_id)


async def test_too_few_claims_is_unknown_without_a_model_call(db_session, school, sessions):
    fetcher = SiteFetcher(SCHOOL, fail={"contact": _gone("contact"), "admissions": _gone("x")})
    overrides = {"index": json.dumps({"claims": []}), "about": _one_claim()}
    llm = site_llm(SCHOOL, page_reply, other=classifier(), overrides=overrides)
    run = await research(db_session, school, make_deps(sessions, llm=llm, fetcher=fetcher))
    assert run.status == "succeeded"
    profile = await profile_of(db_session, school)
    assert profile.industry == "unknown" and "Not enough research" in profile.classification_note
    assert profile.classification_execution_id is None
    agents = await db_session.scalars(
        select(AgentExecution.agent).where(AgentExecution.parent_id == run.execution_id)
    )
    assert "org_research.classify" not in set(agents)
    assert [i["code"] for i in profile.issues] == ["industry_unknown"]


def _gone(name):
    return FetchError("http_error", f"{name} answered HTTP 500.", SCHOOL.page_url(name), 500)


def _one_claim():
    return json.dumps(
        {
            "claims": [
                {
                    "claim": "Founded in 1998.",
                    "category": "history",
                    "excerpt": "Sunrise Public School was founded in 1998",
                    "confidence": 0.9,
                }
            ]
        }
    )


async def test_failed_classification_is_a_warning_not_a_failure(db_session, school, sessions):
    llm = site_llm(SCHOOL, page_reply, other=_raise(LLMUnavailable("model is down")))
    run = await research(db_session, school, make_deps(sessions, llm=llm))
    assert run.status == "succeeded"
    assert any(w.startswith("Classification failed: model is down") for w in run.warnings)


def _raise(exc):
    def answer(messages):
        raise exc

    return answer


# --- Validation rules (4F) ----------------------------------------------------------------------


async def test_two_conflicting_phone_claims_are_both_flagged(db_session, school, sessions):
    fetcher, llm = two_phones()
    run = await research(db_session, school, make_deps(sessions, llm=llm, fetcher=fetcher))
    phones = [c for c in await run_claims(db_session, run) if "555 01" in c.claim_text]
    assert len(phones) == 2
    for claim in phones:
        (flag,) = claim.flags
        assert (
            flag["code"] == "conflicting_phone" and "2 different phone numbers" in flag["message"]
        )
        other = next(p for p in phones if p.id != claim.id)
        assert flag["related"] == [str(other.id)]
    # Flagged claims are not used as evidence for classification.
    profile = await profile_of(db_session, school)
    flagged = {str(c.id) for c in phones}
    assert not flagged & {i for k in profile.summary_known for i in k["evidence"]}


async def test_saved_phone_that_research_does_not_find_is_flagged(db_session, school, sessions):
    school.phone_e164 = "+916125550100"
    await db_session.commit()
    run = await research(db_session, school, make_deps(sessions))
    (phone,) = [c for c in await run_claims(db_session, run) if "+91 612 555 0142" in c.claim_text]
    assert [f["code"] for f in phone.flags] == ["differs_from_record"]


def test_format_checks():
    claim = ResearchClaim(claim_text="Mail office@school or call 12345678", category="contact")
    codes = [f.code for f in format_flags(claim, "IN")]
    assert codes == ["invalid_email", "invalid_phone"]
    good = ResearchClaim(claim_text="Mail a@b.example, call +91 612 555 0142", category="contact")
    assert format_flags(good, "IN") == []


async def test_excerpt_missing_from_the_cached_page_is_flagged(db_session, tenant):
    url = "https://changed.example/about"
    db_session.add(
        FetchedPage(
            url=url,
            final_url=url,
            status_code=200,
            content_type="text/html",
            text="We moved. This page now says something else entirely.",
            links=[],
            content_hash="x",
            byte_size=10,
            fetched_at=datetime.now(UTC),
        )
    )
    claim = ResearchClaim(
        id=uuid.uuid4(),
        workspace_id=tenant.a,
        subject_type="organization",
        subject_id=uuid.uuid4(),
        claim_text="Founded in 1998.",
        category="history",
        status="sourced",
        machine_status="sourced",
        source_url=url,
        source_excerpt="Founded in 1998 by a trust.",
    )
    await db_session.flush()
    flags = FlagSet()
    await excerpt_flags(db_session, [claim], flags)
    assert [f.code for f in flags.by_claim[claim.id]] == ["excerpt_missing"]


async def test_model_contradiction_check_adds_flags(db_session, school, sessions):
    other = classifier(contradictions=[["Nursery to Class 10", "1,200 students"]])
    llm = site_llm(SCHOOL, page_reply, other=other)
    run = await research(db_session, school, make_deps(sessions, llm=llm, check=True))
    flagged = [c for c in await run_claims(db_session, run) if c.flags]
    assert len(flagged) == 2 and {f["code"] for c in flagged for f in c.flags} == {"contradiction"}
    agents = set(
        await db_session.scalars(
            select(AgentExecution.agent).where(AgentExecution.parent_id == run.execution_id)
        )
    )
    assert "org_research.validate" in agents


async def test_failed_model_check_keeps_rule_flags(db_session, school, sessions):
    fetcher, _ = two_phones()

    def other(messages):
        if "List the contradictions." in messages[-1].content:
            raise LLMUnavailable("model is down")
        return classifier()(messages)

    llm = site_llm(SCHOOL, page_reply, other=other, overrides={"branch": SECOND_PHONE_REPLY})
    run = await research(
        db_session, school, make_deps(sessions, llm=llm, fetcher=fetcher, check=True)
    )
    assert any("Contradiction check by the model skipped" in w for w in run.warnings)
    assert sum(1 for c in await run_claims(db_session, run) if c.flags) == 2


def test_confidence_rewards_confirmed_and_sourced_and_penalizes_issues():
    def claim(status, flags=()):
        return ResearchClaim(status=status, confidence=0.9, flags=list(flags), claim_text="x")

    sourced = [claim("sourced") for _ in range(8)]
    confirmed = [claim("confirmed") for _ in range(8)]
    guesses = [claim("assumption") for _ in range(8)]
    assert profile_confidence(confirmed, []) > profile_confidence(sourced, [])
    assert profile_confidence(sourced, []) > profile_confidence(guesses, [])
    flagged = [*sourced[:6], claim("sourced", [{"code": "x"}]), claim("sourced", [{"code": "x"}])]
    assert profile_confidence(flagged, []) < profile_confidence(sourced, [])
    issue = [{"code": "site_unreachable", "message": ""}]
    assert profile_confidence(sourced, issue) < profile_confidence(sourced, [])
    assert profile_confidence([], []) == 0.0
    assert profile_confidence([claim("rejected")], []) == 0.0


# --- Review API ---------------------------------------------------------------------------------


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


async def test_needs_confirmation_lists_flagged_claims_first(
    client, db_session, school, sessions, tenant
):
    fetcher, llm = two_phones()
    await research(db_session, school, make_deps(sessions, llm=llm, fetcher=fetcher))
    base = f"/organizations/{school.id}/research"
    resp = await client.get(f"{base}/needs-confirmation", headers=tenant.headers_a)
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert [i["claim"]["flags"][0]["code"] for i in items[:2]] == ["conflicting_phone"] * 2
    assert "different phone numbers" in items[0]["reasons"][0]
    assert any(i["claim"]["status"] == "assumption" for i in items)
    overview = (await client.get(base, headers=tenant.headers_a)).json()
    assert overview["needs_confirmation_count"] == len(items)
    profile = overview["profile"]
    assert profile["industry_label"] == "Education"
    assert profile["sub_industry_label"] == "School (K-12)"
    assert 0 < profile["confidence"] < 1 and profile["stale"] is False


async def test_confirmed_claims_survive_a_rerun(client, db_session, school, sessions, tenant):
    fetcher, llm = two_phones()
    first = await research(db_session, school, make_deps(sessions, llm=llm, fetcher=fetcher))
    base = f"/organizations/{school.id}/research"
    phone = next(c for c in await run_claims(db_session, first) if "0142" in c.claim_text)
    before = (await profile_of(db_session, school)).confidence

    resp = await client.patch(
        f"{base}/claims/{phone.id}", json={"status": "confirmed"}, headers=tenant.headers_a
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "confirmed" and resp.json()["reviewed_by_id"]
    assert (await profile_of(db_session, school)).confidence > before

    fetcher, llm = two_phones()
    second = await research(db_session, school, make_deps(sessions, llm=llm, fetcher=fetcher))
    current = (await client.get(f"{base}/claims", headers=tenant.headers_a)).json()["items"]
    confirmed = [c for c in current if c["id"] == str(phone.id)]
    assert confirmed and confirmed[0]["status"] == "confirmed"
    # Not stored again by the new run, and the other number is still flagged against it.
    new_claims = await run_claims(db_session, second)
    assert not any("0142" in c.claim_text for c in new_claims)
    branch = next(c for c in new_claims if "0199" in c.claim_text)
    assert branch.flags[0]["related"] == [str(phone.id)]
    # The confirmed claim is not flagged again (its flag from the first run stays as history).
    await db_session.refresh(phone)
    assert str(branch.id) not in {r for f in phone.flags for r in f["related"]}


async def test_review_edits_and_rejects_and_is_scoped(client, db_session, school, sessions, tenant):
    run = await research(db_session, school, make_deps(sessions))
    claim = (await run_claims(db_session, run))[0]
    base = f"/organizations/{school.id}/research/claims/{claim.id}"
    resp = await client.patch(base, json={"claim_text": "Edited."}, headers=tenant.headers_a)
    assert resp.json()["edited"] is True and resp.json()["claim_text"] == "Edited."
    resp = await client.patch(base, json={"status": "rejected"}, headers=tenant.headers_a)
    assert resp.json()["status"] == "rejected"
    assert (
        await client.patch(base, json={"status": "confirmed"}, headers=tenant.headers_b)
    ).status_code == 404

    other = Organization(workspace_id=tenant.a, name="Other", normalized_name="other")
    db_session.add(other)
    await db_session.commit()
    wrong_org = f"/organizations/{other.id}/research/claims/{claim.id}"
    resp = await client.patch(wrong_org, json={"status": "confirmed"}, headers=tenant.headers_a)
    assert resp.status_code == 404


async def test_old_research_is_flagged_stale(client, db_session, school, sessions, tenant):
    await research(db_session, school, make_deps(sessions))
    profile = await profile_of(db_session, school)
    profile.last_researched_at = datetime.now(UTC) - timedelta(days=45)
    await db_session.commit()
    overview = (
        await client.get(f"/organizations/{school.id}/research", headers=tenant.headers_a)
    ).json()
    assert overview["profile"]["stale"] is True and overview["stale_after_days"] == 30
