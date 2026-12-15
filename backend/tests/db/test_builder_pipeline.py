"""AI Software Solution Builder (6A-6O) through the API and the job: every stage, its prerequisite,
the owner's reviews, versioning, staleness, guardrails and approval, and tenant isolation."""

import io
import unicodedata
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session
from app.integrations.embeddings.fake import FakeEmbeddingProvider
from app.integrations.vector.memory import MemoryVectorStore
from app.jobs.runner import process_job
from app.main import create_app
from app.models.audit_log import AuditLog
from app.models.builder import (
    BuilderRun,
    GuardrailOverride,
    OrganizationWorkflow,
    SoftwareBlueprint,
)
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.models.research_claim import ResearchClaim
from app.services.auth import create_user
from app.services.knowledge import KnowledgeDeps, ingest_document, new_document, set_approval
from app.services.proposal_export import find_chromium
from app.services.security import create_access_token
from app.services.tenancy import create_workspace
from tests.helpers.builder import CHANNEL_REPLIES, SCHOOL_REPLIES, agent_of, builder_llm

CAPABILITIES = """# What we build

We build attendance systems: teachers mark attendance on a phone, the office gets the daily
register without copying, and parents receive absence alerts. We build fee collection with
receipts, a payment ledger and fee reminders the accountant approves. We build publishing
checklists with description templates and a sponsor enquiry inbox for video creators.
"""


# --- Fixtures -----------------------------------------------------------------------------------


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
def sessions(db_session):
    connection = db_session.bind

    def factory():
        return AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )

    return factory


@pytest.fixture
def knowledge():
    settings = get_settings().model_copy(
        update={
            "vector_collection_prefix": f"builder_{uuid.uuid4().hex[:8]}",
            "knowledge_min_score": 0.01,
        }
    )
    return KnowledgeDeps(settings, MemoryVectorStore(), FakeEmbeddingProvider(dimensions=128))


async def add_capabilities(session, workspace_id, deps):
    document = new_document(
        workspace_id,
        title="Capabilities",
        doc_type="capabilities",
        industry=None,
        filename="capabilities.md",
        fmt="markdown",
        text=CAPABILITIES,
        size_bytes=len(CAPABILITIES),
    )
    session.add(document)
    await session.commit()
    await ingest_document(session, document, deps)
    await set_approval(session, document, True, None, deps)


async def researched_org(session, workspace_id, *, name, industry, claims):
    org = Organization(
        workspace_id=workspace_id,
        name=name,
        normalized_name=name.lower(),
        city="Patna",
        country="IN",
    )
    session.add(org)
    await session.flush()
    session.add(
        OrganizationProfile(
            workspace_id=workspace_id,
            organization_id=org.id,
            industry=industry,
            last_researched_at=datetime.now(UTC),
        )
    )
    for text, category in claims:
        session.add(
            ResearchClaim(
                workspace_id=workspace_id,
                subject_type="organization",
                subject_id=org.id,
                claim_text=text,
                category=category,
                status="sourced",
                machine_status="sourced",
                source_url="https://example.org/about",
                source_excerpt=text,
                confidence=0.9,
            )
        )
    await session.commit()
    return org


SCHOOL_CLAIMS = [
    ("Teachers take attendance in class registers every morning.", "operations"),
    ("Fees are paid at the school office counter.", "operations"),
]
CHANNEL_CLAIMS = [
    ("The channel uploads new tutorials three times a week.", "operations"),
]


@pytest.fixture
async def school(db_session, tenant, knowledge):
    await add_capabilities(db_session, tenant.a, knowledge)
    return await researched_org(
        db_session,
        tenant.a,
        name="Sunrise Public School",
        industry="education",
        claims=SCHOOL_CLAIMS,
    )


@pytest.fixture
def llm_box():
    """The fake model the job uses; tests swap ``box.llm`` to change the replies."""
    calls: list[str] = []
    return SimpleNamespace(llm=builder_llm(SCHOOL_REPLIES, calls=calls), calls=calls)


@pytest.fixture
def api(db_session, monkeypatch, knowledge, sessions, llm_box):
    async def no_queue(job_id):
        return None

    monkeypatch.setattr("app.services.jobs._enqueue_with_arq", no_queue)
    monkeypatch.setattr("app.api.builder.get_llm_client", lambda settings: llm_box.llm)
    monkeypatch.setattr("app.jobs.builder_stage.get_llm_client", lambda settings: llm_box.llm)
    monkeypatch.setattr("app.jobs.builder_stage.knowledge_deps", lambda settings: knowledge)
    monkeypatch.setattr("app.services.agent_tracking.get_sessionmaker", lambda: sessions)
    application = create_app()

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    return application


@pytest.fixture
async def client(api):
    transport = httpx.ASGITransport(app=api)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


class Builder:
    def __init__(self, client, db_session, org, headers):
        self.client, self.db, self.org, self.headers = client, db_session, org, headers
        self.base = f"/organizations/{org.id}"

    async def get(self, path, **kw):
        return await self.client.get(self.base + path, headers=self.headers, **kw)

    async def run(self, stage, expect="succeeded", **params):
        resp = await self.client.post(
            f"{self.base}/builder/{stage}", headers=self.headers, params=params
        )
        assert resp.status_code == 202, resp.text
        run = await self.db.get(BuilderRun, uuid.UUID(resp.json()["id"]))
        await process_job(self.db, run.job_id, 1)
        body = (await self.get(f"/builder/runs/{run.id}")).json()
        assert body["status"] == expect, body
        return body

    async def workflows(self, **params):
        resp = await self.get("/workflows", params=params)
        assert resp.status_code == 200, resp.text
        return {w["name"]: w for w in resp.json()}

    async def patch_workflow(self, workflow_id, **body):
        return await self.client.patch(
            f"{self.base}/workflows/{workflow_id}", headers=self.headers, json=body
        )

    async def review_opportunity(self, opportunity_id, status):
        resp = await self.client.patch(
            f"{self.base}/builder/opportunities/{opportunity_id}",
            headers=self.headers,
            json={"status": status},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def stages(self):
        resp = await self.get("/builder")
        assert resp.status_code == 200, resp.text
        return {s["stage"]: s for s in resp.json()["stages"]}


@pytest.fixture
def builder(client, db_session, school, tenant):
    return Builder(client, db_session, school, tenant.headers_a)


async def through_opportunities(builder):
    await builder.run("workflows")
    flows = await builder.workflows()
    await builder.patch_workflow(flows["Admissions enquiries"]["id"], status="rejected")
    await builder.patch_workflow(
        flows["Daily attendance"]["id"], status="confirmed", note="Principal, phone call 10 Dec"
    )
    await builder.run("inefficiencies")
    await builder.run("opportunities")
    return (await builder.get("/builder/opportunities")).json()


async def through_proposal(builder):
    opportunities = await through_opportunities(builder)
    for o in opportunities:
        await builder.review_opportunity(o["id"], "accepted")
    for stage in ("blueprint", "automation", "impact", "proposal"):
        await builder.run(stage)
    proposals = (await builder.get("/builder/proposals")).json()
    return proposals[0]


# --- Stages in order ----------------------------------------------------------------------------


async def test_stages_refuse_to_run_before_their_prerequisite(builder):
    stages = await builder.stages()
    assert stages["workflows"]["ready"] is True
    assert stages["blueprint"]["ready"] is False and stages["blueprint"]["blocked_reason"]
    for stage in ("inefficiencies", "opportunities", "blueprint", "automation", "proposal"):
        resp = await builder.client.post(f"{builder.base}/builder/{stage}", headers=builder.headers)
        assert resp.status_code == 409, stage
        assert resp.json()["error"]["code"] == "stage_blocked"


async def test_unknown_stage_is_a_validation_error(builder):
    resp = await builder.client.post(f"{builder.base}/builder/payroll", headers=builder.headers)
    assert resp.status_code == 422


async def test_workflow_discovery_stores_only_hypotheses(builder):
    run = await builder.run("workflows")
    assert run["summary"]["workflows"] == 3
    flows = await builder.workflows()
    assert set(flows) == {"Daily attendance", "Fee collection", "Admissions enquiries"}
    assert {w["status"] for w in flows.values()} == {"hypothesized"}
    assert {w["source"] for w in flows.values()} == {"agent"}
    assert flows["Daily attendance"]["basis"] == "sourced"
    assert len(flows["Daily attendance"]["evidence"]) == 1
    assert flows["Admissions enquiries"]["basis"] == "hypothesis"
    assert [s["key"] for s in flows["Daily attendance"]["steps"]] == ["s1", "s2", "s3"]
    assert "Clerk" in flows["Daily attendance"]["actors"]


async def test_confirm_needs_a_note_and_records_the_reviewer(builder, tenant):
    await builder.run("workflows")
    flow = (await builder.workflows())["Daily attendance"]
    resp = await builder.patch_workflow(flow["id"], status="confirmed")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "note_required"
    resp = await builder.patch_workflow(flow["id"], status="confirmed", note="Principal on call")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "confirmed" and body["review_note"] == "Principal on call"
    assert body["reviewed_by_id"] == str(tenant.user.id) and body["reviewed_at"]
    resp = await builder.patch_workflow(flow["id"], status="reopen")
    assert resp.json()["status"] == "hypothesized" and resp.json()["reviewed_at"] is None


async def test_editing_a_workflow_creates_a_new_version(builder, db_session):
    await builder.run("workflows")
    flow = (await builder.workflows())["Fee collection"]
    resp = await builder.patch_workflow(
        flow["id"],
        name="Fee collection and receipts",
        steps=[{"description": "Parent pays online", "actor": "Parent", "tool": "UPI"}],
    )
    assert resp.status_code == 200, resp.text
    new = resp.json()
    assert new["id"] != flow["id"] and new["version"] == 2
    assert new["lineage_id"] == flow["lineage_id"] and new["steps"][0]["key"] == "s1"
    history = (await builder.get(f"/workflows/{new['id']}/history")).json()
    assert [h["version"] for h in history] == [2, 1]
    old = await db_session.get(OrganizationWorkflow, uuid.UUID(flow["id"]))
    await db_session.refresh(old)
    assert old.is_current is False and old.name == "Fee collection"
    resp = await builder.patch_workflow(flow["id"], status="rejected")
    assert resp.status_code == 409  # the old version cannot change


async def test_owner_added_workflow(builder):
    resp = await builder.client.post(
        f"{builder.base}/workflows",
        headers=builder.headers,
        json={
            "department": "Transport",
            "name": "Bus routes",
            "steps": [{"description": "Driver calls parents on delay", "actor": "Driver"}],
            "note": "Told by the principal",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source"] == "owner" and body["status"] == "confirmed"


async def test_rejected_workflows_never_reach_later_stages(builder, llm_box):
    await builder.run("workflows")
    flows = await builder.workflows()
    await builder.patch_workflow(flows["Admissions enquiries"]["id"], status="rejected")
    llm_box.llm.calls.clear()
    await builder.run("inefficiencies")
    prompt = llm_box.llm.calls[0].messages[-1].content
    assert "Daily attendance" in prompt and "Admissions enquiries" not in prompt
    listed = await builder.workflows(include_rejected=False)
    assert "Admissions enquiries" not in listed


async def test_rerunning_workflows_keeps_reviews(builder, db_session):
    await builder.run("workflows")
    flows = await builder.workflows()
    await builder.patch_workflow(flows["Daily attendance"]["id"], status="confirmed", note="Call")
    await builder.patch_workflow(flows["Admissions enquiries"]["id"], status="rejected")
    run = await builder.run("workflows")
    assert run["summary"]["skipped_as_reviewed"] == 2
    again = await builder.workflows()
    assert again["Daily attendance"]["id"] == flows["Daily attendance"]["id"]
    assert again["Daily attendance"]["status"] == "confirmed"
    assert again["Admissions enquiries"]["status"] == "rejected"
    assert again["Fee collection"]["version"] == 2  # the hypothesis continues its lineage
    assert again["Fee collection"]["lineage_id"] == flows["Fee collection"]["lineage_id"]
    total = await db_session.scalar(
        select(func.count())
        .select_from(OrganizationWorkflow)
        .where(OrganizationWorkflow.organization_id == builder.org.id)
    )
    assert total == 4  # three first versions and one new version: nothing overwritten


async def test_inefficiencies_rank_confirmed_workflows_first_and_label_figures(builder):
    await through_opportunities(builder)
    findings = (await builder.get("/builder/inefficiencies")).json()
    assert [f["workflow_name"] for f in findings] == ["Daily attendance", "Fee collection"]
    assert findings[0]["workflow_status"] == "confirmed"
    assert findings[0]["rank"] < findings[1]["rank"]
    for finding in findings:
        for assumption in finding["assumptions"]:
            assert assumption["label"] in {"assumption", "sourced", "confirmed"}


async def test_opportunities_need_capabilities_and_carry_a_rationale(builder):
    opportunities = await through_opportunities(builder)
    titles = [o["title"] for o in opportunities]
    assert "Payroll for teachers" not in titles  # no capability: not produced
    assert len(titles) == 2
    for o in opportunities:
        assert o["status"] == "suggested"
        assert o["rationale"].startswith("Score")
        assert set(o["score_components"]) >= {"impact", "ease", "confidence", "fit"}
        assert o["capabilities"] and o["capabilities"][0]["citation"]
    assert [o["rank"] for o in opportunities] == [1, 2]


async def test_opportunity_review_order_and_rescore(builder):
    opportunities = await through_opportunities(builder)
    first, second = opportunities
    reviewed = await builder.review_opportunity(second["id"], "accepted")
    assert reviewed["status"] == "accepted" and reviewed["reviewed_at"]
    resp = await builder.client.put(
        f"{builder.base}/builder/opportunities/order",
        headers=builder.headers,
        json={"ids": [second["id"]]},
    )
    assert [o["id"] for o in resp.json()] == [second["id"], first["id"]]
    resp = await builder.client.post(
        f"{builder.base}/builder/opportunities/rescore",
        headers=builder.headers,
        json={"impact": 0, "effort": 1, "confidence": 0, "fit": 0},
    )
    assert resp.status_code == 200
    by_id = {o["id"]: o for o in resp.json()}
    assert "weight 1.0" in by_id[first["id"]]["rationale"]


async def test_rerunning_opportunities_keeps_decisions(builder):
    opportunities = await through_opportunities(builder)
    await builder.review_opportunity(opportunities[0]["id"], "accepted")
    await builder.run("opportunities")
    again = {o["title"]: o for o in (await builder.get("/builder/opportunities")).json()}
    kept = again[opportunities[0]["title"]]
    assert kept["status"] == "accepted" and kept["version"] == 2 and kept["generation"] == 2
    assert kept["id"] != opportunities[0]["id"]


async def test_blueprint_covers_only_accepted_opportunities(builder):
    opportunities = await through_opportunities(builder)
    accepted = next(o for o in opportunities if o["title"].startswith("Digital attendance"))
    await builder.review_opportunity(accepted["id"], "accepted")
    await builder.run("blueprint")
    blueprint = (await builder.get("/builder/blueprint")).json()
    assert blueprint["opportunity_ids"] == [accepted["id"]]
    assert [m["name"] for m in blueprint["content"]["modules"]] == ["Attendance"]
    assert any("Fees" in note or "non-accepted" in note for note in blueprint["adjustments"])


async def test_blueprint_versions(builder, db_session):
    opportunities = await through_opportunities(builder)
    for o in opportunities:
        await builder.review_opportunity(o["id"], "accepted")
    await builder.run("blueprint")
    await builder.run("blueprint")
    versions = (await builder.get("/builder/blueprints")).json()
    assert [(b["version"], b["is_current"]) for b in versions] == [(2, True), (1, False)]
    first = await db_session.get(SoftwareBlueprint, uuid.UUID(versions[1]["id"]))
    assert first.status == "superseded"
    old = (await builder.get("/builder/blueprint", params={"version": 1})).json()
    assert old["id"] == versions[1]["id"]


async def test_full_walkthrough_to_an_approved_proposal(builder, db_session, llm_box):
    proposal = await through_proposal(builder)

    automations = (await builder.get("/builder/automation")).json()
    assert {a["name"] for a in automations} == {"Attendance alerts", "Fee receipts and reminders"}
    for automation in automations:
        steps = automation["proposed_steps"]
        assert any(s["human_checkpoint"] for s in steps)
        assert all(s["maps_to"] or s["new"] for s in steps)

    impact = (await builder.get("/builder/impact")).json()
    hours = impact["hours_saved"]
    assert hours["low"] < hours["base"] < hours["high"]
    assert impact["build_effort"]["low"] < impact["build_effort"]["high"]
    assert impact["price_band"] is None  # no approved pricing policy
    assert all(a["label"] for a in impact["assumptions"])

    assert proposal["status"] == "draft" and proposal["version"] == 1
    sections = {s["key"]: s["body"] for s in proposal["sections"]}
    assert "to be confirmed" in sections["current_workflow"]  # fee collection is unconfirmed
    assert "checked_at" in proposal["lint"] and proposal["lint"]["judge"] is True
    assert "judge" in llm_box.calls

    stages = await builder.stages()
    assert all(s["status"] == "succeeded" for s in stages.values())
    assert not any(s["stale"] for s in stages.values())

    # An edit that promises too much is blocked until overridden with a reason.
    edited = await builder.client.patch(
        f"/proposals/{proposal['id']}",
        headers=builder.headers,
        json={
            "sections": [
                *proposal["sections"][:-1],
                {"key": "next_steps", "title": "Next steps", "body": "Guaranteed 90% savings."},
            ]
        },
    )
    assert edited.status_code == 200, edited.text
    draft = edited.json()
    assert draft["version"] == 2 and draft["edited"] is True
    rules = {v["rule"] for v in draft["lint"]["violations"]}
    assert "guaranteed_outcome" in rules and draft["lint"]["passed"] is False

    resp = await builder.client.post(
        f"/proposals/{draft['id']}/status", headers=builder.headers, json={"status": "approved"}
    )
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "lint_violations"

    for violation in draft["lint"]["violations"]:
        resp = await builder.client.post(
            f"/proposals/{draft['id']}/overrides",
            headers=builder.headers,
            json={
                "rule": violation["rule"],
                "excerpt": violation["excerpt"],
                "section": violation["section"],
                "reason": "The client asked for this wording in writing.",
            },
        )
        assert resp.status_code == 200, resp.text
    assert resp.json()["lint"]["passed"] is True
    overrides = await db_session.scalar(select(func.count()).select_from(GuardrailOverride))
    assert overrides == len(draft["lint"]["violations"])

    resp = await builder.client.post(
        f"/proposals/{draft['id']}/status", headers=builder.headers, json={"status": "approved"}
    )
    assert resp.status_code == 200 and resp.json()["status"] == "approved"
    assert resp.json()["approved_at"]
    resp = await builder.client.patch(
        f"/proposals/{draft['id']}", headers=builder.headers, json={"title": "New"}
    )
    assert resp.status_code == 409  # approved proposals are not edited in place
    resp = await builder.client.post(
        f"/proposals/{draft['id']}/status", headers=builder.headers, json={"status": "sent"}
    )
    assert resp.json()["status"] == "sent" and resp.json()["sent_at"]
    resp = await builder.client.post(
        f"/proposals/{draft['id']}/status", headers=builder.headers, json={"status": "draft"}
    )
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "invalid_transition"
    # 15B: one audit entry per successful override and status change; refusals write none.
    logged = (await db_session.scalars(select(AuditLog.action).order_by(AuditLog.seq))).all()
    assert logged.count("proposal.override") == len(draft["lint"]["violations"])
    assert logged.count("proposal.status") == 2


async def test_override_needs_a_reason(builder):
    proposal = await through_proposal(builder)
    resp = await builder.client.patch(
        f"/proposals/{proposal['id']}",
        headers=builder.headers,
        json={"title": "Act now: limited time offer"},
    )
    draft = resp.json()
    edited = await builder.client.patch(
        f"/proposals/{draft['id']}",
        headers=builder.headers,
        json={
            "sections": [
                *draft["sections"][:-1],
                {"key": "next_steps", "title": "Next steps", "body": "Act now, last chance."},
            ]
        },
    )
    violation = next(
        v for v in edited.json()["lint"]["violations"] if v["rule"] == "pressure_language"
    )
    resp = await builder.client.post(
        f"/proposals/{edited.json()['id']}/overrides",
        headers=builder.headers,
        json={"rule": violation["rule"], "excerpt": violation["excerpt"], "reason": "ok"},
    )
    assert resp.status_code == 422


async def audit_count(builder, action):
    # The audit log (15B) of the builder's workspace.
    session = builder.db
    return await session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == action)
    )


async def test_impact_overrides_make_a_new_version(builder):
    await through_proposal(builder)
    automation = (await builder.get("/builder/automation")).json()[0]
    before = (await builder.get("/builder/impact")).json()
    resp = await builder.client.put(
        f"{builder.base}/builder/impact/overrides",
        headers=builder.headers,
        json={
            "overrides": {
                automation["id"]: {"people": {"low": 1, "base": 1, "high": 1}},
            }
        },
    )
    assert resp.status_code == 200, resp.text
    after = resp.json()
    assert after["version"] == before["version"] + 1
    row = next(w for w in after["workload"] if w["automation_id"] == automation["id"])
    assert row["inputs"]["people"]["basis"] == "confirmed"
    assert await audit_count(builder, "impact.override") == 1
    resp = await builder.client.put(
        f"{builder.base}/builder/impact/overrides",
        headers=builder.headers,
        json={"overrides": {str(uuid.uuid4()): {"people": {"low": 1, "base": 1, "high": 1}}}},
    )
    assert resp.status_code == 404


async def test_earlier_change_marks_later_stages_stale(builder):
    await through_opportunities(builder)
    stages = await builder.stages()
    assert stages["opportunities"]["stale"] is False
    flows = await builder.workflows()
    await builder.patch_workflow(flows["Fee collection"]["id"], status="confirmed", note="Call")
    stages = await builder.stages()
    assert stages["workflows"]["stale"] is False
    assert stages["inefficiencies"]["stale"] is True
    assert stages["opportunities"]["stale"] is True


async def test_a_failed_stage_records_why_and_keeps_earlier_artifacts(builder, llm_box):
    await builder.run("workflows")
    llm_box.llm = builder_llm({**SCHOOL_REPLIES, "inefficiencies": "not json at all"})
    run = await builder.run("inefficiencies", expect="failed")
    assert run["error"]
    assert len(await builder.workflows()) == 3
    stages = await builder.stages()
    assert stages["inefficiencies"]["status"] == "failed"
    assert stages["opportunities"]["ready"] is False


async def test_only_one_stage_runs_at_a_time(builder):
    await builder.run("workflows")
    resp = await builder.client.post(f"{builder.base}/builder/workflows", headers=builder.headers)
    assert resp.status_code == 202  # queued, not processed
    resp = await builder.client.post(
        f"{builder.base}/builder/inefficiencies", headers=builder.headers
    )
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "builder_running"


async def test_other_workspaces_see_nothing(builder, tenant):
    proposal = await through_proposal(builder)
    for path in ("/builder", "/workflows", "/builder/opportunities", "/builder/proposals"):
        resp = await builder.client.get(builder.base + path, headers=tenant.headers_b)
        assert resp.status_code == 404, path
    resp = await builder.client.get(f"/proposals/{proposal['id']}", headers=tenant.headers_b)
    assert resp.status_code == 404


async def test_two_industries_get_different_results(builder, db_session, tenant, llm_box):
    school_opps = await through_opportunities(builder)
    channel = await researched_org(
        db_session, tenant.a, name="Chalk and Code", industry="media_creator", claims=CHANNEL_CLAIMS
    )
    other = Builder(builder.client, db_session, channel, tenant.headers_a)
    llm_box.llm = builder_llm(CHANNEL_REPLIES)
    await other.run("workflows")
    await other.run("inefficiencies")
    await other.run("opportunities")
    channel_flows = await other.workflows()
    channel_opps = (await other.get("/builder/opportunities")).json()
    assert set(channel_flows).isdisjoint(await builder.workflows())
    assert {o["title"] for o in channel_opps}.isdisjoint({o["title"] for o in school_opps})
    discovery_prompt = next(
        c.messages for c in llm_box.llm.calls if agent_of(c.messages) == "workflows"
    )
    assert "media" in discovery_prompt[-1].content.lower()


# --- Export (6L) ---------------------------------------------------------------------------------

needs_chromium = pytest.mark.skipif(
    find_chromium(get_settings().pdf_chromium_path) is None,
    reason="no Chromium or Chrome installed (set PDF_CHROMIUM_PATH)",
)


async def test_html_export_has_every_section_and_no_price(builder, db_session, tenant):
    profile = "# Acme Software\n\n## Contact\n\nhello@acme.example\n"
    document = new_document(
        tenant.a,
        title="Profile",
        doc_type="company_profile",
        industry=None,
        filename="profile.md",
        fmt="markdown",
        text=profile,
        size_bytes=len(profile),
    )
    document.status, document.approved = "indexed", True
    db_session.add(document)
    await db_session.commit()
    proposal = await through_proposal(builder)
    resp = await builder.client.get(
        f"/proposals/{proposal['id']}/export", headers=builder.headers, params={"format": "html"}
    )
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/html")
    html = resp.text
    for section in proposal["sections"] + proposal["one_page"]:
        assert f'data-key="{section["key"]}"' in html
        assert section["title"] in html
    assert "Acme Software" in html and "hello@acme.example" in html
    assert "price_band" not in html and "day_rate" not in html
    assert "<li>" in html and "font/ttf;base64," in html
    assert await audit_count(builder, "proposal.export") == 1
    resp = await builder.client.get(
        f"/proposals/{proposal['id']}/export", headers=tenant.headers_b, params={"format": "html"}
    )
    assert resp.status_code == 404


async def test_pdf_export_reports_a_missing_chromium(builder, monkeypatch):
    proposal = await through_proposal(builder)
    monkeypatch.setattr("app.services.proposal_export.find_chromium", lambda configured: None)
    resp = await builder.client.get(f"/proposals/{proposal['id']}/export", headers=builder.headers)
    assert resp.status_code == 503 and "Chromium" in resp.json()["error"]["message"]


def pdf_text(data: bytes) -> tuple[str, set[str]]:
    """The PDF's text (ligatures undone) and the names of the fonts it embeds."""
    reader = PdfReader(io.BytesIO(data))
    text = unicodedata.normalize("NFKC", "\n".join(p.extract_text() or "" for p in reader.pages))
    fonts: set[str] = set()

    def walk(resources):
        resources = resources.get_object() if resources is not None else {}
        for font in (resources.get("/Font") or {}).values():
            font = font.get_object()
            descriptor = font.get("/FontDescriptor")
            name = descriptor.get_object().get("/FontName") if descriptor else None
            fonts.add(str(name or font.get("/BaseFont", "")))
        for xobject in (resources.get("/XObject") or {}).values():
            xobject = xobject.get_object()
            if "/Resources" in xobject:
                walk(xobject["/Resources"])

    for page in reader.pages:
        walk(page.get("/Resources"))
    return text, fonts


@needs_chromium
async def test_pdf_export_opens_with_all_sections(builder):
    proposal = await through_proposal(builder)
    resp = await builder.client.get(f"/proposals/{proposal['id']}/export", headers=builder.headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    assert "attachment" in resp.headers["content-disposition"]
    text, _ = pdf_text(resp.content)
    for section in proposal["sections"]:
        assert section["title"] in text


@needs_chromium
async def test_hindi_pdf_embeds_the_devanagari_font(builder, llm_box):
    await through_opportunities(builder)
    for o in (await builder.get("/builder/opportunities")).json():
        await builder.review_opportunity(o["id"], "accepted")
    for stage in ("blueprint", "automation", "impact"):
        await builder.run(stage)
    await builder.run("proposal", language="hi")
    proposal = (await builder.get("/builder/proposals")).json()[0]
    assert proposal["language"] == "hi"
    assert any("सारांश" in s["title"] for s in proposal["sections"])
    resp = await builder.client.get(f"/proposals/{proposal['id']}/export", headers=builder.headers)
    assert resp.status_code == 200, resp.text
    text, fonts = pdf_text(resp.content)
    assert any("NotoSansDevanagari" in f for f in fonts), (
        fonts
    )  # the bundled font, not a system one
    assert "सारांश" in text
