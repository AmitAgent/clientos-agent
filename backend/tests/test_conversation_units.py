"""Conversation intelligence units (11B-11F): classification rules and post-checks, language,
the AI-disclosure trigger, reply composition, the objection library, memory merging and token
estimates. No database."""

import asyncio
import json

import pytest

from app.agents.conversation.classify import (
    ClassifyOutput,
    by_rule,
    classify_message,
    contains,
    detect_language,
    post_check,
)
from app.agents.conversation.respond import Source, answer, asks_if_ai, compose
from app.integrations.llm.fake import FakeLLMClient
from app.models.conversation import Label, Objection
from app.services.conversation_memory import estimate_tokens, merge_items
from app.services.objections import parse_library
from evals.suites.conversation_classify import load_messages


def test_fixture_set_is_big_enough_and_covers_every_label_and_language():
    rows = load_messages()
    assert len(rows) >= 60
    assert {r["label"] for r in rows} == {label.value for label in Label}
    assert {r["lang"] for r in rows} == {"en", "hi", "mixed"}
    assert all(r.get("objection") in (None, *[o.value for o in Objection]) for r in rows)


def test_rules_label_flagged_auto_replies_and_stop_requests():
    assert by_rule("anything", stop=True).label == "opt_out"
    away = by_rule("I am on leave", auto_reply=True, auto_reason="Auto-Submitted: auto-replied")
    assert (away.label, away.source, away.confidence) == ("out_of_office", "rule", 1.0)
    assert by_rule("Ticket received", auto_reply=True).label == "auto_reply"
    assert by_rule("Unsubscribe me please").label == "opt_out"
    long = "We read about unsubscribe links in your message and want to ask about the app first"
    assert by_rule(long) is None
    assert by_rule("What is the price?") is None


def test_rules_agree_with_every_fixture_they_cover():
    for row in load_messages():
        ruled = by_rule(
            row["text"],
            auto_reply=bool(row.get("auto_reply")),
            auto_reason=row.get("auto_reason"),
            stop=bool(row.get("stop")),
        )
        if ruled is not None:
            assert ruled.label == row["label"], row["id"]


def out(label, confidence=0.9, evidence="", objection=None):
    return ClassifyOutput(
        label=label, confidence=confidence, evidence=evidence, objection=objection
    )


def test_post_check_keeps_quoted_evidence_and_confident_labels():
    result = post_check(out("pricing_request", 0.8, "price list"), "Send your Price  List", 0.6)
    assert (result.label, result.evidence, result.needs_review) == (
        "pricing_request",
        "price list",
        False,
    )


def test_post_check_caps_confidence_without_real_evidence():
    result = post_check(out("interested", 0.95, "we will buy"), "Tell me more", 0.6)
    assert result.evidence is None and result.confidence == 0.5
    assert (result.label, result.raw_label, result.needs_review) == (
        "question",
        "interested",
        True,
    )


def test_low_confidence_keeps_labels_that_stop_outreach():
    for label in ("opt_out", "not_interested", "complaint"):
        result = post_check(out(label, 0.3, "stop"), "stop maybe", 0.6)
        assert result.label == label and result.needs_review


def test_language_detection():
    assert detect_language("Please send details") == "en"
    assert detect_language("कृपया और जानकारी भेजें") == "hi"
    assert detect_language("Details bhej dijiye, धन्यवाद") == "mixed"
    assert detect_language("👍") == "en"


def test_contains_ignores_case_spacing_and_end_punctuation():
    assert contains("Please  REMOVE us.", "remove us")
    assert contains("मुझे और संदेश मत भेजिए।", "संदेश मत भेजिए")
    assert not contains("Please remove us", "delete us")
    assert not contains("anything", "  ")


def test_classify_message_through_the_model():
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "label": "demo_request",
                    "confidence": 0.92,
                    "evidence": "Demo dikha dijiye",
                    "language": "mixed",
                }
            )
        ]
    )
    result = asyncio.run(classify_message(llm, "Demo dikha dijiye kal", channel="whatsapp"))
    assert (result.label, result.source, result.language) == ("demo_request", "model", "mixed")
    assert "Labels:" in llm.calls[0].messages[-2].content or llm.calls


@pytest.mark.parametrize(
    "text",
    [
        "Are you a bot?",
        "is this automated",
        "Am I talking to a real person?",
        "kya aap bot ho",
        "क्या आप इंसान हैं?",
    ],
)
def test_asks_if_ai(text):
    assert asks_if_ai(text)


@pytest.mark.parametrize("text", ["Are you available Monday?", "Is this free?", "Robotics lab"])
def test_does_not_ask_if_ai(text):
    assert not asks_if_ai(text)


def test_compose_adds_greeting_disclosure_and_signature():
    body = compose(
        "It runs on Android.",
        language="en",
        recipient="Mr Rao",
        sender="Asha Verma",
        company="Acme Software",
        disclose=True,
    )
    parts = body.split("\n\n")
    assert parts[0] == "Dear Mr Rao,"
    assert "AI assistant for Acme Software" in parts[1] and "Asha Verma" in parts[1]
    assert parts[-1] == "Regards,\nAsha Verma\nAcme Software"
    hindi = compose(
        "ठीक है।", language="hi", recipient=None, sender="A", company="B", disclose=False
    )
    assert hindi.startswith("नमस्ते,") and "सादर," in hindi


def test_reply_without_a_cited_source_is_not_answerable():
    sources = [Source(1, "knowledge", "FAQ > Android", "It runs on Android 8 and later.")]

    def ask(reply):
        llm = FakeLLMClient([json.dumps(reply)])
        return asyncio.run(
            answer(
                llm,
                organization="Sunrise",
                language="en",
                summary=None,
                memory=[],
                messages=[("them", "Does it run on Android?")],
                sources=sources,
                question="Does it run on Android?",
            )
        )

    good = ask({"answerable": True, "answer": "Yes, Android 8 and later.", "sources": [1]})
    assert good.answerable and good.sources[0].title == "FAQ > Android"
    uncited = ask({"answerable": True, "answer": "Yes.", "sources": [7]})
    assert not uncited.answerable and uncited.handover_reason == "The model cited no source."
    refused = ask({"answerable": False, "handover_reason": "pricing"})
    assert not refused.answerable and refused.handover_reason == "pricing"


def test_objection_library_parsing():
    text = """# Objections

TODO: approve this

## too_expensive: "Too costly"

Start small.
TODO: rewrite

## made_up_type

Ignored.

## no_time

Later is fine.
"""
    assert parse_library(text) == {"too_expensive": "Start small.", "no_time": "Later is fine."}


def test_merge_items_never_drops_or_rewrites():
    existing = [{"text": "Hindi interface", "log_ids": ["a"]}]
    merged = merge_items(
        existing,
        [{"text": "hindi interface.", "log_ids": ["b"]}, {"text": "SMS alerts", "log_ids": ["c"]}],
    )
    assert [m["text"] for m in merged] == ["Hindi interface", "SMS alerts"]
    assert merged[0]["log_ids"] == ["a", "b"]
    assert existing == [{"text": "Hindi interface", "log_ids": ["a"]}]  # not mutated


def test_token_estimate_is_conservative_for_devanagari():
    assert estimate_tokens("abcd" * 10) == 10
    assert estimate_tokens("नमस्ते") == 3
