"""LLM provider layer (3A): fake, Groq on a mocked transport, registry and config."""

import json
import logging

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import get_settings
from app.integrations.llm import (
    LLMClient,
    LLMConfigError,
    LLMError,
    LLMUnavailable,
    Message,
    available_llm_providers,
    get_llm_client,
)
from app.integrations.llm.base import TierModel
from app.integrations.llm.fake import FakeLLMClient
from app.integrations.llm.groq import URL, GroqClient

KEY = "gsk_test_secret_key_123"
MODELS = {
    "fast": TierModel("openai/gpt-oss-20b", 0.17, 0.36),
    "smart": TierModel("openai/gpt-oss-120b", 0.33, 0.71),
}
HELLO = [Message.system("Be brief."), Message.user("Say hello.")]


def completion(text="Hello!", prompt=12, completion_tokens=3, finish="stop", model=None):
    return {
        "id": "chatcmpl-1",
        "model": model or "openai/gpt-oss-20b",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                     "finish_reason": finish}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion_tokens},
    }  # fmt: skip


class FakeGroq:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json=item)

    def bodies(self):
        return [json.loads(r.content) for r in self.requests]


def groq(server, **options):
    sleeps: list[float] = []

    async def no_sleep(seconds):
        sleeps.append(seconds)

    client = GroqClient(
        KEY, MODELS, transport=httpx.MockTransport(server), sleep=no_sleep, **options
    )
    client.sleeps = sleeps  # type: ignore[attr-defined]
    return client


# --- Fake -------------------------------------------------------------------------------------


async def test_fake_returns_scripted_text_in_order():
    fake = FakeLLMClient(["first", "second"])
    first = await fake.generate(HELLO)
    second = await fake.generate(HELLO, tier="smart")
    assert (first.text, second.text) == ("first", "second")
    assert (first.tier, second.tier) == ("fast", "smart")
    assert first.provider == "fake" and first.cost_usd == 0
    assert first.usage.input_tokens == 4 and first.usage.output_tokens == 1
    assert [c.tier for c in fake.calls] == ["fast", "smart"]


async def test_fake_can_raise_and_compute_and_defaults_to_echo():
    fake = FakeLLMClient(
        [LLMUnavailable("scripted outage"), lambda messages: messages[-1].content.upper()]
    )
    with pytest.raises(LLMUnavailable, match="scripted outage"):
        await fake.generate(HELLO)
    assert (await fake.generate(HELLO)).text == "SAY HELLO."
    assert (await fake.generate(HELLO)).text == "fake reply: Say hello."


async def test_fake_honours_max_tokens_and_validates():
    reply = await FakeLLMClient(["one two three four"]).generate(HELLO, max_tokens=2)
    assert reply.text == "one two" and reply.finish_reason == "length"
    with pytest.raises(LLMError):
        await FakeLLMClient().generate([])
    with pytest.raises(LLMError):
        await FakeLLMClient().generate(HELLO, temperature=3)


# --- Groq -------------------------------------------------------------------------------------


async def test_groq_request_and_response_mapping():
    server = FakeGroq(completion())
    reply = await groq(server).generate(HELLO, max_tokens=50, temperature=0)

    (request,) = server.requests
    assert str(request.url) == URL
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert server.bodies()[0] == {
        "model": "openai/gpt-oss-20b",
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "Say hello."},
        ],
        "max_completion_tokens": 50,
        "temperature": 0,
    }
    assert reply.text == "Hello!"
    assert (reply.usage.input_tokens, reply.usage.output_tokens) == (12, 3)
    assert reply.cost_usd == pytest.approx((12 * 0.17 + 3 * 0.36) / 1_000_000)
    assert (reply.provider, reply.model, reply.tier) == ("groq", "openai/gpt-oss-20b", "fast")
    assert reply.finish_reason == "stop" and reply.attempts == 1
    assert reply.request_id == "chatcmpl-1"


async def test_smart_tier_uses_the_smart_model():
    server = FakeGroq(completion(model="openai/gpt-oss-120b"))
    reply = await groq(server).generate(HELLO, tier="smart")
    assert server.bodies()[0]["model"] == "openai/gpt-oss-120b"
    assert reply.cost_usd == pytest.approx((12 * 0.33 + 3 * 0.71) / 1_000_000)


async def test_simulated_429_retries_then_succeeds():
    server = FakeGroq(
        httpx.Response(429, headers={"retry-after": "2"}, json={"error": {"message": "slow"}}),
        httpx.Response(503),
        completion(),
    )
    client = groq(server)
    reply = await client.generate(HELLO)
    assert reply.text == "Hello!" and reply.attempts == 3
    assert client.sleeps == [2.0, 2.0]  # the retry-after hint, then backoff 1s * 2


async def test_retry_after_is_capped_and_transport_errors_retry():
    server = FakeGroq(
        httpx.Response(429, headers={"retry-after": "3600"}),
        httpx.ReadTimeout("slow"),
        completion(),
    )
    client = groq(server)
    await client.generate(HELLO)
    assert client.sleeps == [30.0, 2.0]


async def test_gives_up_after_max_attempts():
    server = FakeGroq(httpx.Response(500), httpx.Response(502))
    with pytest.raises(LLMUnavailable, match="502"):
        await groq(server, max_attempts=2).generate(HELLO)
    server = FakeGroq(httpx.ConnectError("down"), httpx.ConnectError("down"))
    with pytest.raises(LLMUnavailable, match="Cannot reach Groq"):
        await groq(server, max_attempts=2).generate(HELLO)


@pytest.mark.parametrize(
    ("status", "error", "text"),
    [
        (401, LLMConfigError, "GROQ_API_KEY"),
        (404, LLMConfigError, "LLM_MODEL_FAST"),
        (400, LLMError, "context too long"),
    ],
)
async def test_client_errors_are_not_retried(status, error, text):
    server = FakeGroq(httpx.Response(status, json={"error": {"message": "context too long"}}))
    with pytest.raises(error, match=text):
        await groq(server).generate(HELLO)
    assert len(server.requests) == 1


async def test_empty_content_and_missing_usage_are_tolerated():
    data = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
    reply = await groq(FakeGroq(data)).generate(HELLO)
    assert reply.text == "" and reply.finish_reason == "length"
    assert reply.usage.total_tokens == 0
    with pytest.raises(LLMError, match="without a reply"):
        await groq(FakeGroq({"choices": []})).generate(HELLO)


async def test_unknown_price_gives_no_cost():
    client = GroqClient(
        KEY,
        {"fast": TierModel("other-model", None, None), "smart": MODELS["smart"]},
        transport=httpx.MockTransport(FakeGroq(completion())),
    )
    assert (await client.generate(HELLO)).cost_usd is None


async def test_api_key_never_appears_in_logs_or_errors(caplog):
    caplog.set_level(logging.DEBUG)
    server = FakeGroq(
        httpx.Response(429),
        completion(),
        httpx.Response(401, json={"error": {"message": "Invalid API Key"}}),
    )
    client = groq(server)
    await client.generate(HELLO)
    with pytest.raises(LLMConfigError) as info:
        await client.generate(HELLO)

    logged = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "llm call" in logged
    assert KEY not in logged and KEY not in str(info.value)
    assert "Say hello." not in logged  # prompts are not logged either


# --- Registry and config ----------------------------------------------------------------------


def test_provider_comes_from_config_only():
    settings = get_settings().model_copy(update={"llm_provider": "fake"})
    client = get_llm_client(settings)
    # Clients come wrapped in a circuit breaker (15D).
    assert isinstance(client.wrapped, FakeLLMClient) and isinstance(client, LLMClient)
    assert client.models["fast"].model == f"fake:{settings.llm_model_fast}"

    groq_settings = settings.model_copy(
        update={
            "llm_provider": "GROQ",
            "groq_api_key": SecretStr(f" {KEY} "),
            "llm_model_fast": "llama-3.1-8b-instant",
            "llm_max_attempts": 5,
        }
    )
    real = get_llm_client(groq_settings)
    assert isinstance(real.wrapped, GroqClient)
    assert real._api_key == KEY
    assert real._models["fast"].model == "llama-3.1-8b-instant"
    assert real._max_attempts == 5
    assert {"fake", "groq"} <= set(available_llm_providers())


def test_config_errors_are_clear():
    settings = get_settings()
    with pytest.raises(LLMConfigError, match="LLM_PROVIDER"):
        get_llm_client(settings.model_copy(update={"llm_provider": "nope"}))
    with pytest.raises(LLMConfigError, match="GROQ_API_KEY"):
        get_llm_client(settings.model_copy(update={"llm_provider": "groq", "groq_api_key": None}))
