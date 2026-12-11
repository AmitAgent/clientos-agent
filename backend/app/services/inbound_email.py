"""Inbound email (9G): replies become messages in the right conversation.

``ingest(session, raw, source)`` parses one RFC 5322 message and:

1. Matches it to the message it answers, in this order: ``In-Reply-To`` / ``References`` against
   the Message-IDs we sent; the plus-address tag in a recipient (our Reply-To is
   ``sender+<log id>@domain``, 9A); else the workspace of the channel it was sent to, then a
   contact with the sender's address in that workspace.
2. Keeps only the new text: quoted history (``>`` lines, "On ... wrote:", Outlook's "From: ...
   Sent:" block, "-----Original Message-----", Hindi "... ने लिखा:") is cut.
3. Flags automatic replies: ``Auto-Submitted`` other than ``no``, ``X-Autoreply`` /
   ``X-Autorespond``, ``Precedence: auto_reply|bulk|junk|list``, or an out-of-office subject.
4. Records it as an inbound log (8B) in the organization's open conversation, provider id = its
   Message-ID, so the same email ingested twice is stored once. A human reply marks the campaign
   target ``replied``. The caller publishes ``message.received`` after commit (``publish``).
5. Mail sent to one of our channels that matches nothing goes to ``unmatched_emails``; mail to an
   address we do not own is dropped.

Sources: the SES inbound webhook (``api/webhooks/email.py``) and Mailpit in development
(``jobs/ingest_email.py``, ``make mail-ingest``).
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import html
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import MESSAGE_RECEIVED, dispatcher
from app.models.campaign import CampaignTarget, TargetStatus
from app.models.communication import CommunicationChannel, CommunicationLog, Direction
from app.models.email import UnmatchedEmail
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.services import communications

logger = logging.getLogger(__name__)

AUTO_SUBJECT = re.compile(
    r"^\s*(out of (the )?office|automatic reply|auto(matic)?[- ]?reply|auto:|away from|"
    r"on leave|vacation|अनुपस्थित)",
    re.IGNORECASE,
)
AUTO_PRECEDENCE = {"auto_reply", "bulk", "junk", "list"}
QUOTE_STARTS = [
    re.compile(r"^-{2,}\s*Original Message\s*-{2,}", re.IGNORECASE),
    re.compile(r"^_{8,}\s*$"),
    re.compile(r"^From:\s.+", re.IGNORECASE),  # Outlook: followed by Sent:/Date:
    re.compile(r"^On .{4,200}wrote:\s*$", re.IGNORECASE | re.DOTALL),
    re.compile(r".{4,200}ने लिखा:\s*$", re.DOTALL),
]
TAG = re.compile(r"\+([0-9a-f]{32})@", re.IGNORECASE)


@dataclass
class ParsedEmail:
    message_id: str
    from_address: str
    from_name: str | None
    recipients: list[str]
    subject: str | None
    text: str
    in_reply_to: str | None
    references: list[str]
    sent_at: datetime | None
    auto_reply: bool
    auto_reason: str | None
    headers: dict[str, str] = field(default_factory=dict)


def _html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style).*?</\1>", "", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", markup)
    markup = re.sub(r"(?i)<blockquote", "\n> <blockquote", markup)
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


def _auto(msg: EmailMessage, subject: str | None) -> str | None:
    auto_submitted = str(msg.get("Auto-Submitted", "")).strip().lower()
    if auto_submitted and auto_submitted != "no":
        return f"Auto-Submitted: {auto_submitted}"
    for name in ("X-Autoreply", "X-Autorespond", "X-Autoresponder"):
        if msg.get(name) is not None:
            return name
    precedence = str(msg.get("Precedence", "")).strip().lower()
    if precedence in AUTO_PRECEDENCE:
        return f"Precedence: {precedence}"
    if subject and AUTO_SUBJECT.search(subject):
        return "Out-of-office subject"
    return None


def strip_quoted(text: str) -> str:
    """The reply above the quoted history."""
    lines = text.replace("\r\n", "\n").split("\n")
    kept: list[str] = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        two = f"{stripped} {lines[i + 1].strip()}" if i + 1 < len(lines) else stripped
        if stripped.startswith(">"):
            break
        if any(p.match(stripped) for p in QUOTE_STARTS) or (
            stripped.lower().startswith("on ") and QUOTE_STARTS[3].match(two)
        ):
            if stripped.lower().startswith("from:"):
                following = " ".join(x.strip().lower() for x in lines[i + 1 : i + 4])
                if "sent:" not in following and "date:" not in following:
                    kept.append(line)
                    continue
            break
        kept.append(line)
    return "\n".join(kept).strip()


def _ids(value: Any) -> list[str]:
    return re.findall(r"<[^<>\s]+>", str(value or ""))


def parse(raw: bytes) -> ParsedEmail:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    assert isinstance(msg, EmailMessage)
    subject = str(msg["Subject"]) if msg["Subject"] is not None else None
    (from_name, from_address), *_ = getaddresses([str(msg.get("From", ""))]) or [("", "")]
    recipients = [
        a.lower()
        for _, a in getaddresses(
            [str(v) for h in ("To", "Cc", "Delivered-To") for v in msg.get_all(h, [])]
        )
        if a
    ]
    body = msg.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        content = body.get_content()
        text = _html_to_text(content) if body.get_content_type() == "text/html" else content
    found = _ids(msg.get("Message-ID"))
    message_id = found[0] if found else None
    if message_id is None:  # rare; stable so a second ingest of the same bytes is a duplicate
        message_id = f"<{hashlib.sha256(raw).hexdigest()[:32]}@no-message-id>"
    replies_to = _ids(msg.get("In-Reply-To"))
    in_reply_to = replies_to[0] if replies_to else None
    sent_at = None
    if msg.get("Date"):
        try:
            sent_at = parsedate_to_datetime(str(msg["Date"]))
            if sent_at.tzinfo is None:
                sent_at = sent_at.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            sent_at = None
    reason = _auto(msg, subject)
    return ParsedEmail(
        message_id=message_id,
        from_address=from_address.lower(),
        from_name=from_name or None,
        recipients=recipients,
        subject=subject,
        text=text,
        in_reply_to=in_reply_to,
        references=_ids(msg.get("References")),
        sent_at=sent_at,
        auto_reply=reason is not None,
        auto_reason=reason,
        headers={
            k: str(msg[k])
            for k in ("Message-ID", "In-Reply-To", "References", "Auto-Submitted", "Precedence")
            if msg[k] is not None
        },
    )


def base_address(address: str) -> str:
    """``asha+tag@Acme.example`` -> ``asha@acme.example``."""
    local, _, domain = address.partition("@")
    return f"{local.split('+', 1)[0]}@{domain}".lower()


@dataclass
class IngestResult:
    result: str  # recorded, duplicate, unmatched, not_ours
    log: CommunicationLog | None = None
    event: dict[str, Any] | None = None


async def _by_thread(session: AsyncSession, parsed: ParsedEmail) -> CommunicationLog | None:
    ids = [i for i in [parsed.in_reply_to, *reversed(parsed.references)] if i]
    if not ids:
        return None
    rows = list(
        await session.scalars(
            select(CommunicationLog).where(
                CommunicationLog.channel == "email",
                CommunicationLog.data["message_id"].astext.in_(ids),
            )
        )
    )
    by_id = {str(r.data.get("message_id")): r for r in rows}
    return next((by_id[i] for i in ids if i in by_id), None)


async def _by_tag(session: AsyncSession, parsed: ParsedEmail) -> CommunicationLog | None:
    for address in parsed.recipients:
        found = TAG.search(address)
        if not found:
            continue
        log = await session.get(CommunicationLog, uuid.UUID(found.group(1)))
        if (
            log is not None
            and log.sender_address
            and base_address(log.sender_address) == base_address(address)
        ):
            return log
    return None


async def _channel_for(session: AsyncSession, parsed: ParsedEmail) -> CommunicationChannel | None:
    bases = {base_address(a) for a in parsed.recipients}
    if not bases:
        return None
    return await session.scalar(
        select(CommunicationChannel)
        .where(
            CommunicationChannel.kind == "email",
            func.lower(CommunicationChannel.sender_address).in_(bases),
        )
        .order_by(CommunicationChannel.created_at)
    )


async def ingest(
    session: AsyncSession, raw: bytes, source: str, *, now: datetime | None = None
) -> IngestResult:
    """Store one inbound email. Flushes, no commit; publish ``result.event`` after commit."""
    parsed = parse(raw)
    received = parsed.sent_at or now or datetime.now(UTC)
    parent = await _by_thread(session, parsed) or await _by_tag(session, parsed)
    org: Organization | None = None
    contact: OrganizationContact | None = None
    workspace_id: uuid.UUID | None = None
    if parent is not None:
        workspace_id = parent.workspace_id
        org = await session.get(Organization, parent.organization_id)
        contact = (
            await session.get(OrganizationContact, parent.contact_id) if parent.contact_id else None
        )
    else:
        channel = await _channel_for(session, parsed)
        if channel is None:
            logger.info("inbound email for an address we do not own")
            return IngestResult("not_ours")
        workspace_id = channel.workspace_id
        contact = await session.scalar(
            select(OrganizationContact)
            .join(Organization, Organization.id == OrganizationContact.organization_id)
            .where(
                OrganizationContact.workspace_id == workspace_id,
                func.lower(OrganizationContact.email) == parsed.from_address,
                Organization.merged_into_id.is_(None),
            )
            .order_by(OrganizationContact.created_at)
        )
        org = await session.get(Organization, contact.organization_id) if contact else None

    if org is None:
        return await _unmatched(session, workspace_id, parsed, source, received)

    if contact is not None and contact.email and contact.email.lower() != parsed.from_address:
        # Someone else at the organization answered (a forward): keep the thread, not the person.
        other = await session.scalar(
            select(OrganizationContact).where(
                OrganizationContact.organization_id == org.id,
                func.lower(OrganizationContact.email) == parsed.from_address,
            )
        )
        contact = other or contact
    body = strip_quoted(parsed.text) or parsed.text.strip()
    try:
        log = await communications.record_message(
            session,
            org,
            channel="email",
            direction=Direction.INBOUND.value,
            body=body,
            contact=contact,
            subject=(parsed.subject or "")[:500] or None,
            address=parsed.from_address,
            sender_address=parsed.recipients[0] if parsed.recipients else None,
            provider=source,
            provider_message_id=parsed.message_id[:255],
            channel_id=parent.channel_id if parent else None,
            campaign_id=parent.campaign_id if parent else None,
            occurred_at=received,
            data={
                "message_id": parsed.message_id,
                "in_reply_to": parsed.in_reply_to,
                "references": " ".join(parsed.references) or None,
                "reply_to_log_id": str(parent.id) if parent else None,
                "matched_by": "thread" if parent else "sender",
                "auto_reply": parsed.auto_reply,
                "auto_reason": parsed.auto_reason,
                "from_name": parsed.from_name,
                "quoted_removed": body != parsed.text.strip(),
            },
        )
    except communications.DuplicateMessage:
        return IngestResult("duplicate")

    if parent is not None and parent.draft_id and not parsed.auto_reply:
        target = await session.scalar(
            select(CampaignTarget).where(
                CampaignTarget.workspace_id == workspace_id,
                CampaignTarget.organization_id == org.id,
                CampaignTarget.campaign_id == parent.campaign_id,
            )
        )
        if target is not None and target.status == TargetStatus.SENT.value:
            target.status = TargetStatus.REPLIED.value
    await session.flush()
    event = {
        "workspace_id": str(workspace_id),
        "organization_id": str(org.id),
        "contact_id": str(contact.id) if contact else None,
        "communication_log_id": str(log.id),
        "session_id": str(log.session_id) if log.session_id else None,
        "channel": "email",
        "auto_reply": parsed.auto_reply,
        "reply_to_log_id": str(parent.id) if parent else None,
    }
    return IngestResult("recorded", log, event)


async def _unmatched(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    parsed: ParsedEmail,
    source: str,
    received: datetime,
) -> IngestResult:
    row = UnmatchedEmail(
        workspace_id=workspace_id,
        message_id=parsed.message_id[:500],
        from_address=parsed.from_address[:320] or "unknown",
        to_address=(parsed.recipients[0] if parsed.recipients else None),
        subject=(parsed.subject or "")[:500] or None,
        body=strip_quoted(parsed.text) or parsed.text.strip(),
        source=source,
        auto_reply=parsed.auto_reply,
        received_at=received,
        headers=parsed.headers,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError:
        return IngestResult("duplicate")
    return IngestResult("unmatched")


async def publish(result: IngestResult) -> None:
    """``message.received`` for a recorded message; call after the commit."""
    if result.event is not None:
        await dispatcher.publish(MESSAGE_RECEIVED, result.event)
