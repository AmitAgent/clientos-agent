from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.core.events import ORGANIZATION_CREATED, ORGANIZATION_UPDATED, dispatcher
from app.db.session import get_session
from app.main import create_app
from app.services.auth import create_user
from app.services.security import create_access_token
from app.services.tenancy import create_workspace

PASSWORD = "correct horse battery"
PHONE = "+1 650 253 0000"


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
    """One user who is a member of two workspaces. `a` and `b` are request headers."""
    user = await create_user(db_session, "owner@example.com", PASSWORD, "Owner")
    ws_a = await create_workspace(db_session, "A", user)
    ws_b = await create_workspace(db_session, "B", user)
    token = create_access_token(user.id, get_settings())

    def headers(workspace):
        return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace.id)}

    return SimpleNamespace(a=headers(ws_a), b=headers(ws_b))


async def create_org(client, headers, **body):
    body.setdefault("name", "Acme")
    resp = await client.post("/organizations", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def names(resp):
    assert resp.status_code == 200, resp.text
    return [item["name"] for item in resp.json()["items"]]


async def test_create_normalizes_and_reads_back(client, tenant):
    created = await create_org(
        client, tenant.a, name="Acme, Inc.", website="Acme.com/about", phone=PHONE
    )

    assert created["normalized_name"] == "acme inc"
    assert created["normalized_domain"] == "acme.com"
    assert created["website"] == "https://Acme.com/about"
    assert created["phone_e164"] == "+16502530000"
    fetched = await client.get(f"/organizations/{created['id']}", headers=tenant.a)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == created["id"]


async def test_unauthenticated_requests_are_rejected(client):
    assert (await client.get("/organizations")).status_code == 401


async def test_same_domain_twice_in_one_workspace_is_a_409(client, tenant):
    await create_org(client, tenant.a, website="acme.com")

    for site in ("acme.com", "https://www.ACME.com/contact"):
        resp = await client.post(
            "/organizations", json={"name": "Copy", "website": site}, headers=tenant.a
        )
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "duplicate_domain"


async def test_same_domain_in_another_workspace_is_allowed(client, tenant):
    await create_org(client, tenant.a, website="acme.com")

    await create_org(client, tenant.b, website="acme.com")


async def test_cross_workspace_ids_return_404(client, tenant):
    org = await create_org(client, tenant.a, website="acme.com")
    contact = await client.post(
        f"/organizations/{org['id']}/contacts", json={"name": "Ann"}, headers=tenant.a
    )
    base = f"/organizations/{org['id']}"

    checks = [
        await client.get(base, headers=tenant.b),
        await client.patch(base, json={"city": "Pune"}, headers=tenant.b),
        await client.post(f"{base}/archive", headers=tenant.b),
        await client.delete(base, headers=tenant.b),
        await client.get(f"{base}/contacts", headers=tenant.b),
        await client.get(f"{base}/contacts/{contact.json()['id']}", headers=tenant.b),
    ]

    assert [r.status_code for r in checks] == [404] * len(checks)
    assert (await client.get(base, headers=tenant.a)).status_code == 200


async def test_pagination_and_filters_return_correct_subsets(client, tenant):
    rows = [
        ("Org 1", "Karnataka", "Retail", "manual", None),
        ("Org 2", "Karnataka", "Clinics", "manual", None),
        ("Org 3", "Delhi", "Retail", "manual", None),
        ("Org 4", "Delhi", "Clinics", "csv", None),
        ("Org 5", "Goa", "Retail", "manual", "goaretail.in"),
    ]
    for name, state, industry, source, website in rows:
        await create_org(
            client,
            tenant.a,
            name=name,
            state=state,
            industry=industry,
            source=source,
            website=website,
        )
    await create_org(client, tenant.b, name="Other workspace")

    everything = await client.get("/organizations", headers=tenant.a)
    assert everything.json()["total"] == 5
    assert names(everything) == ["Org 1", "Org 2", "Org 3", "Org 4", "Org 5"]

    page = await client.get("/organizations?limit=2&offset=2", headers=tenant.a)
    assert names(page) == ["Org 3", "Org 4"]
    assert page.json()["total"] == 5
    desc = await client.get("/organizations?order=desc&limit=2", headers=tenant.a)
    assert names(desc) == ["Org 5", "Org 4"]

    def total(query):
        return client.get(f"/organizations?{query}", headers=tenant.a)

    assert (await total("state=karnataka")).json()["total"] == 2
    assert (await total("industry=RETAIL")).json()["total"] == 3
    assert names(await total("source=csv")) == ["Org 4"]
    assert names(await total("state=delhi&industry=retail")) == ["Org 3"]
    assert names(await total("q=org 4")) == ["Org 4"]
    assert names(await total("q=goaretail")) == ["Org 5"]
    assert (await total("q=%25")).json()["total"] == 0
    assert (await total("limit=0")).status_code == 422


async def test_invalid_website_or_phone_returns_422(client, tenant):
    for field, value in (("website", "not a url"), ("website", "localhost"), ("phone", "12345")):
        resp = await client.post(
            "/organizations", json={"name": "Bad", field: value}, headers=tenant.a
        )
        assert resp.status_code == 422, (field, value)
        assert resp.json()["error"]["code"] == "validation_error"

    org = await create_org(client, tenant.a)
    patch = await client.patch(
        f"/organizations/{org['id']}", json={"website": "nope nope"}, headers=tenant.a
    )
    assert patch.status_code == 422
    blank = await client.post("/organizations", json={"name": "  "}, headers=tenant.a)
    assert blank.status_code == 422


async def test_patch_changes_only_what_is_sent(client, tenant):
    org = await create_org(client, tenant.a, name="Acme", website="acme.com", city="Delhi")
    url = f"/organizations/{org['id']}"

    renamed = await client.patch(url, json={"name": "Acme Labs"}, headers=tenant.a)
    assert renamed.json()["normalized_name"] == "acme labs"
    assert renamed.json()["city"] == "Delhi"
    assert renamed.json()["normalized_domain"] == "acme.com"

    cleared = await client.patch(url, json={"website": None, "city": None}, headers=tenant.a)
    assert cleared.json()["normalized_domain"] is None
    assert cleared.json()["website"] is None
    assert cleared.json()["city"] is None

    null_name = await client.patch(url, json={"name": None}, headers=tenant.a)
    assert null_name.status_code == 422


async def test_patch_to_a_taken_domain_is_a_409(client, tenant):
    await create_org(client, tenant.a, name="First", website="first.com")
    second = await create_org(client, tenant.a, name="Second", website="second.com")

    resp = await client.patch(
        f"/organizations/{second['id']}", json={"website": "first.com"}, headers=tenant.a
    )

    assert resp.status_code == 409


async def test_archived_organizations_are_hidden_unless_requested(client, tenant):
    keep = await create_org(client, tenant.a, name="Keep")
    gone = await create_org(client, tenant.a, name="Gone")
    archived = await client.post(f"/organizations/{gone['id']}/archive", headers=tenant.a)
    assert archived.json()["archived_at"] is not None

    assert names(await client.get("/organizations", headers=tenant.a)) == ["Keep"]
    both = await client.get("/organizations?include_archived=true", headers=tenant.a)
    assert names(both) == ["Gone", "Keep"]

    restored = await client.post(f"/organizations/{gone['id']}/unarchive", headers=tenant.a)
    assert restored.json()["archived_at"] is None
    assert keep["id"] != gone["id"]
    assert len(names(await client.get("/organizations", headers=tenant.a))) == 2


async def test_contact_crud_and_validation(client, tenant):
    org = await create_org(client, tenant.a)
    base = f"/organizations/{org['id']}/contacts"

    created = await client.post(
        base,
        json={"name": "Ann", "email": " Ann@Acme.COM ", "phone": PHONE, "is_decision_maker": True},
        headers=tenant.a,
    )
    assert created.status_code == 201, created.text
    contact = created.json()
    assert contact["email"] == "ann@acme.com"
    assert contact["phone"] == "+16502530000"
    assert contact["email_validity"] == "valid"  # checked on save (9C)
    assert contact["is_decision_maker"] is True

    assert (await client.post(base, json={"email": "nope"}, headers=tenant.a)).status_code == 422
    assert (await client.post(base, json={"role": "CEO"}, headers=tenant.a)).status_code == 422
    assert (await client.post(base, json={"phone": "12345"}, headers=tenant.a)).status_code == 422

    url = f"{base}/{contact['id']}"
    patched = await client.patch(url, json={"role": "Founder"}, headers=tenant.a)
    assert patched.json()["role"] == "Founder"
    assert patched.json()["email"] == "ann@acme.com"
    wipe = await client.patch(
        url, json={"name": None, "email": None, "phone": None}, headers=tenant.a
    )
    assert wipe.status_code == 422

    assert len((await client.get(base, headers=tenant.a)).json()) == 1
    assert (await client.delete(url, headers=tenant.a)).status_code == 204
    assert (await client.get(url, headers=tenant.a)).status_code == 404


async def test_contact_of_another_organization_is_404(client, tenant):
    first = await create_org(client, tenant.a, name="First")
    second = await create_org(client, tenant.a, name="Second")
    made = await client.post(
        f"/organizations/{first['id']}/contacts", json={"name": "Ann"}, headers=tenant.a
    )

    resp = await client.get(
        f"/organizations/{second['id']}/contacts/{made.json()['id']}", headers=tenant.a
    )

    assert resp.status_code == 404


async def test_deleting_an_organization_removes_its_contacts(client, tenant):
    org = await create_org(client, tenant.a)
    base = f"/organizations/{org['id']}"
    for name in ("Ann", "Bob"):
        await client.post(f"{base}/contacts", json={"name": name}, headers=tenant.a)

    assert (await client.delete(base, headers=tenant.a)).status_code == 204

    assert (await client.get(base, headers=tenant.a)).status_code == 404
    assert (await client.get(f"{base}/contacts", headers=tenant.a)).status_code == 404


async def test_created_and_updated_events_are_emitted(client, tenant):
    seen = []

    def on_created(payload):
        seen.append(("created", payload))

    def on_updated(payload):
        seen.append(("updated", payload))

    dispatcher.subscribe(ORGANIZATION_CREATED, on_created)
    dispatcher.subscribe(ORGANIZATION_UPDATED, on_updated)
    try:
        org = await create_org(client, tenant.a, name="Evented")
        url = f"/organizations/{org['id']}"
        await client.patch(url, json={"city": "Pune"}, headers=tenant.a)
        await client.patch(url, json={"city": "Pune"}, headers=tenant.a)
    finally:
        dispatcher.unsubscribe(ORGANIZATION_CREATED, on_created)
        dispatcher.unsubscribe(ORGANIZATION_UPDATED, on_updated)

    assert [kind for kind, _ in seen] == ["created", "updated"]
    assert seen[0][1]["organization_id"] == org["id"]
    assert seen[1][1]["changed"] == ["city"]


STRENGTH = {
    "student_strength": 450,
    "student_strength_source": "School office, by phone",
    "student_strength_verified_at": "2026-12-20",
}


async def test_student_strength_is_stored_with_its_source_and_can_be_cleared(client, tenant):
    org = await create_org(client, tenant.a, **STRENGTH)
    assert {k: org[k] for k in STRENGTH} == STRENGTH
    path = f"/organizations/{org['id']}"

    # Clearing only the number would leave a source for nothing.
    refused = await client.patch(path, json={"student_strength": None}, headers=tenant.a)
    assert refused.status_code == 422
    # An unrelated edit, and a new number with the existing source, are fine.
    for body in ({"city": "Benipur"}, {"student_strength": 460}):
        assert (await client.patch(path, json=body, headers=tenant.a)).status_code == 200

    cleared = await client.patch(path, json=dict.fromkeys(STRENGTH), headers=tenant.a)
    assert cleared.status_code == 200
    assert [cleared.json()[k] for k in STRENGTH] == [None, None, None]


@pytest.mark.parametrize(
    "body",
    [
        {"student_strength": 450},
        {"student_strength": 0, "student_strength_source": "x"},
        {"student_strength_source": "x"},
        {**STRENGTH, "student_strength_verified_at": "2999-01-01"},
    ],
)
async def test_unsourced_or_impossible_student_strength_is_a_422(client, tenant, body):
    resp = await client.post("/organizations", json={"name": "Acme", **body}, headers=tenant.a)
    assert resp.status_code == 422


async def test_student_strength_filters_never_match_unknown(client, tenant):
    await create_org(client, tenant.a, name="Unknown")
    for name, strength in (("Small", 100), ("Large", 900)):
        await create_org(
            client, tenant.a, name=name, student_strength=strength, student_strength_source="Visit"
        )

    async def found(**params):
        return names(await client.get("/organizations", params=params, headers=tenant.a))

    assert await found(strength_known=False) == ["Unknown"]
    assert await found(strength_known=True) == ["Large", "Small"]
    assert await found(min_students=500) == ["Large"]
    assert await found(max_students=500) == ["Small"]
