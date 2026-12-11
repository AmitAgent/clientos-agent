"""Org Research Agent, page extraction (4C): one LLM call per saved page of each sample org.

Scored like ``example_claims`` (every expected fact found as a sourced claim from the right page,
every sourced excerpt really on its page, nothing absent claimed), plus: the organization's name is
found as an ``identity`` claim and no claim had to be demoted by the post-check.
"""

from __future__ import annotations

import json

from app.agents.org_research.extract import (
    OrgBrief,
    PageExtraction,
    PageInput,
    extract_page_claims,
)
from app.integrations.llm.base import LLMClient, Usage
from app.schemas.claims import ClaimList
from evals.harness import CaseOutput, Check, EvalCase, EvalSuite
from evals.suites import example_claims
from tests.helpers.orgs import SampleOrg, org_slugs


def brief(org: SampleOrg) -> OrgBrief:
    data = org.organization
    return OrgBrief(data["name"], data.get("city"), data.get("country"), data.get("website"))


def pages(org: SampleOrg) -> list[PageInput]:
    return [PageInput(org.page_url(name), text) for name, text in org.pages.items()]


async def run(llm: LLMClient, org: SampleOrg) -> CaseOutput:
    results: list[PageExtraction] = []
    for page in pages(org):
        results.append(await extract_page_claims(llm, brief(org), page))
    claims = [c for r in results for c in r.claims]
    usage = Usage(
        input_tokens=sum(r.usage.input_tokens for r in results),
        output_tokens=sum(r.usage.output_tokens for r in results),
    )
    costs = [r.cost_usd for r in results]
    cost = None if any(c is None for c in costs) else sum(c or 0.0 for c in costs)
    output = {"claims": ClaimList(claims=claims), "demoted": sum(r.demoted for r in results)}
    return CaseOutput(output, usage, cost, sum(r.attempts for r in results))


def score(output: dict, org: SampleOrg) -> list[Check]:
    claims: ClaimList = output["claims"]
    checks = example_claims.score(claims, org)
    name = org.name.lower()
    checks.append(
        Check(
            "finds the name as identity",
            any(c.category == "identity" and name in c.claim_text.lower() for c in claims.claims),
        )
    )
    checks.append(Check("nothing demoted", output["demoted"] == 0, f"{output['demoted']} demoted"))
    return checks


def _line(text: str, phrase: str) -> str:
    return next(line for line in text.splitlines() if phrase in line).strip()


def page_reply(org: SampleOrg, page_name: str) -> str:
    """A perfect model answer for one saved page, built from the fixture."""
    text = org.pages[page_name]
    claims = []
    if page_name == "index":
        first = next(line for line in text.splitlines() if line.strip()).strip()
        claims.append(
            {
                "claim": f"The organization is {org.name}.",
                "category": "identity",
                "excerpt": first,
                "confidence": 0.9,
            }
        )
    for fact in org.expected:
        if fact.page != page_name:
            continue
        sentence = _line(text, fact.contains)
        claims.append(
            {"claim": sentence, "category": fact.category, "excerpt": sentence, "confidence": 0.9}
        )
    return json.dumps({"claims": claims})


def fake_replies(org: SampleOrg) -> list[str]:
    return [page_reply(org, name) for name in org.pages]


SUITE = EvalSuite(
    name="org_research_extract",
    description="Org Research Agent: sourced claims from each saved page (4C).",
    cases=[
        EvalCase(name=slug, org=slug, run=run, score=score, fake_replies=fake_replies)
        for slug in org_slugs()
    ],
)
