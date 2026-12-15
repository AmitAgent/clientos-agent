"""LLM provider contract (3A, AD-11).

Callers never name a model. They ask for a **tier**:

* ``fast``: low cost, for extraction, classification and most development work;
* ``smart``: stronger and pricier, for the few steps that need it.

``LLM_MODEL_FAST`` / ``LLM_MODEL_SMART`` map tiers to concrete models and ``LLM_PROVIDER`` picks the
adapter, so switching provider or model is configuration only.

An adapter must:

* implement ``async generate(messages, *, tier, max_tokens, temperature, json_mode)``, returning
  an ``LLMResponse``;
  ``json_mode=True`` asks for a single JSON object where the provider supports it and is a no-op
  where it does not (3B validates the reply either way);
* retry rate limits (429) and server errors with backoff, inside ``LLM_TIMEOUT_SECONDS`` per try;
* return token usage and a cost estimate (``None`` when the model has no configured price);
* raise ``LLMUnavailable`` when retries are exhausted and ``LLMError`` for other failures, with
  messages that never contain the API key; and never log the key or the prompt.

Structured (typed) output is 3B and builds on this interface.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from app.core.config import Settings

Tier = Literal["fast", "smart"]
Role = Literal["system", "user", "assistant"]


class Message(BaseModel):
    role: Role
    content: str

    @classmethod
    def system(cls, content: str) -> Message:
        return cls(role="system", content=content)

    @classmethod
    def user(cls, content: str) -> Message:
        return cls(role="user", content=content)

    @classmethod
    def assistant(cls, content: str) -> Message:
        return cls(role="assistant", content=content)


class Usage(BaseModel):
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class LLMResponse(BaseModel):
    text: str
    provider: str
    model: str
    tier: Tier
    usage: Usage
    # Estimated USD; None when no price is configured for the model.
    cost_usd: float | None
    # Provider's reason for stopping, e.g. "stop" or "length" (hit max_tokens).
    finish_reason: str | None = None
    attempts: int = 1
    latency_ms: int = 0
    request_id: str | None = None


class LLMError(Exception):
    """An LLM failure with a message that is safe to show and to log."""


class LLMConfigError(LLMError):
    """Missing key, unknown provider or similar; retrying cannot help."""


class LLMUnavailable(LLMError):
    """Rate limited, timed out or server errors until the retries ran out."""


class LLMInvalidJSON(LLMError):
    """In JSON mode the provider itself rejected the model's output as invalid JSON.

    ``raw`` holds the rejected output when the provider returns it, so a caller can ask the model
    to repair it (3B).
    """

    def __init__(self, message: str, raw: str | None = None) -> None:
        super().__init__(message)
        self.raw = raw


@dataclass(frozen=True)
class TierModel:
    model: str
    input_usd_per_mtok: float | None
    output_usd_per_mtok: float | None

    def cost(self, usage: Usage) -> float | None:
        if self.input_usd_per_mtok is None or self.output_usd_per_mtok is None:
            return None
        return round(
            (
                usage.input_tokens * self.input_usd_per_mtok
                + usage.output_tokens * self.output_usd_per_mtok
            )
            / 1_000_000,
            8,
        )


def tier_models(settings: Settings) -> dict[str, TierModel]:
    return {
        "fast": TierModel(
            settings.llm_model_fast,
            settings.llm_fast_input_usd_per_mtok,
            settings.llm_fast_output_usd_per_mtok,
        ),
        "smart": TierModel(
            settings.llm_model_smart,
            settings.llm_smart_input_usd_per_mtok,
            settings.llm_smart_output_usd_per_mtok,
        ),
    }


@runtime_checkable
class LLMClient(Protocol):
    name: str

    async def generate(
        self,
        messages: Sequence[Message],
        *,
        tier: Tier = "fast",
        max_tokens: int = 1024,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse: ...


LLMFactory = Callable[[Settings], LLMClient]

_FACTORIES: dict[str, LLMFactory] = {}
_loaded = False


def register_llm_provider(name: str, factory: LLMFactory) -> None:
    key = name.strip().lower()
    if not key:
        raise ValueError("an LLM provider needs a name")
    if key in _FACTORIES and _FACTORIES[key] is not factory:
        raise ValueError(f"LLM provider '{key}' is already registered")
    _FACTORIES[key] = factory


def _load_builtin_providers() -> None:
    global _loaded
    if _loaded:
        return
    from app.integrations.llm import fake, groq  # noqa: F401

    _loaded = True


def available_llm_providers() -> list[str]:
    _load_builtin_providers()
    return sorted(_FACTORIES)


def get_llm_client(settings: Settings, provider: str | None = None) -> LLMClient:
    """The client named by ``provider``, or by ``LLM_PROVIDER`` when it is not given."""
    _load_builtin_providers()
    name = (provider or settings.llm_provider).strip().lower()
    factory = _FACTORIES.get(name)
    if factory is None:
        listed = ", ".join(available_llm_providers()) or "none"
        raise LLMConfigError(
            f"Unknown LLM provider '{name}'. Available providers: {listed}. "
            "Check LLM_PROVIDER in backend/.env."
        )
    return _with_breaker(factory(settings), name)


def _with_breaker(client: LLMClient, name: str) -> LLMClient:
    """15D: an outage (``LLMUnavailable``) opens the provider's circuit breaker."""
    from app.core.circuit import Guarded, get_breaker

    return Guarded(
        client,
        get_breaker(f"llm:{name}"),
        "generate",
        counts=lambda exc: isinstance(exc, LLMUnavailable),
        open_error=lambda b: LLMUnavailable(
            f"The {name} model provider is failing; paused for {b.retry_after()}s (circuit open)."
        ),
    )


def validate_request(messages: Sequence[Message], max_tokens: int, temperature: float) -> None:
    if not messages:
        raise LLMError("generate() needs at least one message.")
    if max_tokens < 1:
        raise LLMError("max_tokens must be at least 1.")
    if not 0 <= temperature <= 2:
        raise LLMError("temperature must be between 0 and 2.")
