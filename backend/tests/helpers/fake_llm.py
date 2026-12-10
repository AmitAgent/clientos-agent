"""LLM doubles for agent tests and evals (3F).

Two ways to stand in for a real model, both offline and deterministic:

* **Scripted**: ``scripted("reply 1", "reply 2")`` is a ``FakeLLMClient`` that returns the given
  replies in order (an item may also be an exception or a callable). Use it to test agent logic:
  repairs, refusals, errors.
* **Replay**: ``ReplayLLMClient.replay(path)`` answers from a cassette, a JSON file of real requests
  and replies recorded once with ``ReplayLLMClient.record(path, real_client)``. Use it to pin how an
  agent behaves on real model output without calling the model in CI.

A request is looked up by a hash of its messages, tier, max_tokens, temperature and json_mode, so
any change to a prompt makes replay fail with ``CassetteMiss`` until it is re-recorded. Identical
requests replay their recordings in order. Provider errors (``LLMError`` subclasses) are recorded
and replayed too. Cassettes hold prompts and replies only, never keys. Record from fixture data.

In pytest, use the ``llm_cassette`` fixture: ``pytest --record`` records with the provider in
``LLM_PROVIDER``; without it, tests replay. See docs/ARCHITECTURE.md ("Agent test harness").
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from app.integrations.llm.base import (
    LLMClient,
    LLMConfigError,
    LLMError,
    LLMInvalidJSON,
    LLMResponse,
    LLMUnavailable,
    Message,
    Tier,
)
from app.integrations.llm.fake import FakeLLMClient, ScriptItem

CASSETTE_VERSION = 1
Mode = Literal["replay", "record"]
_ERRORS: dict[str, type[LLMError]] = {
    cls.__name__: cls for cls in (LLMError, LLMConfigError, LLMUnavailable, LLMInvalidJSON)
}


def scripted(*replies: ScriptItem) -> FakeLLMClient:
    """A fake that returns ``replies`` in order, then echoes."""
    return FakeLLMClient(list(replies))


class CassetteMiss(LLMError):
    """Replay found no recording for a request: the prompt or parameters changed."""


def request_record(
    messages: Sequence[Message], tier: Tier, max_tokens: int, temperature: float, json_mode: bool
) -> dict[str, Any]:
    return {
        "messages": [m.model_dump() for m in messages],
        "tier": tier,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "json_mode": json_mode,
    }


def request_key(request: dict[str, Any]) -> str:
    canonical = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _error_record(exc: LLMError) -> dict[str, Any]:
    record: dict[str, Any] = {"type": type(exc).__name__, "message": str(exc)}
    if isinstance(exc, LLMInvalidJSON):
        record["raw"] = exc.raw
    return record


def _raise_recorded(record: dict[str, Any]) -> None:
    cls = _ERRORS.get(record["type"], LLMError)
    if cls is LLMInvalidJSON:
        raise LLMInvalidJSON(record["message"], raw=record.get("raw"))
    raise cls(record["message"])


class ReplayLLMClient:
    def __init__(self, path: Path, mode: Mode, inner: LLMClient | None = None) -> None:
        if mode == "record" and inner is None:
            raise ValueError("record mode needs a real client to record from")
        self.path = path
        self.mode = mode
        self.inner = inner
        self.name = inner.name if inner is not None else "replay"
        self.interactions: list[dict[str, Any]] = []
        self._served: dict[str, int] = defaultdict(int)
        if mode == "replay":
            if not path.is_file():
                raise CassetteMiss(
                    f"No cassette at {path}. Record it once with a real provider: "
                    "pytest --record (or make eval p=<provider> record=1)."
                )
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("version") != CASSETTE_VERSION:
                raise CassetteMiss(f"{path}: unsupported cassette version {data.get('version')}.")
            self.interactions = data["interactions"]

    @classmethod
    def replay(cls, path: Path) -> ReplayLLMClient:
        return cls(path, "replay")

    @classmethod
    def record(cls, path: Path, inner: LLMClient) -> ReplayLLMClient:
        """Starts an empty cassette; ``save()`` replaces the file."""
        return cls(path, "record", inner)

    async def generate(
        self,
        messages: Sequence[Message],
        *,
        tier: Tier = "fast",
        max_tokens: int = 1024,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        request = request_record(messages, tier, max_tokens, temperature, json_mode)
        key = request_key(request)
        if self.mode == "record":
            return await self._record(key, request)
        return self._replay(key)

    async def _record(self, key: str, request: dict[str, Any]) -> LLMResponse:
        assert self.inner is not None
        entry: dict[str, Any] = {"key": key, "request": request}
        self.interactions.append(entry)
        try:
            response = await self.inner.generate(
                [Message(**m) for m in request["messages"]],
                tier=request["tier"],
                max_tokens=request["max_tokens"],
                temperature=request["temperature"],
                json_mode=request["json_mode"],
            )
        except LLMError as exc:
            entry["error"] = _error_record(exc)
            raise
        entry["response"] = response.model_dump(mode="json")
        return response

    def _replay(self, key: str) -> LLMResponse:
        matches = [i for i in self.interactions if i["key"] == key]
        index = self._served[key]
        if index >= len(matches):
            more = " more times than recorded" if matches else ""
            raise CassetteMiss(
                f"No recorded reply for this request{more} in {self.path}. The prompt or its "
                "parameters changed; re-record with a real provider (pytest --record)."
            )
        self._served[key] += 1
        entry = matches[index]
        if "error" in entry:
            _raise_recorded(entry["error"])
        return LLMResponse.model_validate(entry["response"])

    def save(self) -> None:
        if self.mode != "record":
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": CASSETTE_VERSION, "interactions": self.interactions}
        text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True)
        self.path.write_text(text + "\n", encoding="utf-8")
