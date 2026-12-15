"""Meta Messenger Platform and Instagram Messaging (17D), through the Meta app of 10A.

* Send: ``POST {graph}/{account_id}/messages`` with the page access token
  (``META_PAGE_ACCESS_TOKEN``), ``messaging_type=RESPONSE`` (a reply inside the window).
* Webhook: ``object`` ``page`` (Messenger) or ``instagram``, ``entry[].messaging[]`` with
  ``sender.id``, ``recipient.id``, ``timestamp`` (ms) and ``message`` (``mid``, ``text``,
  ``is_echo`` for our own messages, skipped). Signed like WhatsApp: ``X-Hub-Signature-256`` with
  the app secret.

Not yet run against a real page (needs Meta app review for pages_messaging and
instagram_manage_messages); see docs/SOCIAL_SETUP.md.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.config import Settings
from app.integrations.social.base import (
    SocialError,
    SocialInbound,
    SocialMessage,
    SocialSent,
    register_social_provider,
)

PLATFORM = {"page": "messenger", "instagram": "instagram"}


class MetaSocial:
    name = "meta"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def send(self, message: SocialMessage) -> SocialSent:
        token = self.settings.meta_page_access_token
        if token is None:
            raise SocialError("META_PAGE_ACCESS_TOKEN is not set.", permanent=True)
        url = f"{self.settings.whatsapp_graph_url}/{message.account_id}/messages"
        payload = {
            "recipient": {"id": message.recipient_id},
            "message": {"text": message.text},
            "messaging_type": "RESPONSE",
        }
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers={"Authorization": f"Bearer {token.get_secret_value()}"},
                )
        except httpx.HTTPError as exc:
            raise SocialError(f"Meta could not be reached: {exc}", permanent=False) from exc
        if resp.status_code >= 500 or resp.status_code == 429:
            raise SocialError(f"Meta answered {resp.status_code}.", permanent=False)
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            error = (data.get("error") or {}).get("message", resp.text[:200])
            raise SocialError(f"Meta refused the message: {error}", permanent=True)
        return SocialSent(self.name, str(data.get("message_id", "")))


def parse_webhook(payload: dict[str, Any]) -> list[SocialInbound]:
    platform = PLATFORM.get(str(payload.get("object")))
    if platform is None:
        return []
    found: list[SocialInbound] = []
    for entry in payload.get("entry", []):
        for event in entry.get("messaging", []):
            message = event.get("message") or {}
            if not message or message.get("is_echo"):
                continue
            try:
                when = datetime.fromtimestamp(int(event.get("timestamp", 0)) / 1000, UTC)
            except (TypeError, ValueError):
                when = datetime.now(UTC)
            found.append(
                SocialInbound(
                    platform=platform,
                    account_id=str((event.get("recipient") or {}).get("id", entry.get("id", ""))),
                    sender_id=str((event.get("sender") or {}).get("id", "")),
                    text=str(message.get("text") or ""),
                    provider_message_id=str(message.get("mid", "")),
                    occurred_at=when,
                )
            )
    return found


register_social_provider("meta", MetaSocial)
