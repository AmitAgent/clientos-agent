"""LangGraph orchestration (13A-13C, 13E): checkpoints and interrupts, the research and builder
subgraphs, and pipeline runs with their controls (pause, cancel, budget, concurrency, retry)."""

import uuid
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import get_session
from app.graphs.builder import build_builder_graph
from app.graphs.demo import build_demo_graph
from app.graphs.research import build_research_graph
from app.graphs.runtime import (
    GraphContext,
    GraphDeps,
    checkpoint_url,
    config_for,
    set_checkpointer,
)
from app.integrations.llm.base import LLMUnavailable
from app.integrations.web.fetcher import FetchError
from app.jobs.runner import process_job
from app.main import create_app
from app.models.agent_execution import AgentExecution
from app.models.builder import OrganizationWorkflow, SolutionProposal, WorkflowInefficiency
from app.models.organization import Organization
from app.models.organization_research import OrganizationResearch
from app.models.pipeline_run import PipelineRun
from app.schemas.builder import ProposalOverride
from app.services import builder_review
from app.services import pipeline as pipeline_service
from app.services import research as research_service
from app.services.pipeline import pending_interrupts
from evals.suites.org_research_extract import page_reply
from tests.db.test_builder_pipeline import (  # noqa: F401  fixtures
    knowledge,
    researched_org,
    school,
    sessions,
    tenant,
)
from tests.db.test_research_validation import classifier
from tests.db_fixtures import test_database_url as make_test_url
from tests.helpers.builder import SCHOOL_REPLIES, builder_llm
from tests.helpers.orgs import load_org
from tests.helpers.research import SiteFetcher, site_llm

SAMPLE = load_org("sunrise_public_school")


async def no_queue(job_id):
    return None


@pytest.fixture
def saver():
    memory = InMemorySaver()
    set_checkpointer(memory)
    yield memory
    set_checkpointer(None)


def graph_settings(**overrides):
    values = {
        "research_max_pages": 8,
        "research_llm_contradiction_check": False,
        "pipeline_min_research_confidence": 0.0,
        "pipeline_min_backed_claims": 1,
        **overrides,
    }
    return get_settings().model_copy(update=values)


def graph_deps(sessions, llm=None, *, knowledge=None, fetcher=None, **overrides):
    return GraphDeps(
        settings=graph_settings(**overrides),
        llm=llm,
        fetcher=fetcher or SiteFetcher(SAMPLE),
        knowledge=knowledge,
        session_factory=sessions,
        enqueue=no_queue,
    )


def thread() -> str:
    return f"test:{uuid.uuid4()}"


async def waiting(graph, config):
    return pending_interrupts(await graph.aget_state(config, subgraphs=True))


class Recorder:
    """A test observer: records node events and can run a callback before a named node."""

    def __init__(self, on=None):
        self.events, self.on = [], on or {}

    async def before(self, ctx, name):
        self.events.append(("before", name))
        if name in self.on:
            self.on[name]()

    async def after(self, ctx, name, status, ms, detail):
        self.events.append((status, name))


# --- 13A: checkpoints and interrupts -----------------------------------------------------------


def checkpoint_settings():
    url = make_test_url().render_as_string(hide_password=False)
    return get_settings().model_copy(update={"database_url": url})


@pytest_asyncio.fixture(scope="session")
async def checkpoint_tables(test_engine):
    """Create the checkpoint tables before any test transaction is open. On a new database setup()
    runs CREATE INDEX CONCURRENTLY, which waits for every open transaction: inside a test that uses
    ``db_session`` it would wait for the test itself, forever."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    async with AsyncPostgresSaver.from_conn_string(checkpoint_url(checkpoint_settings())) as saver:
        await saver.setup()


async def test_demo_graph_waits_at_the_gate_and_resumes_after_a_worker_restart(
    checkpoint_tables, db_session, tenant
):
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    settings = checkpoint_settings()
    url = checkpoint_url(settings)
    ctx = GraphContext(db_session, GraphDeps(settings=settings), tenant.a)
    config = config_for(ctx, thread())

    async with AsyncPostgresSaver.from_conn_string(url) as first:
        graph = build_demo_graph(first)
        out = await graph.ainvoke({"value": 1}, config)
        assert out["value"] == 2 and "approved" not in out
        (gate,) = out["__interrupt__"]
        assert gate.value["gate"] == "approve"

    # The worker restarts: a new connection and a new graph read the same thread.
    async with AsyncPostgresSaver.from_conn_string(url) as second:
        graph = build_demo_graph(second)
        snapshot = await graph.aget_state(config)
        assert snapshot.next == ("approve",) and snapshot.values["value"] == 2
        out = await graph.ainvoke(Command(resume={"approved": True, "note": "fine"}), config)
        assert out == {"value": 2, "approved": True, "note": "fine"}
        assert (await graph.aget_state(config)).next == ()
        await second.adelete_thread(config["configurable"]["thread_id"])


# --- 13B: research subgraph ----------------------------------------------------------------------


@pytest.fixture
async def site_org(db_session, tenant):
    org = Organization(
        workspace_id=tenant.a,
        name=SAMPLE.name,
        normalized_name="sunrise public school",
        website=SAMPLE.website,
        normalized_domain="sunrise-school.example",
        city="Patna",
        country="IN",
    )
    db_session.add(org)
    await db_session.commit()
    return org


def start(org):
    return {"workspace_id": str(org.workspace_id), "organization_id": str(org.id)}


async def test_research_graph_runs_a_fixture_organization_through(
    db_session, tenant, site_org, sessions, saver
):
    deps = graph_deps(sessions, site_llm(SAMPLE, page_reply, other=classifier()))
    recorder = Recorder()
    ctx = GraphContext(db_session, deps, tenant.a, user_id=tenant.user.id, observer=recorder)
    graph = build_research_graph(saver)
    config = config_for(ctx, thread())
    out = await graph.ainvoke(start(site_org), config)

    assert out["research_status"] == "succeeded" and out["classified"] is True
    assert out["research_outcome"] == "sufficient" and out["backed_claims"] >= 1
    assert not await waiting(graph, config)
    assert [e for e in recorder.events if e[0] == "done"] == [
        ("done", "research"),
        ("done", "classify"),
        ("done", "validate"),
    ]
    run = await db_session.get(OrganizationResearch, uuid.UUID(out["research_id"]))
    assert run.status == "succeeded" and run.created_by_id == tenant.user.id


async def test_failed_classification_is_run_again_without_fetching(
    db_session, tenant, site_org, sessions, saver
):
    box = SimpleNamespace(down=True)
    good = classifier()

    def other(messages):
        if box.down:
            raise LLMUnavailable("model is down")
        return good(messages)

    fetcher = SiteFetcher(SAMPLE)
    deps = graph_deps(sessions, site_llm(SAMPLE, page_reply, other=other), fetcher=fetcher)
    # The model comes back before the classify node runs.
    recorder = Recorder(on={"classify": lambda: setattr(box, "down", False)})
    ctx = GraphContext(db_session, deps, tenant.a, observer=recorder)
    out = await build_research_graph(saver).ainvoke(start(site_org), config_for(ctx, thread()))

    assert out["classified"] is True
    run = await db_session.get(OrganizationResearch, uuid.UUID(out["research_id"]))
    await db_session.refresh(run)
    assert not any(w.startswith("Classification") for w in run.warnings)
    fetched = len(fetcher.fetched)
    assert fetched and fetched == len(set(fetcher.fetched))  # every page read once


async def test_thin_data_waits_for_review_then_researches_again(
    db_session, tenant, site_org, sessions, saver
):
    fetcher = SiteFetcher(SAMPLE, fail={"index": FetchError("http_error", "HTTP 500", "x", 500)})
    for name in SAMPLE.pages:
        fetcher.fail[name] = FetchError("http_error", "HTTP 500", "x", 500)
    deps = graph_deps(sessions, site_llm(SAMPLE, page_reply, other=classifier()), fetcher=fetcher)
    ctx = GraphContext(db_session, deps, tenant.a)
    graph = build_research_graph(saver)
    config = config_for(ctx, thread())
    await graph.ainvoke(start(site_org), config)

    (gate,) = await waiting(graph, config)
    assert gate.value["gate"] == "research_review"
    assert gate.value["reasons"][0].startswith("Research failed")
    snapshot = await graph.aget_state(config)
    assert snapshot.values["research_outcome"] == "insufficient"

    fetcher.fail.clear()  # the site is back
    out = await graph.ainvoke(Command(resume={"action": "retry"}), config)
    assert out["research_outcome"] == "sufficient" and not await waiting(graph, config)
    runs = await db_session.scalars(
        select(OrganizationResearch).where(OrganizationResearch.organization_id == site_org.id)
    )
    assert sorted(r.status for r in runs) == ["failed", "succeeded"]


async def test_low_confidence_can_continue_as_it_is(db_session, tenant, site_org, sessions, saver):
    deps = graph_deps(
        sessions,
        site_llm(SAMPLE, page_reply, other=classifier()),
        pipeline_min_research_confidence=0.99,
    )
    ctx = GraphContext(db_session, deps, tenant.a)
    graph = build_research_graph(saver)
    config = config_for(ctx, thread())
    await graph.ainvoke(start(site_org), config)
    (gate,) = await waiting(graph, config)
    assert "below 99%" in gate.value["reasons"][0]
    out = await graph.ainvoke(Command(resume={"action": "continue"}), config)
    assert out["research_review"] == "continue" and not await waiting(graph, config)


# --- 13C: builder subgraph -----------------------------------------------------------------------


async def gate_of(graph, config):
    found = await waiting(graph, config)
    assert len(found) == 1, found
    return found[0].value


async def test_builder_graph_stops_at_each_gate_and_uses_the_accepted_set(
    db_session, tenant, school, sessions, knowledge, saver
):
    llm = builder_llm(SCHOOL_REPLIES, n=200)
    deps = graph_deps(sessions, llm, knowledge=knowledge)
    ctx = GraphContext(db_session, deps, tenant.a, user_id=tenant.user.id)
    graph = build_builder_graph(saver)
    config = config_for(ctx, thread())
    await graph.ainvoke({**start(school), "stage_runs": {}}, config)

    gate = await gate_of(graph, config)
    assert gate["gate"] == "workflows" and gate["workflows"] == 3
    rejected = await db_session.scalar(
        select(OrganizationWorkflow).where(OrganizationWorkflow.name == "Admissions enquiries")
    )
    rejected.status = "rejected"
    await db_session.commit()
    llm.calls.clear()
    await graph.ainvoke(Command(resume={"action": "continue"}), config)

    # The rejected workflow is excluded downstream.
    prompt = next(c.messages[-1].content for c in llm.calls if "Daily attendance" in str(c))
    assert "Admissions enquiries" not in prompt
    findings = await db_session.scalars(select(WorkflowInefficiency))
    assert rejected.id not in {f.workflow_id for f in findings}

    gate = await gate_of(graph, config)
    assert gate["gate"] == "opportunities" and gate["opportunities"]
    await graph.ainvoke(Command(resume={"action": "continue"}), config)
    gate = await gate_of(graph, config)  # nothing accepted: asked again
    assert gate["gate"] == "opportunities" and gate["error"] == "Accept at least one opportunity."

    first = gate["opportunities"][0]["id"]
    await graph.ainvoke(Command(resume={"accept": [first]}), config)
    gate = await gate_of(graph, config)
    assert gate["gate"] == "proposal" and gate["proposal_id"]
    snapshot = await graph.aget_state(config)
    assert set(snapshot.values["stage_runs"]) == {
        "workflows",
        "inefficiencies",
        "opportunities",
        "blueprint",
        "automation",
        "impact",
        "proposal",
    }

    await graph.ainvoke(Command(resume={"approve": True}), config)
    found = await waiting(graph, config)
    if found:  # guardrail findings block approval until overridden with a reason
        assert "guardrail" in found[0].value["error"]
        proposal = await db_session.get(SolutionProposal, uuid.UUID(gate["proposal_id"]))
        lint = await builder_review.proposal_lint(db_session, proposal)
        for v in lint.violations:
            body = ProposalOverride(
                rule=v.rule, excerpt=v.excerpt, section=v.section, reason="Client asked for it."
            )
            await builder_review.override_violation(db_session, proposal, body, tenant.user)
        await db_session.commit()
        await graph.ainvoke(Command(resume={"approve": True}), config)
    assert not await waiting(graph, config)
    proposal = await db_session.get(SolutionProposal, uuid.UUID(gate["proposal_id"]))
    await db_session.refresh(proposal)
    assert proposal.status == "approved"


async def test_a_failed_stage_is_resumed_without_repeating_earlier_stages(
    db_session, tenant, school, sessions, knowledge, saver
):
    deps = graph_deps(sessions, builder_llm(SCHOOL_REPLIES), knowledge=knowledge)
    ctx = GraphContext(db_session, deps, tenant.a, user_id=tenant.user.id)
    graph = build_builder_graph(saver)
    config = config_for(ctx, thread())
    await graph.ainvoke({**start(school), "stage_runs": {}}, config)
    workflows_run = (await graph.aget_state(config)).values["stage_runs"]["workflows"]

    deps.llm = builder_llm({**SCHOOL_REPLIES, "inefficiencies": "not json at all"})
    with pytest.raises(Exception, match="Inefficiencies failed"):
        await graph.ainvoke(Command(resume={"action": "continue"}), config)
    snapshot = await graph.aget_state(config)
    assert snapshot.next == ("inefficiencies",)

    deps.llm = builder_llm(SCHOOL_REPLIES, n=100)
    await graph.ainvoke(None, config)  # retry: runs the failed node again
    values = (await graph.aget_state(config)).values
    assert values["stage_runs"]["workflows"] == workflows_run
    assert "inefficiencies" in values["stage_runs"] and "opportunities" in values["stage_runs"]
    assert (await gate_of(graph, config))["gate"] == "opportunities"


# --- 13E: pipeline runs and controls -------------------------------------------------------------


@pytest.fixture
def box(sessions, knowledge):
    """The providers the pipeline job uses; tests swap them."""
    return SimpleNamespace(
        deps=graph_deps(
            sessions,
            builder_llm(SCHOOL_REPLIES, n=200),
            knowledge=knowledge,
        )
    )


@pytest.fixture
def api(db_session, monkeypatch, box, sessions, saver):
    monkeypatch.setattr("app.services.jobs._enqueue_with_arq", no_queue)
    monkeypatch.setattr("app.jobs.pipeline_run.default_deps", lambda settings: box.deps)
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


class Pipeline:
    def __init__(self, client, db_session, headers):
        self.client, self.db, self.headers = client, db_session, headers

    async def start(self, org, expect=202, **body):
        resp = await self.client.post(
            f"/organizations/{org.id}/pipeline", headers=self.headers, json=body
        )
        assert resp.status_code == expect, resp.text
        return resp.json()

    async def work(self, run_id):
        """Run the run's queued job, as the worker would, and return the run."""
        run = await self.db.get(PipelineRun, uuid.UUID(str(run_id)), populate_existing=True)
        await process_job(self.db, run.job_id, 1)
        return await self.get(run_id)

    async def get(self, run_id):
        resp = await self.client.get(f"/pipeline/runs/{run_id}", headers=self.headers)
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def act(self, run_id, verb, expect=200, **body):
        resp = await self.client.post(
            f"/pipeline/runs/{run_id}/{verb}", headers=self.headers, json=body or None
        )
        assert resp.status_code == expect, resp.text
        return resp.json()


@pytest.fixture
def runs(client, db_session, tenant):
    return Pipeline(client, db_session, tenant.headers_a)


async def test_pipeline_run_stops_at_gates_and_records_history(runs, school):
    run = await runs.start(school)
    assert run["status"] == "queued" and run["options"]["campaign_id"] is None
    run = await runs.work(run["id"])
    # The school is already researched in the fixture, but the run researches it again; the
    # fake fetcher serves the sample site and the builder replies do not answer extraction, so
    # research fails and the run waits for a person.
    assert run["status"] == "waiting", run
    assert run["gate"]["gate"] == "research_review"
    nodes = [(e["node"], e["status"]) for e in run["history"]]
    assert ("research", "done") in nodes and ("research_review", "waiting") in nodes
    assert run["state"]["research_outcome"] == "insufficient"

    run = await runs.act(run["id"], "resume", action="continue")
    assert run["status"] == "queued"
    run = await runs.work(run["id"])
    assert run["status"] == "waiting" and run["gate"]["gate"] == "workflows"
    assert run["state"]["stage_runs"]["workflows"]


async def test_cancelling_a_queued_run_is_immediate_and_final(runs, school):
    run = await runs.start(school)
    run = await runs.act(run["id"], "cancel")
    assert run["status"] == "cancelled" and run["finished_at"]
    run = await runs.work(run["id"])  # the queued job finds it cancelled and does nothing
    assert run["status"] == "cancelled" and run["history"][-1]["status"] == "cancelled"
    await runs.act(run["id"], "retry", expect=409)
    await runs.act(run["id"], "cancel", expect=409)


async def test_cancel_before_the_next_node_while_running(
    runs, school, db_session, box, monkeypatch
):
    run = await runs.start(school)
    original = research_service.execute_research

    async def research_then_cancel(session, research, deps):
        done = await original(session, research, deps)
        # A person presses Cancel while research runs: the classify node never starts.
        row = await session.get(PipelineRun, uuid.UUID(run["id"]))
        row.control = "cancel"
        await session.commit()
        return done

    monkeypatch.setattr(research_service, "execute_research", research_then_cancel)
    run = await runs.work(run["id"])
    assert run["status"] == "cancelled", run
    nodes = [(e["node"], e["status"]) for e in run["history"]]
    assert ("research", "done") in nodes
    assert not any(node == "classify" for node, _ in nodes)


async def test_budget_exceeded_halts_with_a_clear_status(runs, school, db_session, box, tenant):
    db_session.add(
        AgentExecution(
            workspace_id=tenant.a, agent="x", status="succeeded", cost_usd=Decimal("5.0")
        )
    )
    await db_session.commit()
    box.deps.settings = box.deps.settings.model_copy(update={"workspace_daily_ai_budget": 1.0})
    run = await runs.start(school)
    run = await runs.work(run["id"])
    assert run["status"] == "budget_exceeded"
    assert "daily AI budget" in run["error"]
    assert run["history"][-1]["status"] == "budget_exceeded"
    # Raising the budget and retrying continues the run.
    box.deps.settings = box.deps.settings.model_copy(update={"workspace_daily_ai_budget": 100.0})
    run = await runs.act(run["id"], "retry")
    run = await runs.work(run["id"])
    assert run["status"] == "waiting"


async def test_pause_and_resume(runs, school):
    run = await runs.start(school)
    run = await runs.act(run["id"], "pause")
    assert run["status"] == "paused"
    run = await runs.work(run["id"])  # the queued job finds it paused and does nothing
    assert run["status"] == "paused" and not run["history"][:-1]
    run = await runs.act(run["id"], "retry")
    run = await runs.work(run["id"])
    assert run["status"] == "waiting"


async def test_restarts_are_idempotent(runs, school, db_session):
    run = await runs.start(school)
    run = await runs.work(run["id"])
    assert run["status"] == "waiting"
    researched = await db_session.scalar(
        select(OrganizationResearch.id).where(OrganizationResearch.organization_id == school.id)
    )
    # The same job runs again (a worker restart): nothing is repeated.
    row = await db_session.get(PipelineRun, uuid.UUID(run["id"]))
    row.status = "running"
    await db_session.commit()
    again = await pipeline_service.execute_run(
        db_session, row.workspace_id, row.id, {}, (await _deps(runs))
    )
    assert again["status"] == "waiting"
    rows = await db_session.scalars(
        select(OrganizationResearch.id).where(OrganizationResearch.organization_id == school.id)
    )
    assert list(rows) == [researched]


async def _deps(runs):
    from app.jobs import pipeline_run

    return pipeline_run.default_deps(get_settings())


async def test_concurrency_and_one_run_per_organization(runs, school, db_session, tenant):
    await runs.start(school)
    await runs.start(school, expect=409)
    others = [
        await researched_org(db_session, tenant.a, name=f"Org {n}", industry="education", claims=[])
        for n in range(2)
    ]
    await runs.start(others[0])  # two queued now: the limit
    resp = await runs.start(others[1], expect=409)
    assert resp["error"]["code"] == "too_many_runs"


async def test_runs_are_scoped_to_the_workspace(runs, school, client, tenant):
    run = await runs.start(school)
    resp = await client.get(f"/pipeline/runs/{run['id']}", headers=tenant.headers_b)
    assert resp.status_code == 404
    resp = await client.post(f"/pipeline/runs/{run['id']}/cancel", headers=tenant.headers_b)
    assert resp.status_code == 404
    listed = await client.get("/pipeline/runs", headers=tenant.headers_b)
    assert listed.json()["items"] == []
    resp = await client.post(
        f"/organizations/{school.id}/pipeline", headers=tenant.headers_b, json={}
    )
    assert resp.status_code == 404


async def test_monitor_redacts_contact_details(runs, school, db_session, tenant):
    run = await runs.start(school)
    db_session.add(
        AgentExecution(
            workspace_id=tenant.a,
            agent="outreach.first_touch",
            status="failed",
            entity_type="organization",
            entity_id=school.id,
            error="Bounced for principal@sunrise.example, call +91 98765 43210",
        )
    )
    await db_session.commit()
    detail = await runs.get(run["id"])
    (execution,) = detail["executions"]
    assert execution["error"] == "Bounced for [email], call [phone]"


# --- Existing product campaigns (Institute OS): no custom software builder ------------------------


async def product_campaign(db_session, org, *, target=True, status="active"):
    from app.models.campaign import Campaign, CampaignTarget

    campaign = Campaign(
        workspace_id=org.workspace_id,
        name="Institute OS",
        channel="email",
        product_key="institute_os",
        status=status,
    )
    db_session.add(campaign)
    await db_session.flush()
    if target:
        db_session.add(
            CampaignTarget(
                workspace_id=org.workspace_id, campaign_id=campaign.id, organization_id=org.id
            )
        )
    await db_session.commit()
    return campaign


async def test_product_campaign_run_goes_from_research_to_the_draft(
    runs, school, db_session, monkeypatch
):
    from app.graphs import pipeline as graph

    drafted = []

    async def draft_target(session, campaign, target, deps, *, user_id=None):
        drafted.append(target.organization_id)
        raise graph.AppError("stop", "Stopped by the test.", 409)

    monkeypatch.setattr(graph.outreach, "draft_target", draft_target)
    campaign = await product_campaign(db_session, school)
    run = await runs.start(school, campaign_id=str(campaign.id))
    run = await runs.work(run["id"])
    assert run["gate"]["gate"] == "research_review"
    run = await runs.act(run["id"], "resume", action="continue")
    run = await runs.work(run["id"])

    assert drafted == [school.id] and run["current_node"] == "outreach_draft"
    assert not run["state"].get("stage_runs")
    nodes = {e["node"] for e in run["history"]}
    assert not nodes & {"workflows", "opportunities", "blueprint", "proposal"}


async def test_product_prospects_get_no_custom_software(runs, client, school, db_session, tenant):
    campaign = await product_campaign(db_session, school)
    refused = await runs.start(school, expect=409)
    assert refused["error"]["code"] == "product_prospect"
    stage = await client.post(
        f"/organizations/{school.id}/builder/workflows", headers=tenant.headers_a
    )
    assert stage.status_code == 409 and "Institute OS" in stage.text
    overview = f"/organizations/{school.id}/builder"
    assert (await client.get(overview, headers=tenant.headers_a)).json()[
        "product"
    ] == "Institute OS"

    campaign.status = "archived"
    await db_session.commit()
    assert (await client.get(overview, headers=tenant.headers_a)).json()["product"] is None
    await runs.start(school)


async def test_a_skipped_target_is_checked_again_after_research(runs, school, db_session, tenant):
    from app.graphs.pipeline import outreach_draft
    from app.models.campaign import CampaignTarget
    from app.models.organization_contact import OrganizationContact

    campaign = await product_campaign(db_session, school)
    target = await db_session.scalar(
        select(CampaignTarget).where(CampaignTarget.campaign_id == campaign.id)
    )
    target.status = "skipped"
    db_session.add(
        OrganizationContact(
            workspace_id=school.workspace_id,
            organization_id=school.id,
            email="office@sunrise-school.example",
            source="research",
            is_publicly_listed=True,
        )
    )
    await db_session.commit()
    ctx = GraphContext(db_session, await _deps(runs), tenant.a, user_id=tenant.user.id)
    state = {**start(school), "campaign_id": str(campaign.id)}
    with pytest.raises(Exception, match="company name|Company name|LLM"):
        await outreach_draft(state, ctx)  # it got as far as writing the draft
    await db_session.refresh(target)
    assert target.status == "pending" and target.contact_id is not None
