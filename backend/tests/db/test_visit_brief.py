"""The Institute OS field-visit brief: what it states as fact, what it warns about, isolation."""

import uuid
from datetime import UTC, datetime, timedelta

from app.models.demo import Demo
from app.models.organization_contact import OrganizationContact
from app.models.research_claim import ResearchClaim
from app.services import consent
from tests.db.test_clients import interested_lead
from tests.db.test_outreach import api_app, client, org_with_contact, tenant  # noqa: F401


def claim(org, text, status, **extra):
    return ResearchClaim(
        workspace_id=org.workspace_id,
        subject_type="organization",
        subject_id=org.id,
        claim_text=text,
        category="general",
        status=status,
        machine_status=extra.pop("machine_status", status),
        **extra,
    )


async def brief(client, headers, org_id, status=200, **params):  # noqa: F811
    resp = await client.get(f"/organizations/{org_id}/visit-brief", params=params, headers=headers)
    assert resp.status_code == status, resp.text
    return resp.json()


async def test_brief_separates_facts_from_things_to_check(client, tenant, db_session):  # noqa: F811
    org, person, _ = await interested_lead(db_session, tenant.ws_a)
    url = "https://sunrise.example.in"
    db_session.add_all(
        [
            claim(org, "Has two campuses", "sourced", source_url=url),
            claim(org, "Flagged claim", "sourced", source_url=url, flags=[{"code": "x"}]),
            claim(org, "Probably uses paper registers", "assumption"),
            claim(
                org,
                "Closed last year",
                "rejected",
                machine_status="unverified",
                reviewed_at=datetime.now(UTC),
            ),
            Demo(
                workspace_id=org.workspace_id,
                organization_id=org.id,
                scheduled_at=datetime.now(UTC) + timedelta(days=2),
            ),
            OrganizationContact(
                workspace_id=org.workspace_id,
                organization_id=org.id,
                name="Erased person",
                erased_at=datetime.now(UTC),
            ),
        ]
    )
    await db_session.commit()

    data = await brief(client, tenant.a, org.id)

    assert [c["text"] for c in data["facts"]] == ["Has two campuses"]
    assert {c["text"] for c in data["to_check"]} == {
        "Flagged claim",
        "Probably uses paper registers",
    }
    assert [c["id"] for c in data["contacts"]] == [str(person.id)]
    assert data["contacts"][0]["do_not_contact"] == []
    assert data["lead_stage"] == "interested" and data["do_not_contact"] == []
    assert data["student_strength"] is None
    assert data["messages"][0]["direction"] == "inbound"
    assert data["next_demo"] is not None
    assert (
        data["product"] == "Institute OS" and "first real-institute pilot" in data["product_status"]
    )
    assert data["questions"] and data["do_not_offer"] and data["demo_steps"]


async def test_brief_warns_about_opt_outs_and_suppressions(client, tenant, db_session):  # noqa: F811
    org, person = await org_with_contact(db_session, tenant.ws_a, whatsapp_opt_in=False)
    await consent.add_suppression(
        db_session,
        tenant.ws_a,
        channel="any",
        identifier_type="organization",
        value=str(org.id),
        reason="Asked us to stop",
        source="owner",
    )
    await db_session.commit()

    data = await brief(client, tenant.a, org.id)

    assert len(data["do_not_contact"]) == 1 and "Asked us to stop" in data["do_not_contact"][0]
    assert data["contacts"][0]["do_not_contact"] == ["The contact opted out of whatsapp."]


async def test_brief_is_scoped_and_needs_a_known_product(client, tenant, db_session):  # noqa: F811
    org, _ = await org_with_contact(db_session, tenant.ws_a)
    await brief(client, tenant.b, org.id, status=404)
    await brief(client, tenant.a, uuid.uuid4(), status=404)
    await brief(client, tenant.a, org.id, status=422, product="nope")
