"""Structured output (3B): typed, validated LLM replies with automatic repair.

    result = await run_structured(client, CompanySummary, messages, tier="fast")
    result.value          # a validated CompanySummary
    result.raw_outputs    # every raw reply, for debugging

How it works:

1. A system message asks for one JSON object matching the schema's JSON Schema, and the call uses
   the provider's JSON mode where it has one (``json_mode=True``).
2. The reply is parsed leniently (code fences and text around the object are ignored) and
   validated with Pydantic.
3. On failure the invalid reply and the exact validation errors are sent back, and the model is
   asked to correct it: at most ``MAX_REPAIRS`` (2) times, so at most 3 calls.
4. The model may decline with ``{"refusal": "<reason>"}``; that raises ``LLMRefused`` without
   repair attempts. A content-filter stop counts as a refusal too.

Errors: ``LLMOutputInvalid`` (still invalid after the repairs; carries every raw output and the
last errors) and ``LLMRefused``. Provider errors from 3A (``LLMUnavailable`` etc.) pass through.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from app.integrations.llm.base import (
    LLMClient,
    LLMError,
    LLMInvalidJSON,
    LLMResponse,
    Message,
    Tier,
    Usage,
)

T = TypeVar("T", bound=BaseModel)

MAX_REPAIRS = 2
MAX_ERRORS_SHOWN = 10
REFUSAL_KEY = "refusal"


class LLMOutputInvalid(LLMError):
    """The reply did not match the schema, even after the repair attempts."""

    def __init__(self, message: str, raw_outputs: list[str], errors: list[str]) -> None:
        super().__init__(message)
        self.raw_outputs = raw_outputs
        self.errors = errors


class LLMRefused(LLMError):
    """The model declined to answer."""

    def __init__(self, reason: str, raw_output: str) -> None:
        super().__init__(f"The model declined: {reason}")
        self.reason = reason
        self.raw_output = raw_output


@dataclass
class StructuredResult(Generic[T]):
    value: T
    attempts: int
    raw_outputs: list[str]
    responses: list[LLMResponse] = field(default_factory=list)

    @property
    def usage(self) -> Usage:
        return Usage(
            input_tokens=sum(r.usage.input_tokens for r in self.responses),
            output_tokens=sum(r.usage.output_tokens for r in self.responses),
        )

    @property
    def cost_usd(self) -> float | None:
        costs = [r.cost_usd for r in self.responses]
        if not costs or any(c is None for c in costs):
            return None
        return round(sum(c for c in costs if c is not None), 8)


def schema_instruction(schema: type[BaseModel]) -> str:
    return (
        "Reply with exactly one JSON object that matches this JSON Schema, and nothing else: "
        "no prose, no code fences.\n"
        f"{json.dumps(schema.model_json_schema(), separators=(',', ':'))}\n"
        f'If you cannot or must not answer, reply with {{"{REFUSAL_KEY}": "<short reason>"}} '
        "instead."
    )


def extract_json(text: str) -> str:
    """The JSON object in a reply: strips code fences and any text around the outermost braces."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    start, end = stripped.find("{"), stripped.rfind("}")
    if start != -1 and end > start:
        return stripped[start : end + 1]
    return stripped


def _format_errors(exc: ValidationError) -> list[str]:
    errors = []
    for error in exc.errors()[:MAX_ERRORS_SHOWN]:
        location = ".".join(str(part) for part in error["loc"]) or "(root)"
        errors.append(f"{location}: {error['msg']}")
    return errors


def _refusal(data: Any, schema: type[BaseModel]) -> str | None:
    if REFUSAL_KEY in schema.model_fields:
        return None  # the schema uses the key itself, so it is not a refusal signal
    if isinstance(data, dict) and set(data) == {REFUSAL_KEY}:
        return str(data[REFUSAL_KEY]) or "no reason given"
    return None


def _check(text: str, schema: type[T]) -> tuple[T | None, list[str], str | None]:
    """(value, errors, refusal). Exactly one of value, errors or refusal is set."""
    candidate = extract_json(text)
    if not candidate:
        return None, ["The reply was empty."], None
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        return None, [f"Not valid JSON: {exc.msg} at line {exc.lineno}, column {exc.colno}."], None
    reason = _refusal(data, schema)
    if reason is not None:
        return None, [], reason
    try:
        return schema.model_validate(data), [], None
    except ValidationError as exc:
        return None, _format_errors(exc), None


def repair_message(errors: list[str]) -> Message:
    listed = "\n".join(f"- {e}" for e in errors)
    return Message.user(
        "Your previous reply did not match the required JSON Schema:\n"
        f"{listed}\n"
        "Reply again with only the corrected JSON object."
    )


async def run_structured(
    client: LLMClient,
    schema: type[T],
    messages: Sequence[Message],
    *,
    tier: Tier = "fast",
    max_tokens: int = 2048,
    temperature: float = 0.0,
    max_repairs: int = MAX_REPAIRS,
) -> StructuredResult[T]:
    """Ask for a ``schema`` instance and return it validated, repairing invalid replies."""
    if not 0 <= max_repairs <= MAX_REPAIRS:
        raise ValueError(f"max_repairs must be between 0 and {MAX_REPAIRS}")
    conversation = [Message.system(schema_instruction(schema)), *messages]
    raw_outputs: list[str] = []
    responses: list[LLMResponse] = []
    errors: list[str] = []

    for attempt in range(1, max_repairs + 2):
        try:
            response = await client.generate(
                conversation,
                tier=tier,
                max_tokens=max_tokens,
                temperature=temperature,
                json_mode=True,
            )
        except LLMInvalidJSON as exc:
            text = exc.raw or ""
            raw_outputs.append(text)
            errors = ["The reply was not valid JSON."]
        else:
            responses.append(response)
            text = response.text
            raw_outputs.append(text)
            if response.finish_reason == "content_filter":
                raise LLMRefused("the provider's content filter stopped the reply", text)
            value, errors, refusal = _check(text, schema)
            if refusal is not None:
                raise LLMRefused(refusal, text)
            if value is not None:
                return StructuredResult(value, attempt, raw_outputs, responses)
            if response.finish_reason == "length":
                errors.append("The reply was cut off at max_tokens; keep it shorter.")

        if attempt <= max_repairs:
            conversation = [*conversation, Message.assistant(text), repair_message(errors)]

    raise LLMOutputInvalid(
        f"The reply did not match {schema.__name__} after {len(raw_outputs)} attempts: "
        + "; ".join(errors),
        raw_outputs,
        errors,
    )
