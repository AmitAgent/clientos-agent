"""An email provider that delivers nothing (9A): it keeps messages in memory. Tests import this
module to register it; the app does not."""

from __future__ import annotations

from app.core.config import Settings
from app.integrations.email.base import (
    EmailMessage,
    EmailSendError,
    EmailSendResult,
    register_email_provider,
)


class FakeEmailProvider:
    name = "fake"
    sent: list[EmailMessage] = []
    # Set to make the next sends fail: (message, permanent).
    fail_with: tuple[str, bool] | None = None

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    async def send(self, message: EmailMessage) -> EmailSendResult:
        if FakeEmailProvider.fail_with:
            text, permanent = FakeEmailProvider.fail_with
            raise EmailSendError(text, permanent=permanent)
        FakeEmailProvider.sent.append(message)
        return EmailSendResult(
            self.name, message.headers.get("Message-ID", f"fake-{len(self.sent)}")
        )

    @classmethod
    def reset(cls) -> None:
        cls.sent = []
        cls.fail_with = None


register_email_provider("fake", FakeEmailProvider)
