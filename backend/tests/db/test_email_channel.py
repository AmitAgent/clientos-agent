"""Email channel (9A, 9C, 9D, 9G) through the API, the send job and Mailpit: rendering and
sending, the allow-list, retries that never send twice, address validation, unsubscribe, and
replies coming back into the conversation."""

import uuid
from datetime import timedelta
from email.message import EmailMessage as Mime

import httpx
from sqlalchemy import select

from app.core.config import get_settings
from app.core.events import MESSAGE_RECEIVED, dispatcher
from app.integrations.email.base import EmailMessage
from app.integrations.email.fake import FakeEmailProvider
from app.integrations.email.smtp import SmtpProvider
from app.jobs.ingest_email import poll_mailpit
from app.jobs.runner import process_job
from app.models.campaign import CampaignTarget
from app.models.communication import CommunicationChannel, CommunicationLog
from app.models.email import UnmatchedEmail
from app.models.lead import Lead
from app.models.message_draft import MessageDraft
from app.services import consent, dispatch, inbound_email
from app.services.email_render import new_message_id
from tests.db.test_outreach import (  # noqa: F401  fixtures and helpers (pytest finds fixtures here)
    DAYTIME,
    api_app,
    channel,
    client,
    drafted_campaign,
    fakes,
    jobs,
    org_with_contact,
    sessions,
    tenant,
)
from tests.helpers.mailpit import mailpit_search


async def queued_email(client, tenant, db_session, sessions):
    """A drafted, approved and queued first touch; returns (world, log)."""
    world = await drafted_campaign(client, tenant, db_session, sessions)
    await client.post(f"/drafts/{world.draft['id']}/approve", headers=tenant.a)
    resp = await client.post(f"/drafts/{world.draft['id']}/queue", headers=tenant.a)
    assert resp.status_code == 200 and resp.json()["outcome"] == "queued", resp.text
    log = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.draft_id == uuid.UUID(world.draft["id"]))
    )
    return world, log


async def sent_email(client, tenant, db_session, sessions, jobs):
    world, log = await queued_email(client, tenant, db_session, sessions)
    assert await jobs.run(db_session) == ["succeeded"]
    await db_session.refresh(log)
    return world, log


# --- 9A ------------------------------------------------------------------------------------------


async def test_approved_email_is_rendered_and_sent_once_by_the_job(
    client, tenant, db_session, sessions, jobs
):
    world, log = await queued_email(client, tenant, db_session, sessions)
    assert log.status == "queued" and log.data["job_id"] and len(jobs.ids) == 1
    job_id = jobs.ids[0]
    assert await jobs.run(db_session) == ["succeeded"]

    (message,) = FakeEmailProvider.sent
    await db_session.refresh(log)
    assert log.status == "sent" and log.provider_message_id == message.headers["Message-ID"]
    assert message.headers["Message-ID"] == log.data["message_id"]
    assert message.reply_to == f"asha+{log.id.hex}@acme.example"
    url = log.data["unsubscribe_url"]
    assert url.startswith(get_settings().public_base_url) and "/u/" in url
    assert (
        message.headers["List-Unsubscribe"]
        == f"<{url}>, <mailto:asha@acme.example?subject=unsubscribe>"
    )
    assert message.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert message.text.startswith(world.draft["body"].rstrip())
    assert "Asha Verma, Acme Software" in message.text and f"Unsubscribe: {url}" in message.text
    assert f'href="{url}"' in message.html and "<p>Dear Mr Rao,</p>" in message.html

    # Retrying: the finished job does nothing, and delivering the same log again sends nothing.
    assert await process_job(db_session, job_id, 2) == "succeeded"
    again = await dispatch.deliver_email(db_session, tenant.ws_a, log.id, get_settings())
    assert again == {"skipped": "already sent"} and len(FakeEmailProvider.sent) == 1
    assert (
        await db_session.scalar(
            select(CommunicationLog).where(CommunicationLog.draft_id == log.draft_id).limit(2)
        )
    ).id == log.id  # one communication log per send


async def test_an_interrupted_send_is_never_repeated(client, tenant, db_session, sessions, jobs):
    _, log = await queued_email(client, tenant, db_session, sessions)
    log.status = "sending"  # a worker died after handing it to the provider
    await db_session.commit()
    assert await jobs.run(db_session) == ["succeeded"]
    await db_session.refresh(log)
    assert log.status == "failed" and "not sent again" in log.error
    assert FakeEmailProvider.sent == []


async def test_a_temporary_failure_is_retried(client, tenant, db_session, sessions, jobs):
    _, log = await queued_email(client, tenant, db_session, sessions)
    (job_id,) = jobs.ids
    FakeEmailProvider.fail_with = ("421 try later", False)
    assert await process_job(db_session, job_id, 1) == "retry"
    await db_session.refresh(log)
    assert log.status == "queued" and log.error == "421 try later"
    FakeEmailProvider.fail_with = None
    assert await process_job(db_session, job_id, 2) == "succeeded"
    await db_session.refresh(log)
    assert log.status == "sent" and len(FakeEmailProvider.sent) == 1


async def test_recipient_outside_the_allow_list_is_blocked_in_dev(
    client, tenant, db_session, sessions, jobs, monkeypatch
):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    monkeypatch.setattr(get_settings(), "allowed_recipients", "me@gmail.com,@acme.example")
    await client.post(f"/drafts/{world.draft['id']}/approve", headers=tenant.a)
    result = (await client.post(f"/drafts/{world.draft['id']}/queue", headers=tenant.a)).json()
    assert result["outcome"] == "denied"
    failed = [r for r in result["decision"]["rules"] if not r["ok"]]
    assert [r["rule"] for r in failed] == ["allowed_recipient"]
    assert "office@sunrise.example.in" in failed[0]["message"]
    assert jobs.ids == [] and FakeEmailProvider.sent == []


async def test_a_suppression_after_queueing_cancels_the_send(
    client, tenant, db_session, sessions, jobs
):
    world, log = await queued_email(client, tenant, db_session, sessions)
    await consent.add_suppression(
        db_session,
        tenant.ws_a,
        identifier_type="email",
        value="office@sunrise.example.in",
        reason="Asked us by phone",
    )
    await db_session.commit()
    assert await jobs.run(db_session) == ["succeeded"]
    await db_session.refresh(log)
    draft = await db_session.get(MessageDraft, log.draft_id)
    assert log.status == "cancelled" and draft.status == "cancelled"
    assert FakeEmailProvider.sent == []


async def test_follow_ups_thread_on_the_earlier_message(client, tenant, db_session, sessions, jobs):
    world, first = await sent_email(client, tenant, db_session, sessions, jobs)
    follow = MessageDraft(
        workspace_id=tenant.ws_a,
        organization_id=world.org.id,
        contact_id=world.contact.id,
        campaign_id=uuid.UUID(world.campaign["id"]),
        channel="email",
        kind="follow_up",
        subject="Re: Fee receipts",
        body="Dear Mr Rao,\n\nA short follow-up.\n\nRegards,\nAsha Verma, Acme Software",
        status="approved",
        lint={"company": "Acme Software"},
    )
    db_session.add(follow)
    await db_session.commit()
    result = await dispatch.dispatch_message(
        db_session, follow, get_settings(), now=DAYTIME + timedelta(minutes=5)
    )
    assert result.outcome == "queued", [r.as_dict() for r in result.evaluation.rules]
    await db_session.commit()
    await jobs.run(db_session)
    second = FakeEmailProvider.sent[-1]
    assert second.headers["In-Reply-To"] == first.data["message_id"]
    assert second.headers["References"] == first.data["message_id"]


async def test_smtp_delivers_to_mailpit():
    """The dev sink: a real SMTP send lands in Mailpit (make infra-up; CI runs Mailpit too)."""
    settings = get_settings()
    subject = f"ClientOS SMTP check {uuid.uuid4().hex[:8]}"
    result = await SmtpProvider(settings).send(
        EmailMessage(
            to="office@sunrise.example.in",
            from_address="asha@acme.example",
            from_name="Asha Verma",
            subject=subject,
            text="Hello from the SMTP adapter.",
            html="<p>Hello from the SMTP adapter.</p>",
            headers={"Message-ID": new_message_id("asha@acme.example")},
        )
    )
    found = await mailpit_search(settings, subject)
    assert found and found[0]["MessageID"] == result.provider_message_id.strip("<>")


# --- 9C ------------------------------------------------------------------------------------------


async def test_contact_emails_are_validated_on_save(client, tenant, db_session):
    org, _ = await org_with_contact(db_session, tenant.ws_a)
    base = f"/organizations/{org.id}/contacts"
    bad = (
        await client.post(base, json={"email": "rao@school.nomx.example"}, headers=tenant.a)
    ).json()
    assert bad["email_validity"] == "invalid" and "no MX" in bad["email_validity_reason"]
    good = (await client.post(base, json={"email": "info@school.example"}, headers=tenant.a)).json()
    assert good["email_validity"] == "valid" and good["email_role_account"] is True
    assert good["email_checked_at"]
    rechecked = await client.post(f"{base}/{good['id']}/validate-email", headers=tenant.a)
    assert rechecked.status_code == 200 and rechecked.json()["email_validity"] == "valid"


async def test_an_invalid_address_is_not_sendable(
    client, tenant, db_session, sessions, jobs, monkeypatch
):
    world = await drafted_campaign(client, tenant, db_session, sessions)
    world.contact.email = "office@sunrise.nomx.example"
    world.contact.email_checked_at = None
    await db_session.commit()
    monkeypatch.setattr(get_settings(), "allowed_recipients", "@example")
    await client.post(f"/drafts/{world.draft['id']}/approve", headers=tenant.a)
    # Never checked, so the decision allows it; the send job checks it first and cancels.
    result = (await client.post(f"/drafts/{world.draft['id']}/queue", headers=tenant.a)).json()
    assert result["outcome"] == "queued"
    await jobs.run(db_session)
    await db_session.refresh(world.contact)
    assert world.contact.email_validity == "invalid" and FakeEmailProvider.sent == []
    log = await db_session.scalar(select(CommunicationLog))
    assert log.status == "cancelled" and "invalid" in log.error


# --- 9D ------------------------------------------------------------------------------------------


async def test_unsubscribe_link_suppresses_and_cancels_queued_mail(
    client, tenant, db_session, sessions, jobs
):
    world, log = await queued_email(client, tenant, db_session, sessions)
    url = log.data["unsubscribe_url"]
    path = url[len(get_settings().public_base_url) :]

    page = await client.get(path)  # no login
    assert page.status_code == 200 and "office@sunrise.example.in" in page.text
    assert "<form" in page.text
    assert (await consent.can_contact(db_session, world.org, world.contact, "email")).allowed

    done = await client.post(path, content="List-Unsubscribe=One-Click")
    assert done.status_code == 200 and "unsubscribed" in done.text
    await db_session.refresh(log)
    assert log.status == "cancelled"
    draft = await db_session.get(MessageDraft, log.draft_id)
    target = await db_session.get(CampaignTarget, draft.target_id)
    assert draft.status == "cancelled" and target.status == "declined"
    lead = await db_session.scalar(select(Lead).where(Lead.organization_id == world.org.id))
    assert lead.stage == "do_not_contact"
    decision = await consent.can_contact(db_session, world.org, world.contact, "email")
    assert not decision.allowed
    assert {b.code for b in decision.blocks} >= {"email_suppressed", "lead_do_not_contact"}

    assert await jobs.run(db_session) == ["succeeded"]
    assert FakeEmailProvider.sent == []  # the queued mail never left
    assert (await client.post(path)).status_code == 200  # a second click is harmless


async def test_tampered_unsubscribe_token_is_rejected(client, tenant, db_session, sessions):
    _, log = await queued_email(client, tenant, db_session, sessions)
    path = log.data["unsubscribe_url"][len(get_settings().public_base_url) :]
    tampered = path[:-3] + ("AAA" if not path.endswith("AAA") else "BBB")
    assert (await client.get(tampered)).status_code == 400
    assert (await client.post(tampered)).status_code == 400
    assert (await client.post("/u/not-a-token")).status_code == 400


# --- 9G ------------------------------------------------------------------------------------------


def reply_to(message, *, body="Yes, please call me on Monday.", headers=None, to=None, sender=None):
    mime = Mime()
    mime["From"] = sender or "Mr Rao <office@sunrise.example.in>"
    mime["To"] = to or message.reply_to
    mime["Subject"] = f"Re: {message.subject}"
    mime["Message-ID"] = f"<{uuid.uuid4().hex}@sunrise.example.in>"
    mime["Date"] = "Mon, 14 Dec 2026 12:00:00 +0530"
    for name, value in (headers or {}).items():
        mime[name] = value
    mime.set_content(f"{body}\n\nOn Mon, 14 Dec 2026, Asha Verma wrote:\n> {message.text[:40]}")
    return mime.as_bytes()


async def test_a_reply_attaches_to_the_conversation(client, tenant, db_session, sessions, jobs):
    world, sent = await sent_email(client, tenant, db_session, sessions, jobs)
    (message,) = FakeEmailProvider.sent
    events = []
    dispatcher.subscribe(MESSAGE_RECEIVED, events.append)
    try:
        raw = reply_to(message, headers={"In-Reply-To": message.headers["Message-ID"]})
        result = await inbound_email.ingest(db_session, raw, "test")
        await db_session.commit()
        await inbound_email.publish(result)
    finally:
        dispatcher.unsubscribe(MESSAGE_RECEIVED, events.append)
    assert result.result == "recorded"
    reply = result.log
    assert reply.session_id == sent.session_id and reply.organization_id == world.org.id
    assert reply.direction == "inbound" and reply.body == "Yes, please call me on Monday."
    assert reply.data["quoted_removed"] and reply.data["reply_to_log_id"] == str(sent.id)
    target = await db_session.scalar(select(CampaignTarget))
    assert target.status == "replied"
    assert events == [result.event] and events[0]["communication_log_id"] == str(reply.id)

    timeline = (
        await client.get(f"/organizations/{world.org.id}/communications", headers=tenant.a)
    ).json()["items"]
    assert [i["direction"] for i in timeline] == ["inbound", "outbound"]

    again = await inbound_email.ingest(db_session, raw, "test")
    assert again.result == "duplicate"


async def test_plus_address_matches_without_thread_headers_and_auto_replies_are_flagged(
    client, tenant, db_session, sessions, jobs
):
    _, sent = await sent_email(client, tenant, db_session, sessions, jobs)
    (message,) = FakeEmailProvider.sent
    raw = reply_to(message, body="I am out of office.", headers={"Auto-Submitted": "auto-replied"})
    result = await inbound_email.ingest(db_session, raw, "test")
    assert result.result == "recorded" and result.log.session_id == sent.session_id
    assert result.log.data["auto_reply"] and result.event["auto_reply"]
    target = await db_session.scalar(select(CampaignTarget))
    assert target.status == "sent"  # an auto-reply is not a reply


async def test_unknown_sender_lands_in_unmatched(client, tenant, db_session, sessions, jobs):
    await sent_email(client, tenant, db_session, sessions, jobs)
    (message,) = FakeEmailProvider.sent
    stranger = reply_to(message, to="asha@acme.example", sender="someone@elsewhere.example")
    assert (await inbound_email.ingest(db_session, stranger, "test")).result == "unmatched"
    known = reply_to(message, to="asha@acme.example", body="New question")  # known contact
    assert (await inbound_email.ingest(db_session, known, "test")).result == "recorded"
    not_ours = reply_to(message, to="someone@unrelated.example", sender="x@elsewhere.example")
    assert (await inbound_email.ingest(db_session, not_ours, "test")).result == "not_ours"
    await db_session.commit()
    listed = (await client.get("/communications/unmatched", headers=tenant.a)).json()
    assert [u["from_address"] for u in listed] == ["someone@elsewhere.example"]
    assert (await client.get("/communications/unmatched", headers=tenant.b)).json() == []
    assert await db_session.scalar(select(UnmatchedEmail.source)) == "test"


async def test_reply_sent_through_mailpit_is_ingested(client, tenant, db_session, sessions, jobs):
    """End to end with the dev sink: the reply is sent by SMTP to Mailpit and read back."""
    world, sent = await sent_email(client, tenant, db_session, sessions, jobs)
    (message,) = FakeEmailProvider.sent
    settings = get_settings()
    raw = reply_to(message, headers={"In-Reply-To": message.headers["Message-ID"]})
    import smtplib

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        smtp.sendmail("office@sunrise.example.in", [message.reply_to], raw)
    counts = await poll_mailpit(db_session, settings)
    assert counts.get("recorded", 0) >= 1, counts
    reply = await db_session.scalar(
        select(CommunicationLog).where(
            CommunicationLog.direction == "inbound", CommunicationLog.session_id == sent.session_id
        )
    )
    assert reply is not None and reply.provider == "mailpit"
    assert reply.body == "Yes, please call me on Monday."
    async with httpx.AsyncClient() as http:  # read: polling again does not ingest it twice
        assert (await poll_mailpit(db_session, settings, http)).get("recorded", 0) == 0


async def test_approved_draft_appears_in_mailpit(client, tenant, db_session, sessions, jobs):
    """9A end to end: draft, approval, dispatch, the send job, the SMTP adapter, Mailpit."""
    world = await drafted_campaign(client, tenant, db_session, sessions)
    row = await db_session.scalar(select(CommunicationChannel))
    row.provider = "smtp"
    draft = await db_session.get(MessageDraft, uuid.UUID(world.draft["id"]))
    draft.subject = f"Fee receipts {uuid.uuid4().hex[:8]}"
    await db_session.commit()
    await client.post(f"/drafts/{draft.id}/approve", headers=tenant.a)
    queued = (await client.post(f"/drafts/{draft.id}/queue", headers=tenant.a)).json()
    assert queued["outcome"] == "queued", queued
    assert await jobs.run(db_session) == ["succeeded"]
    log = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.draft_id == draft.id)
    )
    assert log.status == "sent" and log.provider == "smtp"
    (found,) = await mailpit_search(get_settings(), draft.subject)
    assert found["MessageID"] == log.provider_message_id.strip("<>")
    assert found["To"][0]["Address"] == "office@sunrise.example.in"
