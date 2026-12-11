"""Email rendering (9A, 9D): an approved draft becomes a plain-text and HTML message with headers.

* Footer: the sender's name and company, the postal address (``EMAIL_FOOTER_ADDRESS``) and an
  unsubscribe link, in both parts.
* ``Message-ID`` ``<uuid@sender-domain>``; ``Reply-To`` the sender plus-addressed with the
  message's id (``asha+<log id hex>@acme.example``), so a reply can be matched (9G).
* Threading: when the conversation already has messages, ``In-Reply-To`` the latest one and
  ``References`` its chain.
* ``List-Unsubscribe`` (the link and a mailto) and ``List-Unsubscribe-Post: List-Unsubscribe=
  One-Click`` (RFC 8058).
"""

from __future__ import annotations

import html
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.integrations.email.base import EmailMessage
from app.models.communication import CommunicationChannel, CommunicationLog
from app.models.message_draft import MessageDraft
from app.services import unsubscribe

UNSUBSCRIBE_TEXT = {
    "en": "Unsubscribe",
    "hi": "सदस्यता छोड़ें (Unsubscribe)",
}


@dataclass(frozen=True)
class Rendered:
    message: EmailMessage
    message_id: str
    unsubscribe_url: str


def domain_of(address: str) -> str:
    return address.rsplit("@", 1)[-1].lower()


def plus_address(address: str, tag: str) -> str:
    local, _, domain = address.partition("@")
    return f"{local.split('+', 1)[0]}+{tag}@{domain}"


def new_message_id(sender_address: str) -> str:
    return f"<{uuid.uuid4().hex}@{domain_of(sender_address)}>"


async def thread_headers(session: AsyncSession, log: CommunicationLog) -> dict[str, str]:
    """In-Reply-To and References from the latest earlier message in the same conversation."""
    if log.session_id is None:
        return {}
    previous = await session.scalar(
        select(CommunicationLog)
        .where(
            CommunicationLog.session_id == log.session_id,
            CommunicationLog.id != log.id,
            CommunicationLog.channel == "email",
            CommunicationLog.data["message_id"].astext.is_not(None),
        )
        .order_by(CommunicationLog.occurred_at.desc())
    )
    if previous is None:
        return {}
    parent = str(previous.data["message_id"])
    chain = str(previous.data.get("references") or "").split()
    chain = [*chain, parent][-10:]
    return {"In-Reply-To": parent, "References": " ".join(chain)}


def _footer_lines(
    channel: CommunicationChannel, company: str | None, settings: Settings
) -> list[str]:
    sender = ", ".join(x for x in (channel.sender_name, company) if x)
    return [x for x in (sender, settings.email_footer_address) if x]


def _html(body: str, footer: list[str], url: str, label: str) -> str:
    paragraphs = "".join(
        f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in body.split("\n\n") if p.strip()
    )
    foot = "<br>".join(html.escape(x) for x in footer)
    return (
        '<!DOCTYPE html><html><body style="font-family:Arial,sans-serif;font-size:14px;'
        'line-height:1.5;color:#222">'
        f"{paragraphs}"
        '<hr style="border:none;border-top:1px solid #ddd;margin:24px 0 8px">'
        f'<p style="font-size:12px;color:#666">{foot}{"<br>" if foot else ""}'
        f'<a href="{html.escape(url)}" style="color:#666">{html.escape(label)}</a></p>'
        "</body></html>"
    )


async def render(
    session: AsyncSession,
    draft: MessageDraft,
    log: CommunicationLog,
    channel: CommunicationChannel,
    settings: Settings,
) -> Rendered:
    """Build the email for one recorded outbound message."""
    assert channel.sender_address and log.address
    token = unsubscribe.make_token(
        unsubscribe.UnsubscribeToken(
            workspace_id=log.workspace_id,
            organization_id=log.organization_id,
            address=log.address,
            contact_id=log.contact_id,
            log_id=log.id,
        ),
        settings,
    )
    url = unsubscribe.link(token, settings)
    label = UNSUBSCRIBE_TEXT.get(draft.language, UNSUBSCRIBE_TEXT["en"])
    footer = _footer_lines(channel, (draft.lint or {}).get("company"), settings)
    text = "\n".join([draft.body.rstrip(), "", "--", *footer, f"{label}: {url}"])
    message_id = new_message_id(channel.sender_address)
    headers = {
        "Message-ID": message_id,
        "List-Unsubscribe": f"<{url}>, <mailto:{channel.sender_address}?subject=unsubscribe>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        **await thread_headers(session, log),
    }
    message = EmailMessage(
        to=log.address,
        from_address=channel.sender_address,
        from_name=channel.sender_name,
        subject=draft.subject or "",
        text=text,
        html=_html(draft.body, footer, url, label),
        reply_to=plus_address(channel.sender_address, log.id.hex),
        headers=headers,
    )
    return Rendered(message=message, message_id=message_id, unsubscribe_url=url)
