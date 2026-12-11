"""Leads and CRM (7A, 7B) through the API: automatic leads, stage hooks, manual moves, the
timeline, owners and notes, filters, merges, backfill and tenant isolation."""

from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.events import PROPOSAL_APPROVED, RESEARCH_COMPLETED, dispatcher
from app.db.session import get_session
from app.main import create_app
from app.models.lead import Lead
from app.models.organization import Organization
from app.models.organization_research import OrganizationResearch
from app.services.auth import create_user
from app.services.leads import backfill
from app.services.security import create_access_token
from app.services.tenancy import create_workspace

PASSWORD = "correct horse battery"


@pytest.fixture
def api_app(db_session):
    application = create_app()

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    return application


@pytest.fixture
async def client(api_app):
    transport = httpx.ASGITransport(app=api_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def tenant(db_session):
    user = await create_user(db_session, "owner@example.com", PASSWORD, "Owner")
    ws_a = await create_workspace(db_session, "A", user)
    ws_b = await create_workspace(db_session, "B", user)
    token = create_access_token(user.id, get_settings())

    def headers(workspace):
        return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace.id)}

    return SimpleNamespace(a=headers(ws_a), b=headers(ws_b), ws_a=ws_a.id, ws_b=ws_b.id, user=user)


async def create_org(client, headers, name, **body):
    resp = await client.post("/organizations", json={"name": name, **body}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def lead_of(client, headers, org_id, status=200):
    resp = await client.get(f"/organizations/{org_id}/lead", headers=headers)
    assert resp.status_code == status, resp.text
    return resp.json()


async def move(client, headers, lead_id, stage, reason=None, status=200):
    body = {"stage": stage, **({"reason": reason} if reason is not None else {})}
    resp = await client.post(f"/leads/{lead_id}/stage", json=body, headers=headers)
    assert resp.status_code == status, resp.text
    return resp.json()


async def timeline(client, headers, lead_id):
    resp = await client.get(f"/leads/{lead_id}/activities", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- 7A: rules ----------------------------------------------------------------------------------


async def test_new_organization_gets_a_lead_at_discovered(client, tenant):
    org = await create_org(client, tenant.a, "Sunrise Public School", city="Patna")
    lead = await lead_of(client, tenant.a, org["id"])
    assert lead["stage"] == "discovered"
    assert lead["stage_label"] == "Discovered"
    assert lead["organization"]["name"] == "Sunrise Public School"
    assert lead["owner_id"] == str(tenant.user.id)  # the workspace's only member
    assert lead["source"] == "manual"
    (created,) = await timeline(client, tenant.a, lead["id"])
    assert created["kind"] == "created" and created["actor"] == "system"


async def test_second_active_lead_is_rejected(client, tenant, db_session):
    org = await create_org(client, tenant.a, "Lotus Clinic")
    resp = await client.post("/leads", json={"organization_id": org["id"]}, headers=tenant.a)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "lead_exists"

    # The database enforces it too.
    db_session.add(Lead(workspace_id=tenant.ws_a, organization_id=org["id"], stage="discovered"))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_illegal_move_is_refused_with_the_allowed_stages(client, tenant):
    org = await create_org(client, tenant.a, "Chalk and Code")
    lead = await lead_of(client, tenant.a, org["id"])
    resp = await client.post(
        f"/leads/{lead['id']}/stage", json={"stage": "converted"}, headers=tenant.a
    )
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "illegal_transition"
    assert "Discovered to Converted" in error["message"] and "Researched" in error["message"]
    assert (await lead_of(client, tenant.a, org["id"]))["stage"] == "discovered"
    assert len(await timeline(client, tenant.a, lead["id"])) == 1  # nothing written


async def test_rejected_and_do_not_contact_need_a_reason(client, tenant):
    org = await create_org(client, tenant.a, "Green Valley School")
    lead = await lead_of(client, tenant.a, org["id"])
    resp = await client.post(
        f"/leads/{lead['id']}/stage", json={"stage": "rejected"}, headers=tenant.a
    )
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "reason_required"
    moved = await move(client, tenant.a, lead["id"], "do_not_contact", "Asked not to be contacted")
    assert moved["stage"] == "do_not_contact"
    assert moved["stage_reason"] == "Asked not to be contacted"
    await move(client, tenant.a, lead["id"], "discovered", status=422)
    reopened = await move(client, tenant.a, lead["id"], "discovered", "They asked for a demo")
    assert reopened["stage"] == "discovered" and reopened["stage_reason"] == "They asked for a demo"


# --- 7B: hooks, timeline, owners ----------------------------------------------------------------


async def test_completed_research_advances_the_stage_once(client, tenant):
    org = await create_org(client, tenant.a, "Sunrise Public School")
    payload = {
        "workspace_id": str(tenant.ws_a),
        "organization_id": org["id"],
        "research_id": "r1",
        "status": "failed",
    }
    await dispatcher.publish(RESEARCH_COMPLETED, payload)
    assert (await lead_of(client, tenant.a, org["id"]))["stage"] == "discovered"

    await dispatcher.publish(RESEARCH_COMPLETED, {**payload, "status": "succeeded"})
    lead = await lead_of(client, tenant.a, org["id"])
    assert lead["stage"] == "researched"
    latest = (await timeline(client, tenant.a, lead["id"]))[0]
    assert latest["kind"] == "stage_changed" and latest["actor"] == "system"
    assert latest["data"]["why"] == "Research completed" and latest["data"]["research_id"] == "r1"

    # A lead the owner moved on is never pulled back by a later research run.
    await move(client, tenant.a, lead["id"], "contacted")
    await dispatcher.publish(RESEARCH_COMPLETED, {**payload, "status": "succeeded"})
    assert (await lead_of(client, tenant.a, org["id"]))["stage"] == "contacted"


async def test_approved_proposal_marks_the_solution_prepared(client, tenant):
    org = await create_org(client, tenant.a, "Lotus Clinic")
    payload = {"workspace_id": str(tenant.ws_a), "organization_id": org["id"], "proposal_id": "p"}
    await dispatcher.publish(PROPOSAL_APPROVED, payload)
    assert (await lead_of(client, tenant.a, org["id"]))["stage"] == "solution_prepared"


async def test_hook_creates_a_missing_lead_before_advancing(client, tenant, db_session):
    org = Organization(workspace_id=tenant.ws_a, name="Old Org", normalized_name="old org")
    db_session.add(org)
    await db_session.commit()  # inserted directly: no organization.created event
    await lead_of(client, tenant.a, org.id, status=404)
    await dispatcher.publish(
        RESEARCH_COMPLETED,
        {"workspace_id": str(tenant.ws_a), "organization_id": str(org.id), "status": "succeeded"},
    )
    lead = await lead_of(client, tenant.a, org.id)
    assert lead["stage"] == "researched"
    kinds = [a["kind"] for a in await timeline(client, tenant.a, lead["id"])]
    assert kinds == ["stage_changed", "created"]


async def test_timeline_lists_every_change(client, tenant):
    org = await create_org(client, tenant.a, "Chalk and Code")
    lead = await lead_of(client, tenant.a, org["id"])
    await move(client, tenant.a, lead["id"], "researched")
    await move(client, tenant.a, lead["id"], "contacted")
    resp = await client.patch(f"/leads/{lead['id']}", json={"owner_id": None}, headers=tenant.a)
    assert resp.status_code == 200 and resp.json()["owner_id"] is None
    resp = await client.post(
        f"/leads/{lead['id']}/notes",
        json={"text": "Called the office, ask for Mr Rao"},
        headers=tenant.a,
    )
    assert resp.status_code == 201 and resp.json()["actor_name"] == "Owner"
    await move(client, tenant.a, lead["id"], "rejected", "Already bought a school ERP")

    entries = await timeline(client, tenant.a, lead["id"])
    assert [(e["kind"], e["to_stage"]) for e in entries] == [
        ("stage_changed", "rejected"),
        ("note", None),
        ("owner_changed", None),
        ("stage_changed", "contacted"),
        ("stage_changed", "researched"),
        ("created", "discovered"),
    ]
    assert entries[0]["reason"] == "Already bought a school ERP"
    assert entries[0]["from_stage"] == "contacted" and entries[0]["actor_name"] == "Owner"
    assert entries[2]["data"] == {"from": str(tenant.user.id), "to": None}


async def test_owner_must_be_a_workspace_member(client, tenant, db_session):
    stranger = await create_user(db_session, "other@example.com", PASSWORD, "Other")
    org = await create_org(client, tenant.a, "Lotus Clinic")
    lead = await lead_of(client, tenant.a, org["id"])
    resp = await client.patch(
        f"/leads/{lead['id']}", json={"owner_id": str(stranger.id)}, headers=tenant.a
    )
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "unknown_owner"
    owners = (await client.get("/leads/owners", headers=tenant.a)).json()
    assert [o["email"] for o in owners] == ["owner@example.com"]


async def test_list_filters_by_stage_owner_and_text_with_counts(client, tenant):
    school = await create_org(client, tenant.a, "Sunrise Public School", city="Patna")
    clinic = await create_org(client, tenant.a, "Lotus Clinic", city="Gaya")
    channel = await create_org(client, tenant.a, "Chalk and Code")
    school_lead = await lead_of(client, tenant.a, school["id"])
    await move(client, tenant.a, school_lead["id"], "researched")
    clinic_lead = await lead_of(client, tenant.a, clinic["id"])
    await client.patch(f"/leads/{clinic_lead['id']}", json={"owner_id": None}, headers=tenant.a)

    async def names(**params):
        resp = await client.get("/leads", params=params, headers=tenant.a)
        assert resp.status_code == 200, resp.text
        return resp.json()

    page = await names(stage="researched")
    assert [i["organization"]["name"] for i in page["items"]] == ["Sunrise Public School"]
    assert page["counts"]["discovered"] == 2 and page["counts"]["researched"] == 1
    assert page["counts"]["converted"] == 0 and len(page["counts"]) == 11

    both = await names(stage=["researched", "discovered"], sort="name", order="asc")
    assert [i["organization"]["name"] for i in both["items"]] == [
        "Chalk and Code",
        "Lotus Clinic",
        "Sunrise Public School",
    ]
    unassigned = await names(unassigned="true")
    assert [i["organization"]["id"] for i in unassigned["items"]] == [clinic["id"]]
    mine = await names(owner_id=str(tenant.user.id))
    assert mine["total"] == 2
    assert (await names(q="gaya"))["items"][0]["organization"]["id"] == clinic["id"]
    assert channel["id"] in {i["organization"]["id"] for i in (await names())["items"]}

    resp = await client.get("/leads", params={"stage": "won"}, headers=tenant.a)
    assert resp.status_code == 422


async def test_stages_endpoint_gives_the_matrix(client, tenant):
    stages = (await client.get("/leads/stages", headers=tenant.a)).json()
    assert len(stages) == 11
    rejected = next(s for s in stages if s["stage"] == "rejected")
    assert rejected["closed"] and rejected["to"] == ["discovered", "researched"]
    contacted = next(s for s in stages if s["stage"] == "contacted")
    assert set(contacted["reason_required_to"]) == {"rejected", "do_not_contact"}


async def test_manual_lead_after_archiving_the_old_one(client, tenant, db_session):
    org = await create_org(client, tenant.a, "Lotus Clinic")
    lead = await db_session.get(Lead, (await lead_of(client, tenant.a, org["id"]))["id"])
    lead.archived_at = func.now()
    await db_session.commit()
    resp = await client.post(
        "/leads", json={"organization_id": org["id"], "stage": "contacted"}, headers=tenant.a
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["stage"] == "contacted" and resp.json()["source"] == "manual"


# --- Merges, backfill, isolation ----------------------------------------------------------------


async def test_merge_archives_the_losers_lead_and_revert_restores_it(client, tenant):
    winner = await create_org(client, tenant.a, "Sunrise Public School")
    loser = await create_org(client, tenant.a, "Sunrise School")
    loser_lead = await lead_of(client, tenant.a, loser["id"])
    await move(client, tenant.a, loser_lead["id"], "contacted")
    winner_lead = await lead_of(client, tenant.a, winner["id"])

    resp = await client.post(
        f"/organizations/{winner['id']}/merge", json={"loser_id": loser["id"]}, headers=tenant.a
    )
    assert resp.status_code == 200, resp.text
    merge_id = resp.json()["merge"]["id"]
    assert (await lead_of(client, tenant.a, winner["id"]))["id"] == winner_lead["id"]
    archived = (await client.get(f"/leads/{loser_lead['id']}", headers=tenant.a)).json()
    assert archived["organization_id"] == winner["id"] and archived["archived_at"]
    kinds = [a["kind"] for a in await timeline(client, tenant.a, loser_lead["id"])]
    assert kinds[:2] == ["merged", "archived"]
    listed = (await client.get("/leads", headers=tenant.a)).json()
    assert [i["id"] for i in listed["items"]] == [winner_lead["id"]]

    resp = await client.post(f"/organizations/merges/{merge_id}/revert", headers=tenant.a)
    assert resp.status_code == 200, resp.text
    restored = await lead_of(client, tenant.a, loser["id"])
    assert restored["id"] == loser_lead["id"] and restored["stage"] == "contacted"
    assert restored["archived_at"] is None


async def test_backfill_creates_missing_leads_once(db_session, tenant):
    plain = Organization(workspace_id=tenant.ws_a, name="Plain", normalized_name="plain")
    studied = Organization(workspace_id=tenant.ws_a, name="Studied", normalized_name="studied")
    db_session.add_all([plain, studied])
    await db_session.flush()
    db_session.add(
        OrganizationResearch(
            workspace_id=tenant.ws_a, organization_id=studied.id, status="succeeded"
        )
    )
    await db_session.commit()

    assert await backfill(db_session, tenant.ws_a) == {"created": 2, "researched": 1}
    assert await backfill(db_session, tenant.ws_a) == {"created": 0, "researched": 0}
    stages = dict(
        (
            await db_session.execute(
                select(Organization.name, Lead.stage).join(
                    Lead, Lead.organization_id == Organization.id
                )
            )
        ).all()
    )
    assert stages == {"Plain": "discovered", "Studied": "researched"}


async def test_leads_are_isolated_by_workspace(client, tenant):
    org = await create_org(client, tenant.a, "Sunrise Public School")
    lead = await lead_of(client, tenant.a, org["id"])
    assert (await client.get(f"/leads/{lead['id']}", headers=tenant.b)).status_code == 404
    assert (await client.get("/leads", headers=tenant.b)).json()["total"] == 0
    resp = await client.post(
        f"/leads/{lead['id']}/stage", json={"stage": "researched"}, headers=tenant.b
    )
    assert resp.status_code == 404
    await lead_of(client, tenant.b, org["id"], status=404)
    # Events of another workspace's organization do nothing here.
    await dispatcher.publish(
        RESEARCH_COMPLETED,
        {"workspace_id": str(tenant.ws_b), "organization_id": org["id"], "status": "succeeded"},
    )
    assert (await lead_of(client, tenant.a, org["id"]))["stage"] == "discovered"
