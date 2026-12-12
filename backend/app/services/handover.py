"""Handover packets (12C): what the owner needs to take over a conversation, in one view.

The packet is assembled from stored facts: the organization, its contacts, the lead stage, why
the owner is needed (the trigger and the message), the conversation's summary, requirements,
objections and preferences (11D), the approved proposal (7D), research claims nobody confirmed
yet (to check before relying on them), the last messages and a link to the full transcript. Only
the briefing at the top (``summary``, ``next_action``) is written by the handover agent, from those
facts; without a model, or when it fails, the conversation summary and the trigger's recommended
action stand in.

Each build is a new version (``handover_packets``). The conversation pipeline rebuilds the
packets of a conversation's active interventions when a new message arrives; a build is skipped
when nothing newer than the last version arrived (unless forced).
"""

from __future__ import annotations

import contextvars
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.conversation.handover import AGENT, PROMPT, brief
from app.core.prompts import get_prompt
from app.models.communication import CommunicationLog, ConversationSession
from app.models.intervention import ACTIVE_STATUSES, HandoverPacket, HumanIntervention
from app.models.lead import Lead
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.research_claim import ClaimStatus, ResearchClaim
from app.services import conversation_memory
from app.services.agent_tracking import track_execution
from app.services.claims import ORGANIZATION
from app.services.conversations import ConversationDeps
from app.services.identity_resolution import conversation_messages

logger = logging.getLogger(__name__)

# True while the conversation pipeline runs: it builds the packets itself at the end, once.
building_later: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "handover_building_later", default=False
)
UNCONFIRMED = (
    ClaimStatus.INFERRED.value,
    ClaimStatus.ASSUMPTION.value,
    ClaimStatus.UNVERIFIED.value,
)
RECENT = 8


def transcript_link(conversation_id: Any) -> str:
    return f"/communications?c={conversation_id}"


async def _facts(session: AsyncSession, row: HumanIntervention) -> dict[str, Any]:
    org = await session.get(Organization, row.organization_id)
    assert org is not None
    conversation = (
        await session.get(ConversationSession, row.session_id) if row.session_id else None
    )
    contacts = list(
        await session.scalars(
            select(OrganizationContact)
            .where(OrganizationContact.organization_id == org.id)
            .order_by(OrganizationContact.is_decision_maker.desc(), OrganizationContact.created_at)
            .limit(5)
        )
    )
    lead = await session.scalar(
        select(Lead).where(Lead.organization_id == org.id, Lead.archived_at.is_(None))
    )
    claims = list(
        await session.scalars(
            select(ResearchClaim)
            .where(
                ResearchClaim.workspace_id == org.workspace_id,
                ResearchClaim.subject_type == ORGANIZATION,
                ResearchClaim.subject_id == org.id,
                ResearchClaim.status.in_(UNCONFIRMED),
            )
            .order_by(ResearchClaim.created_at)
            .limit(10)
        )
    )
    memory = conversation_memory.memory_of(conversation) if conversation else {}
    messages = (
        await conversation_messages(session, conversation, limit=RECENT) if conversation else []
    )
    trigger_log = (
        await session.get(CommunicationLog, row.communication_log_id)
        if row.communication_log_id
        else None
    )
    proposal = await conversation_memory.proposal_summary(session, org)

    def items(key: str) -> list[str]:
        return [str(i.get("text", "")) for i in memory.get(key, []) if i.get("text")]

    return {
        "organization": {
            "id": str(org.id),
            "name": org.name,
            "industry": org.industry,
            "city": org.city,
            "state": org.state,
            "website": org.website,
            "phone": org.phone_e164,
        },
        "contacts": [
            {
                "id": str(c.id),
                "name": c.name,
                "role": c.role,
                "email": c.email,
                "phone": c.phone,
                "decision_maker": c.is_decision_maker,
            }
            for c in contacts
        ],
        "lead_stage": lead.stage if lead else None,
        "trigger": {
            "reason": row.reason,
            "urgency": row.urgency,
            "detail": row.detail,
            "recommended_action": row.recommended_action,
            "message": trigger_log.body[:2000] if trigger_log else None,
            "channel": trigger_log.channel if trigger_log else None,
            "count": row.trigger_count,
        },
        "conversation_summary": memory.get("summary"),
        "requirements": items("requirements"),
        "objections": items("objections"),
        "preferences": items("preferences"),
        "proposal": proposal,
        "claims_to_confirm": [
            {"id": str(c.id), "text": c.claim_text, "status": c.status, "source": c.source_url}
            for c in claims
        ],
        "recent_messages": [
            {
                "id": str(m.id),
                "direction": m.direction,
                "channel": m.channel,
                "at": m.occurred_at.isoformat(),
                "body": m.body[:1000],
            }
            for m in messages
        ],
        "transcript_link": transcript_link(row.session_id) if row.session_id else None,
    }


def _facts_text(facts: dict[str, Any]) -> str:
    lines = []
    org = facts["organization"]
    where = ", ".join(x for x in (org.get("city"), org.get("state")) if x)
    lines.append(
        f"- {org['name']} ({org.get('industry') or 'industry unknown'}"
        + (f", {where})" if where else ")")
    )
    for c in facts["contacts"]:
        lines.append(f"- Contact: {c['name'] or 'unnamed'}{', ' + c['role'] if c['role'] else ''}")
    if facts["lead_stage"]:
        lines.append(f"- Lead stage: {facts['lead_stage']}")
    for key, title in (
        ("requirements", "Requirement"),
        ("objections", "Objection"),
        ("preferences", "Preference"),
    ):
        lines += [f"- {title}: {text}" for text in facts[key]]
    if facts["proposal"]:
        lines.append(f"- Approved proposal: {facts['proposal'][:1500]}")
    if facts["conversation_summary"]:
        lines.append(f"- Earlier conversation: {facts['conversation_summary']}")
    return "\n".join(lines)


def _transcript(facts: dict[str, Any]) -> str:
    return "\n".join(
        f"[{'them' if m['direction'] == 'inbound' else 'us'}, {m['channel']}] {m['body']}"
        for m in facts["recent_messages"]
    )


async def latest_packet(session: AsyncSession, intervention_id: Any) -> HandoverPacket | None:
    return await session.scalar(
        select(HandoverPacket)
        .where(HandoverPacket.intervention_id == intervention_id)
        .order_by(HandoverPacket.version.desc())
        .limit(1)
    )


async def build_packet(
    session: AsyncSession,
    row: HumanIntervention,
    deps: ConversationDeps | None = None,
    *,
    force: bool = False,
) -> HandoverPacket | None:
    """Build a new version of the packet. Flushes. None when nothing changed since the last one."""
    facts = await _facts(session, row)
    newest = facts["recent_messages"][-1]["id"] if facts["recent_messages"] else None
    previous = await latest_packet(session, row.id)
    if (
        previous is not None
        and not force
        and str(previous.built_from_log_id) == str(newest)
        and previous.packet.get("trigger", {}).get("count") == row.trigger_count
    ):
        return None

    summary = facts["conversation_summary"] or row.detail
    next_action = row.recommended_action
    execution_id = None
    if deps is not None and deps.llm is not None:
        try:
            async with track_execution(
                row.workspace_id,
                AGENT,
                prompt=get_prompt(*PROMPT),
                entity=(ORGANIZATION, row.organization_id),
                settings=deps.settings,
                session_factory=deps.session_factory,
            ) as execution:
                result = await brief(
                    execution.llm(deps.llm),
                    organization=facts["organization"]["name"],
                    trigger=f"{row.reason}: {row.detail}",
                    facts=_facts_text(facts),
                    transcript=_transcript(facts),
                )
            summary, next_action = result.output.summary, result.output.next_action
            execution_id = execution.id
        except Exception as exc:  # the stored facts still make a usable packet
            logger.warning("handover briefing failed", extra={"error": str(exc)[:200]})
            facts["briefing_error"] = str(exc)[:200]

    version = (
        await session.scalar(
            select(func.max(HandoverPacket.version)).where(HandoverPacket.intervention_id == row.id)
        )
        or 0
    ) + 1
    packet = HandoverPacket(
        workspace_id=row.workspace_id,
        intervention_id=row.id,
        organization_id=row.organization_id,
        version=version,
        packet=facts,
        summary=summary,
        next_action=next_action,
        built_from_log_id=newest,
        execution_id=execution_id,
    )
    session.add(packet)
    await session.flush()
    return packet


async def refresh_for_conversation(
    session: AsyncSession, conversation: ConversationSession, deps: ConversationDeps | None
) -> list[int]:
    """Rebuild the packets of the conversation's active interventions (after a new message)."""
    rows = list(
        await session.scalars(
            select(HumanIntervention).where(
                HumanIntervention.session_id == conversation.id,
                HumanIntervention.status.in_(ACTIVE_STATUSES),
            )
        )
    )
    built = []
    for row in rows:
        packet = await build_packet(session, row, deps)
        if packet is not None:
            built.append(packet.version)
    return built
