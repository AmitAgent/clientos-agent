"""Response classification agent (11B) on the labeled fixture set (tests/fixtures/messages.jsonl:
67 messages, 12 labels, English, Hindi and Hinglish).

Each case runs the rules, then the model when no rule applies, exactly as the pipeline does.
Checks: the label (after the low-confidence mapping) is the expected one; for opt-outs and
complaints the label is never mapped away (recall matters most there); the evidence, when given,
is copied from the message. With the fake provider the canned reply is the expected label, so a
fake run tests the suite and the post-checks, not the model.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agents.conversation.classify import Classification, by_rule, classify_message, contains
from app.integrations.llm.base import LLMClient
from evals.harness import CaseOutput, Check, EvalCase, EvalSuite
from tests.helpers.orgs import SampleOrg

FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "messages.jsonl"
# Target thresholds (docs/EVAL_NOTES.md): overall accuracy, and recall on the labels that stop
# outreach or need the owner.
TARGET_ACCURACY = 0.85
TARGET_STOP_RECALL = 0.95


def load_messages() -> list[dict[str, Any]]:
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line]


def _case(row: dict[str, Any]) -> EvalCase:
    async def run(llm: LLMClient, org: SampleOrg) -> CaseOutput:
        ruled = by_rule(
            row["text"],
            auto_reply=bool(row.get("auto_reply")),
            auto_reason=row.get("auto_reason"),
            stop=bool(row.get("stop")),
        )
        if ruled is not None:
            return CaseOutput(ruled)
        result = await classify_message(llm, row["text"], channel="email")
        return CaseOutput(result, result.usage, 0.0, result.attempts)

    def score(result: Classification, org: SampleOrg) -> list[Check]:
        checks = [Check(f"label is {row['label']}", result.label == row["label"], result.label)]
        if row["label"] in ("opt_out", "complaint"):
            checks.append(
                Check("stop label not lost", result.raw_label == row["label"], result.raw_label)
            )
        if result.evidence:
            checks.append(Check("evidence is quoted", contains(row["text"], result.evidence)))
        return checks

    def fake(org: SampleOrg) -> list[str]:
        return [
            json.dumps(
                {
                    "label": row["label"],
                    "confidence": 0.9,
                    "evidence": row["text"],
                    "objection": row.get("objection"),
                    "language": row["lang"],
                    "reason": "fixture",
                }
            )
        ]

    return EvalCase(f"{row['id']} ({row['lang']})", "sunrise_public_school", run, score, fake)


SUITE = EvalSuite(
    name="conversation_classify",
    description="Response classification (11B) on 67 labeled replies in English, Hindi and mixed.",
    cases=[_case(row) for row in load_messages()],
)
