"""Duplicate merge workflow (2G): merge, history, revert, and the guards around merged rows."""

import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.core.events import ORGANIZATION_MERGE_REVERTED, ORGANIZATION_MERGED, dispatcher
from app.db.session import get_session
from app.main import create_app
from app.services.auth import create_user
from app.services.csv_import import analyze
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

    return SimpleNamespace(a=headers(ws_a), b=headers(ws_b), user=user)


async def create(client, headers, **body):
    resp = await client.post("/organizations", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def add_contact(client, headers, org_id, **body):
    resp = await client.post(f"/organizations/{org_id}/contacts", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def contacts(client, headers, org_id):
    resp = await client.get(f"/organizations/{org_id}/contacts", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def merge(client, headers, winner_id, loser_id, fields=None, status=200):
    body = {"loser_id": loser_id, **({"fields": fields} if fields else {})}
    resp = await client.post(f"/organizations/{winner_id}/merge", json=body, headers=headers)
    assert resp.status_code == status, resp.text
    return resp.json()


async def revert(client, headers, merge_id, status=200):
    resp = await client.post(f"/organizations/merges/{merge_id}/revert", headers=headers)
    assert resp.status_code == status, resp.text
    return resp.json()


async def get(client, headers, org_id):
    resp = await client.get(f"/organizations/{org_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture
async def pair(client, tenant):
    """Two records of one school, each with a contact the other lacks and one they share."""
    winner = await create(
        client, tenant.a, name="ABC Public School", city="Patna", website="https://abc.edu.in"
    )
    loser = await create(
        client,
        tenant.a,
        name="A.B.C. Public School",
        city="Patna",
        website="https://abcschool.in",
        phone="+91 612 222 3333",
        industry="Education",
    )
    await add_contact(client, tenant.a, winner["id"], name="Principal", email="head@abc.edu.in")
    await add_contact(
        client,
        tenant.a,
        loser["id"],
        name="Principal",
        role="Principal",
        email="HEAD@abc.edu.in",
        is_decision_maker=True,
    )
    await add_contact(client, tenant.a, loser["id"], name="Office", email="office@abcschool.in")
    return SimpleNamespace(winner=winner, loser=loser)


async def test_merge_combines_contacts_without_duplicates(client, tenant, pair):
    result = await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])

    assert result["merge"]["contacts_moved"] == 1
    assert result["merge"]["contacts_combined"] == 1
    rows = await contacts(client, tenant.a, pair.winner["id"])
    assert sorted(c["email"] for c in rows) == ["head@abc.edu.in", "office@abcschool.in"]
    principal = next(c for c in rows if c["email"] == "head@abc.edu.in")
    assert principal["role"] == "Principal"  # blank field filled from the duplicate
    assert principal["is_decision_maker"] is True
    assert await contacts(client, tenant.a, pair.loser["id"]) == []


async def test_blank_winner_fields_are_filled_and_choices_are_respected(client, tenant, pair):
    result = await merge(
        client, tenant.a, pair.winner["id"], pair.loser["id"], fields={"website": "loser"}
    )
    winner = result["winner"]
    assert winner["name"] == "ABC Public School"  # winner kept by default
    assert winner["industry"] == "Education"  # blank on the winner, so taken from the loser
    assert winner["phone_e164"] == "+916122223333"
    assert winner["normalized_domain"] == "abcschool.in"  # chosen explicitly
    assert result["merge"]["field_choices"] == {
        "industry": "loser",
        "website": "loser",
        "phone_e164": "loser",
    }
    # The winner's old domain becomes an alias, so nothing else can claim it.
    assert result["merge"]["aliases_added"] == ["abc.edu.in"]


async def test_loser_remains_retrievable_as_merged(client, tenant, pair):
    result = await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])

    loser = await get(client, tenant.a, pair.loser["id"])
    assert loser["merged_into_id"] == pair.winner["id"]
    assert loser["merged_at"] is not None
    assert loser["normalized_domain"] == "abcschool.in"  # kept for history
    assert result["merge"]["aliases_added"] == ["abcschool.in"]

    listed = await client.get("/organizations?include_archived=true", headers=tenant.a)
    assert [o["id"] for o in listed.json()["items"]] == [pair.winner["id"]]
    listed = await client.get("/organizations?include_merged=true", headers=tenant.a)
    assert listed.json()["total"] == 2

    history = await client.get(f"/organizations/{pair.loser['id']}/merges", headers=tenant.a)
    assert [m["id"] for m in history.json()] == [result["merge"]["id"]]
    assert history.json()[0]["winner_name"] == "ABC Public School"


async def test_merged_organization_is_read_only(client, tenant, pair):
    await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])
    loser_id = pair.loser["id"]

    calls = [
        client.patch(f"/organizations/{loser_id}", json={"name": "X"}, headers=tenant.a),
        client.post(f"/organizations/{loser_id}/archive", headers=tenant.a),
        client.post(f"/organizations/{loser_id}/contacts", json={"name": "X"}, headers=tenant.a),
        client.delete(f"/organizations/{loser_id}", headers=tenant.a),
    ]
    for call in calls:
        resp = await call
        assert resp.status_code == 409, resp.text
        assert resp.json()["error"]["code"] == "organization_merged"

    again = await merge(client, tenant.a, pair.winner["id"], loser_id, status=409)
    assert again["error"]["code"] == "organization_merged"
    into_merged = await merge(client, tenant.a, loser_id, pair.winner["id"], status=409)
    assert into_merged["error"]["code"] == "organization_merged"


async def test_winner_with_merges_cannot_be_deleted(client, tenant, pair):
    await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])
    resp = await client.delete(f"/organizations/{pair.winner['id']}", headers=tenant.a)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "has_merges"


async def test_alias_domains_block_new_organizations_and_count_as_duplicates(client, tenant, pair):
    await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])

    resp = await client.post(
        "/organizations", json={"name": "Someone", "website": "abcschool.in"}, headers=tenant.a
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "duplicate_domain"

    resp = await client.post(
        "/organizations/check-duplicates",
        json={"name": "Totally Different", "website": "https://www.abcschool.in/about"},
        headers=tenant.a,
    )
    found = resp.json()["duplicates"]
    assert [d["organization"]["id"] for d in found] == [pair.winner["id"]]
    assert found[0]["reasons"][0]["code"] == "same_domain"

    dupes = await client.get(f"/organizations/{pair.winner['id']}/duplicates", headers=tenant.a)
    assert dupes.json()["duplicates"] == []  # the merged loser is no longer suggested


async def test_revert_restores_both_organizations(client, tenant, pair):
    result = await merge(
        client, tenant.a, pair.winner["id"], pair.loser["id"], fields={"website": "loser"}
    )
    undone = await revert(client, tenant.a, result["merge"]["id"])

    assert undone["conflicts"] == []
    assert undone["merge"]["reverted_at"] is not None
    winner, loser = undone["winner"], undone["loser"]
    assert loser["merged_into_id"] is None
    assert winner["normalized_domain"] == "abc.edu.in"
    assert winner["industry"] is None
    assert winner["phone_e164"] is None
    assert loser["normalized_domain"] == "abcschool.in"

    winner_contacts = await contacts(client, tenant.a, pair.winner["id"])
    assert [(c["email"], c["role"], c["is_decision_maker"]) for c in winner_contacts] == [
        ("head@abc.edu.in", None, False)
    ]
    loser_contacts = await contacts(client, tenant.a, pair.loser["id"])
    assert sorted(c["email"] for c in loser_contacts) == ["head@abc.edu.in", "office@abcschool.in"]

    # Aliases are gone, so the domain is the loser's own again.
    resp = await client.post(
        "/organizations", json={"name": "Someone", "website": "abc.edu.in"}, headers=tenant.a
    )
    assert resp.status_code == 409

    again = await revert(client, tenant.a, result["merge"]["id"], status=409)
    assert again["error"]["code"] == "already_reverted"

    # Merged and reverted, the pair can be merged again.
    await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])


async def test_revert_keeps_edits_made_after_the_merge(client, tenant, pair):
    result = await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])
    resp = await client.patch(
        f"/organizations/{pair.winner['id']}", json={"industry": "Schools"}, headers=tenant.a
    )
    assert resp.status_code == 200

    undone = await revert(client, tenant.a, result["merge"]["id"])
    assert undone["winner"]["industry"] == "Schools"
    assert undone["winner"]["phone_e164"] is None
    assert any(c.startswith("industry") for c in undone["conflicts"])


async def test_revert_is_refused_when_the_winner_was_merged_again(client, tenant, pair):
    first = await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])
    third = await create(client, tenant.a, name="ABC School Trust", city="Patna")
    second = await merge(client, tenant.a, third["id"], pair.winner["id"])

    resp = await revert(client, tenant.a, first["merge"]["id"], status=409)
    assert resp["error"]["code"] == "winner_merged"
    # The chain moved the original loser's contact all the way to the third organization.
    assert len(await contacts(client, tenant.a, third["id"])) == 2

    await revert(client, tenant.a, second["merge"]["id"])
    await revert(client, tenant.a, first["merge"]["id"])
    assert len(await contacts(client, tenant.a, pair.loser["id"])) == 2


async def test_merge_validation_and_tenancy(client, tenant, pair):
    same = await merge(client, tenant.a, pair.winner["id"], pair.winner["id"], status=422)
    assert same["error"]["code"] == "validation_error"

    other = await create(client, tenant.b, name="Other Workspace School")
    resp = await merge(client, tenant.a, pair.winner["id"], other["id"], status=404)
    assert resp["error"]["code"] == "not_found"

    resp = await client.post(
        f"/organizations/{pair.winner['id']}/merge",
        json={"loser_id": pair.loser["id"], "fields": {"source": "loser"}},
        headers=tenant.a,
    )
    assert resp.status_code == 422

    result = await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])
    resp = await client.post(
        f"/organizations/merges/{result['merge']['id']}/revert", headers=tenant.b
    )
    assert resp.status_code == 404


async def test_merge_and_revert_publish_events(client, tenant, pair):
    seen = []
    handler = seen.append
    dispatcher.subscribe(ORGANIZATION_MERGED, handler)
    dispatcher.subscribe(ORGANIZATION_MERGE_REVERTED, handler)
    try:
        result = await merge(client, tenant.a, pair.winner["id"], pair.loser["id"])
        await revert(client, tenant.a, result["merge"]["id"])
    finally:
        dispatcher.unsubscribe(ORGANIZATION_MERGED, handler)
        dispatcher.unsubscribe(ORGANIZATION_MERGE_REVERTED, handler)
    assert [e["loser_id"] for e in seen] == [pair.loser["id"]] * 2


async def test_csv_import_treats_alias_domains_as_existing(db_session, client, tenant, pair):
    await merge(client, tenant.a, pair.winner["id"], pair.loser["id"], fields={"website": "loser"})
    workspace_id = uuid.UUID(tenant.a["X-Workspace-Id"])

    rows = [(2, {"name": "New Name", "website": "abc.edu.in"})]
    analyzed = await analyze(db_session, workspace_id, rows, "IN")
    assert analyzed[0].status == "exists"


async def test_student_strength_moves_with_its_source_and_is_restored(client, tenant):
    old = {
        "student_strength": 300,
        "student_strength_source": "Website",
        "student_strength_verified_at": "2026-11-01",
    }
    new = {
        "student_strength": 450,
        "student_strength_source": "Visit",
        "student_strength_verified_at": "2026-12-20",
    }
    winner = await create(client, tenant.a, name="ABC School", **old)
    loser = await create(client, tenant.a, name="A.B.C. School", **new)

    result = await merge(
        client, tenant.a, winner["id"], loser["id"], fields={"student_strength": "loser"}
    )
    assert {k: result["winner"][k] for k in new} == new

    undone = await revert(client, tenant.a, result["merge"]["id"])
    assert undone["conflicts"] == []
    assert {k: undone["winner"][k] for k in old} == old
