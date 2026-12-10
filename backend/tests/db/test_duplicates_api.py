import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.db.session import get_session
from app.jobs.runner import process_job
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
    user = await create_user(db_session, "owner@example.com", PASSWORD, "Owner")
    ws_a = await create_workspace(db_session, "A", user)
    ws_b = await create_workspace(db_session, "B", user)
    token = create_access_token(user.id, get_settings())

    def headers(workspace):
        return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace.id)}

    return SimpleNamespace(a=headers(ws_a), b=headers(ws_b))


@pytest.fixture(autouse=True)
def no_queue(monkeypatch):
    async def fake_enqueue(job_id):
        return None

    monkeypatch.setattr("app.services.jobs._enqueue_with_arq", fake_enqueue)


async def create(client, headers, **body):
    resp = await client.post("/organizations", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def check(client, headers, **body):
    resp = await client.post("/organizations/check-duplicates", json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["duplicates"]


async def total(client, headers) -> int:
    resp = await client.get("/organizations?limit=100&include_archived=true", headers=headers)
    return resp.json()["total"]


def reason_codes(candidate):
    return [r["code"] for r in candidate["reasons"]]


async def test_punctuated_and_dotted_names_in_the_same_city_match(client, tenant):
    await create(client, tenant.a, name="ABC Public School, Patna", city="Patna")

    found = await check(client, tenant.a, name="A.B.C. Public School Patna", city="Patna")

    assert len(found) == 1
    assert found[0]["organization"]["name"] == "ABC Public School, Patna"
    assert reason_codes(found[0]) == ["similar_name_same_city"]
    assert found[0]["score"] >= 90


async def test_different_cities_do_not_match_on_name_alone(client, tenant):
    await create(client, tenant.a, name="ABC Public School", city="Patna")

    assert await check(client, tenant.a, name="ABC Public School", city="Lucknow") == []


async def test_same_domain_is_always_flagged(client, tenant):
    await create(client, tenant.a, name="Alpha", website="www.shared.example.com", city="Delhi")

    found = await check(client, tenant.a, name="Beta", website="https://shared.example.com/about")

    assert [(c["score"], reason_codes(c)) for c in found] == [(100, ["same_domain"])]


async def test_same_phone_is_flagged_in_any_format(client, tenant):
    await create(client, tenant.a, name="Alpha", phone=PHONE, city="Delhi")

    found = await check(client, tenant.a, name="Beta", phone="+1 (650) 253-0000", city="Pune")

    assert [(c["score"], reason_codes(c)) for c in found] == [(95, ["same_phone"])]


async def test_create_returns_warnings_but_still_creates_and_never_merges(client, tenant):
    first = await create(client, tenant.a, name="ABC Public School", city="Patna")

    second = await create(client, tenant.a, name="A.B.C. Public School", city="Patna")

    assert second["id"] != first["id"]
    assert [d["organization"]["id"] for d in second["duplicates"]] == [first["id"]]
    assert first["duplicates"] == []
    assert await total(client, tenant.a) == 2


async def test_create_does_not_report_itself_or_unrelated_organizations(client, tenant):
    await create(client, tenant.a, name="Zebra Clinic", city="Patna")

    created = await create(client, tenant.a, name="ABC Public School", city="Patna")

    assert created["duplicates"] == []


async def test_a_domain_clash_on_create_is_still_a_409(client, tenant):
    await create(client, tenant.a, name="Alpha", website="shared.example.com")

    resp = await client.post(
        "/organizations", json={"name": "Beta", "website": "shared.example.com"}, headers=tenant.a
    )

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "duplicate_domain"


async def test_duplicates_of_a_saved_organization_exclude_itself(client, tenant):
    first = await create(client, tenant.a, name="ABC Public School", city="Patna")
    second = await create(client, tenant.a, name="ABC Public Schools", city="Patna")

    resp = await client.get(f"/organizations/{first['id']}/duplicates", headers=tenant.a)

    assert resp.status_code == 200
    assert [d["organization"]["id"] for d in resp.json()["duplicates"]] == [second["id"]]


async def test_check_can_ignore_the_record_being_edited(client, tenant):
    org = await create(client, tenant.a, name="ABC Public School", city="Patna")

    found = await check(
        client, tenant.a, name="ABC Public School", city="Patna", exclude_id=org["id"]
    )

    assert found == []


async def test_archived_organizations_are_still_reported(client, tenant):
    org = await create(client, tenant.a, name="ABC Public School", city="Patna")
    await client.post(f"/organizations/{org['id']}/archive", headers=tenant.a)

    found = await check(client, tenant.a, name="ABC Public School", city="Patna")

    assert found[0]["organization"]["archived_at"] is not None


async def test_other_workspaces_are_invisible(client, tenant):
    other = await create(client, tenant.b, name="ABC Public School", city="Patna")

    assert await check(client, tenant.a, name="ABC Public School", city="Patna") == []
    resp = await client.get(f"/organizations/{other['id']}/duplicates", headers=tenant.a)
    assert resp.status_code == 404


async def test_invalid_input_is_a_422(client, tenant):
    resp = await client.post(
        "/organizations/check-duplicates",
        json={"name": "X", "website": "not a url"},
        headers=tenant.a,
    )

    assert resp.status_code == 422


def files(text: str):
    return {"file": ("orgs.csv", text.encode(), "text/csv")}


CSV = "name,city,website\nA.B.C. Public School,Patna,\nFresh Clinic,Patna,\nOther School,Lucknow,\n"


async def test_import_preview_warns_without_blocking_or_writing(client, tenant):
    await create(client, tenant.a, name="ABC Public School", city="Patna")

    resp = await client.post("/imports/preview", files=files(CSV), headers=tenant.a)

    body = resp.json()
    assert resp.status_code == 200
    assert (body["valid"], body["possible_duplicates"]) == (3, 1)
    warned = [r for r in body["rows"] if r["possible_duplicates"]]
    assert [r["row"] for r in warned] == [2]
    assert warned[0]["status"] == "valid"
    assert warned[0]["possible_duplicates"][0]["organization_name"] == "ABC Public School"
    assert warned[0]["possible_duplicates"][0]["reasons"]
    assert await total(client, tenant.a) == 1


async def test_import_commit_imports_flagged_rows_and_reports_warnings(client, tenant, db_session):
    await create(client, tenant.a, name="ABC Public School", city="Patna")

    resp = await client.post("/imports/commit", files=files(CSV), headers=tenant.a)
    job_id = resp.json()["job_id"]
    await process_job(db_session, uuid.UUID(job_id), 1)
    result = (await client.get(f"/jobs/{job_id}", headers=tenant.a)).json()["result"]

    assert result["imported"] == 3
    assert result["possible_duplicates"] == 1
    assert [w["row"] for w in result["warnings"]] == [2]
    assert "ABC Public School" in result["warnings"][0]["message"]
    assert await total(client, tenant.a) == 4


async def test_import_preview_without_matches_has_no_warnings(client, tenant):
    resp = await client.post("/imports/preview", files=files(CSV), headers=tenant.a)

    assert resp.json()["possible_duplicates"] == 0
    assert all(r["possible_duplicates"] == [] for r in resp.json()["rows"])
