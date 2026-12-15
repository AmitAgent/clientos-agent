"""Voice (16B-16E): the voice policy gates, the call script in the simulator, placing a call
through dispatch, provider events through the webhook, and the post-call pipeline."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text

from app.agents.voice.conversation import CallScript, Intent, simulate, understand
from app.core.config import get_settings
from app.integrations.voice.fake import FakeVoice
from app.jobs.runner import process_job
from app.models.call import Call
from app.models.communication import CommunicationLog
from app.models.intervention import HumanIntervention
from app.models.job import Job
from app.models.suppression_record import SuppressionRecord
from app.services import consent, voice
from app.services.conversations import ConversationDeps
from app.services.voice_policy import evaluate_call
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

PHONE = "+919876543210"
SECRET = "voice-secret"
SUNDAY = datetime(2026, 12, 13, 6, 0, tzinfo=UTC)
EVENING = datetime(2026, 12, 14, 14, 0, tzinfo=UTC)  # 19:30 in India
SCRIPT = CallScript(
    business="Acme Software",
    organization="Sunrise Public School",
    purpose="about sending fee receipts on WhatsApp",
    questions=("How do you send fee receipts today?", "How many students do you have?"),
    value="We can send each parent a receipt automatically when a fee is paid.",
)


@pytest.fixture(autouse=True)
def voice_on(monkeypatch):
    FakeVoice.reset()
    settings = get_settings()
    monkeypatch.setattr(settings, "voice_enabled", True)
    monkeypatch.setattr(settings, "voice_provider", "fake")
    monkeypatch.setattr(settings, "voice_from_number", "+911400000001")
    monkeypatch.setattr(settings, "voice_transfer_number", "")
    monkeypatch.setattr(settings, "voice_webhook_secret", SecretStr(SECRET))
    monkeypatch.setattr(settings, "allowed_recipients", f"@example.in,{PHONE}")
    monkeypatch.setattr(voice, "now", lambda: DAYTIME)
    # Rules only (no model): the pipeline flags what rules cannot settle for a person.
    monkeypatch.setattr(
        "app.jobs.ingest_call.conversation_deps", lambda: ConversationDeps(settings=settings)
    )
    yield
    FakeVoice.reset()


async def callable_contact(db_session, tenant, **contact):
    values = {"voice_opt_in": True} | contact
    return await org_with_contact(db_session, tenant.ws_a, **values)


def failed(evaluation):
    return sorted(r.rule for r in evaluation.rules if not r.ok)


# --- 16B: policy gates -------------------------------------------------------------------------


async def test_an_opted_in_contact_in_calling_hours_may_be_called(db_session, tenant):
    org, person = await callable_contact(db_session, tenant)
    evaluation = await evaluate_call(db_session, org, person, get_settings(), now=DAYTIME)
    assert evaluation.allowed, evaluation.reason


async def test_suppressed_number_is_blocked(db_session, tenant):
    org, person = await callable_contact(db_session, tenant)
    await consent.add_suppression(
        db_session,
        tenant.ws_a,
        identifier_type="phone",
        value=PHONE,
        channel="any",
        source="owner",
        reason="Asked us to stop",
    )
    evaluation = await evaluate_call(db_session, org, person, get_settings(), now=DAYTIME)
    assert failed(evaluation) == ["consent"]
    assert "suppressed" in evaluation.reason


async def test_outside_hours_and_on_a_day_off_is_blocked(db_session, tenant):
    org, person = await callable_contact(db_session, tenant)
    for when in (EVENING, SUNDAY):
        evaluation = await evaluate_call(db_session, org, person, get_settings(), now=when)
        assert failed(evaluation) == ["calling_hours"], when


async def test_voice_off_by_default_blocks_everything(db_session, tenant, monkeypatch):
    monkeypatch.setattr(get_settings(), "voice_enabled", False)
    org, person = await callable_contact(db_session, tenant)
    evaluation = await evaluate_call(db_session, org, person, get_settings(), now=DAYTIME)
    assert failed(evaluation) == ["voice_enabled"]


async def test_promotional_call_without_consent_needs_a_clear_recent_dnd_scrub(db_session, tenant):
    org, person = await org_with_contact(
        db_session, tenant.ws_a, consent_basis="existing_relationship"
    )
    settings = get_settings()
    assert "dnd" in failed(await evaluate_call(db_session, org, person, settings, now=DAYTIME))
    person.dnd_status, person.dnd_checked_at = "registered", DAYTIME
    assert "dnd" in failed(await evaluate_call(db_session, org, person, settings, now=DAYTIME))
    person.dnd_status, person.dnd_checked_at = "clear", DAYTIME - timedelta(days=30)
    assert "dnd" in failed(await evaluate_call(db_session, org, person, settings, now=DAYTIME))
    person.dnd_checked_at = DAYTIME - timedelta(days=1)
    assert "dnd" not in failed(await evaluate_call(db_session, org, person, settings, now=DAYTIME))
    # A service call (an existing client) does not need the scrub.
    person.dnd_status = "registered"
    service = await evaluate_call(db_session, org, person, settings, now=DAYTIME, purpose="service")
    assert "dnd" not in failed(service)


async def test_no_number_and_not_allow_listed_outside_production(db_session, tenant):
    org, person = await callable_contact(db_session, tenant, phone="+919000000009")
    evaluation = await evaluate_call(db_session, org, person, get_settings(), now=DAYTIME)
    assert failed(evaluation) == ["allowed_recipient"]


async def test_one_attempt_per_contact_until_a_callback_is_due(db_session, tenant):
    org, person = await callable_contact(db_session, tenant)
    settings = get_settings()
    earlier = Call(
        workspace_id=tenant.ws_a,
        organization_id=org.id,
        contact_id=person.id,
        status="completed",
        created_at=DAYTIME - timedelta(days=1),
    )
    db_session.add(earlier)
    await db_session.commit()
    assert failed(await evaluate_call(db_session, org, person, settings, now=DAYTIME)) == [
        "retry_spacing"
    ]
    earlier.outcome, earlier.callback_at = "callback", DAYTIME - timedelta(hours=1)
    assert (await evaluate_call(db_session, org, person, settings, now=DAYTIME)).allowed


async def test_blocked_request_is_recorded_with_its_decision(client, tenant, db_session, jobs):
    org, person = await callable_contact(db_session, tenant, voice_opt_in=False)
    resp = await client.post(
        f"/organizations/{org.id}/calls", json={"contact_id": str(person.id)}, headers=tenant.a
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "blocked"
    assert not body["decision"]["allowed"]
    assert any(r["rule"] == "consent" and not r["ok"] for r in body["decision"]["rules"])
    queued = (await db_session.scalars(select(Job).where(Job.type == voice.PLACE_CALL_JOB))).all()
    assert queued == [] and FakeVoice.placed == []


# --- 16C: the call script ----------------------------------------------------------------------


def test_the_call_opens_with_ai_and_recording_disclosure():
    call = simulate(SCRIPT, [])
    opening = call.turns[0][1]
    assert "automated assistant" in opening and "Acme Software" in opening
    assert "recorded" in opening and opening.endswith("?")


@pytest.mark.parametrize(
    "line",
    ["Please stop calling me", "Don't call this number again", "call mat karo", "कॉल मत करो"],
)
def test_stop_calling_ends_the_call_at_any_point(line):
    for lead_in in ([], ["Yes, go ahead"], ["Yes", "On paper"]):
        call = simulate(SCRIPT, [*lead_in, line, "hello?"])
        assert call.outcome == "stop"
        assert [t.tool.value for t in call.tools] == ["end_call"]
        assert call.tools[0].reason == "stop"
        assert call.turns[-1] == ("agent", call.turns[-1][1])  # nothing after the goodbye
        assert "won't call this number again" in call.turns[-1][1]


@pytest.mark.parametrize(
    "line",
    ["How much does it cost?", "What's the price?", "kitna paisa lagega?", "इसकी कीमत क्या है"],
)
def test_asking_for_pricing_requests_a_human_and_never_quotes(line):
    call = simulate(SCRIPT, ["Yes", line])
    assert call.tools[-1].tool.value == "request_human"
    assert call.tools[-1].reason == "pricing"
    said = " ".join(t for who, t in call.turns if who == "agent")
    assert "₹" not in said and "rupees" not in said.lower()


def test_asking_for_a_person_requests_a_human_and_transfers_when_possible():
    call = simulate(SCRIPT, ["Can I talk to a real person?"])
    assert call.tools[-1].reason == "human" and call.outcome == "human_requested"
    transfer = simulate(
        CallScript(**{**SCRIPT.__dict__, "can_transfer": True}), ["owner se baat karao"]
    )
    assert transfer.outcome == "transferred"
    assert "connect you" in transfer.turns[-1][1]


def test_happy_path_asks_at_most_two_questions_then_value_then_interest():
    call = simulate(
        SCRIPT,
        ["Haan ji, boliye", "We write them by hand", "About 800", "Yes, send the details"],
    )
    agent = [t for who, t in call.turns if who == "agent"]
    assert agent[1] == SCRIPT.questions[0] and agent[2] == SCRIPT.questions[1]
    assert SCRIPT.value in agent[3] and "send you the details" in agent[3]
    assert call.outcome == "interested"
    assert call.state.answers == ["We write them by hand", "About 800"]


def test_no_permission_and_not_interested_end_politely():
    assert simulate(SCRIPT, ["No, I'm not free"]).outcome == "no_permission"
    assert simulate(SCRIPT, ["Yes", "We are not interested"]).outcome == "not_interested"
    later = simulate(SCRIPT, ["I'm busy, call me later"])
    assert later.outcome == "callback" and later.tools[0].tool.value == "schedule_callback"


def test_unclear_answers_reprompt_then_give_up():
    call = simulate(SCRIPT, ["hmm", "...", "umm"])
    agent = [t for who, t in call.turns if who == "agent"]
    assert agent[1].startswith("Sorry, I didn't catch that")
    assert call.outcome == "no_conversation"


def test_no_value_line_without_an_approved_proposal():
    bare = CallScript(**{**SCRIPT.__dict__, "value": None, "questions": ()})
    call = simulate(bare, ["Yes"])
    assert call.turns[-1][1].startswith("Would you like us to send you the details")


def test_hindi_script():
    call = simulate(CallScript(**{**SCRIPT.__dict__, "language": "hi"}), ["कॉल मत करो"])
    assert "स्वचालित सहायक" in call.turns[0][1]
    assert call.outcome == "stop"


def test_safety_intents_win_over_yes_and_no():
    assert understand("No, stop calling me") is Intent.STOP
    assert understand("Yes but how much is it") is Intent.PRICING
    assert understand("okay") is Intent.YES
    assert understand("separate topic") is Intent.UNCLEAR  # "rate" inside a word is not pricing


# --- 16B/16D/16E: placing a call, events, and after the call ------------------------------------


async def run_jobs(db_session, job_type):
    rows = (await db_session.scalars(select(Job).where(Job.type == job_type))).all()
    return [await process_job(db_session, row.id, 1) for row in rows]


async def webhook(client, *events, secret=SECRET):
    return await client.post(
        "/webhooks/voice/fake",
        content=json.dumps({"events": list(events)}),
        headers={"X-Voice-Webhook-Secret": secret, "Content-Type": "application/json"},
    )


async def placed_call(client, tenant, db_session, jobs, **contact):
    org, person = await callable_contact(db_session, tenant, **contact)
    resp = await client.post(
        f"/organizations/{org.id}/calls",
        json={
            "contact_id": str(person.id),
            "script": {"purpose": "about fee receipts", "questions": ["How do you send them?"]},
        },
        headers=tenant.a,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["status"] == "queued"
    await run_jobs(db_session, voice.PLACE_CALL_JOB)
    call = await db_session.get(Call, resp.json()["id"])
    await db_session.refresh(call)
    return org, person, call


async def test_queued_call_is_dialled_once_through_dispatch(client, tenant, db_session, jobs):
    org, person, call = await placed_call(client, tenant, db_session, jobs)
    assert call.status == "ringing" and call.provider_call_id == "fake-call-1"
    assert len(FakeVoice.placed) == 1
    request = FakeVoice.placed[0]
    assert request.to == PHONE and request.from_number == "+911400000001"
    assert request.reference == str(call.id) and "automated assistant" in request.opening
    await run_jobs(db_session, voice.PLACE_CALL_JOB)  # a retry does not dial again
    assert len(FakeVoice.placed) == 1


async def test_webhook_needs_the_secret(client, tenant, db_session, jobs):
    resp = await webhook(client, {"kind": "ringing", "provider_call_id": "x"}, secret="wrong")
    assert resp.status_code == 403


async def test_stop_on_a_live_call_suppresses_everywhere_and_feeds_the_pipeline(
    client, tenant, db_session, jobs
):
    org, person, call = await placed_call(client, tenant, db_session, jobs)
    ids = {"provider_call_id": call.provider_call_id, "reference": str(call.id)}
    assert (await webhook(client, {"kind": "answered", **ids})).json()["say"].startswith("Hello")
    reply = (await webhook(client, {"kind": "utterance", "text": "Stop calling me", **ids})).json()
    assert reply["action"] == "end" and "won't call" in reply["say"]
    rows = (
        await db_session.scalars(
            select(SuppressionRecord).where(SuppressionRecord.workspace_id == tenant.ws_a)
        )
    ).all()
    assert {r.channel for r in rows} == {"any"} and {r.identifier_type for r in rows} == {
        "email",
        "phone",
    }
    await webhook(client, {"kind": "completed", "duration_seconds": 21, **ids})
    await run_jobs(db_session, voice.INGEST_CALL_JOB)
    await db_session.refresh(call)
    assert call.outcome == "stop" and call.duration_seconds == 21
    logs = (
        await db_session.scalars(
            select(CommunicationLog).where(CommunicationLog.organization_id == org.id)
        )
    ).all()
    assert sorted((log.channel, log.direction) for log in logs) == [
        ("voice", "inbound"),
        ("voice", "outbound"),
    ]
    inbound = next(log for log in logs if log.direction == "inbound")
    assert inbound.body == "Stop calling me" and inbound.data["stop_request"] is True
    # The same call can never be dialled again.
    again = await evaluate_call(db_session, org, person, get_settings(), now=DAYTIME)
    assert not again.allowed


async def test_interested_call_creates_an_intervention(client, tenant, db_session, jobs):
    org, person, call = await placed_call(client, tenant, db_session, jobs)
    ids = {"provider_call_id": call.provider_call_id, "reference": str(call.id)}
    await webhook(client, {"kind": "answered", **ids})
    for line in ("Yes, go ahead", "By hand, in a register", "Yes please send the details"):
        reply = (await webhook(client, {"kind": "utterance", "text": line, **ids})).json()
    assert reply["action"] == "end"
    await webhook(client, {"kind": "completed", "duration_seconds": 95, **ids})
    results = await run_jobs(db_session, voice.INGEST_CALL_JOB)
    assert results, "ingest_call was queued"
    rows = (
        await db_session.scalars(
            select(HumanIntervention).where(HumanIntervention.organization_id == org.id)
        )
    ).all()
    interest = [r for r in rows if r.reason == "interest"]
    assert len(interest) == 1
    assert interest[0].urgency == "high" and "register" in interest[0].detail
    await db_session.refresh(call)
    detail = (await client.get(f"/calls/{call.id}", headers=tenant.a)).json()
    assert detail["outcome"] == "interested"
    assert [t["speaker"] for t in detail["turns"]][:2] == ["agent", "person"]
    # The transcript is encrypted at rest.
    stored = await db_session.scalar(
        text("SELECT turns FROM calls WHERE id = :id"), {"id": call.id}
    )
    assert stored.startswith("enc:v1:")


async def test_pricing_question_on_a_call_asks_the_owner_to_call_back(
    client, tenant, db_session, jobs
):
    org, person, call = await placed_call(client, tenant, db_session, jobs)
    ids = {"provider_call_id": call.provider_call_id, "reference": str(call.id)}
    await webhook(client, {"kind": "answered", **ids})
    reply = (
        await webhook(client, {"kind": "utterance", "text": "Kitna kharcha hoga?", **ids})
    ).json()
    assert reply["action"] == "end"
    await webhook(client, {"kind": "completed", **ids})
    await run_jobs(db_session, voice.INGEST_CALL_JOB)
    reasons = (
        await db_session.scalars(
            select(HumanIntervention.reason).where(HumanIntervention.organization_id == org.id)
        )
    ).all()
    assert "pricing" in reasons


async def test_unanswered_call_writes_nothing_to_the_conversation(client, tenant, db_session, jobs):
    org, person, call = await placed_call(client, tenant, db_session, jobs)
    ids = {"provider_call_id": call.provider_call_id, "reference": str(call.id)}
    await webhook(client, {"kind": "no_answer", **ids})
    await db_session.refresh(call)
    assert call.status == "no_answer" and call.outcome == "no_conversation"
    assert (
        await db_session.scalars(select(Job).where(Job.type == voice.INGEST_CALL_JOB))
    ).all() == []


async def test_recordings_are_forgotten_after_retention(db_session, tenant):
    org, person = await callable_contact(db_session, tenant)
    call = Call(
        workspace_id=tenant.ws_a,
        organization_id=org.id,
        contact_id=person.id,
        status="completed",
        recording_url="https://provider.example/rec/1",
        recording_expires_at=DAYTIME - timedelta(minutes=1),
    )
    db_session.add(call)
    await db_session.commit()
    assert await voice.purge_recordings(db_session, at=DAYTIME) == 1
    await db_session.refresh(call)
    assert call.recording_url is None


async def test_simulator_endpoint_calls_nobody(client, tenant, db_session):
    org, person = await callable_contact(db_session, tenant)
    resp = await client.post(
        "/calls/simulate",
        json={"organization_id": str(org.id), "lines": ["Yes", "Stop calling"]},
        headers=tenant.a,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome"] == "stop"
    assert FakeVoice.placed == []


async def test_campaign_voice_script_is_used_for_its_calls(client, tenant, db_session, jobs):
    from app.models.campaign import Campaign

    org, person = await callable_contact(db_session, tenant)
    campaign = Campaign(workspace_id=tenant.ws_a, name="Calls", channel="voice", status="draft")
    db_session.add(campaign)
    await db_session.commit()
    script = {
        "purpose": "about school transport",
        "questions": ["How many buses?"],
        "language": "hi",
    }
    resp = await client.patch(
        f"/campaigns/{campaign.id}", json={"voice_script": script}, headers=tenant.a
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["voice_script"]["questions"] == ["How many buses?"]
    campaign.status = "active"
    await db_session.commit()
    resp = await client.post(
        f"/organizations/{org.id}/calls",
        json={"contact_id": str(person.id), "campaign_id": str(campaign.id)},
        headers=tenant.a,
    )
    assert resp.json()["state"]["script"]["purpose"] == "about school transport"
