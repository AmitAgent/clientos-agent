import uuid
from datetime import datetime

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import get_settings
from app.db.session import get_session
from app.main import create_app


async def _get(app, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


async def test_session_can_query(db_session):
    assert await db_session.scalar(text("SELECT 1")) == 1


async def test_base_model_defaults(db_session, widget_cls):
    widget = widget_cls()
    db_session.add(widget)
    await db_session.commit()  # releases the savepoint only; outer transaction rolls back
    await db_session.refresh(widget)
    assert isinstance(widget.id, uuid.UUID)
    assert isinstance(widget.created_at, datetime)
    assert isinstance(widget.updated_at, datetime)


async def test_rows_do_not_leak_between_tests(db_session, widget_cls):
    count = await db_session.scalar(select(func.count()).select_from(widget_cls))
    assert count == 0


async def test_health_db_ok(db_session):
    app = create_app()

    async def override():
        yield db_session

    app.dependency_overrides[get_session] = override
    resp = await _get(app, "/health/db")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_health_db_down_returns_error_envelope():
    bad_url = make_url(get_settings().database_url).set(port=1)
    engine = create_async_engine(bad_url, connect_args={"timeout": 2})
    app = create_app()

    async def override():
        async with AsyncSession(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override
    resp = await _get(app, "/health/db")
    await engine.dispose()
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "database_unavailable"
