"""A WhatsApp provider that delivers nothing (10A): it keeps sends and templates in memory. Tests
import this module to register it; the app does not.

Submitted templates start ``pending``; ``approve_all`` (or ``approve``) plays Meta's review, and the
next sync picks the new status up.
"""

from __future__ import annotations

from app.core.config import Settings
from app.integrations.whatsapp.base import (
    RemoteTemplate,
    SendResult,
    TemplateDraft,
    WhatsAppError,
    WhatsAppMessage,
    register_whatsapp_provider,
)


class FakeWhatsApp:
    name = "fake"
    sent: list[WhatsAppMessage] = []
    templates: dict[tuple[str, str], RemoteTemplate] = {}
    # Set to make the next sends fail: (message, permanent).
    fail_with: tuple[str, bool] | None = None

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    async def send(self, message: WhatsAppMessage) -> SendResult:
        if FakeWhatsApp.fail_with:
            text, permanent = FakeWhatsApp.fail_with
            raise WhatsAppError(text, permanent=permanent)
        FakeWhatsApp.sent.append(message)
        return SendResult(self.name, f"wamid.fake{len(FakeWhatsApp.sent)}")

    async def list_templates(self) -> list[RemoteTemplate]:
        return list(FakeWhatsApp.templates.values())

    async def submit_template(self, draft: TemplateDraft) -> RemoteTemplate:
        remote = RemoteTemplate(
            name=draft.name,
            language=draft.language,
            status="pending",
            category=draft.category,
            body=draft.body,
            provider_template_id=f"tpl-{len(FakeWhatsApp.templates) + 1}",
        )
        FakeWhatsApp.templates[(draft.name, draft.language)] = remote
        return remote

    @classmethod
    def approve(cls, name: str, language: str = "en", status: str = "approved") -> None:
        old = cls.templates[(name, language)]
        cls.templates[(name, language)] = RemoteTemplate(
            name=old.name,
            language=old.language,
            status=status,
            category=old.category,
            body=old.body,
            provider_template_id=old.provider_template_id,
        )

    @classmethod
    def reset(cls) -> None:
        cls.sent = []
        cls.templates = {}
        cls.fail_with = None


register_whatsapp_provider("fake", FakeWhatsApp, FakeWhatsApp)
