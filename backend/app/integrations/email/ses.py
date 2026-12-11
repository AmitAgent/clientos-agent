"""Amazon SES adapter (9B): SES v2 ``SendEmail`` with the raw MIME message, and parsing of the
SES notifications SNS delivers (bounce, complaint, delivery) into ``DeliveryEvent``s.

Credentials come from the standard AWS chain (AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY, a
profile, or an instance role). Sends are spaced to ``SES_MAX_SEND_RATE`` per second per process:
SES rejects bursts above the account's rate. Setup: docs/EMAIL_SETUP.md.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.integrations.email.base import (
    DeliveryEvent,
    EmailMessage,
    EmailSendError,
    EmailSendResult,
    register_email_provider,
)

# Errors retrying cannot fix: the message or sender is wrong. Everything else is retried.
PERMANENT_ERRORS = {
    "MessageRejected",
    "MailFromDomainNotVerifiedException",
    "BadRequestException",
    "NotFoundException",
    "AccountSuspendedException",
}


class RateLimiter:
    """At most ``rate`` acquisitions per second, shared by every caller in the process."""

    def __init__(self, rate: float, clock: Any = time.monotonic, sleep: Any = asyncio.sleep):
        self.interval = 1.0 / rate
        self.clock = clock
        self.sleep = sleep
        self.next_at = 0.0
        self.lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self.lock:
            now = self.clock()
            wait = self.next_at - now
            if wait > 0:
                await self.sleep(wait)
                now = self.next_at
            self.next_at = now + self.interval


_limiters: dict[float, RateLimiter] = {}


def limiter_for(rate: float) -> RateLimiter:
    if rate not in _limiters:
        _limiters[rate] = RateLimiter(rate)
    return _limiters[rate]


class SesProvider:
    name = "ses"

    def __init__(self, settings: Settings, client: Any = None) -> None:
        self.settings = settings
        self._client = client
        self.limiter = limiter_for(settings.ses_max_send_rate)

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("sesv2", region_name=self.settings.ses_region)
        return self._client

    def _send(self, message: EmailMessage) -> str:
        request: dict[str, Any] = {
            "FromEmailAddress": message.from_address,
            "Destination": {"ToAddresses": [message.to]},
            "Content": {"Raw": {"Data": message.to_mime().as_bytes()}},
        }
        if self.settings.ses_configuration_set:
            request["ConfigurationSetName"] = self.settings.ses_configuration_set
        response = self.client.send_email(**request)
        return str(response["MessageId"])

    async def send(self, message: EmailMessage) -> EmailSendResult:
        from botocore.exceptions import BotoCoreError, ClientError

        await self.limiter.acquire()
        try:
            message_id = await asyncio.to_thread(self._send, message)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            raise EmailSendError(f"SES {code}: {exc}", permanent=code in PERMANENT_ERRORS) from exc
        except BotoCoreError as exc:
            raise EmailSendError(f"SES unavailable: {exc}") from exc
        return EmailSendResult(provider=self.name, provider_message_id=message_id)


def _when(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_ses_notification(notification: dict[str, Any], event_id: str) -> list[DeliveryEvent]:
    """SES notifications (``notificationType``) and event publishing (``eventType``): one event per
    affected recipient. ``event_id`` is the SNS MessageId. Other types give an empty list."""
    kind = notification.get("notificationType") or notification.get("eventType")
    mail = notification.get("mail") or {}
    message_id = str(mail.get("messageId") or "")
    if not message_id:
        return []
    events: list[DeliveryEvent] = []
    if kind == "Bounce":
        bounce = notification.get("bounce") or {}
        hard = bounce.get("bounceType") == "Permanent"
        for r in bounce.get("bouncedRecipients") or []:
            events.append(
                DeliveryEvent(
                    provider="ses",
                    event_id=event_id,
                    kind="hard_bounce" if hard else "soft_bounce",
                    provider_message_id=message_id,
                    address=str(r.get("emailAddress", "")).lower(),
                    occurred_at=_when(bounce.get("timestamp")),
                    detail=r.get("diagnosticCode")
                    or f"{bounce.get('bounceType')}/{bounce.get('bounceSubType')}",
                    data={
                        "bounce_type": bounce.get("bounceType"),
                        "bounce_sub_type": bounce.get("bounceSubType"),
                        "status": r.get("status"),
                    },
                )
            )
    elif kind == "Complaint":
        complaint = notification.get("complaint") or {}
        for r in complaint.get("complainedRecipients") or []:
            events.append(
                DeliveryEvent(
                    provider="ses",
                    event_id=event_id,
                    kind="complaint",
                    provider_message_id=message_id,
                    address=str(r.get("emailAddress", "")).lower(),
                    occurred_at=_when(complaint.get("timestamp")),
                    detail=complaint.get("complaintFeedbackType"),
                    data={"feedback_type": complaint.get("complaintFeedbackType")},
                )
            )
    elif kind == "Delivery":
        delivery = notification.get("delivery") or {}
        for address in delivery.get("recipients") or []:
            events.append(
                DeliveryEvent(
                    provider="ses",
                    event_id=event_id,
                    kind="delivered",
                    provider_message_id=message_id,
                    address=str(address).lower(),
                    occurred_at=_when(delivery.get("timestamp")),
                    detail=delivery.get("smtpResponse"),
                )
            )
    return [e for e in events if e.address]


register_email_provider("ses", SesProvider)
