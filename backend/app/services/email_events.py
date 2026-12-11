"""Delivery events (9E): bounces, complaints and deliveries applied to messages and contacts.

``apply_event`` takes one provider-neutral ``DeliveryEvent`` (SES today, ``integrations/email``):

* Each event is stored once (``email_events``, unique per provider event and address): a webhook
  delivered twice changes nothing the second time.
* ``delivered``: the message becomes ``delivered`` (never over a bounce or complaint).
* ``hard_bounce``: the message is ``bounced``; the address is suppressed for email and marked
  invalid on every contact that has it, so 8G refuses further sends.
* ``soft_bounce``: counted per address; ``EMAIL_SOFT_BOUNCE_LIMIT`` of them suppress it.
* ``complaint``: the message is ``complained``; the address is suppressed on every channel and the
  campaign's complaint count goes up.

After a bounce or complaint the deliverability gate (9H) re-checks the sending domain and pauses
campaigns when a rate is over its limit. Events for messages we do not know are ignored.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.integrations.email.base import DeliveryEvent
from app.models.campaign import Campaign
from app.models.communication import CommunicationLog, MessageStatus
from app.models.email import EmailEvent, EmailEventKind
from app.models.organization_contact import EmailValidity, OrganizationContact
from app.models.suppression_record import SuppressionChannel, SuppressionSource
from app.services import consent
from app.services.merge import MoveRowsMergeHandler, register_merge_handler

logger = logging.getLogger(__name__)

# A later event never overwrites these.
FINAL = {MessageStatus.BOUNCED.value, MessageStatus.COMPLAINED.value}


async def _log_for(session: AsyncSession, event: DeliveryEvent) -> CommunicationLog | None:
    return await session.scalar(
        select(CommunicationLog).where(
            CommunicationLog.channel == "email",
            CommunicationLog.provider_message_id == event.provider_message_id,
        )
    )


async def _suppress(
    session: AsyncSession, log: CommunicationLog, address: str, channel: str, source: str, why: str
) -> None:
    await consent.add_suppression(
        session,
        log.workspace_id,
        identifier_type="email",
        value=address,
        reason=why,
        channel=channel,
        source=source,
        organization_id=log.organization_id,
    )


async def apply_event(
    session: AsyncSession, event: DeliveryEvent, settings: Settings
) -> dict[str, Any]:
    """Apply one event. Returns {"result": applied | duplicate | unknown_message}. Flushes."""
    log = await _log_for(session, event)
    if log is None:
        logger.info("email event for an unknown message", extra={"event_id": event.event_id})
        return {"result": "unknown_message"}
    row = EmailEvent(
        workspace_id=log.workspace_id,
        provider=event.provider,
        event_id=event.event_id,
        kind=EmailEventKind(event.kind).value,
        address=event.address,
        communication_log_id=log.id,
        organization_id=log.organization_id,
        occurred_at=event.occurred_at,
        detail=(event.detail or "")[:2000] or None,
        data=event.data,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError:
        return {"result": "duplicate"}

    kind = EmailEventKind(event.kind)
    if kind is EmailEventKind.DELIVERED:
        if log.status not in FINAL:
            log.status = MessageStatus.DELIVERED.value
            log.delivered_at = event.occurred_at
    elif kind is EmailEventKind.HARD_BOUNCE:
        log.status = MessageStatus.BOUNCED.value
        log.error = event.detail or "Hard bounce"
        await _suppress(
            session,
            log,
            event.address,
            SuppressionChannel.EMAIL.value,
            SuppressionSource.BOUNCE.value,
            f"Hard bounce: {event.detail or 'address does not exist'}"[:500],
        )
        contacts = await session.scalars(
            select(OrganizationContact).where(
                OrganizationContact.workspace_id == log.workspace_id,
                func.lower(OrganizationContact.email) == event.address,
            )
        )
        for contact in contacts:
            contact.email_validity = EmailValidity.INVALID.value
            contact.email_validity_reason = "Hard bounce"
    elif kind is EmailEventKind.SOFT_BOUNCE:
        log.data = {**log.data, "soft_bounces": int(log.data.get("soft_bounces", 0)) + 1}
        count = (
            await session.scalar(
                select(func.count())
                .select_from(EmailEvent)
                .where(
                    EmailEvent.workspace_id == log.workspace_id,
                    EmailEvent.address == event.address,
                    EmailEvent.kind == EmailEventKind.SOFT_BOUNCE.value,
                )
            )
            or 0
        )
        if count >= settings.email_soft_bounce_limit:
            await _suppress(
                session,
                log,
                event.address,
                SuppressionChannel.EMAIL.value,
                SuppressionSource.BOUNCE.value,
                f"{count} soft bounces",
            )
    elif kind is EmailEventKind.COMPLAINT:
        log.status = MessageStatus.COMPLAINED.value
        await _suppress(
            session,
            log,
            event.address,
            SuppressionChannel.ANY.value,
            SuppressionSource.COMPLAINT.value,
            "Marked our email as spam",
        )
        if log.campaign_id:
            campaign = await session.get(Campaign, log.campaign_id)
            if campaign is not None:
                campaign.complaint_count = (campaign.complaint_count or 0) + 1
    await session.flush()

    if kind in (EmailEventKind.HARD_BOUNCE, EmailEventKind.COMPLAINT) and log.sender_address:
        from app.services import deliverability

        await deliverability.enforce(
            session, log.workspace_id, log.sender_address, settings, event.occurred_at
        )
    return {"result": "applied", "kind": kind.value}


register_merge_handler(MoveRowsMergeHandler(EmailEvent))
