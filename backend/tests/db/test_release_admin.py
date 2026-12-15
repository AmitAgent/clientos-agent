"""MVP integration (14A-14C): the overview metrics, settings and integrations, and agent
management."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from app.core.agent_overrides import current
from app.core.config import get_settings
from app.integrations.email.fake import FakeEmailProvider
from app.integrations.llm.base import Message
from app.integrations.llm.fake import FakeLLMClient
from app.jobs.registry import _HANDLERS, JobContext
from app.jobs.runner import process_job
from app.models.agent_execution import AgentExecution
from app.models.communication import CommunicationLog
from app.models.demo import Demo
from app.models.intervention import HumanIntervention
from app.models.job import Job
from app.models.lead import Lead
from app.models.message_draft import MessageDraft
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.services import agent_config, communications
from app.services.agent_tracking import AgentDisabled, track_execution
from app.services.send_policy import evaluate_send
from tests.db.test_outreach import (  # noqa: F401  fixtures and helpers
    DAYTIME,
    api_app,
    channel,
    client,
    fakes,
    org_with_contact,
    ready,
    sessions,
    tenant,
)
from tests.helpers.mailpit import mailpit_search

# --- 14A: overview -------------------------------------------------------------------------------


async def outbound(db_session, org, contact, status, days_ago=1):
    return await communications.record_message(
        db_session,
        org,
        channel="email",
        direction="outbound",
        body="Hello",
        contact=contact,
        address=contact.email,
        status=status,
        occurred_at=datetime.now(UTC) - timedelta(days=days_ago),
    )


async def seed(db_session, ws):
    """Five organizations (one archived, one merged), two researched, three contacted."""
    orgs = []
    for n in range(5):
        org, person = await org_with_contact(db_session, ws, name=f"School {n} Patna")
        orgs.append((org, person))
    orgs[3][0].archived_at = datetime.now(UTC)
    orgs[4][0].merged_into_id = orgs[0][0].id
    for org, _ in orgs[:2]:
        db_session.add(
            OrganizationProfile(
                workspace_id=ws, organization_id=org.id, last_researched_at=datetime.now(UTC)
            )
        )
    (a, pa), (b, pb), (c, pc) = orgs[0], orgs[1], orgs[2]
    await outbound(db_session, a, pa, "delivered")
    await outbound(db_session, a, pa, "read", days_ago=2)
    await outbound(db_session, b, pb, "bounced")
    await outbound(db_session, c, pc, "sent")
    await outbound(db_session, c, pc, "queued")  # has not left: not counted
    await communications.record_message(
        db_session,
        a,
        channel="email",
        direction="inbound",
        body="Tell me more",
        contact=pa,
        address=pa.email,
        occurred_at=datetime.now(UTC),
    )
    for org, stage in ((a, "interested"), (b, "contacted"), (c, "demo_scheduled")):
        db_session.add(Lead(workspace_id=ws, organization_id=org.id, stage=stage))
    await db_session.flush()
    lead_c = await db_session.scalar(select(Lead).where(Lead.organization_id == c.id))
    db_session.add(
        Demo(
            workspace_id=ws,
            organization_id=c.id,
            lead_id=lead_c.id,
            scheduled_at=datetime.now(UTC) + timedelta(days=2),
            duration_minutes=30,
            mode="video",
        )
    )
    db_session.add(
        HumanIntervention(
            workspace_id=ws,
            organization_id=a.id,
            reason="interest",
            urgency="normal",
            title="Interested",
            detail="They want to know more.",
        )
    )
    db_session.add(
        MessageDraft(
            workspace_id=ws,
            organization_id=a.id,
            contact_id=pa.id,
            channel="email",
            body="Hi",
            status="pending_approval",
        )
    )
    await db_session.commit()


async def test_overview_numbers_match_the_database(client, tenant, db_session):
    await seed(db_session, tenant.ws_a)
    resp = await client.get("/overview", headers=tenant.a)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["organizations"] == 3
    assert body["researched"] == 2
    assert body["contacted"] == 3
    messages = body["messages"]
    assert (messages["sent"], messages["delivered"], messages["bounced"]) == (4, 2, 1)
    assert messages["delivery_rate"] == 0.5 and messages["bounce_rate"] == 0.25
    assert body["replies"] == 1 and body["organizations_replied"] == 1
    assert body["interested"] == 2  # interested and demo scheduled
    assert body["demos"] == {"total": 1, "upcoming": 1}
    assert body["needs_you"] == {"interventions": 1, "drafts": 1, "pipeline_runs": 0}
    funnel = {f["stage"]: f["count"] for f in body["funnel"]}
    assert funnel["interested"] == 1 and funnel["contacted"] == 1
    assert sum(d["sent"] for d in body["activity"]) == 4 and len(body["activity"]) == 14

    # Cross-check two numbers against direct queries.
    sent = await db_session.scalar(
        select(func.count())
        .select_from(CommunicationLog)
        .where(
            CommunicationLog.workspace_id == tenant.ws_a,
            CommunicationLog.direction == "outbound",
            CommunicationLog.status != "queued",
        )
    )
    assert messages["sent"] == sent
    live = await db_session.scalar(
        select(func.count())
        .select_from(Organization)
        .where(
            Organization.workspace_id == tenant.ws_a,
            Organization.archived_at.is_(None),
            Organization.merged_into_id.is_(None),
        )
    )
    assert body["organizations"] == live


async def test_overview_of_an_empty_workspace(client, tenant, db_session):
    await seed(db_session, tenant.ws_a)
    body = (await client.get("/overview", headers=tenant.b)).json()
    assert body["organizations"] == 0 and body["messages"]["sent"] == 0
    assert body["messages"]["delivery_rate"] is None  # no division by zero
    assert all(f["count"] == 0 for f in body["funnel"])


# --- 14B: settings and integrations --------------------------------------------------------------

SECRETS = {
    "groq_api_key": "gsk-very-secret-groq-key",
    "tavily_api_key": "tvly-very-secret",
    "google_places_api_key": "AIza-very-secret",
    "whatsapp_access_token": "EAAG-very-secret",
    "whatsapp_app_secret": "app-very-secret",
    "smtp_password": "smtp-very-secret",
}


@pytest.fixture
def with_secrets(monkeypatch):
    settings = get_settings()
    for name, value in SECRETS.items():
        monkeypatch.setattr(settings, name, SecretStr(value))
    monkeypatch.setattr(settings, "llm_provider", "groq")
    return settings


async def test_integration_status_never_includes_secrets(client, tenant, db_session, with_secrets):
    await channel(db_session, tenant.ws_a)
    resp = await client.get("/settings/integrations", headers=tenant.a)
    assert resp.status_code == 200
    text = resp.text
    for value in [*SECRETS.values(), with_secrets.jwt_secret]:
        assert value not in text
    items = {i["key"]: i for i in resp.json()["items"]}
    assert items["llm"]["configured"] is True and items["llm"]["details"]["api_key_set"] is True
    assert items["email"]["configured"] is True
    assert items["email"]["details"]["channels"][0]["sender_address"] == "asha@acme.example"
    assert items["database"]["last_test"] is None


async def test_integration_tests_store_their_result(client, tenant, monkeypatch, with_secrets):
    def broken(settings):
        raise RuntimeError(f"bad key {SECRETS['groq_api_key']}")

    monkeypatch.setattr("app.services.workspace_settings.get_llm_client", broken)
    resp = await client.post("/settings/integrations/database/test", headers=tenant.a)
    assert resp.json()["ok"] is True
    resp = await client.post("/settings/integrations/llm/test", headers=tenant.a)
    result = resp.json()
    assert result["ok"] is False and SECRETS["groq_api_key"] not in result["message"]
    assert "[secret]" in result["message"]
    items = {
        i["key"]: i
        for i in (await client.get("/settings/integrations", headers=tenant.a)).json()["items"]
    }
    assert items["database"]["last_test"]["ok"] is True
    assert items["llm"]["last_test"]["ok"] is False
    resp = await client.post("/settings/integrations/whatsapp/test", headers=tenant.a)
    assert resp.status_code == 404


async def test_llm_test_makes_one_tiny_call(client, tenant, monkeypatch):
    fake = FakeLLMClient(["OK"])
    monkeypatch.setattr("app.services.workspace_settings.get_llm_client", lambda s: fake)
    result = (await client.post("/settings/integrations/llm/test", headers=tenant.a)).json()
    assert result["ok"] is True and len(fake.calls) == 1


async def test_test_email_goes_to_the_owner(client, tenant, monkeypatch):
    monkeypatch.setattr(get_settings(), "notify_email_provider", "fake")
    resp = await client.post("/settings/test-email", headers=tenant.a, json={})
    assert resp.status_code == 200 and resp.json()["ok"] is True, resp.text
    (sent,) = FakeEmailProvider.sent
    assert sent.to == "owner@example.com" and sent.subject == resp.json()["subject"]
    resp = await client.post(
        "/settings/test-email", headers=tenant.a, json={"to": "someone@else.example"}
    )
    assert resp.status_code == 422


async def test_policy_edits_apply_to_the_send_policy(client, tenant, db_session, ready):
    values = get_settings()
    assert [
        r.rule
        for r in (await evaluate_send(db_session, ready.draft, values, now=DAYTIME)).rules
        if not r.ok
    ] == []

    # 11:30 in India; quiet hours from 11 to 13 make DAYTIME quiet.
    resp = await client.put(
        "/settings/policy",
        headers=tenant.a,
        json={"send_quiet_start_hour": 11, "send_quiet_end_hour": 13},
    )
    assert resp.status_code == 200, resp.text
    fields = {f["key"]: f for f in resp.json()["fields"]}
    assert fields["send_quiet_start_hour"]["value"] == 11
    assert fields["send_quiet_start_hour"]["overridden"] is True
    result = await evaluate_send(db_session, ready.draft, values, now=DAYTIME)
    assert [r.rule for r in result.rules if not r.ok] == ["quiet_hours"]

    # null returns to the default; other workspaces are not affected.
    await client.put(
        "/settings/policy",
        headers=tenant.a,
        json={"send_quiet_start_hour": None, "send_quiet_end_hour": None},
    )
    result = await evaluate_send(db_session, ready.draft, values, now=DAYTIME)
    assert [r.rule for r in result.rules if not r.ok] == []
    other = (await client.get("/settings/policy", headers=tenant.b)).json()
    assert not any(f["overridden"] for f in other["fields"])


async def test_test_email_arrives_in_mailpit(client, tenant, monkeypatch):
    """The test email through SMTP reaches Mailpit (make infra-up; CI runs Mailpit)."""
    monkeypatch.setattr(get_settings(), "notify_email_provider", "smtp")
    resp = await client.post("/settings/test-email", headers=tenant.a, json={})
    assert resp.json()["ok"] is True, resp.text
    (found,) = await mailpit_search(get_settings(), resp.json()["subject"])
    assert found["To"][0]["Address"] == "owner@example.com"


@pytest.mark.parametrize(
    "body",
    [
        {"send_daily_cap": 0},
        {"send_quiet_start_hour": 24},
        {"send_timezone": "Mars/Olympus"},
        {"require_approval": False},
        {"send_daily_cap": "many"},
    ],
)
async def test_policy_rejects_bad_values(client, tenant, body):
    resp = await client.put("/settings/policy", headers=tenant.a, json=body)
    assert resp.status_code == 422, resp.text


# --- 14C: agent management -----------------------------------------------------------------------


async def test_all_thirteen_agents_are_listed_and_defaults_seeded(client, tenant, db_session):
    resp = await client.get("/agents", headers=tenant.a)
    items = resp.json()["items"]
    assert len(items) == 13
    unavailable = {i["key"] for i in items if not i["available"]}
    assert unavailable == {"voice_conversation"}  # client success is built (18G)
    research = next(i for i in items if i["key"] == "organization_research")
    assert research["enabled"] is True and research["prompts"][0]["versions"] == [1]
    from app.models.agent_configuration import AgentConfiguration

    seeded = await db_session.scalar(
        select(func.count())
        .select_from(AgentConfiguration)
        .where(AgentConfiguration.workspace_id == tenant.ws_a)
    )
    assert seeded == 12  # every built agent
    resp = await client.patch(
        "/agents/voice_conversation", headers=tenant.a, json={"enabled": True}
    )
    assert resp.status_code == 409


async def test_agent_updates_are_validated(client, tenant):
    resp = await client.patch(
        "/agents/outreach", headers=tenant.a, json={"prompt_versions": {"outreach_first_touch": 9}}
    )
    assert resp.status_code == 422
    resp = await client.patch(
        "/agents/outreach", headers=tenant.a, json={"prompt_versions": {"proposal": 1}}
    )
    assert resp.status_code == 422
    resp = await client.patch(
        "/agents/workload_impact", headers=tenant.a, json={"model_tier": "smart"}
    )
    assert resp.status_code == 422  # no model to pick
    resp = await client.patch(
        "/agents/outreach",
        headers=tenant.a,
        json={
            "model_tier": "smart",
            "temperature": 0.7,
            "prompt_versions": {"outreach_first_touch": 1},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["model_tier"] == "smart" and body["temperature"] == 0.7
    assert body["prompts"][0]["pinned"] == 1
    body = (
        await client.patch("/agents/outreach", headers=tenant.a, json={"clear_model_tier": True})
    ).json()
    assert body["model_tier"] is None


@pytest.fixture
def probe(sessions):
    """A job that runs one tracked model call as the outreach agent."""
    calls = []

    async def handler(ctx: JobContext, payload):
        llm = FakeLLMClient(["ok"])
        async with track_execution(
            ctx.job.workspace_id, "outreach.first_touch", session_factory=sessions
        ) as run:
            await run.llm(llm).generate(
                [Message(role="user", content="Hi")], tier="fast", temperature=0.2
            )
        calls.extend(llm.calls)
        return {}

    _HANDLERS["test_probe"] = handler
    yield calls
    _HANDLERS.pop("test_probe", None)


async def run_probe(db_session, tenant, sessions):
    job = Job(workspace_id=tenant.ws_a, type="test_probe", payload={}, max_tries=1)
    db_session.add(job)
    await db_session.commit()
    await process_job(db_session, job.id, 1)
    await db_session.refresh(job)
    return job


async def test_disabling_an_agent_stops_its_jobs_with_a_clear_error(
    client, tenant, db_session, sessions, probe
):
    await client.patch("/agents/outreach", headers=tenant.a, json={"enabled": False})
    job = await run_probe(db_session, tenant, sessions)
    assert job.status == "failed"
    assert "Outreach Agent is turned off in Agent Management" in job.error
    assert probe == []  # no model call


async def test_a_disabled_agent_is_recorded_as_blocked(db_session, tenant, sessions):
    db_session.add(
        agent_config.AgentConfiguration(workspace_id=tenant.ws_a, agent="outreach", enabled=False)
    )
    await db_session.commit()
    async with agent_config.active(db_session, tenant.ws_a):
        with pytest.raises(AgentDisabled):
            async with track_execution(
                tenant.ws_a, "outreach.first_touch", session_factory=sessions
            ):
                pass
        # Other agents are not affected.
        async with track_execution(tenant.ws_a, "conversation.classify", session_factory=sessions):
            pass
    rows = {
        r.agent: r
        for r in await db_session.scalars(
            select(AgentExecution).where(AgentExecution.workspace_id == tenant.ws_a)
        )
    }
    blocked = rows["outreach.first_touch"]
    assert blocked.status == "blocked" and blocked.error_type == "AgentDisabled"
    assert rows["conversation.classify"].status == "succeeded"


async def test_model_tier_change_takes_effect_on_the_next_run(
    client, tenant, db_session, sessions, probe
):
    await run_probe(db_session, tenant, sessions)
    assert probe[-1].tier == "fast" and probe[-1].temperature == 0.2
    await client.patch(
        "/agents/outreach", headers=tenant.a, json={"model_tier": "smart", "temperature": 0.9}
    )
    await run_probe(db_session, tenant, sessions)
    assert probe[-1].tier == "smart" and probe[-1].temperature == 0.9
    assert current.get() is None  # the configuration only applies inside a job


async def test_pinned_prompt_versions_are_loaded(db_session, tenant, monkeypatch):
    from app.core import prompts

    asked = []
    registry = prompts.default_registry()
    original = registry.get

    def spy(name, version):
        asked.append((name, version))
        return original(name, 1)

    monkeypatch.setattr(registry, "get", spy)
    db_session.add(
        agent_config.AgentConfiguration(
            workspace_id=tenant.ws_a, agent="outreach", prompt_versions={"outreach_first_touch": 2}
        )
    )
    await db_session.commit()
    async with agent_config.active(db_session, tenant.ws_a):
        prompts.get_prompt("outreach_first_touch", 1)
        prompts.get_prompt("proposal", 1)
    prompts.get_prompt("outreach_first_touch", 1)
    assert asked == [("outreach_first_touch", 2), ("proposal", 1), ("outreach_first_touch", 1)]


async def test_disabled_research_fails_the_run_with_the_reason(db_session, tenant, sessions):
    from app.models.organization_research import OrganizationResearch
    from app.services.research import ResearchDeps, execute_research
    from tests.helpers.orgs import load_org
    from tests.helpers.research import SiteFetcher

    sample = load_org("sunrise_public_school")
    org = Organization(
        workspace_id=tenant.ws_a,
        name=sample.name,
        normalized_name="sunrise public school",
        website=sample.website,
        normalized_domain="sunrise-school.example",
    )
    db_session.add(org)
    db_session.add(
        agent_config.AgentConfiguration(
            workspace_id=tenant.ws_a, agent="organization_research", enabled=False
        )
    )
    await db_session.flush()
    run = OrganizationResearch(workspace_id=tenant.ws_a, organization_id=org.id)
    db_session.add(run)
    await db_session.commit()
    llm = FakeLLMClient([json.dumps({})] * 5)
    deps = ResearchDeps(
        settings=get_settings(),
        llm=llm,
        fetcher=SiteFetcher(sample),
        search=None,
        session_factory=sessions,
    )
    async with agent_config.active(db_session, tenant.ws_a):
        run = await execute_research(db_session, run, deps)
    assert run.status == "failed"
    assert "Organization Research Agent is turned off" in run.error
    assert llm.calls == []
