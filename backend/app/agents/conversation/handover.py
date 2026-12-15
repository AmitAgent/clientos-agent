"""Handover agent (12C, prompt ``conversation_handover`` v1): the short briefing at the top of a
handover packet. Everything else in the packet is assembled from stored facts
(``services/handover.py``); the model only writes the summary and the suggested next action."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "conversation.handover"
PROMPT = ("conversation_handover", 1)


class HandoverOutput(BaseModel):
    summary: str = Field(min_length=1, max_length=1500)
    next_action: str = Field(min_length=1, max_length=400)


@dataclass
class HandoverResult:
    output: HandoverOutput
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


async def brief(
    llm: LLMClient,
    *,
    organization: str,
    trigger: str,
    facts: str,
    transcript: str,
    tier: Tier = "fast",
) -> HandoverResult:
    rendered = get_prompt(*PROMPT).render(
        organization=organization, trigger=trigger, facts=facts, transcript=transcript
    )
    structured = await run_structured(
        llm, HandoverOutput, rendered.messages(), tier=tier, max_tokens=600
    )
    return HandoverResult(structured.value, structured.attempts, structured.usage)
