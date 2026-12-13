"""SMS provider webhook (17A): ``POST /webhooks/sms/{provider}``. No login; the request must
carry ``X-SMS-Webhook-Secret`` equal to ``SMS_WEBHOOK_SECRET`` (none configured: everything is
refused). Replies (with stop keywords) and delivery receipts; idempotent per message id."""

import hmac
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.integrations.sms.base import get_sms_webhook_parser
from app.services import channel_inbound

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks/sms", tags=["webhooks"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("/{provider}")
async def receive(provider: str, request: Request, session: Session) -> dict[str, Any]:
    settings = get_settings()
    secret = settings.sms_webhook_secret.get_secret_value()
    given = request.headers.get("X-SMS-Webhook-Secret", "")
    if not secret or not hmac.compare_digest(given.encode(), secret.encode()):
        logger.warning("SMS webhook secret rejected")
        raise AppError("invalid_signature", "The webhook secret is not valid.", 403)
    parser = get_sms_webhook_parser(provider, settings)
    if parser is None:
        raise AppError("unknown_provider", f"No SMS provider named {provider}.", 404)
    try:
        webhook = parser.parse_webhook(await request.body(), dict(request.headers))
    except (ValueError, KeyError) as exc:
        raise AppError("invalid_payload", f"The webhook body is not valid: {exc}", 400) from None
    recorded = await channel_inbound.ingest_sms(session, webhook, provider)
    await session.commit()
    await channel_inbound.publish(recorded)
    return {"results": recorded.results}
