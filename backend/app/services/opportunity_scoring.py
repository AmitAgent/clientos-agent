"""Opportunity prioritization (6F): transparent, deterministic scoring. No model is involved.

Four components, each from 0 to 1:

* **impact**: how much the linked inefficiencies matter. Each finding adds its category weight
  (bottleneck 0.9, manual repetition 0.8, duplicate data entry 0.7, communication gap 0.6),
  scaled by 0.7 when its workflow is only hypothesized; the sum is capped at 1 after dividing by 2.
* **effort** (lower is better; scored as ease = 1 - effort): low 0.2, medium 0.5, high 0.8.
* **confidence**: the share of linked findings that are sourced or on a confirmed workflow,
  at least 0.2.
* **fit**: how well the company's capabilities match, the best capability retrieval score divided
  by 0.6, capped at 1.

``score = (w_impact x impact + w_effort x ease + w_confidence x confidence + w_fit x fit) / sum(w)``
with weights from settings (``BUILDER_WEIGHT_*``, default 0.35, 0.2, 0.25, 0.2). Ties break on the
title. The rationale names every component, so the order can be explained. A manual order set by
the owner (``manual_rank``) wins over the score.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from app.agents.builder.inefficiency import CATEGORY_WEIGHT

EFFORT_VALUE = {"low": 0.2, "medium": 0.5, "high": 0.8}
HYPOTHESIS_FACTOR = 0.7
FIT_FULL_SCORE = 0.6
MIN_CONFIDENCE = 0.2


@dataclass(frozen=True)
class Weights:
    impact: float = 0.35
    effort: float = 0.2
    confidence: float = 0.25
    fit: float = 0.2

    def total(self) -> float:
        return self.impact + self.effort + self.confidence + self.fit

    @classmethod
    def from_settings(cls, settings: Any) -> Weights:
        return cls(
            impact=settings.builder_weight_impact,
            effort=settings.builder_weight_effort,
            confidence=settings.builder_weight_confidence,
            fit=settings.builder_weight_fit,
        )


@dataclass(frozen=True)
class LinkedFinding:
    category: str
    basis: str  # sourced or hypothesis
    workflow_status: str  # confirmed or hypothesized


@dataclass(frozen=True)
class ScoreInput:
    ref: str
    title: str
    effort: str
    findings: tuple[LinkedFinding, ...]
    capability_scores: tuple[float, ...]


@dataclass(frozen=True)
class Scored:
    ref: str
    components: dict[str, float]
    score: float
    rationale: str


def components(item: ScoreInput) -> dict[str, float]:
    weight = sum(
        CATEGORY_WEIGHT.get(f.category, 0.5)
        * (1.0 if f.workflow_status == "confirmed" else HYPOTHESIS_FACTOR)
        for f in item.findings
    )
    impact = min(1.0, weight / 2)
    effort = EFFORT_VALUE.get(item.effort, 0.5)
    grounded = sum(
        1 for f in item.findings if f.basis == "sourced" or f.workflow_status == "confirmed"
    )
    confidence = (
        max(MIN_CONFIDENCE, grounded / len(item.findings)) if item.findings else MIN_CONFIDENCE
    )
    fit = min(1.0, max(item.capability_scores, default=0.0) / FIT_FULL_SCORE)
    return {
        "impact": round(impact, 4),
        "effort": round(effort, 4),
        "ease": round(1 - effort, 4),
        "confidence": round(confidence, 4),
        "fit": round(fit, 4),
    }


def rationale(item: ScoreInput, parts: dict[str, float], weights: Weights, score: float) -> str:
    confirmed = sum(1 for f in item.findings if f.workflow_status == "confirmed")
    sourced = sum(1 for f in item.findings if f.basis == "sourced")
    return (
        f"Score {score:.2f}. Impact {parts['impact']:.2f} (weight {weights.impact}) from "
        f"{len(item.findings)} linked inefficiencies, {confirmed} on confirmed workflows. "
        f"Ease {parts['ease']:.2f} (weight {weights.effort}) for {item.effort} effort. "
        f"Confidence {parts['confidence']:.2f} (weight {weights.confidence}): {sourced} sourced, "
        f"{confirmed} confirmed. Fit {parts['fit']:.2f} (weight {weights.fit}) from the best "
        f"capability match."
    )


def score_one(item: ScoreInput, weights: Weights) -> Scored:
    parts = components(item)
    total = weights.total() or 1.0
    score = (
        weights.impact * parts["impact"]
        + weights.effort * parts["ease"]
        + weights.confidence * parts["confidence"]
        + weights.fit * parts["fit"]
    ) / total
    score = round(score, 4)
    return Scored(item.ref, parts, score, rationale(item, parts, weights, score))


def rank(items: Iterable[ScoreInput], weights: Weights) -> list[Scored]:
    """Best first. Ties break on the title, so the order never depends on input order."""
    listed = list(items)
    titles = {i.ref: i.title for i in listed}
    scored = [score_one(i, weights) for i in listed]
    return sorted(scored, key=lambda s: (-s.score, titles[s.ref], s.ref))


def order_with_manual(
    scored: Sequence[tuple[str, float, int | None, str]],
) -> list[str]:
    """``(ref, score, manual_rank, title)`` -> refs in display order: manual ranks first
    (ascending),
    then the rest by score."""
    manual = sorted((m, r) for r, _, m, _ in scored if m is not None)
    rest = sorted((-s, t, r) for r, s, m, t in scored if m is None)
    return [r for _, r in manual] + [r for _, _, r in rest]
