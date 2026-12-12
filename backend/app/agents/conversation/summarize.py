"""Conversation summary agent (11D, prompt ``conversation_summary`` v1): rewrites the rolling
summary and lists new requirements, objections and contact preferences, each tied to the message
that states it. The service merges the lists (``services/conversation_memory.py``); the model can
add items but never remove one."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "conversation.summarize"
PROMPT = ("conversation_summary", 1)
MAX_MESSAGE_CHARS = 1200


class Item(BaseModel):
    text: str = Field(min_length=2, max_length=300)
    message: int = Field(ge=1, description="the number of the message that says it")


class SummaryOutput(BaseModel):
    summary: str = Field(min_length=1, max_length=1500)
    requirements: list[Item] = Field(default_factory=list, max_length=20)
    objections: list[Item] = Field(default_factory=list, max_length=20)
    preferences: list[Item] = Field(default_factory=list, max_length=20)


@dataclass
class SummaryMessage:
    n: int
    who: str  # us, them
    channel: str
    when: str
    text: str


@dataclass
class SummaryResult:
    output: SummaryOutput
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


async def summarize(
    llm: LLMClient,
    *,
    organization: str,
    previous_summary: str | None,
    known: list[str],
    messages: list[SummaryMessage],
    tier: Tier = "fast",
) -> SummaryResult:
    rendered = get_prompt(*PROMPT).render(
        organization=organization,
        previous_summary=previous_summary or "",
        known=known[:60],
        messages=[
            {
                "n": m.n,
                "who": m.who,
                "channel": m.channel,
                "when": m.when,
                "text": " ".join(m.text.split())[:MAX_MESSAGE_CHARS],
            }
            for m in messages
        ],
    )
    structured = await run_structured(
        llm, SummaryOutput, rendered.messages(), tier=tier, max_tokens=900
    )
    return SummaryResult(structured.value, structured.attempts, structured.usage)
