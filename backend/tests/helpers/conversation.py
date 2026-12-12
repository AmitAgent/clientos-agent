"""Doubles for conversation intelligence tests (11B-11F, 12A-12C): a fake LLM that answers the
classifier, the summary agent and the reply agent by prompt, from per-test replies."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from app.integrations.llm.fake import FakeLLMClient
from tests.helpers.builder import agent_of

Reply = dict[str, Any] | Callable[[str], dict[str, Any]]


def last_user(messages) -> str:
    return next(m.content for m in reversed(messages) if m.role == "user")


def reply_text(prompt: str) -> str:
    """The message being classified or answered (between the last triple quotes)."""
    found = re.findall(r'"""\n(.*?)\n"""', prompt, re.DOTALL)
    return found[-1] if found else prompt


def label(name: str, confidence: float = 0.9, evidence: str | None = None, **extra) -> Reply:
    """A classifier answer; the evidence defaults to the whole message."""

    def answer(text: str) -> dict[str, Any]:
        return {
            "label": name,
            "confidence": confidence,
            "evidence": text if evidence is None else evidence,
            "objection": extra.get("objection"),
            "language": extra.get("language", "en"),
            "reason": extra.get("reason", "test"),
        }

    return answer


def conversation_llm(
    classify: Reply | None = None,
    reply: Reply | None = None,
    summary: Reply | None = None,
    calls: int = 30,
    qualify: Reply | None = None,
    handover: Reply | None = None,
) -> FakeLLMClient:
    def answer(messages) -> str:
        agent = agent_of(messages)
        prompt = last_user(messages)
        chosen = {
            "classify": classify or label("question"),
            "reply": reply
            or {"answerable": False, "answer": "", "sources": [], "handover_reason": "unknown"},
            "summary": summary or {"summary": "They wrote to us."},
            "qualify": qualify
            or {"escalate": False, "trigger": None, "urgency": "low", "reason": "routine"},
            "handover": handover
            or {"summary": "They are interested.", "next_action": "Call them back."},
        }.get(agent or "", {})
        value = chosen(reply_text(prompt)) if callable(chosen) else chosen
        return json.dumps(value)

    return FakeLLMClient([answer] * calls)
