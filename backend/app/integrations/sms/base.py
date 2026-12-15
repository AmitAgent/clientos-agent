"""SMS provider contract (17A).

Indian commercial SMS must go through DLT (TRAI TCCCPR): the business is a registered principal
entity, the sender id (header) is registered, and the text must match a registered content
template, whose id travels with every message. ClientOS keeps the templates
(``models/sms_template.py``); the send policy refuses text that matches none (``sms_template``
rule), and ``SmsMessage`` carries the template's DLT id and the entity id to the provider.

Only ``services/dispatch.py`` asks for a sender (``get_sms_sender``). Webhooks (replies and
delivery receipts) are parsed into ``InboundSms`` and ``SmsStatus``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from app.core.config import Settings


class SmsError(Exception):
    def __init__(self, message: str, *, permanent: bool) -> None:
        super().__init__(message)
        self.permanent = permanent


@dataclass(frozen=True)
class SmsMessage:
    to: str
    body: str
    header: str  # the registered sender id
    dlt_template_id: str
    dlt_entity_id: str


@dataclass(frozen=True)
class SmsSent:
    provider: str
    provider_message_id: str


@dataclass(frozen=True)
class InboundSms:
    from_phone: str
    to: str
    text: str
    provider_message_id: str
    occurred_at: datetime | None = None


@dataclass(frozen=True)
class SmsStatus:
    provider_message_id: str
    status: str  # delivered, failed
    error: str | None = None


@dataclass
class SmsWebhook:
    messages: list[InboundSms] = field(default_factory=list)
    statuses: list[SmsStatus] = field(default_factory=list)


class SmsSender(Protocol):
    name: str

    async def send(self, message: SmsMessage) -> SmsSent: ...

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> SmsWebhook: ...


SmsSenderFactory = Callable[[Settings], SmsSender]
_SMS_SENDERS: dict[str, SmsSenderFactory] = {}


def register_sms_provider(name: str, factory: SmsSenderFactory) -> None:
    _SMS_SENDERS[name] = factory


def get_sms_sender(name: str, settings: Settings) -> SmsSender | None:
    """None when no provider has that name. Dispatch only."""
    factory = _SMS_SENDERS.get(name)
    if factory is None:
        return None
    from app.core.circuit import Guarded, get_breaker

    return Guarded(
        factory(settings),
        get_breaker(f"sms:{name}"),
        "send",
        counts=lambda exc: isinstance(exc, SmsError) and not exc.permanent,
        open_error=lambda b: SmsError(
            f"SMS provider {name} is failing; paused for {b.retry_after()}s (circuit open).",
            permanent=False,
        ),
    )


def get_sms_webhook_parser(name: str, settings: Settings) -> SmsSender | None:
    """For ``POST /webhooks/sms/{name}``: parsing never sends."""
    factory = _SMS_SENDERS.get(name)
    return factory(settings) if factory else None


def sms_provider_names() -> list[str]:
    return sorted(_SMS_SENDERS)
