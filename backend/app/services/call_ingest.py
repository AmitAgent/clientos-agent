"""Post-call pipeline (16E): a finished call feeds the same intelligence as a message.

For one ended call with something the person said, ``ingest_call``:

1. writes the call to the communication log: an outbound entry for what the agent said (so the
   call counts as a touch for first-touch windows and caps) and an inbound entry for the
   person's words (the transcript, encrypted at rest like every body, 15C);
2. runs the conversation pipeline on the inbound entry (11B classification, 11C declines, 11D
   memory, 12A qualification, 12C packets), exactly as for an email or WhatsApp reply; a stop
   request on the call is marked so the rules classify it as an opt-out;
3. opens an intervention when the call itself says a person is needed: the person was
   interested, asked for a person, or asked about pricing (12B), so the owner follows up.

Idempotent: the call keeps the inbound log's id, and a second run does nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.call import Call, CallOutcome
from app.models.communication import CommunicationLog, ConversationSession, Direction
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.services import communications, interventions, notify
from app.services.conversation_pipeline import process_inbound
from app.services.conversations import Attention, ConversationDeps
from app.services.tenancy import get_scoped
from app.services.voice import needs_ingest, turns_of

ATTENTION = {
    CallOutcome.INTERESTED.value: (
        "interest",
        "high",
        "They said yes on the call: send the details or book the call they asked for.",
    ),
    "pricing": (
        "pricing",
        "high",
        "They asked about pricing on the call: call them back to discuss it.",
    ),
    "human": (
        "call_human_request",
        "high",
        "They asked to speak to a person on the call: call them back.",
    ),
}


async def ingest_call(
    session: AsyncSession, workspace_id: uuid.UUID, call_id: uuid.UUID, deps: ConversationDeps
) -> dict[str, Any]:
    call = await get_scoped(session, Call, call_id, workspace_id)
    if call is None:
        return {"skipped": "missing"}
    if call.communication_log_id is not None:
        return {"skipped": "already ingested"}
    if not needs_ingest(call):
        return {"skipped": "nothing said"}
    org = await session.get(Organization, call.organization_id)
    contact = await session.get(OrganizationContact, call.contact_id) if call.contact_id else None
    assert org is not None
    turns = turns_of(call)
    said = "\n".join(t["text"] for t in turns if t.get("speaker") == "agent")
    heard = "\n".join(t["text"] for t in turns if t.get("speaker") == "person")
    common: dict[str, Any] = {
        "contact": contact,
        "address": call.to_number,
        "sender_address": call.from_number,
        "provider": call.provider,
        "campaign_id": call.campaign_id,
    }
    started = call.started_at or call.created_at
    outbound = await communications.record_message(
        session,
        org,
        channel="voice",
        direction=Direction.OUTBOUND.value,
        body=said,
        status="delivered",
        occurred_at=started,
        data={"call_id": str(call.id), "duration_seconds": call.duration_seconds},
        **common,
    )
    outbound.sent_at = started
    human_reason = (call.state or {}).get("human_reason")
    inbound = await communications.record_message(
        session,
        org,
        channel="voice",
        direction=Direction.INBOUND.value,
        body=heard,
        occurred_at=call.ended_at or started,
        data={
            "call_id": str(call.id),
            "call_outcome": call.outcome,
            "stop_request": call.outcome == CallOutcome.STOP.value,
            "human_reason": human_reason,
        },
        **common,
    )
    call.communication_log_id = inbound.id
    await session.commit()

    result = await process_inbound(session, workspace_id, inbound.id, deps)

    key = call.outcome if call.outcome == CallOutcome.INTERESTED.value else human_reason
    opened = None
    if key in ATTENTION:
        reason, urgency, action = ATTENTION[key]
        log = await session.get(CommunicationLog, inbound.id)
        assert log is not None and log.session_id is not None
        conversation = await session.get(ConversationSession, log.session_id)
        assert conversation is not None
        row = await interventions.open_for(
            session,
            conversation,
            Attention(
                reason=reason,
                detail=f"On a call: {heard[:500]}",
                urgency=urgency,
                recommended_action=action,
                log=log,
                data={"call_id": str(call.id)},
            ),
        )
        opened = str(row.id)
        await session.commit()
        await notify.flush_pending(session)
    return {"log_id": str(inbound.id), "pipeline": result, "intervention_id": opened}
