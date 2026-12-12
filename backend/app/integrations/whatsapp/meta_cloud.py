"""Meta WhatsApp Cloud API adapter (10A, 10B).

* Sending: ``POST {graph}/{phone_number_id}/messages`` with a template (name, language, body
  parameters) or a text body. The response's ``messages[0].id`` (a ``wamid``) is the provider id
  that later status webhooks refer to.
* Templates: ``GET`` / ``POST {graph}/{business_account_id}/message_templates``.
* Webhooks: ``verify_signature`` checks ``X-Hub-Signature-256`` (HMAC-SHA256 of the raw body with
  the app secret); ``parse_webhook`` turns the payload into provider-neutral events.

Errors: HTTP 429 and 5xx, and Meta's rate-limit and "temporarily unavailable" codes, are
temporary (the send job retries); everything else is permanent. Setup: docs/WHATSAPP_SETUP.md.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.config import Settings
from app.integrations.whatsapp.base import (
    InboundMessage,
    RemoteTemplate,
    SendResult,
    StatusUpdate,
    TemplateDraft,
    TemplateStatus,
    WebhookBatch,
    WhatsAppError,
    WhatsAppMessage,
    register_whatsapp_provider,
)

logger = logging.getLogger(__name__)

PROVIDER = "meta_cloud"
# Meta error codes worth retrying: API throttling, rate limits, pair rate limit, service down.
TEMPORARY_CODES = {1, 2, 4, 17, 341, 80007, 130429, 131000, 131016, 131056, 133004}
TEMPLATE_STATUSES = {
    "APPROVED": "approved",
    "REINSTATED": "approved",
    "FLAGGED": "approved",  # still sendable; quality warning
    "PENDING": "pending",
    "IN_APPEAL": "pending",
    "REJECTED": "rejected",
    "LIMIT_EXCEEDED": "rejected",
    "PAUSED": "paused",
    "DISABLED": "disabled",
    "PENDING_DELETION": "disabled",
    "DELETED": "disabled",
}
PLACEHOLDER = re.compile(r"\{\{\s*(\d+)\s*\}\}")


def digits(phone: str) -> str:
    return re.sub(r"\D", "", phone)


def template_status(value: str | None) -> str:
    return TEMPLATE_STATUSES.get((value or "").upper(), "pending")


def _error(response: httpx.Response) -> WhatsAppError:
    try:
        body = response.json().get("error") or {}
    except ValueError:
        body = {}
    code = body.get("code")
    detail = (body.get("error_data") or {}).get("details")
    message = body.get("message") or response.text[:200] or f"HTTP {response.status_code}"
    if detail:
        message = f"{message}: {detail}"
    temporary = response.status_code == 429 or response.status_code >= 500
    temporary = temporary or code in TEMPORARY_CODES
    return WhatsAppError(
        f"{code or response.status_code} {message}", permanent=not temporary, code=code
    )


class MetaCloud:
    name = PROVIDER
    # Tests set an httpx.MockTransport here; None uses the network.
    transport: httpx.AsyncBaseTransport | None = None

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _client(self) -> httpx.AsyncClient:
        token = self.settings.whatsapp_access_token
        if token is None:
            raise WhatsAppError("WHATSAPP_ACCESS_TOKEN is not set.", permanent=True)
        return httpx.AsyncClient(
            base_url=self.settings.whatsapp_graph_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {token.get_secret_value()}"},
            timeout=self.settings.whatsapp_timeout_seconds,
            transport=MetaCloud.transport,
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with self._client() as client:
                response = await client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise WhatsAppError(f"Could not reach Meta: {exc}", permanent=False) from exc
        if response.status_code >= 400:
            raise _error(response)
        data: dict[str, Any] = response.json()
        return data

    # --- sending ---------------------------------------------------------------------------------

    async def send(self, message: WhatsAppMessage) -> SendResult:
        sender = message.from_id or self.settings.whatsapp_phone_number_id
        if not sender:
            raise WhatsAppError("WHATSAPP_PHONE_NUMBER_ID is not set.", permanent=True)
        body: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": digits(message.to),
        }
        if message.template is not None:
            template: dict[str, Any] = {
                "name": message.template.name,
                "language": {"code": message.template.language},
            }
            if message.template.params:
                template["components"] = [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": p} for p in message.template.params
                        ],
                    }
                ]
            body |= {"type": "template", "template": template}
        elif message.text is not None:
            body |= {"type": "text", "text": {"body": message.text, "preview_url": False}}
        else:
            raise WhatsAppError("Nothing to send.", permanent=True)
        data = await self._request("POST", f"{sender}/messages", json=body)
        try:
            wamid = str(data["messages"][0]["id"])
        except (KeyError, IndexError, TypeError):
            raise WhatsAppError("Meta's response had no message id.", permanent=False) from None
        return SendResult(PROVIDER, wamid)

    # --- templates -------------------------------------------------------------------------------

    def _account(self) -> str:
        account = self.settings.whatsapp_business_account_id
        if not account:
            raise WhatsAppError("WHATSAPP_BUSINESS_ACCOUNT_ID is not set.", permanent=True)
        return account

    async def list_templates(self) -> list[RemoteTemplate]:
        path: str | None = f"{self._account()}/message_templates"
        params: dict[str, Any] | None = {
            "fields": "id,name,language,status,category,components,rejected_reason",
            "limit": 100,
        }
        found: list[RemoteTemplate] = []
        pages = 0
        while path and pages < 50:
            data = await self._request("GET", path, params=params)
            found += [remote_template(item) for item in data.get("data") or []]
            path = (data.get("paging") or {}).get("next")
            params = None  # the next URL carries them
            pages += 1
        return found

    async def submit_template(self, draft: TemplateDraft) -> RemoteTemplate:
        body_component: dict[str, Any] = {"type": "BODY", "text": draft.body}
        if draft.examples:
            body_component["example"] = {"body_text": [list(draft.examples)]}
        data = await self._request(
            "POST",
            f"{self._account()}/message_templates",
            json={
                "name": draft.name,
                "language": draft.language,
                "category": draft.category.upper(),
                "components": [body_component],
            },
        )
        return RemoteTemplate(
            name=draft.name,
            language=draft.language,
            status=template_status(data.get("status")),
            category=str(data.get("category") or draft.category).lower(),
            body=draft.body,
            provider_template_id=str(data["id"]) if data.get("id") else None,
        )


def remote_template(item: dict[str, Any]) -> RemoteTemplate:
    body = next(
        (c.get("text", "") for c in item.get("components") or [] if c.get("type") == "BODY"), ""
    )
    reason = item.get("rejected_reason")
    return RemoteTemplate(
        name=str(item.get("name", "")),
        language=str(item.get("language", "")),
        status=template_status(item.get("status")),
        category=str(item.get("category", "")).lower(),
        body=body,
        provider_template_id=str(item["id"]) if item.get("id") else None,
        rejection_reason=None if reason in (None, "NONE") else str(reason),
    )


register_whatsapp_provider(PROVIDER, MetaCloud, MetaCloud)


# --- webhooks -------------------------------------------------------------------------------------


def verify_signature(body: bytes, header: str | None, secret: str) -> bool:
    """``X-Hub-Signature-256: sha256=<hex>``, compared in constant time."""
    if not header or not header.startswith("sha256=") or not secret:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256=").strip())


def _when(value: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(value), UTC)
    except (TypeError, ValueError):
        return datetime.now(UTC)


def _text(message: dict[str, Any]) -> tuple[str, str | None]:
    """The person's words and a button payload. Media keep only their caption (never the media)."""
    kind = message.get("type", "")
    found = message.get(kind)
    part: dict[str, Any] = found if isinstance(found, dict) else {}
    if kind == "text":
        return str(part.get("body", "")), None
    if kind == "button":
        return str(part.get("text", "")), part.get("payload")
    if kind == "interactive":
        reply = part.get("button_reply") or part.get("list_reply") or {}
        return str(reply.get("title", "")), reply.get("id")
    if kind == "reaction":
        return str(part.get("emoji", "")), None
    return str(part.get("caption", "") or ""), None


def parse_webhook(payload: dict[str, Any]) -> WebhookBatch:
    batch = WebhookBatch()
    if payload.get("object") != "whatsapp_business_account":
        return batch
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            field = change.get("field")
            if field == "message_template_status_update":
                batch.templates.append(
                    TemplateStatus(
                        name=str(value.get("message_template_name", "")),
                        language=str(value.get("message_template_language", "")),
                        status=template_status(value.get("event")),
                        provider_template_id=str(value.get("message_template_id") or "") or None,
                        reason=None
                        if value.get("reason") in (None, "NONE")
                        else str(value.get("reason")),
                    )
                )
                continue
            if field != "messages":
                continue
            to_id = str((value.get("metadata") or {}).get("phone_number_id", ""))
            names = {
                c.get("wa_id"): (c.get("profile") or {}).get("name")
                for c in value.get("contacts") or []
            }
            for message in value.get("messages") or []:
                text, payload_id = _text(message)
                sender = str(message.get("from", ""))
                batch.messages.append(
                    InboundMessage(
                        to_id=to_id,
                        from_phone=f"+{digits(sender)}",
                        provider_message_id=str(message.get("id", "")),
                        kind=str(message.get("type", "unknown")),
                        text=text,
                        occurred_at=_when(message.get("timestamp")),
                        profile_name=names.get(sender),
                        context_id=(message.get("context") or {}).get("id"),
                        button_payload=payload_id,
                    )
                )
            for status in value.get("statuses") or []:
                errors = status.get("errors") or []
                error = None
                if errors:
                    first = errors[0]
                    error = f"{first.get('code')} {first.get('title') or first.get('message')}"
                batch.statuses.append(
                    StatusUpdate(
                        provider_message_id=str(status.get("id", "")),
                        status=str(status.get("status", "")),
                        occurred_at=_when(status.get("timestamp")),
                        recipient=f"+{digits(str(status.get('recipient_id', '')))}",
                        error=error,
                    )
                )
    return batch
