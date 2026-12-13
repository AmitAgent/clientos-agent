"""Voice provider webhook (16B-16E): ``POST /webhooks/voice/{provider}``. No login.

The request must carry ``X-Voice-Webhook-Secret`` equal to ``VOICE_WEBHOOK_SECRET`` (a real
adapter may verify the provider's own signature in ``parse_webhook`` as well); with no secret
configured the webhook refuses everything. Each event is applied by ``services/voice.py``; the
reply to the last utterance (what to say, and continue, end or transfer) is returned for
providers that ask ClientOS for each turn. When a call has ended, ``ingest_call`` is queued
(16E). Events are idempotent per call state, so a provider retry is harmless.
"""

import hmac
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.integrations.voice.base import get_webhook_parser
from app.services import voice
from app.services.jobs import enqueue_job

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks/voice", tags=["webhooks"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("/{provider}")
async def receive(provider: str, request: Request, session: Session) -> dict[str, Any]:
    settings = get_settings()
    secret = settings.voice_webhook_secret.get_secret_value()
    given = request.headers.get("X-Voice-Webhook-Secret", "")
    if not secret or not hmac.compare_digest(given.encode(), secret.encode()):
        logger.warning("voice webhook secret rejected")
        raise AppError("invalid_signature", "The webhook secret is not valid.", 403)
    parser = get_webhook_parser(provider, settings)
    if parser is None:
        raise AppError("unknown_provider", f"No voice provider named {provider}.", 404)
    body = await request.body()
    try:
        events = parser.parse_webhook(body, dict(request.headers), settings)
    except (ValueError, KeyError) as exc:
        raise AppError("invalid_payload", f"The webhook body is not valid: {exc}", 400) from None

    reply = voice.EventReply("none")
    ended = []
    for event in events:
        call, reply = await voice.handle_event(session, provider, event, settings)
        if call is not None and voice.needs_ingest(call) and call.communication_log_id is None:
            ended.append((call.workspace_id, call.id))
    await session.commit()
    for workspace_id, call_id in dict.fromkeys(ended):
        await enqueue_job(session, workspace_id, voice.INGEST_CALL_JOB, {"call_id": str(call_id)})
    return reply.as_dict()
