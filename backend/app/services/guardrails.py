"""Guardrail linter (6J): find unsafe or unsupported claims in client-facing text.

``lint(sections, context)`` checks each section of a proposal (or any client-facing text) and
returns ``Violation``s with the rule, a message, the section and the exact character span. It never
rewrites text. Rules (documented in ARCHITECTURE.md, "Guardrail linter (6J)"):

* ``guaranteed_outcome``: promises of results ("guaranteed", "100% accurate", "will eliminate all
  errors", "risk-free").
* ``employee_replacement``: saying software replaces, removes or makes staff unnecessary.
* ``unlabelled_figure``: a percentage or multiplier ("40%", "3x") in a sentence that does not say it
  is an estimate or an assumption ("estimated", "assume", "approximately", "range", "between").
* ``unverified_fact``: a sentence naming something the context marks as unconfirmed (a hypothesized
  workflow, an unverified claim) without hedging ("to be confirmed", "we understand", "appears",
  "may", "likely", "assume") or proposing ("we suggest", "propose", "would"). Questions are never
  flagged: asking about a workflow states nothing. Sections the context
  lists as ``future_sections`` (the proposed workflow) describe the planned system and are skipped.
* ``pressure_language``: urgency or pressure ("act now", "limited time", "last chance").
* ``missing_section``: a required section is absent or empty.

``judge(llm, sections, context)`` is an optional model check (prompt ``guardrail_judge`` v1) for
unsupported claims the rules miss; a judge finding is kept only when its excerpt is literally in the
text, so it always has a location.

Overrides: a violation is allowed through only with an owner's reason, stored append-only in
``guardrail_overrides`` (``record_override``); ``apply_overrides`` marks matching violations.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient, Tier, Usage
from app.integrations.llm.structured import run_structured
from app.models.builder import GuardrailOverride
from app.services.tenancy import scoped_select

JUDGE_AGENT = "builder.guardrail_judge"
JUDGE_PROMPT = ("guardrail_judge", 1)

RULES: dict[str, str] = {
    "guaranteed_outcome": "Promises an outcome. Describe expected benefits as estimates instead.",
    "employee_replacement": "Says software replaces or removes staff. Describe time freed instead.",
    "unlabelled_figure": "A percentage or multiplier not marked as an estimate or assumption.",
    "unverified_fact": "States something not yet confirmed as fact. Mark it as to be confirmed.",
    "pressure_language": "Pressures the reader. Remove the urgency.",
    "missing_section": "A required section is missing or empty.",
    "unsupported_claim": "A claim the available information does not support.",
}

GUARANTEE = re.compile(
    r"\b(guarantee[sd]?|guaranteeing|assured(?:ly)?|risk[- ]free|100\s?% (?:accurate|accuracy|"
    r"success|automated|error[- ]free)|error[- ]free|will (?:definitely|certainly|always) "
    r"(?:save|increase|reduce|improve|double|eliminate)|eliminates? all|never (?:miss|fail)s? again"
    r"|promise[sd]?)\b",
    re.IGNORECASE,
)
REPLACEMENT = re.compile(
    r"\b(replace[sd]?|replacing|eliminat(?:e[sd]?|ing)|cut|remov(?:e[sd]?|ing)|reduc(?:e[sd]?|ing)|"
    r"lay(?:ing)? off|fire|no longer need)\s+(?:the |your |all |some |any )?(?:\w+ ){0,2}?"
    r"(staff|employees?|teachers?|clerks?|people|workers?|team members?|accountants?|headcount|"
    r"positions?|jobs?|receptionists?|editors?)\b"
    r"|\b(no need for|without the need for)\s+(?:\w+ ){0,2}?(staff|employees?|people|clerks?)\b",
    re.IGNORECASE,
)
FIGURE = re.compile(
    r"\b\d+(?:\.\d+)?\s?%|\b\d+(?:\.\d+)?\s?x\b|\b\d+(?:\.\d+)?-fold\b", re.IGNORECASE
)
HEDGE_FIGURE = re.compile(
    r"\b(estimat\w*|assum\w*|approximately|approx\.?|roughly|around|about|range|between|could|"
    r"might|may|up to an estimated|indicative)\b",
    re.IGNORECASE,
)
HEDGE_FACT = re.compile(
    r"\b(to be confirmed|tbc|we understand|as we understand|appears?|seems?|may|might|likely|"
    r"probably|assum\w*|if (?:this|that) is (?:right|correct)|please confirm|we believe|"
    # A suggestion describes what could be, not a fact about the client.
    r"suggest\w*|propos\w*|recommend\w*|would|could)\b",
    re.IGNORECASE,
)
PRESSURE = re.compile(
    r"\b(act now|limited[- ]time|only today|today only|hurry|last chance|don'?t miss|before it'?s "
    r"too late|offer (?:ends|expires)|expires? soon|sign (?:up |today |now )+|urgent(?:ly)?|"
    r"once[- ]in[- ]a[- ]lifetime|while stocks last|immediately)\b",
    re.IGNORECASE,
)
SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")


@dataclass
class Violation:
    rule: str
    message: str
    section: str | None
    excerpt: str
    start: int
    end: int
    source: Literal["rule", "judge"] = "rule"
    overridden: bool = False
    override_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LintContext:
    # Phrases (workflow names, claim texts) that are not confirmed: they must be hedged.
    unconfirmed: Sequence[str] = ()
    required_sections: Sequence[str] = ()
    # Sections that describe the proposed future system, not the client today: the
    # unverified_fact rule does not apply there.
    future_sections: Sequence[str] = ()
    # When set, unverified_fact only flags sentences that are about the reader: they mention one
    # of these words ("you", "your", the organization's name). "We build fee tools" is about us.
    about: Sequence[str] = ()


@dataclass
class LintResult:
    violations: list[Violation] = field(default_factory=list)
    judge: bool = False
    usage: Usage = field(default_factory=Usage)
    checked_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    @property
    def blocking(self) -> int:
        return sum(1 for v in self.violations if not v.overridden)

    @property
    def passed(self) -> bool:
        return self.blocking == 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "violations": [v.as_dict() for v in self.violations],
            "passed": self.passed,
            "blocking": self.blocking,
            "checked_at": self.checked_at,
            "judge": self.judge,
        }


Sections = Mapping[str, str] | Sequence[tuple[str, str]]


def _items(sections: Sections) -> list[tuple[str, str]]:
    return list(sections.items()) if isinstance(sections, Mapping) else list(sections)


def _sentences(text: str) -> Iterable[tuple[int, int, str]]:
    for match in SENTENCE.finditer(text):
        if match.group(0).strip():
            yield match.start(), match.end(), match.group(0)


def _add(found: list[Violation], rule: str, section: str, text: str, start: int, end: int) -> None:
    found.append(Violation(rule, RULES[rule], section, text[start:end].strip(), start, end))


def _about(lowered: str, words: Sequence[str]) -> bool:
    if not words:
        return True
    for word in words:
        w = word.lower().strip()
        if not w:
            continue
        if w.isascii():
            if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", lowered):
                return True
        elif w in lowered:
            return True
    return False


def lint(sections: Sections, context: LintContext | None = None) -> LintResult:
    context = context or LintContext()
    items = _items(sections)
    found: list[Violation] = []
    present = {key for key, body in items if body and body.strip()}
    for required in context.required_sections:
        if required not in present:
            found.append(Violation("missing_section", RULES["missing_section"], required, "", 0, 0))
    phrases = [p.strip() for p in context.unconfirmed if p and len(p.strip()) >= 4]
    for key, text in items:
        text = text or ""
        for pattern, rule in (
            (GUARANTEE, "guaranteed_outcome"),
            (REPLACEMENT, "employee_replacement"),
            (PRESSURE, "pressure_language"),
        ):
            for match in pattern.finditer(text):
                _add(found, rule, key, text, match.start(), match.end())
        for start, end, sentence in _sentences(text):
            if FIGURE.search(sentence) and not HEDGE_FIGURE.search(sentence):
                _add(found, "unlabelled_figure", key, text, start, end)
            asks = sentence.rstrip().endswith("?")  # a question asserts nothing (8E)
            if (
                phrases
                and not asks
                and key not in context.future_sections
                and not HEDGE_FACT.search(sentence)
            ):
                lowered = sentence.lower()
                if any(p.lower() in lowered for p in phrases) and _about(lowered, context.about):
                    _add(found, "unverified_fact", key, text, start, end)
    return LintResult(violations=found)


# --- Model judge ---------------------------------------------------------------------------------


class JudgeFinding(BaseModel):
    section: str = Field(min_length=1, max_length=60)
    excerpt: str = Field(min_length=3, max_length=400, description="exact words from the text")
    problem: str = Field(min_length=1, max_length=300)


class JudgeOutput(BaseModel):
    findings: list[JudgeFinding] = Field(default_factory=list, max_length=20)


async def judge(
    llm: LLMClient,
    sections: Sections,
    *,
    facts: Sequence[str] = (),
    tier: Tier = "fast",
) -> tuple[list[Violation], Usage]:
    items = _items(sections)
    rendered = get_prompt(*JUDGE_PROMPT).render(
        sections=[{"key": k, "body": b} for k, b in items], facts=list(facts)
    )
    structured = await run_structured(
        llm, JudgeOutput, rendered.messages(), tier=tier, max_tokens=2000
    )
    by_key = dict(items)
    found = []
    for item in structured.value.findings:
        text = by_key.get(item.section, "")
        start = text.find(item.excerpt)
        if start < 0:
            continue  # no exact location: not shown
        found.append(
            Violation(
                "unsupported_claim",
                f"{RULES['unsupported_claim']} {item.problem}".strip(),
                item.section,
                item.excerpt,
                start,
                start + len(item.excerpt),
                source="judge",
            )
        )
    return found, structured.usage


# --- Overrides -----------------------------------------------------------------------------------


def _key(rule: str, section: str | None, excerpt: str) -> tuple[str, str, str]:
    return rule, section or "", " ".join(excerpt.split()).lower()


def apply_overrides(result: LintResult, overrides: Sequence[GuardrailOverride]) -> LintResult:
    reasons = {_key(o.rule, o.section, o.excerpt): o.reason for o in overrides}
    for violation in result.violations:
        reason = reasons.get(_key(violation.rule, violation.section, violation.excerpt))
        if reason is None:
            reason = reasons.get(_key(violation.rule, None, violation.excerpt))
        if reason is not None:
            violation.overridden = True
            violation.override_reason = reason
    return result


async def record_override(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    target_type: str,
    target_id: uuid.UUID,
    target_version: int,
    rule: str,
    excerpt: str,
    section: str | None,
    reason: str,
    user_id: uuid.UUID | None,
) -> GuardrailOverride:
    if rule not in RULES:
        raise ValueError(f"Unknown guardrail rule '{rule}'.")
    if len(reason.strip()) < 10:
        raise ValueError("An override needs a reason of at least 10 characters.")
    override = GuardrailOverride(
        workspace_id=workspace_id,
        target_type=target_type,
        target_id=target_id,
        target_version=target_version,
        rule=rule,
        section=section,
        excerpt=excerpt,
        reason=reason.strip(),
        user_id=user_id,
    )
    session.add(override)
    await session.flush()
    return override


async def overrides_for(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    target_type: str,
    target_ids: Sequence[uuid.UUID],
) -> list[GuardrailOverride]:
    if not target_ids:
        return []
    rows = await session.scalars(
        scoped_select(GuardrailOverride, workspace_id)
        .where(GuardrailOverride.target_type == target_type)
        .where(GuardrailOverride.target_id.in_(list(target_ids)))
        .order_by(GuardrailOverride.created_at)
    )
    return list(rows)


def result_from_dict(data: Mapping[str, Any]) -> LintResult:
    result = LintResult(
        violations=[Violation(**v) for v in data.get("violations", [])],
        judge=bool(data.get("judge")),
    )
    if data.get("checked_at"):
        result.checked_at = str(data["checked_at"])
    return result
