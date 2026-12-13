"""WhatsApp provider contract (10A).

Two faces, so the send-only rule (``tests/test_dispatch_only_path.py``) stays simple:

* ``WhatsAppSender`` sends a template or a free-form text. Only ``services/dispatch.py`` asks for
  one (``get_whatsapp_sender``).
* ``WhatsAppTemplateManager`` lists and submits message templates (10B); anything may use it
  (``get_template_manager``), since it never messages a person.

Webhooks are parsed into provider-neutral events: ``InboundMessage``, ``StatusUpdate`` and
``TemplateStatus``. Phone numbers here are E.164 with the ``+``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from app.core.config import Settings


class WhatsAppError(Exception):
    """The provider refused or failed. ``permanent``: retrying the same request cannot work."""

    def __init__(self, message: str, *, permanent: bool, code: int | None = None) -> None:
        super().__init__(message)
        self.permanent = permanent
        self.code = code


@dataclass(frozen=True)
class TemplateMessage:
    name: str
    language: str
    # Values for the body's {{1}}, {{2}}, ... in order.
    params: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class WhatsAppMessage:
    to: str
    # Exactly one of the two: a template (business-initiated) or text (inside the service window).
    template: TemplateMessage | None = None
    text: str | None = None
    # The sending number's provider id (Meta: phone number id); None uses the default.
    from_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "to": self.to,
            "template": None
            if self.template is None
            else {
                "name": self.template.name,
                "language": self.template.language,
                "params": list(self.template.params),
            },
            "text": self.text,
            "from_id": self.from_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WhatsAppMessage:
        template = data.get("template")
        return cls(
            to=data["to"],
            template=TemplateMessage(**template) if template else None,
            text=data.get("text"),
            from_id=data.get("from_id"),
        )


@dataclass(frozen=True)
class SendResult:
    provider: str
    provider_message_id: str


@dataclass(frozen=True)
class RemoteTemplate:
    name: str
    language: str
    status: str  # approved, pending, rejected, paused, disabled
    category: str  # marketing, utility, authentication
    body: str
    provider_template_id: str | None = None
    rejection_reason: str | None = None


@dataclass(frozen=True)
class TemplateDraft:
    name: str
    language: str
    category: str
    body: str
    # One example value per {{n}}: Meta reviews templates with examples filled in.
    examples: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class InboundMessage:
    to_id: str  # our number's provider id
    from_phone: str
    provider_message_id: str
    kind: str  # text, button, interactive, image, audio, video, document, sticker, location, ...
    text: str
    occurred_at: datetime
    profile_name: str | None = None
    # The message this one answers (WhatsApp "reply to" context), when the person used it.
    context_id: str | None = None
    # Quick-reply button payload, when the person tapped a button.
    button_payload: str | None = None


@dataclass(frozen=True)
class StatusUpdate:
    provider_message_id: str
    status: str  # sent, delivered, read, failed
    occurred_at: datetime
    recipient: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class TemplateStatus:
    name: str
    language: str
    status: str
    provider_template_id: str | None = None
    reason: str | None = None


@dataclass
class WebhookBatch:
    messages: list[InboundMessage] = field(default_factory=list)
    statuses: list[StatusUpdate] = field(default_factory=list)
    templates: list[TemplateStatus] = field(default_factory=list)


class WhatsAppSender(Protocol):
    name: str

    async def send(self, message: WhatsAppMessage) -> SendResult: ...


class WhatsAppTemplateManager(Protocol):
    name: str

    async def list_templates(self) -> list[RemoteTemplate]: ...

    async def submit_template(self, draft: TemplateDraft) -> RemoteTemplate: ...


WhatsAppSenderFactory = Callable[[Settings], WhatsAppSender]
TemplateManagerFactory = Callable[[Settings], WhatsAppTemplateManager]
_WHATSAPP_SENDERS: dict[str, WhatsAppSenderFactory] = {}
_TEMPLATE_MANAGERS: dict[str, TemplateManagerFactory] = {}


def register_whatsapp_provider(
    name: str, sender: WhatsAppSenderFactory, templates: TemplateManagerFactory
) -> None:
    _WHATSAPP_SENDERS[name] = sender
    _TEMPLATE_MANAGERS[name] = templates


def get_whatsapp_sender(name: str, settings: Settings) -> WhatsAppSender | None:
    """None when no provider has that name (a channel not set up yet). Dispatch only."""
    factory = _WHATSAPP_SENDERS.get(name)
    if factory is None:
        return None
    from app.core.circuit import Guarded, get_breaker

    # 15D: temporary send failures open the provider's circuit breaker.
    return Guarded(
        factory(settings),
        get_breaker(f"whatsapp:{name}"),
        "send",
        counts=lambda exc: isinstance(exc, WhatsAppError) and not exc.permanent,
        open_error=lambda b: WhatsAppError(
            f"WhatsApp provider {name} is failing; paused for {b.retry_after()}s (circuit open).",
            permanent=False,
        ),
    )


def get_template_manager(name: str, settings: Settings) -> WhatsAppTemplateManager | None:
    factory = _TEMPLATE_MANAGERS.get(name)
    return factory(settings) if factory else None


def whatsapp_provider_names() -> list[str]:
    return sorted(_WHATSAPP_SENDERS)
