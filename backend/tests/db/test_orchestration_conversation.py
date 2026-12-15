"""Conversation subgraph (13D): each class of inbound message takes its branch end to end."""

import pytest
from sqlalchemy import select

from app.graphs.conversation import BRANCHES, branch_for
from app.models.suppression_record import SuppressionRecord
from tests.db.test_conversations import (  # noqa: F401  fixtures and helpers
    allow,
    api_app,
    channel,
    classification,
    client,
    fakes,
    inbound,
    jobs,
    lead_stage,
    org_with_contact,
    run,
    session_of,
    sessions,
    tenant,
    world,
)
from tests.helpers.conversation import conversation_llm, label

# (message, classifier label, confidence) -> expected branch and what must have happened
CASES = [
    ("Please remove me from your list.", "opt_out", 0.95, "suppress"),
    ("We are not interested, thank you.", "not_interested", 0.95, "stop"),
    ("Stop sending these, maybe?", "opt_out", 0.4, "review"),
    ("This is the third email, it is annoying.", "complaint", 0.95, "review"),
    ("Sounds good, we would like to know more.", "interested", 0.95, "escalate"),
    ("Can you share your prices?", "pricing_request", 0.95, "escalate"),
    ("Does it work on Android phones?", "question", 0.95, "answer"),
    ("I am out of office until Monday.", "out_of_office", 0.95, "automatic"),
    ("Wrong person, I do not handle this.", "wrong_contact", 0.95, "automatic"),
]


def steps_of(row):
    return [a["step"] for a in row.actions]


@pytest.mark.parametrize(("text", "name", "confidence", "branch"), CASES)
async def test_each_class_takes_its_branch(
    db_session, tenant, sessions, text, name, confidence, branch
):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, text)
    llm = conversation_llm(classify=label(name, confidence))
    result = await run(db_session, tenant, log, sessions, llm=llm)
    row = await classification(db_session, log)

    route = next(a for a in result["actions"] if a["step"] == "route")
    assert route["branch"] == branch, result
    assert row.actions == result["actions"]
    steps = steps_of(row)
    assert ("decline" in steps) is BRANCHES[branch]["decline"]
    assert ("reply" in steps) is BRANCHES[branch]["reply"]
    assert "qualify" in steps

    conversation = await session_of(db_session, log)
    if branch == "suppress":
        assert await lead_stage(db_session, w) == "do_not_contact"
        suppressed = await db_session.scalars(
            select(SuppressionRecord.value).where(SuppressionRecord.workspace_id == tenant.ws_a)
        )
        assert w.contact.email in set(suppressed)
    elif branch == "stop":
        assert await lead_stage(db_session, w) == "rejected"
    elif branch == "review":
        assert conversation.ai_paused is True
    elif branch == "escalate":
        qualify = next(a for a in row.actions if a["step"] == "qualify")
        reply = next(a for a in row.actions if a["step"] == "reply")
        assert qualify["path"] == "escalated" or reply.get("handover")
    elif name == "out_of_office":
        assert await lead_stage(db_session, w) == "contacted"  # an auto-reply is not a reply


async def test_unclassified_messages_are_answered_or_handed_over(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Hmm.")
    result = await run(db_session, tenant, log, sessions, llm=None)  # no model: rules only
    route = next(a for a in result["actions"] if a["step"] == "route")
    assert route["branch"] == "answer"
    reply = next(a for a in result["actions"] if a["step"] == "reply")
    assert reply["handover"] == "beyond_authority"


async def test_a_message_is_processed_once(db_session, tenant, sessions):
    w = await world(db_session, tenant)
    log = await inbound(db_session, w, "Does it work on Android phones?")
    llm = conversation_llm(classify=label("question"))
    await run(db_session, tenant, log, sessions, llm=llm)
    again = await run(db_session, tenant, log, sessions, llm=llm)
    assert again == {"skipped": "already processed", "label": "question"}


def test_branch_table_covers_every_label():
    from app.models.conversation import Label

    for value in Label:
        assert branch_for(value, review=False) in BRANCHES
        assert branch_for(value, review=True) in BRANCHES
