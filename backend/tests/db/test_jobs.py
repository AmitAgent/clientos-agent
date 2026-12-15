import uuid

import httpx
import pytest

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.jobs.registry import JobContext, job
from app.jobs.runner import process_job
from app.main import create_app
from app.models.job import Job
from app.services.auth import create_user
from app.services.jobs import enqueue_job
from app.services.security import create_access_token
from app.services.tenancy import ensure_default_workspace, scoped_select

PASSWORD = "correct horse battery"

observed_statuses: list[str] = []


@job("test_observe")
async def _observe(ctx: JobContext, payload):
    observed_statuses.append(ctx.job.status)
    return {"seen": True}


@job("test_flaky_once")
async def _flaky_once(ctx: JobContext, payload):
    if ctx.job.attempts < 2:
        raise RuntimeError("temporary glitch")
    return {"attempts": ctx.job.attempts}


class FakeQueue:
    def __init__(self):
        self.ids = []

    async def __call__(self, job_id):
        self.ids.append(job_id)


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


async def make_workspace(session, email):
    user = await create_user(session, email, PASSWORD, "Test User")
    return user, await ensure_default_workspace(session, user)


def auth(user):
    return {"Authorization": f"Bearer {create_access_token(user.id, get_settings())}"}


async def test_enqueue_creates_queued_job(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")
    queue = FakeQueue()
    created = await enqueue_job(db_session, ws.id, "echo", {"hello": "world"}, enqueue=queue)
    assert created.status == "queued"
    assert created.workspace_id == ws.id
    assert queue.ids == [created.id]


async def test_unknown_job_type_is_rejected(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")
    with pytest.raises(AppError) as exc:
        await enqueue_job(db_session, ws.id, "does_not_exist", enqueue=FakeQueue())
    assert exc.value.code == "unknown_job_type"


async def test_echo_job_succeeds(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")
    created = await enqueue_job(db_session, ws.id, "echo", {"n": 1}, enqueue=FakeQueue())
    assert await process_job(db_session, created.id, attempt=1) == "succeeded"
    await db_session.refresh(created)
    assert created.status == "succeeded"
    assert created.progress == 100
    assert created.result == {"echo": {"n": 1}}
    assert created.attempts == 1
    assert created.error is None
    assert created.finished_at is not None


async def test_job_is_running_while_its_handler_executes(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")
    observed_statuses.clear()
    created = await enqueue_job(db_session, ws.id, "test_observe", enqueue=FakeQueue())
    await process_job(db_session, created.id, attempt=1)
    assert observed_statuses == ["running"]


async def test_failing_job_retries_then_stores_its_error(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")
    created = await enqueue_job(db_session, ws.id, "always_fail", enqueue=FakeQueue(), max_tries=3)
    assert await process_job(db_session, created.id, attempt=1) == "retry"
    await db_session.refresh(created)
    assert created.status == "queued"
    assert "RuntimeError" in created.error
    assert await process_job(db_session, created.id, attempt=2) == "retry"
    assert await process_job(db_session, created.id, attempt=3) == "failed"
    await db_session.refresh(created)
    assert created.status == "failed"
    assert "always fails" in created.error
    assert created.attempts == 3
    assert created.finished_at is not None


async def test_flaky_job_succeeds_on_second_attempt(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")
    created = await enqueue_job(
        db_session, ws.id, "test_flaky_once", enqueue=FakeQueue(), max_tries=3
    )
    assert await process_job(db_session, created.id, attempt=1) == "retry"
    assert await process_job(db_session, created.id, attempt=2) == "succeeded"
    await db_session.refresh(created)
    assert created.result == {"attempts": 2}
    assert created.error is None


async def test_finished_job_is_not_run_again(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")
    created = await enqueue_job(db_session, ws.id, "echo", enqueue=FakeQueue())
    await process_job(db_session, created.id, attempt=1)
    assert await process_job(db_session, created.id, attempt=2) == "succeeded"
    await db_session.refresh(created)
    assert created.attempts == 1


async def test_job_without_handler_fails_without_retrying(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")
    row = Job(workspace_id=ws.id, type="removed_handler", payload={}, max_tries=5)
    db_session.add(row)
    await db_session.commit()
    await db_session.refresh(row)
    assert await process_job(db_session, row.id, attempt=1) == "failed"
    await db_session.refresh(row)
    assert row.status == "failed"
    assert "No handler registered" in row.error


async def test_queue_outage_marks_job_failed_and_returns_503(db_session):
    _, ws = await make_workspace(db_session, "a@example.com")

    async def broken(job_id):
        raise ConnectionError("redis is down")

    with pytest.raises(AppError) as exc:
        await enqueue_job(db_session, ws.id, "echo", enqueue=broken)
    assert exc.value.status_code == 503
    row = (await db_session.scalars(scoped_select(Job, ws.id))).one()
    assert row.status == "failed"


async def test_owner_can_read_job_status(client, db_session):
    user, ws = await make_workspace(db_session, "a@example.com")
    created = await enqueue_job(db_session, ws.id, "echo", {"x": 1}, enqueue=FakeQueue())
    resp = await client.get(f"/jobs/{created.id}", headers=auth(user))
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == str(created.id)
    assert body["type"] == "echo"
    assert body["status"] == "queued"


async def test_job_of_another_workspace_is_not_found(client, db_session):
    _, alice_ws = await make_workspace(db_session, "alice@example.com")
    bob, _ = await make_workspace(db_session, "bob@example.com")
    created = await enqueue_job(db_session, alice_ws.id, "echo", enqueue=FakeQueue())
    resp = await client.get(f"/jobs/{created.id}", headers=auth(bob))
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


async def test_job_status_requires_login(client):
    resp = await client.get(f"/jobs/{uuid.uuid4()}")
    assert resp.status_code == 401


async def test_invalid_job_id_is_a_validation_error(client, db_session):
    user, _ = await make_workspace(db_session, "a@example.com")
    resp = await client.get("/jobs/not-a-uuid", headers=auth(user))
    assert resp.status_code == 422


async def test_failed_job_shows_its_error_in_the_api(client, db_session):
    user, ws = await make_workspace(db_session, "a@example.com")
    created = await enqueue_job(db_session, ws.id, "always_fail", enqueue=FakeQueue(), max_tries=1)
    assert await process_job(db_session, created.id, attempt=1) == "failed"
    resp = await client.get(f"/jobs/{created.id}", headers=auth(user))
    assert resp.json()["status"] == "failed"
    assert "always fails" in resp.json()["error"]


# --- 15D: a provider outage opens the circuit breaker and jobs retry later ----------------------

provider_calls: list[int] = []


class _DownProvider:
    def __init__(self, settings):
        pass

    async def send(self, message):
        from app.integrations.email.base import EmailSendError

        provider_calls.append(1)
        raise EmailSendError("connection timed out")


@job("test_send_through_provider")
async def _send_through_provider(ctx: JobContext, payload):
    from app.integrations.email.base import get_email_provider

    provider = get_email_provider("test_down", get_settings())
    await provider.send(None)
    return {}


async def test_provider_outage_opens_breaker_and_jobs_retry(db_session, monkeypatch):
    from app.core import circuit
    from app.integrations.email.base import register_email_provider

    register_email_provider("test_down", _DownProvider)
    circuit.reset_breakers()
    monkeypatch.setattr(get_settings(), "circuit_failure_threshold", 2)
    provider_calls.clear()
    _, ws = await make_workspace(db_session, "a@example.com")
    jobs = [
        await enqueue_job(
            db_session, ws.id, "test_send_through_provider", enqueue=FakeQueue(), max_tries=5
        )
        for _ in range(4)
    ]
    outcomes = [await process_job(db_session, j.id, attempt=1) for j in jobs]
    assert outcomes == ["retry"] * 4  # queued again, not failed
    assert len(provider_calls) == 2  # after two failures the breaker stopped calling SES
    assert circuit.get_breaker("email:test_down").state == circuit.State.OPEN
    await db_session.refresh(jobs[-1])
    assert "circuit open" in jobs[-1].error and jobs[-1].status == "queued"
    circuit.reset_breakers()
