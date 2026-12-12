"""Response classification agent (11B): one label per inbound message, with a confidence and the
exact words it rests on.

Rules first, the model second:

* an automatic reply flagged at ingest (email headers, 9G) is ``auto_reply``, or ``out_of_office``
  when it says so; a WhatsApp stop request (10D) or a short "unsubscribe" email is ``opt_out``.
  These need no model and have confidence 1.
* everything else goes to the model (prompt ``conversation_classify`` v1), in English, Hindi or
  mixed text.

Post-checks on the model's answer: the evidence must be copied from the message (else it is
dropped and the confidence capped at 0.5); below ``min_confidence`` the classification is marked
``needs_review`` and, unless the label is one that stops outreach (opt-out, not interested,
complaint), it is treated as ``question``, which never triggers an automatic action and sends the
message to a person (the decline handler, 11C, pauses on a low-confidence stop label instead).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured
from app.models.conversation import Label, Objection

AGENT = "conversation.classify"
PROMPT = ("conversation_classify", 1)
MAX_MESSAGE_CHARS = 4000
LOW_CONFIDENCE_CAP = 0.5
# Labels that stop or pause outreach: a low confidence keeps them (the handler pauses and asks a
# person) instead of hiding them behind "question".
STOP_LABELS = frozenset({Label.OPT_OUT, Label.NOT_INTERESTED, Label.COMPLAINT})

LABELS: dict[Label, str] = {
    Label.INTERESTED: "wants to know more, agrees to talk, or says yes",
    Label.NOT_INTERESTED: "declines: not interested, not now, no need",
    Label.QUESTION: "asks a question about the product, the company or the message",
    Label.PRICING_REQUEST: "asks about price, cost, fees, discounts or a quotation, or negotiates",
    Label.DEMO_REQUEST: "asks for a demo, a call, a meeting or a visit",
    Label.CUSTOM_DEV_REQUEST: "asks for custom software, a feature or an integration not offered",
    Label.COMPLAINT: "is annoyed or complains about being contacted or about us",
    Label.OPT_OUT: "asks to stop messages, unsubscribe or be removed",
    Label.OUT_OF_OFFICE: "an absence notice: on leave, away, back on a date",
    Label.WRONG_CONTACT: "we reached the wrong person or organization, or they point elsewhere",
    Label.AUTO_REPLY: "an automatic acknowledgement written by a system, not a person",
    Label.OTHER: "anything else",
}
OBJECTIONS: dict[Objection, str] = {
    Objection.TOO_EXPENSIVE: "cost or budget",
    Objection.NO_TIME: "too busy, bad timing, maybe later",
    Objection.HAVE_SOLUTION: "already uses software or a vendor",
    Objection.NOT_NEEDED: "does not see the need",
    Objection.NEED_APPROVAL: "someone else must decide",
    Objection.TRUST_PRIVACY: "worried about data, security or trust",
    Objection.OTHER: "another concern",
}

OUT_OF_OFFICE = re.compile(
    r"out of (the )?office|on leave|vacation|away from|अवकाश|छुट्टी|अनुपस्थित", re.IGNORECASE
)
UNSUBSCRIBE = re.compile(r"\b(unsubscribe|opt[ -]?out)\b", re.IGNORECASE)
SHORT_WORDS = 8


class ClassifyOutput(BaseModel):
    label: Label
    confidence: float = Field(ge=0, le=1)
    evidence: str = Field(default="", max_length=400, description="exact words from the reply")
    objection: Objection | None = None
    language: str = Field(default="en", max_length=10)
    reason: str = Field(default="", max_length=300, description="one short sentence")


@dataclass
class Classification:
    label: str
    raw_label: str
    confidence: float
    evidence: str | None
    objection: str | None
    language: str | None
    source: str  # rule, model, none
    reason: str | None
    needs_review: bool = False
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def contains(text: str, span: str) -> bool:
    return bool(span.strip()) and _fold(span).strip(" .,!?\"'") in _fold(text)


def detect_language(text: str) -> str:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "en"
    devanagari = sum(1 for c in letters if "ऀ" <= c <= "ॿ")
    share = devanagari / len(letters)
    return "hi" if share > 0.6 else "mixed" if share > 0.1 else "en"


def by_rule(
    text: str, *, auto_reply: bool = False, auto_reason: str | None = None, stop: bool = False
) -> Classification | None:
    """A label the rules settle without a model, or None."""
    language = detect_language(text)

    def rule(label: Label, reason: str, evidence: str | None = None) -> Classification:
        return Classification(
            label.value, label.value, 1.0, evidence, None, language, "rule", reason
        )

    if stop:
        return rule(Label.OPT_OUT, "A stop request (WhatsApp keywords or opt-out button).", text)
    if auto_reply:
        found = OUT_OF_OFFICE.search(f"{auto_reason or ''} {text}")
        if found:
            return rule(Label.OUT_OF_OFFICE, auto_reason or "An absence notice.", found.group(0))
        return rule(Label.AUTO_REPLY, auto_reason or "Flagged as automatic at ingest.")
    found = UNSUBSCRIBE.search(text)
    if found and len(text.split()) <= SHORT_WORDS:
        return rule(Label.OPT_OUT, "A short message asking to unsubscribe.", found.group(0))
    return None


def post_check(output: ClassifyOutput, text: str, min_confidence: float) -> Classification:
    evidence = output.evidence.strip() or None
    confidence = output.confidence
    if evidence is not None and not contains(text, evidence):
        evidence = None
    if evidence is None:
        confidence = min(confidence, LOW_CONFIDENCE_CAP)
    low = confidence < min_confidence
    label = output.label
    if low and label not in STOP_LABELS:
        label = Label.QUESTION
    return Classification(
        label=label.value,
        raw_label=output.label.value,
        confidence=round(confidence, 3),
        evidence=evidence,
        objection=output.objection.value if output.objection else None,
        language=output.language or detect_language(text),
        source="model",
        reason=output.reason.strip() or None,
        needs_review=low,
    )


def render(text: str, channel: str, previous: str | None) -> list:
    return (
        get_prompt(*PROMPT)
        .render(
            message=text[:MAX_MESSAGE_CHARS],
            channel=channel,
            previous=(previous or "")[:1500],
            labels=[(k.value, v) for k, v in LABELS.items()],
            objections=[(k.value, v) for k, v in OBJECTIONS.items()],
        )
        .messages()
    )


async def classify_message(
    llm: LLMClient,
    text: str,
    *,
    channel: str,
    previous: str | None = None,
    min_confidence: float = 0.6,
    tier: Tier = "fast",
) -> Classification:
    structured = await run_structured(
        llm, ClassifyOutput, render(text, channel, previous), tier=tier, max_tokens=400
    )
    result = post_check(structured.value, text, min_confidence)
    result.attempts = structured.attempts
    result.usage = structured.usage
    return result


def unclassified(text: str, why: str) -> Classification:
    """No rule matched and no model answered: a person must look (never a silent default)."""
    return Classification(
        Label.OTHER.value,
        Label.OTHER.value,
        0.0,
        None,
        None,
        detect_language(text),
        "none",
        why,
        needs_review=True,
    )


__all__ = [
    "AGENT",
    "LABELS",
    "OBJECTIONS",
    "PROMPT",
    "STOP_LABELS",
    "Classification",
    "ClassifyOutput",
    "by_rule",
    "classify_message",
    "contains",
    "detect_language",
    "post_check",
    "unclassified",
]
