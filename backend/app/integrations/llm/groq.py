"""Groq adapter (3A): OpenAI-compatible Chat Completions over httpx.

Retries 429 (honouring ``retry-after``), 498 (flex capacity), 5xx, timeouts and connection errors
with exponential backoff, up to ``LLM_MAX_ATTEMPTS`` tries of ``LLM_TIMEOUT_SECONDS`` each. The API
key is sent only in the Authorization header. Logs carry the model, tier, status, token counts and
latency, never the key and never prompt or reply text.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx

from app.core.config import Settings
from app.integrations.llm.base import (
    LLMConfigError,
    LLMError,
    LLMInvalidJSON,
    LLMResponse,
    LLMUnavailable,
    Message,
    Tier,
    TierModel,
    Usage,
    register_llm_provider,
    tier_models,
    validate_request,
)

logger = logging.getLogger(__name__)

NAME = "groq"
URL = "https://api.groq.com/openai/v1/chat/completions"
RETRY_STATUSES = frozenset({429, 498, 500, 502, 503, 504})
MAX_RETRY_WAIT_SECONDS = 30.0

Sleep = Callable[[float], Awaitable[None]]


def _provider_message(response: httpx.Response) -> str | None:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return None
    message = error.get("message") if isinstance(error, dict) else None
    return str(message)[:300] if message else None


def _json_failure(response: httpx.Response) -> LLMInvalidJSON | None:
    """Groq answers 400 json_validate_failed when JSON mode output is not valid JSON."""
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return None
    if not isinstance(error, dict) or error.get("code") != "json_validate_failed":
        return None
    raw = error.get("failed_generation")
    return LLMInvalidJSON(
        "Groq rejected the model's output as invalid JSON.", raw if isinstance(raw, str) else None
    )


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


class GroqClient:
    name = NAME

    def __init__(
        self,
        api_key: str,
        models: dict[str, TierModel],
        *,
        timeout_seconds: float = 60.0,
        max_attempts: int = 3,
        base_delay_seconds: float = 1.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        if not api_key:
            raise LLMConfigError("Groq needs GROQ_API_KEY in backend/.env.")
        self._api_key = api_key
        self._models = models
        self._timeout = timeout_seconds
        self._max_attempts = max_attempts
        self._base_delay = base_delay_seconds
        self._transport = transport
        self._sleep = sleep

    def _fail(self, response: httpx.Response, model: str) -> LLMError:
        status = response.status_code
        detail = _provider_message(response)
        suffix = f" ({detail})" if detail else ""
        if status == 400 and (invalid := _json_failure(response)) is not None:
            return invalid
        if status in (401, 403):
            return LLMConfigError(f"Groq rejected the API key ({status}). Check GROQ_API_KEY.")
        if status == 404:
            return LLMConfigError(
                f"Groq does not offer model '{model}'{suffix}. "
                "Check LLM_MODEL_FAST / LLM_MODEL_SMART."
            )
        if status in RETRY_STATUSES:
            return LLMUnavailable(f"Groq is unavailable ({status}) after retries{suffix}.")
        return LLMError(f"Groq rejected the request ({status}){suffix}.")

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
        model = self._models[tier]
        body: dict[str, Any] = {
            "model": model.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "max_completion_tokens": max_tokens,
            "temperature": temperature,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self._api_key}"}
        started = time.monotonic()

        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as client:
            for attempt in range(1, self._max_attempts + 1):
                last = attempt == self._max_attempts
                wait = self._base_delay * 2 ** (attempt - 1)
                try:
                    response = await client.post(URL, json=body, headers=headers)
                except httpx.TransportError as exc:
                    kind = type(exc).__name__
                    logger.warning(
                        "llm call failed",
                        extra={"provider": NAME, "model": model.model, "attempt": attempt,
                               "error": kind},
                    )  # fmt: skip
                    if last:
                        raise LLMUnavailable(
                            f"Cannot reach Groq ({kind}) after {attempt} attempts."
                        ) from exc
                    await self._sleep(wait)
                    continue

                if response.status_code < 400:
                    return self._parse(response, model, tier, attempt, started)

                logger.warning(
                    "llm call rejected",
                    extra={"provider": NAME, "model": model.model, "attempt": attempt,
                           "status": response.status_code},
                )  # fmt: skip
                if response.status_code not in RETRY_STATUSES or last:
                    raise self._fail(response, model.model)
                hinted = _retry_after(response)
                await self._sleep(
                    min(hinted if hinted is not None else wait, MAX_RETRY_WAIT_SECONDS)
                )
        raise AssertionError("unreachable")

    def _parse(
        self, response: httpx.Response, model: TierModel, tier: Tier, attempts: int, started: float
    ) -> LLMResponse:
        try:
            data = response.json()
            choice = data["choices"][0]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("Groq returned a response without a reply.") from exc
        raw_usage = data.get("usage") or {}
        usage = Usage(
            input_tokens=int(raw_usage.get("prompt_tokens") or 0),
            output_tokens=int(raw_usage.get("completion_tokens") or 0),
        )
        latency_ms = int((time.monotonic() - started) * 1000)
        result = LLMResponse(
            text=(choice.get("message") or {}).get("content") or "",
            provider=NAME,
            model=str(data.get("model") or model.model),
            tier=tier,
            usage=usage,
            cost_usd=model.cost(usage),
            finish_reason=choice.get("finish_reason"),
            attempts=attempts,
            latency_ms=latency_ms,
            request_id=data.get("id") or response.headers.get("x-request-id"),
        )
        logger.info(
            "llm call",
            extra={"provider": NAME, "model": result.model, "tier": tier, "attempts": attempts,
                   "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                   "latency_ms": latency_ms, "finish_reason": result.finish_reason},
        )  # fmt: skip
        return result


def _factory(settings: Settings) -> GroqClient:
    key = settings.groq_api_key
    if key is None or not key.get_secret_value().strip():
        raise LLMConfigError(
            "LLM_PROVIDER=groq needs GROQ_API_KEY in backend/.env. See docs/LLM_SETUP.md."
        )
    return GroqClient(
        key.get_secret_value().strip(),
        tier_models(settings),
        timeout_seconds=settings.llm_timeout_seconds,
        max_attempts=settings.llm_max_attempts,
    )


register_llm_provider(NAME, _factory)
