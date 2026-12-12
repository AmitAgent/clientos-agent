"""Database fixtures shared by tests/db, tests/e2e and tests/security (each conftest imports them,
so the throwaway tables are defined once)."""

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base, Model, TenantScopedMixin


class Widget(Model):
    """Throwaway table that exists only for tests."""

    __tablename__ = "test_widgets"
    name: Mapped[str] = mapped_column(default="w")


def test_database_url() -> URL:
    url = make_url(get_settings().database_url)
    return url.set(database=f"{url.database}_test")


@pytest.fixture
def widget_cls():
    return Widget


@pytest_asyncio.fixture(scope="session")
async def test_engine():
    url = test_database_url()
    admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        exists = await conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}
        )
        if not exists:
            await conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    await admin.dispose()

    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine):
    """A session wrapped in a transaction that is rolled back after each test."""
    async with test_engine.connect() as conn:
        trans = await conn.begin()
        session = AsyncSession(
            bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
        try:
            yield session
        finally:
            await session.close()
            await trans.rollback()


class ScopedWidget(TenantScopedMixin, Model):
    """Throwaway tenant-scoped table that proves the isolation helpers."""

    __tablename__ = "test_scoped_widgets"
    name: Mapped[str] = mapped_column(default="w")


@pytest.fixture
def scoped_widget_cls():
    return ScopedWidget


@pytest.fixture(autouse=True)
def lead_hook_sessions(db_session, monkeypatch):
    """Lead event hooks (7B) open their own sessions; keep them inside the test's transaction."""
    import app.services.leads as leads

    def factory():
        return AsyncSession(
            bind=db_session.bind, join_transaction_mode="create_savepoint", expire_on_commit=False
        )

    monkeypatch.setattr(leads, "session_factory", lambda: factory)
    import app.services.identity_resolution as identity_resolution

    monkeypatch.setattr(identity_resolution, "session_factory", lambda: factory)
