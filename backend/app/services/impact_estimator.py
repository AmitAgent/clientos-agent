"""Workload impact and cost estimator (6I). Deterministic: the same inputs always give the same
output, and every figure is a range (low, base, high), never a single promised number.

Formulas are documented in docs/ESTIMATION.md. In short, for each automated workflow:

    share      = current steps replaced by automated proposed steps / current steps
    hours/month = frequency (per person per month) x minutes per task x people x share / 60

computed separately for the low, base and high values and summed over workflows. Build effort is
person-days from the rate card (``knowledge/estimation/rate_card.yaml``): each blueprint module by
size, plus integrations and automation triggers, plus overhead. The price band multiplies the effort
by the day rate found in the approved pricing-policy knowledge ("Day rate: INR 6,000 to 9,000"); it
is for the owner only and is never passed to the proposal or an export.

Inputs come, in order of preference, from owner-confirmed values (``overrides``), the inefficiency
assumptions of the workflow (6D; matched by unit: "times per month" or "per week", "minutes",
"people"), and the rate card defaults. Each input records its basis.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import BACKEND_DIR
from app.schemas.builder import Blueprint

RATE_CARD_PATH = BACKEND_DIR.parent / "knowledge" / "estimation" / "rate_card.yaml"
WEEKS_PER_MONTH = 4.33
INPUTS = ("frequency", "minutes", "people")


class Range(BaseModel):
    model_config = ConfigDict(extra="forbid")
    low: float = Field(ge=0)
    base: float = Field(ge=0)
    high: float = Field(ge=0)

    def ordered(self) -> Range:
        low, base, high = sorted((self.low, self.base, self.high))
        return Range(low=low, base=base, high=high)

    def as_dict(self, digits: int = 1) -> dict[str, float]:
        return {k: round(v, digits) for k, v in self.model_dump().items()}


class DefaultInput(Range):
    unit: str


class DefaultAssumptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frequency: DefaultInput
    minutes: DefaultInput
    people: DefaultInput


class ModuleDays(BaseModel):
    model_config = ConfigDict(extra="forbid")
    simple: Range
    standard: Range
    complex: Range


class RateCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    module_days: ModuleDays
    integration_days: Range
    trigger_days: Range
    overhead: Range
    default_assumptions: DefaultAssumptions
    min_spread: float = Field(ge=0.05, le=1)


def load_rate_card(path: Path = RATE_CARD_PATH) -> RateCard:
    return RateCard.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def _cached(path: str, mtime: float) -> RateCard:
    return load_rate_card(Path(path))


def get_rate_card(path: Path = RATE_CARD_PATH) -> RateCard:
    """Re-read when the file changes, so an edit applies to the next estimate."""
    return _cached(str(path), path.stat().st_mtime)


# --- Inputs --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AutomationInput:
    ref: str  # automation workflow id
    name: str
    workflow_status: str
    current_steps: tuple[dict[str, Any], ...]
    proposed_steps: tuple[dict[str, Any], ...]
    # The 6D assumptions of the workflow's inefficiencies: [{name, low, base, high, unit, basis}]
    assumptions: tuple[dict[str, Any], ...] = ()


@dataclass
class InputValue:
    name: str
    value: Range
    unit: str
    basis: str  # confirmed, sourced or assumption
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            **self.value.as_dict(2),
            "unit": self.unit,
            "basis": self.basis,
            "label": "assumption" if self.basis == "assumption" else self.basis,
            "source": self.source,
        }


def _kind(unit: str) -> tuple[str, float] | None:
    text = (unit or "").lower()
    if "per month" in text or "/month" in text or "a month" in text:
        return "frequency", 1.0
    if "per week" in text or "/week" in text or "a week" in text:
        return "frequency", WEEKS_PER_MONTH
    if "per day" in text or "/day" in text or "a day" in text:
        return "frequency", 22.0  # working days
    if text.startswith("min"):
        return "minutes", 1.0
    if text in {"people", "person", "persons", "staff", "staff members"}:
        return "people", 1.0
    return None


def resolve_inputs(
    automation: AutomationInput,
    card: RateCard,
    overrides: Mapping[str, Mapping[str, Mapping[str, float]]] | None = None,
) -> dict[str, InputValue]:
    found: dict[str, InputValue] = {}
    for kind, values in (overrides or {}).get(automation.ref, {}).items():
        if kind in INPUTS:
            unit = getattr(card.default_assumptions, kind).unit
            found[kind] = InputValue(
                kind, Range(**values).ordered(), unit, "confirmed", "confirmed by the owner"
            )
    for item in automation.assumptions:
        match = _kind(str(item.get("unit", "")))
        if match is None or match[0] in found:
            continue
        kind, factor = match
        value = Range(
            low=float(item["low"]) * factor,
            base=float(item["base"]) * factor,
            high=float(item["high"]) * factor,
        ).ordered()
        unit = getattr(card.default_assumptions, kind).unit
        basis = str(item.get("basis") or "assumption")
        found[kind] = InputValue(kind, value, unit, basis, f"inefficiency: {item.get('name', '')}")
    for kind in INPUTS:
        if kind not in found:
            default = getattr(card.default_assumptions, kind)
            value = Range(low=default.low, base=default.base, high=default.high)
            found[kind] = InputValue(kind, value, default.unit, "assumption", "rate card default")
    return found


def automated_share(automation: AutomationInput) -> float:
    current = {str(s.get("key")) for s in automation.current_steps}
    if not current:
        return 0.0
    replaced = {
        key
        for step in automation.proposed_steps
        if step.get("automated")
        for key in step.get("maps_to", [])
        if key in current
    }
    return round(len(replaced) / len(current), 4)


def _widen(value: Range, spread: float) -> Range:
    if value.high > value.low:
        return value
    return Range(low=value.base * (1 - spread), base=value.base, high=value.base * (1 + spread))


# --- Estimate ------------------------------------------------------------------------------------


@dataclass
class Estimate:
    workload: list[dict[str, Any]] = field(default_factory=list)
    hours_saved: dict[str, Any] = field(default_factory=dict)
    build_effort: dict[str, Any] = field(default_factory=dict)
    assumptions: list[dict[str, Any]] = field(default_factory=list)
    price_band: dict[str, Any] | None = None
    price_note: str | None = None
    rate_card: dict[str, Any] = field(default_factory=dict)


def workload(
    automations: Sequence[AutomationInput],
    card: RateCard,
    overrides: Mapping[str, Mapping[str, Mapping[str, float]]] | None = None,
) -> tuple[list[dict[str, Any]], Range, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    total = Range(low=0, base=0, high=0)
    assumptions: list[dict[str, Any]] = []
    for automation in automations:
        inputs = resolve_inputs(automation, card, overrides)
        share = automated_share(automation)
        f, m, p = (inputs[k].value for k in INPUTS)
        hours = Range(
            low=f.low * m.low * p.low * share / 60,
            base=f.base * m.base * p.base * share / 60,
            high=f.high * m.high * p.high * share / 60,
        )
        if share > 0:
            hours = _widen(hours, card.min_spread)
        total = Range(
            low=total.low + hours.low, base=total.base + hours.base, high=total.high + hours.high
        )
        rows.append(
            {
                "automation_id": automation.ref,
                "name": automation.name,
                "workflow_status": automation.workflow_status,
                "automated_share": share,
                "inputs": {k: inputs[k].as_dict() for k in INPUTS},
                "hours_saved_per_month": hours.as_dict(2),
            }
        )
        for kind in INPUTS:
            assumptions.append({**inputs[kind].as_dict(), "applies_to": automation.name})
    return rows, total, assumptions


def module_size(blueprint: Blueprint, module: str) -> str:
    key = module.strip().lower()
    count = sum(
        1
        for section in (
            blueprint.key_screens,
            blueprint.data_entities,
            blueprint.automation_triggers,
        )
        for item in section
        if item.module.strip().lower() == key
    )
    return "simple" if count <= 3 else "standard" if count <= 7 else "complex"


def build_effort(blueprint: Blueprint, card: RateCard) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    total = Range(low=0, base=0, high=0)

    def add(kind: str, name: str, days: Range) -> None:
        nonlocal total
        items.append({"kind": kind, "name": name, "person_days": days.as_dict()})
        total = Range(
            low=total.low + days.low, base=total.base + days.base, high=total.high + days.high
        )

    for module in blueprint.modules:
        size = module_size(blueprint, module.name)
        add(f"module ({size})", module.name, getattr(card.module_days, size))
    for integration in blueprint.integrations:
        add("integration", integration.name, card.integration_days)
    for trigger in blueprint.automation_triggers:
        add("automation trigger", trigger.name, card.trigger_days)
    overhead = card.overhead
    with_overhead = Range(
        low=total.low * (1 + overhead.low),
        base=total.base * (1 + overhead.base),
        high=total.high * (1 + overhead.high),
    )
    items.append(
        {
            "kind": "overhead",
            "name": "Setup, testing, training and handover",
            "share": overhead.as_dict(2),
        }
    )
    return {**with_overhead.as_dict(), "unit": "person-days", "items": items}


DAY_RATE = re.compile(
    r"day\s*rate[^0-9\n]{0,40}?(?P<currency>INR|Rs\.?|₹|USD|\$|EUR|€|GBP|£)?\s*"
    r"(?P<low>\d[\d,]*(?:\.\d+)?)\s*(?:-|–|to)\s*(?:INR|Rs\.?|₹|USD|\$|EUR|€|GBP|£)?\s*"
    r"(?P<high>\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)


def day_rate(texts: Sequence[str]) -> tuple[Range, str] | None:
    """The first "Day rate: <currency> <low> to <high>" line in the pricing-policy texts."""
    for text in texts:
        match = DAY_RATE.search(text or "")
        if match:
            low = float(match.group("low").replace(",", ""))
            high = float(match.group("high").replace(",", ""))
            currency = (match.group("currency") or "").replace("Rs.", "INR").replace("Rs", "INR")
            currency = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}.get(currency, currency)
            ordered = Range(low=min(low, high), base=(low + high) / 2, high=max(low, high))
            return ordered, currency.upper() or "INR"
    return None


def estimate(
    automations: Sequence[AutomationInput],
    blueprint: Blueprint,
    *,
    card: RateCard | None = None,
    overrides: Mapping[str, Mapping[str, Mapping[str, float]]] | None = None,
    pricing_texts: Sequence[str] = (),
) -> Estimate:
    card = card or get_rate_card()
    rows, total, assumptions = workload(automations, card, overrides)
    effort = build_effort(blueprint, card)
    result = Estimate(
        workload=rows,
        hours_saved={**total.as_dict(2), "unit": "hours per month"},
        build_effort=effort,
        assumptions=assumptions,
        rate_card=card.model_dump(),
    )
    rate = day_rate(pricing_texts)
    if rate is None:
        result.price_note = (
            "No price band: add a line such as 'Day rate: INR 6,000 to 9,000' to your approved "
            "pricing policy knowledge."
        )
    else:
        per_day, currency = rate
        result.price_band = {
            "currency": currency,
            "low": round(effort["low"] * per_day.low),
            "base": round(effort["base"] * per_day.base),
            "high": round(effort["high"] * per_day.high),
            "day_rate": per_day.as_dict(0),
            "visibility": "owner_only",
        }
        result.price_note = "Owner only. Never shown in proposals or exports."
    return result
