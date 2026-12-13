"""The call script (16C): what the AI says on a call, turn by turn, and when it stops.

A deterministic state machine, not a free-running model: every line it speaks is either fixed
script text or comes from the approved proposal (11E's rule: answer only from approved
material). That keeps a phone call, where nothing can be reviewed before it is said, inside what
the owner approved.

Flow (README 7, roadmap 16C):

1. **Disclose and ask permission.** The first line says it is an automated assistant calling
   for the business, that the call is recorded, why it calls, and asks whether now is a good
   time (16A V5, V6).
2. **One or two questions** (from the campaign's voice settings).
3. **Value:** one sentence from the approved proposal, when there is one.
4. **Interest check:** may we send details or set up a call with the owner?
5. **Close** politely, or **transfer** to the owner.

Whatever the stage, the person's words are checked first, in this order:

* **stop** ("stop calling", "don't call me", "call mat karo", ...): apologise, ``end_call`` with
  reason ``stop``; the service suppresses the number on every channel (16A V7).
* **a person** ("can I talk to someone", "owner se baat karao", ...): ``request_human``.
* **pricing** ("how much", "kitna", "कीमत", ...): pricing is the owner's to discuss (12A), so
  ``request_human`` with reason ``pricing``; the AI never quotes a price.
* **busy / later** ("call me later", "baad mein", ...): ``schedule_callback``.

Tools (applied by ``services/voice.py``): ``end_call``, ``request_human``,
``schedule_callback``. ``simulate`` plays a scripted caller against the agent, so all of this is
tested without telephony.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

MAX_PERSON_TURNS = 12
MAX_UNCLEAR = 2


class Stage(StrEnum):
    PERMISSION = "permission"
    QUESTIONS = "questions"
    INTEREST = "interest"
    ENDED = "ended"


class Tool(StrEnum):
    END_CALL = "end_call"
    REQUEST_HUMAN = "request_human"
    SCHEDULE_CALLBACK = "schedule_callback"


class Intent(StrEnum):
    STOP = "stop"
    HUMAN = "human"
    PRICING = "pricing"
    LATER = "later"
    YES = "yes"
    NO = "no"
    UNCLEAR = "unclear"


@dataclass(frozen=True)
class ToolCall:
    tool: Tool
    reason: str
    detail: str | None = None


@dataclass(frozen=True)
class CallScript:
    """What one call may say. Built by ``services/voice.build_script`` from approved data."""

    business: str  # who we call for (the workspace)
    organization: str  # whom we call
    purpose: str  # why, in one clause: "about software for your clinic's appointments"
    questions: tuple[str, ...] = ()
    value: str | None = None  # one sentence from the approved proposal, or None
    language: str = "en"  # en or hi
    can_transfer: bool = False


@dataclass
class VoiceTurn:
    say: str
    tool: ToolCall | None = None
    intent: Intent | None = None


@dataclass
class CallState:
    stage: Stage = Stage.PERMISSION
    question_index: int = 0
    person_turns: int = 0
    unclear: int = 0
    answers: list[str] = field(default_factory=list)
    outcome: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage.value,
            "question_index": self.question_index,
            "person_turns": self.person_turns,
            "unclear": self.unclear,
            "answers": list(self.answers),
            "outcome": self.outcome,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CallState:
        data = data or {}
        return cls(
            stage=Stage(data.get("stage", Stage.PERMISSION.value)),
            question_index=int(data.get("question_index", 0)),
            person_turns=int(data.get("person_turns", 0)),
            unclear=int(data.get("unclear", 0)),
            answers=list(data.get("answers", [])),
            outcome=data.get("outcome"),
        )


# --- Understanding the person ------------------------------------------------------------------

PHRASES: dict[Intent, tuple[str, ...]] = {
    Intent.STOP: (
        "stop calling",
        "dont call",
        "do not call",
        "never call",
        "stop call",
        "remove my number",
        "take me off",
        "unsubscribe",
        "call mat karo",
        "call mat karna",
        "phone mat karo",
        "phone mat karna",
        "dobara call mat",
        "dubara call mat",
        "kal se call mat",
        "कॉल मत करो",
        "कॉल मत करना",
        "फोन मत करो",
        "फ़ोन मत करो",
        "दोबारा कॉल मत",
    ),
    Intent.HUMAN: (
        "talk to a person",
        "talk to a human",
        "speak to a person",
        "speak to a human",
        "speak to someone",
        "talk to someone",
        "real person",
        "human being",
        "speak to the owner",
        "talk to the owner",
        "connect me",
        "insaan se baat",
        "owner se baat",
        "kisi se baat",
        "kisi aadmi se",
        "इंसान से बात",
        "किसी से बात",
    ),
    Intent.PRICING: (
        "how much",
        "price",
        "pricing",
        "cost",
        "charges",
        "charge",
        "fees",
        "rate",
        "budget",
        "quote",
        "kitna",
        "kitne",
        "kitni",
        "paisa",
        "paise",
        "कितना",
        "कितने",
        "कीमत",
        "दाम",
        "खर्च",
        "पैसे",
    ),
    Intent.LATER: (
        "call later",
        "call me later",
        "call back",
        "callback",
        "busy",
        "in a meeting",
        "not now",
        "another time",
        "tomorrow",
        "baad mein",
        "baad me",
        "abhi nahi",
        "abhi busy",
        "kal call",
        "बाद में",
        "अभी नहीं",
        "व्यस्त",
    ),
    Intent.NO: (
        "no",
        "nope",
        "not interested",
        "no thanks",
        "no thank you",
        "dont need",
        "do not need",
        "nahi",
        "nahin",
        "nhi",
        "zarurat nahi",
        "नहीं",
        "जरूरत नहीं",
    ),
    Intent.YES: (
        "yes",
        "yeah",
        "yep",
        "sure",
        "ok",
        "okay",
        "go ahead",
        "please",
        "tell me",
        "interested",
        "sounds good",
        "of course",
        "haan",
        "han",
        "ha",
        "ji",
        "ji haan",
        "bilkul",
        "theek hai",
        "thik hai",
        "batao",
        "boliye",
        "हाँ",
        "हां",
        "जी",
        "बिल्कुल",
        "ठीक है",
        "बताइए",
        "बोलिए",
    ),
}
# A clear "not interested" ends the call at any stage after the permission question.
NOT_INTERESTED = (
    "not interested",
    "no interest",
    "dont need",
    "do not need",
    "interested nahi",
    "zarurat nahi",
    "zaroorat nahi",
    "जरूरत नहीं",
    "ज़रूरत नहीं",
    "रुचि नहीं",
)
# Checked in this order: the safety intents win over yes and no ("no, stop calling").
ORDER = (Intent.STOP, Intent.HUMAN, Intent.PRICING, Intent.LATER, Intent.NO, Intent.YES)


def normalize(text: str) -> str:
    text = text.lower().replace("'", "").replace("’", "")
    kept = [
        " " if unicodedata.category(c)[0] in "PSZC" else c
        for c in unicodedata.normalize("NFC", text)
    ]
    return " ".join("".join(kept).split())


def _says(text: str, phrases: tuple[str, ...]) -> bool:
    words = normalize(text)
    return any(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", words) for p in phrases)


def understand(text: str) -> Intent:
    if not normalize(text):
        return Intent.UNCLEAR
    for intent in ORDER:
        if _says(text, PHRASES[intent]):
            return intent
    return Intent.UNCLEAR


# --- What the agent says ----------------------------------------------------------------------

LINES = {
    "en": {
        "opening": (
            "Hello, this is an automated assistant calling on behalf of {business}. This call is "
            "recorded. I'm calling {organization} {purpose}."
        ),
        "permission": "Is this a good time for two quick questions?",
        "value_intro": "Thank you. {value}",
        "interest": (
            "Would you like us to send you the details, or set up a short call with our team?"
        ),
        "close_interested": (
            "Wonderful, thank you. Someone from {business} will follow up with you. "
            "Have a good day."
        ),
        "close_not_interested": "No problem at all. Thank you for your time. Goodbye.",
        "close_no_permission": "Of course, sorry to disturb you. Thank you, goodbye.",
        "stop": ("I'm sorry for the trouble. We won't call this number again. Goodbye."),
        "human_transfer": "Of course, let me connect you to someone from {business} now.",
        "human_later": (
            "Of course. Someone from {business} will call you back personally. Thank you."
        ),
        "pricing_transfer": (
            "Pricing depends on what you need, so I'll connect you with someone from {business} "
            "who can discuss it."
        ),
        "pricing_later": (
            "Pricing depends on what you need, so someone from {business} will call you back to "
            "discuss it. Thank you."
        ),
        "later": "No problem, we'll call you back at a better time. Thank you, goodbye.",
        "reprompt": "Sorry, I didn't catch that. {last}",
        "give_up": (
            "I'm sorry, I'm having trouble understanding. Someone from {business} may follow up "
            "by message. Thank you, goodbye."
        ),
        "too_long": "Thank you for your time. Someone from {business} will follow up. Goodbye.",
    },
    "hi": {
        "opening": (
            "नमस्ते, मैं {business} की ओर से एक स्वचालित सहायक बोल रहा हूँ। यह कॉल रिकॉर्ड की जा रही "
            "है। मैं {organization} को {purpose} कॉल कर रहा हूँ।"
        ),
        "permission": "क्या अभी दो छोटे सवालों के लिए समय है?",
        "value_intro": "धन्यवाद। {value}",
        "interest": "क्या हम आपको जानकारी भेजें, या हमारी टीम के साथ एक छोटी कॉल तय करें?",
        "close_interested": "बहुत अच्छा, धन्यवाद। {business} से कोई आपसे संपर्क करेगा। नमस्ते।",
        "close_not_interested": "कोई बात नहीं। आपके समय के लिए धन्यवाद। नमस्ते।",
        "close_no_permission": "ज़रूर, परेशान करने के लिए क्षमा करें। धन्यवाद, नमस्ते।",
        "stop": "असुविधा के लिए क्षमा करें। हम इस नंबर पर दोबारा कॉल नहीं करेंगे। नमस्ते।",
        "human_transfer": "ज़रूर, मैं आपको अभी {business} के किसी व्यक्ति से जोड़ता हूँ।",
        "human_later": "ज़रूर। {business} से कोई आपको खुद कॉल करेगा। धन्यवाद।",
        "pricing_transfer": (
            "कीमत आपकी ज़रूरत पर निर्भर करती है, इसलिए मैं आपको {business} के किसी व्यक्ति से जोड़ता हूँ।"
        ),
        "pricing_later": (
            "कीमत आपकी ज़रूरत पर निर्भर करती है, इसलिए {business} से कोई आपको इस बारे में कॉल करेगा। धन्यवाद।"
        ),
        "later": "कोई बात नहीं, हम आपको बाद में कॉल करेंगे। धन्यवाद, नमस्ते।",
        "reprompt": "क्षमा करें, मैं समझ नहीं पाया। {last}",
        "give_up": (
            "क्षमा करें, मुझे समझने में कठिनाई हो रही है। {business} से कोई संदेश भेज सकता है। धन्यवाद, नमस्ते।"
        ),
        "too_long": "आपके समय के लिए धन्यवाद। {business} से कोई संपर्क करेगा। नमस्ते।",
    },
}


class VoiceAgent:
    def __init__(self, script: CallScript) -> None:
        self.script = script
        self.lines = LINES.get(script.language, LINES["en"])

    def line(self, key: str, **extra: str) -> str:
        return self.lines[key].format(
            business=self.script.business,
            organization=self.script.organization,
            purpose=self.script.purpose,
            value=self.script.value or "",
            **extra,
        )

    def opening(self) -> str:
        return f"{self.line('opening')} {self.line('permission')}"

    def _end(self, state: CallState, say: str, outcome: str, reason: str) -> VoiceTurn:
        state.stage = Stage.ENDED
        state.outcome = outcome
        return VoiceTurn(say, ToolCall(Tool.END_CALL, reason))

    def _human(self, state: CallState, reason: str, text: str) -> VoiceTurn:
        state.stage = Stage.ENDED
        transfer = self.script.can_transfer
        state.outcome = "transferred" if transfer else "human_requested"
        key = ("pricing" if reason == "pricing" else "human") + (
            "_transfer" if transfer else "_later"
        )
        return VoiceTurn(self.line(key), ToolCall(Tool.REQUEST_HUMAN, reason, text))

    def _last_prompt(self, state: CallState) -> str:
        if state.stage is Stage.PERMISSION:
            return self.line("permission")
        if state.stage is Stage.QUESTIONS and state.question_index < len(self.script.questions):
            return self.script.questions[state.question_index]
        return self.line("interest")

    def respond(self, state: CallState, text: str) -> VoiceTurn:
        """The agent's reply to one thing the person said."""
        if state.stage is Stage.ENDED:
            return VoiceTurn("", ToolCall(Tool.END_CALL, "already_ended"))
        state.person_turns += 1
        intent = understand(text)

        if intent is Intent.STOP:
            turn = self._end(state, self.line("stop"), "stop", "stop")
        elif intent is Intent.HUMAN:
            turn = self._human(state, "human", text)
        elif intent is Intent.PRICING:
            turn = self._human(state, "pricing", text)
        elif intent is Intent.LATER:
            state.stage = Stage.ENDED
            state.outcome = "callback"
            turn = VoiceTurn(self.line("later"), ToolCall(Tool.SCHEDULE_CALLBACK, "later", text))
        elif state.person_turns > MAX_PERSON_TURNS:
            turn = self._end(state, self.line("too_long"), "no_conversation", "too_long")
        else:
            turn = self._advance(state, intent, text)
        turn.intent = intent
        return turn

    def _advance(self, state: CallState, intent: Intent, text: str) -> VoiceTurn:
        if state.stage is Stage.PERMISSION:
            if intent is Intent.NO:
                return self._end(
                    state, self.line("close_no_permission"), "no_permission", "no_permission"
                )
            if intent is Intent.UNCLEAR:
                return self._unclear(state)
            state.unclear = 0
            state.stage = Stage.QUESTIONS
            return self._next_question(state, prefix="")

        if state.stage is Stage.QUESTIONS and _says(text, NOT_INTERESTED):
            return self._end(
                state, self.line("close_not_interested"), "not_interested", "not_interested"
            )
        if state.stage is Stage.QUESTIONS:
            # Any answer counts (it is recorded for the owner), unless it was silence.
            if intent is Intent.UNCLEAR and not normalize(text):
                return self._unclear(state)
            state.unclear = 0
            state.answers.append(text.strip())
            state.question_index += 1
            return self._next_question(state, prefix="")

        # Stage.INTEREST
        if intent is Intent.YES:
            return self._end(state, self.line("close_interested"), "interested", "interested")
        if intent is Intent.NO:
            return self._end(
                state, self.line("close_not_interested"), "not_interested", "not_interested"
            )
        return self._unclear(state)

    def _next_question(self, state: CallState, prefix: str) -> VoiceTurn:
        if state.question_index < len(self.script.questions[:2]):
            return VoiceTurn(prefix + self.script.questions[state.question_index])
        state.stage = Stage.INTEREST
        interest = self.line("interest")
        if self.script.value:
            return VoiceTurn(f"{self.line('value_intro')} {interest}")
        return VoiceTurn(interest)

    def _unclear(self, state: CallState) -> VoiceTurn:
        state.unclear += 1
        if state.unclear > MAX_UNCLEAR:
            return self._end(state, self.line("give_up"), "no_conversation", "unclear")
        return VoiceTurn(self.line("reprompt", last=self._last_prompt(state)))


# --- Simulator ---------------------------------------------------------------------------------


@dataclass
class SimulatedCall:
    turns: list[tuple[str, str]]  # (speaker, text)
    tools: list[ToolCall]
    state: CallState

    @property
    def outcome(self) -> str | None:
        return self.state.outcome

    def transcript(self) -> str:
        return "\n".join(f"{who}: {text}" for who, text in self.turns)


def simulate(script: CallScript, caller: list[str]) -> SimulatedCall:
    """Play a scripted caller against the agent until the call ends or the lines run out."""
    agent = VoiceAgent(script)
    state = CallState()
    turns: list[tuple[str, str]] = [("agent", agent.opening())]
    tools: list[ToolCall] = []
    for line in caller:
        if state.stage is Stage.ENDED:
            break
        turns.append(("person", line))
        reply = agent.respond(state, line)
        if reply.say:
            turns.append(("agent", reply.say))
        if reply.tool:
            tools.append(reply.tool)
    return SimulatedCall(turns, tools, state)
