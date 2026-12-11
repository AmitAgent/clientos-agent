"""Outreach message agent (8E): composition, facts versus hypotheses, one question, opt-out and
sender lines, length limits per channel, and a Hindi message."""

import json

import pytest

from app.agents.builder.common import ContextClaim
from app.agents.org_research.extract import OrgBrief
from app.agents.outreach.first_touch import (
    TEXT,
    FirstTouchOutput,
    OutreachContext,
    Sender,
    compose,
    render,
    write_first_touch,
)
from app.integrations.llm.fake import FakeLLMClient
from app.services.outreach import lint_draft

SENDER = Sender(name="Asha Verma", company="Acme Software", contact="+91 98765 43210")
CLAIMS = [
    ContextClaim(
        "The school has about 1,200 students from nursery to class 12.", "size", "sourced"
    ),
    ContextClaim("The school may run two shifts.", "operations", "inferred"),
    ContextClaim("Admissions open every April.", "admissions", "confirmed"),
]


def ctx(**overrides):
    values = {
        "org": OrgBrief(name="Sunrise Public School", city="Patna", country="IN"),
        "sender": SENDER,
        "channel": "email",
        "recipient_name": "Mr Rao",
        "recipient_role": "Principal",
        "industry": "education",
        "claims": CLAIMS,
        "hypotheses": ["Fee collection", "Daily attendance"],
        "offer": ["Fee collection with receipts and reminders the accountant approves"],
    }
    values.update(overrides)
    return OutreachContext(**values)


def output(**overrides):
    values = {
        "subject": "Fee receipts at Sunrise",
        "opening": "I read that Sunrise has about 1,200 students across nursery to class 12. "
        "Is that still right?",
        "value": "We build simple fee collection tools that send receipts and reminders.",
        "question": "How does your office handle fee receipts today? And attendance?",
        "facts_used": [1, 2, 9],
    }
    values.update(overrides)
    return FirstTouchOutput(**values)


def test_only_sourced_or_confirmed_claims_are_offered_as_facts():
    prompt = render(ctx()).messages()[-1].content
    assert "1. The school has about 1,200 students" in prompt
    assert "2. Admissions open every April." in prompt
    assert "may run two shifts" not in prompt
    assert "- Fee collection" in prompt  # as a topic to ask about


def test_compose_adds_greeting_sender_and_opt_out_and_asks_one_question():
    draft = compose(output(), ctx(), max_chars=1500)
    assert draft.body.startswith("Dear Mr Rao,")
    assert "Asha Verma\nAcme Software\n+91 98765 43210" in draft.body
    assert draft.body.rstrip().endswith(TEXT["en"]["opt_out_email"])
    assert draft.body.count("?") == 1
    assert draft.question == "How does your office handle fee receipts today?"
    assert "Is that still right" not in draft.body
    assert [f.text for f in draft.facts] == [CLAIMS[0].text, CLAIMS[2].text]  # 9 dropped
    assert draft.subject == "Fee receipts at Sunrise"


def test_whatsapp_has_no_subject_and_a_short_opt_out():
    draft = compose(output(), ctx(channel="whatsapp", recipient_name=None), max_chars=700)
    assert draft.subject is None
    assert draft.body.startswith("Hello Sunrise Public School team,")
    assert draft.body.rstrip().endswith(TEXT["en"]["opt_out_short"])


def test_stating_a_hypothesis_as_fact_is_flagged_but_asking_is_not():
    stated = compose(
        output(opening="Your office handles Fee collection on paper registers."),
        ctx(),
        max_chars=1500,
    )
    result = lint_draft(
        stated.subject,
        stated.body,
        unconfirmed=stated.unconfirmed,
        company="Acme Software",
        language="en",
    )
    assert [v.rule for v in result.violations] == ["unverified_fact"]

    asked = compose(
        output(question="How does Fee collection work at your school?"), ctx(), max_chars=1500
    )
    clean = lint_draft(
        asked.subject,
        asked.body,
        unconfirmed=asked.unconfirmed,
        company="Acme Software",
        language="en",
    )
    assert clean.violations == []


def test_missing_opt_out_and_sender_are_flagged_after_an_edit():
    result = lint_draft(
        "Hi", "Dear Mr Rao,\n\nCan we talk?", unconfirmed=[], company="Acme Software", language="en"
    )
    assert {v.rule for v in result.violations} == {"missing_opt_out", "missing_sender"}


def test_long_messages_are_trimmed_then_refused():
    long_value = " ".join(f"We also build tool number {n} for schools." for n in range(13))
    draft = compose(output(value=long_value), ctx(channel="whatsapp"), max_chars=700)
    assert draft.trimmed and len(draft.body) <= 700
    with pytest.raises(ValueError, match="limit is 200"):
        compose(output(), ctx(channel="whatsapp"), max_chars=200)


async def test_hindi_message_uses_hindi_fixed_text():
    reply = {
        "subject": "",
        "opening": "सनराइज़ पब्लिक स्कूल में लगभग 1,200 छात्र पढ़ते हैं।",
        "value": "हम स्कूलों के लिए फीस रसीद और रिमाइंडर के सरल टूल बनाते हैं।",
        "question": "आपका कार्यालय आज फीस की रसीदें कैसे देता है?",
        "facts_used": [1],
    }
    llm = FakeLLMClient([json.dumps(reply, ensure_ascii=False)])
    draft = await write_first_touch(llm, ctx(channel="whatsapp", language="hi"), max_chars=700)
    assert draft.body.startswith("नमस्ते Mr Rao जी,")
    assert TEXT["hi"]["opt_out_short"] in draft.body
    assert draft.body.count("?") == 1 and draft.question.endswith("?")
    assert "Acme Software" in draft.body
    assert "Write in Hindi" in "\n".join(m.content for m in llm.calls[0].messages)
