"""Page claim extraction (4C): post-checks with scripted replies, behaviour on a replayed cassette.

The cassette ``org_research/extract_sunrise_public_school`` was seeded from hand-written model
replies (provider "fake") because no real provider key was available; re-record it with
``make test-record k=test_replayed_school`` once ``LLM_PROVIDER`` names a real provider.
"""

import json

import pytest

from app.agents.org_research.extract import (
    DEMOTED_CONFIDENCE,
    OrgBrief,
    PageInput,
    excerpt_in_page,
    extract_page_claims,
    invented_contacts,
    render,
)
from app.core.prompts import get_prompt
from app.integrations.llm.structured import LLMOutputInvalid
from evals.suites.org_research_extract import brief, pages
from tests.helpers.fake_llm import scripted
from tests.helpers.orgs import load_org

SCHOOL = load_org("sunrise_public_school")
ORG = brief(SCHOOL)
CONTACT = PageInput(SCHOOL.page_url("contact"), SCHOOL.pages["contact"], "Contact us")


def reply(*claims):
    return json.dumps({"claims": list(claims)})


def item(claim, excerpt, category="contact", confidence=0.9):
    return {"claim": claim, "category": category, "excerpt": excerpt, "confidence": confidence}


# --- Excerpt and contact checks -----------------------------------------------------------------


@pytest.mark.parametrize(
    "excerpt",
    [
        "Phone: +91 612 555 0142",
        "  phone:   +91 612 555 0142 ",  # case and whitespace do not matter
        "Office hours: Monday to Saturday,\n9 am to 1 pm",  # nor line breaks
    ],
)
def test_verbatim_excerpts_match(excerpt):
    assert excerpt_in_page(excerpt, CONTACT.text)


def test_typographic_quotes_and_dashes_match_plain_ones():
    assert excerpt_in_page("Open 9–1 “daily”", 'Open 9-1 "daily" except Sunday')


@pytest.mark.parametrize(
    "excerpt",
    [
        "Telephone: +91 612 555 0142",  # reworded
        "The office is open six days a week.",  # paraphrase
        "Phone",  # too short to vouch for anything
    ],
)
def test_reworded_or_short_excerpts_do_not_match(excerpt):
    assert not excerpt_in_page(excerpt, CONTACT.text)


def test_invented_contacts_are_found():
    assert invented_contacts("Call +91 612 555 0142 or 0612-5550142", CONTACT.text) == []
    assert invented_contacts("Call +91 612 555 9999", CONTACT.text) == ["916125559999"]
    assert invented_contacts("Mail admissions@sunrise-school.example", CONTACT.text) == [
        "admissions@sunrise-school.example"
    ]


# --- Agent with scripted replies ----------------------------------------------------------------


async def test_quoted_claims_are_sourced_with_the_page_url():
    llm = scripted(reply(item("Phone number is +91 612 555 0142.", "Phone: +91 612 555 0142")))
    result = await extract_page_claims(llm, ORG, CONTACT)
    (claim,) = result.claims
    assert claim.status == "sourced" and claim.source_url == CONTACT.url
    assert claim.source_excerpt == "Phone: +91 612 555 0142"
    assert result.demoted == 0 and result.attempts == 1
    assert llm.calls[0].json_mode and llm.calls[0].tier == "fast"


async def test_fabricated_excerpt_is_demoted_to_unverified():
    invented = item("Has a transport desk.", "Ask the transport desk for bus routes.", "services")
    llm = scripted(reply(invented))
    result = await extract_page_claims(llm, ORG, CONTACT)
    (claim,) = result.claims
    assert claim.status == "unverified"
    assert claim.source_excerpt is None  # an invented quote is never stored as a quote
    assert claim.source_url == CONTACT.url and claim.confidence == DEMOTED_CONFIDENCE
    assert result.demoted == 1 and "excerpt not found" in result.problems[0]


async def test_invented_phone_is_demoted_even_with_a_real_excerpt():
    llm = scripted(reply(item("Phone number is +91 612 555 9999.", "Phone: +91 612 555 0142")))
    (claim,) = (await extract_page_claims(llm, ORG, CONTACT)).claims
    assert claim.status == "unverified"


async def test_same_fact_twice_on_a_page_is_kept_once():
    phone = item("Phone number is +91 612 555 0142.", "Phone: +91 612 555 0142")
    result = await extract_page_claims(scripted(reply(phone, phone)), ORG, CONTACT)
    assert len(result.claims) == 1


async def test_unknown_category_is_repaired():
    bad = reply(item("Phone number is +91 612 555 0142.", "Phone: +91 612 555 0142", "phone"))
    good = reply(item("Phone number is +91 612 555 0142.", "Phone: +91 612 555 0142"))
    llm = scripted(bad, good)
    result = await extract_page_claims(llm, ORG, CONTACT)
    assert result.attempts == 2 and result.claims[0].category == "contact"


async def test_output_that_never_validates_raises():
    with pytest.raises(LLMOutputInvalid):
        await extract_page_claims(scripted("no", "no", "no"), ORG, CONTACT)


async def test_empty_page_makes_no_call():
    llm = scripted()
    result = await extract_page_claims(llm, ORG, PageInput("https://x.example/", "  \n "))
    assert result.claims == [] and llm.calls == []


async def test_long_page_is_truncated_for_the_model_but_checked_in_full():
    tail = "Our bus service covers ten routes across the city."
    page = PageInput("https://x.example/", "filler line.\n" * 200 + tail)
    llm = scripted(reply(item("Runs ten bus routes.", tail, "services")))
    result = await extract_page_claims(llm, ORG, page, max_chars=500)
    assert result.truncated and tail not in llm.calls[0].messages[-1].content
    assert "only its beginning is shown" in llm.calls[0].messages[-1].content
    assert result.claims[0].status == "sourced"


def test_prompt_is_pinned_and_names_the_organization():
    rendered = render(ORG, CONTACT)
    assert (rendered.name, rendered.version) == ("org_research", 1)
    assert rendered.hash == get_prompt("org_research", 1).hash
    assert "Sunrise Public School (Patna, IN)" in rendered.user and CONTACT.url in rendered.user
    assert "verbatim" not in rendered.user and "character for" in (rendered.system or "")


def test_org_brief_without_location():
    assert "Organization: Solo\n" in render(OrgBrief("Solo"), CONTACT).user


# --- Replay -------------------------------------------------------------------------------------


async def test_replayed_school_yields_name_services_and_contact_claims(llm_cassette):
    llm = llm_cassette("org_research/extract_sunrise_public_school")
    results = [await extract_page_claims(llm, ORG, page) for page in pages(SCHOOL)]
    claims = [c for r in results for c in r.claims]
    sourced = [c for c in claims if c.status == "sourced"]

    categories = {c.category for c in sourced}
    assert {"identity", "services", "contact"} <= categories
    assert any("Sunrise Public School" in c.claim_text for c in sourced if c.category == "identity")
    assert any("Nursery to Class 10" in c.claim_text for c in sourced if c.category == "services")
    assert any("+91 612 555 0142" in c.claim_text for c in sourced if c.category == "contact")

    for claim in sourced:  # every sourced claim quotes its own page
        page_name = claim.source_url.removeprefix(SCHOOL.website).strip("/") or "index"
        assert excerpt_in_page(claim.source_excerpt, SCHOOL.pages[page_name])
    # The recording contains one paraphrased excerpt; the post-check demotes exactly that one.
    demoted = [c for c in claims if c.status == "unverified"]
    assert [c.claim_text for c in demoted] == ["Admission forms can only be obtained on paper."]
