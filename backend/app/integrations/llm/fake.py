"""Scripted fake LLM (3A) for tests and offline development. No network, no cost.

``FakeLLMClient(["first reply", "second reply"])`` returns the replies in order. An item may also
be an exception (raised instead of replying) or a callable that receives the messages. With no
script it answers ``"fake reply: <last user message>"``. Every call is recorded in ``calls``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from app.core.config import Settings
from app.integrations.llm.base import (
    LLMResponse,
    Message,
    Tier,
    TierModel,
    Usage,
    register_llm_provider,
    tier_models,
    validate_request,
)

NAME = "fake"
ScriptItem = str | Exception | Callable[[Sequence[Message]], str]


def _tokens(text: str) -> int:
    """A rough, deterministic token count: one per word."""
    return len(text.split())


@dataclass
class FakeCall:
    messages: list[Message]
    tier: Tier
    max_tokens: int
    temperature: float
    json_mode: bool = False


@dataclass
class FakeLLMClient:
    script: list[ScriptItem] = field(default_factory=list)
    models: dict[str, TierModel] = field(
        default_factory=lambda: {
            "fast": TierModel("fake-fast", 0.0, 0.0),
            "smart": TierModel("fake-smart", 0.0, 0.0),
        }
    )
    calls: list[FakeCall] = field(default_factory=list)
    name: str = NAME

    async def generate(
        self,
        messages: Sequence[Message],
        *,
        tier: Tier = "fast",
        max_tokens: int = 1024,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        validate_request(messages, max_tokens, temperature)
        self.calls.append(FakeCall(list(messages), tier, max_tokens, temperature, json_mode))
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            text = item(messages) if callable(item) else item
        else:
            last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
            text = f"fake reply: {last_user}"

        words = text.split()
        finish = "length" if len(words) > max_tokens else "stop"
        text = " ".join(words[:max_tokens]) if finish == "length" else text
        usage = Usage(
            input_tokens=sum(_tokens(m.content) for m in messages), output_tokens=_tokens(text)
        )
        model = self.models[tier]
        return LLMResponse(
            text=text,
            provider=self.name,
            model=model.model,
            tier=tier,
            usage=usage,
            cost_usd=model.cost(usage),
            finish_reason=finish,
        )


def _factory(settings: Settings) -> FakeLLMClient:
    configured = tier_models(settings)
    return FakeLLMClient(
        models={tier: TierModel(f"fake:{m.model}", 0.0, 0.0) for tier, m in configured.items()}
    )


register_llm_provider(NAME, _factory)
