"""Contacts saved by research: source, status, what is never saved, and who may be messaged."""

import uuid

import pytest
from sqlalchemy import select

from app.models.organization_contact import OrganizationContact
from app.models.organization_research import OrganizationResearch
from app.models.research_claim import ResearchClaim
from app.services import consent, privacy
from app.services.research import execute_research
from app.services.research_contacts import emails_in, find_details, phones_in
from tests.db.test_research_pipeline import (  # noqa: F401  fixtures
    SCHOOL,
    api_app,
    client,
    deps,
    school,
    sessions,
    tenant,
)
from tests.helpers.research import SiteFetcher, site_llm

CONTACT_URL = f"{SCHOOL.website}/contact"


def page(lines):
    """A site whose contact page has ``lines``, and a model that reports each as a claim."""
    import json

    from evals.suites.org_research_extract import page_reply

    fetcher = SiteFetcher(SCHOOL, extra={"contact": "\n".join(["Contact us", *lines])})
    reply = json.dumps(
        {
            "claims": [
                {"claim": f"Detail {i}", "category": "contact", "excerpt": x, "confidence": 0.9}
                for i, x in enumerate(lines)
            ]
        }
    )
    llm = site_llm(
        SCHOOL,
        page_reply,
        other=lambda _: json.dumps({"refusal": "x"}),
        overrides={"contact": reply},
    )
    return {"fetcher": fetcher, "llm": llm}


async def research(db_session, org, sessions, **options):  # noqa: F811
    run = OrganizationResearch(workspace_id=org.workspace_id, organization_id=org.id)
    db_session.add(run)
    await db_session.commit()
    run = await execute_research(db_session, run, deps(sessions, **options))
    assert run.status == "succeeded", run.error
    return run


async def saved(db_session, org):
    rows = await db_session.scalars(
        select(OrganizationContact).where(OrganizationContact.organization_id == org.id)
    )
    return {c.email or c.phone: c for c in rows}


LINES = [
    "Email: office@sunrise-school.example",
    "Admissions: sunriseschool@gmail.com",
    "Phone: +91 98765 43210, Fax: 0612 2555143",
    "Website by hello@webmaker.example",
]


async def test_research_saves_public_contacts_with_source_and_status(
    db_session,
    school,  # noqa: F811
    sessions,  # noqa: F811
):
    await research(db_session, school, sessions, **page(LINES))
    contacts = await saved(db_session, school)

    assert set(contacts) == {
        "office@sunrise-school.example",
        "sunriseschool@gmail.com",
        "+919876543210",
        "hello@webmaker.example",
    }
    office = contacts["office@sunrise-school.example"]
    assert office.source == "research" and office.source_url == CONTACT_URL
    assert office.verification_status == "found" and office.is_publicly_listed
    assert contacts["sunriseschool@gmail.com"].verification_status == "found"
    other = contacts["hello@webmaker.example"]
    assert other.verification_status == "needs_check" and not other.is_publicly_listed
    assert "another domain" in other.verification_note

    # Nothing is an opt-in, and a doubtful address cannot be emailed.
    phone = contacts["+919876543210"]
    for channel in ("whatsapp", "sms", "voice"):
        assert not (await consent.can_contact(db_session, school, phone, channel)).allowed
    blocked = await consent.can_contact(db_session, school, other, "email")
    assert "no_consent_basis" in [b.code for b in blocked.blocks]
    allowed = await consent.can_contact(db_session, school, office, "email")
    assert "no_consent_basis" not in [b.code for b in allowed.blocks]


async def test_running_again_respects_what_people_did(
    db_session,
    tenant,  # noqa: F811
    school,  # noqa: F811
    sessions,  # noqa: F811
    client,  # noqa: F811
):
    manual = OrganizationContact(
        workspace_id=school.workspace_id,
        organization_id=school.id,
        name="Office",
        email="office@sunrise-school.example",
    )
    db_session.add(manual)
    await db_session.commit()
    await research(db_session, school, sessions, **page(LINES))
    contacts = await saved(db_session, school)
    assert contacts["office@sunrise-school.example"].id == manual.id
    assert manual.name == "Office" and manual.source == "manual" and manual.source_url is None

    base = f"/organizations/{school.id}/contacts"
    gone = contacts["hello@webmaker.example"].id
    deleted = await client.delete(f"{base}/{gone}", headers=tenant.headers_a)
    assert deleted.status_code == 204
    await privacy.erase_contact(
        db_session, school.workspace_id, contacts["sunriseschool@gmail.com"], reason="asked"
    )
    edited = await client.patch(
        f"{base}/{contacts['+919876543210'].id}",
        json={"phone": "+919876543211"},
        headers=tenant.headers_a,
    )
    body = edited.json()
    assert body["source_url"] is None and body["verification_status"] == "not_checked"

    await research(db_session, school, sessions, **page(LINES))
    again = await saved(db_session, school)
    assert set(again) == {"office@sunrise-school.example", "+919876543211", None}


async def test_a_person_verifies_a_doubtful_contact(
    db_session,
    tenant,  # noqa: F811
    school,  # noqa: F811
    sessions,  # noqa: F811
    client,  # noqa: F811
):
    await research(db_session, school, sessions, **page(LINES))
    contact = (await saved(db_session, school))["hello@webmaker.example"]
    url = f"/organizations/{school.id}/contacts/{contact.id}"
    body = (await client.patch(url, json={"verified": True}, headers=tenant.headers_a)).json()
    assert body["verification_status"] == "verified" and body["verified_at"]
    assert body["is_publicly_listed"] and body["verification_note"] is None
    assert body["source_url"] == CONTACT_URL
    other = await client.patch(url, json={"verified": True}, headers=tenant.headers_b)
    assert other.status_code == 404


def claim(excerpt, **values):
    base = {
        "category": "contact",
        "status": "sourced",
        "source_url": CONTACT_URL,
        "source_excerpt": excerpt,
        "claim_text": "The office email is invented@sunrise-school.example",
        "flags": [],
        "edited": False,
    }
    return ResearchClaim(id=uuid.uuid4(), **{**base, **values})


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({}, None),
        ({"category": "people"}, "named person"),
        ({"flags": [{"code": "contradiction", "message": "Differs."}]}, "Differs."),
        ({"flags": [{"code": "conflicting_phone", "message": "Two."}]}, None),
        ({"category": "people", "status": "confirmed"}, None),
    ],
)
def test_doubts(values, expected):
    (found,) = find_details(
        [claim("Mail office@sunrise-school.example", **values)],
        domain="sunrise-school.example",
        inferred=False,
        region="IN",
    )
    assert found.value == "office@sunrise-school.example"  # never the model's own wording
    assert (found.doubt is None) if expected is None else expected in found.doubt


def test_an_inferred_website_and_unusable_claims():
    options = {"domain": "sunrise-school.example", "region": "IN"}
    text = "Mail office@sunrise-school.example"
    (found,) = find_details([claim(text)], inferred=True, **options)
    assert "found by search" in found.doubt
    for values in (
        {"status": "unverified"},
        {"status": "rejected"},
        {"source_excerpt": None},
        {"category": "history"},
        {"flags": [{"code": "excerpt_missing", "message": "x"}]},
    ):
        assert find_details([claim(text, **values)], inferred=False, **options) == []


def test_reading_details_from_text():
    assert phones_in("Call 98765 43210 / 9876543211. Session 2026-2027, PIN 847203", "IN") == [
        "+919876543210",
        "+919876543211",
    ]
    assert phones_in("Fax: 98765 43210", "IN") == []
    assert emails_in("Write to Office@School.example.") == ["office@school.example"]


async def test_a_contact_a_person_entered_is_messaged_before_a_found_one(
    db_session,
    school,  # noqa: F811
):
    ids = [uuid.UUID(int=n) for n in (1, 2, 3)]  # equal times: only the order of trust decides
    for row_id, status in zip(ids, ("needs_check", "found", "not_checked"), strict=True):
        db_session.add(
            OrganizationContact(
                id=row_id,
                workspace_id=school.workspace_id,
                organization_id=school.id,
                email=f"{status}@sunrise-school.example",
                is_publicly_listed=True,
                verification_status=status,
            )
        )
    await db_session.commit()
    order = [c.id for c in await consent.contacts_of(db_session, school)]
    assert order == ids[::-1]
    best, _ = await consent.best_contact(db_session, school, "email")
    assert best.id == ids[2]
