"""Voice provider contract (16B).

A provider places an outbound call that runs ClientOS's call script, can end or transfer a call
in progress, and reports what happened through webhooks, parsed into provider-neutral
``CallEvent`` objects. ClientOS owns the conversation (``agents/voice/conversation.py``, 16C):
the provider either streams each caller utterance to ``POST /webhooks/voice/{provider}`` and
speaks the reply, or runs the script provider-side and sends the transcript at the end.

Only ``services/dispatch.py`` asks for a provider (``get_voice_provider``), so every call goes
through the voice policy (``services/voice_policy.py``). Phone numbers are E.164 with the ``+``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from app.core.config import Settings


class VoiceError(Exception):
    """The provider refused or failed. ``permanent``: retrying the same request cannot work."""

    def __init__(self, message: str, *, permanent: bool) -> None:
        super().__init__(message)
        self.permanent = permanent


@dataclass(frozen=True)
class CallRequest:
    to: str
    from_number: str
    # Our call id, echoed back in every event so webhooks find the call.
    reference: str
    # First thing said: the AI and recording disclosure (16C).
    opening: str
    language: str = "en-IN"
    max_seconds: int = 300
    record: bool = True
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PlacedCall:
    provider: str
    provider_call_id: str


class CallEventKind(StrEnum):
    RINGING = "ringing"
    ANSWERED = "answered"
    UTTERANCE = "utterance"  # the person said something; reply with the agent's next line
    COMPLETED = "completed"
    NO_ANSWER = "no_answer"
    BUSY = "busy"
    FAILED = "failed"
    TRANSFERRED = "transferred"


@dataclass(frozen=True)
class TranscriptTurn:
    speaker: str  # agent or person
    text: str
    at_seconds: float | None = None


@dataclass(frozen=True)
class CallEvent:
    kind: CallEventKind
    provider_call_id: str
    reference: str | None = None
    occurred_at: datetime | None = None
    text: str | None = None  # an utterance
    transcript: list[TranscriptTurn] = field(default_factory=list)
    duration_seconds: int | None = None
    recording_url: str | None = None
    error: str | None = None


class VoiceProvider(Protocol):
    name: str

    async def place_call(self, request: CallRequest) -> PlacedCall: ...

    async def end_call(self, provider_call_id: str, *, say: str | None = None) -> None: ...

    async def transfer(self, provider_call_id: str, to: str, *, say: str | None = None) -> None: ...

    def parse_webhook(
        self, body: bytes, headers: dict[str, str], settings: Settings
    ) -> list[CallEvent]: ...


VoiceProviderFactory = Callable[[Settings], VoiceProvider]
_VOICE_PROVIDERS: dict[str, VoiceProviderFactory] = {}


def register_voice_provider(name: str, factory: VoiceProviderFactory) -> None:
    _VOICE_PROVIDERS[name] = factory


def get_voice_provider(name: str, settings: Settings) -> VoiceProvider | None:
    """None when no provider has that name. Dispatch only."""
    factory = _VOICE_PROVIDERS.get(name)
    if factory is None:
        return None
    from app.core.circuit import Guarded, get_breaker

    return Guarded(
        factory(settings),
        get_breaker(f"voice:{name}"),
        "place_call",
        counts=lambda exc: isinstance(exc, VoiceError) and not exc.permanent,
        open_error=lambda b: VoiceError(
            f"Voice provider {name} is failing; paused for {b.retry_after()}s (circuit open).",
            permanent=False,
        ),
    )


def get_webhook_parser(name: str, settings: Settings) -> VoiceProvider | None:
    """For ``POST /webhooks/voice/{name}``: parsing events never places a call."""
    factory = _VOICE_PROVIDERS.get(name)
    return factory(settings) if factory else None


def voice_provider_names() -> list[str]:
    return sorted(_VOICE_PROVIDERS)
