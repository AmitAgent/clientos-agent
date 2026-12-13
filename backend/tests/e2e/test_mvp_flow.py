"""The MVP flow end to end (14D), offline with fakes, through the API and the job runner:

add an organization with a contact -> pipeline run: research the website -> builder (workflows,
opportunities, proposal approved) -> campaign target and first message -> the owner approves it ->
send (the email job, fake provider) -> the school replies (inbound email matched by In-Reply-To) ->
classification (interested) -> lead moves, intervention with a handover packet -> the owner is
notified in the app and by email.

Every model call is a fake answering by prompt; the fetcher serves the sample school site. The
second test shows the send never happens without approval.
"""

import json
import uuid
from dataclasses import replace
from datetime import timedelta
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.integrations.email.fake import FakeEmailProvider
from app.models.audit_log import AuditLog
from app.models.campaign import CampaignTarget
from app.models.communication import CommunicationChannel
from app.models.conversation import MessageClassification
from app.models.intervention import HandoverPacket, HumanIntervention
from app.models.lead import Lead
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.services import inbound_email, notify
from tests.db.test_builder_pipeline import add_capabilities, knowledge  # noqa: F401
from tests.db.test_orchestration import Pipeline, graph_deps, saver  # noqa: F401
from tests.db.test_outreach import (  # noqa: F401  fixtures and helpers
    DAYTIME,
    FIRST_TOUCH,
    api_app,
    client,
    fakes,
    jobs,
    sessions,
    tenant,
)
from tests.db.test_research_validation import classifier
from tests.helpers.builder import SCHOOL_REPLIES, agent_of, resolve
from tests.helpers.conversation import label, reply_text
from tests.helpers.orgs import load_org
from tests.helpers.research import site_llm

SAMPLE = load_org("sunrise_public_school")
CONVERSATION = {
    "classify": label("interested"),
    "summary": lambda text: {"summary": "They want to see the fee tool."},
    "reply": lambda text: {
        "answerable": False,
        "answer": "",
        "sources": [],
        "handover_reason": "interest",
    },
    "qualify": lambda text: {
        "escalate": True,
        "trigger": "interest",
        "urgency": "normal",
        "reason": "They asked for more.",
    },
    "handover": lambda text: {
        "summary": "The principal wants to see the fee tool.",
        "next_action": "Call the office and offer a demo.",
    },
}


def mvp_llm():
    """One fake for every agent: page extraction from the sample site, the classifier, the builder
    stages, the first touch and the conversation agents."""
    from tests.db.test_orchestration import page_reply

    classify = classifier()

    def other(messages):
        agent = agent_of(messages)
        prompt = messages[-1].content
        if agent == "first_touch":
            return json.dumps(FIRST_TOUCH)
        if agent in CONVERSATION:
            return json.dumps(CONVERSATION[agent](reply_text(prompt)))
        if agent in SCHOOL_REPLIES:
            reply = SCHOOL_REPLIES[agent]
            if callable(reply):
                reply = reply(messages)
            return reply if isinstance(reply, str) else json.dumps(resolve(reply, prompt))
        return classify(messages)

    return site_llm(SAMPLE, page_reply, other=other, calls=400)


@pytest.fixture
def world(db_session, monkeypatch, sessions, knowledge, saver, jobs):  # noqa: F811
    llm = mvp_llm()
    # The pipeline's own jobs (the email send) go to the recorded queue too.
    deps = replace(graph_deps(sessions, llm, knowledge=knowledge), enqueue=jobs)
    monkeypatch.setattr("app.jobs.pipeline_run.default_deps", lambda settings: deps)
    monkeypatch.setattr("app.services.agent_tracking.get_sessionmaker", lambda: sessions)
    monkeypatch.setattr("app.jobs.process_inbound.get_llm_client", lambda settings: llm)
    monkeypatch.setattr("app.jobs.process_inbound.knowledge_deps", lambda settings: knowledge)
    monkeypatch.setattr(get_settings(), "notify_email_provider", "fake")
    monkeypatch.setattr(notify, "now", lambda: DAYTIME)
    return llm


async def add_school(client, tenant, db_session, knowledge):  # noqa: F811
    await add_capabilities(db_session, tenant.ws_a, knowledge)
    resp = await client.post(
        "/organizations",
        headers=tenant.a,
        json={"name": SAMPLE.name, "website": SAMPLE.website, "city": "Patna", "country": "IN"},
    )
    assert resp.status_code == 201, resp.text
    org = await db_session.get(Organization, uuid.UUID(resp.json()["id"]))
    db_session.add(
        OrganizationContact(
            workspace_id=tenant.ws_a,
            organization_id=org.id,
            name="Mr Rao",
            role="Principal",
            email="office@sunrise.example.in",
            is_publicly_listed=True,
        )
    )
    db_session.add(
        CommunicationChannel(
            workspace_id=tenant.ws_a,
            kind="email",
            name="Email",
            provider="fake",
            sender_address="asha@acme.example",
            sender_name="Asha Verma",
            status="active",
        )
    )
    await db_session.commit()
    campaign = (
        await client.post(
            "/campaigns", headers=tenant.a, json={"name": "Schools in Patna", "channel": "email"}
        )
    ).json()
    resp = await client.post(
        f"/campaigns/{campaign['id']}/status", headers=tenant.a, json={"action": "activate"}
    )
    assert resp.status_code == 200, resp.text
    return org, campaign


async def to_draft_gate(runs, org, campaign, db_session):
    """Start a pipeline run and answer every gate up to the first message's approval."""
    run = await runs.start(org, campaign_id=campaign["id"])
    run = await runs.work(run["id"])
    assert run["status"] == "waiting", run
    seen = []
    for _ in range(8):
        gate = run["gate"]["gate"]
        seen.append(gate)
        if gate == "draft_approval":
            return run, seen
        if gate == "research_review":
            answer = {"action": "continue"}
        elif gate == "workflows":
            answer = {"action": "continue"}
        elif gate == "opportunities":
            answer = {"accept": [run["gate"]["opportunities"][0]["id"]]}
        elif gate == "proposal":
            answer = {"approve": True}
        else:
            raise AssertionError(f"unexpected gate {gate}: {run['gate']}")
        run = await runs.act(run["id"], "resume", **answer)
        run = await runs.work(run["id"])
        assert run["status"] == "waiting", run
    raise AssertionError(f"no draft gate after {seen}")


async def test_mvp_flow_from_new_organization_to_owner_notification(
    client, tenant, db_session, world, knowledge, jobs
):
    runs = Pipeline(client, db_session, tenant.a)
    org, campaign = await add_school(client, tenant, db_session, knowledge)

    # Research, builder and the first message, with the owner answering each review.
    run, gates = await to_draft_gate(runs, org, campaign, db_session)
    assert gates[0] != "research_review", "research of the sample site should be sufficient"
    assert {"workflows", "opportunities", "proposal", "draft_approval"} <= set(gates)
    assert run["state"]["research_status"] == "succeeded"
    draft_id = run["gate"]["draft_id"]
    draft = (await client.get(f"/drafts/{draft_id}", headers=tenant.a)).json()
    assert draft["status"] == "pending_approval"
    assert "Sunrise Public School" in draft["body"]

    # The owner approves; the run sends through dispatch, and the email job delivers it.
    resp = await client.post(f"/drafts/{draft_id}/approve", headers=tenant.a)
    assert resp.status_code == 200, resp.text
    # 15B: the approval and the campaign activation are in the audit log, once each.
    approvals = (
        await db_session.scalars(
            select(AuditLog).where(
                AuditLog.workspace_id == tenant.ws_a, AuditLog.action == "draft.approve"
            )
        )
    ).all()
    assert [a.target_id for a in approvals] == [draft_id]
    activations = await db_session.scalars(
        select(AuditLog).where(
            AuditLog.workspace_id == tenant.ws_a, AuditLog.action == "campaign.status"
        )
    )
    assert [a.details for a in activations] == [{"action": "activate"}]
    run = await runs.act(run["id"], "resume", action="continue")
    run = await runs.work(run["id"])
    assert run["status"] == "succeeded", run
    assert run["state"]["send_outcome"] in {"sent", "queued"}
    assert "succeeded" in await jobs.run(db_session)
    (sent,) = [m for m in FakeEmailProvider.sent if m.to == "office@sunrise.example.in"]
    assert "Fee receipts" in sent.subject

    # The school replies to that email.
    reply = EmailMessage()
    reply["From"] = "Mr Rao <office@sunrise.example.in>"
    reply["To"] = "asha@acme.example"
    reply["Subject"] = f"Re: {sent.subject}"
    reply["Message-ID"] = make_msgid(domain="sunrise.example.in")
    reply["In-Reply-To"] = sent.headers["Message-ID"]
    reply["Date"] = format_datetime(DAYTIME + timedelta(minutes=30))
    reply.set_content("Yes, this sounds useful. Please tell me more about the fee tool.")
    result = await inbound_email.ingest(db_session, reply.as_bytes(), "ses")
    await db_session.commit()
    await inbound_email.publish(result)  # as the webhook does: message.received
    assert result.log is not None and result.log.organization_id == org.id

    # The process_inbound job classifies, moves the lead and escalates; then the owner's email.
    outcomes = await jobs.run(db_session)
    outcomes += await jobs.run(db_session)
    assert outcomes and set(outcomes) == {"succeeded"}, outcomes
    label_row = await db_session.scalar(
        select(MessageClassification).where(
            MessageClassification.communication_log_id == result.log.id
        )
    )
    assert label_row.label == "interested"
    lead = await db_session.scalar(select(Lead).where(Lead.organization_id == org.id))
    await db_session.refresh(lead)
    assert lead.stage in {"interested", "human_intervention"}
    intervention = await db_session.scalar(
        select(HumanIntervention).where(
            HumanIntervention.organization_id == org.id, HumanIntervention.reason == "interest"
        )
    )
    assert intervention is not None and intervention.status == "open"
    packet = await db_session.scalar(
        select(HandoverPacket).where(HandoverPacket.intervention_id == intervention.id)
    )
    assert packet is not None
    note = await db_session.scalar(
        select(Notification).where(Notification.intervention_id == intervention.id)
    )
    assert note is not None and note.user_id == tenant.user.id
    assert any(
        m.to == "owner@example.com" and intervention.title in m.text for m in FakeEmailProvider.sent
    )

    # The lead timeline and the communication history tell the same story.
    activities = (await client.get(f"/leads/{lead.id}/activities", headers=tenant.a)).json()
    stages = [a.get("to_stage") for a in activities if a.get("to_stage")]
    assert "contacted" in stages and "interested" in stages
    history = (
        await client.get(f"/organizations/{org.id}/communications", headers=tenant.a)
    ).json()["items"]
    directions = sorted(m["direction"] for m in history)
    assert directions == ["inbound", "outbound"]
    target = await db_session.scalar(
        select(CampaignTarget).where(CampaignTarget.organization_id == org.id)
    )
    await db_session.refresh(target)
    assert target.status == "replied"

    # The overview counts it.
    overview = (await client.get("/overview", headers=tenant.a)).json()
    assert overview["contacted"] == 1 and overview["replies"] == 1
    open_count = len(
        list(
            await db_session.scalars(
                select(HumanIntervention).where(
                    HumanIntervention.organization_id == org.id, HumanIntervention.status == "open"
                )
            )
        )
    )
    assert overview["needs_you"]["interventions"] == open_count >= 1


async def test_without_approval_nothing_is_sent(client, tenant, db_session, world, knowledge, jobs):
    runs = Pipeline(client, db_session, tenant.a)
    org, campaign = await add_school(client, tenant, db_session, knowledge)
    run, _ = await to_draft_gate(runs, org, campaign, db_session)

    # Continue without approving: the run asks again and nothing leaves.
    run = await runs.act(run["id"], "resume", action="continue")
    run = await runs.work(run["id"])
    assert run["status"] == "waiting" and run["gate"]["gate"] == "draft_approval"
    assert "approve" in (run["gate"]["error"] or "").lower()
    await jobs.run(db_session)
    assert not [m for m in FakeEmailProvider.sent if m.to == "office@sunrise.example.in"]
