"""Industry classification and context summary (4E): taxonomy, post-checks and a replayed run.

The cassette ``org_research/classify_sunrise_public_school`` was seeded from a hand-written model
reply (provider "fake") because no real provider key was available; re-record it with
``make test-record k=test_replayed_school_classifies`` once ``LLM_PROVIDER`` names a real provider.
"""

import json

import pytest

from app.agents.org_research.classify import (
    UNCITED_CONFIDENCE,
    ClassificationOutput,
    EvidenceClaim,
    classify_organization,
    post_check,
    render,
    usable,
)
from app.services.taxonomy import TaxonomyError, get_taxonomy, load_taxonomy, parse_taxonomy
from evals.suites.org_research_classify import evidence
from evals.suites.org_research_extract import brief
from tests.helpers.fake_llm import scripted
from tests.helpers.orgs import load_org

SCHOOL = load_org("sunrise_public_school")
CLAIMS = evidence(SCHOOL)
TAXONOMY = get_taxonomy()


def output(**values):
    base = {"industry": "education", "industry_confidence": 0.9, "industry_evidence": [2]}
    return ClassificationOutput.model_validate({**base, **values})


# --- Taxonomy -----------------------------------------------------------------------------------


def test_taxonomy_file_loads_with_unknown_and_target_industries():
    taxonomy = load_taxonomy()
    ids = {i.id for i in taxonomy.industries}
    assert {"education", "healthcare", "media_creator", "unknown"} <= ids
    assert taxonomy.get("education").sub("k12_school").label == "School (K-12)"
    assert taxonomy.get("unknown").sub_industries == ()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"industries": []}, "'unknown' is required"),
        ({"industries": "x"}, "needs a list"),
        (
            {"industries": [{"id": "a", "label": "A", "description": "d"}] * 2},
            "used twice",
        ),
        ({"industries": [{"id": "Bad Id", "label": "A", "description": "d"}]}, "lowercase"),
        ({"industries": [{"id": "a", "label": "", "description": "d"}]}, "'label'"),
        (
            {
                "industries": [
                    {
                        "id": "unknown",
                        "label": "U",
                        "description": "d",
                        "sub_industries": [{"id": "x", "label": "X", "description": "d"}],
                    }
                ]
            },
            "must not have sub-industries",
        ),
    ],
)
def test_malformed_taxonomy_is_refused(data, message):
    with pytest.raises(TaxonomyError, match=message):
        parse_taxonomy(data)


def test_missing_taxonomy_file(tmp_path):
    with pytest.raises(TaxonomyError, match="does not exist"):
        load_taxonomy(tmp_path / "nope.yaml")


# --- Post-checks --------------------------------------------------------------------------------


def test_valid_answer_is_kept_with_its_evidence():
    result = post_check(output(sub_industry="k12_school"), CLAIMS, TAXONOMY)
    assert (result.industry, result.sub_industry, result.industry_confidence) == (
        "education",
        "k12_school",
        0.9,
    )
    assert result.industry_evidence == [CLAIMS[1]] and result.adjustments == []


@pytest.mark.parametrize(
    ("values", "adjustment"),
    [
        ({"industry": "space_travel"}, "not in the taxonomy"),
        ({"industry_evidence": []}, "cited no claim"),
        ({"industry_evidence": [99]}, "cited no claim"),  # a number that is not a claim
        ({"industry_confidence": 0.3}, "below confidence"),
    ],
)
def test_unsupported_industry_becomes_unknown(values, adjustment):
    result = post_check(output(**values), CLAIMS, TAXONOMY)
    assert result.industry == "unknown" and result.sub_industry is None
    assert adjustment in result.adjustments[0]


def test_sub_industry_must_belong_to_the_industry():
    result = post_check(output(sub_industry="clinic"), CLAIMS, TAXONOMY)
    assert result.industry == "education" and result.sub_industry is None
    assert "not under 'education'" in result.adjustments[0]


def test_known_point_without_a_real_citation_moves_to_assumed():
    result = post_check(
        output(
            known=[
                {"statement": "Teaches Nursery to Class 10.", "evidence": [2]},
                {"statement": "Runs a bus service.", "evidence": [42]},
            ],
            assumed=[{"statement": "Uses paper registers.", "reason": "Not stated."}],
        ),
        CLAIMS,
        TAXONOMY,
    )
    assert [text for text, _ in result.known] == ["Teaches Nursery to Class 10."]
    assert result.assumed == [
        ("Runs a bus service.", "No research claim states it."),
        ("Uses paper registers.", "Not stated."),
    ]


def test_size_range_rules():
    cited = post_check(
        output(
            size={"min": 1100, "max": 1300, "unit": "Students", "confidence": 0.8, "evidence": [4]}
        ),
        CLAIMS,
        TAXONOMY,
    )
    assert (cited.size_min, cited.size_max, cited.size_unit, cited.size_basis) == (
        1100,
        1300,
        "students",
        "sourced",
    )
    guessed = post_check(
        output(size={"min": 500, "max": 900, "unit": "students", "confidence": 0.7}),
        CLAIMS,
        TAXONOMY,
    )
    assert guessed.size_basis == "assumed" and guessed.size_confidence == UNCITED_CONFIDENCE
    upside_down = post_check(
        output(size={"min": 900, "max": 500, "unit": "students", "confidence": 0.7}),
        CLAIMS,
        TAXONOMY,
    )
    assert upside_down.size_min is None and "min is above max" in upside_down.adjustments[0]


def test_signals_need_citations_and_maturity_needs_signals():
    result = post_check(
        output(
            digital_signals=[{"signal": "Uses an app", "direction": "digital", "evidence": [77]}],
            digital_maturity="high",
        ),
        CLAIMS,
        TAXONOMY,
    )
    assert result.digital_signals == [] and result.digital_maturity == "unknown"


def test_only_sourced_inferred_and_confirmed_claims_are_evidence():
    claims = [
        EvidenceClaim("a", "services", status)
        for status in ("sourced", "inferred", "confirmed", "unverified", "assumption", "rejected")
    ]
    assert [c.status for c in usable(claims)] == ["sourced", "inferred", "confirmed"]


# --- Agent --------------------------------------------------------------------------------------


async def test_insufficient_data_is_unknown_without_a_model_call():
    llm = scripted()
    few = [CLAIMS[0], EvidenceClaim("Maybe a school.", "identity", "assumption")]
    result = await classify_organization(llm, brief(SCHOOL), few, min_claims=3)
    assert result.industry == "unknown" and not result.called_model and llm.calls == []
    assert "Not enough research" in result.note


async def test_model_answering_unknown_is_respected():
    llm = scripted(json.dumps({"industry": "unknown", "industry_confidence": 0.2}))
    result = await classify_organization(llm, brief(SCHOOL), CLAIMS)
    assert result.industry == "unknown" and result.called_model
    assert result.note == "The claims do not show clearly what the organization does."


def test_prompt_lists_numbered_claims_and_the_taxonomy():
    rendered = render(brief(SCHOOL), CLAIMS, TAXONOMY)
    assert (rendered.name, rendered.version) == ("org_research_classify", 1)
    assert "2. [services, sourced] We are a co-educational" in rendered.user
    assert "- education: Teaches students or learners. Sub-industries: k12_school" in rendered.user
    assert "- unknown:" in rendered.user


async def test_replayed_school_classifies_as_education(llm_cassette):
    llm = llm_cassette("org_research/classify_sunrise_public_school")
    result = await classify_organization(llm, brief(SCHOOL), CLAIMS)
    assert (result.industry, result.sub_industry) == ("education", "k12_school")
    assert (result.size_min, result.size_max, result.size_unit) == (1100, 1300, "students")
    assert result.size_basis == "sourced" and result.digital_maturity == "low"
    assert all(s.direction == "manual" for s, _ in result.digital_signals)
    assert all(cited for _, cited in result.known)
    # The recording cites a claim that does not exist for one point; it ends up as an assumption.
    assert ("Has a transport service for students.", "No research claim states it.") in (
        result.assumed
    )
