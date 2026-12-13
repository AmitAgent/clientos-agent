"""Post-MVP channels (17A-17D): SMS with DLT templates and stop keywords, website forms and
LinkedIn as human-assisted tasks with pasted replies, and Messenger / Instagram inbound-first
messaging with the reply window."""

import hashlib
import hmac
import json
import uuid
from datetime import timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import get_settings
from app.integrations.sms.fake import FakeSms
from app.integrations.social.fake import FakeSocial
from app.integrations.social.meta import parse_webhook
from app.models.campaign import Campaign
from app.models.communication import CommunicationChannel, CommunicationLog, ConversationSession
from app.models.conversation import MessageClassification
from app.models.lead import Lead
from app.models.message_draft import MessageDraft
from app.models.sms_template import SmsTemplate
from app.models.suppression_record import SuppressionRecord
from app.models.unmatched_inbound import UnmatchedInbound
from app.services.conversation_pipeline import process_inbound
from app.services.conversations import ConversationDeps
from tests.db.test_outreach import (  # noqa: F401  fixtures and helpers
    DAYTIME,
    api_app,
    client,
    fakes,
    jobs,
    org_with_contact,
    sessions,
    tenant,
)
from tests.helpers.conversation import conversation_llm, label

PHONE = "+919876543210"
SMS_SECRET = "sms-secret"
APP_SECRET = "meta-app-secret"
SMS_BODY = "Dear Mr Rao, Acme Software can send fee receipts to parents. Reply STOP to opt out."
TEMPLATE = "Dear {#var#}, {#var#} can send fee receipts to parents. Reply STOP to opt out."


@pytest.fixture(autouse=True)
def channels_on(monkeypatch, fakes):  # after fakes, which sets the allow-list
    FakeSms.reset()
    FakeSocial.reset()
    settings = get_settings()
    monkeypatch.setattr(settings, "allowed_recipients", f"@example.in,{PHONE}")
    monkeypatch.setattr(settings, "sms_dlt_entity_id", "1101000000000000001")
    monkeypatch.setattr(settings, "sms_webhook_secret", SecretStr(SMS_SECRET))
    monkeypatch.setattr(settings, "whatsapp_app_secret", SecretStr(APP_SECRET))
    monkeypatch.setattr(settings, "whatsapp_verify_token", SecretStr("verify-me"))
    yield
    FakeSms.reset()
    FakeSocial.reset()


async def world(db_session, tenant, kind, *, body=SMS_BODY, settings=None, **contact):
    org, person = await org_with_contact(db_session, tenant.ws_a, **contact)
    channel = CommunicationChannel(
        workspace_id=tenant.ws_a,
        kind=kind,
        name=kind,
        provider="fake",
        sender_address="ACMESW" if kind == "sms" else None,
        settings=settings or {},
    )
    campaign = Campaign(workspace_id=tenant.ws_a, name=kind, channel=kind, status="active")
    db_session.add_all([channel, campaign])
    await db_session.flush()
    draft = MessageDraft(
        workspace_id=tenant.ws_a,
        organization_id=org.id,
        contact_id=person.id,
        campaign_id=campaign.id,
        channel=kind,
        body=body,
        status="approved",
        lint={"company": "Acme Software"},
    )
    db_session.add(draft)
    await db_session.commit()
    return org, person, channel, draft


async def queue(client, tenant, draft_id):
    resp = await client.post(f"/drafts/{draft_id}/queue", headers=tenant.a)
    assert resp.status_code == 200, resp.text
    return resp.json()


def failed(result):
    return sorted(r["rule"] for r in result["decision"]["rules"] if not r["ok"])


def message(result, rule):
    return next(r["message"] for r in result["decision"]["rules"] if r["rule"] == rule)


async def register(client, tenant, **body):
    values = {
        "name": "fee_receipts",
        "body": TEMPLATE,
        "status": "registered",
        "dlt_template_id": "1107000000000000001",
    } | body
    return await client.post("/sms/templates", json=values, headers=tenant.a)


# --- 17A: SMS ----------------------------------------------------------------------------------


async def test_sms_without_a_registered_template_is_blocked(client, tenant, db_session):
    _, _, _, draft = await world(db_session, tenant, "sms", sms_opt_in=True)
    pending = await register(client, tenant, status="pending", dlt_template_id=None)
    assert pending.status_code == 201
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "denied" and failed(result) == ["sms_template"]
    assert FakeSms.sent == []

    # A template that does not match the text does not help either.
    await register(client, tenant, name="other", body="Your OTP is {#var#}.")
    result = await queue(client, tenant, draft.id)
    assert failed(result) == ["sms_template"]


async def test_a_registered_template_needs_its_dlt_id(client, tenant):
    resp = await register(client, tenant, dlt_template_id=None)
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "dlt_id_required"


async def test_matching_sms_goes_with_its_dlt_ids(client, tenant, db_session):
    _, _, _, draft = await world(db_session, tenant, "sms", sms_opt_in=True)
    assert (await register(client, tenant)).status_code == 201
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "sent", failed(result)
    [message] = FakeSms.sent
    assert (message.to, message.header) == (PHONE, "ACMESW")
    assert (message.dlt_template_id, message.dlt_entity_id) == (
        "1107000000000000001",
        "1101000000000000001",
    )
    log = await db_session.scalar(select(CommunicationLog).where(CommunicationLog.channel == "sms"))
    assert log.status == "sent" and log.data["dlt_template_id"] == "1107000000000000001"
    assert (log.data["sms_parts"], log.data["cost_inr"]) == (1, 0.25)  # cost recorded


async def test_a_variable_is_limited_to_thirty_characters():
    template = SmsTemplate(name="t", body="Hello {#var#}, see you.")
    assert template.matches("Hello Mr Rao, see you.")
    assert not template.matches("Hello " + "x" * 31 + ", see you.")
    assert not template.matches("Hello Mr Rao, see you soon.")


async def test_sms_without_opt_in_is_blocked_with_no_task(client, tenant, db_session):
    _, _, _, draft = await world(db_session, tenant, "sms")
    await register(client, tenant)
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "denied" and "consent" in failed(result)
    assert result.get("task") is None


async def sms_webhook(client, payload, secret=SMS_SECRET):
    return await client.post(
        "/webhooks/sms/fake",
        content=json.dumps(payload),
        headers={"X-SMS-Webhook-Secret": secret},
    )


async def test_sms_stop_reply_suppresses_the_number(client, tenant, db_session, jobs):
    _, person, _, draft = await world(db_session, tenant, "sms", sms_opt_in=True)
    await register(client, tenant)
    await queue(client, tenant, draft.id)

    assert (await sms_webhook(client, {}, secret="wrong")).status_code == 403
    reply = {"from": PHONE, "to": "ACMESW", "text": "बंद करो", "id": "in-1"}
    resp = await sms_webhook(
        client, {"messages": [reply], "statuses": [{"id": "sms-fake-1", "status": "delivered"}]}
    )
    assert resp.status_code == 200 and resp.json()["results"] == ["recorded", "status_delivered"]
    again = await sms_webhook(client, {"messages": [reply]})
    assert again.json()["results"] == ["duplicate"]

    record = await db_session.scalar(select(SuppressionRecord))
    assert (record.channel, record.value, record.source) == ("sms", PHONE, "reply")
    await db_session.refresh(person)
    assert person.sms_opt_in is False
    inbound = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.direction == "inbound")
    )
    assert inbound.channel == "sms" and inbound.data["stop_request"] is True
    outbound = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.direction == "outbound")
    )
    assert outbound.status == "delivered"


async def test_sms_from_an_unknown_number_waits_for_assignment(client, tenant, db_session):
    org, person, _, _ = await world(db_session, tenant, "sms", sms_opt_in=True)
    reply = {"from": "+919811111111", "to": "ACMESW", "text": "Who is this?", "id": "in-2"}
    assert (await sms_webhook(client, {"messages": [reply]})).json()["results"] == ["unmatched"]
    [row] = (await client.get("/communications/inbound", headers=tenant.a)).json()
    assert row["sender"] == "+919811111111" and row["body"] == "Who is this?"
    assert (await client.get("/communications/inbound", headers=tenant.b)).json() == []

    resp = await client.post(
        f"/communications/inbound/{row['id']}/assign",
        json={"contact_id": str(person.id)},
        headers=tenant.a,
    )
    assert resp.status_code == 200 and resp.json()["results"] == ["recorded"]
    log = await db_session.get(
        CommunicationLog,
        uuid.UUID(resp.json()["communication_log_id"][0])
        if False
        else uuid.UUID(resp.json()["communication_log_ids"][0]),
    )
    assert log.contact_id == person.id and log.body == "Who is this?"
    again = await client.post(
        f"/communications/inbound/{row['id']}/assign",
        json={"contact_id": str(person.id)},
        headers=tenant.a,
    )
    assert again.status_code == 409


# --- 17B, 17C: website forms and LinkedIn ---------------------------------------------------------


async def test_a_form_message_becomes_a_task_with_the_form_link(client, tenant, db_session):
    org, _, _, draft = await world(db_session, tenant, "form")
    org.website = "https://sunrise.example.in"
    org.contact_form_url = "https://sunrise.example.in/contact"
    await db_session.commit()
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "task" and failed(result) == ["human_sends"]
    task = result["task"]
    assert task["link"] == "https://sunrise.example.in/contact" and task["channel"] == "form"

    done = await client.post(f"/tasks/{task['id']}/done", headers=tenant.a)
    assert done.status_code == 200
    log = await db_session.get(CommunicationLog, uuid.UUID(done.json()["communication_log_id"]))
    assert (log.channel, log.provider, log.status) == ("form", "manual", "sent")


async def test_an_organization_without_a_website_cannot_get_a_form_message(
    client, tenant, db_session
):
    _, _, _, draft = await world(db_session, tenant, "form")
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "denied" and failed(result) == ["consent", "human_sends"]
    assert "no website" in message(result, "consent")


async def test_a_do_not_contact_block_stops_form_and_linkedin(client, tenant, db_session):
    org, person, _, draft = await world(
        db_session, tenant, "linkedin", linkedin_url="https://www.linkedin.com/in/rao"
    )
    resp = await client.post(
        "/suppressions",
        json={
            "identifier_type": "email",
            "value": person.email,
            "channel": "any",
            "reason": "Asked us not to write.",
        },
        headers=tenant.a,
    )
    assert resp.status_code == 201, resp.text
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "denied" and "consent" in failed(result)
    assert "is suppressed" in message(result, "consent") and result["task"] is None


async def test_linkedin_task_and_a_pasted_reply_is_classified(
    client, tenant, db_session, jobs, sessions
):
    _, person, _, draft = await world(
        db_session, tenant, "linkedin", linkedin_url="https://www.linkedin.com/in/rao"
    )
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "task"
    assert result["task"]["link"] == "https://www.linkedin.com/in/rao"
    await client.post(f"/tasks/{result['task']['id']}/done", headers=tenant.a)

    resp = await client.post(
        "/communications/paste",
        json={
            "contact_id": str(person.id),
            "channel": "linkedin",
            "body": "Interesting. Please send the pricing.",
        },
        headers=tenant.a,
    )
    assert resp.status_code == 201, resp.text
    log = await db_session.get(CommunicationLog, uuid.UUID(resp.json()["communication_log_ids"][0]))
    assert (log.channel, log.direction, log.provider) == ("linkedin", "inbound", "pasted")
    sent = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.direction == "outbound")
    )
    assert log.session_id == sent.session_id  # the same conversation
    assert len(jobs.ids) == 1  # message.received queued the conversation pipeline

    # The pipeline classifies it like any reply and the conversation is linked to the lead.
    llm = conversation_llm(label("pricing_request", 0.92, evidence="Please send the pricing"))
    deps = ConversationDeps(settings=get_settings(), llm=llm, session_factory=sessions)
    result = await process_inbound(db_session, tenant.ws_a, log.id, deps)
    assert result["label"] == "pricing_request"
    row = await db_session.scalar(
        select(MessageClassification).where(MessageClassification.communication_log_id == log.id)
    )
    assert row.label == "pricing_request"
    conversation = await db_session.get(ConversationSession, log.session_id)
    lead = await db_session.scalar(
        select(Lead).where(Lead.organization_id == person.organization_id)
    )
    assert lead is not None and conversation.lead_id == lead.id
    other = await client.post(
        "/communications/paste",
        json={"contact_id": str(person.id), "body": "x"},
        headers=tenant.b,
    )
    assert other.status_code == 404


# --- 17D: Messenger and Instagram --------------------------------------------------------------


def meta_payload(sender="PSID-1", text="Hi, do you work with schools?", mid="m_1", obj="page"):
    return {
        "object": obj,
        "entry": [
            {
                "id": "PAGE-1",
                "messaging": [
                    {
                        "sender": {"id": sender},
                        "recipient": {"id": "PAGE-1"},
                        "timestamp": int(DAYTIME.timestamp() * 1000),
                        "message": {"mid": mid, "text": text},
                    }
                ],
            }
        ],
    }


async def meta_webhook(client, payload, secret=APP_SECRET):
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return await client.post(
        "/webhooks/meta", content=body, headers={"X-Hub-Signature-256": signature}
    )


def test_parse_skips_echoes_and_other_objects():
    payload = meta_payload()
    payload["entry"][0]["messaging"].append(
        {"sender": {"id": "PAGE-1"}, "message": {"mid": "m_2", "is_echo": True, "text": "x"}}
    )
    [event] = parse_webhook(payload)
    assert (event.platform, event.sender_id, event.account_id) == ("messenger", "PSID-1", "PAGE-1")
    assert parse_webhook({"object": "whatsapp_business_account"}) == []
    assert parse_webhook(meta_payload(obj="instagram"))[0].platform == "instagram"


async def test_meta_webhook_checks_the_signature(client):
    assert (await meta_webhook(client, meta_payload(), secret="wrong")).status_code == 403
    ok = await client.get(
        "/webhooks/meta",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"},
    )
    assert ok.status_code == 200 and ok.text == "42"


async def test_messenger_first_message_is_a_task_then_a_reply_goes_in_the_window(
    client, tenant, db_session, jobs, monkeypatch
):
    org, person, channel, draft = await world(
        db_session, tenant, "messenger", settings={"account_id": "PAGE-1"}
    )
    # Nobody wrote yet, and the contact has no Messenger id: blocked, with nowhere to send.
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "denied" and "consent" in failed(result)
    assert "no messenger id" in message(result, "consent")

    # They write to the page; the unknown sender waits until the owner links them.
    assert (await meta_webhook(client, meta_payload())).json()["results"] == ["unmatched"]
    row = await db_session.scalar(select(UnmatchedInbound))
    resp = await client.post(
        f"/communications/inbound/{row.id}/assign",
        json={"contact_id": str(person.id)},
        headers=tenant.a,
    )
    assert resp.status_code == 200
    await db_session.refresh(person)
    assert person.messenger_id == "PSID-1"

    # Their next message matches directly.
    again = await meta_webhook(client, meta_payload(text="Also, what does it cost?", mid="m_3"))
    assert again.json()["results"] == ["recorded"]

    # Inside the window the reply goes automatically.
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "sent", failed(result)
    [sent] = FakeSocial.sent
    assert (sent.platform, sent.account_id, sent.recipient_id) == ("messenger", "PAGE-1", "PSID-1")


async def test_a_stale_conversation_is_outside_the_window(client, tenant, db_session):
    org, person, _, draft = await world(
        db_session,
        tenant,
        "instagram",
        settings={"account_id": "IG-1"},
        instagram_id="IGSID-1",
    )
    old = CommunicationLog(
        workspace_id=tenant.ws_a,
        organization_id=org.id,
        contact_id=person.id,
        channel="instagram",
        direction="inbound",
        body="Hello",
        status="received",
        occurred_at=DAYTIME - timedelta(hours=30),
    )
    db_session.add(old)
    await db_session.commit()
    result = await queue(client, tenant, draft.id)
    assert result["outcome"] == "task" and failed(result) == ["social_window"]
    assert "Instagram" in result["task"]["title"]
    assert FakeSocial.sent == []
