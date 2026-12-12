"""Human intervention (12A-12G): qualification and escalation, the intervention lifecycle,
handover packets, owner notifications (in app, email, quiet hours, digests), realtime events and
demos."""

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from starlette.websockets import WebSocketDisconnect

from app.core.config import get_settings
from app.integrations.email.fake import FakeEmailProvider
from app.models.communication import ConversationSession
from app.models.conversation import MessageClassification
from app.models.intervention import HandoverPacket, HumanIntervention
from app.models.message_draft import MessageDraft
from app.models.notification import Notification, NotificationPreference
from app.models.research_claim import ResearchClaim
from app.services import demos, notify, realtime
from app.services.claims import ORGANIZATION
from app.services.escalation_rules import rule_triggers
from app.services.security import create_access_token
from tests.db.test_conversations import (  # noqa: F401  fixtures and helpers
    allow,
    deps,
    inbound,
    lead_stage,
    run,
    world,
)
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
from tests.helpers.mailpit import mailpit_search

NIGHT = datetime(2026, 12, 14, 18, 0, tzinfo=UTC)  # 23:30 in Kolkata


@pytest.fixture(autouse=True)
def owner_mail(monkeypatch):
    """Owner emails go to the fake provider; the clock is daytime in Kolkata."""
    monkeypatch.setattr(get_settings(), "notify_email_provider", "fake")
    monkeypatch.setattr(notify, "now", lambda: DAYTIME)


async def interventions_of(db_session, w):
    return list(
        await db_session.scalars(
            select(HumanIntervention)
            .where(HumanIntervention.organization_id == w.org.id)
            .order_by(HumanIntervention.created_at)
        )
    )


async def notifications_of(db_session, user_id):
    return list(
        await db_session.scalars(
            select(Notification)
            .where(Notification.user_id == user_id)
            .order_by(Notification.created_at)
        )
    )


# --- 12A ----------------------------------------------------------------------------------------


def test_rules_escalate_meetings_and_negotiation_in_english_and_hindi():
    codes = lambda label_, text: [t.code for t in rule_triggers(label_, text)]  # noqa: E731
    assert codes("demo_request", "Can we do a demo?") == ["demo_request"]
    assert "meeting_request" in codes("question", "Can you visit our school on Monday?")
    assert "meeting_request" in codes("question", "आप हमसे मिलने आ सकते हैं?")
    assert "pricing" in codes("question", "Any discount for two branches?")
    assert codes("opt_out", "Please meet us never") == []
    assert codes("question", "Does it work on Android?") == []
    assert [t.code for t in rule_triggers("question", "hmm", needs_review=True)] == ["needs_review"]


async def test_interested_reply_moves_the_lead_and_reaches_the_owner(
    db_session, tenant, sessions, jobs, realtime_events
):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Yes, this sounds useful. Tell me more.")
    result = await run(db_session, tenant, log, sessions, conversation_llm(label("interested")))

    assert await lead_stage(db_session, w) == "interested"
    (row,) = [r for r in await interventions_of(db_session, w) if r.reason == "interest"]
    assert (row.status, row.urgency) == ("open", "normal")
    qualify = next(a for a in result["actions"] if a["step"] == "qualify")
    assert qualify["source"] == "rule" and qualify["path"] == "escalated"

    notes = await notifications_of(db_session, tenant.user.id)
    (note,) = [n for n in notes if n.intervention_id == row.id]
    assert note.link == f"/intervention?i={row.id}"
    pushed = {e["data"]["id"] for e in realtime_events.events(realtime.NOTIFICATION_CREATED)}
    assert str(note.id) in pushed

    assert await jobs.run(db_session) == ["succeeded"]
    mail = next(m for m in FakeEmailProvider.sent if row.title in m.text)
    assert mail.to == "owner@example.com"
    assert f"/intervention?i={row.id}" in mail.text
    await db_session.refresh(note)
    assert note.email_status == "sent"


async def test_the_model_checks_what_no_rule_settled_and_escalates_when_it_fails(
    db_session, tenant, sessions
):
    w = await world(db_session, tenant)
    asked = await inbound(db_session, w, "Who owns the data if we stop using it?")
    llm = conversation_llm(
        label("question"),
        qualify={
            "escalate": True,
            "trigger": "beyond_authority",
            "urgency": "normal",
            "reason": "Asks who owns the data.",
        },
    )
    await run(db_session, tenant, asked, sessions, llm)
    row = await db_session.scalar(
        select(MessageClassification).where(MessageClassification.communication_log_id == asked.id)
    )
    assert row.qualification["source"] == "model"
    assert row.qualification["triggers"] == ["beyond_authority"]
    assert await lead_stage(db_session, w) == "human_intervention"

    def broken(text):
        raise RuntimeError("model down")

    other = await inbound(db_session, w, "Interesting, what next?", minutes=5)
    await run(
        db_session, tenant, other, sessions, conversation_llm(label("question"), qualify=broken)
    )
    reasons = {r.reason for r in await interventions_of(db_session, w)}
    assert "needs_review" in reasons


async def test_routine_question_does_not_escalate(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Does it work on Android?")
    llm = conversation_llm(
        label("question"),
        reply={"answerable": True, "answer": "Yes.", "sources": [1], "handover_reason": None},
    )
    result = await run(db_session, tenant, log, sessions, llm)
    qualify = next(a for a in result["actions"] if a["step"] == "qualify")
    assert qualify["path"] == "none" and qualify["source"] == "model"
    assert await lead_stage(db_session, w) == "replied"


TRIGGER_FIXTURES = [
    ("interested", "Yes, this sounds useful. Tell me more.", "interest", "interested"),
    ("demo_request", "Can we see a demo next week?", "demo_request", "human_intervention"),
    ("question", "Can you visit our school on Monday?", "meeting_request", "human_intervention"),
    ("pricing_request", "What would it cost for two branches?", "pricing", "human_intervention"),
    (
        "custom_dev_request",
        "Can you build a hostel module for us?",
        "custom_development",
        "human_intervention",
    ),
    ("complaint", "Stop calling our office, this is annoying.", "complaint", "human_intervention"),
]


@pytest.mark.parametrize(("label_", "text", "reason", "stage"), TRIGGER_FIXTURES)
async def test_each_trigger_has_a_message_that_escalates(
    db_session, tenant, sessions, label_, text, reason, stage
):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, text)
    await run(db_session, tenant, log, sessions, conversation_llm(label(label_)))
    assert reason in {r.reason for r in await interventions_of(db_session, w)}
    assert await lead_stage(db_session, w) == stage


async def test_an_ordinary_auto_reply_does_not_escalate(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(
        db_session,
        w,
        "Thank you for your email. This is an automatic reply; we will respond soon.",
        auto_reply=True,
        auto_reason="Auto-Submitted: auto-replied",
    )
    result = await run(db_session, tenant, log, sessions, conversation_llm(label("interested")))
    assert result["label"] == "auto_reply"
    assert await interventions_of(db_session, w) == []
    assert await notifications_of(db_session, tenant.user.id) == []
    assert await lead_stage(db_session, w) == "contacted"


async def test_take_over_blocks_ai_drafts_from_sending(client, db_session, tenant, sessions, jobs):
    w = await world(db_session, tenant, follow_up=False)
    log = await inbound(db_session, w, "Are you a bot? What would it cost?")
    await run(db_session, tenant, log, sessions, conversation_llm(label("pricing_request")))
    (row,) = [r for r in await interventions_of(db_session, w) if r.reason == "pricing"]
    draft = MessageDraft(
        workspace_id=tenant.ws_a,
        organization_id=w.org.id,
        contact_id=w.contact.id,
        session_id=log.session_id,
        channel="email",
        kind="reply",
        subject="Re: Fee reminders",
        body="Thank you for asking. The owner will reply about prices.",
        status="pending_approval",
        origin="ai",
        lint={"company": "Acme Software"},
    )
    db_session.add(draft)
    await db_session.commit()

    await client.post(f"/interventions/{row.id}/take-over", headers=tenant.a)
    await client.post(f"/drafts/{draft.id}/approve", headers=tenant.a)
    blocked = (await client.post(f"/drafts/{draft.id}/queue", headers=tenant.a)).json()
    assert blocked["outcome"] == "denied"
    assert any(r["rule"] == "ai_not_paused" and not r["ok"] for r in blocked["decision"]["rules"])
    mine = await client.post(
        f"/conversations/{log.session_id}/reply",
        json={"body": "Hello Mr Rao, Asha here. Prices depend on the number of students."},
        headers=tenant.a,
    )
    assert mine.json()["outcome"] == "queued"


# --- 12B ----------------------------------------------------------------------------------------


async def test_the_same_trigger_twice_counts_one_intervention(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    first = await inbound(db_session, w, "What does it cost?")
    second = await inbound(db_session, w, "Any discount?", minutes=10)
    llm = conversation_llm(label("pricing_request"))
    await run(db_session, tenant, first, sessions, llm)
    await run(db_session, tenant, second, sessions, llm)

    rows = [r for r in await interventions_of(db_session, w) if r.reason == "pricing"]
    assert len(rows) == 1
    assert rows[0].trigger_count == 2 and rows[0].urgency == "high"
    assert rows[0].data["log_ids"] == [str(first.id), str(second.id)]
    notes = [
        n
        for n in await notifications_of(db_session, tenant.user.id)
        if n.intervention_id == rows[0].id
    ]
    assert len(notes) == 1  # the owner is told once


async def test_lifecycle_take_over_pauses_and_resolve_moves_the_lead(
    client, db_session, tenant, sessions
):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Can we see a demo next week?")
    await run(db_session, tenant, log, sessions, conversation_llm(label("demo_request")))
    (row,) = [r for r in await interventions_of(db_session, w) if r.reason == "demo_request"]

    queue = (await client.get("/interventions", headers=tenant.a)).json()
    assert [i["id"] for i in queue] == [str(row.id)]
    assert queue[0]["organization_name"] == w.org.name
    assert (await client.get("/interventions", headers=tenant.b)).json() == []
    counts = (await client.get("/interventions/counts", headers=tenant.a)).json()
    assert counts == {"active": 1, "open": 1, "high": 1}

    acked = await client.post(f"/interventions/{row.id}/acknowledge", headers=tenant.a)
    assert acked.json()["intervention"]["status"] == "acknowledged"
    taken = await client.post(f"/interventions/{row.id}/take-over", headers=tenant.a)
    assert taken.json()["intervention"]["status"] == "in_progress"
    detail = (await client.get(f"/interventions/{row.id}", headers=tenant.a)).json()
    assert detail["ai_paused"] is True and detail["packet"] is not None

    bad = await client.post(
        f"/interventions/{row.id}/resolve",
        headers=tenant.a,
        json={"outcome": "handled", "lead_stage": "discovered"},
    )
    assert bad.status_code == 409
    done = await client.post(
        f"/interventions/{row.id}/resolve",
        headers=tenant.a,
        json={"outcome": "interested", "lead_stage": "interested", "resume_ai": True},
    )
    assert done.status_code == 200, done.text
    assert done.json()["intervention"]["outcome"] == "interested"
    assert await lead_stage(db_session, w) == "interested"
    conversation = await db_session.get(ConversationSession, log.session_id)
    await db_session.refresh(conversation)
    assert conversation.ai_paused is False and conversation.needs_attention is False
    again = await client.post(f"/interventions/{row.id}/acknowledge", headers=tenant.a)
    assert again.status_code == 409


async def test_a_closed_intervention_lets_the_trigger_open_a_new_one(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    llm = conversation_llm(label("complaint"))
    first = await inbound(db_session, w, "Stop calling our office, this is annoying.")
    await run(db_session, tenant, first, sessions, llm)
    (row,) = [r for r in await interventions_of(db_session, w) if r.reason == "complaint"]
    row.status = "dismissed"
    await db_session.commit()
    second = await inbound(db_session, w, "I said this is annoying.", minutes=10)
    await run(db_session, tenant, second, sessions, llm)
    rows = [r for r in await interventions_of(db_session, w) if r.reason == "complaint"]
    assert [r.status for r in rows] == ["dismissed", "open"]


# --- 12C ----------------------------------------------------------------------------------------


async def test_packet_has_the_facts_and_is_rebuilt_on_a_new_message(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    db_session.add(
        ResearchClaim(
            workspace_id=tenant.ws_a,
            subject_type=ORGANIZATION,
            subject_id=w.org.id,
            claim_text="Has about 800 students",
            category="size",
            status="inferred",
            machine_status="inferred",
        )
    )
    await db_session.commit()
    llm = conversation_llm(
        label("pricing_request"),
        handover={"summary": "They want prices for 800 students.", "next_action": "Call Mr Rao."},
    )
    first = await inbound(db_session, w, "What would it cost for us?")
    await run(db_session, tenant, first, sessions, llm)
    (row,) = [r for r in await interventions_of(db_session, w) if r.reason == "pricing"]
    packets = list(
        await db_session.scalars(
            select(HandoverPacket).where(HandoverPacket.intervention_id == row.id)
        )
    )
    assert [p.version for p in packets] == [1]
    packet = packets[0]
    assert packet.summary == "They want prices for 800 students."
    assert packet.next_action == "Call Mr Rao."
    facts = packet.packet
    assert facts["organization"]["name"] == w.org.name
    assert facts["contacts"][0]["name"] == "Mr Rao"
    assert facts["trigger"]["message"] == "What would it cost for us?"
    assert facts["transcript_link"] == f"/communications?c={first.session_id}"
    assert [c["text"] for c in facts["claims_to_confirm"]] == ["Has about 800 students"]
    assert facts["recent_messages"][-1]["id"] == str(first.id)

    later = await inbound(db_session, w, "Also, do you support Hindi?", minutes=20)
    await run(db_session, tenant, later, sessions, llm)
    versions = await db_session.scalar(
        select(func.max(HandoverPacket.version)).where(HandoverPacket.intervention_id == row.id)
    )
    assert versions == 2


async def test_without_a_model_the_packet_still_has_the_facts(client, db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Can we see a demo?")
    await run(db_session, tenant, log, sessions, None)  # no model: nobody labelled it
    found = await interventions_of(db_session, w)
    assert "needs_review" not in {r.reason for r in found}  # flagged once, as unclassified
    (flagged,) = [r for r in found if r.reason == "unclassified"]
    packet = await db_session.scalar(
        select(HandoverPacket).where(HandoverPacket.intervention_id == flagged.id)
    )
    assert packet.execution_id is None and packet.summary
    assert packet.packet["trigger"]["message"] == "Can we see a demo?"

    # The owner corrects the label: the rules escalate it as a demo request.
    row = await db_session.scalar(
        select(MessageClassification).where(MessageClassification.communication_log_id == log.id)
    )
    fixed = await client.patch(
        f"/classifications/{row.id}", headers=tenant.a, json={"label": "demo_request"}
    )
    assert fixed.status_code == 200, fixed.text
    reasons = {r.reason for r in await interventions_of(db_session, w)}
    assert {"unclassified", "demo_request"} <= reasons and "needs_review" not in reasons
    assert await lead_stage(db_session, w) == "human_intervention"


# --- 12E ----------------------------------------------------------------------------------------


async def test_quiet_hours_defer_normal_urgency_and_digest_them(db_session, tenant, monkeypatch):
    monkeypatch.setattr(notify, "now", lambda: NIGHT)
    for title in ("First", "Second"):
        await notify.notify(db_session, tenant.ws_a, kind="test", title=title, urgency="normal")
    (urgent,) = await notify.notify(
        db_session, tenant.ws_a, kind="test", title="Urgent", urgency="high"
    )
    await db_session.commit()
    rows = await notifications_of(db_session, tenant.user.id)
    deferred = [r for r in rows if r.title != "Urgent"]
    assert all(r.email_status == "deferred" for r in deferred)
    morning = deferred[0].deliver_after
    assert morning == datetime(2026, 12, 15, 2, 30, tzinfo=UTC)  # 08:00 in Kolkata
    assert urgent.email_status == "pending" and urgent.deliver_after == NIGHT

    assert await notify.deliver(db_session, at=NIGHT) == {"pushed": 1, "emailed": 1, "failed": 0}
    assert [m.subject for m in FakeEmailProvider.sent] == ["[ClientOS] Urgent"]
    counts = await notify.deliver(db_session, at=morning)
    assert counts == {"pushed": 2, "emailed": 2, "failed": 0}
    digest = FakeEmailProvider.sent[-1]
    assert digest.subject == "[ClientOS] 2 updates need your attention"
    assert "First" in digest.text and "Second" in digest.text
    assert await notify.deliver(db_session, at=morning) == {"pushed": 0, "emailed": 0, "failed": 0}


async def test_preferences_turn_email_off_and_the_api_shows_only_due_items(
    client, db_session, tenant
):
    saved = await client.put(
        "/notification-preferences",
        headers=tenant.a,
        json={"email_min_urgency": "high", "timezone": "Asia/Kolkata", "quiet_start_hour": 22},
    )
    assert saved.status_code == 200 and saved.json()["email_min_urgency"] == "high"
    bad = await client.put("/notification-preferences", headers=tenant.a, json={"timezone": "Mars"})
    assert bad.status_code == 422
    (row,) = await notify.notify(
        db_session, tenant.ws_a, kind="test", title="Low", urgency="normal"
    )
    await notify.notify(
        db_session,
        tenant.ws_a,
        kind="test",
        title="Later",
        deliver_after=DAYTIME + timedelta(days=1),
    )
    await db_session.commit()
    assert row.email_status == "skipped"

    listed = (await client.get("/notifications", headers=tenant.a)).json()
    assert [n["title"] for n in listed["items"]] == ["Low"] and listed["unread"] == 1
    assert (await client.get("/notifications", headers=tenant.b)).json()["items"] == []
    read = await client.post(f"/notifications/{row.id}/read", headers=tenant.a)
    assert read.json()["read_at"] is not None
    assert (await client.get("/notifications", headers=tenant.a)).json()["unread"] == 0


async def test_a_failed_owner_email_is_recorded(db_session, tenant):
    FakeEmailProvider.fail_with = ("smtp down", False)
    (row,) = await notify.notify(db_session, tenant.ws_a, kind="test", title="X", urgency="high")
    await db_session.commit()
    counts = await notify.deliver(db_session, ids=[row.id])
    assert counts["failed"] == 1
    await db_session.refresh(row)
    assert row.email_status == "failed" and "smtp down" in row.email_error


async def test_owner_email_reaches_mailpit(db_session, tenant, monkeypatch):
    """Interested reply -> in-app item and an email in Mailpit (make infra-up; CI runs Mailpit)."""
    monkeypatch.setattr(get_settings(), "notify_email_provider", "smtp")
    title = f"Interested {uuid.uuid4().hex[:8]}"
    (row,) = await notify.notify(db_session, tenant.ws_a, kind="intervention", title=title)
    await db_session.commit()
    assert (await notify.deliver(db_session, ids=[row.id]))["emailed"] == 1
    (found,) = await mailpit_search(get_settings(), f"[ClientOS] {title}")
    assert found["To"][0]["Address"] == "owner@example.com"


async def test_suppressed_owner_address_still_gets_owner_email(db_session, tenant):
    """Owner email is not outreach: suppressing the owner's address as a prospect changes
    nothing."""
    from app.services import consent

    await consent.add_suppression(
        db_session,
        tenant.ws_a,
        identifier_type="email",
        value="owner@example.com",
        channel="any",
        source="owner",
        reason="test",
    )
    (row,) = await notify.notify(db_session, tenant.ws_a, kind="test", title="Y", urgency="high")
    await db_session.commit()
    assert (await notify.deliver(db_session, ids=[row.id]))["emailed"] == 1


# --- 12D ----------------------------------------------------------------------------------------


class MemoryBroker:
    """Holds published messages; a subscriber gets those on its channels, then waits."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    async def publish(self, channel: str, message: str) -> None:
        self.messages.append((channel, message))

    @asynccontextmanager
    async def subscribe(self, channels):
        async def stream():
            for name, message in list(self.messages):
                if name in channels:
                    yield message
            await asyncio.Event().wait()

        yield stream()


def test_socket_needs_a_ticket_and_sees_only_its_workspace(app, settings):
    broker = MemoryBroker()
    realtime.set_broker(broker)
    user, ws_a, ws_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    asyncio.run(realtime.publish("job.updated", {"id": "a"}, workspace_id=ws_a))
    asyncio.run(realtime.publish("job.updated", {"id": "b"}, workspace_id=ws_b))
    asyncio.run(realtime.publish("notification.created", {"id": "mine"}, user_id=user))
    asyncio.run(realtime.publish("notification.created", {"id": "other"}, user_id=uuid.uuid4()))

    client = TestClient(app)
    for bad in ("", "nonsense", create_access_token(user, get_settings())):
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(f"/ws?ticket={bad}") as socket:
                socket.receive_text()
        assert closed.value.code == 4401

    ticket = realtime.make_ticket(user, ws_a, get_settings())
    with client.websocket_connect(f"/ws?ticket={ticket}") as socket:
        assert json.loads(socket.receive_text()) == {"type": "ready"}
        got = [json.loads(socket.receive_text())["data"]["id"] for _ in range(2)]
        assert got == ["a", "mine"]
        socket.send_text("ping")
        assert json.loads(socket.receive_text()) == {"type": "pong"}


def test_tickets_expire_and_are_not_api_tokens(monkeypatch):
    settings = get_settings()
    user, ws = uuid.uuid4(), uuid.uuid4()
    ticket = realtime.make_ticket(user, ws, settings)
    assert realtime.read_ticket(ticket, settings).workspace_id == ws
    from app.core.errors import AppError
    from app.services.security import decode_access_token

    with pytest.raises(AppError):
        decode_access_token(ticket, settings)
    monkeypatch.setattr(settings, "realtime_ticket_seconds", -1)
    with pytest.raises(AppError):
        realtime.read_ticket(realtime.make_ticket(user, ws, settings), settings)


async def test_ticket_endpoint_and_job_events(client, tenant, db_session, jobs, realtime_events):
    issued = await client.post("/realtime/ticket", headers=tenant.a)
    assert issued.status_code == 200
    found = realtime.read_ticket(issued.json()["ticket"], get_settings())
    assert (found.user_id, found.workspace_id) == (tenant.user.id, tenant.ws_a)
    assert issued.json()["url"].endswith("/ws")
    assert (await client.post("/realtime/ticket")).status_code == 401

    await notify.notify(db_session, tenant.ws_a, kind="test", title="Z", urgency="high")
    await db_session.commit()
    await notify.flush_pending(db_session)
    await jobs.run(db_session)
    statuses = [e["data"]["status"] for e in realtime_events.events(realtime.JOB_UPDATED)]
    assert statuses == ["running", "succeeded"]


async def test_redis_carries_events_between_processes():
    """The real broker (make infra-up; CI runs Redis)."""
    broker = realtime.RedisBroker(get_settings().redis_url)
    channel = realtime.workspace_channel(uuid.uuid4())
    async with broker.subscribe([channel]) as messages:
        await broker.publish(channel, realtime.envelope("job.updated", {"id": "x"}))
        message = await asyncio.wait_for(anext(aiter(messages)), timeout=5)
    assert json.loads(message)["data"] == {"id": "x"}


# --- 12G ----------------------------------------------------------------------------------------


async def test_demo_moves_the_lead_resolves_and_reminds(
    client, db_session, tenant, sessions, monkeypatch
):
    monkeypatch.setattr(demos, "now", lambda: DAYTIME)
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Can we see a demo next week?")
    await run(db_session, tenant, log, sessions, conversation_llm(label("demo_request")))
    (row,) = [r for r in await interventions_of(db_session, w) if r.reason == "demo_request"]

    when = DAYTIME + timedelta(days=3)
    made = await client.post(
        f"/organizations/{w.org.id}/demos",
        headers=tenant.a,
        json={
            "scheduled_at": when.isoformat(),
            "duration_minutes": 45,
            "mode": "in_person",
            "location": "Sunrise School, Patna",
            "notes": "Fee module, bring the tablet; parents' app",
            "contact_id": str(w.contact.id),
            "intervention_id": str(row.id),
        },
    )
    assert made.status_code == 201, made.text
    demo = made.json()["demo"]
    assert made.json()["lead"]["lead"].endswith("-> demo_scheduled")
    assert await lead_stage(db_session, w) == "demo_scheduled"
    await db_session.refresh(row)
    assert (row.status, row.outcome) == ("resolved", "demo_scheduled")
    reminder = await db_session.scalar(
        select(Notification).where(Notification.kind == "demo_reminder")
    )
    assert reminder.deliver_after == when - timedelta(hours=24)
    assert reminder.email_status == "deferred"
    listed = (await client.get("/notifications", headers=tenant.a)).json()
    assert "demo_reminder" not in [n["kind"] for n in listed["items"]]

    ics = await client.get(f"/demos/{demo['id']}/ics", headers=tenant.a)
    assert ics.headers["content-type"].startswith("text/calendar")
    text = ics.text
    assert "BEGIN:VEVENT" in text and f"UID:demo-{demo['id']}@clientos" in text
    assert "DTSTART:20261217T060000Z" in text and "DTEND:20261217T064500Z" in text
    assert "LOCATION:Sunrise School\\, Patna" in text and "SEQUENCE:0" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    assert (await client.get(f"/demos/{demo['id']}/ics", headers=tenant.b)).status_code == 404

    moved = await client.patch(
        f"/demos/{demo['id']}",
        headers=tenant.a,
        json={"scheduled_at": (when + timedelta(days=1)).isoformat()},
    )
    assert moved.json()["sequence"] == 1
    reminders = list(
        await db_session.scalars(select(Notification).where(Notification.kind == "demo_reminder"))
    )
    assert [r.deliver_after for r in reminders] == [when]
    cancelled = await client.patch(
        f"/demos/{demo['id']}", headers=tenant.a, json={"status": "cancelled"}
    )
    assert cancelled.json()["status"] == "cancelled"
    left = await db_session.scalar(
        select(func.count()).select_from(Notification).where(Notification.kind == "demo_reminder")
    )
    assert left == 0
    ics = (await client.get(f"/demos/{demo['id']}/ics", headers=tenant.a)).text
    assert "STATUS:CANCELLED" in ics and "METHOD:CANCEL" in ics


async def test_demo_in_the_past_is_refused(client, db_session, tenant, monkeypatch):
    monkeypatch.setattr(demos, "now", lambda: DAYTIME)
    org, _ = await org_with_contact(db_session, tenant.ws_a)
    await db_session.commit()
    refused = await client.post(
        f"/organizations/{org.id}/demos",
        headers=tenant.a,
        json={"scheduled_at": (DAYTIME - timedelta(days=1)).isoformat()},
    )
    assert refused.status_code == 422


async def test_preferences_row_is_per_user(db_session, tenant):
    prefs = await notify.preferences_for(db_session, tenant.user.id)
    assert prefs.quiet_start_hour == 21 and prefs.id is None
    assert await db_session.scalar(select(func.count()).select_from(NotificationPreference)) == 0
