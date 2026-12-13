"""Messenger and Instagram contract (17D).

Business-page messaging is inbound-first: a person writes to the page, and the page may answer
within Meta's standard messaging window (``META_REPLY_WINDOW_HOURS``, the send policy's
``social_window`` rule). ClientOS never sends a cold message on these platforms; a first touch is
a human-assisted task.

Only ``services/dispatch.py`` asks for a sender (``get_social_sender``). Webhooks are parsed into
``SocialInbound`` events by ``parse_webhook`` in ``meta.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.core.config import Settings


class SocialError(Exception):
    def __init__(self, message: str, *, permanent: bool) -> None:
        super().__init__(message)
        self.permanent = permanent


@dataclass(frozen=True)
class SocialMessage:
    platform: str  # messenger or instagram
    account_id: str  # the page id (Messenger) or Instagram account id
    recipient_id: str  # the person's page-scoped id
    text: str


@dataclass(frozen=True)
class SocialSent:
    provider: str
    provider_message_id: str


@dataclass(frozen=True)
class SocialInbound:
    platform: str
    account_id: str
    sender_id: str
    text: str
    provider_message_id: str
    occurred_at: datetime


class SocialSender(Protocol):
    name: str

    async def send(self, message: SocialMessage) -> SocialSent: ...


SocialSenderFactory = Callable[[Settings], SocialSender]
_SOCIAL_SENDERS: dict[str, SocialSenderFactory] = {}


def register_social_provider(name: str, factory: SocialSenderFactory) -> None:
    _SOCIAL_SENDERS[name] = factory


def get_social_sender(name: str, settings: Settings) -> SocialSender | None:
    """None when no provider has that name. Dispatch only."""
    factory = _SOCIAL_SENDERS.get(name)
    if factory is None:
        return None
    from app.core.circuit import Guarded, get_breaker

    return Guarded(
        factory(settings),
        get_breaker(f"social:{name}"),
        "send",
        counts=lambda exc: isinstance(exc, SocialError) and not exc.permanent,
        open_error=lambda b: SocialError(
            f"{name} messaging is failing; paused for {b.retry_after()}s (circuit open).",
            permanent=False,
        ),
    )
