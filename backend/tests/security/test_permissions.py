"""Role-based access control (15A): the permission matrix covers every route and is enforced.

Each route is called with random ids and an empty body. The permission check runs before path,
query and body validation, so a refused call is a 403 whatever the arguments, and nothing runs.
"""

import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.core.permissions import (
    PUBLIC,
    ROLE_PERMISSIONS,
    ROUTES,
    SIGNED_IN,
    Permission,
    Role,
    has_permission,
)
from app.db.session import get_session
from app.main import create_app
from app.models.workspace import WorkspaceMember
from app.services.auth import create_user
from app.services.security import create_access_token
from app.services.tenancy import create_workspace

PASSWORD = "correct horse battery"
NOT_IN_SCHEMA = {"GET /u/{token}", "POST /u/{token}"}
FIXED = {"stage": "workflows", "kind": "email", "key": "database", "industry": "education"}


def openapi_routes() -> set[str]:
    spec = create_app().openapi()["paths"]
    return {
        f"{method.upper()} {path}"
        for path, operations in spec.items()
        for method in operations
        if method in {"get", "post", "put", "patch", "delete"}
    }


def url_for(path: str) -> str:
    import re

    return re.sub(r"\{(\w+)\}", lambda m: FIXED.get(m.group(1), str(uuid.uuid4())), path)


@pytest.fixture
async def client(db_session):
    application = create_app()

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def team(db_session):
    """One workspace with a member of every role."""
    owner = await create_user(db_session, "owner@example.com", PASSWORD, "Owner")
    workspace = await create_workspace(db_session, "Team", owner)
    headers = {}
    members = {}
    for role in Role:
        if role is Role.OWNER:
            user = owner
        else:
            user = await create_user(db_session, f"{role.value}@example.com", PASSWORD, role.value)
            db_session.add(
                WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=role.value)
            )
            await db_session.commit()
        token = create_access_token(user.id, get_settings())
        headers[role] = {
            "Authorization": f"Bearer {token}",
            "X-Workspace-Id": str(workspace.id),
        }
        members[role] = user
    return SimpleNamespace(workspace=workspace, headers=headers, users=members)


def test_matrix_covers_every_route_exactly_once():
    actual = openapi_routes()
    listed = set(ROUTES) | SIGNED_IN | (PUBLIC - NOT_IN_SCHEMA)
    assert not (set(ROUTES) & PUBLIC) and not (set(ROUTES) & SIGNED_IN)
    assert sorted(actual - listed) == [], "routes missing from app/core/permissions.py"
    assert sorted(listed - actual) == [], "permission entries for routes that do not exist"


def test_role_matrix_shape():
    assert ROLE_PERMISSIONS[Role.OWNER] == frozenset(Permission)
    assert ROLE_PERMISSIONS[Role.VIEWER] == frozenset({Permission.VIEW})
    assert Permission.AUDIT_VIEW not in ROLE_PERMISSIONS[Role.ADMIN]
    assert Permission.SUPPRESSION_REMOVE not in ROLE_PERMISSIONS[Role.SALES]
    assert Permission.SETTINGS_MANAGE not in ROLE_PERMISSIONS[Role.SALES]
    for role in Role:
        assert ROLE_PERMISSIONS[Role.VIEWER] <= ROLE_PERMISSIONS[role]
        assert ROLE_PERMISSIONS[role] <= ROLE_PERMISSIONS[Role.OWNER]
    assert not has_permission("nobody", Permission.VIEW)


async def call(client, key: str, headers):
    method, path = key.split(" ", 1)
    kwargs = {"json": {}} if method in {"POST", "PUT", "PATCH"} else {}
    return await client.request(method, url_for(path), headers=headers, **kwargs)


@pytest.mark.parametrize("role", [Role.VIEWER, Role.SALES, Role.ADMIN])
async def test_every_route_outside_the_role_is_refused(client, team, role):
    refused = 0
    for key, permission in ROUTES.items():
        if has_permission(role.value, permission):
            continue
        resp = await call(client, key, team.headers[role])
        assert resp.status_code == 403, f"{role} {key}: {resp.status_code} {resp.text[:200]}"
        assert resp.json()["error"]["code"] == "permission_denied", key
        refused += 1
    assert refused > 0


async def test_every_authenticated_route_runs_the_check(client, team, monkeypatch):
    """With every permission taken away, every route in the table answers 403: none skips the
    dependency."""
    monkeypatch.setitem(ROLE_PERMISSIONS, Role.VIEWER, frozenset())
    for key in ROUTES:
        resp = await call(client, key, team.headers[Role.VIEWER])
        assert resp.status_code == 403, f"{key}: {resp.status_code} {resp.text[:200]}"


async def test_viewer_cannot_approve_send_or_edit_suppression(client, team):
    viewer = team.headers[Role.VIEWER]
    draft, campaign, suppression = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for method, url, body in (
        ("POST", f"/drafts/{draft}/approve", {}),
        ("POST", "/drafts/approve", {"draft_ids": [str(draft)]}),
        ("POST", f"/drafts/{draft}/queue", {}),
        ("POST", f"/campaigns/{campaign}/send", {}),
        ("POST", "/suppressions", {"identifier_type": "email", "value": "x@example.com"}),
        ("POST", f"/suppressions/{suppression}/remove", {"reason": "mistake"}),
    ):
        resp = await client.request(method, url, headers=viewer, json=body)
        assert resp.status_code == 403, (url, resp.text)
    # Reading still works.
    for url in ("/organizations", "/drafts", "/suppressions", "/workspaces/current"):
        resp = await client.get(url, headers=viewer)
        assert resp.status_code == 200, (url, resp.text)


async def test_sales_can_add_but_not_remove_suppression(client, team):
    sales = team.headers[Role.SALES]
    resp = await client.post(
        "/suppressions",
        headers=sales,
        json={"identifier_type": "email", "value": "stop@example.com", "reason": "Asked."},
    )
    assert resp.status_code == 201, resp.text
    entry = resp.json()["id"]
    resp = await client.post(
        f"/suppressions/{entry}/remove", headers=sales, json={"reason": "mistake"}
    )
    assert resp.status_code == 403
    resp = await client.post(
        f"/suppressions/{entry}/remove", headers=team.headers[Role.ADMIN], json={"reason": "x"}
    )
    assert resp.status_code != 403, resp.text


async def test_current_workspace_reports_role_and_permissions(client, team):
    for role in Role:
        body = (await client.get("/workspaces/current", headers=team.headers[role])).json()
        assert body["role"] == role.value
        assert set(body["permissions"]) == {p.value for p in ROLE_PERMISSIONS[role]}


async def test_auth_me_needs_only_a_session(client, db_session):
    loner = await create_user(db_session, "loner@example.com", PASSWORD, "No workspace")
    headers = {"Authorization": f"Bearer {create_access_token(loner.id, get_settings())}"}
    assert (await client.get("/auth/me", headers=headers)).status_code == 200
    assert (await client.get("/organizations", headers=headers)).status_code == 403


async def test_member_management_rules(client, team):
    owner, admin = team.headers[Role.OWNER], team.headers[Role.ADMIN]
    members = (await client.get("/workspaces/current/members", headers=admin)).json()
    by_role = {m["role"]: m for m in members}
    assert set(by_role) == {r.value for r in Role}

    # An admin can change a sales member to viewer, but cannot touch the owner role.
    resp = await client.patch(
        f"/workspaces/current/members/{by_role['sales']['id']}",
        headers=admin,
        json={"role": "viewer"},
    )
    assert resp.status_code == 200 and resp.json()["role"] == "viewer"
    resp = await client.patch(
        f"/workspaces/current/members/{by_role['viewer']['id']}",
        headers=admin,
        json={"role": "owner"},
    )
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "owner_only"
    resp = await client.delete(
        f"/workspaces/current/members/{by_role['owner']['id']}", headers=admin
    )
    assert resp.status_code == 403

    # The last owner can be neither demoted nor removed.
    resp = await client.patch(
        f"/workspaces/current/members/{by_role['owner']['id']}",
        headers=owner,
        json={"role": "admin"},
    )
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "last_owner"

    # Adding: existing users only, once.
    resp = await client.post(
        "/workspaces/current/members", headers=owner, json={"email": "nobody@example.com"}
    )
    assert resp.status_code == 404
    resp = await client.post(
        "/workspaces/current/members",
        headers=owner,
        json={"email": "admin@example.com", "role": "sales"},
    )
    assert resp.status_code == 409

    # A viewer cannot manage members.
    resp = await client.delete(
        f"/workspaces/current/members/{by_role['admin']['id']}",
        headers=team.headers[Role.VIEWER],
    )
    assert resp.status_code == 403


def test_security_doc_matrix_is_current():
    from pathlib import Path

    from scripts.permission_matrix import render

    doc = (Path(__file__).resolve().parents[3] / "docs" / "SECURITY.md").read_text()
    start = doc.index("<!-- permission-matrix:start -->") + len("<!-- permission-matrix:start -->")
    end = doc.index("<!-- permission-matrix:end -->")
    assert doc[start:end].strip() == render().strip(), (
        "docs/SECURITY.md is out of date: paste `uv run python -m scripts.permission_matrix`"
    )
