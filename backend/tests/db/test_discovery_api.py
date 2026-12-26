"""Discovery runs (2J): job, de-duplication, cost cap, failures and the API."""

import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.db.session import get_session
from app.integrations.discovery.base import DiscoveryError
from app.integrations.discovery.google_places import GooglePlacesProvider
from app.jobs.runner import process_job
from app.main import create_app
from app.models.discovery_run import DiscoveryRun
from app.models.job import Job
from app.schemas.discovery import DiscoveredOrganization, DiscoveryCriteria, DiscoveryResult
from app.services.auth import create_user
from app.services.discovery import execute_run
from app.services.security import create_access_token
from app.services.tenancy import create_workspace

CRITERIA = {"industry": "Education", "location": "Patna, Bihar, India", "target_type": "school"}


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
    user = await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    ws_a = await create_workspace(db_session, "A", user)
    ws_b = await create_workspace(db_session, "B", user)
    token = create_access_token(user.id, get_settings())

    def headers(workspace):
        return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace.id)}

    return SimpleNamespace(a=headers(ws_a), b=headers(ws_b), ws_a=ws_a, user=user)


@pytest.fixture(autouse=True)
def no_queue(monkeypatch):
    async def fake_enqueue(job_id):
        return None

    monkeypatch.setattr("app.services.jobs._enqueue_with_arq", fake_enqueue)


async def start(client, headers, status=202, **criteria):
    resp = await client.post("/discovery/runs", json={**CRITERIA, **criteria}, headers=headers)
    assert resp.status_code == status, resp.text
    return resp.json()


async def work(db_session, run):
    """What the worker does for the run's job."""
    return await process_job(db_session, uuid.UUID(run["job_id"]), 1)


async def detail(client, headers, run_id):
    resp = await client.get(f"/discovery/runs/{run_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def org_names(client, headers):
    resp = await client.get("/organizations?limit=100", headers=headers)
    return sorted(o["name"] for o in resp.json()["items"])


async def test_fake_run_adds_n_organizations(db_session, client, tenant):
    run = await start(client, tenant.a, quantity=4)
    assert run["status"] == "queued"
    assert run["provider"] == "fake"

    assert await work(db_session, run) == "succeeded"
    done = await detail(client, tenant.a, run["id"])
    assert done["status"] == "succeeded"
    assert (done["results_count"], done["created_count"], done["duplicate_count"]) == (4, 4, 0)
    assert done["stop_reason"] == "quantity_reached"
    assert done["progress"] == 100
    assert done["status_message"] == "4 found: 4 new, 0 duplicates, 0 invalid."
    assert all(r["status"] == "created" and r["organization_id"] for r in done["results"])

    names = await org_names(client, tenant.a)
    assert len(names) == 4
    org = (
        await client.get(
            f"/organizations/{done['results'][0]['organization_id']}", headers=tenant.a
        )
    ).json()
    assert org["source"] == "discovery"
    assert org["source_ref"].startswith("fake:")
    assert org["city"] == "Patna"
    assert await org_names(client, tenant.b) == []  # other workspace untouched


async def test_a_second_run_skips_what_was_already_found(db_session, client, tenant):
    first = await start(client, tenant.a, quantity=3)
    await work(db_session, first)
    second = await start(client, tenant.a, quantity=5)
    await work(db_session, second)

    done = await detail(client, tenant.a, second["id"])
    assert (done["created_count"], done["duplicate_count"]) == (2, 3)
    skipped = [r for r in done["results"] if r["status"] == "duplicate"]
    assert {r["reason"] for r in skipped} == {"Found by an earlier discovery run."}
    assert all(r["duplicate_of_id"] for r in skipped)
    assert len(await org_names(client, tenant.a)) == 5


async def test_existing_organizations_are_skipped_through_duplicate_detection(
    db_session, client, tenant
):
    # Same name and city as the first fake result, entered by hand earlier.
    preview = await start(client, tenant.b, quantity=1)
    await work(db_session, preview)
    first_name = (await detail(client, tenant.b, preview["id"]))["results"][0]["name"]
    manual = await client.post(
        "/organizations", json={"name": first_name.upper(), "city": "Patna"}, headers=tenant.a
    )
    assert manual.status_code == 201

    run = await start(client, tenant.a, quantity=2)
    await work(db_session, run)
    done = await detail(client, tenant.a, run["id"])
    first = done["results"][0]
    assert first["status"] == "duplicate"
    assert first["duplicate_of_id"] == manual.json()["id"]
    assert "both are in Patna" in first["reason"]
    assert done["created_count"] == 1


class StubProvider:
    name = "stub"

    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    async def discover(self, criteria):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def found(name, ref, **extra):
    return DiscoveredOrganization(name=name, source="stub", source_ref=ref, city="Patna", **extra)


async def new_run(db_session, tenant, **criteria):
    run = DiscoveryRun(
        workspace_id=tenant.ws_a.id,
        provider="stub",
        criteria=DiscoveryCriteria(**{**CRITERIA, **criteria}).model_dump(mode="json"),
    )
    db_session.add(run)
    await db_session.commit()
    return run


async def test_duplicates_within_one_run_and_invalid_values(db_session, tenant):
    result = DiscoveryResult(
        organizations=[
            found("Lotus School", "1", website="https://lotus.in", phone="not a phone"),
            found("Lotus School", "2"),  # same name and city as the first
            found("Other Name", "3", website="lotus.in/contact"),  # same domain as the first
            found("!!!", "4"),  # no usable name
            found("Meadow School", "5", website="not a url at all", phone="+91 612 222 3333"),
        ]
    )
    run = await new_run(db_session, tenant)
    await execute_run(db_session, run, StubProvider(result), "IN")

    statuses = [r["status"] for r in run.results]
    assert statuses == ["created", "duplicate", "duplicate", "invalid", "created"]
    assert (run.created_count, run.duplicate_count, run.invalid_count) == (2, 2, 1)
    assert run.stop_reason == "no_more_results"  # asked for 20, got 5


async def test_cost_cap_stops_a_run_early_with_a_clear_status(db_session, client, tenant):
    pages = [
        {
            "places": [
                {"id": f"p{p}-{i}", "displayName": {"text": f"Cap School {p * 20 + i}"}}
                for i in range(20)
            ],
            "nextPageToken": f"t{p}",
        }
        for p in range(3)
    ]
    responses = iter(pages)
    google = GooglePlacesProvider(
        "key",
        max_cost_usd=0.08,
        max_results=60,
        search_cost_usd=0.035,
        details_cost_usd=0.02,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=next(responses))),
    )
    run = await new_run(db_session, tenant, quantity=60)
    run.job_id = None
    await execute_run(db_session, run, google, "IN")

    assert run.truncated and run.stop_reason == "cost_cap"
    assert (run.results_count, run.created_count, run.calls_made) == (40, 40, 2)
    done = await detail(client, tenant.a, run.id)
    assert done["status"] == "succeeded"
    assert done["status_message"].startswith(
        "Stopped early at the cost cap after 2 calls (~$0.07)."
    )


async def test_provider_failure_is_visible_and_not_retried(db_session, client, tenant, monkeypatch):
    stub = StubProvider(error=DiscoveryError("Google Places returned 403. Check the key."))
    monkeypatch.setattr("app.jobs.discovery.get_provider", lambda name, settings: stub)
    run = await start(client, tenant.a)

    assert await work(db_session, run) == "failed"
    job = await db_session.get(Job, uuid.UUID(run["job_id"]))
    assert job.max_tries == 1 and job.status == "failed"
    done = await detail(client, tenant.a, run["id"])
    assert done["status"] == "failed"
    assert done["error"] == "Google Places returned 403. Check the key."
    assert done["status_message"] == "Failed: Google Places returned 403. Check the key."

    # Running the finished job again never calls the provider a second time.
    assert await work(db_session, run) == "failed"
    assert stub.calls == 1


async def test_unexpected_errors_are_reported_without_internals(
    db_session, client, tenant, monkeypatch
):
    stub = StubProvider(error=RuntimeError("secret internals"))
    monkeypatch.setattr("app.jobs.discovery.get_provider", lambda name, settings: stub)
    run = await start(client, tenant.a)
    assert await work(db_session, run) == "failed"
    done = await detail(client, tenant.a, run["id"])
    assert done["error"] == "Unexpected error (RuntimeError). Details are in the server log."


async def test_a_job_that_died_outside_the_handler_shows_the_run_as_failed(
    db_session, client, tenant
):
    run = await start(client, tenant.a)
    job = await db_session.get(Job, uuid.UUID(run["job_id"]))
    job.status, job.error = "failed", "Worker lost."
    await db_session.commit()

    done = await detail(client, tenant.a, run["id"])
    assert (done["status"], done["error"]) == ("failed", "Worker lost.")
    await start(client, tenant.a)  # and it no longer blocks a new run


async def test_api_guards(db_session, client, tenant, monkeypatch):
    await start(client, tenant.a, quantity=2)
    busy = await start(client, tenant.a, status=409)
    assert busy["error"]["code"] == "discovery_running"
    await start(client, tenant.b)  # another workspace is independent

    bad = await client.post("/discovery/runs", json={"industry": "x"}, headers=tenant.a)
    assert bad.status_code == 422

    listed = await client.get("/discovery/runs", headers=tenant.a)
    assert len(listed.json()) == 1 and "results" not in listed.json()[0]
    other = listed.json()[0]["id"]
    assert (await client.get(f"/discovery/runs/{other}", headers=tenant.b)).status_code == 404


async def test_missing_api_key_fails_before_anything_is_queued(client, tenant, api_app):
    api_app.state.settings = get_settings().model_copy(
        update={"discovery_provider": "google_places", "google_places_api_key": None}
    )
    resp = await start(client, tenant.a, status=400)
    assert resp["error"]["code"] == "discovery_unavailable"
    assert "GOOGLE_PLACES_API_KEY" in resp["error"]["message"]
    assert (await client.get("/discovery/runs", headers=tenant.a)).json() == []


async def test_an_area_is_stored_with_the_run_and_checked(db_session, client, tenant):
    area = {"latitude": 25.95, "longitude": 86.25, "radius_km": 10.0}
    body = {**CRITERIA, "area": area}
    started = await client.post("/discovery/runs", json=body, headers=tenant.a)
    assert started.status_code == 202, started.text
    assert started.json()["criteria"]["area"] == area

    bad = {**CRITERIA, "area": {**area, "radius_km": 500}}
    resp = await client.post("/discovery/runs", json=bad, headers=tenant.a)
    assert resp.status_code == 422
