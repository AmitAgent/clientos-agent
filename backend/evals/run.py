"""Run eval suites and write a report (3F).

    make eval                          # every suite, fake provider (offline, free)
    make eval p=groq s=example_claims  # one suite against a real model (costs money)
    make eval p=replay                 # replay cassettes recorded earlier with record=1
    make eval p=groq record=1          # call the real model and save cassettes for replay

Reports go to evals/reports/<UTC time>-<provider>.md and .json (git-ignored). The exit code is 1
when a case crashes, or when --min-score is given and a suite scores below it.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import pkgutil
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.integrations.llm import LLMError, get_llm_client
from app.integrations.llm.base import LLMClient
from app.integrations.llm.fake import FakeLLMClient
from evals import suites
from evals.harness import Check, EvalCase, EvalSuite
from tests.helpers.fake_llm import ReplayLLMClient
from tests.helpers.orgs import load_org

ROOT = Path(__file__).resolve().parent
REPORTS = ROOT / "reports"
CASSETTES = ROOT / "cassettes"


@dataclass
class CaseResult:
    suite: str
    case: str
    passed: int = 0
    total: int = 0
    error: str | None = None
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0
    latency_ms: int = 0
    checks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def score(self) -> float:
        return self.passed / self.total if self.total else 0.0


def load_suites(names: list[str] | None) -> list[EvalSuite]:
    found = {}
    for info in pkgutil.iter_modules(suites.__path__):
        module = importlib.import_module(f"evals.suites.{info.name}")
        suite = getattr(module, "SUITE", None)
        if isinstance(suite, EvalSuite):
            found[suite.name] = suite
    if names:
        unknown = sorted(set(names) - found.keys())
        if unknown:
            raise SystemExit(
                f"Unknown suite(s): {', '.join(unknown)}. Known: {', '.join(sorted(found))}"
            )
        return [found[n] for n in names]
    return [found[n] for n in sorted(found)]


def client_for(provider: str, suite: EvalSuite, case: EvalCase, record: bool) -> LLMClient:
    org = load_org(case.org)
    cassette = CASSETTES / suite.name / f"{case.name}.json"
    if provider == "fake":
        return FakeLLMClient(list(case.fake_replies(org)))
    if provider == "replay":
        return ReplayLLMClient.replay(cassette)
    real = get_llm_client(get_settings(), provider)
    return ReplayLLMClient.record(cassette, real) if record else real


async def run_case(provider: str, suite: EvalSuite, case: EvalCase, record: bool) -> CaseResult:
    result = CaseResult(suite=suite.name, case=case.name)
    started = time.monotonic()
    llm = None
    try:
        llm = client_for(provider, suite, case, record)
        output = await case.run(llm, load_org(case.org))
        checks: list[Check] = case.score(output.value, load_org(case.org))
        result.checks = [asdict(c) for c in checks]
        result.total = len(checks)
        result.passed = sum(c.passed for c in checks)
        result.llm_calls = output.llm_calls
        result.input_tokens = output.usage.input_tokens
        result.output_tokens = output.usage.output_tokens
        result.cost_usd = output.cost_usd
    except (LLMError, ValueError) as exc:  # LLMOutputInvalid and LLMRefused are LLMErrors
        result.error = f"{type(exc).__name__}: {exc}"
    finally:
        if isinstance(llm, ReplayLLMClient):
            llm.save()
    result.latency_ms = int((time.monotonic() - started) * 1000)
    return result


def write_report(provider: str, results: list[CaseResult]) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    base = REPORTS / f"{stamp}-{provider}"
    payload = {
        "provider": provider,
        "created_at": datetime.now(UTC).isoformat(),
        "results": [{**asdict(r), "score": r.score} for r in results],
    }
    base.with_suffix(".json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [f"# Eval report: {provider}", "", f"Run at {payload['created_at']}.", ""]
    lines += ["| Suite | Case | Score | Checks | Calls | Tokens in/out | Cost (USD) | Error |"]
    lines += ["| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        cost = "unknown" if r.cost_usd is None else f"{r.cost_usd:.5f}"
        lines.append(
            f"| {r.suite} | {r.case} | {r.score:.0%} | {r.passed}/{r.total} | {r.llm_calls} | "
            f"{r.input_tokens}/{r.output_tokens} | {cost} | {r.error or ''} |"
        )
    for r in results:
        failed = [c for c in r.checks if not c["passed"]]
        if failed:
            lines += ["", f"## Failed checks: {r.suite} / {r.case}", ""]
            lines += [
                f"- {c['name']} {('(' + c['detail'] + ')') if c['detail'] else ''}" for c in failed
            ]
    base.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return base.with_suffix(".md")


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--provider", default="fake", help="fake (default), replay, or a real provider"
    )
    parser.add_argument(
        "--suite", action="append", help="suite name; repeat for several (default: all)"
    )
    parser.add_argument("--record", action="store_true", help="save cassettes from a real provider")
    parser.add_argument(
        "--min-score", type=float, default=None, help="fail if a suite scores lower"
    )
    args = parser.parse_args(argv)
    if args.record and args.provider in ("fake", "replay"):
        parser.error("--record needs a real provider, e.g. --provider groq")

    results = []
    for suite in load_suites(args.suite):
        for case in suite.cases:
            result = await run_case(args.provider, suite, case, args.record)
            results.append(result)
            status = result.error or f"{result.passed}/{result.total}"
            print(f"{suite.name}/{case.name}: {status}")

    report = write_report(args.provider, results)
    print(f"Report: {report}")
    failed = any(r.error for r in results)
    if args.min_score is not None:
        by_suite: dict[str, list[CaseResult]] = {}
        for r in results:
            by_suite.setdefault(r.suite, []).append(r)
        for name, items in by_suite.items():
            total = sum(r.total for r in items)
            score = sum(r.passed for r in items) / total if total else 0.0
            if score < args.min_score:
                print(f"{name}: score {score:.0%} is below {args.min_score:.0%}")
                failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
