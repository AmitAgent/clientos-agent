"""Page claim extraction (4C) as a tracked agent execution that stores its claims."""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.org_research.extract import AGENT, PageInput, run_page_extraction
from app.integrations.llm.structured import LLMOutputInvalid
from app.models.agent_execution import AgentExecution
from app.services.auth import create_user
from app.services.tenancy import create_workspace
from evals.suites.org_research_extract import brief, page_reply
from tests.helpers.fake_llm import scripted
from tests.helpers.orgs import load_org

SCHOOL = load_org("sunrise_public_school")
CONTACT = PageInput(SCHOOL.page_url("contact"), SCHOOL.pages["contact"])


@pytest.fixture
def sessions(db_session):
    connection = db_session.bind

    def factory():
        return AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )

    return factory


@pytest.fixture
async def workspace(db_session):
    user = await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    return (await create_workspace(db_session, "A", user)).id


async def test_extraction_is_tracked_and_its_claims_stored(db_session, workspace, sessions):
    org_id = uuid.uuid4()
    llm = scripted(page_reply(SCHOOL, "contact"))
    result = await run_page_extraction(
        db_session, workspace, org_id, llm, brief(SCHOOL), CONTACT, session_factory=sessions
    )
    await db_session.commit()

    execution = await db_session.get(AgentExecution, result.execution_id)
    assert (execution.agent, execution.status) == (AGENT, "succeeded")
    assert (execution.prompt_name, execution.prompt_version) == ("org_research", 1)
    assert (execution.entity_type, execution.entity_id, execution.llm_calls) == (
        "organization",
        org_id,
        1,
    )
    assert result.rows and all(r.execution_id == execution.id for r in result.rows)
    assert {r.status for r in result.rows} == {"sourced"}
    assert all(r.subject_id == org_id and r.source_url == CONTACT.url for r in result.rows)


async def test_failed_extraction_is_recorded_and_stores_nothing(db_session, workspace, sessions):
    with pytest.raises(LLMOutputInvalid):
        await run_page_extraction(
            db_session,
            workspace,
            uuid.uuid4(),
            scripted("x", "y", "z"),
            brief(SCHOOL),
            CONTACT,
            session_factory=sessions,
        )
    rows = list(
        await db_session.scalars(select(AgentExecution).where(AgentExecution.agent == AGENT))
    )
    assert [(r.status, r.error_type, r.llm_calls) for r in rows] == [
        ("failed", "LLMOutputInvalid", 3)
    ]
