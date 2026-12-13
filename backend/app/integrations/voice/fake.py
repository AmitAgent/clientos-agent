"""A voice provider that calls nobody (16B): it records requests and plays back scripted events.
Tests import this module to register it; the app does not.

Webhook bodies for the fake are JSON: ``{"events": [{"kind": ..., "provider_call_id": ...,
"reference": ..., "text": ..., "transcript": [{"speaker", "text"}], "duration_seconds": ...}]}``.
"""

from __future__ import annotations

import json

from app.core.config import Settings
from app.integrations.voice.base import (
    CallEvent,
    CallEventKind,
    CallRequest,
    PlacedCall,
    TranscriptTurn,
    VoiceError,
    register_voice_provider,
)


class FakeVoice:
    name = "fake"
    placed: list[CallRequest] = []
    ended: list[tuple[str, str | None]] = []
    transfers: list[tuple[str, str]] = []
    fail_with: tuple[str, bool] | None = None

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    async def place_call(self, request: CallRequest) -> PlacedCall:
        if FakeVoice.fail_with:
            text, permanent = FakeVoice.fail_with
            raise VoiceError(text, permanent=permanent)
        FakeVoice.placed.append(request)
        return PlacedCall(self.name, f"fake-call-{len(FakeVoice.placed)}")

    async def end_call(self, provider_call_id: str, *, say: str | None = None) -> None:
        FakeVoice.ended.append((provider_call_id, say))

    async def transfer(self, provider_call_id: str, to: str, *, say: str | None = None) -> None:
        FakeVoice.transfers.append((provider_call_id, to))

    def parse_webhook(
        self, body: bytes, headers: dict[str, str], settings: Settings
    ) -> list[CallEvent]:
        data = json.loads(body or b"{}")
        events = []
        for item in data.get("events", []):
            events.append(
                CallEvent(
                    kind=CallEventKind(item["kind"]),
                    provider_call_id=item["provider_call_id"],
                    reference=item.get("reference"),
                    text=item.get("text"),
                    transcript=[
                        TranscriptTurn(t["speaker"], t["text"], t.get("at_seconds"))
                        for t in item.get("transcript", [])
                    ],
                    duration_seconds=item.get("duration_seconds"),
                    recording_url=item.get("recording_url"),
                    error=item.get("error"),
                )
            )
        return events

    @classmethod
    def reset(cls) -> None:
        cls.placed.clear()
        cls.ended.clear()
        cls.transfers.clear()
        cls.fail_with = None


register_voice_provider("fake", FakeVoice)
