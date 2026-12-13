"""Email provider contract (9A).

A provider sends one ``EmailMessage`` (plain text, HTML and headers, already rendered by
``services/email_render.py``) and returns the provider's message id, or raises ``EmailSendError``.
``permanent=True`` means retrying cannot help (a rejected address); otherwise the send job retries.

Providers are registered by name; an email channel's ``provider`` (8B) names one. Only
``services/dispatch.py`` asks for a provider (``tests/test_dispatch_only_path.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from app.core.config import Settings


class EmailSendError(Exception):
    def __init__(self, message: str, *, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent


@dataclass(frozen=True)
class EmailMessage:
    to: str
    from_address: str
    subject: str
    text: str
    html: str
    from_name: str | None = None
    reply_to: str | None = None
    # Message-ID, In-Reply-To, References, List-Unsubscribe and friends.
    headers: dict[str, str] = field(default_factory=dict)

    def to_mime(self) -> MimeMessage:
        """RFC 5322 message with a text/plain part and a text/html alternative."""
        mime = MimeMessage()
        mime["From"] = formataddr((self.from_name or "", self.from_address))
        mime["To"] = self.to
        mime["Subject"] = self.subject
        if self.reply_to:
            mime["Reply-To"] = self.reply_to
        for name, value in self.headers.items():
            mime[name] = value
        mime.set_content(self.text)
        mime.add_alternative(self.html, subtype="html")
        return mime


@dataclass(frozen=True)
class EmailSendResult:
    provider: str
    provider_message_id: str


@dataclass(frozen=True)
class DeliveryEvent:
    """One provider event for one recipient, provider-neutral (9E)."""

    provider: str
    event_id: str
    kind: str  # delivered, hard_bounce, soft_bounce, complaint (models/email.EmailEventKind)
    provider_message_id: str
    address: str
    occurred_at: datetime
    detail: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


class EmailProvider(Protocol):
    name: str

    async def send(self, message: EmailMessage) -> EmailSendResult: ...


ProviderFactory = Callable[["Settings"], EmailProvider]
_PROVIDERS: dict[str, ProviderFactory] = {}


def register_email_provider(name: str, factory: ProviderFactory) -> None:
    _PROVIDERS[name] = factory


def get_email_provider(name: str, settings: Settings) -> EmailProvider | None:
    """None when no provider has that name (a channel not set up yet)."""
    factory = _PROVIDERS.get(name)
    if factory is None:
        return None
    from app.core.circuit import Guarded, get_breaker

    # 15D: temporary send failures open the provider's circuit breaker.
    return Guarded(
        factory(settings),
        get_breaker(f"email:{name}"),
        "send",
        counts=lambda exc: isinstance(exc, EmailSendError) and not exc.permanent,
        open_error=lambda b: EmailSendError(
            f"Email provider {name} is failing; paused for {b.retry_after()}s (circuit open)."
        ),
    )


def email_provider_names() -> list[str]:
    return sorted(_PROVIDERS)
