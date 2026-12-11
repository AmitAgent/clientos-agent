"""Lead stages and the allowed moves between them (7A).

Eleven stages, in pipeline order. The product README that first listed them is not in the
repository; this list is the source of truth (docs/ARCHITECTURE.md, "Leads and CRM").

Rules:

* Forward moves follow the pipeline; a stage may be skipped where the owner can legitimately do
  so (contacting a lead before a proposal is ready, a demo booked straight after contact).
* Every open stage can move to ``rejected`` or ``do_not_contact``. Both need a reason.
* ``converted`` is final here; conversion to a client is 18A.
* ``rejected`` can be reopened to ``discovered`` or ``researched``.
* ``do_not_contact`` can only go back to ``discovered``, and that move also needs a reason,
  because it overrides an opt-out (the send policy in 8G still checks suppression).
"""

from __future__ import annotations

from enum import StrEnum

from app.core.errors import AppError


class LeadStage(StrEnum):
    DISCOVERED = "discovered"
    RESEARCHED = "researched"
    SOLUTION_PREPARED = "solution_prepared"
    CONTACTED = "contacted"
    REPLIED = "replied"
    INTERESTED = "interested"
    HUMAN_INTERVENTION = "human_intervention"
    DEMO_SCHEDULED = "demo_scheduled"
    CONVERTED = "converted"
    REJECTED = "rejected"
    DO_NOT_CONTACT = "do_not_contact"


S = LeadStage

LABELS: dict[LeadStage, str] = {
    S.DISCOVERED: "Discovered",
    S.RESEARCHED: "Researched",
    S.SOLUTION_PREPARED: "Solution prepared",
    S.CONTACTED: "Contacted",
    S.REPLIED: "Replied",
    S.INTERESTED: "Interested",
    S.HUMAN_INTERVENTION: "Human intervention required",
    S.DEMO_SCHEDULED: "Demo scheduled",
    S.CONVERTED: "Converted",
    S.REJECTED: "Rejected",
    S.DO_NOT_CONTACT: "Do not contact",
}

CLOSED = frozenset({S.CONVERTED, S.REJECTED, S.DO_NOT_CONTACT})
EXITS = frozenset({S.REJECTED, S.DO_NOT_CONTACT})

_FORWARD: dict[LeadStage, set[LeadStage]] = {
    S.DISCOVERED: {S.RESEARCHED, S.CONTACTED},
    S.RESEARCHED: {S.SOLUTION_PREPARED, S.CONTACTED},
    S.SOLUTION_PREPARED: {S.RESEARCHED, S.CONTACTED},
    S.CONTACTED: {S.REPLIED, S.INTERESTED, S.HUMAN_INTERVENTION, S.DEMO_SCHEDULED},
    S.REPLIED: {S.CONTACTED, S.INTERESTED, S.HUMAN_INTERVENTION, S.DEMO_SCHEDULED},
    S.INTERESTED: {S.HUMAN_INTERVENTION, S.DEMO_SCHEDULED, S.CONVERTED},
    S.HUMAN_INTERVENTION: {S.CONTACTED, S.INTERESTED, S.DEMO_SCHEDULED, S.CONVERTED},
    S.DEMO_SCHEDULED: {S.INTERESTED, S.HUMAN_INTERVENTION, S.CONVERTED},
    S.CONVERTED: set(),
    S.REJECTED: {S.DISCOVERED, S.RESEARCHED},
    S.DO_NOT_CONTACT: {S.DISCOVERED},
}

TRANSITIONS: dict[LeadStage, frozenset[LeadStage]] = {
    stage: frozenset(targets | (set() if stage in CLOSED else set(EXITS)))
    for stage, targets in _FORWARD.items()
}

MIN_REASON = 5


def reason_required(current: LeadStage, target: LeadStage) -> bool:
    return target in EXITS or current == S.DO_NOT_CONTACT


def parse(stage: str) -> LeadStage:
    try:
        return LeadStage(stage)
    except ValueError:
        raise AppError("unknown_stage", f"Unknown lead stage '{stage}'.", 422) from None


def check_transition(current: str, target: str, reason: str | None) -> str | None:
    """Raise AppError unless ``current -> target`` is allowed. Returns the cleaned reason."""
    source, destination = parse(current), parse(target)
    if source == destination:
        raise AppError("same_stage", f"The lead is already {LABELS[source]}.", 409)
    if destination not in TRANSITIONS[source]:
        allowed = ", ".join(LABELS[s] for s in LeadStage if s in TRANSITIONS[source]) or "none"
        raise AppError(
            "illegal_transition",
            f"A lead cannot move from {LABELS[source]} to {LABELS[destination]}. "
            f"Allowed: {allowed}.",
            422,
        )
    cleaned = (reason or "").strip() or None
    if reason_required(source, destination) and (cleaned is None or len(cleaned) < MIN_REASON):
        raise AppError(
            "reason_required",
            f"Moving a lead to {LABELS[destination]} needs a reason "
            f"(at least {MIN_REASON} characters)."
            if destination in EXITS
            else f"Leaving {LABELS[source]} needs a reason (at least {MIN_REASON} characters).",
            422,
        )
    return cleaned


def matrix() -> list[dict[str, object]]:
    """The stages with labels and allowed moves, for the API and the UI."""
    return [
        {
            "stage": stage.value,
            "label": LABELS[stage],
            "closed": stage in CLOSED,
            "to": [s.value for s in LeadStage if s in TRANSITIONS[stage]],
            "reason_required_to": [
                s.value for s in LeadStage if s in TRANSITIONS[stage] and reason_required(stage, s)
            ],
        }
        for stage in LeadStage
    ]
