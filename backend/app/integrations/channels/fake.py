"""A sender that delivers nothing (8G): it records messages in memory and returns an id. Tests
import this module to register it; the app does not, so a ``fake`` channel there waits like any
provider without a sender."""

from __future__ import annotations

import uuid

from app.integrations.channels.base import OutboundMessage, SenderError, SendResult, register_sender


class FakeSender:
    provider = "fake"
    sent: list[OutboundMessage] = []
    fail_with: str | None = None

    async def send(self, message: OutboundMessage) -> SendResult:
        if FakeSender.fail_with:
            raise SenderError(FakeSender.fail_with)
        FakeSender.sent.append(message)
        return SendResult(provider=self.provider, provider_message_id=f"fake-{uuid.uuid4().hex}")

    @classmethod
    def reset(cls) -> None:
        cls.sent = []
        cls.fail_with = None


register_sender("fake", FakeSender)
