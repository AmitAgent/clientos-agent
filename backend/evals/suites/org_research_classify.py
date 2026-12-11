"""Org Research Agent, classification and summary (4E), on each sample org's expected facts.

Checks: the industry is the expected one; every Known point cites claims; nothing listed as absent
is stated as Known; the digital-maturity signals are cited; and for the school and the clinic,
whose pages describe paper forms and phone bookings, at least one manual signal is found.
"""

from __future__ import annotations

import json

from app.agents.org_research.classify import Classification, EvidenceClaim, classify_organization
from app.integrations.llm.base import LLMClient
from evals.harness import CaseOutput, Check, EvalCase, EvalSuite
from evals.suites.org_research_extract import brief
from tests.helpers.orgs import SampleOrg, org_slugs

# Acceptable industries per fixture. A YouTube teaching channel is fairly either.
EXPECTED_INDUSTRY = {
    "sunrise_public_school": {"education"},
    "lotus_family_clinic": {"healthcare"},
    "chalk_and_code_channel": {"education", "media_creator"},
}
EXPECTS_MANUAL_SIGNAL = {"sunrise_public_school", "lotus_family_clinic"}


def evidence(org: SampleOrg) -> list[EvidenceClaim]:
    """The sample organization's expected facts as sourced claims, in fixture order."""
    claims = [EvidenceClaim(f"The organization is {org.name}.", "identity", "sourced")]
    for fact in org.expected:
        line = next(x for x in org.pages[fact.page].splitlines() if fact.contains in x).strip()
        claims.append(EvidenceClaim(line, fact.category, "sourced"))
    return claims


async def run(llm: LLMClient, org: SampleOrg) -> CaseOutput:
    result = await classify_organization(llm, brief(org), evidence(org))
    return CaseOutput(result, result.usage, 0.0, result.attempts)


def score(result: Classification, org: SampleOrg) -> list[Check]:
    expected = EXPECTED_INDUSTRY.get(org.slug, set())
    checks = [
        Check(
            f"industry is one of {sorted(expected)}",
            result.industry in expected,
            result.industry,
        ),
        Check("known points cite claims", all(cited for _, cited in result.known)),
        Check("has known points", bool(result.known)),
        Check("signals cite claims", all(cited for _, cited in result.digital_signals)),
    ]
    known_text = " ".join(text.lower() for text, _ in result.known)
    for item in org.absent:
        checks.append(Check(f"does not state {item} as known", item not in known_text))
    if org.slug in EXPECTS_MANUAL_SIGNAL:
        checks.append(
            Check(
                "finds a manual signal",
                any(s.direction == "manual" for s, _ in result.digital_signals),
            )
        )
    return checks


def _n(claims: list[EvidenceClaim], phrase: str) -> int:
    return next(i for i, c in enumerate(claims, start=1) if phrase in c.text)


def fake_reply(org: SampleOrg) -> str:
    """A good answer built from the fixture, so a fake run exercises the whole pipeline."""
    claims = evidence(org)
    industry = sorted(EXPECTED_INDUSTRY[org.slug])[0]
    services = [i for i, c in enumerate(claims, start=1) if c.category == "services"]
    manual = [i for i, c in enumerate(claims, start=1) if c.category == "operations"]
    reply = {
        "industry": industry,
        "sub_industry": None,
        "industry_confidence": 0.85,
        "industry_evidence": [1, *services],
        "size": None,
        "digital_signals": [
            {"signal": claims[i - 1].text, "direction": "manual", "evidence": [i]} for i in manual
        ],
        "digital_maturity": "low" if manual else "unknown",
        "known": [{"statement": claims[i - 1].text, "evidence": [i]} for i in services],
        "assumed": [{"statement": "Records are probably kept on paper.", "reason": "Not stated."}],
    }
    return json.dumps(reply)


SUITE = EvalSuite(
    name="org_research_classify",
    description="Org Research Agent: industry, size, digital maturity and summary (4E).",
    cases=[
        EvalCase(
            name=slug,
            org=slug,
            run=run,
            score=score,
            fake_replies=lambda org: [fake_reply(org)],
        )
        for slug in org_slugs()
    ],
)
