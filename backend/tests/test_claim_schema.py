"""Claim contract rules (3E) that need no database."""

import pytest
from pydantic import ValidationError

from app.schemas.claims import Claim, ClaimList, ClaimUpdate


def test_sourced_claim_without_url_fails():
    with pytest.raises(ValidationError, match="must be inferred, assumption or unverified"):
        Claim(claim_text="Founded in 1998.", category="history", status="sourced")
    with pytest.raises(ValidationError, match="must be inferred"):
        Claim(claim_text="x", category="history", status="sourced", source_url="  ")


@pytest.mark.parametrize("status", ["inferred", "assumption", "unverified"])
def test_unsourced_claims_need_a_non_sourced_status(status):
    claim = Claim(claim_text=" About 40 staff. ", category="size", status=status)
    assert claim.source_url is None and claim.claim_text == "About 40 staff."


def test_sourced_claim_with_url():
    claim = Claim(
        claim_text="Offers classes 1-12.",
        category="services",
        status="sourced",
        confidence=0.9,
        source_url="https://school.example/about",
        source_excerpt="We offer classes from 1 to 12.",
    )
    assert claim.source_url == "https://school.example/about"


@pytest.mark.parametrize("status", ["confirmed", "rejected"])
def test_agents_cannot_output_review_statuses(status):
    with pytest.raises(ValidationError):
        Claim(claim_text="x", category="a", status=status, source_url="https://a.example")


@pytest.mark.parametrize(
    "changes",
    [
        {"source_url": "javascript:alert(1)"},
        {"source_url": "ftp://a.example/x"},
        {"confidence": 1.5},
        {"category": "Contact Info"},
        {"claim_text": "   "},
    ],
)
def test_invalid_fields(changes):
    base = {"claim_text": "x", "category": "contact", "status": "unverified"}
    with pytest.raises(ValidationError):
        Claim(**{**base, **changes})


def test_claim_list_json_schema_is_usable_for_structured_output():
    schema = ClaimList.model_json_schema()
    status = schema["$defs"]["Claim"]["properties"]["status"]
    assert set(status["enum"]) == {"sourced", "inferred", "assumption", "unverified"}


def test_update_needs_something_and_forbids_unknown_fields():
    with pytest.raises(ValidationError, match="at least one"):
        ClaimUpdate()
    with pytest.raises(ValidationError):
        ClaimUpdate(status="sourced")
    with pytest.raises(ValidationError):
        ClaimUpdate.model_validate({"status": "confirmed", "reviewed_by_id": "x"})
