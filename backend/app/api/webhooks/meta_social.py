"""Facebook Messenger and Instagram webhook (17D): ``/webhooks/meta``. No login.

The same Meta app as WhatsApp (10A): ``GET`` is the verification handshake with
``WHATSAPP_VERIFY_TOKEN``; ``POST`` must be signed (``X-Hub-Signature-256``, HMAC-SHA256 of the
raw body with ``WHATSAPP_APP_SECRET``). Subscribe the page's ``messages`` field (and the
Instagram account's) to this URL.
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
from app.integrations.social.meta import parse_webhook
from app.integrations.whatsapp.meta_cloud import verify_signature
from app.services import channel_inbound

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks/meta", tags=["webhooks"])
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
        logger.warning("Meta messaging webhook signature rejected")
        raise AppError("invalid_signature", "The webhook signature is not valid.", 403)
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError
    except ValueError:
        raise AppError("invalid_payload", "The body is not JSON.", 400) from None
    recorded = await channel_inbound.ingest_social(session, parse_webhook(payload))
    await session.commit()
    await channel_inbound.publish(recorded)
    return {"results": recorded.results}
