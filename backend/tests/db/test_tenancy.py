import httpx
import pytest
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.session import get_session
from app.main import create_app
from app.services.auth import create_user
from app.services.security import create_access_token
from app.services.tenancy import (
    create_workspace,
    ensure_default_workspace,
    get_scoped,
    scoped_select,
)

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


async def make_user(session, email):
    return await create_user(session, email, PASSWORD, "Test User")


def auth(user, workspace_id=None):
    headers = {"Authorization": f"Bearer {create_access_token(user.id, get_settings())}"}
    if workspace_id is not None:
        headers["X-Workspace-Id"] = str(workspace_id)
    return headers


async def test_scoped_select_isolates_workspaces(db_session, scoped_widget_cls):
    owner = await make_user(db_session, "owner@example.com")
    ws_a = await create_workspace(db_session, "A", owner)
    ws_b = await create_workspace(db_session, "B", owner)
    db_session.add(scoped_widget_cls(workspace_id=ws_a.id, name="a-only"))
    await db_session.commit()

    in_a = (await db_session.scalars(scoped_select(scoped_widget_cls, ws_a.id))).all()
    in_b = (await db_session.scalars(scoped_select(scoped_widget_cls, ws_b.id))).all()
    assert [w.name for w in in_a] == ["a-only"]
    assert in_b == []


async def test_get_scoped_hides_rows_of_other_workspaces(db_session, scoped_widget_cls):
    owner = await make_user(db_session, "owner@example.com")
    ws_a = await create_workspace(db_session, "A", owner)
    ws_b = await create_workspace(db_session, "B", owner)
    widget = scoped_widget_cls(workspace_id=ws_a.id, name="secret")
    db_session.add(widget)
    await db_session.commit()

    assert await get_scoped(db_session, scoped_widget_cls, widget.id, ws_a.id) is not None
    assert await get_scoped(db_session, scoped_widget_cls, widget.id, ws_b.id) is None


async def test_ensure_default_workspace_is_idempotent(db_session):
    user = await make_user(db_session, "owner@example.com")
    first = await ensure_default_workspace(db_session, user)
    second = await ensure_default_workspace(db_session, user)
    assert first.id == second.id


async def test_member_gets_current_workspace(client, db_session):
    user = await make_user(db_session, "owner@example.com")
    workspace = await ensure_default_workspace(db_session, user)
    resp = await client.get("/workspaces/current", headers=auth(user))
    assert resp.status_code == 200
    assert resp.json()["id"] == str(workspace.id)
    chosen = await client.get("/workspaces/current", headers=auth(user, workspace.id))
    assert chosen.status_code == 200


async def test_user_without_membership_is_rejected(client, db_session):
    user = await make_user(db_session, "loner@example.com")
    resp = await client.get("/workspaces/current", headers=auth(user))
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "no_workspace_access"


async def test_cannot_use_another_users_workspace(client, db_session):
    alice = await make_user(db_session, "alice@example.com")
    bob = await make_user(db_session, "bob@example.com")
    await ensure_default_workspace(db_session, alice)
    bobs = await ensure_default_workspace(db_session, bob)
    resp = await client.get("/workspaces/current", headers=auth(alice, bobs.id))
    assert resp.status_code == 403


async def test_invalid_workspace_header_is_a_400(client, db_session):
    user = await make_user(db_session, "owner@example.com")
    await ensure_default_workspace(db_session, user)
    resp = await client.get("/workspaces/current", headers=auth(user, "not-a-uuid"))
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_workspace"


async def test_workspace_id_is_required_on_scoped_tables(db_session, scoped_widget_cls):
    db_session.add(scoped_widget_cls(name="orphan"))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()
