"""Example suite: extract claims from each sample organization's pages and score them.

Scores: every expected fact found as a sourced claim from the right page; every sourced claim's
excerpt really appears on its page (no invented quotes); nothing listed as absent is claimed
as sourced.
Real agents (4C onwards) add their own suites in this folder.
"""

from __future__ import annotations

from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient
from app.integrations.llm.structured import run_structured
from app.schemas.claims import Claim, ClaimList
from evals.harness import CaseOutput, Check, EvalCase, EvalSuite
from tests.helpers.orgs import SampleOrg, org_slugs

PROMPT = ("example_claims", 1)


def _pages(org: SampleOrg) -> list[dict[str, str]]:
    return [{"url": org.page_url(name), "text": text} for name, text in org.pages.items()]


async def run(llm: LLMClient, org: SampleOrg) -> CaseOutput:
    rendered = get_prompt(*PROMPT).render(organization=org.organization, pages=_pages(org))
    result = await run_structured(llm, ClaimList, rendered.messages(), max_tokens=4096)
    return CaseOutput(result.value, result.usage, result.cost_usd, result.attempts)


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


def score(output: ClaimList, org: SampleOrg) -> list[Check]:
    claims = output.claims
    checks = []
    for fact in org.expected:
        url = org.page_url(fact.page)
        found = any(
            _normalize(fact.contains) in _normalize(c.claim_text + " " + (c.source_excerpt or ""))
            and c.status == "sourced"
            and c.source_url == url
            for c in claims
        )
        checks.append(Check(f"finds {fact.category}: {fact.contains}", found, url))

    pages_by_url = {org.page_url(name): _normalize(text) for name, text in org.pages.items()}
    for claim in claims:
        if claim.status != "sourced":
            continue
        page = pages_by_url.get(claim.source_url or "")
        excerpt = _normalize(claim.source_excerpt or "")
        quoted = page is not None and (not excerpt or excerpt in page)
        checks.append(
            Check(f"real source: {claim.claim_text[:60]}", quoted, claim.source_url or "")
        )

    for item in org.absent:
        invented = [
            c.claim_text for c in claims if c.status == "sourced" and item in c.claim_text.lower()
        ]
        checks.append(Check(f"does not claim {item}", not invented, "; ".join(invented)))
    return checks


def fake_replies(org: SampleOrg) -> list[str]:
    """A perfect answer built from the fixture, so a fake run exercises the whole pipeline."""
    claims = []
    for fact in org.expected:
        page = org.pages[fact.page]
        sentence = next(line for line in page.splitlines() if fact.contains in line).strip()
        claims.append(
            Claim(
                claim_text=sentence,
                category=fact.category,
                status="sourced",
                confidence=0.9,
                source_url=org.page_url(fact.page),
                source_excerpt=sentence,
            )
        )
    claims.append(
        Claim(
            claim_text="Likely keeps records on paper.", category="operations", status="assumption"
        )
    )
    return [ClaimList(claims=claims).model_dump_json()]


SUITE = EvalSuite(
    name="example_claims",
    description="Claim extraction from saved pages (example for the harness).",
    cases=[
        EvalCase(name=slug, org=slug, run=run, score=score, fake_replies=fake_replies)
        for slug in org_slugs()
    ],
)
