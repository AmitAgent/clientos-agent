"""Product acquisition mode: prompt choice, the fixed status line and its lint rule."""

import pytest

from app.agents.org_research.extract import OrgBrief
from app.agents.outreach.first_touch import (
    PRODUCT_PROMPT,
    PROMPT,
    FirstTouchOutput,
    OutreachContext,
    Sender,
    compose,
    render,
)
from app.core.errors import AppError
from app.services.outreach import lint_draft
from app.services.products import INSTITUTE_OS, get_product


def context(channel="email", language="en"):
    return OutreachContext(
        org=OrgBrief(name="Sunrise Public School", city="Darbhanga", country="IN"),
        sender=Sender(name="Asha", company="Acme Software"),
        channel=channel,
        language=language,
        offer=list(INSTITUTE_OS.offer),
        hypotheses=list(INSTITUTE_OS.ask_about),
        product=INSTITUTE_OS.name,
        status_line=INSTITUTE_OS.status_line[language],
    )


OUTPUT = FirstTouchOutput(
    subject="Institute OS demonstration",
    opening="We are writing to schools in Darbhanga.",
    value="Institute OS keeps admission records and fee receipts in one place.",
    question="Would a short demonstration be useful?",
)


def lint(draft, body=None):
    return lint_draft(
        draft.subject,
        body or draft.body,
        unconfirmed=draft.unconfirmed,
        company="Acme Software",
        language=draft.language,
        organization="Sunrise Public School",
        required_line=INSTITUTE_OS.status_line[draft.language],
    )


def test_product_campaigns_use_their_own_prompt():
    assert context().prompt() == PRODUCT_PROMPT != PROMPT
    assert "Institute OS" in render(context()).system


@pytest.mark.parametrize("language", ["en", "hi"])
@pytest.mark.parametrize("channel", ["email", "whatsapp"])
def test_status_line_is_always_added_and_passes_the_linter(channel, language):
    draft = compose(OUTPUT, context(channel, language), max_chars=700)
    assert INSTITUTE_OS.status_line[language] in draft.body
    assert len(draft.body) <= 700
    assert lint(draft).passed


def test_removing_the_status_line_blocks_approval():
    draft = compose(OUTPUT, context(), max_chars=1500)
    body = draft.body.replace(INSTITUTE_OS.status_line["en"], "")
    assert [v.rule for v in lint(draft, body).violations] == ["missing_product_status"]


def test_unknown_product_is_refused():
    with pytest.raises(AppError):
        get_product("nope")
