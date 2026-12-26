"""Outreach foundation (8A-8G) through the API and the services: suppression and consent, the
message store, campaigns and eligibility, drafts and approval, the send policy and dispatch."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.integrations.channels.fake import FakeSender
from app.integrations.email.fake import FakeEmailProvider
from app.integrations.llm.fake import FakeLLMClient
from app.main import create_app
from app.models.campaign import Campaign, CampaignTarget
from app.models.communication import CommunicationChannel, ConversationSession
from app.models.lead import Lead
from app.models.message_draft import MessageDraft, SendDecision
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.services import communications, consent, dispatch, outreach
from app.services.auth import create_user
from app.services.outreach import OutreachDeps
from app.services.products import INSTITUTE_OS
from app.services.proposal_export import Branding
from app.services.security import create_access_token
from app.services.send_policy import evaluate_send
from app.services.tenancy import create_workspace
from tests.helpers.builder import agent_of
from tests.helpers.email import RecordedQueue

PASSWORD = "correct horse battery"
# 11:30 in India: inside the default campaign window (10-18) and outside quiet hours.
DAYTIME = datetime(2026, 12, 14, 6, 0, tzinfo=UTC)
NIGHT = datetime(2026, 12, 14, 17, 0, tzinfo=UTC)  # 22:30 in India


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
async def tenant(db_session):
    user = await create_user(db_session, "owner@example.com", PASSWORD, "Asha Verma")
    ws_a = await create_workspace(db_session, "A", user)
    ws_b = await create_workspace(db_session, "B", user)
    token = create_access_token(user.id, get_settings())

    def headers(workspace):
        return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace.id)}

    return SimpleNamespace(a=headers(ws_a), b=headers(ws_b), ws_a=ws_a.id, ws_b=ws_b.id, user=user)


@pytest.fixture
def sessions(db_session):
    def factory():
        return AsyncSession(
            bind=db_session.bind, join_transaction_mode="create_savepoint", expire_on_commit=False
        )

    return factory


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeSender.reset()
    FakeEmailProvider.reset()
    monkeypatch.setattr(dispatch, "clock", lambda: DAYTIME)
    monkeypatch.setattr(get_settings(), "allowed_recipients", "@example.in")

    async def branding(session, workspace_id):
        return Branding(company="Acme Software", contact=["Call +91 98765 43210"])

    monkeypatch.setattr(outreach, "company_branding", branding)
    yield
    FakeSender.reset()
    FakeEmailProvider.reset()


@pytest.fixture
def jobs(monkeypatch):
    queue = RecordedQueue()
    monkeypatch.setattr("app.services.jobs._enqueue_with_arq", queue)
    return queue


async def org_with_contact(db_session, workspace_id, name="Sunrise Public School", **contact):
    org = Organization(
        workspace_id=workspace_id, name=name, normalized_name=name.lower(), city="Patna"
    )
    db_session.add(org)
    await db_session.flush()
    values = {
        "name": "Mr Rao",
        "role": "Principal",
        "email": f"office@{name.split()[0].lower()}.example.in",
        "phone": "+919876543210",
        "is_publicly_listed": True,
    }
    values.update(contact)
    person = OrganizationContact(workspace_id=workspace_id, organization_id=org.id, **values)
    db_session.add(person)
    await db_session.commit()
    return org, person


async def channel(db_session, workspace_id, kind="email", provider="fake", status="active"):
    row = CommunicationChannel(
        workspace_id=workspace_id,
        kind=kind,
        name=f"{kind} sender",
        provider=provider,
        sender_address="asha@acme.example",
        sender_name="Asha Verma",
        status=status,
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def check(client, headers, org_id, channel_name, contact_id=None):
    body = {"organization_id": str(org_id), "channel": channel_name}
    if contact_id:
        body["contact_id"] = str(contact_id)
    resp = await client.post("/suppressions/check", json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def suppress(client, headers, status=201, **body):
    resp = await client.post(
        "/suppressions", json={"reason": "Asked us to stop", **body}, headers=headers
    )
    assert resp.status_code == status, resp.text
    return resp.json()


# --- 8A: suppression and consent ----------------------------------------------------------------


async def test_suppressed_email_blocks_that_address_and_organization_rules_block_all(
    client, tenant, db_session
):
    org, person = await org_with_contact(db_session, tenant.ws_a)
    other = OrganizationContact(
        workspace_id=tenant.ws_a,
        organization_id=org.id,
        name="Ms Sen",
        email="accounts@sunrise.example.in",
        is_publicly_listed=True,
    )
    db_session.add(other)
    await db_session.commit()
    assert (await check(client, tenant.a, org.id, "email", person.id))["allowed"]

    await suppress(client, tenant.a, identifier_type="email", value=" Office@Sunrise.Example.in ")
    blocked = await check(client, tenant.a, org.id, "email", person.id)
    assert not blocked["allowed"]
    assert [b["code"] for b in blocked["blocks"]] == ["email_suppressed"]
    assert (await check(client, tenant.a, org.id, "email", other.id))["allowed"]
    best = await check(client, tenant.a, org.id, "email")
    assert best["allowed"] and best["contact_id"] == str(other.id)

    await suppress(
        client,
        tenant.a,
        identifier_type="organization",
        value=str(org.id),
        reason="Principal asked for no contact",
    )
    for contact_id in (person.id, other.id):
        for kind in ("email", "whatsapp"):
            decision = await check(client, tenant.a, org.id, kind, contact_id)
            assert "organization_suppressed" in [b["code"] for b in decision["blocks"]]


async def test_phone_formats_normalize_to_one_value(client, tenant, db_session):
    org, person = await org_with_contact(db_session, tenant.ws_a, whatsapp_opt_in=True)
    first = await suppress(
        client, tenant.a, identifier_type="phone", value="+91 98765 43210", channel="whatsapp"
    )
    again = await suppress(
        client, tenant.a, identifier_type="phone", value="098765-43210", channel="whatsapp"
    )
    assert first["value"] == "+919876543210" and again["id"] == first["id"]
    decision = await check(client, tenant.a, org.id, "whatsapp", person.id)
    assert [b["code"] for b in decision["blocks"]] == ["phone_suppressed"]
    assert (await check(client, tenant.a, org.id, "email", person.id))["allowed"]  # channel only


async def test_domain_and_lead_do_not_contact_block(client, tenant, db_session):
    org, person = await org_with_contact(db_session, tenant.ws_a)
    await suppress(client, tenant.a, identifier_type="domain", value="@sunrise.example.in")
    assert "domain_suppressed" in [
        b["code"] for b in (await check(client, tenant.a, org.id, "email", person.id))["blocks"]
    ]
    clinic, doctor = await org_with_contact(db_session, tenant.ws_a, name="Lotus Clinic")
    db_session.add(
        Lead(
            workspace_id=tenant.ws_a,
            organization_id=clinic.id,
            stage="do_not_contact",
            stage_reason="Opted out by phone",
        )
    )
    await db_session.commit()
    decision = await check(client, tenant.a, clinic.id, "email", doctor.id)
    assert [b["code"] for b in decision["blocks"]] == ["lead_do_not_contact"]


async def test_consent_rules_per_channel(db_session, tenant):
    org, person = await org_with_contact(db_session, tenant.ws_a, is_publicly_listed=False)
    codes = lambda d: [b.code for b in d.blocks]  # noqa: E731
    assert codes(await consent.can_contact(db_session, org, person, "email")) == [
        "no_consent_basis"
    ]
    assert codes(await consent.can_contact(db_session, org, person, "whatsapp")) == [
        "opt_in_required"
    ]
    person.consent_basis = "legitimate_interest"
    assert (await consent.can_contact(db_session, org, person, "email")).allowed
    assert not (await consent.can_contact(db_session, org, person, "whatsapp")).allowed
    person.whatsapp_opt_in = True
    assert (await consent.can_contact(db_session, org, person, "whatsapp")).allowed
    person.email_opt_in = False
    assert codes(await consent.can_contact(db_session, org, person, "email")) == ["opted_out"]
    person.email = None
    assert "no_address" in codes(await consent.can_contact(db_session, org, person, "email"))


async def test_removing_a_suppression_needs_a_reason_and_keeps_history(client, tenant, db_session):
    org, person = await org_with_contact(db_session, tenant.ws_a)
    record = await suppress(
        client, tenant.a, identifier_type="email", value="office@sunrise.example.in"
    )
    resp = await client.post(
        f"/suppressions/{record['id']}/remove", json={"reason": "x"}, headers=tenant.a
    )
    assert resp.status_code == 422
    resp = await client.post(
        f"/suppressions/{record['id']}/remove",
        json={"reason": "They asked to hear from us again"},
        headers=tenant.a,
    )
    assert resp.status_code == 200
    removed = resp.json()
    assert removed["removed_by_id"] == str(tenant.user.id) and removed["removed_at"]
    assert (await check(client, tenant.a, org.id, "email", person.id))["allowed"]
    listed = (
        await client.get("/suppressions", params={"include_removed": "true"}, headers=tenant.a)
    ).json()
    assert listed["total"] == 1
    assert (await client.get("/suppressions", headers=tenant.a)).json()["total"] == 0
    # Another workspace sees none of it.
    assert (await client.get(f"/suppressions/{record['id']}", headers=tenant.b)).status_code == 404


# --- 8B: communication store --------------------------------------------------------------------


async def test_duplicate_provider_message_id_is_rejected(db_session, tenant):
    org, person = await org_with_contact(db_session, tenant.ws_a)
    await communications.record_message(
        db_session,
        org,
        channel="email",
        direction="inbound",
        body="Hi",
        contact=person,
        provider_message_id="m-1",
    )
    with pytest.raises(communications.DuplicateMessage):
        await communications.record_message(
            db_session,
            org,
            channel="email",
            direction="inbound",
            body="Hi again",
            contact=person,
            provider_message_id="m-1",
        )
    # The same id on another channel is a different message.
    await communications.record_message(
        db_session,
        org,
        channel="whatsapp",
        direction="inbound",
        body="Hi",
        contact=person,
        provider_message_id="m-1",
    )
    await db_session.commit()


async def test_timeline_merges_channels_in_time_order(client, tenant, db_session):
    org, person = await org_with_contact(db_session, tenant.ws_a)
    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    for minutes, kind, direction in (
        (0, "email", "outbound"),
        (30, "whatsapp", "inbound"),
        (10, "email", "inbound"),
    ):
        await communications.record_message(
            db_session,
            org,
            channel=kind,
            direction=direction,
            body=f"{kind} {minutes}",
            contact=person,
            occurred_at=base + timedelta(minutes=minutes),
        )
    await db_session.commit()
    resp = await client.get(f"/organizations/{org.id}/communications", headers=tenant.a)
    assert resp.status_code == 200
    page = resp.json()
    assert [i["body"] for i in page["items"]] == ["whatsapp 30", "email 10", "email 0"]
    assert len({i["session_id"] for i in page["items"]}) == 1  # one conversation
    only = await client.get(
        f"/organizations/{org.id}/communications", params={"channel": "email"}, headers=tenant.a
    )
    assert only.json()["total"] == 2


# --- 8C: campaigns ------------------------------------------------------------------------------


async def create_campaign(client, headers, **body):
    resp = await client.post(
        "/campaigns",
        json={"name": "Schools December", "channel": "email", **body},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_suppressed_organization_is_skipped_and_duplicates_rejected(
    client, tenant, db_session
):
    school, _ = await org_with_contact(db_session, tenant.ws_a)
    clinic, _ = await org_with_contact(db_session, tenant.ws_a, name="Lotus Clinic")
    await suppress(client, tenant.a, identifier_type="organization", value=str(clinic.id))
    campaign = await create_campaign(client, tenant.a)

    resp = await client.post(
        f"/campaigns/{campaign['id']}/targets",
        json={"organization_ids": [str(school.id), str(clinic.id)]},
        headers=tenant.a,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() | {"already_in_campaign": [], "unknown": []} == {
        "added": 2,
        "eligible": 1,
        "skipped": 1,
        "already_in_campaign": [],
        "unknown": [],
    }
    targets = (await client.get(f"/campaigns/{campaign['id']}/targets", headers=tenant.a)).json()
    by_name = {t["organization_name"]: t for t in targets["items"]}
    assert by_name["Sunrise Public School"]["status"] == "pending"
    assert by_name["Sunrise Public School"]["contact_name"] == "Mr Rao"
    skipped = by_name["Lotus Clinic"]
    assert skipped["status"] == "skipped" and "do-not-contact list" in skipped["skip_reason"]

    again = await client.post(
        f"/campaigns/{campaign['id']}/targets",
        json={"organization_ids": [str(school.id)]},
        headers=tenant.a,
    )
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_in_campaign"
    detail = (await client.get(f"/campaigns/{campaign['id']}", headers=tenant.a)).json()
    assert detail["counts"]["pending"] == 1 and detail["counts"]["skipped"] == 1
    assert detail["total_targets"] == 2


async def test_targets_from_filters_preview_and_recheck(client, tenant, db_session):
    await org_with_contact(db_session, tenant.ws_a)
    _, unlisted = await org_with_contact(
        db_session, tenant.ws_a, name="Green Valley School", is_publicly_listed=False
    )
    await org_with_contact(db_session, tenant.ws_a, name="Lotus Clinic")
    campaign = await create_campaign(client, tenant.a)
    preview = await client.post(
        f"/campaigns/{campaign['id']}/targets/preview", json={"q": "school"}, headers=tenant.a
    )
    assert preview.json() == {
        "matching": 2,
        "already_in_campaign": 0,
        "sample": ["Green Valley School", "Sunrise Public School"],
    }
    added = await client.post(
        f"/campaigns/{campaign['id']}/targets", json={"criteria": {"q": "school"}}, headers=tenant.a
    )
    assert added.json()["eligible"] == 1 and added.json()["skipped"] == 1

    unlisted.consent_basis = "legitimate_interest"
    await db_session.commit()
    resp = await client.post(f"/campaigns/{campaign['id']}/targets/recheck", headers=tenant.a)
    assert resp.json() == {"checked": 2, "changed": 1}
    detail = (await client.get(f"/campaigns/{campaign['id']}", headers=tenant.a)).json()
    assert detail["counts"]["pending"] == 2 and detail["criteria"] == {"q": "school"}


async def test_campaign_status_moves(client, tenant):
    campaign = await create_campaign(client, tenant.a)

    async def act(action, status=200):
        resp = await client.post(
            f"/campaigns/{campaign['id']}/status", json={"action": action}, headers=tenant.a
        )
        assert resp.status_code == status, resp.text
        return resp.json()

    await act("pause", 409)
    assert (await act("activate"))["status"] == "active"
    paused = await act("pause")
    assert paused["status"] == "paused" and paused["paused_at"]
    assert (await act("resume"))["status"] == "active"
    assert (await act("complete"))["status"] == "completed"
    resp = await client.patch(
        f"/campaigns/{campaign['id']}", json={"daily_cap": 5}, headers=tenant.a
    )
    assert resp.status_code == 409


# --- 8E, 8F: drafts and approval ----------------------------------------------------------------

FIRST_TOUCH = {
    "subject": "Fee receipts at Sunrise",
    "opening": "I saw that Sunrise Public School teaches nursery to class 12 in Patna.",
    "value": "We build simple fee collection tools with receipts and reminders.",
    "question": "How does your office handle fee receipts today?",
    "facts_used": [1],
}


def outreach_llm(reply=None, judge_findings=None):
    def answer(messages):
        agent = agent_of(messages)
        if agent == "judge":
            return json.dumps({"findings": judge_findings or []})
        return json.dumps(reply or FIRST_TOUCH)

    return FakeLLMClient([answer] * 20)


async def drafted_campaign(client, tenant, db_session, sessions, *, llm=None, activate=True):
    org, person = await org_with_contact(db_session, tenant.ws_a)
    await channel(db_session, tenant.ws_a)
    campaign = await create_campaign(client, tenant.a)
    await client.post(
        f"/campaigns/{campaign['id']}/targets",
        json={"organization_ids": [str(org.id)]},
        headers=tenant.a,
    )
    if activate:
        await client.post(
            f"/campaigns/{campaign['id']}/status", json={"action": "activate"}, headers=tenant.a
        )
    row = await db_session.get(Campaign, uuid.UUID(campaign["id"]))
    result = await outreach.generate_for_campaign(
        db_session,
        row,
        OutreachDeps(settings=get_settings(), llm=llm or outreach_llm(), session_factory=sessions),
    )
    assert result["drafted"] == 1, result
    drafts = (
        await client.get("/drafts", params={"campaign_id": campaign["id"]}, headers=tenant.a)
    ).json()["items"]
    return SimpleNamespace(org=org, contact=person, campaign=campaign, draft=drafts[0])


async def test_generated_draft_is_linted_and_waits_for_approval(
    client, tenant, db_session, sessions
):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    draft = world.draft
    assert draft["status"] == "pending_approval" and draft["version"] == 1
    assert draft["body"].startswith("Dear Mr Rao,")
    assert "Acme Software" in draft["body"] and "unsubscribe" in draft["body"]
    assert draft["lint"]["passed"] and draft["lint"]["judge"]
    assert draft["max_chars"] == 1500
    targets = (
        await client.get(f"/campaigns/{world.campaign['id']}/targets", headers=tenant.a)
    ).json()["items"]
    assert targets[0]["status"] == "drafted" and targets[0]["draft_id"] == draft["id"]

    resp = await client.post(f"/drafts/{draft['id']}/queue", headers=tenant.a)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "not_approved"

    approved = (await client.post(f"/drafts/{draft['id']}/approve", headers=tenant.a)).json()
    assert approved["status"] == "approved"
    assert approved["approved_by_id"] == str(tenant.user.id) and approved["approved_at"]


async def test_editing_an_approved_draft_returns_it_to_pending(
    client, tenant, db_session, sessions
):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    draft_id = world.draft["id"]
    await client.post(f"/drafts/{draft_id}/approve", headers=tenant.a)
    body = world.draft["body"].replace("simple fee collection tools", "small fee tools")
    resp = await client.patch(
        f"/drafts/{draft_id}", json={"subject": "Hello", "body": body}, headers=tenant.a
    )
    assert resp.status_code == 200, resp.text
    edited = resp.json()
    assert edited["status"] == "pending_approval" and edited["version"] == 2 and edited["edited"]
    history = (await client.get(f"/drafts/{edited['id']}/history", headers=tenant.a)).json()
    assert [(d["version"], d["is_current"], d["status"]) for d in history] == [
        (2, True, "pending_approval"),
        (1, False, "approved"),
    ]
    stale = await client.post(f"/drafts/{draft_id}/queue", headers=tenant.a)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "not_current"


async def test_findings_block_approval_until_fixed(client, tenant, db_session, sessions):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    draft_id = world.draft["id"]
    bad = (
        world.draft["body"]
        .replace(
            "We build simple fee collection tools with receipts and reminders.",
            "Your billing and payment follow-up is done on paper. We guarantee 90% savings.",
        )
        .replace("Acme Software", "us")
    )
    edited = (
        await client.patch(f"/drafts/{draft_id}", json={"body": bad}, headers=tenant.a)
    ).json()
    rules = {v["rule"] for v in edited["lint"]["violations"]}
    assert rules == {"unverified_fact", "guaranteed_outcome", "unlabelled_figure", "missing_sender"}
    resp = await client.post(f"/drafts/{edited['id']}/approve", headers=tenant.a)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "lint_violations"

    rejected = await client.post(
        f"/drafts/{edited['id']}/reject", json={"reason": "Too pushy"}, headers=tenant.a
    )
    assert rejected.json()["status"] == "rejected"
    results = (
        await client.post("/drafts/approve", json={"draft_ids": [edited["id"]]}, headers=tenant.a)
    ).json()
    assert results[0]["ok"] is False and results[0]["code"] == "not_reviewable"


async def test_generation_needs_a_sender_company(client, tenant, db_session, sessions, monkeypatch):
    async def nothing(session, workspace_id):
        return Branding()

    monkeypatch.setattr(outreach, "company_branding", nothing)
    org, _ = await org_with_contact(db_session, tenant.ws_a)
    campaign = await create_campaign(client, tenant.a)
    await client.post(
        f"/campaigns/{campaign['id']}/targets",
        json={"organization_ids": [str(org.id)]},
        headers=tenant.a,
    )
    row = await db_session.get(Campaign, uuid.UUID(campaign["id"]))
    result = await outreach.generate_for_campaign(
        db_session,
        row,
        OutreachDeps(settings=get_settings(), llm=outreach_llm(), session_factory=sessions),
    )
    assert result["drafted"] == 0 and "Company name" in result["failed"][0]["error"]


# --- 8G: dispatch -------------------------------------------------------------------------------


async def test_approved_draft_is_sent_through_dispatch(client, tenant, db_session, sessions, jobs):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    draft_id = world.draft["id"]
    await client.post(f"/drafts/{draft_id}/approve", headers=tenant.a)
    resp = await client.post(f"/drafts/{draft_id}/queue", headers=tenant.a)
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["outcome"] == "queued" and result["decision"]["allowed"]
    assert result["draft"]["status"] == "queued"
    assert await jobs.run(db_session) == ["succeeded"]
    (message,) = FakeEmailProvider.sent
    assert message.to == "office@sunrise.example.in" and message.subject == world.draft["subject"]
    assert (await client.get(f"/drafts/{draft_id}", headers=tenant.a)).json()["status"] == "sent"

    timeline = (
        await client.get(f"/organizations/{world.org.id}/communications", headers=tenant.a)
    ).json()["items"]
    assert timeline[0]["status"] == "sent"
    assert timeline[0]["provider_message_id"] == message.headers["Message-ID"]
    target = (
        await client.get(f"/campaigns/{world.campaign['id']}/targets", headers=tenant.a)
    ).json()["items"][0]
    assert target["status"] == "sent"
    lead = (await client.get(f"/organizations/{world.org.id}/lead", headers=tenant.a)).json()
    assert lead["stage"] == "contacted"

    # A second first touch to the same organization is refused, and the refusal is kept.
    db_session.add(
        MessageDraft(
            workspace_id=tenant.ws_a,
            organization_id=world.org.id,
            contact_id=world.contact.id,
            channel="email",
            body="Again",
            status="approved",
        )
    )
    await db_session.commit()
    again = await db_session.scalar(select(MessageDraft).where(MessageDraft.body == "Again"))
    denied = (await client.post(f"/drafts/{again.id}/queue", headers=tenant.a)).json()
    assert denied["outcome"] == "denied"
    failed = [r["rule"] for r in denied["decision"]["rules"] if not r["ok"]]
    assert failed == ["first_touch_window"]
    assert await db_session.scalar(select(func.count()).select_from(SendDecision)) == 2


async def test_without_a_provider_the_message_waits_queued(
    client, tenant, db_session, sessions, jobs
):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    row = await db_session.scalar(select(CommunicationChannel))
    row.provider = "none"
    await db_session.commit()
    await client.post(f"/drafts/{world.draft['id']}/approve", headers=tenant.a)
    result = (await client.post(f"/drafts/{world.draft['id']}/queue", headers=tenant.a)).json()
    assert result["outcome"] == "queued" and result["draft"]["status"] == "queued"
    assert jobs.ids == [] and FakeEmailProvider.sent == []


async def test_provider_failure_returns_the_draft_to_approved(
    client, tenant, db_session, sessions, jobs
):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    FakeEmailProvider.fail_with = ("mailbox unavailable", True)
    await client.post(f"/drafts/{world.draft['id']}/approve", headers=tenant.a)
    result = (await client.post(f"/drafts/{world.draft['id']}/queue", headers=tenant.a)).json()
    assert result["outcome"] == "queued"
    assert await jobs.run(db_session) == ["succeeded"]
    draft = (await client.get(f"/drafts/{world.draft['id']}", headers=tenant.a)).json()
    assert draft["status"] == "approved"
    log = (
        await client.get(f"/organizations/{world.org.id}/communications", headers=tenant.a)
    ).json()["items"][0]
    assert log["status"] == "failed" and log["error"] == "mailbox unavailable"


async def test_campaign_send_stops_at_the_daily_cap(client, tenant, db_session, sessions, jobs):
    await channel(db_session, tenant.ws_a)
    campaign = await create_campaign(client, tenant.a, daily_cap=1)
    ids = []
    for name in ("Sunrise Public School", "Green Valley School", "Blue Bell School"):
        org, _ = await org_with_contact(db_session, tenant.ws_a, name=name)
        ids.append(str(org.id))
    await client.post(
        f"/campaigns/{campaign['id']}/targets", json={"organization_ids": ids}, headers=tenant.a
    )
    await client.post(
        f"/campaigns/{campaign['id']}/status", json={"action": "activate"}, headers=tenant.a
    )
    row = await db_session.get(Campaign, uuid.UUID(campaign["id"]))
    await outreach.generate_for_campaign(
        db_session,
        row,
        OutreachDeps(settings=get_settings(), llm=outreach_llm(), session_factory=sessions),
    )
    drafts = (
        await client.get("/drafts", params={"campaign_id": campaign["id"]}, headers=tenant.a)
    ).json()["items"]
    approved = await client.post(
        "/drafts/approve", json={"draft_ids": [d["id"] for d in drafts]}, headers=tenant.a
    )
    assert all(r["ok"] for r in approved.json())
    sent = (await client.post(f"/campaigns/{campaign['id']}/send", headers=tenant.a)).json()
    assert (sent["attempted"], sent["queued"], sent["denied"]) == (2, 1, 1)
    last = [r["rule"] for r in sent["results"][-1]["decision"]["rules"] if not r["ok"]]
    assert last == ["campaign_daily_cap"]


# --- 8G: every rule fails and passes ------------------------------------------------------------


@pytest.fixture
async def ready(db_session, tenant):
    """An approved first touch that passes every rule at DAYTIME."""
    org, person = await org_with_contact(db_session, tenant.ws_a)
    await channel(db_session, tenant.ws_a)
    campaign = Campaign(workspace_id=tenant.ws_a, name="C", channel="email", status="active")
    db_session.add(campaign)
    await db_session.flush()
    target = CampaignTarget(
        workspace_id=tenant.ws_a,
        campaign_id=campaign.id,
        organization_id=org.id,
        contact_id=person.id,
        status="approved",
    )
    db_session.add(target)
    await db_session.flush()
    draft = MessageDraft(
        workspace_id=tenant.ws_a,
        organization_id=org.id,
        contact_id=person.id,
        campaign_id=campaign.id,
        target_id=target.id,
        channel="email",
        body="Hello",
        status="approved",
    )
    db_session.add(draft)
    await db_session.commit()
    return SimpleNamespace(org=org, contact=person, campaign=campaign, target=target, draft=draft)


async def failing(db_session, draft, now=DAYTIME, **settings):
    values = get_settings().model_copy(update=settings)
    result = await evaluate_send(db_session, draft, values, now=now)
    return [r.rule for r in result.rules if not r.ok]


async def test_every_rule_passes_for_a_ready_draft(db_session, ready):
    assert await failing(db_session, ready.draft) == []


async def test_rule_approved(db_session, ready):
    ready.draft.status = "pending_approval"
    assert await failing(db_session, ready.draft) == ["approved"]
    assert await failing(db_session, ready.draft, require_approval=False) == []
    ready.draft.status = "approved"
    ready.draft.is_current = False
    assert await failing(db_session, ready.draft) == ["approved"]


async def test_rule_consent(db_session, ready):
    await consent.add_suppression(
        db_session,
        ready.org.workspace_id,
        identifier_type="email",
        value=ready.contact.email,
        reason="Bounced",
    )
    assert await failing(db_session, ready.draft) == ["consent"]


async def test_rule_first_touch_window(db_session, ready):
    await communications.record_message(
        db_session,
        ready.org,
        channel="whatsapp",
        direction="outbound",
        body="Earlier",
        status="sent",
        occurred_at=DAYTIME - timedelta(days=10),
    )
    assert await failing(db_session, ready.draft) == ["first_touch_window"]
    assert await failing(db_session, ready.draft, send_first_touch_window_days=7) == []


async def test_rule_max_follow_ups(db_session, ready, tenant):
    ready.draft.kind = "follow_up"
    for _ in range(2):
        db_session.add(
            MessageDraft(
                workspace_id=tenant.ws_a,
                organization_id=ready.org.id,
                channel="email",
                body="f",
                kind="follow_up",
                status="sent",
            )
        )
    await db_session.flush()
    assert await failing(db_session, ready.draft) == ["max_follow_ups"]
    assert await failing(db_session, ready.draft, send_max_follow_ups=3) == []


async def test_rule_not_declined(db_session, ready):
    ready.target.status = "declined"
    assert await failing(db_session, ready.draft) == ["not_declined"]
    ready.target.status = "approved"
    db_session.add(
        Lead(
            workspace_id=ready.org.workspace_id,
            organization_id=ready.org.id,
            stage="rejected",
            stage_reason="Has a vendor",
        )
    )
    await db_session.flush()
    assert await failing(db_session, ready.draft) == ["not_declined"]


async def test_rule_campaign_active(db_session, ready):
    ready.campaign.status = "paused"
    assert await failing(db_session, ready.draft) == ["campaign_active"]


async def test_rules_daily_caps(db_session, ready):
    await communications.record_message(
        db_session,
        ready.org,
        channel="email",
        direction="outbound",
        body="Today",
        status="sent",
        campaign_id=ready.campaign.id,
        occurred_at=DAYTIME - timedelta(hours=1),
    )
    ready.campaign.daily_cap = 1
    assert "campaign_daily_cap" in await failing(
        db_session, ready.draft, send_first_touch_window_days=1 / 48
    )
    ready.campaign.daily_cap = 5
    assert await failing(
        db_session, ready.draft, send_daily_cap=1, send_first_touch_window_days=1
    ) == ["first_touch_window", "daily_cap"]
    # Yesterday's sends do not count toward today's cap.
    later = DAYTIME + timedelta(days=1)
    assert (
        await failing(
            db_session, ready.draft, now=later, send_daily_cap=1, send_first_touch_window_days=1
        )
        == []
    )


async def test_rule_quiet_hours(db_session, ready):
    assert await failing(db_session, ready.draft, now=NIGHT) == ["quiet_hours"]
    ready.campaign.window_start_hour = 14
    assert await failing(db_session, ready.draft) == ["quiet_hours"]


async def test_rule_ai_not_paused(db_session, ready):
    db_session.add(
        ConversationSession(
            workspace_id=ready.org.workspace_id,
            organization_id=ready.org.id,
            contact_id=ready.contact.id,
            ai_paused=True,
            ai_paused_reason="Owner took over",
        )
    )
    await db_session.flush()
    assert await failing(db_session, ready.draft) == ["ai_not_paused"]


async def test_rule_sender_health(db_session, ready):
    row = await db_session.scalar(select(CommunicationChannel))
    row.status = "paused"
    assert await failing(db_session, ready.draft) == ["sender_health"]
    row.status = "active"

    async def unhealthy(session, workspace_id, channel_row, now):
        return False, "Bounce rate too high"

    from app.services.send_policy import register_health_check, unregister_health_check

    register_health_check(unhealthy)
    try:
        assert await failing(db_session, ready.draft) == ["sender_health"]
    finally:
        unregister_health_check(unhealthy)
    assert await failing(db_session, ready.draft) == []


async def test_drafts_and_campaigns_are_isolated_by_workspace(client, tenant, db_session, sessions):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    assert (await client.get(f"/drafts/{world.draft['id']}", headers=tenant.b)).status_code == 404
    assert (
        await client.get(f"/campaigns/{world.campaign['id']}", headers=tenant.b)
    ).status_code == 404
    assert (await client.get("/drafts", headers=tenant.b)).json()["total"] == 0
    resp = await client.post(f"/drafts/{world.draft['id']}/approve", headers=tenant.b)
    assert resp.status_code == 404


async def test_product_campaign_drafts_an_institute_os_introduction(
    client, tenant, db_session, sessions
):
    org, _ = await org_with_contact(db_session, tenant.ws_a)
    await channel(db_session, tenant.ws_a)
    campaign = await create_campaign(client, tenant.a, product_key="institute_os")
    assert campaign["product_key"] == "institute_os"
    await client.post(
        f"/campaigns/{campaign['id']}/targets",
        json={"organization_ids": [str(org.id)]},
        headers=tenant.a,
    )
    row = await db_session.get(Campaign, uuid.UUID(campaign["id"]))
    llm = FakeLLMClient([json.dumps(FIRST_TOUCH)])
    settings = get_settings().model_copy(update={"guardrail_llm_judge": False})
    result = await outreach.generate_for_campaign(
        db_session,
        row,
        OutreachDeps(settings=settings, llm=llm, session_factory=sessions),
    )
    assert result["drafted"] == 1, result
    draft = (
        await client.get("/drafts", params={"campaign_id": campaign["id"]}, headers=tenant.a)
    ).json()["items"][0]
    line = INSTITUTE_OS.status_line["en"]
    assert line in draft["body"] and draft["status"] == "pending_approval"

    edited = await client.patch(
        f"/drafts/{draft['id']}",
        json={"subject": draft["subject"], "body": draft["body"].replace(line, "")},
        headers=tenant.a,
    )
    assert "missing_product_status" in [v["rule"] for v in edited.json()["lint"]["violations"]]
    refused = await client.post(f"/drafts/{edited.json()['id']}/approve", headers=tenant.a)
    assert refused.status_code == 409


async def test_unknown_product_key_is_rejected(client, tenant):
    response = await client.post(
        "/campaigns",
        json={"name": "x", "channel": "email", "product_key": "nope"},
        headers=tenant.a,
    )
    assert response.status_code == 422


async def test_product_campaign_always_needs_approval(db_session, ready):
    campaign = await db_session.get(Campaign, ready.draft.campaign_id)
    campaign.product_key = "institute_os"
    ready.draft.status = "pending_approval"
    await db_session.flush()
    assert await failing(db_session, ready.draft, require_approval=False) == ["approved"]
    settings = get_settings().model_copy(update={"require_approval": False})
    outreach.require_queueable(ready.draft, settings)  # a custom-software draft may pass
    with pytest.raises(AppError):
        outreach.require_queueable(ready.draft, settings, campaign)


async def test_minimum_students_keeps_unknown_strength(client, tenant, db_session):
    small, _ = await org_with_contact(db_session, tenant.ws_a, name="Small School")
    large, _ = await org_with_contact(db_session, tenant.ws_a, name="Large School")
    await org_with_contact(db_session, tenant.ws_a, name="Unknown School")
    small.student_strength, small.student_strength_source = 200, "their website"
    large.student_strength, large.student_strength_source = 201, "their website"
    await db_session.commit()
    campaign = await create_campaign(client, tenant.a, product_key="institute_os")
    preview = await client.post(
        f"/campaigns/{campaign['id']}/targets/preview",
        json={"min_students": 201},
        headers=tenant.a,
    )
    assert preview.json()["sample"] == ["Large School", "Unknown School"]


POSITIONING = (
    "Institute OS is an integrated digital management system for schools and coaching institutes."
)


def test_positioning_is_word_for_word_everywhere():
    from app.services.company_knowledge import COMPANY_DIR

    assert INSTITUTE_OS.positioning["en"] == POSITIONING
    for language in ("en", "hi"):
        assert INSTITUTE_OS.status_line[language].startswith(INSTITUTE_OS.positioning[language])
    for name in ("company_profile", "services", "institute_os_capabilities"):
        assert POSITIONING in (COMPANY_DIR / f"{name}.md").read_text(encoding="utf-8")


HINDI_TOUCH = {
    "subject": "स्कूल में फीस का रिकॉर्ड",
    "opening": "हम आपके विद्यालय को यह संदेश लिख रहे हैं।",
    "value": "Institute OS में फीस, चालान और रसीदें एक ही जगह रहती हैं।",
    "question": "आपका कार्यालय अभी फीस की रसीदें कैसे संभालता है?",
    "facts_used": [],
}


@pytest.mark.parametrize("kind", ["email", "whatsapp"])
async def test_hindi_product_draft_carries_the_hindi_positioning(
    client, tenant, db_session, sessions, kind
):
    org, _ = await org_with_contact(db_session, tenant.ws_a, whatsapp_opt_in=True)
    await channel(db_session, tenant.ws_a, kind=kind)
    created = await create_campaign(
        client, tenant.a, product_key="institute_os", language="hi", channel=kind
    )
    await client.post(
        f"/campaigns/{created['id']}/targets",
        json={"organization_ids": [str(org.id)]},
        headers=tenant.a,
    )
    result = await outreach.generate_for_campaign(
        db_session,
        await db_session.get(Campaign, uuid.UUID(created["id"])),
        OutreachDeps(
            settings=get_settings().model_copy(update={"guardrail_llm_judge": False}),
            llm=FakeLLMClient([json.dumps(HINDI_TOUCH)]),
            session_factory=sessions,
        ),
    )
    assert result["drafted"] == 1, result
    draft = await db_session.scalar(select(MessageDraft))
    assert INSTITUTE_OS.positioning["hi"] in draft.body
    assert INSTITUTE_OS.pilot_status["hi"] in draft.body
    assert draft.status == "pending_approval" and draft.lint["blocking"] == 0, draft.lint


async def test_nothing_reaches_an_institute_os_prospect_without_approval(db_session, ready):
    """First touches and replies, with approval on or switched off in the environment."""
    campaign = await db_session.get(Campaign, ready.draft.campaign_id)
    campaign.product_key = "institute_os"
    reply = MessageDraft(
        workspace_id=ready.draft.workspace_id,
        organization_id=ready.draft.organization_id,
        contact_id=ready.draft.contact_id,
        channel="email",
        kind="reply",
        body="Hello again",
        status="pending_approval",
    )
    ready.draft.status = "pending_approval"
    db_session.add(reply)
    await db_session.flush()
    for draft in (ready.draft, reply):
        for required in (True, False):
            settings = get_settings().model_copy(update={"require_approval": required})
            result = await dispatch.dispatch_message(db_session, draft, settings, now=DAYTIME)
            assert result.outcome == "denied" and result.log is None
            assert "approved" in [r.rule for r in result.evaluation.rules if not r.ok]
            assert draft.status == "pending_approval"
    campaign.product_key = None  # a custom software prospect: the setting works as before
    await db_session.flush()
    assert "approved" not in await failing(db_session, reply, require_approval=False)
