"""Voice calls (16B-16E): request a call, follow it through the provider's events, and hand the
result to the same intelligence as a message.

* ``request_call`` runs the voice policy (``services/voice_policy.py``). A refused call is still
  recorded (status ``blocked`` with the decision), so the owner sees why; an allowed one is
  queued as a ``place_call`` job, which goes through ``dispatch.place_call`` (the only code that
  reaches a voice provider) and re-checks the policy at the moment of dialling.
* ``handle_event`` applies one provider event. For each thing the person says it runs the call
  agent (``agents/voice/conversation.py``) and returns what to say and whether to continue, end or
  transfer; the agent's tools take effect here (a stop request suppresses the number on every
  channel at once).
* When the call ends, ``finish`` stores the transcript and queues ``ingest_call`` (16E).
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.voice.conversation import (
    CallScript,
    CallState,
    Stage,
    Tool,
    ToolCall,
    VoiceAgent,
)
from app.core.config import Settings
from app.core.errors import AppError
from app.integrations.voice.base import CallEvent, CallEventKind
from app.models.builder import ProposalStatus, SolutionProposal
from app.models.call import Call, CallOutcome, CallStatus
from app.models.campaign import Campaign
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.user import User
from app.models.workspace import Workspace
from app.services import decline_handler
from app.services.merge import MoveRowsMergeHandler, register_merge_handler
from app.services.voice_policy import PROMOTIONAL, SERVICE, evaluate_call

logger = logging.getLogger(__name__)

PLACE_CALL_JOB = "place_call"
INGEST_CALL_JOB = "ingest_call"
DEFAULT_PURPOSE = "about how software could save your team time"
STATUS_FOR = {
    CallEventKind.RINGING: CallStatus.RINGING,
    CallEventKind.ANSWERED: CallStatus.IN_PROGRESS,
    CallEventKind.UTTERANCE: CallStatus.IN_PROGRESS,
    CallEventKind.COMPLETED: CallStatus.COMPLETED,
    CallEventKind.TRANSFERRED: CallStatus.COMPLETED,
    CallEventKind.NO_ANSWER: CallStatus.NO_ANSWER,
    CallEventKind.BUSY: CallStatus.BUSY,
    CallEventKind.FAILED: CallStatus.FAILED,
}
END_EVENTS = {
    CallEventKind.COMPLETED,
    CallEventKind.TRANSFERRED,
    CallEventKind.NO_ANSWER,
    CallEventKind.BUSY,
    CallEventKind.FAILED,
}


def now() -> datetime:
    return datetime.now(UTC)


def decision_dict(evaluation: Any) -> dict[str, Any]:
    return {
        "allowed": evaluation.allowed,
        "reason": evaluation.reason,
        "rules": [r.as_dict() for r in evaluation.rules],
    }


def turns_of(call: Call) -> list[dict[str, Any]]:
    try:
        value = json.loads(call.turns or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def add_turn(call: Call, speaker: str, text: str) -> None:
    if text:
        call.turns = json.dumps([*turns_of(call), {"speaker": speaker, "text": text}])


async def value_line(session: AsyncSession, org: Organization) -> str | None:
    """One sentence from the organization's approved proposal (never invented)."""
    proposal = await session.scalar(
        select(SolutionProposal)
        .where(
            SolutionProposal.workspace_id == org.workspace_id,
            SolutionProposal.organization_id == org.id,
            SolutionProposal.is_current.is_(True),
            SolutionProposal.status.in_([ProposalStatus.APPROVED.value, ProposalStatus.SENT.value]),
        )
        .order_by(SolutionProposal.approved_at.desc().nulls_last())
    )
    if proposal is None:
        return None
    for section in proposal.one_page or proposal.sections or []:
        body = str((section or {}).get("body") or "").strip()
        if body:
            sentence = body.replace("\n", " ").split(". ")[0].strip().rstrip(".")
            return sentence[:300] + "." if sentence else None
    return None


async def build_script(session: AsyncSession, call: Call, settings: Settings) -> CallScript:
    org = await session.get(Organization, call.organization_id)
    workspace = await session.get(Workspace, call.workspace_id)
    assert org is not None and workspace is not None
    config = (call.state or {}).get("script", {})
    return CallScript(
        business=workspace.name,
        organization=org.name,
        purpose=config.get("purpose") or DEFAULT_PURPOSE,
        questions=tuple(config.get("questions") or ())[:2],
        value=await value_line(session, org),
        language=config.get("language") or "en",
        can_transfer=bool(settings.voice_transfer_number),
    )


async def request_call(
    session: AsyncSession,
    org: Organization,
    contact: OrganizationContact,
    settings: Settings,
    *,
    campaign: Campaign | None = None,
    purpose: str = PROMOTIONAL,
    script: dict[str, Any] | None = None,
    user: User | None = None,
) -> Call:
    """Record the call and its policy decision. Flushes; the caller commits and, for a queued
    call, enqueues ``place_call``."""
    if purpose not in (PROMOTIONAL, SERVICE):
        raise AppError("invalid_purpose", "Purpose must be promotional or service.", 422)
    evaluation = await evaluate_call(
        session, org, contact, settings, campaign=campaign, purpose=purpose, now=now()
    )
    call = Call(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        contact_id=contact.id,
        campaign_id=campaign.id if campaign else None,
        requested_by_id=user.id if user else None,
        purpose=purpose,
        to_number=evaluation.address,
        from_number=settings.voice_from_number or None,
        status=CallStatus.QUEUED.value if evaluation.allowed else CallStatus.BLOCKED.value,
        decision=decision_dict(evaluation),
        state={
            "script": script or (campaign.voice_script if campaign else None) or {},
            "agent": CallState().as_dict(),
        },
    )
    session.add(call)
    await session.flush()
    logger.info(
        "call requested",
        extra={"call_id": str(call.id), "allowed": evaluation.allowed},
    )
    return call


@dataclass
class EventReply:
    """What the provider should do after an event: say ``say`` (if any), then continue, end or
    transfer to ``transfer_to``."""

    action: str = "continue"  # continue, end, transfer, none
    say: str | None = None
    transfer_to: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"action": self.action, "say": self.say, "transfer_to": self.transfer_to}


async def find_call(session: AsyncSession, provider: str, event: CallEvent) -> Call | None:
    if event.reference:
        try:
            call = await session.get(Call, uuid.UUID(event.reference))
        except ValueError:
            call = None
        if call is not None:
            return call
    return await session.scalar(
        select(Call).where(
            Call.provider == provider, Call.provider_call_id == event.provider_call_id
        )
    )


def next_calling_slot(when: datetime, settings: Settings) -> datetime:
    """The start of the next calling window on an allowed weekday, at least a day away."""
    zone = ZoneInfo(settings.send_timezone)
    here = (when + timedelta(days=1)).astimezone(zone)
    for _ in range(8):
        if here.weekday() in settings.voice_weekday_set:
            break
        here += timedelta(days=1)
    return here.replace(
        hour=settings.voice_call_start_hour, minute=0, second=0, microsecond=0
    ).astimezone(UTC)


async def apply_tool(
    session: AsyncSession, call: Call, tool: ToolCall, settings: Settings
) -> EventReply:
    org = await session.get(Organization, call.organization_id)
    contact = await session.get(OrganizationContact, call.contact_id) if call.contact_id else None
    assert org is not None
    if tool.tool is Tool.END_CALL:
        if tool.reason == "stop":
            added = await decline_handler.suppress_contact(session, org, contact)
            logger.info(
                "call stop request honoured", extra={"call_id": str(call.id), "added": added}
            )
        return EventReply("end")
    if tool.tool is Tool.REQUEST_HUMAN:
        call.state = {**(call.state or {}), "human_reason": tool.reason, "human_text": tool.detail}
        if settings.voice_transfer_number:
            return EventReply("transfer", transfer_to=settings.voice_transfer_number)
        return EventReply("end")
    # SCHEDULE_CALLBACK
    call.callback_at = next_calling_slot(now(), settings)
    return EventReply("end")


async def handle_event(
    session: AsyncSession, provider: str, event: CallEvent, settings: Settings
) -> tuple[Call | None, EventReply]:
    """Apply one event. Flushes; the caller commits, then enqueues ``ingest_call`` when
    ``call.status`` ended (see ``finish``)."""
    call = await find_call(session, provider, event)
    if call is None:
        logger.warning("voice event for an unknown call", extra={"provider": provider})
        return None, EventReply("none")
    if call.status in (CallStatus.BLOCKED.value, CallStatus.CANCELLED.value):
        return call, EventReply("end")
    when = event.occurred_at or now()
    new_status = STATUS_FOR[event.kind]
    ended = call.ended_at is not None
    if not ended:
        call.status = new_status.value
    if event.kind is CallEventKind.ANSWERED and call.started_at is None:
        call.started_at = when
        agent = VoiceAgent(await build_script(session, call, settings))
        opening = agent.opening()
        if not turns_of(call):
            add_turn(call, "agent", opening)
        await session.flush()
        return call, EventReply("continue", say=opening)

    if event.kind is CallEventKind.UTTERANCE and not ended:
        state = CallState.from_dict((call.state or {}).get("agent"))
        agent = VoiceAgent(await build_script(session, call, settings))
        add_turn(call, "person", event.text or "")
        turn = agent.respond(state, event.text or "")
        add_turn(call, "agent", turn.say)
        call.state = {**(call.state or {}), "agent": state.as_dict()}
        if state.outcome:
            call.outcome = state.outcome
        reply = EventReply("continue", say=turn.say)
        if turn.tool is not None:
            effect = await apply_tool(session, call, turn.tool, settings)
            reply = EventReply(effect.action, say=turn.say, transfer_to=effect.transfer_to)
        if state.stage is Stage.ENDED and reply.action == "continue":
            reply.action = "end"
        await session.flush()
        return call, reply

    if event.kind in END_EVENTS and not ended:
        call.ended_at = when
        call.duration_seconds = event.duration_seconds
        if event.transcript:  # a provider that ran the script sends the whole transcript
            call.turns = json.dumps(
                [{"speaker": t.speaker, "text": t.text} for t in event.transcript]
            )
        if event.recording_url:
            call.recording_url = event.recording_url
            call.recording_expires_at = when + timedelta(
                days=settings.voice_recording_retention_days
            )
        if event.error:
            call.error = event.error[:2000]
        if event.kind is CallEventKind.TRANSFERRED:
            call.outcome = CallOutcome.TRANSFERRED.value
        elif call.outcome is None:
            call.outcome = (
                CallOutcome.NO_CONVERSATION.value
                if not any(t.get("speaker") == "person" for t in turns_of(call))
                else None
            )
    await session.flush()
    return call, EventReply("none")


def needs_ingest(call: Call) -> bool:
    """An ended call with something the person said: 16E reads it."""
    return call.ended_at is not None and any(t.get("speaker") == "person" for t in turns_of(call))


async def purge_recordings(session: AsyncSession, at: datetime | None = None) -> int:
    """Forget recordings past their retention (16E). The provider deletes the audio on its side
    by its own retention setting, which must not exceed ours. Commits."""
    at = at or now()
    rows = (
        await session.scalars(
            select(Call).where(Call.recording_url.is_not(None), Call.recording_expires_at <= at)
        )
    ).all()
    for call in rows:
        call.recording_url = None
    await session.commit()
    return len(rows)


# 2G: calls move with their organization on merge.
register_merge_handler(MoveRowsMergeHandler(Call))
