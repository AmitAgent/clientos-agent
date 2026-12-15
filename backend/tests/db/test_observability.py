"""Observability (15E): error tracking, the metrics endpoint and alerts."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sentry_sdk.transport import Transport
from sqlalchemy import select

from app.core import observability
from app.core.config import get_settings
from app.db.session import get_session
from app.main import create_app
from app.models.agent_execution import AgentExecution
from app.models.communication import CommunicationLog
from app.models.job import Job
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.services import alerts, system_health
from app.services.auth import create_user
from app.services.tenancy import create_workspace


class CapturingTransport(Transport):
    """Stands in for Sentry's HTTP transport: keeps the events."""

    def __init__(self):
        super().__init__()
        self.events: list[dict] = []

    def capture_envelope(self, envelope):
        for item in envelope.items:
            payload = item.payload.json
            if payload and payload.get("exception"):
                self.events.append(payload)


@pytest.fixture
def tracker():
    """Call ``tracker.start()`` after create_app (which configures tracking from settings)."""
    transport = CapturingTransport()

    def start():
        observability.init_error_tracking(
            "https://public@errors.example.invalid/1", "test", "abc123", transport=transport
        )

    transport.start = start
    yield transport
    observability.init_error_tracking("", "test", "abc123")


def test_forced_exception_appears_in_error_tracking(tracker):
    app = create_app()

    @app.get("/force-error")
    async def force_error():
        raise RuntimeError("forced failure for rao@sunrise.example.in")

    tracker.start()
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/force-error", headers={"Authorization": "Bearer secret-token"})
    assert resp.status_code == 500
    import sentry_sdk

    sentry_sdk.flush()
    assert len(tracker.events) == 1
    event = tracker.events[0]
    value = event["exception"]["values"][0]
    assert value["type"] == "RuntimeError"
    assert "rao@" not in value["value"] and "r***@sunrise.example.in" in value["value"]
    assert event["tags"]["request_id"] == resp.headers["x-request-id"]
    assert event["environment"] == "test" and event["release"] == "abc123"
    # (Source context lines quote this test file, so check request data and breadcrumbs.)
    assert "secret-token" not in str(event.get("request", {}))
    assert "secret-token" not in str(event.get("breadcrumbs", {}))


def test_handled_errors_are_not_sent(tracker):
    client = TestClient(create_app(), raise_server_exceptions=False)
    tracker.start()
    assert client.get("/organizations").status_code == 401
    import sentry_sdk

    sentry_sdk.flush()
    assert tracker.events == []


@pytest.fixture
async def api(db_session):
    application = create_app()

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def workspace(db_session):
    owner = await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    ws = await create_workspace(db_session, "Ops", owner)
    return ws


async def test_metrics_endpoint_lists_queue_depth(api, db_session, workspace, monkeypatch):
    for _ in range(3):
        db_session.add(Job(workspace_id=workspace.id, type="echo", payload={}, status="queued"))
    db_session.add(
        Job(
            workspace_id=workspace.id,
            type="echo",
            payload={},
            status="failed",
            finished_at=datetime.now(UTC),
        )
    )
    await db_session.commit()
    resp = await api.get("/metrics")
    assert resp.status_code == 200
    text = resp.text
    assert "# TYPE clientos_queue_depth gauge" in text
    assert 'clientos_queue_depth{source="jobs"}' in text
    line = next(x for x in text.splitlines() if x.startswith('clientos_queue_depth{source="jobs"}'))
    assert int(line.split()[-1]) >= 3
    assert 'clientos_job_failures{window="1h"}' in text
    assert "clientos_ai_cost_usd_today" in text

    # With a token set, the token is required.
    monkeypatch.setattr(get_settings(), "metrics_token", type(get_settings().metrics_token)("t0k"))
    application = create_app()
    application.dependency_overrides[get_session] = api._transport.app.dependency_overrides[
        get_session
    ]
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        assert (await c.get("/metrics")).status_code == 401
        ok = await c.get("/metrics", headers={"Authorization": "Bearer t0k"})
        assert ok.status_code == 200


async def add_mail(db_session, ws, sent, bounced):
    org = Organization(workspace_id=ws.id, name="Org", normalized_name="org")
    db_session.add(org)
    await db_session.flush()
    now = datetime.now(UTC) - timedelta(hours=1)
    for i in range(sent):
        db_session.add(
            CommunicationLog(
                workspace_id=ws.id,
                organization_id=org.id,
                channel="email",
                direction="outbound",
                status="bounced" if i < bounced else "delivered",
                body="x",
                sent_at=now,
            )
        )
    await db_session.commit()


async def test_alerts_on_bounce_spikes_and_budget_burn(db_session, workspace, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "workspace_daily_ai_budget", 1.0)
    monkeypatch.setattr(settings, "alert_emails", "ops@acme.example")
    sent_emails = []

    async def fake_email(**kwargs):
        sent_emails.append(kwargs["to"])
        return "id"

    monkeypatch.setattr("app.services.dispatch.send_owner_email", fake_email)
    await add_mail(db_session, workspace, sent=40, bounced=4)  # 10% > 5%
    db_session.add(
        AgentExecution(
            workspace_id=workspace.id,
            agent="test",
            status="succeeded",
            cost_usd=Decimal("0.85"),
        )
    )
    await db_session.commit()

    deduper = alerts.MemoryDeduper()
    fired = await alerts.check(db_session, settings, deduper)
    assert sorted(a.key for a in fired) == ["bounce_spike", "budget_burn"]
    assert sent_emails == ["ops@acme.example", "ops@acme.example"]
    notes = (
        await db_session.scalars(
            select(Notification).where(Notification.workspace_id == workspace.id)
        )
    ).all()
    assert sorted(n.kind for n in notes) == ["alert_bounce_spike", "alert_budget_burn"]
    assert all(n.urgency == "high" for n in notes)

    # The same alerts are not sent twice in a day.
    assert await alerts.check(db_session, settings, deduper) == []


async def test_no_alert_below_thresholds(db_session, workspace):
    await add_mail(db_session, workspace, sent=40, bounced=1)  # 2.5%
    snap = await system_health.collect(db_session, get_settings(), include_redis=False)
    assert alerts.evaluate(snap, get_settings()) == []
    # Too few emails to judge, even at a high rate.
    owner = await db_session.get(
        User, await db_session.scalar(select(WorkspaceMember.user_id).limit(1))
    )
    other = await create_workspace(db_session, "Small", owner)
    await add_mail(db_session, other, sent=5, bounced=3)
    snap = await system_health.collect(db_session, get_settings(), include_redis=False)
    assert alerts.evaluate(snap, get_settings()) == []
