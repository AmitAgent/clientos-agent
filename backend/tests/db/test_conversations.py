"""Conversation intelligence (11A-11G) through the services and the API: identity resolution and
one timeline per contact, the unmatched queue, the classification pipeline, the decline handler,
memory and context, reply drafts with handover flags and objections, and the inbox API."""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.integrations.email.fake import FakeEmailProvider
from app.integrations.embeddings.fake import FakeEmbeddingProvider
from app.integrations.vector.memory import MemoryVectorStore
from app.models.campaign import Campaign, CampaignTarget
from app.models.communication import CommunicationLog, ConversationSession
from app.models.conversation import MessageClassification
from app.models.lead import Lead
from app.models.message_draft import MessageDraft
from app.models.suppression_record import SuppressionRecord
from app.services import communications, consent, conversation_memory, identity_resolution
from app.services.conversation_pipeline import process_inbound
from app.services.conversations import ConversationDeps
from app.services.knowledge import KnowledgeDeps, ingest_document, new_document, set_approval
from app.services.leads import ensure_lead, move_stage
from tests.db.test_outreach import (  # noqa: F401  fixtures and helpers
    DAYTIME,
    api_app,
    channel,
    client,
    fakes,
    jobs,
    org_with_contact,
    sessions,
    tenant,
)
from tests.helpers.conversation import conversation_llm, label

PHONE = "+919876543210"
FAQ = """# FAQ

## Does it work on Android phones?

Yes. The app runs on any Android phone from version 8 and on iPhones, and parents can also use
it from a web browser.

## How long does onboarding take?

Onboarding usually takes two weeks, including staff training.
"""
OBJECTIONS = """# Objections

## too_expensive: "It is too expensive"

We usually start with one small task, so you only pay for what helps. Would you like the owner
to explain, or shall we leave it here?
"""


@pytest.fixture(autouse=True)
def allow(monkeypatch):
    monkeypatch.setattr(get_settings(), "allowed_recipients", f"@example.in,{PHONE}")


@pytest.fixture
def knowledge():
    settings = get_settings().model_copy(
        update={
            "vector_collection_prefix": f"conv_{uuid.uuid4().hex[:8]}",
            "knowledge_min_score": 0.01,
        }
    )
    return KnowledgeDeps(settings, MemoryVectorStore(), FakeEmbeddingProvider(dimensions=128))


async def add_knowledge(db_session, workspace_id, deps, text, doc_type="faq", title="FAQ"):
    document = new_document(
        workspace_id,
        title=title,
        doc_type=doc_type,
        industry=None,
        filename=f"{doc_type}.md",
        fmt="markdown",
        text=text,
        size_bytes=len(text),
    )
    db_session.add(document)
    await db_session.commit()
    await ingest_document(db_session, document, deps)
    await set_approval(db_session, document, True, None, deps)
    return document


async def world(db_session, tenant, *, contacted=True, follow_up=True):
    """A school contacted by email: lead Contacted, a first touch sent, and a follow-up draft
    waiting for approval in an active campaign."""
    org, person = await org_with_contact(db_session, tenant.ws_a, email_opt_in=True)
    email = await channel(db_session, tenant.ws_a)
    lead = await ensure_lead(db_session, org)
    campaign = Campaign(workspace_id=tenant.ws_a, name="C", channel="email", status="active")
    db_session.add(campaign)
    await db_session.flush()
    target = CampaignTarget(
        workspace_id=tenant.ws_a,
        campaign_id=campaign.id,
        organization_id=org.id,
        contact_id=person.id,
        status="sent",
    )
    db_session.add(target)
    await db_session.flush()
    first = None
    if contacted:
        await move_stage(db_session, lead, "contacted", actor="system")
        first = await communications.record_message(
            db_session,
            org,
            channel="email",
            direction="outbound",
            body="Dear Mr Rao, we help schools with fee reminders. How do you collect fees?",
            subject="Fee reminders",
            contact=person,
            address=person.email,
            status="sent",
            campaign_id=campaign.id,
            occurred_at=DAYTIME - timedelta(days=2),
            data={"message_id": "<first@acme.example>"},
        )
    follow = None
    if follow_up:
        follow = MessageDraft(
            workspace_id=tenant.ws_a,
            organization_id=org.id,
            contact_id=person.id,
            campaign_id=campaign.id,
            target_id=target.id,
            channel="email",
            kind="follow_up",
            body="Following up on my note.",
            status="pending_approval",
            lint={"company": "Acme Software"},
        )
        db_session.add(follow)
    await db_session.commit()
    return SimpleNamespace(
        org=org,
        contact=person,
        lead=lead,
        campaign=campaign,
        target=target,
        first=first,
        follow=follow,
        channel=email,
    )


async def inbound(db_session, w, text, *, channel_kind="email", minutes=0, **data):
    log = await communications.record_message(
        db_session,
        w.org,
        channel=channel_kind,
        direction="inbound",
        body=text,
        contact=w.contact,
        subject="Re: Fee reminders" if channel_kind == "email" else None,
        address=w.contact.email if channel_kind == "email" else PHONE,
        provider="test",
        provider_message_id=f"test-{uuid.uuid4().hex}",
        occurred_at=DAYTIME - timedelta(hours=1) + timedelta(minutes=minutes),
        data=data,
    )
    await db_session.commit()
    return log


def deps(sessions, llm=None, knowledge=None, **settings):
    values = get_settings().model_copy(update=settings) if settings else get_settings()
    return ConversationDeps(settings=values, llm=llm, knowledge=knowledge, session_factory=sessions)


async def run(db_session, tenant, log, sessions, llm=None, knowledge=None, **settings):
    return await process_inbound(
        db_session, tenant.ws_a, log.id, deps(sessions, llm, knowledge, **settings)
    )


async def classification(db_session, log):
    return await db_session.scalar(
        select(MessageClassification).where(MessageClassification.communication_log_id == log.id)
    )


async def session_of(db_session, log):
    row = await db_session.get(ConversationSession, log.session_id)
    await db_session.refresh(row)
    return row


async def lead_stage(db_session, w):
    await db_session.refresh(w.lead)
    return w.lead.stage


# --- 11A identity resolution ---------------------------------------------------------------------


async def test_email_and_whatsapp_from_one_contact_share_one_timeline(client, tenant, db_session):
    w = await world(db_session, tenant, contacted=False, follow_up=False)
    by_email = await identity_resolution.resolve(
        db_session, tenant.ws_a, "email", "OFFICE@sunrise.example.in"
    )
    by_phone = await identity_resolution.resolve(
        db_session, tenant.ws_a, "whatsapp", "098765 43210"
    )
    assert by_email.contact.id == by_phone.contact.id == w.contact.id
    assert by_email.conversation.id == by_phone.conversation.id
    assert by_email.conversation.lead_id == w.lead.id  # a known contact writing first: new session

    await inbound(db_session, w, "Email question", channel_kind="email")
    await inbound(db_session, w, "WhatsApp question", channel_kind="whatsapp", minutes=5)
    page = (await client.get("/conversations", headers=tenant.a)).json()
    assert page["total"] == 1
    item = page["items"][0]
    assert item["channels"] == ["email", "whatsapp"] and item["contact_name"] == "Mr Rao"
    detail = (await client.get(f"/conversations/{item['id']}", headers=tenant.a)).json()
    assert [m["body"] for m in detail["messages"]] == ["Email question", "WhatsApp question"]
    assert (await client.get(f"/conversations/{item['id']}", headers=tenant.b)).status_code == 404


async def test_unknown_sender_is_queued_not_guessed_then_assigned(client, tenant, db_session, jobs):
    from app.services import inbound_email

    w = await world(db_session, tenant, contacted=False, follow_up=False)
    assert await identity_resolution.resolve(db_session, tenant.ws_a, "email", "x@other.in") is None
    raw = (
        b"From: Stranger <someone@unknown.example.in>\r\nTo: asha@acme.example\r\n"
        b"Subject: Hello\r\nMessage-ID: <u1@unknown.example.in>\r\n\r\nWho are you?\r\n"
    )
    result = await inbound_email.ingest(db_session, raw, "test")
    await db_session.commit()
    assert result.result == "unmatched"
    unmatched = (await client.get("/communications/unmatched", headers=tenant.a)).json()
    row_id = unmatched[0]["id"] if isinstance(unmatched, list) else unmatched["items"][0]["id"]

    resp = await client.post(
        f"/communications/unmatched/email/{row_id}/assign",
        json={"contact_id": str(w.contact.id)},
        headers=tenant.a,
    )
    assert resp.status_code == 201, resp.text
    log = await db_session.get(CommunicationLog, uuid.UUID(resp.json()["communication_log_id"]))
    assert (log.contact_id, log.data["matched_by"]) == (w.contact.id, "owner")
    again = await client.post(
        f"/communications/unmatched/email/{row_id}/assign",
        json={"contact_id": str(w.contact.id)},
        headers=tenant.a,
    )
    assert again.status_code == 409
    assert len(jobs.ids) == 1  # message.received queued the pipeline


# --- 11B-11C classification and declines ---------------------------------------------------------


async def test_please_remove_us_suppresses_every_channel_and_cancels(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Please remove us from your list.")
    result = await run(db_session, tenant, log, sessions, conversation_llm(label("opt_out", 0.95)))
    assert result["label"] == "opt_out"
    records = list(await db_session.scalars(select(SuppressionRecord)))
    assert {(r.identifier_type, r.channel, r.source) for r in records} == {
        ("email", "any", "reply"),
        ("phone", "any", "reply"),
    }
    for kind in ("email", "whatsapp"):
        assert not (await consent.can_contact(db_session, w.org, w.contact, kind)).allowed
    assert await lead_stage(db_session, w) == "do_not_contact"
    await db_session.refresh(w.follow)
    assert w.follow.status == "cancelled"
    row = await classification(db_session, log)
    decline = next(a for a in row.actions if a["step"] == "decline")
    assert decline["path"] == "opt_out" and decline["lead"] == "replied -> do_not_contact"


async def test_not_now_stops_follow_ups_without_suppression(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Not now, thank you.")
    await run(db_session, tenant, log, sessions, conversation_llm(label("not_interested", 0.9)))
    assert await db_session.scalar(select(func.count()).select_from(SuppressionRecord)) == 0
    assert (await consent.can_contact(db_session, w.org, w.contact, "email")).allowed
    assert await lead_stage(db_session, w) == "rejected"
    await db_session.refresh(w.follow)
    await db_session.refresh(w.target)
    assert (w.follow.status, w.target.status) == ("cancelled", "declined")


async def test_ambiguous_decline_pauses_and_flags_a_person(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Hmm, maybe stop for a while?")
    await run(db_session, tenant, log, sessions, conversation_llm(label("opt_out", 0.4)))
    row = await classification(db_session, log)
    assert row.needs_review and row.label == "opt_out"
    conversation = await session_of(db_session, log)
    assert conversation.ai_paused and conversation.needs_attention
    assert await db_session.scalar(select(func.count()).select_from(SuppressionRecord)) == 0
    assert await lead_stage(db_session, w) == "replied"


async def test_low_confidence_becomes_a_question_and_bad_evidence_is_dropped(
    db_session, tenant, sessions
):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Is this the fee app?")
    llm = conversation_llm(label("interested", 0.95, evidence="we want to buy"))
    await run(db_session, tenant, log, sessions, llm)
    row = await classification(db_session, log)
    assert (row.label, row.raw_label, row.evidence) == ("question", "interested", None)
    assert row.confidence <= 0.5 and row.needs_review


async def test_without_a_model_a_person_reads_the_message(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Call me tomorrow")
    await run(db_session, tenant, log, sessions, llm=None)
    row = await classification(db_session, log)
    assert (row.label, row.source, row.needs_review) == ("other", "none", True)
    assert (await session_of(db_session, log)).needs_attention
    # Running the pipeline again for the same message does nothing.
    again = await run(db_session, tenant, log, sessions, llm=None)
    assert again["skipped"] == "already processed"


async def test_auto_reply_is_labelled_by_rule_and_does_not_move_the_lead(
    db_session, tenant, sessions
):
    w = await world(db_session, tenant)
    log = await inbound(
        db_session,
        w,
        "I am out of the office until Monday.",
        auto_reply=True,
        auto_reason="Out-of-office subject",
    )
    await run(db_session, tenant, log, sessions, conversation_llm())
    row = await classification(db_session, log)
    assert (row.label, row.source) == ("out_of_office", "rule")
    assert await lead_stage(db_session, w) == "contacted"
    assert (
        await db_session.scalar(
            select(func.count()).select_from(MessageDraft).where(MessageDraft.kind == "reply")
        )
        == 0
    )


async def test_corrected_label_runs_the_decline_handler(client, db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "No thanks.")
    await run(db_session, tenant, log, sessions, conversation_llm(label("other", 0.9)))
    row = await classification(db_session, log)
    resp = await client.patch(
        f"/classifications/{row.id}", json={"label": "not_interested"}, headers=tenant.a
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["corrected_label"] == "not_interested"
    assert await lead_stage(db_session, w) == "rejected"
    bad = await client.patch(
        f"/classifications/{row.id}", json={"label": "maybe"}, headers=tenant.a
    )
    assert bad.status_code == 422


# --- 11D memory --------------------------------------------------------------------------------


async def test_summary_keeps_stated_requirements(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    first = await inbound(db_session, w, "We need it in Hindi for 400 students.")
    llm = conversation_llm(
        summary={
            "summary": "They need Hindi for 400 students.",
            "requirements": [{"text": "Hindi interface", "message": 2}],
            "preferences": [{"text": "Prefers email", "message": 1}],  # ours: ignored
        }
    )
    conversation = await session_of(db_session, first)
    changed = await conversation_memory.maybe_summarize(
        db_session, conversation, deps(sessions, llm, conversation_summary_every=2)
    )
    assert changed["added"]["requirements"] == 1 and changed["added"]["preferences"] == 0
    await inbound(db_session, w, "Also, can parents pay online?", minutes=10)
    await inbound(db_session, w, "And we want SMS alerts.", minutes=20)
    llm = conversation_llm(
        summary={
            "summary": "They asked about online payment.",  # forgets Hindi
            "requirements": [{"text": "SMS alerts", "message": 2}],
        }
    )
    await conversation_memory.maybe_summarize(
        db_session, conversation, deps(sessions, llm, conversation_summary_every=2)
    )
    texts = [r["text"] for r in conversation.memory["requirements"]]
    assert texts == ["Hindi interface", "SMS alerts"]
    assert conversation.summarized_messages == 4


async def test_long_conversation_fits_the_token_budget(db_session, tenant, sessions):
    w = await world(db_session, tenant, follow_up=False)
    for n in range(40):
        await inbound(
            db_session, w, f"Message {n}: " + "we would like to know more " * 20, minutes=n
        )
    conversation = await session_of(db_session, w.first)
    context = await conversation_memory.build_context(
        db_session,
        conversation,
        deps(sessions, conversation_context_tokens=800, conversation_context_messages=20),
    )
    assert context.tokens <= 800
    assert len(context.messages) >= 2 and context.messages[-1].text.startswith("Message 39")
    assert any(t.startswith("message:") for t in context.trimmed)


# --- 11E-11F replies -----------------------------------------------------------------------------


async def test_pricing_question_yields_a_handover_flag_not_an_answer(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "What is the price per year?")
    await run(db_session, tenant, log, sessions, conversation_llm(label("pricing_request")))
    conversation = await session_of(db_session, log)
    assert conversation.needs_attention and "pric" in conversation.attention_reason
    row = await classification(db_session, log)
    assert {
        "step": "reply",
        "path": "handover",
        "handover": "pricing",
        "detail": conversation.attention_reason,
    } in row.actions
    assert (
        await db_session.scalar(
            select(func.count()).select_from(MessageDraft).where(MessageDraft.kind == "reply")
        )
        == 0
    )


async def test_faq_question_yields_a_cited_draft_waiting_for_approval(
    client, db_session, tenant, sessions, knowledge, jobs
):
    w = await world(db_session, tenant)
    await add_knowledge(db_session, tenant.ws_a, knowledge, FAQ)
    log = await inbound(db_session, w, "Does it work on Android phones?")
    llm = conversation_llm(
        reply={
            "answerable": True,
            "answer": "Yes, it runs on Android phones from version 8 and on iPhones.",
            "sources": [1],
        }
    )
    await run(db_session, tenant, log, sessions, llm, knowledge)
    draft = await db_session.scalar(select(MessageDraft).where(MessageDraft.kind == "reply"))
    assert draft.status == "pending_approval" and draft.origin == "ai"
    assert draft.session_id == log.session_id and draft.reply_to_log_id == log.id
    assert draft.subject == "Re: Fee reminders"
    assert draft.body.startswith("Dear Mr Rao,") and "Android" in draft.body
    assert "Acme Software" in draft.body
    assert draft.facts and "Android" in draft.facts[0]["text"]

    # No send without approval; approving and queueing sends it through dispatch, threaded.
    queued = await client.post(f"/drafts/{draft.id}/queue", headers=tenant.a)
    assert queued.status_code == 409
    assert (await client.post(f"/drafts/{draft.id}/approve", headers=tenant.a)).status_code == 200
    sent = (await client.post(f"/drafts/{draft.id}/queue", headers=tenant.a)).json()
    assert sent["outcome"] == "queued", sent["decision"]
    await jobs.run(db_session)
    message = FakeEmailProvider.sent[-1]
    assert message.subject == "Re: Fee reminders"
    assert message.headers["In-Reply-To"]


async def test_unanswerable_question_is_handed_over(db_session, tenant, sessions, knowledge):
    w = await world(db_session, tenant)
    await add_knowledge(db_session, tenant.ws_a, knowledge, FAQ)
    log = await inbound(db_session, w, "Do you integrate with our biometric machine?")
    await run(db_session, tenant, log, sessions, conversation_llm(), knowledge)
    conversation = await session_of(db_session, log)
    assert conversation.needs_attention
    row = await classification(db_session, log)
    assert next(a for a in row.actions if a["step"] == "reply")["handover"] == "beyond_authority"


async def test_asked_if_it_is_a_bot_the_draft_says_so(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Are you a bot?")
    await run(db_session, tenant, log, sessions, conversation_llm())
    draft = await db_session.scalar(select(MessageDraft).where(MessageDraft.kind == "reply"))
    assert "drafted by an AI assistant for Acme Software" in draft.body


async def test_objection_gets_the_approved_answer_once(db_session, tenant, sessions, knowledge):
    w = await world(db_session, tenant)
    await add_knowledge(
        db_session, tenant.ws_a, knowledge, OBJECTIONS, doc_type="objections", title="Objections"
    )
    first = await inbound(db_session, w, "It looks too expensive for us.")
    llm = conversation_llm(label("question", 0.9, objection="too_expensive"))
    await run(db_session, tenant, first, sessions, llm, knowledge)
    draft = await db_session.scalar(select(MessageDraft).where(MessageDraft.kind == "reply"))
    assert "We usually start with one small task" in draft.body
    assert draft.lint["path"] == "objection_answer"
    conversation = await session_of(db_session, first)
    assert conversation.memory["objections"][0]["type"] == "too_expensive"

    second = await inbound(db_session, w, "Still too costly, honestly.", minutes=30)
    await run(db_session, tenant, second, sessions, llm, knowledge)
    latest = await db_session.scalar(
        select(MessageDraft).where(
            MessageDraft.kind == "reply", MessageDraft.reply_to_log_id == second.id
        )
    )
    assert "We usually start" not in latest.body and "close this conversation" in latest.body
    await db_session.refresh(draft)
    assert draft.status == "cancelled"  # superseded by the newer reply


# --- 11G inbox -----------------------------------------------------------------------------------


async def test_simulated_inbound_shows_in_the_inbox(client, tenant, db_session, jobs):
    # Simulated messages are stamped with the real clock; the fixture's first touch is in the
    # test's future, so leave it out.
    w = await world(db_session, tenant, contacted=False, follow_up=False)
    resp = await client.post(
        "/communications/simulate",
        json={"contact_id": str(w.contact.id), "body": "Can I see a demo?"},
        headers=tenant.a,
    )
    assert resp.status_code == 201, resp.text
    assert await jobs.run(db_session) == ["succeeded"]  # the pipeline (fake model: flagged)
    page = (await client.get("/conversations", params={"attention": True}, headers=tenant.a)).json()
    assert page["total"] == 1
    item = page["items"][0]
    assert item["last_message"]["preview"] == "Can I see a demo?"
    assert item["last_message"]["direction"] == "inbound"
    detail = (await client.get(f"/conversations/{item['id']}", headers=tenant.a)).json()
    assert detail["messages"][-1]["classification"] is not None
    filtered = await client.get("/conversations", params={"channel": "whatsapp"}, headers=tenant.a)
    assert filtered.json()["total"] == 0


async def test_paused_conversation_blocks_ai_drafts_but_not_the_owner(
    client, tenant, db_session, sessions, jobs
):
    w = await world(db_session, tenant, follow_up=False)
    log = await inbound(db_session, w, "Are you a bot?")
    await run(db_session, tenant, log, sessions, conversation_llm())
    draft = await db_session.scalar(select(MessageDraft).where(MessageDraft.kind == "reply"))
    paused = await client.patch(
        f"/conversations/{log.session_id}", json={"ai_paused": True}, headers=tenant.a
    )
    assert paused.json()["ai_paused"] is True
    await client.post(f"/drafts/{draft.id}/approve", headers=tenant.a)
    blocked = (await client.post(f"/drafts/{draft.id}/queue", headers=tenant.a)).json()
    assert blocked["outcome"] == "denied"
    assert any(r["rule"] == "ai_not_paused" and not r["ok"] for r in blocked["decision"]["rules"])

    mine = await client.post(
        f"/conversations/{log.session_id}/reply",
        json={"body": "Hello Mr Rao, Asha here. Happy to help."},
        headers=tenant.a,
    )
    assert mine.status_code == 200, mine.text
    assert mine.json()["outcome"] == "queued"
    assert mine.json()["draft"]["origin"] == "human"
    await jobs.run(db_session)
    assert FakeEmailProvider.sent[-1].text.startswith("Hello Mr Rao")
    lead = await db_session.scalar(select(Lead).where(Lead.organization_id == w.org.id))
    assert lead.stage == "replied"
