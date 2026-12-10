"""Research claims (3E): database rules, recording, review API and merges."""

import uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.session import get_session
from app.main import create_app
from app.models.research_claim import ResearchClaim
from app.schemas.claims import Claim
from app.services.auth import create_user
from app.services.claims import record_claims
from app.services.security import create_access_token
from app.services.tenancy import create_workspace

SOURCED = Claim(
    claim_text="Offers classes 1-12.",
    category="services",
    status="sourced",
    confidence=0.9,
    source_url="https://school.example/about",
    source_excerpt="We offer classes from 1 to 12.",
)
GUESS = Claim(
    claim_text="Probably uses paper registers.", category="operations", status="assumption"
)


@pytest.fixture
async def client(db_session):
    application = create_app(get_settings())

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    transport = httpx.ASGITransport(app=application)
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

    return SimpleNamespace(
        user=user, a=ws_a.id, b=ws_b.id, headers_a=headers(ws_a), headers_b=headers(ws_b)
    )


async def test_record_claims_stores_machine_status(db_session, tenant):
    subject = ("organization", uuid.uuid4())
    sourced, guess = await record_claims(db_session, tenant.a, subject, [SOURCED, GUESS])
    await db_session.commit()
    assert (sourced.status, sourced.machine_status) == ("sourced", "sourced")
    assert sourced.source_url == SOURCED.source_url and sourced.reviewed_at is None
    assert (guess.status, guess.source_url) == ("assumption", None)


async def test_record_claims_revalidates_hand_built_claims(db_session, tenant):
    sneaky = Claim.model_construct(claim_text="x", category="a", status="sourced", source_url=None)
    with pytest.raises(ValueError, match="must be inferred"):
        await record_claims(db_session, tenant.a, ("organization", uuid.uuid4()), [sneaky])


def row(workspace_id, **fields):
    values = {
        "workspace_id": workspace_id,
        "subject_type": "organization",
        "subject_id": uuid.uuid4(),
        "claim_text": "x",
        "category": "a",
        "status": "unverified",
        "machine_status": "unverified",
    }
    return ResearchClaim(**{**values, **fields})


@pytest.mark.parametrize(
    ("fields", "constraint"),
    [
        ({"status": "sourced", "machine_status": "sourced"}, "sourced_has_url"),
        ({"status": "confirmed"}, "review_recorded"),
        ({"status": "inferred"}, "status_from_agent_or_review"),
        ({"machine_status": "confirmed", "status": "confirmed"}, "machine_status_known"),
        ({"status": "made_up"}, "status_known|status_from_agent_or_review"),
        ({"confidence": 2.0}, "confidence_range"),
    ],
)
async def test_database_enforces_the_status_rules(db_session, tenant, fields, constraint):
    db_session.add(row(tenant.a, **fields))
    with pytest.raises(IntegrityError, match=constraint):
        await db_session.flush()
    await db_session.rollback()


async def test_list_api_filters_by_subject_status_and_workspace(client, db_session, tenant):
    org = uuid.uuid4()
    await record_claims(db_session, tenant.a, ("organization", org), [SOURCED, GUESS])
    await record_claims(db_session, tenant.a, ("organization", uuid.uuid4()), [GUESS])
    await record_claims(db_session, tenant.b, ("organization", org), [GUESS])
    await db_session.commit()

    resp = await client.get(
        f"/claims?subject_type=organization&subject_id={org}", headers=tenant.headers_a
    )
    assert resp.status_code == 200, resp.text
    page = resp.json()
    assert page["total"] == 2
    assert [c["category"] for c in page["items"]] == ["operations", "services"]

    resp = await client.get("/claims?status=sourced&status=inferred", headers=tenant.headers_a)
    assert [c["status"] for c in resp.json()["items"]] == ["sourced"]
    resp = await client.get("/claims", headers=tenant.headers_b)
    assert resp.json()["total"] == 1
    assert (await client.get("/claims?status=bogus", headers=tenant.headers_a)).status_code == 422


async def test_only_a_user_action_confirms_and_reopen_restores(client, db_session, tenant):
    (claim,) = await record_claims(db_session, tenant.a, ("organization", uuid.uuid4()), [GUESS])
    await db_session.commit()
    url = f"/claims/{claim.id}"

    resp = await client.patch(url, json={"status": "confirmed"}, headers=tenant.headers_a)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "confirmed" and body["machine_status"] == "assumption"
    assert body["reviewed_by_id"] == str(tenant.user.id) and body["reviewed_at"]

    resp = await client.patch(url, json={"status": "reopen"}, headers=tenant.headers_a)
    body = resp.json()
    assert (body["status"], body["reviewed_by_id"], body["reviewed_at"]) == (
        "assumption",
        None,
        None,
    )

    resp = await client.patch(url, json={"status": "rejected"}, headers=tenant.headers_a)
    assert resp.json()["status"] == "rejected"

    # Machine statuses cannot be set through the API, and nothing works without a user.
    for status in ("sourced", "unverified"):
        bad = await client.patch(url, json={"status": status}, headers=tenant.headers_a)
        assert bad.status_code == 422
    anonymous = await client.patch(url, json={"status": "confirmed"})
    assert anonymous.status_code == 401


async def test_editing_marks_the_claim_edited(client, db_session, tenant):
    (claim,) = await record_claims(db_session, tenant.a, ("organization", uuid.uuid4()), [SOURCED])
    await db_session.commit()
    url = f"/claims/{claim.id}"

    same = await client.patch(
        url, json={"claim_text": "Offers classes 1-12."}, headers=tenant.headers_a
    )
    assert same.json()["edited"] is False
    resp = await client.patch(
        url,
        json={"claim_text": "Offers classes 1-10.", "category": "programs"},
        headers=tenant.headers_a,
    )
    body = resp.json()
    assert body["edited"] is True and body["status"] == "sourced"
    assert (body["claim_text"], body["category"]) == ("Offers classes 1-10.", "programs")


async def test_review_is_workspace_scoped(client, db_session, tenant):
    (claim,) = await record_claims(db_session, tenant.a, ("organization", uuid.uuid4()), [GUESS])
    await db_session.commit()
    resp = await client.patch(
        f"/claims/{claim.id}", json={"status": "confirmed"}, headers=tenant.headers_b
    )
    assert resp.status_code == 404
    missing = await client.patch(
        f"/claims/{uuid.uuid4()}", json={"status": "confirmed"}, headers=tenant.headers_a
    )
    assert missing.status_code == 404


async def test_claims_follow_an_organization_merge_and_its_undo(client, db_session, tenant):
    async def create(name, website):
        resp = await client.post(
            "/organizations", json={"name": name, "website": website}, headers=tenant.headers_a
        )
        assert resp.status_code == 201, resp.text
        return uuid.UUID(resp.json()["id"])

    winner = await create("Sunrise School", "https://sunrise.example")
    loser = await create("Sunrise Public School", "https://sunrise-public.example")
    (claim,) = await record_claims(db_session, tenant.a, ("organization", loser), [SOURCED])
    await db_session.commit()

    resp = await client.post(
        f"/organizations/{winner}/merge", json={"loser_id": str(loser)}, headers=tenant.headers_a
    )
    assert resp.status_code == 200, resp.text
    merge_id = resp.json()["merge"]["id"]
    await db_session.refresh(claim)
    assert claim.subject_id == winner

    resp = await client.post(f"/organizations/merges/{merge_id}/revert", headers=tenant.headers_a)
    assert resp.status_code == 200, resp.text
    await db_session.refresh(claim)
    assert claim.subject_id == loser
    assert (
        await db_session.scalar(
            select(ResearchClaim.subject_id).where(ResearchClaim.id == claim.id)
        )
        == loser
    )
