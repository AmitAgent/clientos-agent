"""Lead qualification agent (12A, prompt ``conversation_qualify`` v1): for a message no rule
escalated, does the owner need to step in? The prompt tells the model to escalate when in doubt;
the service escalates too when the model fails."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "conversation.qualify"
PROMPT = ("conversation_qualify", 1)


class QualifyOutput(BaseModel):
    escalate: bool
    trigger: str | None = None
    urgency: str = Field(default="normal", pattern="^(low|normal|high)$")
    reason: str = Field(default="", max_length=300)


@dataclass
class QualifyResult:
    output: QualifyOutput
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


async def qualify(
    llm: LLMClient,
    *,
    message: str,
    label: str,
    summary: str | None,
    triggers: list[tuple[str, str]],
    tier: Tier = "fast",
) -> QualifyResult:
    rendered = get_prompt(*PROMPT).render(
        message=message[:3000], label=label, summary=summary or "", triggers=triggers
    )
    structured = await run_structured(
        llm, QualifyOutput, rendered.messages(), tier=tier, max_tokens=300
    )
    return QualifyResult(structured.value, structured.attempts, structured.usage)
