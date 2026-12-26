"""Personal data export, erasure and retention (15C).

* ``export_contact``: everything held about one contact, as JSON (the right of access).
* ``erase_contact``: removes a contact's personal data: the contact's name, role, email and
  phone; message bodies and subjects to and from them; drafts written for them; conversation
  summaries and memory; classification evidence; demo notes; handover packets; unmatched mail
  from their address. **Suppression entries stay**, and the contact's email and phone are
  suppressed if they were not already, so an erased person is never contacted again. The rows
  themselves stay (with ``[erased]`` text) so counts, timelines and the audit log still add up.
* ``purge_declined``: organizations whose lead was Rejected or Do not contact more than
  ``DECLINED_RETENTION_DAYS`` ago have every contact erased. Runs nightly in the worker.

This is not legal advice; see docs/PRIVACY_NOTICE.md for the review item.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.communication import CommunicationLog, ConversationSession
from app.models.conversation import MessageClassification
from app.models.demo import Demo
from app.models.email import UnmatchedEmail
from app.models.intervention import HandoverPacket, HumanIntervention
from app.models.lead import Lead
from app.models.message_draft import MessageDraft
from app.models.organization_contact import OrganizationContact
from app.models.suppression_record import SuppressionRecord, SuppressionSource
from app.models.user import User
from app.models.whatsapp import UnmatchedWhatsApp
from app.services import audit, consent
from app.services.lead_stages import LeadStage

ERASED = "[erased]"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def export_contact(
    session: AsyncSession, workspace_id: uuid.UUID, contact: OrganizationContact
) -> dict[str, Any]:
    identifiers = [v for v in (contact.email, contact.phone) if v]
    logs = (
        await session.scalars(
            select(CommunicationLog)
            .where(
                CommunicationLog.workspace_id == workspace_id,
                CommunicationLog.contact_id == contact.id,
            )
            .order_by(CommunicationLog.occurred_at)
        )
    ).all()
    drafts = (
        await session.scalars(
            select(MessageDraft)
            .where(MessageDraft.workspace_id == workspace_id, MessageDraft.contact_id == contact.id)
            .order_by(MessageDraft.created_at)
        )
    ).all()
    conversations = (
        await session.scalars(
            select(ConversationSession).where(
                ConversationSession.workspace_id == workspace_id,
                ConversationSession.contact_id == contact.id,
            )
        )
    ).all()
    suppressions = (
        (
            await session.scalars(
                select(SuppressionRecord).where(
                    SuppressionRecord.workspace_id == workspace_id,
                    SuppressionRecord.value.in_([i.lower() for i in identifiers] + identifiers),
                )
            )
        ).all()
        if identifiers
        else []
    )
    demos = (
        await session.scalars(
            select(Demo).where(Demo.workspace_id == workspace_id, Demo.contact_id == contact.id)
        )
    ).all()
    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "contact": {
            "id": str(contact.id),
            "organization_id": str(contact.organization_id),
            "name": contact.name,
            "role": contact.role,
            "email": contact.email,
            "phone": contact.phone,
            "source": contact.source,
            "source_url": contact.source_url,
            "verification_status": contact.verification_status,
            "is_publicly_listed": contact.is_publicly_listed,
            "consent_basis": contact.consent_basis,
            "email_opt_in": contact.email_opt_in,
            "whatsapp_opt_in": contact.whatsapp_opt_in,
            "sms_opt_in": contact.sms_opt_in,
            "voice_opt_in": contact.voice_opt_in,
            "created_at": _iso(contact.created_at),
            "erased_at": _iso(contact.erased_at),
        },
        "messages": [
            {
                "id": str(log.id),
                "channel": log.channel,
                "direction": log.direction,
                "status": log.status,
                "address": log.address,
                "subject": log.subject,
                "body": log.body,
                "occurred_at": _iso(log.occurred_at),
            }
            for log in logs
        ],
        "drafts": [
            {
                "id": str(d.id),
                "channel": d.channel,
                "status": d.status,
                "subject": d.subject,
                "body": d.body,
                "created_at": _iso(d.created_at),
            }
            for d in drafts
        ],
        "conversations": [
            {"id": str(c.id), "status": c.status, "summary": c.summary, "memory": c.memory}
            for c in conversations
        ],
        "suppressions": [
            {
                "channel": r.channel,
                "identifier_type": r.identifier_type,
                "value": r.value,
                "reason": r.reason,
                "source": r.source,
                "created_at": _iso(r.created_at),
                "removed_at": _iso(r.removed_at),
            }
            for r in suppressions
        ],
        "demos": [
            {"id": str(d.id), "scheduled_at": _iso(d.scheduled_at), "notes": d.notes} for d in demos
        ],
    }


@dataclass
class ErasureResult:
    contact_id: str
    messages: int = 0
    drafts: int = 0
    conversations: int = 0
    packets: int = 0
    unmatched: int = 0
    suppressions_added: int = 0
    already_erased: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


async def erase_contact(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    contact: OrganizationContact,
    *,
    reason: str,
    user: User | None = None,
) -> ErasureResult:
    """Erase one contact's personal data (no commit). Idempotent."""
    result = ErasureResult(contact_id=str(contact.id))
    if contact.erased_at is not None:
        result.already_erased = True
        return result
    email, phone = contact.email, contact.phone

    # Keep (or add) the suppression first: the person must never be contacted again.
    for identifier_type, value in (("email", email), ("phone", phone)):
        if not value:
            continue
        _, created = await consent.add_suppression(
            session,
            workspace_id,
            identifier_type=identifier_type,
            value=value,
            reason=f"Personal data erased: {reason}"[:1000],
            source=SuppressionSource.ERASURE.value,
            organization_id=contact.organization_id,
            user=user,
        )
        result.suppressions_added += int(created)

    log_ids = list(
        await session.scalars(
            select(CommunicationLog.id).where(
                CommunicationLog.workspace_id == workspace_id,
                CommunicationLog.contact_id == contact.id,
            )
        )
    )
    if log_ids:
        # Through the ORM so the encrypted column type applies.
        for log in await session.scalars(
            select(CommunicationLog).where(CommunicationLog.id.in_(log_ids))
        ):
            log.body, log.subject, log.address, log.data = ERASED, None, None, {}
        await session.execute(
            update(MessageClassification)
            .where(MessageClassification.communication_log_id.in_(log_ids))
            .values(evidence=None)
        )
        result.messages = len(log_ids)

    drafts = await session.execute(
        update(MessageDraft)
        .where(MessageDraft.workspace_id == workspace_id, MessageDraft.contact_id == contact.id)
        .values(body=ERASED, subject=None, facts=[], question=None)
    )
    result.drafts = int(drafts.rowcount or 0)  # type: ignore[attr-defined]

    session_ids = list(
        await session.scalars(
            select(ConversationSession.id).where(
                ConversationSession.workspace_id == workspace_id,
                ConversationSession.contact_id == contact.id,
            )
        )
    )
    if session_ids:
        await session.execute(
            update(ConversationSession)
            .where(ConversationSession.id.in_(session_ids))
            .values(summary=None, memory={}, attention_reason=None, ai_paused_reason=None)
        )
        intervention_ids = list(
            await session.scalars(
                select(HumanIntervention.id).where(HumanIntervention.session_id.in_(session_ids))
            )
        )
        if intervention_ids:
            await session.execute(
                update(HumanIntervention)
                .where(HumanIntervention.id.in_(intervention_ids))
                .values(detail=ERASED, resolution_note=None, data={})
            )
            packets = await session.execute(
                update(HandoverPacket)
                .where(HandoverPacket.intervention_id.in_(intervention_ids))
                .values(packet={"erased": True}, summary=None, next_action=None)
            )
            result.packets = int(packets.rowcount or 0)  # type: ignore[attr-defined]
        result.conversations = len(session_ids)

    await session.execute(
        update(Demo)
        .where(Demo.workspace_id == workspace_id, Demo.contact_id == contact.id)
        .values(notes=None)
    )
    if email:
        removed = await session.execute(
            delete(UnmatchedEmail).where(
                UnmatchedEmail.workspace_id == workspace_id,
                UnmatchedEmail.from_address == email.lower(),
            )
        )
        result.unmatched += int(removed.rowcount or 0)  # type: ignore[attr-defined]
    if phone:
        removed = await session.execute(
            delete(UnmatchedWhatsApp).where(
                UnmatchedWhatsApp.workspace_id == workspace_id,
                UnmatchedWhatsApp.from_phone == phone,
            )
        )
        result.unmatched += int(removed.rowcount or 0)  # type: ignore[attr-defined]

    contact.name = contact.role = contact.email = contact.phone = None
    contact.email_validity_reason = None
    contact.source_url = contact.verification_note = None
    contact.email_opt_in = contact.whatsapp_opt_in = None
    contact.sms_opt_in = contact.voice_opt_in = None
    contact.erased_at = datetime.now(UTC)
    await session.flush()
    return result


async def purge_declined(
    session: AsyncSession, retention_days: int, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Erase the contacts of organizations declined more than ``retention_days`` ago. Each
    organization gets one ``retention.purge`` audit entry. No commit."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=retention_days)
    leads = (
        await session.scalars(
            select(Lead).where(
                Lead.stage.in_([LeadStage.REJECTED.value, LeadStage.DO_NOT_CONTACT.value]),
                Lead.stage_changed_at < cutoff,
            )
        )
    ).all()
    report = []
    for lead in leads:
        contacts = (
            await session.scalars(
                select(OrganizationContact).where(
                    OrganizationContact.organization_id == lead.organization_id,
                    OrganizationContact.erased_at.is_(None),
                )
            )
        ).all()
        if not contacts:
            continue
        for contact in contacts:
            await erase_contact(
                session,
                lead.workspace_id,
                contact,
                reason=f"retention: lead {lead.stage} for over {retention_days} days",
            )
        await audit.record(
            session,
            lead.workspace_id,
            "retention.purge",
            target_type="organization",
            target_id=lead.organization_id,
            details={"contacts": len(contacts), "stage": lead.stage, "days": retention_days},
        )
        report.append({"organization_id": str(lead.organization_id), "contacts": len(contacts)})
    return report
