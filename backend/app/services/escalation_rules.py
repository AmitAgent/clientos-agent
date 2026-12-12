"""Escalation rules (12A): when the owner must step in, decided by rules first.

A trigger has a code, an urgency, the lead stage it implies and a recommended action. Rules map
the classifier's label (11B) and a few phrases to triggers; the lead qualification agent only
looks at messages no rule settled. The rules lean towards escalating: a classification marked
for review escalates as ``needs_review``.

Codes: ``interest``, ``demo_request``, ``meeting_request`` (in person), ``pricing`` (pricing or
negotiation), ``custom_development``, ``complaint``, ``beyond_authority`` (a question the AI may
not answer; raised by the reply agent, 11E), ``needs_review``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models.conversation import Label
from app.services.lead_stages import LeadStage


@dataclass(frozen=True)
class Trigger:
    code: str
    urgency: str
    stage: str
    action: str
    detail: str = ""


TRIGGERS: dict[str, Trigger] = {
    "interest": Trigger(
        "interest",
        "normal",
        LeadStage.INTERESTED.value,
        "Reply personally and offer a short call or demo.",
    ),
    "demo_request": Trigger(
        "demo_request",
        "high",
        LeadStage.HUMAN_INTERVENTION.value,
        "Agree a time and record the demo on the lead.",
    ),
    "meeting_request": Trigger(
        "meeting_request",
        "high",
        LeadStage.HUMAN_INTERVENTION.value,
        "Arrange the visit or meeting yourself.",
    ),
    "pricing": Trigger(
        "pricing",
        "high",
        LeadStage.HUMAN_INTERVENTION.value,
        "Answer the pricing question yourself; the AI never discusses prices.",
    ),
    "custom_development": Trigger(
        "custom_development",
        "normal",
        LeadStage.HUMAN_INTERVENTION.value,
        "Decide whether the custom work fits, then reply.",
    ),
    "complaint": Trigger(
        "complaint",
        "high",
        LeadStage.HUMAN_INTERVENTION.value,
        "Read the complaint and reply personally; outreach to them is paused.",
    ),
    "beyond_authority": Trigger(
        "beyond_authority",
        "normal",
        LeadStage.HUMAN_INTERVENTION.value,
        "Answer the question yourself.",
    ),
    "needs_review": Trigger(
        "needs_review",
        "normal",
        LeadStage.HUMAN_INTERVENTION.value,
        "Check what they meant and correct the label if it is wrong.",
    ),
}
MEANINGS = {
    "interest": "wants to know more, agrees to talk, or says yes",
    "demo_request": "asks for a demo, a call or a meeting",
    "meeting_request": "wants to meet in person or asks us to visit",
    "pricing": "asks about price, discounts or terms, or negotiates",
    "custom_development": "wants custom software or features we did not offer",
    "complaint": "complains or is upset",
    "beyond_authority": "asks something only the owner can answer (contracts, commitments, "
    "dates, data handling details)",
}
BY_LABEL = {
    Label.INTERESTED: "interest",
    Label.DEMO_REQUEST: "demo_request",
    Label.PRICING_REQUEST: "pricing",
    Label.CUSTOM_DEV_REQUEST: "custom_development",
    Label.COMPLAINT: "complaint",
}
# No escalation: nothing for the owner to do (declines are handled by 11C).
QUIET_LABELS = frozenset(
    {Label.AUTO_REPLY, Label.OUT_OF_OFFICE, Label.OPT_OUT, Label.NOT_INTERESTED}
)
MEETING = re.compile(
    r"\b(meet (you|us|in person)|in person|visit (us|our|the)|come (to|over to) (our|the) "
    r"(office|school|clinic)|office (aa|aaiye|aaiyega|aao))\b|मिलने|मिलिए|मुलाकात|आइए",
    re.IGNORECASE,
)
NEGOTIATION = re.compile(
    r"\b(discount|negotiat\w*|best price|lower (the )?price|cheaper|quotation|quote|"
    r"kam (ho|kar)|rate kya)\b|छूट|कीमत",
    re.IGNORECASE,
)


def rule_triggers(label: str, text: str, *, needs_review: bool = False) -> list[Trigger]:
    """Every trigger the rules find for a message, most urgent first."""
    if label in QUIET_LABELS and not needs_review:
        return []
    found: dict[str, Trigger] = {}
    code = BY_LABEL.get(label)  # type: ignore[call-overload]
    if code:
        found[code] = TRIGGERS[code]
    if MEETING.search(text):
        found["meeting_request"] = TRIGGERS["meeting_request"]
    if NEGOTIATION.search(text):
        found["pricing"] = TRIGGERS["pricing"]
    if needs_review and label not in (Label.OPT_OUT, Label.NOT_INTERESTED, Label.COMPLAINT):
        found.setdefault("needs_review", TRIGGERS["needs_review"])
    rank = {"high": 0, "normal": 1, "low": 2}
    return sorted(found.values(), key=lambda t: rank.get(t.urgency, 1))
