"""Structured output (3B) with scripted replies: parsing, repair, retry cap, refusals."""

import json

import httpx
import pytest
from pydantic import BaseModel, Field

from app.integrations.llm import LLMUnavailable, Message
from app.integrations.llm.base import LLMInvalidJSON, TierModel
from app.integrations.llm.fake import FakeLLMClient
from app.integrations.llm.groq import GroqClient
from app.integrations.llm.structured import (
    MAX_REPAIRS,
    LLMOutputInvalid,
    LLMRefused,
    extract_json,
    run_structured,
)


class Company(BaseModel):
    name: str
    employees: int = Field(ge=0)
    industries: list[str]


PROMPT = [Message.user("Describe Sunrise Public School.")]
VALID = '{"name": "Sunrise Public School", "employees": 40, "industries": ["Education"]}'


async def test_valid_reply_on_the_first_attempt():
    fake = FakeLLMClient([VALID])
    result = await run_structured(fake, Company, PROMPT)

    assert result.value == Company(
        name="Sunrise Public School", employees=40, industries=["Education"]
    )
    assert result.attempts == 1 and result.raw_outputs == [VALID]
    (call,) = fake.calls
    assert call.json_mode is True and call.temperature == 0
    assert call.messages[0].role == "system" and '"employees"' in call.messages[0].content
    assert call.messages[1:] == PROMPT


async def test_malformed_then_valid_succeeds_on_attempt_2():
    fake = FakeLLMClient(['{"name": "Sunrise", "employees": 40,', VALID])
    result = await run_structured(fake, Company, PROMPT)

    assert result.attempts == 2
    assert result.raw_outputs == ['{"name": "Sunrise", "employees": 40,', VALID]
    repair = fake.calls[1].messages
    assert repair[-2] == Message.assistant('{"name": "Sunrise", "employees": 40,')
    assert repair[-1].role == "user" and "Not valid JSON" in repair[-1].content


async def test_validation_errors_are_fed_back_precisely():
    wrong = '{"name": "Sunrise", "employees": -3}'
    fake = FakeLLMClient([wrong, VALID])
    await run_structured(fake, Company, PROMPT)
    feedback = fake.calls[1].messages[-1].content
    assert "employees: Input should be greater than or equal to 0" in feedback
    assert "industries: Field required" in feedback


async def test_persistently_invalid_output_raises_after_the_cap():
    fake = FakeLLMClient(["nope", "still nope", '{"name": 1}', VALID])
    with pytest.raises(LLMOutputInvalid) as info:
        await run_structured(fake, Company, PROMPT)

    assert len(fake.calls) == 1 + MAX_REPAIRS == 3  # the fourth (valid) reply is never requested
    assert info.value.raw_outputs == ["nope", "still nope", '{"name": 1}']
    assert any("employees" in e for e in info.value.errors)
    assert "after 3 attempts" in str(info.value)


async def test_retry_cap_cannot_be_raised_and_can_be_lowered():
    with pytest.raises(ValueError):
        await run_structured(FakeLLMClient(), Company, PROMPT, max_repairs=3)
    fake = FakeLLMClient(["bad"])
    with pytest.raises(LLMOutputInvalid):
        await run_structured(fake, Company, PROMPT, max_repairs=0)
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "reply",
    [
        f"```json\n{VALID}\n```",
        f"```\n{VALID}\n```",
        f"Sure! Here it is:\n{VALID}\nHope that helps.",
    ],
)
async def test_fences_and_chatter_are_tolerated(reply):
    result = await run_structured(FakeLLMClient([reply]), Company, PROMPT)
    assert result.value.name == "Sunrise Public School" and result.attempts == 1


def test_extract_json():
    assert extract_json("  {}  ") == "{}"
    assert extract_json("no braces") == "no braces"


async def test_refusal_is_reported_without_repairs():
    fake = FakeLLMClient(['{"refusal": "I cannot share personal data."}', VALID])
    with pytest.raises(LLMRefused) as info:
        await run_structured(fake, Company, PROMPT)
    assert info.value.reason == "I cannot share personal data."
    assert info.value.raw_output.startswith('{"refusal"')
    assert len(fake.calls) == 1


async def test_a_schema_with_its_own_refusal_field_is_not_a_refusal():
    class Decision(BaseModel):
        refusal: str

    result = await run_structured(FakeLLMClient(['{"refusal": "none"}']), Decision, PROMPT)
    assert result.value.refusal == "none"


async def test_truncated_reply_asks_for_a_shorter_answer():
    # The fake counts one token per word: VALID is 8 words, the first reply 9, so it gets cut.
    longer = '{"name": "Sunrise Public School", "employees": 40, "industries": ["A", "B"]}'
    fake = FakeLLMClient([longer, VALID])
    result = await run_structured(fake, Company, PROMPT, max_tokens=8)
    assert result.attempts == 2
    assert "cut off at max_tokens" in fake.calls[1].messages[-1].content


async def test_usage_and_cost_add_up_across_attempts():
    result = await run_structured(FakeLLMClient(["bad", VALID]), Company, PROMPT)
    assert len(result.responses) == 2
    assert result.usage.total_tokens == sum(r.usage.total_tokens for r in result.responses)
    assert result.cost_usd == 0


async def test_provider_errors_pass_through():
    with pytest.raises(LLMUnavailable):
        await run_structured(FakeLLMClient([LLMUnavailable("down")]), Company, PROMPT)


async def test_provider_json_rejection_is_repaired():
    fake = FakeLLMClient([LLMInvalidJSON("rejected", raw='{"name": '), VALID])
    result = await run_structured(fake, Company, PROMPT)
    assert result.attempts == 2
    assert result.raw_outputs == ['{"name": ', VALID]
    assert fake.calls[1].messages[-2] == Message.assistant('{"name": ')


async def test_groq_json_mode_end_to_end():
    """Groq gets response_format, its json_validate_failed 400 is repaired, then it succeeds."""
    bodies = []
    replies = iter(
        [
            httpx.Response(
                400,
                json={
                    "error": {
                        "message": "Failed to generate JSON",
                        "code": "json_validate_failed",
                        "failed_generation": '{"name": "Sunrise"',
                    }
                },
            ),  # fmt: skip
            httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": VALID}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                },
            ),  # fmt: skip
        ]
    )

    def server(request):
        bodies.append(json.loads(request.content))
        return next(replies)

    client = GroqClient(
        "key",
        {"fast": TierModel("m", 0.17, 0.36), "smart": TierModel("m2", 0.33, 0.71)},
        transport=httpx.MockTransport(server),
    )
    result = await run_structured(client, Company, PROMPT)
    assert result.value.employees == 40 and result.attempts == 2
    assert all(b["response_format"] == {"type": "json_object"} for b in bodies)
    assert bodies[1]["messages"][-2] == {"role": "assistant", "content": '{"name": "Sunrise"'}
    assert result.cost_usd == pytest.approx((100 * 0.17 + 20 * 0.36) / 1_000_000)
