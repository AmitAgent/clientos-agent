from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.main import create_app
from app.services.auth import create_user
from app.services.security import create_access_token

PASSWORD = "correct horse battery"
EMAIL = "owner@example.com"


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


async def make_user(session, active=True):
    user = await create_user(session, EMAIL, PASSWORD, "Owner")
    if not active:
        user.is_active = False
        await session.commit()
    return user


async def login(client, email=EMAIL, password=PASSWORD):
    return await client.post("/auth/login", json={"email": email, "password": password})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def test_login_success_and_me(client, db_session):
    user = await make_user(db_session)
    resp = await login(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    me = await client.get("/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["email"] == EMAIL
    assert me.json()["id"] == str(user.id)


async def test_login_email_is_case_insensitive(client, db_session):
    await make_user(db_session)
    assert (await login(client, email="  OWNER@Example.com ")).status_code == 200


async def test_wrong_password_and_unknown_email_look_identical(client, db_session):
    await make_user(db_session)
    wrong = await login(client, password="not the password")
    unknown = await login(client, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    # Identical apart from the per-request id (15D).
    without_id = [
        {k: v for k, v in r.json()["error"].items() if k != "request_id"} for r in (wrong, unknown)
    ]
    assert without_id[0] == without_id[1]
    assert wrong.json()["error"]["code"] == "invalid_credentials"


async def test_inactive_user_cannot_login(client, db_session):
    await make_user(db_session, active=False)
    assert (await login(client)).status_code == 401


async def test_inactive_user_token_is_rejected(client, db_session):
    user = await make_user(db_session)
    token = create_access_token(user.id, get_settings())
    user.is_active = False
    await db_session.commit()
    assert (await client.get("/auth/me", headers=bearer(token))).status_code == 401


async def test_expired_token_is_rejected(client, db_session):
    user = await make_user(db_session)
    token = create_access_token(user.id, get_settings(), expires_delta=timedelta(minutes=-1))
    resp = await client.get("/auth/me", headers=bearer(token))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_token"


async def test_token_signed_with_wrong_secret_is_rejected(client, db_session):
    user = await make_user(db_session)
    forged = jwt.encode(
        {"sub": str(user.id), "exp": datetime.now(UTC) + timedelta(hours=1)},
        "some-other-secret-that-is-long-enough-1234567890",
        algorithm="HS256",
    )
    assert (await client.get("/auth/me", headers=bearer(forged))).status_code == 401


async def test_missing_and_garbage_token_are_rejected(client):
    assert (await client.get("/auth/me")).status_code == 401
    assert (await client.get("/auth/me", headers=bearer("garbage"))).status_code == 401


async def test_password_is_hashed_and_never_returned(client, db_session):
    user = await make_user(db_session)
    assert user.password_hash.startswith("$argon2")
    assert PASSWORD not in user.password_hash
    resp = await login(client)
    me = await client.get("/auth/me", headers=bearer(resp.json()["access_token"]))
    for r in (resp, me):
        assert "argon2" not in r.text
        assert "password" not in r.text.lower()


async def test_no_signup_route(client):
    for path in ("/auth/register", "/auth/signup", "/users"):
        resp = await client.post(path, json={"email": EMAIL, "password": PASSWORD})
        assert resp.status_code in (404, 405)


async def test_create_user_rejects_duplicates_and_weak_passwords(db_session):
    await make_user(db_session)
    with pytest.raises(AppError) as dup:
        await create_user(db_session, EMAIL.upper(), PASSWORD)
    assert dup.value.status_code == 409
    with pytest.raises(AppError) as weak:
        await create_user(db_session, "other@example.com", "short")
    assert weak.value.code == "weak_password"
