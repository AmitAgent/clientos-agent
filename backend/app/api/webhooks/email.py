"""Amazon SES webhook (9E, 9G): ``POST /webhooks/email/ses``, the HTTPS endpoint of an SNS topic.

Every request must carry a valid SNS signature (``integrations/email/sns.py``) and come from a
topic in ``SES_SNS_TOPIC_ARNS``; anything else is refused with 403 and changes nothing.

* ``SubscriptionConfirmation``: confirmed by visiting its AWS ``SubscribeURL``.
* ``Notification`` with an SES bounce, complaint or delivery: applied per recipient
  (``services/email_events.py``), once per SNS message even when SNS delivers it again.
* ``Notification`` with an SES receipt (``notificationType: Received``, an SNS action carrying the
  raw message): ingested as inbound mail (``services/inbound_email.py``).
"""

import base64
import json
import logging
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.integrations.email import sns
from app.integrations.email.ses import parse_ses_notification
from app.services import email_events, inbound_email

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks/email", tags=["webhooks"])
Session = Annotated[AsyncSession, Depends(get_session)]


async def confirm_subscription(url: str) -> None:
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        (await client.get(url)).raise_for_status()


async def _verified(request: Request) -> dict[str, Any]:
    try:
        message = json.loads(await request.body())
        if not isinstance(message, dict):
            raise ValueError
    except ValueError:
        raise AppError("invalid_payload", "The body is not an SNS message.", 400) from None
    try:
        await sns.verify(message)
    except sns.SnsVerificationError as exc:
        logger.warning("SNS signature rejected", extra={"reason": str(exc)})
        raise AppError("invalid_signature", "The SNS signature is not valid.", 403) from None
    if message.get("TopicArn") not in get_settings().ses_topic_arn_list:
        logger.warning(
            "SNS message from an unknown topic", extra={"topic": message.get("TopicArn")}
        )
        raise AppError("unknown_topic", "This SNS topic is not configured.", 403)
    return message


@router.post("/ses")
async def ses_webhook(request: Request, session: Session) -> dict[str, Any]:
    message = await _verified(request)
    kind = message.get("Type")
    if kind == "SubscriptionConfirmation":
        url = str(message.get("SubscribeURL", ""))
        if not sns.is_aws_url(url):
            raise AppError("invalid_payload", "SubscribeURL is not an AWS SNS URL.", 400)
        await confirm_subscription(url)
        return {"result": "subscribed"}
    if kind != "Notification":
        return {"result": "ignored"}
    try:
        notification = json.loads(message.get("Message") or "{}")
    except ValueError:
        raise AppError("invalid_payload", "The SNS Message is not JSON.", 400) from None

    if notification.get("notificationType") == "Received":
        content = notification.get("content")
        if not content:
            return {"result": "ignored", "why": "the receipt rule does not include the message"}
        encoding = str((notification.get("receipt") or {}).get("action", {}).get("encoding", ""))
        raw = base64.b64decode(content) if encoding.upper() == "BASE64" else content.encode()
        result = await inbound_email.ingest(session, raw, "ses")
        await session.commit()
        await inbound_email.publish(result)
        return {"result": result.result}

    events = parse_ses_notification(notification, str(message.get("MessageId", "")))
    results = [await email_events.apply_event(session, e, get_settings()) for e in events]
    await session.commit()
    return {"result": "processed", "events": [r["result"] for r in results]}
