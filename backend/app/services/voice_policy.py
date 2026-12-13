"""Voice policy (16B): whether a call may be placed now. The voice counterpart of the send policy
(8G, ``services/send_policy.py``), with the rules from the voice decision record (16A,
docs/decisions/voice-provider.md). Every rule runs; the call is placed only when all pass, and
the decision is stored on the call, allowed or not.

Rules (settings in parentheses):

* ``voice_enabled``: voice is switched on (``VOICE_ENABLED``, off by default: V1-V8 first).
* ``consent``: the consent gate (8A) for the voice channel: not suppressed, not opted out, and
  an opt-in or a strong consent basis (V3).
* ``dnd``: a promotional call to a number without an explicit voice opt-in needs a recent
  Do Not Call scrub that came back clear (``VOICE_DND_MAX_AGE_DAYS``; V3).
* ``not_declined``: the lead is not Rejected and the campaign target did not decline.
* ``campaign_active``: the campaign, when there is one, is active.
* ``calling_hours``: inside ``VOICE_CALL_START_HOUR`` to ``VOICE_CALL_END_HOUR`` on
  ``VOICE_CALL_WEEKDAYS`` in ``SEND_TIMEZONE`` (V4).
* ``daily_cap``: fewer than ``VOICE_DAILY_CAP`` calls placed today in the workspace.
* ``retry_spacing``: no call to the contact in the last ``VOICE_RETRY_DAYS``, unless they asked
  for a callback that is now due; never two live calls to one contact.
* ``ai_not_paused``: the conversation with the contact is not paused (12F).
* ``allowed_recipient``: outside production only numbers in ``ALLOWED_RECIPIENTS`` (the owner's
  own phones, 16D).
* ``caller_id``: a calling number (``VOICE_FROM_NUMBER``) and a registered provider exist (V1).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.call import ACTIVE, Call, CallOutcome, CallStatus
from app.models.campaign import Campaign, CampaignStatus, CampaignTarget, TargetStatus
from app.models.communication import ConversationSession, SessionStatus
from app.models.lead import Lead
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.services import consent, workspace_settings
from app.services.send_policy import SendEvaluation, local, recipient_allowed, start_of_local_day

PROMOTIONAL = "promotional"
SERVICE = "service"
NOT_PLACED = (CallStatus.BLOCKED.value, CallStatus.CANCELLED.value)


def _other_than(call_id: uuid.UUID | None) -> list[Any]:
    return [Call.id != call_id] if call_id else []


async def evaluate_call(
    session: AsyncSession,
    org: Organization,
    contact: OrganizationContact | None,
    settings: Settings,
    *,
    campaign: Campaign | None = None,
    purpose: str = PROMOTIONAL,
    exclude_call_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> SendEvaluation:
    now = now or datetime.now(UTC)
    settings = await workspace_settings.effective(session, org.workspace_id, settings)
    result = SendEvaluation(contact=contact)

    result.add(
        "voice_enabled",
        settings.voice_enabled,
        "Voice calling is on."
        if settings.voice_enabled
        else "Voice calling is off (VOICE_ENABLED); see docs/decisions/voice-provider.md.",
    )

    decision = await consent.can_contact(session, org, contact, "voice")
    result.consent = decision
    result.address = decision.address
    result.add(
        "consent",
        decision.allowed,
        "The contact may be called." if decision.allowed else (decision.reason or "Blocked."),
    )

    if purpose == PROMOTIONAL and contact is not None and contact.voice_opt_in is not True:
        fresh = contact.dnd_checked_at is not None and contact.dnd_checked_at >= now - timedelta(
            days=settings.voice_dnd_max_age_days
        )
        ok = contact.dnd_status == "clear" and fresh
        if ok:
            message = "The number was scrubbed against DND recently and is clear."
        elif contact.dnd_status == "registered":
            message = "The number is on the Do Not Call registry and gave no explicit consent."
        else:
            message = (
                f"No DND scrub in the last {settings.voice_dnd_max_age_days} days; scrub the "
                "number or record the contact's explicit consent to calls."
            )
        result.add("dnd", ok, message)
    else:
        result.add("dnd", True, "Explicit consent to calls, or a service call.")

    lead = await session.scalar(
        select(Lead).where(
            Lead.workspace_id == org.workspace_id,
            Lead.organization_id == org.id,
            Lead.archived_at.is_(None),
        )
    )
    target = None
    if campaign is not None:
        target = await session.scalar(
            select(CampaignTarget).where(
                CampaignTarget.campaign_id == campaign.id,
                CampaignTarget.organization_id == org.id,
            )
        )
    declined = (lead is not None and lead.stage == "rejected") or (
        target is not None and target.status == TargetStatus.DECLINED.value
    )
    result.add(
        "not_declined",
        not declined,
        "They have not declined." if not declined else "They declined; no calls.",
    )

    if campaign is not None:
        active = campaign.status == CampaignStatus.ACTIVE.value
        result.add(
            "campaign_active",
            active,
            "The campaign is active." if active else f"The campaign is {campaign.status}.",
        )

    here = local(now, settings)
    in_hours = settings.voice_call_start_hour <= here.hour < settings.voice_call_end_hour
    in_days = here.weekday() in settings.voice_weekday_set
    result.add(
        "calling_hours",
        in_hours and in_days,
        f"{here:%a %H:%M} local time is a calling hour."
        if in_hours and in_days
        else f"{here:%a %H:%M} local time is outside calling hours "
        f"({settings.voice_call_start_hour:02d}:00-{settings.voice_call_end_hour:02d}:00).",
    )

    placed_today = (
        await session.scalar(
            select(func.count())
            .select_from(Call)
            .where(
                Call.workspace_id == org.workspace_id,
                Call.status.not_in(NOT_PLACED),
                Call.created_at >= start_of_local_day(now, settings),
                *_other_than(exclude_call_id),
            )
        )
        or 0
    )
    result.add(
        "daily_cap",
        placed_today < settings.voice_daily_cap,
        f"{placed_today} of {settings.voice_daily_cap} calls placed today.",
    )

    if contact is not None:
        recent = (
            await session.scalars(
                select(Call)
                .where(
                    Call.workspace_id == org.workspace_id,
                    Call.contact_id == contact.id,
                    Call.status.not_in(NOT_PLACED),
                    *_other_than(exclude_call_id),
                    Call.created_at >= now - timedelta(days=max(settings.voice_retry_days, 1)),
                )
                .order_by(Call.created_at.desc())
            )
        ).all()
        live = [c for c in recent if c.status in {s.value for s in ACTIVE}]
        callback_due = bool(
            recent
            and recent[0].outcome == CallOutcome.CALLBACK.value
            and recent[0].callback_at is not None
            and recent[0].callback_at <= now
        )
        if live:
            result.add("retry_spacing", False, "A call to this contact is already in progress.")
        elif recent and not callback_due and settings.voice_retry_days > 0:
            result.add(
                "retry_spacing",
                False,
                f"Called {recent[0].created_at:%Y-%m-%d}; wait {settings.voice_retry_days} days "
                "between attempts unless they ask for a callback.",
            )
        else:
            result.add(
                "retry_spacing",
                True,
                "A requested callback is due." if callback_due else "No recent call.",
            )

    paused = await session.scalar(
        select(ConversationSession.id).where(
            ConversationSession.workspace_id == org.workspace_id,
            ConversationSession.organization_id == org.id,
            ConversationSession.status == SessionStatus.OPEN.value,
            ConversationSession.ai_paused.is_(True),
            ConversationSession.contact_id == (contact.id if contact else None),
        )
    )
    result.add(
        "ai_not_paused",
        paused is None,
        "The conversation is not paused."
        if paused is None
        else "The owner took over this conversation; the AI does not call.",
    )

    if settings.app_env != "production":
        ok = bool(result.address) and recipient_allowed(result.address or "", settings)
        result.add(
            "allowed_recipient",
            ok,
            "The number is on the development allow-list."
            if ok
            else f"Outside production only ALLOWED_RECIPIENTS are called; "
            f"{result.address or 'no number'} is not on it.",
        )

    from app.integrations.voice.base import voice_provider_names

    registered = settings.voice_provider in voice_provider_names()
    ok = bool(settings.voice_from_number) and registered
    result.add(
        "caller_id",
        ok,
        f"Calling from {settings.voice_from_number} through {settings.voice_provider}."
        if ok
        else "Set VOICE_FROM_NUMBER (a registered 140/1600-series number) and a voice provider.",
    )
    return result
