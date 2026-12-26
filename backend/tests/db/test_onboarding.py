"""Client onboarding to Institute OS: checklist, owner, and fees behind the billing permissions."""

import uuid

from app.services.products import INSTITUTE_OS
from tests.db.test_clients import converted, member
from tests.db.test_outreach import api_app, client, org_with_contact, tenant  # noqa: F401

STEPS = [key for key, _ in INSTITUTE_OS.onboarding_steps]


async def begin(client, tenant, db_session):  # noqa: F811
    _, person, _, row = await converted(client, tenant, db_session)
    path = f"/clients/{row['id']}/onboarding"
    assert (await client.get(path, headers=tenant.a)).json() is None
    resp = await client.post(path, json={}, headers=tenant.a)
    assert resp.status_code == 201, resp.text
    return path, person, row


async def test_onboarding_runs_from_start_to_completion(client, tenant, db_session):  # noqa: F811
    path, person, row = await begin(client, tenant, db_session)
    assert (await client.post(path, json={}, headers=tenant.a)).status_code == 409

    async def patch(**body):
        resp = await client.patch(path, json=body, headers=tenant.a)
        assert resp.status_code == 200, resp.text
        return resp.json()

    data = await patch(owner_contact_id=str(person.id), package="Starter", steps={STEPS[0]: True})
    assert data["owner_contact_id"] == str(person.id) and data["package"] == "Starter"
    assert [s["key"] for s in data["steps"] if s["done"]] == [STEPS[0]]
    first_time = data["steps"][0]["done_at"]

    # Unsent fields stay, and ticking a done step again keeps when it was done.
    data = await patch(steps=dict.fromkeys(STEPS, True))
    assert data["package"] == "Starter" and data["completed_at"] is not None
    assert data["steps"][0]["done_at"] == first_time
    timeline = (await client.get(f"/clients/{row['id']}/timeline", headers=tenant.a)).json()
    titles = [i["title"] for i in timeline]
    assert "Institute OS onboarding started." in titles
    assert titles.count("Institute OS onboarding completed.") == 1

    data = await patch(steps={STEPS[-1]: False})
    assert data["completed_at"] is None


async def test_onboarding_refuses_wrong_input(client, tenant, db_session):  # noqa: F811
    path, _, row = await begin(client, tenant, db_session)
    _, stranger = await org_with_contact(db_session, tenant.ws_a, name="Other School")
    for body in (
        {"steps": {"nope": True}},
        {"owner_contact_id": str(stranger.id)},
        {"owner_contact_id": str(uuid.uuid4())},
        {"password": "secret"},
    ):
        assert (await client.patch(path, json=body, headers=tenant.a)).status_code == 422, body
    for body in ({"recurring_fee": "500"}, {"fee_period": "monthly"}, {"setup_fee": "-1"}):
        resp = await client.patch(f"{path}/fees", json=body, headers=tenant.a)
        assert resp.status_code == 422, body
    assert (await client.get(path, headers=tenant.b)).status_code == 404

    reverted = await client.post(
        f"/clients/{row['id']}/revert", json={"reason": "Order was cancelled"}, headers=tenant.a
    )
    assert reverted.status_code == 200
    resp = await client.patch(path, json={"steps": {STEPS[0]: True}}, headers=tenant.a)
    assert resp.status_code == 409


async def test_onboarding_fees_follow_billing_permissions(client, tenant, db_session):  # noqa: F811
    path, _, row = await begin(client, tenant, db_session)
    viewer = await member(db_session, tenant.ws_a, "viewer")
    sales = await member(db_session, tenant.ws_a, "sales")
    fees = {"setup_fee": "5000.00", "recurring_fee": "1500.00", "fee_period": "monthly"}

    assert (await client.patch(f"{path}/fees", json=fees, headers=sales)).status_code == 403
    saved = await client.patch(f"{path}/fees", json=fees, headers=tenant.a)
    assert saved.status_code == 200, saved.text
    assert {k: saved.json()[k] for k in fees} == fees

    assert (await client.get(path, headers=sales)).json()["setup_fee"] == "5000.00"
    seen = (await client.get(path, headers=viewer)).json()
    assert seen["fees_visible"] is False
    assert [seen[k] for k in fees] == [None, None, None]
    timeline = await client.get(f"/clients/{row['id']}/timeline", headers=viewer)
    assert "5000" not in timeline.text and "1500" not in timeline.text
