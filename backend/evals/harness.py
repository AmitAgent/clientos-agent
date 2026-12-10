"""Eval framework (3F): suites of cases scored against the sample organizations.

A suite module in ``evals/suites/`` defines ``SUITE = EvalSuite(...)``. Each case runs an agent
step with an LLM client and returns the output; ``score`` turns it into named checks. With the
fake provider a case answers from ``fake_replies`` (canned model output), which tests the harness
and the scoring, not the model; with a real provider (or a recorded cassette) it measures the model.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.integrations.llm.base import LLMClient, Usage
from tests.helpers.orgs import SampleOrg


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class CaseOutput:
    value: Any
    usage: Usage = field(default_factory=Usage)
    cost_usd: float | None = 0.0
    llm_calls: int = 0


@dataclass
class EvalCase:
    name: str
    org: str  # fixture slug in tests/fixtures/orgs
    run: Callable[[LLMClient, SampleOrg], Awaitable[CaseOutput]]
    score: Callable[[Any, SampleOrg], list[Check]]
    fake_replies: Callable[[SampleOrg], list[str]]


@dataclass
class EvalSuite:
    name: str
    description: str
    cases: list[EvalCase]
