"""Agent execution logging and the daily AI budget (3D)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.prompts import get_prompt
from app.db.session import get_session
from app.integrations.llm import LLMUnavailable, Message
from app.integrations.llm.base import TierModel
from app.integrations.llm.fake import FakeLLMClient
from app.integrations.llm.structured import run_structured
from app.main import create_app
from app.models.agent_execution import AgentExecution
from app.models.organization import Organization
from app.services.agent_tracking import BudgetExceeded, track_execution
from app.services.auth import create_user
from app.services.security import create_access_token
from app.services.tenancy import create_workspace

HELLO = [Message.user("hello")]
# Expensive fake prices make budgets easy to reach: 1 USD per token in, 2 USD per token out.
PRICED = {
    "fast": TierModel("fake-fast", 1_000_000, 2_000_000),
    "smart": TierModel("fake-smart", 0, 0),
}


class Answer(BaseModel):
    answer: str


@pytest.fixture
def sessions(db_session):
    """Independent sessions on the test connection, like the tracker's own in production."""
    connection = db_session.bind

    def factory():
        return AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )

    return factory


@pytest.fixture
async def tenant(db_session):
    user = await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    ws_a = await create_workspace(db_session, "A", user)
    ws_b = await create_workspace(db_session, "B", user)
    token = create_access_token(user.id, get_settings())

    def headers(workspace):
        return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace.id)}

    return SimpleNamespace(a=ws_a.id, b=ws_b.id, headers_a=headers(ws_a), headers_b=headers(ws_b))


def budget(usd):
    return get_settings().model_copy(update={"workspace_daily_ai_budget": usd})


async def rows(db_session, workspace_id):
    result = await db_session.scalars(
        select(AgentExecution)
        .where(AgentExecution.workspace_id == workspace_id)
        .order_by(AgentExecution.started_at.nulls_first(), AgentExecution.id)
        .execution_options(populate_existing=True)
    )
    return list(result)


async def test_successful_call_is_recorded_with_prompt_model_and_cost(db_session, sessions, tenant):
    prompt = get_prompt("example", 1)
    rendered = prompt.render(
        organization={"name": "Sunrise", "city": None}, focus_areas=[], max_sentences=1
    )
    entity_id = uuid.uuid4()
    fake = FakeLLMClient(["not json", '{"answer": "ok"}'], models=PRICED)

    async with track_execution(
        tenant.a,
        "summary_agent",
        prompt=rendered,
        entity=("organization", entity_id),
        settings=budget(1000),
        session_factory=sessions,
    ) as run:
        result = await run_structured(run.llm(fake), Answer, rendered.messages())

    assert result.value.answer == "ok"
    (row,) = await rows(db_session, tenant.a)
    assert row.status == "succeeded" and row.agent == "summary_agent"
    assert (row.prompt_name, row.prompt_version, row.prompt_hash) == ("example", 1, prompt.hash)
    assert (row.provider, row.model, row.tier) == ("fake", "fake-fast", "fast")
    assert row.llm_calls == 2  # the repair attempt is counted too
    assert row.input_tokens == result.usage.input_tokens
    assert row.output_tokens == result.usage.output_tokens
    expected = Decimal(row.input_tokens * 1 + row.output_tokens * 2)
    assert row.cost_usd == expected and row.cost_known
    assert (row.entity_type, row.entity_id) == ("organization", entity_id)
    assert row.started_at and row.finished_at and row.latency_ms >= 0
    assert row.error is None


async def test_failed_call_is_recorded_and_the_error_propagates(db_session, sessions, tenant):
    fake = FakeLLMClient([LLMUnavailable("Groq is unavailable (503) after retries.")])
    with pytest.raises(LLMUnavailable):
        async with track_execution(
            tenant.a, "agent", settings=budget(10), session_factory=sessions
        ) as run:
            await run.llm(fake).generate(HELLO)

    (row,) = await rows(db_session, tenant.a)
    assert row.status == "failed"
    assert row.error_type == "LLMUnavailable"
    assert row.error == "Groq is unavailable (503) after retries."
    assert row.llm_calls == 0 and row.finished_at is not None


async def test_errors_outside_the_llm_are_recorded_too(db_session, sessions, tenant):
    with pytest.raises(ValueError):
        async with track_execution(
            tenant.a, "agent", settings=budget(10), session_factory=sessions
        ):
            raise ValueError("bad input")
    (row,) = await rows(db_session, tenant.a)
    assert (row.status, row.error_type, row.error) == ("failed", "ValueError", "bad input")


async def test_exceeding_the_budget_blocks_the_next_call(db_session, sessions, tenant):
    settings = budget(5)
    async with track_execution(
        tenant.a, "agent", settings=settings, session_factory=sessions
    ) as run:
        await run.llm(FakeLLMClient(["two words"], models=PRICED)).generate(HELLO)  # 1 + 4 = $5

    with pytest.raises(BudgetExceeded) as info:
        async with track_execution(tenant.a, "agent", settings=settings, session_factory=sessions):
            pytest.fail("the block must not run")
    assert info.value.spent_usd == 5 and info.value.budget_usd == 5
    assert "WORKSPACE_DAILY_AI_BUDGET" in str(info.value)

    first, blocked = await rows(db_session, tenant.a)
    assert first.cost_usd == 5 and first.status == "succeeded"
    assert blocked.status == "blocked" and blocked.error_type == "BudgetExceeded"
    assert blocked.llm_calls == 0 and blocked.cost_usd == 0


async def test_budget_is_checked_before_every_call_within_a_run(db_session, sessions, tenant):
    fake = FakeLLMClient(["two words", "never sent"], models=PRICED)
    with pytest.raises(BudgetExceeded):
        async with track_execution(
            tenant.a, "agent", settings=budget(3), session_factory=sessions
        ) as run:
            llm = run.llm(fake)
            await llm.generate(HELLO)  # costs $5, over the $3 cap
            await llm.generate(HELLO)

    assert len(fake.calls) == 1
    (row,) = await rows(db_session, tenant.a)
    assert (row.status, row.error_type, row.llm_calls, row.cost_usd) == (
        "failed",
        "BudgetExceeded",
        1,
        5,
    )


async def test_zero_budget_blocks_everything(db_session, sessions, tenant):
    with pytest.raises(BudgetExceeded):
        async with track_execution(tenant.a, "agent", settings=budget(0), session_factory=sessions):
            pass
    assert [r.status for r in await rows(db_session, tenant.a)] == ["blocked"]


async def test_budget_is_per_workspace_and_per_utc_day(db_session, sessions, tenant):
    yesterday = datetime.now(UTC) - timedelta(days=1, hours=1)
    db_session.add_all(
        [
            AgentExecution(
                workspace_id=tenant.a, agent="old", status="succeeded",
                cost_usd=Decimal(100), created_at=yesterday,
            ),
            AgentExecution(
                workspace_id=tenant.b, agent="other", status="succeeded", cost_usd=Decimal(100)
            ),
        ]
    )  # fmt: skip
    await db_session.commit()

    async with track_execution(
        tenant.a, "agent", settings=budget(1), session_factory=sessions
    ) as run:
        await run.llm(FakeLLMClient(["ok"])).generate(HELLO)
    statuses = [r.status for r in await rows(db_session, tenant.a)]
    assert statuses == ["succeeded", "succeeded"]


async def test_unknown_price_is_flagged(db_session, sessions, tenant):
    unpriced = {"fast": TierModel("mystery", None, None), "smart": TierModel("m", 0, 0)}
    async with track_execution(
        tenant.a, "agent", settings=budget(1), session_factory=sessions
    ) as run:
        await run.llm(FakeLLMClient(["ok"], models=unpriced)).generate(HELLO)
    (row,) = await rows(db_session, tenant.a)
    assert row.cost_known is False and row.cost_usd == 0


async def test_audit_rows_survive_a_rollback_of_the_callers_work(db_session, sessions, tenant):
    caller = sessions()  # the agent's own unit of work, separate from the tracker's sessions
    with pytest.raises(RuntimeError):
        async with track_execution(tenant.a, "agent", settings=budget(1), session_factory=sessions):
            caller.add(Organization(workspace_id=tenant.a, name="Draft", normalized_name="draft"))
            await caller.flush()
            await caller.rollback()  # the agent abandons its work...
            raise RuntimeError("agent crashed")  # ...and fails
    await caller.close()

    assert await db_session.scalar(select(Organization).where(Organization.name == "Draft")) is None
    (row,) = await rows(db_session, tenant.a)
    assert row.status == "failed" and row.error == "agent crashed"


async def test_child_runs_point_to_their_parent(db_session, sessions, tenant):
    async with track_execution(
        tenant.a, "parent", settings=budget(1), session_factory=sessions
    ) as parent:
        async with track_execution(
            tenant.a, "child", parent_id=parent.id, settings=budget(1), session_factory=sessions
        ):
            pass
    by_agent = {r.agent: r for r in await rows(db_session, tenant.a)}
    assert by_agent["child"].parent_id == by_agent["parent"].id == parent.id


# --- API --------------------------------------------------------------------------------------


@pytest.fixture
async def client(db_session):
    application = create_app(get_settings().model_copy(update={"workspace_daily_ai_budget": 7.5}))

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_list_api_filters_and_reports_spend(db_session, sessions, client, tenant):
    entity_id = uuid.uuid4()
    settings = budget(1000)
    async with track_execution(
        tenant.a,
        "summary",
        entity=("organization", entity_id),
        settings=settings,
        session_factory=sessions,
    ) as run:
        await run.llm(FakeLLMClient(["two words"], models=PRICED)).generate(HELLO)
    with pytest.raises(ValueError):
        async with track_execution(
            tenant.a, "research", settings=settings, session_factory=sessions
        ):
            raise ValueError("boom")  # fmt: skip

    resp = await client.get("/agent-executions", headers=tenant.headers_a)
    assert resp.status_code == 200, resp.text
    page = resp.json()
    assert page["total"] == 2
    assert [i["agent"] for i in page["items"]] == ["research", "summary"]  # newest first
    assert page["spent_today_usd"] == 5.0 and page["daily_budget_usd"] == 7.5
    summary = page["items"][1]
    assert summary["cost_usd"] == 5.0 and summary["model"] == "fake-fast"

    for query, agents in (
        ("status=failed", ["research"]),
        ("agent=summary", ["summary"]),
        (f"entity_type=organization&entity_id={entity_id}", ["summary"]),
    ):
        resp = await client.get(f"/agent-executions?{query}", headers=tenant.headers_a)
        assert [i["agent"] for i in resp.json()["items"]] == agents

    other = await client.get("/agent-executions", headers=tenant.headers_b)
    assert other.json()["total"] == 0 and other.json()["spent_today_usd"] == 0
    bad = await client.get("/agent-executions?status=weird", headers=tenant.headers_a)
    assert bad.status_code == 422
