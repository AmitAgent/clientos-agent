import json
import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.db.session import get_session
from app.jobs.runner import process_job
from app.main import create_app
from app.services.auth import create_user
from app.services.csv_import import parse_csv
from app.services.csv_import import run_import as run_import_rows
from app.services.security import create_access_token
from app.services.tenancy import create_workspace

PASSWORD = "correct horse battery"

THREE_ROWS = (
    "name,website,city\n"
    "Good One,good1.example.com,Pune\n"
    "Bad One,not a url,Pune\n"
    "Good Two,good2.example.com,Delhi\n"
)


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


def files(text: str):
    return {"file": ("orgs.csv", text.encode(), "text/csv")}


async def run_import(client, session, headers, text, mapping=None):
    data = {"mapping": json.dumps(mapping)} if mapping else None
    response = await client.post("/imports/commit", files=files(text), data=data, headers=headers)
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    await process_job(session, uuid.UUID(job_id), 1)
    job = await client.get(f"/jobs/{job_id}", headers=headers)
    assert job.json()["status"] == "succeeded", job.text
    return job_id, job.json()["result"]


async def org_total(client, headers) -> int:
    response = await client.get("/organizations?limit=100", headers=headers)
    return response.json()["total"]


async def test_three_row_file_imports_two_and_reports_one(client, tenant, db_session):
    job_id, result = await run_import(client, db_session, tenant.a, THREE_ROWS)

    assert (result["total"], result["imported"], result["invalid"]) == (3, 2, 1)
    assert result["existing"] == 0
    assert await org_total(client, tenant.a) == 2
    report = await client.get(f"/imports/{job_id}/errors", headers=tenant.a)
    assert report.status_code == 200
    assert report.headers["content-type"].startswith("text/csv")
    assert "Website is not a valid URL." in report.text
    assert report.text.startswith("row,status,reason")


async def test_rerunning_the_same_file_creates_no_copies(client, tenant, db_session):
    await run_import(client, db_session, tenant.a, THREE_ROWS)

    preview = await client.post("/imports/preview", files=files(THREE_ROWS), headers=tenant.a)
    commit = await client.post("/imports/commit", files=files(THREE_ROWS), headers=tenant.a)

    body = preview.json()
    assert (body["valid"], body["exists"], body["invalid"]) == (0, 2, 1)
    assert commit.status_code == 422
    assert commit.json()["error"]["code"] == "nothing_to_import"
    assert await org_total(client, tenant.a) == 2


async def test_running_the_import_twice_inserts_nothing_the_second_time(tenant, db_session):
    rows = parse_csv(THREE_ROWS.encode()).rows
    workspace_id = uuid.UUID(tenant.a["X-Workspace-Id"])

    first = await run_import_rows(db_session, workspace_id, rows, "IN")
    second = await run_import_rows(db_session, workspace_id, rows, "IN")

    assert (first["imported"], first["invalid"]) == (2, 1)
    assert (second["imported"], second["existing"], second["invalid"]) == (0, 2, 1)


async def test_preview_reports_every_row_and_writes_nothing(client, tenant):
    text = THREE_ROWS + "Same Again,good1.example.com,Pune\n"

    response = await client.post("/imports/preview", files=files(text), headers=tenant.a)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["total_rows"], body["valid"], body["invalid"], body["exists"]) == (4, 2, 1, 1)
    assert [r["status"] for r in body["rows"]] == ["valid", "invalid", "valid", "exists"]
    assert body["rows"][3]["message"] == "Same as row 2 in this file."
    assert await org_total(client, tenant.a) == 0


async def test_rows_without_a_website_match_on_name_and_city(client, tenant, db_session):
    text = "name,city\nCity Clinic,Pune\nCity Clinic,Delhi\n"
    await run_import(client, db_session, tenant.a, text)

    preview = await client.post("/imports/preview", files=files(text), headers=tenant.a)
    different_city = await client.post(
        "/imports/preview", files=files("name,city\nCity Clinic,Mumbai\n"), headers=tenant.a
    )

    assert (preview.json()["valid"], preview.json()["exists"]) == (0, 2)
    assert different_city.json()["valid"] == 1
    assert await org_total(client, tenant.a) == 2


async def test_same_domain_in_another_workspace_is_imported(client, tenant, db_session):
    await run_import(client, db_session, tenant.a, THREE_ROWS)

    _, result = await run_import(client, db_session, tenant.b, THREE_ROWS)

    assert result["imported"] == 2


async def test_column_mapping_can_be_chosen_explicitly(client, tenant, db_session):
    text = "Org,Web\nMapped Co,mapped.example.com\n"
    mapping = {"Org": "name", "Web": "website"}

    _, result = await run_import(client, db_session, tenant.a, text, mapping)

    assert result["imported"] == 1
    listing = await client.get("/organizations?q=mapped", headers=tenant.a)
    assert listing.json()["items"][0]["normalized_domain"] == "mapped.example.com"
    assert listing.json()["items"][0]["source"] == "csv"


async def test_row_cap_is_enforced(client, tenant):
    text = "name\n" + "\n".join(f"Org {i}" for i in range(5001))

    response = await client.post("/imports/preview", files=files(text), headers=tenant.a)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_csv"


async def test_bad_files_are_rejected_with_a_message(client, tenant):
    missing_name = await client.post(
        "/imports/commit", files=files("website\nacme.com\n"), headers=tenant.a
    )
    nothing_valid = await client.post(
        "/imports/commit", files=files("name,website\nBad,not a url\n"), headers=tenant.a
    )

    assert missing_name.status_code == 422
    assert nothing_valid.status_code == 422
    assert nothing_valid.json()["error"]["code"] == "nothing_to_import"


async def test_error_report_of_another_workspace_is_404(client, tenant, db_session):
    job_id, _ = await run_import(client, db_session, tenant.a, THREE_ROWS)

    response = await client.get(f"/imports/{job_id}/errors", headers=tenant.b)

    assert response.status_code == 404


async def test_template_downloads_and_requires_login(client, tenant):
    anonymous = await client.get("/imports/template")
    response = await client.get("/imports/template", headers=tenant.a)

    assert anonymous.status_code == 401
    assert response.status_code == 200
    assert response.text.startswith("name,industry,website")
