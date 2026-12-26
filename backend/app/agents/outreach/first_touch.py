"""Outreach message agent (8E): a personalized first-touch email or WhatsApp message.

The model writes three short parts: an opening that may cite *facts* by number, a line on how we
could help, and one question. Everything else is fixed text the model cannot change: the greeting,
the sender's identity (name, company, contact) and the opt-out line, in English or Hindi.

Facts and hypotheses are kept apart. Only ``sourced`` or ``confirmed`` claims are offered as facts
the message may state. Hypotheses (workflows we have not confirmed, industry pain points) are
offered only as topics to *ask* about; the guardrail linter (6J) flags any sentence that states
one without hedging, and the service runs it on every draft.

Post-checks: cited fact numbers that do not exist are dropped; any question in the opening or the
value line is removed, so the message asks exactly one question, which ends in "?"; when the text
is longer than the channel allows (``OUTREACH_*_MAX_CHARS``), sentences are dropped from the value
line, then from the opening (its first sentence is kept); if it still does not fit, the draft fails.
Prompt ``outreach_first_touch`` v1.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from app.agents.builder.common import ContextClaim
from app.agents.org_research.extract import OrgBrief, where
from app.core.prompts import RenderedPrompt, get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "outreach.first_touch"
PROMPT = ("outreach_first_touch", 1)
PRODUCT_PROMPT = ("outreach_product_intro", 1)
FACT_STATUSES = frozenset({"sourced", "confirmed"})
MAX_FACTS = 20
MAX_TOPICS = 12
Channel = Literal["email", "whatsapp", "sms", "form", "linkedin"]
Language = Literal["en", "hi"]

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "greeting": "Dear {name},",
        "greeting_team": "Hello {org} team,",
        "sign_off": "Regards,",
        "opt_out_email": 'If you would rather not hear from us, reply "unsubscribe" and we will '
        "not contact you again.",
        "opt_out_short": "Reply STOP if you would rather not hear from us.",
    },
    "hi": {
        "greeting": "नमस्ते {name} जी,",
        "greeting_team": "नमस्ते {org} टीम,",
        "sign_off": "सादर,",
        "opt_out_email": 'अगर आप हमसे संदेश नहीं चाहते, तो "unsubscribe" लिखकर जवाब दें, हम आपसे '
        "फिर संपर्क नहीं करेंगे।",
        "opt_out_short": "संदेश नहीं चाहते तो STOP लिखकर जवाब दें।",
    },
}


@dataclass(frozen=True)
class Sender:
    """Who the message is from; shown as written, never generated."""

    name: str
    company: str
    contact: str | None = None  # a phone number, email or website line


@dataclass
class OutreachContext:
    org: OrgBrief
    sender: Sender
    channel: Channel
    language: Language = "en"
    recipient_name: str | None = None
    recipient_role: str | None = None
    industry: str | None = None
    claims: list[ContextClaim] = field(default_factory=list)
    # Things we believe but have not confirmed: ask about them, never state them.
    hypotheses: list[str] = field(default_factory=list)
    # What we can build, from approved capability knowledge (5C) or an accepted opportunity.
    offer: list[str] = field(default_factory=list)
    # Set for a campaign that introduces an existing product (services.products).
    product: str | None = None
    status_line: str | None = None

    def prompt(self) -> tuple[str, int]:
        return PRODUCT_PROMPT if self.product else PROMPT

    def facts(self) -> list[ContextClaim]:
        return [c for c in self.claims if c.status in FACT_STATUSES][:MAX_FACTS]


class FirstTouchOutput(BaseModel):
    subject: str = Field(
        default="", max_length=120, description="email subject, plain, no hype; empty otherwise"
    )
    opening: str = Field(
        min_length=1, max_length=600, description="1-2 sentences on something specific we know"
    )
    value: str = Field(min_length=1, max_length=600, description="1-2 sentences on how we help")
    question: str = Field(min_length=3, max_length=300, description="one concise question")
    facts_used: list[int] = Field(default_factory=list, max_length=10)


@dataclass
class FirstTouchDraft:
    channel: str
    language: str
    subject: str | None
    body: str
    question: str
    facts: list[ContextClaim]
    # Sections for the linter, and the hypotheses it must not see stated as fact.
    sections: list[tuple[str, str]]
    unconfirmed: list[str]
    trimmed: bool = False
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


SENTENCE = re.compile(r"[^.!?।]+[.!?।]*")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE.findall(text or "") if s.strip()]


def without_questions(text: str) -> str:
    return " ".join(s for s in sentences(text) if not s.endswith("?"))


def one_question(text: str) -> str:
    """The first question in the text (the model may write two); always ends in "?"."""
    parts = sentences(text)
    asked = [s for s in parts if s.endswith("?")]
    question = asked[0] if asked else (parts[0] if parts else text.strip())
    question = question.rstrip(".!। ")
    return question if question.endswith("?") else question + "?"


def limits(channel: str, email_max: int, short_max: int) -> int:
    return email_max if channel in ("email", "form") else short_max


def render(ctx: OutreachContext) -> RenderedPrompt:
    extra = {"product": ctx.product} if ctx.product else {}
    return get_prompt(*ctx.prompt()).render(
        **extra,
        organization={
            "name": ctx.org.name,
            "where": where(ctx.org),
            "industry": ctx.industry or "unknown",
        },
        recipient={"name": ctx.recipient_name or "", "role": ctx.recipient_role or ""},
        channel=ctx.channel,
        language="Hindi (Devanagari script)" if ctx.language == "hi" else "English",
        facts=[{"n": n, "text": c.text} for n, c in enumerate(ctx.facts(), start=1)],
        hypotheses=ctx.hypotheses[:MAX_TOPICS],
        offer=ctx.offer[:6],
        sender={"name": ctx.sender.name, "company": ctx.sender.company},
    )


def compose(output: FirstTouchOutput, ctx: OutreachContext, *, max_chars: int) -> FirstTouchDraft:
    t = TEXT[ctx.language]
    facts = ctx.facts()
    used = [facts[n - 1] for n in dict.fromkeys(output.facts_used) if 1 <= n <= len(facts)]
    greeting = (
        t["greeting"].format(name=ctx.recipient_name.strip())
        if ctx.recipient_name and ctx.recipient_name.strip()
        else t["greeting_team"].format(org=ctx.org.name)
    )
    signature = "\n".join(
        line
        for line in (t["sign_off"], ctx.sender.name, ctx.sender.company, ctx.sender.contact)
        if line
    )
    opt_out = t["opt_out_email"] if ctx.channel == "email" else t["opt_out_short"]
    opening = sentences(without_questions(output.opening))
    value = sentences(without_questions(output.value))
    question = one_question(output.question)

    def body() -> str:
        middle = " ".join(opening)
        parts = [greeting, middle, " ".join(value), ctx.status_line or ""]
        parts += [question, signature, opt_out]
        return "\n\n".join(p for p in parts if p)

    trimmed = False
    while len(body()) > max_chars and (value or len(opening) > 1):
        if value:
            value.pop()
        else:
            opening.pop()
        trimmed = True
    if len(body()) > max_chars:
        raise ValueError(
            f"The {ctx.channel} message is {len(body())} characters; the limit is {max_chars}."
        )
    subject = output.subject.strip() or None
    if ctx.channel != "email":
        subject = None
    elif subject is None:
        subject = ctx.sender.company if ctx.language == "en" else ctx.org.name
    return FirstTouchDraft(
        channel=ctx.channel,
        language=ctx.language,
        subject=subject,
        body=body(),
        question=question,
        facts=used,
        sections=[
            ("subject", subject or ""),
            ("opening", " ".join(opening)),
            ("value", " ".join(value)),
            ("question", question),
        ],
        unconfirmed=list(ctx.hypotheses),
        trimmed=trimmed,
    )


async def write_first_touch(
    llm: LLMClient,
    ctx: OutreachContext,
    *,
    max_chars: int,
    tier: Tier = "smart",
) -> FirstTouchDraft:
    structured = await run_structured(
        llm, FirstTouchOutput, render(ctx).messages(), tier=tier, max_tokens=1200
    )
    draft = compose(structured.value, ctx, max_chars=max_chars)
    draft.attempts = structured.attempts
    draft.usage = structured.usage
    return draft


__all__ = [
    "AGENT",
    "FirstTouchDraft",
    "FirstTouchOutput",
    "OutreachContext",
    "Sender",
    "compose",
    "limits",
    "write_first_touch",
]
