"""Dispatch (8G, 9A): the only path from an approved draft to a provider.

``dispatch_message`` evaluates the send policy, records the decision, and only when every rule
passes records the outbound message (8B) and hands it on. No other module reaches a sender or an
email provider (``tests/test_dispatch_only_path.py`` searches the code).

Email (9A): the message is rendered (``services/email_render.py``: text and HTML, footer,
unsubscribe, Message-ID, threading), stored on the log, and a ``send_email`` job is queued. The
job calls ``deliver_email`` here, which:

* skips a message already sent or cancelled (a retried job never sends twice);
* refuses a message left ``sending`` by an interrupted attempt (it may have gone; sending again
  could duplicate it) and marks it failed for the owner to check;
* validates an address never checked (9C), then checks consent and the recipient allow-list again
  just before sending (an unsubscribe may have
  arrived meanwhile) and cancels the message when either says no;
* marks the log ``sending`` and commits before calling the provider; a temporary failure puts it
  back to ``queued`` and the job retries; a permanent one (or the last attempt) marks it failed.

WhatsApp (10C) works the same way through a ``send_whatsapp`` job and ``deliver_whatsapp``:
inside the contact's service window the draft goes as text, outside it as its approved template
(the send policy's ``whatsapp_template`` rule decided which). When the only reasons a WhatsApp
message may not go automatically are the missing opt-in and sending mechanics (template, window,
quiet hours, caps, no channel, the dev allow-list), dispatch creates a human-assisted task instead
(``assisted_tasks``): the owner sends it from their own phone with a click-to-chat link and marks
it done (``complete_task``), which records it as sent. Suppressions, opt-outs, Do not contact,
declines, approval and the first-touch window still deny.

SMS (17A, with its DLT template) and Messenger / Instagram replies (17D) are sent directly
by ``_send_direct``; voice calls go through ``place_call`` (16B). Website forms and LinkedIn
(17B, 17C) always become human-assisted tasks.

Owner notifications (12E) also leave through here (``send_owner_email``), but they are mail to
the workspace owner, not outreach: no send policy, suppression or allow-list applies.

Outcomes of ``dispatch_message``:

* denied: the draft stays as it was; the decision says why.
* queued: email or WhatsApp waiting for its job, or a provider not set up yet.
* task: a human-assisted task was created (WhatsApp without opt-in); the draft is ``queued``.
* sent: the message is ``sent`` with the provider's id, the draft and target are ``sent``, and a
  lead before Contacted moves to Contacted (7B); a missing lead is created first.
* failed: the provider refused; the draft returns to ``approved`` so it can be tried again.
"""

from __future__ import annotations

import logging
import urllib.parse
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.integrations.channels.base import OutboundMessage, SenderError, get_sender
from app.integrations.email.base import EmailMessage, EmailSendError, get_email_provider
from app.integrations.whatsapp.base import WhatsAppError, WhatsAppMessage, get_whatsapp_sender
from app.models.assisted_task import AssistedTask, TaskStatus
from app.models.campaign import CampaignTarget, TargetStatus
from app.models.communication import CommunicationChannel, CommunicationLog, MessageStatus
from app.models.message_draft import DraftStatus, MessageDraft, SendDecision
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.user import User
from app.services import (
    communications,
    consent,
    email_render,
    email_validation,
    leads,
    whatsapp_templates,
)
from app.services.jobs import EnqueueFn, enqueue_job
from app.services.lead_stages import LeadStage
from app.services.merge import MoveRowsMergeHandler, register_merge_handler
from app.services.send_policy import SendEvaluation, evaluate_send, recipient_allowed
from app.services.tenancy import get_scoped

logger = logging.getLogger(__name__)

SEND_EMAIL_JOB = "send_email"
SEND_WHATSAPP_JOB = "send_whatsapp"
# Rules about automated sending only: a person sending by hand is not bound by them (10C).
MANUAL_OK = {
    "whatsapp_template",
    "quiet_hours",
    "daily_cap",
    "campaign_daily_cap",
    "sender_health",
    "allowed_recipient",
}

BEFORE_CONTACT = {
    LeadStage.DISCOVERED.value,
    LeadStage.RESEARCHED.value,
    LeadStage.SOLUTION_PREPARED.value,
}
DONE = {
    MessageStatus.SENT.value,
    MessageStatus.DELIVERED.value,
    MessageStatus.READ.value,
    MessageStatus.BOUNCED.value,
    MessageStatus.COMPLAINED.value,
}


def clock() -> datetime:
    """Now; tests replace it to land inside or outside sending hours."""
    return datetime.now(UTC)


@dataclass
class DispatchResult:
    decision: SendDecision
    evaluation: SendEvaluation
    log: CommunicationLog | None = None
    job_id: uuid.UUID | None = None
    task: AssistedTask | None = None

    @property
    def outcome(self) -> str:
        if self.task is not None:
            return "task"
        if not self.decision.allowed:
            return "denied"
        return self.log.status if self.log is not None else "denied"


async def _mark_contacted(session: AsyncSession, draft: MessageDraft) -> None:
    org = await session.get(Organization, draft.organization_id)
    lead = await leads.ensure_lead(session, org) if org is not None else None
    if lead is None or lead.stage not in BEFORE_CONTACT:
        return
    await leads.move_stage(
        session,
        lead,
        LeadStage.CONTACTED.value,
        actor=leads.SYSTEM,
        data={"why": "First message sent", "draft_id": str(draft.id)},
    )


async def _mark_sent(
    session: AsyncSession,
    log: CommunicationLog,
    draft: MessageDraft | None,
    *,
    provider: str,
    provider_message_id: str | None,
    now: datetime,
) -> None:
    log.status = MessageStatus.SENT.value
    log.error = None
    log.provider = provider
    log.provider_message_id = provider_message_id
    log.sent_at = now
    if draft is None:
        await session.flush()
        return
    draft.status = DraftStatus.SENT.value
    draft.sent_at = now
    target = await session.get(CampaignTarget, draft.target_id) if draft.target_id else None
    if target is not None:
        target.status = TargetStatus.SENT.value
        target.sent_at = now
    await session.flush()
    await _mark_contacted(session, draft)


def _mark_failed(log: CommunicationLog, draft: MessageDraft | None, error: str) -> None:
    log.status = MessageStatus.FAILED.value
    log.error = error
    if draft is not None and draft.status in (DraftStatus.QUEUED.value, DraftStatus.SENT.value):
        draft.status = DraftStatus.APPROVED.value
        draft.queued_at = None


async def dispatch_message(
    session: AsyncSession,
    draft: MessageDraft,
    settings: Settings,
    *,
    actor: User | None = None,
    now: datetime | None = None,
    enqueue: EnqueueFn | None = None,
) -> DispatchResult:
    """Send one draft if the policy allows it. Flushes; the caller commits (queueing an email
    job commits too)."""
    now = now or clock()
    evaluation = await evaluate_send(session, draft, settings, now=now)
    decision = SendDecision(
        workspace_id=draft.workspace_id,
        organization_id=draft.organization_id,
        contact_id=draft.contact_id,
        draft_id=draft.id,
        campaign_id=draft.campaign_id,
        channel=draft.channel,
        allowed=evaluation.allowed,
        rules=[r.as_dict() for r in evaluation.rules],
        reason=evaluation.reason,
        actor_id=actor.id if actor else None,
    )
    session.add(decision)
    await session.flush()
    logger.info(
        "send decision",
        extra={
            "draft_id": str(draft.id),
            "allowed": evaluation.allowed,
            "failed_rules": [r.rule for r in evaluation.rules if not r.ok],
        },
    )
    if not evaluation.allowed:
        task = await _assisted_task(session, draft, evaluation, decision, now)
        return DispatchResult(decision, evaluation, task=task)

    org = await session.get(Organization, draft.organization_id)
    assert org is not None and evaluation.channel is not None
    channel = evaluation.channel
    log = await communications.record_message(
        session,
        org,
        channel=draft.channel,
        direction="outbound",
        body=draft.body,
        subject=draft.subject,
        contact=evaluation.contact,
        address=evaluation.address,
        sender_address=channel.sender_address,
        provider=channel.provider,
        channel_id=channel.id,
        draft_id=draft.id,
        campaign_id=draft.campaign_id,
        occurred_at=now,
        data={"kind": draft.kind, "decision_id": str(decision.id)},
    )
    draft.status = DraftStatus.QUEUED.value
    draft.queued_at = now
    draft.communication_log_id = log.id
    if draft.channel == "email":
        result = DispatchResult(decision, evaluation, log)
        return await _queue_email(session, draft, log, channel, result, settings, enqueue)
    if draft.channel == "whatsapp":
        result = DispatchResult(decision, evaluation, log)
        return await _queue_whatsapp(session, draft, log, channel, result, settings, enqueue)
    if draft.channel in ("sms", "messenger", "instagram"):
        await _send_direct(session, draft, log, channel, evaluation, settings, now)
        return DispatchResult(decision, evaluation, log)

    sender = get_sender(channel.provider)
    if sender is None:
        log.data = {**log.data, "waiting_for_provider": channel.provider}
        await session.flush()
        return DispatchResult(decision, evaluation, log)
    try:
        sent = await sender.send(
            OutboundMessage(
                channel=draft.channel,
                to=evaluation.address or "",
                body=draft.body,
                subject=draft.subject,
                sender_address=channel.sender_address,
                sender_name=channel.sender_name,
                metadata={"draft_id": str(draft.id), "log_id": str(log.id)},
            )
        )
    except SenderError as exc:
        _mark_failed(log, draft, str(exc))
        await session.flush()
        return DispatchResult(decision, evaluation, log)
    await _mark_sent(
        session,
        log,
        draft,
        provider=sent.provider,
        provider_message_id=sent.provider_message_id,
        now=now,
    )
    return DispatchResult(decision, evaluation, log)


async def _send_direct(
    session: AsyncSession,
    draft: MessageDraft,
    log: CommunicationLog,
    channel: CommunicationChannel,
    evaluation: SendEvaluation,
    settings: Settings,
    now: datetime,
) -> None:
    """SMS (17A) with its DLT template id, and Messenger / Instagram replies (17D): one quick
    provider call. A failure marks the message failed and the draft approved again."""
    from app.integrations.sms.base import SmsError, SmsMessage, get_sms_sender
    from app.integrations.social.base import SocialError, SocialMessage, get_social_sender

    sent: Any
    try:
        if draft.channel == "sms":
            sms = get_sms_sender(channel.provider, settings)
            template = evaluation.sms_template
            if sms is None or template is None or not template.dlt_template_id:
                log.data = {**log.data, "waiting_for_provider": channel.provider}
                await session.flush()
                return
            parts = max(1, -(-len(draft.body) // 160))
            log.data = {
                **log.data,
                "dlt_template_id": template.dlt_template_id,
                "sms_parts": parts,
                "cost_inr": round(parts * settings.sms_cost_inr, 4),
            }
            sent = await sms.send(
                SmsMessage(
                    to=evaluation.address or "",
                    body=draft.body,
                    header=channel.sender_address or "",
                    dlt_template_id=template.dlt_template_id,
                    dlt_entity_id=settings.sms_dlt_entity_id,
                )
            )
        else:
            social = get_social_sender(channel.provider, settings)
            if social is None:
                log.data = {**log.data, "waiting_for_provider": channel.provider}
                await session.flush()
                return
            sent = await social.send(
                SocialMessage(
                    platform=draft.channel,
                    account_id=str((channel.settings or {}).get("account_id", "")),
                    recipient_id=evaluation.address or "",
                    text=draft.body,
                )
            )
    except (SmsError, SocialError) as exc:
        _mark_failed(log, draft, str(exc))
        await session.flush()
        return
    await _mark_sent(
        session,
        log,
        draft,
        provider=sent.provider,
        provider_message_id=sent.provider_message_id,
        now=now,
    )


async def _queue_email(
    session: AsyncSession,
    draft: MessageDraft,
    log: CommunicationLog,
    channel: CommunicationChannel,
    result: DispatchResult,
    settings: Settings,
    enqueue: EnqueueFn | None,
) -> DispatchResult:
    rendered = await email_render.render(session, draft, log, channel, settings)
    log.data = {
        **log.data,
        "message_id": rendered.message_id,
        "references": rendered.message.headers.get("References"),
        "unsubscribe_url": rendered.unsubscribe_url,
        "email": asdict(rendered.message),
    }
    if get_email_provider(channel.provider, settings) is None:
        log.data = {**log.data, "waiting_for_provider": channel.provider}
        await session.flush()
        return result
    try:
        job = await enqueue_job(
            session,
            draft.workspace_id,
            SEND_EMAIL_JOB,
            {"log_id": str(log.id)},
            enqueue=enqueue,
        )
    except AppError as exc:
        _mark_failed(log, draft, exc.message)
        await session.flush()
        return result
    log.data = {**log.data, "job_id": str(job.id)}
    await session.flush()
    result.job_id = job.id
    return result


async def _claim(
    session: AsyncSession, log: CommunicationLog, draft: MessageDraft | None
) -> dict[str, Any] | None:
    """None when the queued log may be sent now; else why not (and an interrupted send fails)."""
    if log.status in DONE:
        return {"skipped": "already sent"}
    if log.status == MessageStatus.CANCELLED.value:
        return {"skipped": "cancelled"}
    if log.status == MessageStatus.SENDING.value:
        _mark_failed(
            log,
            draft,
            "An earlier attempt stopped after handing the message to the provider. It was not "
            "sent again to avoid a duplicate; check the provider's log before retrying.",
        )
        await session.commit()
        return {"failed": "interrupted"}
    if log.status != MessageStatus.QUEUED.value:
        return {"skipped": log.status}
    return None


async def _recheck(
    session: AsyncSession,
    log: CommunicationLog,
    draft: MessageDraft | None,
    settings: Settings,
) -> dict[str, Any] | None:
    """Consent and the allow-list again, just before sending (an unsubscribe or STOP may have
    arrived since the decision). Cancels and commits when either says no."""
    org = await session.get(Organization, log.organization_id)
    contact = await session.get(OrganizationContact, log.contact_id) if log.contact_id else None
    assert org is not None
    if log.channel == "email" and contact is not None and contact.email:
        if contact.email_checked_at is None:
            await email_validation.validate_contact(contact, settings)  # 9C: never send unchecked
    decision = await consent.can_contact(session, org, contact, log.channel)
    problem = None
    if not decision.allowed:
        problem = decision.reason or "Consent no longer allows this message."
    elif not recipient_allowed(log.address or "", settings):
        problem = f"{log.address} is not in ALLOWED_RECIPIENTS."
    if not problem:
        return None
    log.status = MessageStatus.CANCELLED.value
    log.error = problem
    if draft is not None:
        draft.status = DraftStatus.CANCELLED.value
    await session.commit()
    return {"cancelled": problem}


async def deliver_email(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    log_id: uuid.UUID,
    settings: Settings,
    *,
    last_attempt: bool = True,
) -> dict[str, Any]:
    """Send one queued email (the ``send_email`` job). Commits; raises EmailSendError to retry."""
    log = await get_scoped(session, CommunicationLog, log_id, workspace_id)
    if log is None:
        return {"skipped": "missing"}
    draft = await session.get(MessageDraft, log.draft_id) if log.draft_id else None
    stop = await _claim(session, log, draft) or await _recheck(session, log, draft, settings)
    if stop:
        return stop

    channel = await session.get(CommunicationChannel, log.channel_id) if log.channel_id else None
    provider = get_email_provider(channel.provider, settings) if channel else None
    if provider is None:
        return {"skipped": "no provider"}
    message = EmailMessage(**log.data["email"])

    log.status = MessageStatus.SENDING.value
    await session.commit()
    try:
        sent = await provider.send(message)
    except EmailSendError as exc:
        if exc.permanent or last_attempt:
            _mark_failed(log, draft, str(exc))
            await session.commit()
            return {"failed": str(exc)}
        log.status = MessageStatus.QUEUED.value
        log.error = str(exc)
        await session.commit()
        raise
    await _mark_sent(
        session,
        log,
        draft,
        provider=sent.provider,
        provider_message_id=sent.provider_message_id,
        now=clock(),
    )
    await session.commit()
    return {"sent": sent.provider_message_id}


# --- WhatsApp (10C) ------------------------------------------------------------------------------


async def _queue_whatsapp(
    session: AsyncSession,
    draft: MessageDraft,
    log: CommunicationLog,
    channel: CommunicationChannel,
    result: DispatchResult,
    settings: Settings,
    enqueue: EnqueueFn | None,
) -> DispatchResult:
    evaluation = result.evaluation
    from_id = (channel.settings or {}).get("phone_number_id")
    if evaluation.window_open or evaluation.template is None:
        message = WhatsAppMessage(to=evaluation.address or "", text=draft.body, from_id=from_id)
        mode = "text"
    else:
        params = list(draft.template_params or [])
        message = WhatsAppMessage(
            to=evaluation.address or "",
            template=whatsapp_templates.message_for(evaluation.template, params),
            from_id=from_id,
        )
        mode = "template"
        # What the person receives is the template, not the draft text.
        log.body = whatsapp_templates.render(evaluation.template.body, params)
        log.data = {**log.data, "template_id": str(evaluation.template.id)}
    log.data = {**log.data, "mode": mode, "whatsapp": message.as_dict()}
    if get_whatsapp_sender(channel.provider, settings) is None:
        log.data = {**log.data, "waiting_for_provider": channel.provider}
        await session.flush()
        return result
    try:
        job = await enqueue_job(
            session,
            draft.workspace_id,
            SEND_WHATSAPP_JOB,
            {"log_id": str(log.id)},
            enqueue=enqueue,
        )
    except AppError as exc:
        _mark_failed(log, draft, exc.message)
        await session.flush()
        return result
    log.data = {**log.data, "job_id": str(job.id)}
    await session.flush()
    result.job_id = job.id
    return result


async def deliver_whatsapp(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    log_id: uuid.UUID,
    settings: Settings,
    *,
    last_attempt: bool = True,
) -> dict[str, Any]:
    """Send one queued WhatsApp message (the ``send_whatsapp`` job), at most once. Commits;
    raises WhatsAppError to retry."""
    log = await get_scoped(session, CommunicationLog, log_id, workspace_id)
    if log is None:
        return {"skipped": "missing"}
    draft = await session.get(MessageDraft, log.draft_id) if log.draft_id else None
    stop = await _claim(session, log, draft) or await _recheck(session, log, draft, settings)
    if stop:
        return stop
    channel = await session.get(CommunicationChannel, log.channel_id) if log.channel_id else None
    sender = get_whatsapp_sender(channel.provider, settings) if channel else None
    if sender is None:
        return {"skipped": "no provider"}
    message = WhatsAppMessage.from_dict(log.data["whatsapp"])

    log.status = MessageStatus.SENDING.value
    await session.commit()
    try:
        sent = await sender.send(message)
    except WhatsAppError as exc:
        if exc.permanent or last_attempt:
            _mark_failed(log, draft, str(exc))
            await session.commit()
            return {"failed": str(exc)}
        log.status = MessageStatus.QUEUED.value
        log.error = str(exc)
        await session.commit()
        raise
    await _mark_sent(
        session,
        log,
        draft,
        provider=sent.provider,
        provider_message_id=sent.provider_message_id,
        now=clock(),
    )
    await session.commit()
    return {"sent": sent.provider_message_id}


# --- Human-assisted tasks (10C) -----------------------------------------------------------------


def click_to_chat(phone: str, text: str) -> str:
    """WhatsApp's click-to-chat link: opens a chat with the text filled in, nothing is sent."""
    number = "".join(c for c in phone if c.isdigit())
    return f"https://wa.me/{number}?text={urllib.parse.quote(text)}"


TASK_CHANNELS = ("whatsapp", "form", "linkedin", "messenger", "instagram")


def _manual_task_text(
    channel: str, who: str, org: Organization, address: str
) -> tuple[str, str, str | None]:
    """Title, why, and the link to open, for a message a person sends by hand (17B-17D)."""
    if channel == "form":
        return (
            f"Send an enquiry through {org.name}'s website form",
            "Website forms are never submitted automatically. Open the form, paste the text, "
            "submit it yourself, then mark the task done.",
            address,
        )
    if channel == "linkedin":
        return (
            f"Message {who} on LinkedIn ({org.name})",
            "LinkedIn messages are never sent automatically. Open the profile, paste the text, "
            "send it yourself, then mark the task done. Paste their reply into the conversation "
            "when it comes.",
            address,
        )
    platform = "Instagram" if channel == "instagram" else "Facebook Messenger"
    return (
        f"Write to {who} on {platform} ({org.name})",
        f"They have not written to the page on {platform} recently, so a reply cannot go "
        "automatically. Send it yourself from the page inbox if it is appropriate, then mark "
        "the task done.",
        "https://business.facebook.com/latest/inbox",
    )


def _manual_allowed(evaluation: SendEvaluation, channel: str = "whatsapp") -> bool:
    """Only the opt-in is missing (plus rules about automated sending): a person may send it.
    17B-17D: a website form or LinkedIn message is always sent by a person, and so is a first
    Messenger or Instagram message (nobody wrote yet), when nothing else forbids it."""
    failed = [r for r in evaluation.rules if not r.ok]
    if channel in ("form", "linkedin", "messenger", "instagram"):
        human = {"human_sends", "social_window", "allowed_recipient"}
        return bool(evaluation.address) and all(r.rule in MANUAL_OK | human for r in failed)
    consent_failed = any(r.rule == "consent" for r in failed)
    if not consent_failed or evaluation.consent is None or not evaluation.address:
        return False
    if {b.code for b in evaluation.consent.blocks} != {"opt_in_required"}:
        return False
    return all(r.rule in MANUAL_OK | {"consent"} for r in failed)


async def _assisted_task(
    session: AsyncSession,
    draft: MessageDraft,
    evaluation: SendEvaluation,
    decision: SendDecision,
    now: datetime,
) -> AssistedTask | None:
    if draft.channel not in TASK_CHANNELS or not _manual_allowed(evaluation, draft.channel):
        return None
    org = await session.get(Organization, draft.organization_id)
    contact = evaluation.contact
    assert org is not None and evaluation.address
    who = (contact.name if contact and contact.name else None) or evaluation.address
    if draft.channel != "whatsapp":
        title, reason, link = _manual_task_text(draft.channel, who, org, evaluation.address)
        task = AssistedTask(
            workspace_id=draft.workspace_id,
            organization_id=draft.organization_id,
            contact_id=draft.contact_id,
            draft_id=draft.id,
            campaign_id=draft.campaign_id,
            decision_id=decision.id,
            channel=draft.channel,
            title=title,
            reason=reason,
            address=evaluation.address,
            body=draft.body,
            link=link,
        )
        session.add(task)
        draft.status = DraftStatus.QUEUED.value
        draft.queued_at = now
        await session.flush()
        return task
    task = AssistedTask(
        workspace_id=draft.workspace_id,
        organization_id=draft.organization_id,
        contact_id=draft.contact_id,
        draft_id=draft.id,
        campaign_id=draft.campaign_id,
        decision_id=decision.id,
        channel=draft.channel,
        title=f"Send a WhatsApp message to {who} ({org.name})",
        reason=(
            "No WhatsApp opt-in is recorded, so this message cannot be sent automatically. "
            "Open the link to send it from your own WhatsApp, then mark the task done."
        ),
        address=evaluation.address,
        body=draft.body,
        link=click_to_chat(evaluation.address, draft.body),
    )
    session.add(task)
    draft.status = DraftStatus.QUEUED.value
    draft.queued_at = now
    await session.flush()
    logger.info("assisted task created", extra={"task_id": str(task.id), "draft": str(draft.id)})
    return task


async def complete_task(
    session: AsyncSession, task: AssistedTask, user: User, *, now: datetime | None = None
) -> AssistedTask:
    """The owner sent it by hand: record the message as sent (provider ``manual``). Flushes."""
    if task.status != TaskStatus.OPEN.value:
        raise AppError("task_closed", f"The task is already {task.status}.", 409)
    now = now or clock()
    org = await session.get(Organization, task.organization_id)
    contact = await session.get(OrganizationContact, task.contact_id) if task.contact_id else None
    draft = await session.get(MessageDraft, task.draft_id) if task.draft_id else None
    assert org is not None
    log = await communications.record_message(
        session,
        org,
        channel=task.channel,
        direction="outbound",
        body=task.body,
        contact=contact,
        address=task.address,
        provider="manual",
        draft_id=task.draft_id,
        campaign_id=task.campaign_id,
        occurred_at=now,
        data={"assisted_task_id": str(task.id), "sent_by": str(user.id)},
    )
    await _mark_sent(session, log, draft, provider="manual", provider_message_id=None, now=now)
    task.status = TaskStatus.DONE.value
    task.completed_at = now
    task.completed_by_id = user.id
    task.communication_log_id = log.id
    await session.flush()
    return task


async def dismiss_task(session: AsyncSession, task: AssistedTask, user: User) -> AssistedTask:
    """Not sending it after all: the draft is approved again. Flushes."""
    if task.status != TaskStatus.OPEN.value:
        raise AppError("task_closed", f"The task is already {task.status}.", 409)
    task.status = TaskStatus.DISMISSED.value
    task.completed_at = clock()
    task.completed_by_id = user.id
    draft = await session.get(MessageDraft, task.draft_id) if task.draft_id else None
    if draft is not None and draft.status == DraftStatus.QUEUED.value:
        draft.status = DraftStatus.APPROVED.value
        draft.queued_at = None
    await session.flush()
    return task


register_merge_handler(MoveRowsMergeHandler(AssistedTask))


# --- Owner notifications (12E) -------------------------------------------------------------------


async def send_owner_email(
    *,
    to: str,
    subject: str,
    text: str,
    html: str,
    settings: Settings,
) -> str:
    """Email the workspace owner (escalations, digests, demo reminders). Not outreach: the owner
    is not a prospect, so no send policy, suppression or allow-list applies; it goes through the
    provider named by NOTIFY_EMAIL_PROVIDER. Returns the provider's message id; raises
    EmailSendError on failure and AppError when no such provider exists."""
    provider = get_email_provider(settings.notify_email_provider, settings)
    if provider is None:
        raise AppError(
            "notify_provider_missing",
            f"NOTIFY_EMAIL_PROVIDER '{settings.notify_email_provider}' is not an email provider.",
            500,
        )
    sent = await provider.send(
        EmailMessage(
            to=to,
            from_address=settings.notify_from_address,
            from_name=settings.notify_from_name,
            subject=subject,
            text=text,
            html=html,
            headers={
                "Message-ID": email_render.new_message_id(settings.notify_from_address),
                "Auto-Submitted": "auto-generated",
            },
        )
    )
    return sent.provider_message_id


# --- Voice calls (16B) --------------------------------------------------------------------------


async def place_call(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    call_id: uuid.UUID,
    settings: Settings,
    *,
    last_attempt: bool = True,
) -> dict[str, Any]:
    """Dial one queued call (the ``place_call`` job), at most once. Re-runs the voice policy at
    the moment of dialling (hours, caps and consent may have changed since the request). Commits;
    raises VoiceError to retry."""
    from app.agents.voice.conversation import VoiceAgent
    from app.integrations.voice.base import CallRequest, VoiceError, get_voice_provider
    from app.models.call import Call, CallStatus
    from app.models.campaign import Campaign
    from app.services import voice
    from app.services.voice_policy import evaluate_call

    call = await get_scoped(session, Call, call_id, workspace_id)
    if call is None:
        return {"skipped": "missing"}
    if call.status != CallStatus.QUEUED.value or call.provider_call_id:
        return {"skipped": call.status}
    org = await session.get(Organization, call.organization_id)
    contact = await session.get(OrganizationContact, call.contact_id) if call.contact_id else None
    campaign = await session.get(Campaign, call.campaign_id) if call.campaign_id else None
    assert org is not None
    evaluation = await evaluate_call(
        session,
        org,
        contact,
        settings,
        campaign=campaign,
        purpose=call.purpose,
        exclude_call_id=call.id,
        now=voice.now(),
    )
    call.decision = voice.decision_dict(evaluation)
    if not evaluation.allowed:
        call.status = CallStatus.BLOCKED.value
        await session.commit()
        return {"blocked": evaluation.reason}
    provider = get_voice_provider(settings.voice_provider, settings)
    if provider is None:
        call.status = CallStatus.FAILED.value
        call.error = f"No voice provider named {settings.voice_provider}."
        await session.commit()
        return {"failed": call.error}
    script = await voice.build_script(session, call, settings)
    request = CallRequest(
        to=evaluation.address or "",
        from_number=settings.voice_from_number,
        reference=str(call.id),
        opening=VoiceAgent(script).opening(),
        language="hi-IN" if script.language == "hi" else "en-IN",
        max_seconds=settings.voice_max_call_seconds,
    )
    try:
        placed = await provider.place_call(request)
    except VoiceError as exc:
        if exc.permanent or last_attempt:
            call.status = CallStatus.FAILED.value
            call.error = str(exc)[:2000]
            await session.commit()
            return {"failed": str(exc)}
        call.error = str(exc)[:2000]
        await session.commit()
        raise
    call.provider = placed.provider
    call.provider_call_id = placed.provider_call_id
    call.status = CallStatus.RINGING.value
    await session.commit()
    return {"placed": placed.provider_call_id}
