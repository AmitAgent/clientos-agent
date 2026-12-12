"""WhatsApp channel (10A-10D) through the API, the webhook and the send job: webhook verification
and signatures, templates (submit, approve, sync, status webhooks, filling a draft), permission
gated sending with human-assisted tasks, delivery statuses, inbound replies, the service window,
and stop requests."""

import hashlib
import hmac
import json
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.events import MESSAGE_RECEIVED, dispatcher
from app.integrations.whatsapp.fake import FakeWhatsApp
from app.jobs.runner import process_job
from app.models.assisted_task import AssistedTask
from app.models.campaign import Campaign, CampaignTarget
from app.models.communication import CommunicationChannel, CommunicationLog, ConversationSession
from app.models.lead import Lead
from app.models.message_draft import MessageDraft, SendDecision
from app.models.suppression_record import SuppressionRecord
from app.models.whatsapp import WhatsAppTemplate
from app.services import consent
from app.services.send_policy import evaluate_send
from tests.db.test_outreach import (  # noqa: F401  fixtures and helpers (pytest finds fixtures here)
    DAYTIME,
    api_app,
    client,
    fakes,
    jobs,
    org_with_contact,
    sessions,
    tenant,
)

PHONE = "+919876543210"
SECRET = "app-secret"
BODY = "Dear Mr Rao, we help schools send fee receipts on WhatsApp. May I share a short demo?"


@pytest.fixture(autouse=True)
def whatsapp(monkeypatch):
    FakeWhatsApp.reset()
    settings = get_settings()
    monkeypatch.setattr(settings, "allowed_recipients", f"@example.in,{PHONE}")
    monkeypatch.setattr(settings, "whatsapp_app_secret", SecretStr(SECRET))
    monkeypatch.setattr(settings, "whatsapp_verify_token", SecretStr("verify-me"))
    yield
    FakeWhatsApp.reset()


async def wa_world(db_session, tenant, *, opt_in=True, provider="fake", **contact):
    org, person = await org_with_contact(db_session, tenant.ws_a, whatsapp_opt_in=opt_in, **contact)
    channel = CommunicationChannel(
        workspace_id=tenant.ws_a,
        kind="whatsapp",
        name="WhatsApp",
        provider=provider,
        sender_address="+919000000001",
        sender_name="Asha Verma",
        settings={"phone_number_id": "PN1"},
    )
    campaign = Campaign(workspace_id=tenant.ws_a, name="WA", channel="whatsapp", status="active")
    db_session.add_all([channel, campaign])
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
        channel="whatsapp",
        body=BODY,
        status="approved",
        lint={"company": "Acme Software"},
    )
    db_session.add(draft)
    await db_session.commit()
    return SimpleNamespace(
        org=org, contact=person, channel=channel, campaign=campaign, target=target, draft=draft
    )


async def approved_template(db_session, world, **overrides):
    values = {
        "workspace_id": world.org.workspace_id,
        "channel_id": world.channel.id,
        "name": "school_intro",
        "language": "en",
        "category": "marketing",
        "status": "approved",
        "body": "Hello {{1}}, this is {{2}} from {{3}}. May we share a two-minute demo?",
        "variables": ["contact_name", "sender_name", "sender_company"],
    }
    template = WhatsAppTemplate(**(values | overrides))
    db_session.add(template)
    await db_session.commit()
    return template


def signed(payload):
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Hub-Signature-256": signature, "Content-Type": "application/json"}


async def webhook(client, *, messages=(), statuses=(), field="messages", value=None):
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA1",
                "changes": [
                    {
                        "field": field,
                        "value": value
                        or {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": "PN1"},
                            "contacts": [{"wa_id": "919876543210", "profile": {"name": "Rao"}}],
                            "messages": list(messages),
                            "statuses": list(statuses),
                        },
                    }
                ],
            }
        ],
    }
    body, headers = signed(payload)
    return await client.post("/webhooks/whatsapp", content=body, headers=headers)


def text_message(text, *, sender="919876543210", context=None, when=DAYTIME, kind="text", **part):
    message = {
        "from": sender,
        "id": f"wamid.in{uuid.uuid4().hex[:10]}",
        "timestamp": str(int(when.timestamp())),
        "type": kind,
        kind: part or {"body": text},
    }
    if context:
        message["context"] = {"id": context}
    return message


async def queue(client, tenant, draft_id):
    resp = await client.post(f"/drafts/{draft_id}/queue", headers=tenant.a)
    assert resp.status_code == 200, resp.text
    return resp.json()


def failed_rules(result):
    return [r["rule"] for r in result["decision"]["rules"] if not r["ok"]]


# --- 10A -----------------------------------------------------------------------------------------


async def test_webhook_verification_and_signature(client):
    ok = await client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "1158"},
    )
    assert ok.status_code == 200 and ok.text == "1158"
    wrong = await client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "1"},
    )
    assert wrong.status_code == 403

    body, headers = signed({"object": "whatsapp_business_account", "entry": []})
    assert (
        await client.post("/webhooks/whatsapp", content=body, headers=headers)
    ).status_code == 200
    bad = {**headers, "X-Hub-Signature-256": "sha256=" + "0" * 64}
    assert (await client.post("/webhooks/whatsapp", content=body, headers=bad)).status_code == 403
    assert (await client.post("/webhooks/whatsapp", content=body)).status_code == 403
    tampered = body.replace(b"entry", b"entrx")
    assert (
        await client.post("/webhooks/whatsapp", content=tampered, headers=headers)
    ).status_code == 403


async def test_webhook_refuses_everything_without_an_app_secret(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "whatsapp_app_secret", None)
    body, headers = signed({"object": "whatsapp_business_account", "entry": []})
    assert (
        await client.post("/webhooks/whatsapp", content=body, headers=headers)
    ).status_code == 403


# --- 10B -----------------------------------------------------------------------------------------


async def test_submit_approve_and_sync_a_template(client, tenant, db_session, jobs):
    world = await wa_world(db_session, tenant)
    created = await client.post(
        "/whatsapp/templates",
        json={
            "name": "school_intro",
            "body": "Hello {{1}}, this is {{2}}.",
            "variables": ["contact_name", "sender_name"],
            "examples": ["Mr Rao", "Asha"],
        },
        headers=tenant.a,
    )
    assert created.status_code == 201, created.text
    template = created.json()
    assert template["status"] == "pending" and template["channel_id"] == str(world.channel.id)
    assert "Marketing template" in template["cost_note"]

    FakeWhatsApp.approve("school_intro")  # Meta's review
    assert (await client.post("/whatsapp/templates/sync", headers=tenant.a)).status_code == 202
    assert await jobs.run(db_session) == ["succeeded"]
    (listed,) = (await client.get("/whatsapp/templates", headers=tenant.a)).json()
    assert listed["status"] == "approved" and listed["last_synced_at"]
    assert (await client.get("/whatsapp/templates", headers=tenant.b)).json() == []

    gap = await client.post(
        "/whatsapp/templates",
        json={"name": "gap", "body": "Hi {{2}}", "variables": ["custom"], "examples": ["x"]},
        headers=tenant.a,
    )
    assert gap.status_code == 422
    again = await client.post(
        "/whatsapp/templates",
        json={"name": "school_intro", "body": "Hi", "variables": [], "examples": []},
        headers=tenant.a,
    )
    assert again.status_code == 409


async def test_template_status_webhook_updates_the_catalog(client, tenant, db_session):
    world = await wa_world(db_session, tenant)
    template = await approved_template(
        db_session, world, status="pending", provider_template_id="77"
    )
    resp = await webhook(
        client,
        field="message_template_status_update",
        value={
            "event": "REJECTED",
            "message_template_id": 77,
            "message_template_name": "school_intro",
            "message_template_language": "en",
            "reason": "INVALID_FORMAT",
        },
    )
    assert resp.json()["templates"] == [1]
    await db_session.refresh(template)
    assert (template.status, template.rejection_reason) == ("rejected", "INVALID_FORMAT")


async def test_draft_maps_to_a_template_with_variables_filled(client, tenant, db_session):
    world = await wa_world(db_session, tenant)
    template = await approved_template(db_session, world)
    resp = await client.post(
        f"/drafts/{world.draft.id}/whatsapp-template",
        json={"template_id": str(template.id)},
        headers=tenant.a,
    )
    assert resp.status_code == 200, resp.text
    filled = resp.json()
    assert filled["params"] == ["Mr Rao", "Asha Verma", "Acme Software"]
    assert filled["preview"] == (
        "Hello Mr Rao, this is Asha Verma from Acme Software. May we share a two-minute demo?"
    )
    assert filled["problems"] == []
    await db_session.refresh(world.draft)
    await db_session.refresh(world.target)
    # What will be sent changed: approve again.
    assert world.draft.status == "pending_approval" and world.target.status == "drafted"
    assert world.draft.whatsapp_template_id == template.id

    custom = await client.post(
        f"/drafts/{world.draft.id}/whatsapp-template",
        json={"template_id": str(template.id), "params": [None, "Asha", None]},
        headers=tenant.a,
    )
    assert custom.json()["params"] == ["Mr Rao", "Asha", "Acme Software"]

    email_draft = MessageDraft(
        workspace_id=tenant.ws_a, organization_id=world.org.id, channel="email", body="Hi"
    )
    db_session.add(email_draft)
    await db_session.commit()
    wrong = await client.post(
        f"/drafts/{email_draft.id}/whatsapp-template",
        json={"template_id": str(template.id)},
        headers=tenant.a,
    )
    assert wrong.status_code == 422


# --- 10C -----------------------------------------------------------------------------------------


async def test_no_opt_in_creates_a_task_not_a_send(client, tenant, db_session, jobs):
    world = await wa_world(db_session, tenant, opt_in=None)
    result = await queue(client, tenant, world.draft.id)
    assert result["outcome"] == "task"
    assert set(failed_rules(result)) <= {"consent", "whatsapp_template"}
    task = result["task"]
    assert task["link"].startswith("https://wa.me/919876543210?text=Dear%20Mr%20Rao")
    assert task["body"] == BODY and task["status"] == "open"
    assert result["draft"]["status"] == "queued"
    assert jobs.ids == [] and FakeWhatsApp.sent == []
    decision = await db_session.scalar(select(SendDecision))
    assert decision.allowed is False  # decision logged per attempt

    listed = (await client.get("/tasks", headers=tenant.a)).json()
    assert [t["id"] for t in listed] == [task["id"]]
    assert (await client.get("/tasks", headers=tenant.b)).json() == []

    done = await client.post(f"/tasks/{task['id']}/done", headers=tenant.a)
    assert done.status_code == 200 and done.json()["status"] == "done"
    log = await db_session.get(CommunicationLog, uuid.UUID(done.json()["communication_log_id"]))
    assert (log.status, log.provider, log.channel, log.address) == (
        "sent",
        "manual",
        "whatsapp",
        PHONE,
    )
    await db_session.refresh(world.draft)
    await db_session.refresh(world.target)
    assert world.draft.status == "sent" and world.target.status == "sent"
    lead = await db_session.scalar(select(Lead).where(Lead.organization_id == world.org.id))
    assert lead.stage == "contacted"
    assert (await client.post(f"/tasks/{task['id']}/done", headers=tenant.a)).status_code == 409


async def test_dismissing_a_task_returns_the_draft(client, tenant, db_session):
    world = await wa_world(db_session, tenant, opt_in=None)
    task = (await queue(client, tenant, world.draft.id))["task"]
    resp = await client.post(f"/tasks/{task['id']}/dismiss", headers=tenant.a)
    assert resp.json()["status"] == "dismissed"
    await db_session.refresh(world.draft)
    assert world.draft.status == "approved"


async def test_opt_out_and_suppression_deny_without_a_task(client, tenant, db_session):
    world = await wa_world(db_session, tenant, opt_in=False)
    result = await queue(client, tenant, world.draft.id)
    assert result["outcome"] == "denied" and result["task"] is None

    world.contact.whatsapp_opt_in = None
    await consent.add_suppression(
        db_session, tenant.ws_a, identifier_type="phone", value=PHONE, reason="Asked us"
    )
    await db_session.commit()
    result = await queue(client, tenant, world.draft.id)
    assert result["outcome"] == "denied" and result["task"] is None
    assert await db_session.scalar(select(func.count()).select_from(AssistedTask)) == 0


async def test_opted_in_contact_needs_an_approved_template_outside_the_window(
    client, tenant, db_session, jobs
):
    world = await wa_world(db_session, tenant)
    result = await queue(client, tenant, world.draft.id)
    assert result["outcome"] == "denied" and failed_rules(result) == ["whatsapp_template"]
    pending = await approved_template(db_session, world, status="pending")
    world.draft.whatsapp_template_id = pending.id
    world.draft.template_params = ["Mr Rao", "Asha Verma", "Acme Software"]
    await db_session.commit()
    result = await queue(client, tenant, world.draft.id)
    rule = next(r for r in result["decision"]["rules"] if r["rule"] == "whatsapp_template")
    assert not rule["ok"] and "pending, not approved" in rule["message"]
    assert FakeWhatsApp.sent == [] and jobs.ids == []


async def test_opted_in_contact_receives_the_template(client, tenant, db_session, jobs):
    world = await wa_world(db_session, tenant)
    template = await approved_template(db_session, world)
    await client.post(
        f"/drafts/{world.draft.id}/whatsapp-template",
        json={"template_id": str(template.id)},
        headers=tenant.a,
    )
    await client.post(f"/drafts/{world.draft.id}/approve", headers=tenant.a)
    result = await queue(client, tenant, world.draft.id)
    assert result["outcome"] == "queued", failed_rules(result)
    assert await jobs.run(db_session) == ["succeeded"]

    (message,) = FakeWhatsApp.sent
    assert message.to == PHONE and message.text is None and message.from_id == "PN1"
    assert (message.template.name, message.template.params) == (
        "school_intro",
        ["Mr Rao", "Asha Verma", "Acme Software"],
    )
    log = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.draft_id == world.draft.id)
    )
    assert log.status == "sent" and log.provider_message_id == "wamid.fake1"
    assert (
        log.body.startswith("Hello Mr Rao, this is Asha Verma") and log.data["mode"] == "template"
    )
    await db_session.refresh(world.target)
    assert world.target.status == "sent"

    # Delivery statuses from the webhook move it forward, never back.
    for status in ("delivered", "read", "delivered"):
        resp = await webhook(
            client,
            statuses=[
                {
                    "id": "wamid.fake1",
                    "status": status,
                    "timestamp": str(int(DAYTIME.timestamp()) + 60),
                    "recipient_id": "919876543210",
                }
            ],
        )
        assert resp.status_code == 200
    await db_session.refresh(log)
    assert log.status == "read" and log.delivered_at and log.read_at


async def test_failed_delivery_status_marks_the_message_failed(client, tenant, db_session, jobs):
    world = await wa_world(db_session, tenant)
    template = await approved_template(db_session, world)
    world.draft.whatsapp_template_id = template.id
    world.draft.template_params = ["Mr Rao", "Asha Verma", "Acme Software"]
    await db_session.commit()
    await queue(client, tenant, world.draft.id)
    await jobs.run(db_session)
    resp = await webhook(
        client,
        statuses=[
            {
                "id": "wamid.fake1",
                "status": "failed",
                "timestamp": str(int(DAYTIME.timestamp())),
                "recipient_id": "919876543210",
                "errors": [{"code": 131026, "title": "Message undeliverable"}],
            }
        ],
    )
    assert resp.json()["statuses"] == ["applied"]
    log = await db_session.scalar(select(CommunicationLog))
    assert log.status == "failed" and log.error == "131026 Message undeliverable"


async def test_recipient_outside_the_allow_list_is_blocked_in_dev(
    client, tenant, db_session, monkeypatch
):
    world = await wa_world(db_session, tenant)
    monkeypatch.setattr(get_settings(), "allowed_recipients", "+919999999999")
    result = await queue(client, tenant, world.draft.id)
    assert "allowed_recipient" in failed_rules(result) and result["outcome"] == "denied"


async def test_a_temporary_failure_is_retried_and_sent_once(client, tenant, db_session, jobs):
    world = await wa_world(db_session, tenant)
    template = await approved_template(db_session, world)
    world.draft.whatsapp_template_id = template.id
    world.draft.template_params = ["Mr Rao", "Asha Verma", "Acme Software"]
    await db_session.commit()
    await queue(client, tenant, world.draft.id)
    (job_id,) = jobs.ids
    FakeWhatsApp.fail_with = ("130429 rate limit", False)
    assert await process_job(db_session, job_id, 1) == "retry"
    FakeWhatsApp.fail_with = None
    assert await process_job(db_session, job_id, 2) == "succeeded"
    assert await process_job(db_session, job_id, 3) == "succeeded"
    assert len(FakeWhatsApp.sent) == 1


# --- 10D -----------------------------------------------------------------------------------------


async def test_inbound_reply_is_stored_and_opens_the_window(client, tenant, db_session, jobs):
    world = await wa_world(db_session, tenant)
    template = await approved_template(db_session, world)
    world.draft.whatsapp_template_id = template.id
    world.draft.template_params = ["Mr Rao", "Asha Verma", "Acme Software"]
    await db_session.commit()
    await queue(client, tenant, world.draft.id)
    await jobs.run(db_session)

    events = []
    dispatcher.subscribe(MESSAGE_RECEIVED, events.append)
    try:
        message = text_message("Yes, please share the demo", context="wamid.fake1")
        resp = await webhook(client, messages=[message])
        replay = await webhook(client, messages=[message])
    finally:
        dispatcher.unsubscribe(MESSAGE_RECEIVED, events.append)
    assert resp.json()["messages"] == ["recorded"] and replay.json()["messages"] == ["duplicate"]
    reply = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.direction == "inbound")
    )
    outbound = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.direction == "outbound")
    )
    assert reply.session_id == outbound.session_id and reply.contact_id == world.contact.id
    assert reply.body == "Yes, please share the demo" and reply.address == PHONE
    assert reply.data["reply_to_log_id"] == str(outbound.id)
    conversation = await db_session.get(ConversationSession, reply.session_id)
    await db_session.refresh(conversation)
    assert conversation.last_inbound_at == DAYTIME
    await db_session.refresh(world.target)
    assert world.target.status == "replied"
    assert len(events) == 1 and events[0]["channel"] == "whatsapp"

    # Inside the window a free-form answer goes as written, no template needed.
    answer = MessageDraft(
        workspace_id=tenant.ws_a,
        organization_id=world.org.id,
        contact_id=world.contact.id,
        channel="whatsapp",
        kind="reply",
        body="Here is the demo link: https://acme.example/demo",
        status="approved",
    )
    db_session.add(answer)
    await db_session.commit()
    inside = await evaluate_send(
        db_session, answer, get_settings(), now=DAYTIME + timedelta(hours=2)
    )
    assert inside.window_open and all(r.ok for r in inside.rules if r.rule == "whatsapp_template")
    later = await evaluate_send(
        db_session, answer, get_settings(), now=DAYTIME + timedelta(hours=25)
    )
    assert not later.window_open
    assert [r.rule for r in later.rules if not r.ok] == ["whatsapp_template"]

    result = await queue(client, tenant, answer.id)
    assert result["outcome"] == "queued", failed_rules(result)
    await jobs.run(db_session)
    assert FakeWhatsApp.sent[-1].text == "Here is the demo link: https://acme.example/demo"


async def test_stop_suppresses_the_number_and_cancels_queued_messages(
    client, tenant, db_session, jobs
):
    world = await wa_world(db_session, tenant)
    template = await approved_template(db_session, world)
    world.draft.whatsapp_template_id = template.id
    world.draft.template_params = ["Mr Rao", "Asha Verma", "Acme Software"]
    await db_session.commit()
    assert (await queue(client, tenant, world.draft.id))["outcome"] == "queued"

    resp = await webhook(client, messages=[text_message("STOP")])
    assert resp.json()["messages"] == ["recorded"]
    record = await db_session.scalar(select(SuppressionRecord))
    assert (record.channel, record.value, record.source) == ("whatsapp", PHONE, "reply")
    await db_session.refresh(world.contact)
    assert world.contact.whatsapp_opt_in is False
    await db_session.refresh(world.target)
    assert world.target.status == "declined"
    assert not (await consent.can_contact(db_session, world.org, world.contact, "whatsapp")).allowed
    assert (await consent.can_contact(db_session, world.org, world.contact, "email")).allowed

    # The send job and the conversation pipeline (11A); a keyword STOP stays WhatsApp-only.
    assert await jobs.run(db_session) == ["succeeded", "succeeded"]
    assert (await consent.can_contact(db_session, world.org, world.contact, "email")).allowed
    assert FakeWhatsApp.sent == []  # the queued message never left
    log = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.direction == "outbound")
    )
    assert log.status == "cancelled"


async def test_hindi_stop_request_from_an_unknown_number(client, tenant, db_session):
    world = await wa_world(db_session, tenant)
    resp = await webhook(
        client,
        messages=[
            text_message("बंद करो", sender="919811112222"),
            text_message("Who is this?", sender="919833334444"),
        ],
    )
    assert resp.json()["messages"] == ["unmatched", "unmatched"]
    record = await db_session.scalar(select(SuppressionRecord))
    assert (record.value, record.channel) == ("+919811112222", "whatsapp")
    listed = (await client.get("/whatsapp/unmatched", headers=tenant.a)).json()
    assert {(u["from_phone"], u["stop_request"]) for u in listed} == {
        ("+919811112222", True),
        ("+919833334444", False),
    }
    assert (await client.get("/whatsapp/unmatched", headers=tenant.b)).json() == []
    assert world.org is not None


async def test_media_is_stored_as_type_only(client, tenant, db_session):
    await wa_world(db_session, tenant)
    image = text_message(
        "", kind="image", id="MEDIA-123", caption="Our fee register", mime_type="image/jpeg"
    )
    await webhook(client, messages=[image])
    log = await db_session.scalar(select(CommunicationLog))
    assert log.body == "Our fee register" and log.data["media_type"] == "image"
    assert "MEDIA-123" not in json.dumps(log.data) and "MEDIA-123" not in log.body


async def test_message_to_a_number_we_do_not_own_is_ignored(client, tenant, db_session):
    await wa_world(db_session, tenant)
    resp = await webhook(
        client,
        value={
            "metadata": {"phone_number_id": "SOMEONE_ELSE"},
            "messages": [text_message("Hello")],
        },
    )
    assert resp.json()["messages"] == ["not_ours"]
    assert await db_session.scalar(select(func.count()).select_from(CommunicationLog)) == 0


async def test_editing_keeps_the_template_and_refreshes_its_values(client, tenant, db_session):
    world = await wa_world(db_session, tenant)
    template = await approved_template(
        db_session,
        world,
        name="with_message",
        body="Hello {{1}}. {{2}} ({{3}})",
        variables=["contact_name", "message", "custom"],
    )
    await client.post(
        f"/drafts/{world.draft.id}/whatsapp-template",
        json={"template_id": str(template.id), "params": [None, None, "reply YES"]},
        headers=tenant.a,
    )
    edited = await client.patch(
        f"/drafts/{world.draft.id}", json={"body": "A shorter\nnote."}, headers=tenant.a
    )
    assert edited.status_code == 200, edited.text
    new = edited.json()
    assert new["version"] == 2 and new["whatsapp_template_id"] == str(template.id)
    assert new["template_params"] == ["Mr Rao", "A shorter note.", "reply YES"]
