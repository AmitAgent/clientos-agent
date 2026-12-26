"""Send policy (8G): the single place that decides whether a message may go out now.

``evaluate_send`` runs every rule and returns each one's result; the message goes out only when
all pass. ``services/dispatch.py`` calls it for every message and records the decision
(``send_decisions``), allow or deny, with each rule's outcome.

Rules (settings in parentheses):

* ``approved``: the draft is the current version and approved (``REQUIRE_APPROVAL``; when it is
  false, a draft pending approval may also go).
* ``consent``: the consent gate (8A) allows this contact on this channel.
* ``first_touch_window``: no message went to the organization on any channel in the last N days
  (``SEND_FIRST_TOUCH_WINDOW_DAYS``) before a first touch.
* ``max_follow_ups``: at most N follow-ups (``SEND_MAX_FOLLOW_UPS``).
* ``not_declined``: the target did not decline and the lead is not Rejected.
* ``campaign_active``: the draft's campaign is active.
* ``campaign_daily_cap`` and ``daily_cap``: today's sends (local day) under the campaign's cap
  and the workspace cap (``SEND_DAILY_CAP``).
* ``quiet_hours``: not inside quiet hours (``SEND_QUIET_START_HOUR`` to ``SEND_QUIET_END_HOUR``,
  ``SEND_TIMEZONE``), and inside the campaign's send window.
* ``ai_not_paused``: the conversation with this contact is not paused, unless the owner wrote the
  message (``origin = human``, 12F: taking over pauses the AI, not the owner).
* ``sender_health``: an active channel exists for the channel kind, and every registered health
  check (deliverability, 9H) passes.
* ``allowed_recipient`` (email 9A, WhatsApp 10C): outside production the address must match
  ``ALLOWED_RECIPIENTS`` (an address, ``@domain`` for the domain and its subdomains, or a phone
  number in + form).
* ``whatsapp_template`` (10C): inside the contact's service window (24 hours from their last
  message, ``WHATSAPP_SERVICE_WINDOW_HOURS``) the draft goes as written; outside it, the message
  is business-initiated and must be an approved template with every value filled. (Business-
  initiated WhatsApp also needs a recorded opt-in: the consent rule.)
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.campaign import Campaign, CampaignStatus, CampaignTarget, TargetStatus
from app.models.communication import (
    ChannelStatus,
    CommunicationChannel,
    CommunicationLog,
    ConversationSession,
    Direction,
    MessageStatus,
    SessionStatus,
)
from app.models.lead import Lead
from app.models.message_draft import DraftOrigin, DraftStatus, MessageDraft, MessageKind
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.sms_template import SmsTemplate, SmsTemplateStatus
from app.models.whatsapp import WhatsAppTemplate
from app.services import consent, whatsapp_templates, workspace_settings
from app.services.products import product_for

NOT_SENT = (MessageStatus.FAILED.value, MessageStatus.BOUNCED.value)

# (session, workspace, channel, now) -> (ok, why not)
HealthCheck = Callable[
    [AsyncSession, uuid.UUID, CommunicationChannel, datetime], Awaitable[tuple[bool, str | None]]
]
_HEALTH_CHECKS: list[HealthCheck] = []


def register_health_check(check: HealthCheck) -> None:
    """Deliverability (9H) adds checks here; a failing check stops sends on that channel."""
    if check not in _HEALTH_CHECKS:
        _HEALTH_CHECKS.append(check)


def unregister_health_check(check: HealthCheck) -> None:
    if check in _HEALTH_CHECKS:
        _HEALTH_CHECKS.remove(check)


@dataclass
class RuleResult:
    rule: str
    ok: bool
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "ok": self.ok, "message": self.message}


@dataclass
class SendEvaluation:
    rules: list[RuleResult] = field(default_factory=list)
    channel: CommunicationChannel | None = None
    contact: OrganizationContact | None = None
    address: str | None = None
    consent: consent.ContactDecision | None = None
    # WhatsApp (10C): whether the service window is open, and the template to send otherwise.
    window_open: bool = False
    template: WhatsAppTemplate | None = None
    # SMS (17A): the registered DLT template the text matches.
    sms_template: SmsTemplate | None = None

    @property
    def allowed(self) -> bool:
        return all(r.ok for r in self.rules)

    @property
    def reason(self) -> str:
        failed = [r.message for r in self.rules if not r.ok]
        return "; ".join(failed) if failed else "All send rules passed."

    def add(self, rule: str, ok: bool, message: str) -> None:
        self.rules.append(RuleResult(rule, ok, message))


def recipient_allowed(address: str, settings: Settings) -> bool:
    """Always true in production; elsewhere the address must be on the allow-list."""
    if settings.app_env == "production":
        return True
    if address.strip().startswith("+"):
        number = re.sub(r"\D", "", address)
        return any(
            e.startswith("+") and re.sub(r"\D", "", e) == number
            for e in settings.allowed_recipient_list
        )
    address = address.strip().lower()
    domain = address.rsplit("@", 1)[-1]
    for entry in settings.allowed_recipient_list:
        if entry.startswith("@"):
            allowed = entry[1:]
            if domain == allowed or domain.endswith("." + allowed):
                return True
        elif address == entry:
            return True
    return False


def local(now: datetime, settings: Settings) -> datetime:
    return now.astimezone(ZoneInfo(settings.send_timezone))


def start_of_local_day(now: datetime, settings: Settings) -> datetime:
    here = local(now, settings)
    return here.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def in_quiet_hours(hour: int, start: int, end: int) -> bool:
    if start == end:
        return False
    return start <= hour or hour < end if start > end else start <= hour < end


async def _sent_count(session: AsyncSession, *where: Any) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(CommunicationLog)
            .where(
                CommunicationLog.direction == Direction.OUTBOUND.value,
                CommunicationLog.status.not_in(NOT_SENT),
                *where,
            )
        )
        or 0
    )


async def evaluate_send(
    session: AsyncSession,
    draft: MessageDraft,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> SendEvaluation:
    now = now or datetime.now(UTC)
    # The workspace's policy edits from Settings (14B) override the environment's values.
    settings = await workspace_settings.effective(session, draft.workspace_id, settings)
    result = SendEvaluation()
    org = await session.get(Organization, draft.organization_id)
    assert org is not None
    contact = await session.get(OrganizationContact, draft.contact_id) if draft.contact_id else None
    result.contact = contact
    campaign = await session.get(Campaign, draft.campaign_id) if draft.campaign_id else None
    target = await session.get(CampaignTarget, draft.target_id) if draft.target_id else None

    # approved
    allowed_status = {DraftStatus.APPROVED.value}
    product = (campaign and campaign.product_key) or await product_for(session, org)
    if not settings.require_approval and not product:  # replies have no campaign of their own
        allowed_status.add(DraftStatus.PENDING_APPROVAL.value)
    if not draft.is_current:
        result.add("approved", False, "A newer version of this draft exists.")
    elif draft.status not in allowed_status:
        result.add("approved", False, f"The draft is {draft.status}, not approved.")
    else:
        result.add("approved", True, "The draft is approved.")

    # consent
    decision = await consent.can_contact(session, org, contact, draft.channel)
    result.consent = decision
    result.address = decision.address
    result.add(
        "consent",
        decision.allowed,
        "The contact may be contacted." if decision.allowed else (decision.reason or "Blocked."),
    )

    # 18H: no sales message to an active client (their messages get client-success drafts)
    if draft.kind in (MessageKind.FIRST_TOUCH.value, MessageKind.FOLLOW_UP.value):
        from app.services.clients import active_client

        is_client = await active_client(session, draft.workspace_id, draft.organization_id)
        result.add(
            "not_a_client",
            is_client is None,
            "Not a client." if is_client is None else "An active client: no sales messages.",
        )

    # first touch window / follow-ups
    if draft.kind == MessageKind.FIRST_TOUCH.value:
        since = now - timedelta(days=settings.send_first_touch_window_days)
        recent = await _sent_count(
            session,
            CommunicationLog.workspace_id == org.workspace_id,
            CommunicationLog.organization_id == org.id,
            CommunicationLog.occurred_at >= since,
        )
        result.add(
            "first_touch_window",
            recent == 0,
            "No recent message to this organization."
            if recent == 0
            else f"The organization was messaged in the last "
            f"{settings.send_first_touch_window_days} days.",
        )
    elif draft.kind == MessageKind.FOLLOW_UP.value:
        follow_ups = (
            await session.scalar(
                select(func.count())
                .select_from(MessageDraft)
                .where(
                    MessageDraft.organization_id == org.id,
                    MessageDraft.kind == MessageKind.FOLLOW_UP.value,
                    MessageDraft.status.in_([DraftStatus.QUEUED.value, DraftStatus.SENT.value]),
                    MessageDraft.id != draft.id,
                )
            )
            or 0
        )
        ok = follow_ups < settings.send_max_follow_ups
        result.add(
            "max_follow_ups",
            ok,
            f"{follow_ups} follow-ups sent."
            if ok
            else f"Already {follow_ups} follow-ups (limit {settings.send_max_follow_ups}).",
        )

    # declined
    lead = await session.scalar(
        select(Lead).where(
            Lead.workspace_id == org.workspace_id,
            Lead.organization_id == org.id,
            Lead.archived_at.is_(None),
        )
    )
    declined = (target is not None and target.status == TargetStatus.DECLINED.value) or (
        lead is not None and lead.stage == "rejected"
    )
    result.add(
        "not_declined",
        not declined,
        "They have not declined." if not declined else "They declined; no more messages.",
    )

    # campaign state, caps and window
    day_start = start_of_local_day(now, settings)
    if campaign is not None:
        active = campaign.status == CampaignStatus.ACTIVE.value
        result.add(
            "campaign_active",
            active,
            "The campaign is active." if active else f"The campaign is {campaign.status}.",
        )
        today = await _sent_count(
            session,
            CommunicationLog.campaign_id == campaign.id,
            CommunicationLog.occurred_at >= day_start,
        )
        result.add(
            "campaign_daily_cap",
            today < campaign.daily_cap,
            f"{today} of {campaign.daily_cap} sent today for this campaign.",
        )
    workspace_today = await _sent_count(
        session,
        CommunicationLog.workspace_id == org.workspace_id,
        CommunicationLog.occurred_at >= day_start,
    )
    result.add(
        "daily_cap",
        workspace_today < settings.send_daily_cap,
        f"{workspace_today} of {settings.send_daily_cap} sent today in this workspace.",
    )
    hour = local(now, settings).hour
    quiet = in_quiet_hours(hour, settings.send_quiet_start_hour, settings.send_quiet_end_hour)
    if campaign is not None and not (campaign.window_start_hour <= hour < campaign.window_end_hour):
        quiet = True
    result.add(
        "quiet_hours",
        not quiet,
        f"{hour:02d}:00 local time is a sending hour."
        if not quiet
        else f"{hour:02d}:00 local time is outside sending hours.",
    )

    # conversation paused
    paused = await session.scalar(
        select(ConversationSession).where(
            ConversationSession.workspace_id == org.workspace_id,
            ConversationSession.organization_id == org.id,
            ConversationSession.status == SessionStatus.OPEN.value,
            ConversationSession.ai_paused.is_(True),
            ConversationSession.contact_id == draft.contact_id
            if draft.contact_id
            else ConversationSession.contact_id.is_(None),
        )
    )
    human = draft.origin == DraftOrigin.HUMAN.value
    if paused is None:
        result.add("ai_not_paused", True, "The conversation is not paused.")
    elif human:
        result.add(
            "ai_not_paused", True, "The conversation is paused, but the owner wrote this message."
        )
    else:
        result.add(
            "ai_not_paused",
            False,
            f"The conversation is paused: {paused.ai_paused_reason or 'no reason given'}.",
        )

    # recipient allow-list (outside production)
    if draft.channel in ("email", "whatsapp", "sms") and settings.app_env != "production":
        ok = bool(result.address) and recipient_allowed(result.address or "", settings)
        result.add(
            "allowed_recipient",
            ok,
            "The recipient is on the development allow-list."
            if ok
            else f"Outside production only ALLOWED_RECIPIENTS get {draft.channel}; "
            f"{result.address or 'no address'} is not on it.",
        )

    if draft.channel == "whatsapp":
        await _whatsapp_template_rule(session, draft, org, result, settings, now)
    if draft.channel == "sms":
        await _sms_template_rule(session, draft, result, settings)
    if draft.channel in ("messenger", "instagram"):
        await _social_window_rule(session, draft, result, settings, now)
    if draft.channel in ("form", "linkedin"):
        result.add(
            "human_sends",
            False,
            f"A {'website form' if draft.channel == 'form' else 'LinkedIn'} message is never "
            "sent automatically; it becomes a task for you to send by hand.",
        )

    # sender health
    if draft.channel in ("form", "linkedin"):
        result.add("sender_health", True, "You send it yourself.")
        return result
    channel = await session.scalar(
        select(CommunicationChannel)
        .where(
            CommunicationChannel.workspace_id == org.workspace_id,
            CommunicationChannel.kind == draft.channel,
            CommunicationChannel.status == ChannelStatus.ACTIVE.value,
        )
        .order_by(CommunicationChannel.created_at)
    )
    result.channel = channel
    if channel is None:
        result.add("sender_health", False, f"No active {draft.channel} channel is set up.")
    else:
        problems = []
        for check in list(_HEALTH_CHECKS):
            ok, message = await check(session, org.workspace_id, channel, now)
            if not ok:
                problems.append(message or "A sender health check failed.")
        result.add(
            "sender_health",
            not problems,
            "; ".join(problems) if problems else f"Sending through {channel.name}.",
        )
    return result


async def last_inbound(
    session: AsyncSession, workspace_id: uuid.UUID, org_id: uuid.UUID, contact_id: uuid.UUID | None
) -> datetime | None:
    """When the contact last wrote to us (their open conversation), for the service window."""
    return await session.scalar(
        select(func.max(ConversationSession.last_inbound_at)).where(
            ConversationSession.workspace_id == workspace_id,
            ConversationSession.organization_id == org_id,
            ConversationSession.status == SessionStatus.OPEN.value,
            ConversationSession.contact_id == contact_id
            if contact_id
            else ConversationSession.contact_id.is_(None),
        )
    )


async def _whatsapp_template_rule(
    session: AsyncSession,
    draft: MessageDraft,
    org: Organization,
    result: SendEvaluation,
    settings: Settings,
    now: datetime,
) -> None:
    hours = settings.whatsapp_service_window_hours
    last = await last_inbound(session, org.workspace_id, org.id, draft.contact_id)
    result.window_open = last is not None and now - last < timedelta(hours=hours)
    if result.window_open:
        result.add(
            "whatsapp_template",
            True,
            f"Inside the {hours}-hour service window: the message goes as written.",
        )
        return
    template = (
        await session.get(WhatsAppTemplate, draft.whatsapp_template_id)
        if draft.whatsapp_template_id
        else None
    )
    if template is None or template.workspace_id != org.workspace_id:
        result.add(
            "whatsapp_template",
            False,
            f"No message from them in the last {hours} hours: a business-initiated WhatsApp "
            "must be an approved template. Choose one for this draft.",
        )
        return
    result.template = template
    found = whatsapp_templates.problems(template, list(draft.template_params or []))
    result.add(
        "whatsapp_template",
        not found,
        "; ".join(found) if found else f"Sent as the approved template {template.name}.",
    )


async def _sms_template_rule(
    session: AsyncSession, draft: MessageDraft, result: SendEvaluation, settings: Settings
) -> None:
    """17A: Indian commercial SMS must match a content template registered on DLT."""
    templates = (
        await session.scalars(
            select(SmsTemplate).where(
                SmsTemplate.workspace_id == draft.workspace_id,
                SmsTemplate.status == SmsTemplateStatus.REGISTERED.value,
                SmsTemplate.dlt_template_id.is_not(None),
            )
        )
    ).all()
    match = next((t for t in templates if t.matches(draft.body)), None)
    result.sms_template = match
    if match is None:
        result.add(
            "sms_template",
            False,
            "The text matches no registered DLT template; register one (with {#var#} for the "
            "parts that change) and record its DLT id.",
        )
    elif not settings.sms_dlt_entity_id:
        result.add(
            "sms_template", False, "SMS_DLT_ENTITY_ID (the DLT principal entity) is not set."
        )
    else:
        result.add("sms_template", True, f"Matches registered template {match.name}.")


async def _social_window_rule(
    session: AsyncSession,
    draft: MessageDraft,
    result: SendEvaluation,
    settings: Settings,
    now: datetime,
) -> None:
    """17D: Messenger and Instagram answer only someone who wrote in the last
    META_REPLY_WINDOW_HOURS; a first message to a business page is never cold-sent."""
    last = (
        await session.scalar(
            select(func.max(CommunicationLog.occurred_at)).where(
                CommunicationLog.workspace_id == draft.workspace_id,
                CommunicationLog.contact_id == draft.contact_id,
                CommunicationLog.channel == draft.channel,
                CommunicationLog.direction == Direction.INBOUND.value,
            )
        )
        if draft.contact_id
        else None
    )
    hours = settings.meta_reply_window_hours
    if last is None:
        result.add(
            "social_window",
            False,
            f"They have not written on {draft.channel}; the first message is sent by a person.",
        )
    elif last < now - timedelta(hours=hours):
        result.add(
            "social_window",
            False,
            f"Their last {draft.channel} message was more than {hours} hours ago; replies are "
            "only allowed inside that window.",
        )
    else:
        result.window_open = True
        result.add("social_window", True, f"They wrote within the last {hours} hours.")
