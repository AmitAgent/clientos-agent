"""Response generation agent (11E): draft a grounded reply, never guess.

The model sees the conversation context (11D) and numbered sources: the approved proposal's
summary and knowledge retrieved from approved documents (5C). It either answers from those
sources (and must cite at least one) or says it cannot, with a reason; then a person answers
(a handover flag, never a guess). Prompt ``conversation_reply`` v1.

Fixed text the model does not write: the greeting, the signature and, when the person asks whether
they are talking to a bot, the AI disclosure, in English or Hindi.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "conversation.respond"
PROMPT = ("conversation_reply", 1)
MAX_SOURCE_CHARS = 1200

ASKS_IF_AI = re.compile(
    r"\b(are you|is this|am i (talking|chatting|speaking) (to|with))\s+(a |an )?"
    r"(bot|robot|ai|machine|computer|human|real person|automated)\b"
    r"|\b(kya (aap|ye|yeh) (bot|robot|ai|insaan|machine))\b"
    r"|क्या (आप|यह) (बॉट|रोबोट|इंसान|मशीन|एआई)",
    re.IGNORECASE,
)

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "greeting": "Dear {name},",
        "greeting_none": "Hello,",
        "sign_off": "Regards,",
        "disclosure": "To be open with you: this reply was drafted by an AI assistant for "
        "{company} and checked by {sender} before it was sent.",
    },
    "hi": {
        "greeting": "नमस्ते {name} जी,",
        "greeting_none": "नमस्ते,",
        "sign_off": "सादर,",
        "disclosure": "स्पष्ट रूप से बता दें: यह जवाब {company} के एआई सहायक ने तैयार किया है और "
        "भेजने से पहले {sender} ने इसे जाँचा है।",
    },
}


def asks_if_ai(text: str) -> bool:
    return bool(ASKS_IF_AI.search(text or ""))


@dataclass
class Source:
    n: int
    kind: str  # proposal, knowledge, objection
    title: str
    text: str
    ref: str | None = None  # chunk id


class ReplyOutput(BaseModel):
    answerable: bool
    answer: str = Field(default="", max_length=1500)
    sources: list[int] = Field(default_factory=list, max_length=10)
    handover_reason: str = Field(default="", max_length=300)


@dataclass
class ReplyResult:
    answerable: bool
    answer: str
    sources: list[Source]
    handover_reason: str | None
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


async def answer(
    llm: LLMClient,
    *,
    organization: str,
    language: str,
    summary: str | None,
    memory: list[str],
    messages: list[tuple[str, str]],
    sources: list[Source],
    question: str,
    tier: Tier = "smart",
) -> ReplyResult:
    rendered = get_prompt(*PROMPT).render(
        organization=organization,
        language="Hindi (Devanagari script)" if language == "hi" else "English",
        summary=summary or "",
        memory=memory[:30],
        messages=[{"who": who, "text": " ".join(text.split())[:800]} for who, text in messages],
        sources=[
            {"n": s.n, "title": s.title, "text": " ".join(s.text.split())[:MAX_SOURCE_CHARS]}
            for s in sources
        ],
        question=question[:2000],
    )
    structured = await run_structured(
        llm, ReplyOutput, rendered.messages(), tier=tier, max_tokens=900
    )
    output = structured.value
    by_n = {s.n: s for s in sources}
    used = [by_n[n] for n in dict.fromkeys(output.sources) if n in by_n]
    text = output.answer.strip()
    ok = output.answerable and bool(text) and bool(used)
    reason = None
    if not ok:
        reason = output.handover_reason.strip() or (
            "The model cited no source." if output.answerable else "Not answerable from sources."
        )
    return ReplyResult(
        answerable=ok,
        answer=text if ok else "",
        sources=used if ok else [],
        handover_reason=reason,
        attempts=structured.attempts,
        usage=structured.usage,
    )


def compose(
    body: str,
    *,
    language: str,
    recipient: str | None,
    sender: str,
    company: str,
    disclose: bool,
) -> str:
    t = TEXT.get(language, TEXT["en"])
    greeting = (
        t["greeting"].format(name=recipient.strip())
        if recipient and recipient.strip()
        else t["greeting_none"]
    )
    parts = [greeting]
    if disclose:
        parts.append(t["disclosure"].format(company=company, sender=sender))
    parts.append(body.strip())
    parts.append("\n".join(x for x in (t["sign_off"], sender, company) if x))
    return "\n\n".join(parts)


__all__ = [
    "AGENT",
    "PROMPT",
    "ReplyOutput",
    "ReplyResult",
    "Source",
    "answer",
    "asks_if_ai",
    "compose",
]
