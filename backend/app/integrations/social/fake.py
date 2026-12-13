"""A Messenger / Instagram sender that delivers nothing (17D). Tests import it to register it."""

from __future__ import annotations

from app.core.config import Settings
from app.integrations.social.base import (
    SocialMessage,
    SocialSent,
    register_social_provider,
)


class FakeSocial:
    name = "fake"
    sent: list[SocialMessage] = []

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    async def send(self, message: SocialMessage) -> SocialSent:
        FakeSocial.sent.append(message)
        return SocialSent(self.name, f"m_fake{len(FakeSocial.sent)}")

    @classmethod
    def reset(cls) -> None:
        cls.sent.clear()


register_social_provider("fake", FakeSocial)
