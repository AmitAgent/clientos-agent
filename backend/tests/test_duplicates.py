"""Pure unit tests for the duplicate matcher (2F). No database needed."""

import uuid

import pytest

from app.services.duplicates import (
    SAME_DOMAIN,
    SAME_NAME_CITY_UNKNOWN,
    SAME_PHONE,
    SIMILAR_NAME_SAME_CITY,
    UNKNOWN_CITY_MAX_SCORE,
    DuplicateConfig,
    DuplicateIndex,
    OrgSnapshot,
    Probe,
    city_key,
    comparable_name,
    name_similarity,
)
from app.services.normalization import normalize_name
from tests.fixtures.duplicate_names import MATCH_PAIRS, NON_MATCH_PAIRS


def snap(name: str, city: str | None = "Patna", domain=None, phone=None) -> OrgSnapshot:
    normalized = normalize_name(name)
    return OrgSnapshot(
        id=uuid.uuid4(),
        name=name,
        comparable=comparable_name(normalized),
        city_key=city_key(city),
        city=city,
        domain=domain,
        phone=phone,
    )


def probe(name: str, city: str | None = "Patna", domain=None, phone=None) -> Probe:
    return Probe(normalize_name(name), city, domain, phone)


def index(*snaps: OrgSnapshot, config: DuplicateConfig | None = None) -> DuplicateIndex:
    return DuplicateIndex(list(snaps), config or DuplicateConfig())


def test_initials_written_with_dots_are_joined():
    assert comparable_name(normalize_name("A.B.C. Public School")) == "abc public school"
    assert comparable_name("d p s delhi public") == "dps delhi public"


@pytest.mark.parametrize(("a", "b"), MATCH_PAIRS)
def test_fixture_pairs_that_must_match(a, b):
    found = index(snap(a)).find(probe(b))

    assert len(found) == 1
    assert found[0].reasons[0].code == SIMILAR_NAME_SAME_CITY
    assert found[0].score >= DuplicateConfig().name_threshold


@pytest.mark.parametrize(("a", "b"), NON_MATCH_PAIRS)
def test_fixture_pairs_that_must_not_match(a, b):
    assert index(snap(a)).find(probe(b)) == []


def test_different_cities_never_match_on_name_alone():
    existing = snap("ABC Public School", city="Patna")

    assert index(existing).find(probe("ABC Public School", city="Lucknow")) == []


def test_city_comparison_ignores_case_and_punctuation():
    existing = snap("ABC Public School", city="PATNA.")

    assert len(index(existing).find(probe("ABC Public School", city="patna"))) == 1


def test_same_domain_is_always_flagged_even_with_unrelated_names_and_cities():
    existing = snap("Totally Different Name", city="Delhi", domain="abc.example.com")

    found = index(existing).find(probe("ABC Public School", city="Patna", domain="abc.example.com"))

    assert [(m.score, m.reasons[0].code) for m in found] == [(100, SAME_DOMAIN)]


def test_same_phone_is_flagged():
    existing = snap("Other Name", city="Delhi", phone="+919876543210")

    found = index(existing).find(probe("ABC", city="Patna", phone="+919876543210"))

    assert [(m.score, m.reasons[0].code) for m in found] == [(95, SAME_PHONE)]


def test_one_organization_with_several_signals_has_one_match_with_all_reasons():
    existing = snap("ABC Public School", domain="abc.example.com", phone="+919876543210")

    found = index(existing).find(
        probe("ABC Public School", domain="abc.example.com", phone="+919876543210")
    )

    assert len(found) == 1
    # Reasons are ordered by score: domain (100), identical name (100), phone (95).
    assert [r.code for r in found[0].reasons] == [SAME_DOMAIN, SIMILAR_NAME_SAME_CITY, SAME_PHONE]
    assert found[0].score == 100


def test_unknown_city_needs_near_identical_names_and_is_capped():
    existing = snap("ABC Public School", city=None)

    exact = index(existing).find(probe("ABC Public School", city="Patna"))
    typo = index(existing).find(probe("ABC Public Schol", city="Patna"))

    assert [(m.score, m.reasons[0].code) for m in exact] == [
        (UNKNOWN_CITY_MAX_SCORE, SAME_NAME_CITY_UNKNOWN)
    ]
    assert typo == []


def test_probe_without_a_city_is_checked_against_every_organization_strictly():
    found = index(snap("ABC Public School", city="Patna")).find(probe("ABC Public School", None))

    assert [m.reasons[0].code for m in found] == [SAME_NAME_CITY_UNKNOWN]


def test_the_organization_itself_is_excluded():
    existing = snap("ABC Public School")

    found = index(existing).find(
        Probe(normalize_name("ABC Public School"), "Patna", exclude_id=existing.id)
    )

    assert found == []


def test_results_are_best_first_and_capped():
    snaps = [snap(f"Sunrise Public School {'x' * i}") for i in range(5)]
    strong = snap("Sunrise Public School")

    found = index(*snaps, strong, config=DuplicateConfig(name_threshold=50, max_results=3)).find(
        probe("Sunrise Public School")
    )

    assert len(found) == 3
    assert found[0].organization_id == strong.id
    assert [m.score for m in found] == sorted((m.score for m in found), reverse=True)


def test_threshold_is_configurable():
    existing = snap("Sunrise Public School")
    candidate = probe("Sunrise Public College")

    assert index(existing).find(candidate) == []
    loose = index(existing, config=DuplicateConfig(name_threshold=80)).find(candidate)
    assert len(loose) == 1
    assert loose[0].score == round(
        name_similarity("sunrise public school", "sunrise public college")
    )
