"""WhatsApp Cloud API webhook (10A-10D): ``/webhooks/whatsapp``. No login.

* ``GET``: Meta's verification handshake. ``hub.mode=subscribe`` with ``hub.verify_token`` equal
  to ``WHATSAPP_VERIFY_TOKEN`` gets ``hub.challenge`` back; anything else gets 403.
* ``POST``: the body must carry ``X-Hub-Signature-256``, the HMAC-SHA256 of the raw body with
  ``WHATSAPP_APP_SECRET``; a missing or wrong signature (or no secret configured) gets 403 and
  changes nothing. Then: inbound messages (``services/whatsapp_inbound.py``), delivery statuses,
  and template status changes (``services/whatsapp_templates.py``). Meta retries anything but a
  200, and each part is idempotent, so a retry is harmless.
"""

import hmac
import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.integrations.whatsapp.meta_cloud import parse_webhook, verify_signature
from app.services import whatsapp_inbound, whatsapp_templates

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks/whatsapp", tags=["webhooks"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_class=PlainTextResponse)
async def verify(
    mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
) -> str:
    expected = get_settings().whatsapp_verify_token
    if (
        mode != "subscribe"
        or expected is None
        or not token
        or not hmac.compare_digest(token, expected.get_secret_value())
    ):
        raise AppError("verification_failed", "Webhook verification failed.", 403)
    return challenge or ""


@router.post("")
async def receive(request: Request, session: Session) -> dict[str, Any]:
    settings = get_settings()
    body = await request.body()
    secret = settings.whatsapp_app_secret
    if secret is None or not verify_signature(
        body, request.headers.get("X-Hub-Signature-256"), secret.get_secret_value()
    ):
        logger.warning("WhatsApp webhook signature rejected")
        raise AppError("invalid_signature", "The webhook signature is not valid.", 403)
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError
    except ValueError:
        raise AppError("invalid_payload", "The body is not JSON.", 400) from None

    batch = parse_webhook(payload)
    templates = [await whatsapp_templates.apply_status(session, t) for t in batch.templates]
    statuses = [await whatsapp_inbound.apply_status(session, s) for s in batch.statuses]
    received = []
    for message in batch.messages:
        channel = await whatsapp_inbound.channel_for(session, message.to_id, settings)
        if channel is None:
            logger.warning("WhatsApp message for a number no channel has")
            received.append(whatsapp_inbound.IngestResult("not_ours"))
            continue
        received.append(await whatsapp_inbound.ingest(session, message, channel))
    await session.commit()
    for result in received:
        await whatsapp_inbound.publish(result)
    return {
        "messages": [r.result for r in received],
        "statuses": statuses,
        "templates": templates,
    }
