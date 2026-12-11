"""Channel sender contract (8G). Real providers arrive in Phase 9 (email) and 10 (WhatsApp).

A sender takes one ``OutboundMessage`` and returns the provider's message id, or raises
``SenderError``. Senders are registered by provider name; a channel row (8B) names its provider.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


class SenderError(Exception):
    """The provider refused or failed to take the message."""


@dataclass(frozen=True)
class OutboundMessage:
    channel: str
    to: str
    body: str
    subject: str | None = None
    sender_address: str | None = None
    sender_name: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SendResult:
    provider: str
    provider_message_id: str


class ChannelSender(Protocol):
    provider: str

    async def send(self, message: OutboundMessage) -> SendResult: ...


SenderFactory = Callable[[], ChannelSender]
_SENDERS: dict[str, SenderFactory] = {}


def register_sender(provider: str, factory: SenderFactory) -> None:
    _SENDERS[provider] = factory


def get_sender(provider: str) -> ChannelSender | None:
    """None when no sender is registered for the provider (``none``: not set up yet)."""
    factory = _SENDERS.get(provider)
    return factory() if factory else None


def registered_senders() -> list[str]:
    return sorted(_SENDERS)
