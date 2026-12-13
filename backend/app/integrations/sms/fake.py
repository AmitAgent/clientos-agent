"""An SMS provider that delivers nothing (17A). Tests import this module to register it.

Webhook bodies are JSON: ``{"messages": [{"from", "to", "text", "id"}],
"statuses": [{"id", "status", "error"}]}``.
"""

from __future__ import annotations

import json

from app.core.config import Settings
from app.integrations.sms.base import (
    InboundSms,
    SmsError,
    SmsMessage,
    SmsSent,
    SmsStatus,
    SmsWebhook,
    register_sms_provider,
)


class FakeSms:
    name = "fake"
    sent: list[SmsMessage] = []
    fail_with: tuple[str, bool] | None = None

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    async def send(self, message: SmsMessage) -> SmsSent:
        if FakeSms.fail_with:
            text, permanent = FakeSms.fail_with
            raise SmsError(text, permanent=permanent)
        FakeSms.sent.append(message)
        return SmsSent(self.name, f"sms-fake-{len(FakeSms.sent)}")

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> SmsWebhook:
        data = json.loads(body or b"{}")
        return SmsWebhook(
            messages=[
                InboundSms(m["from"], m["to"], m.get("text", ""), m["id"])
                for m in data.get("messages", [])
            ],
            statuses=[
                SmsStatus(s["id"], s["status"], s.get("error")) for s in data.get("statuses", [])
            ],
        )

    @classmethod
    def reset(cls) -> None:
        cls.sent.clear()
        cls.fail_with = None


register_sms_provider("fake", FakeSms)
