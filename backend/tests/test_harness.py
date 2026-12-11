"""Agent test harness (3F): fixtures, scripted and replayed LLMs, and the eval runner."""

import json

import pytest

from app.integrations.llm import LLMInvalidJSON, LLMUnavailable, Message
from app.integrations.llm.fake import FakeLLMClient
from app.integrations.llm.structured import LLMOutputInvalid, run_structured
from app.schemas.claims import Claim, ClaimList
from evals import run as eval_run
from evals.suites import example_claims
from tests.helpers.fake_llm import CassetteMiss, ReplayLLMClient, scripted
from tests.helpers.orgs import all_orgs, load_org, org_slugs

HELLO = [Message.user("hello")]


# --- Sample organizations -----------------------------------------------------------------------


def test_three_sample_organizations_of_the_required_kinds():
    assert {o.organization["type"] for o in all_orgs()} >= {
        "private_school",
        "youtube_channel",
        "clinic",
    }


@pytest.mark.parametrize("slug", org_slugs())
def test_fixture_is_complete_and_consistent(slug):
    org = load_org(slug)
    assert org.name and org.website.endswith(".example") and "index" in org.pages
    assert org.expected, "a fixture needs expected facts"
    for fact in org.expected:
        assert fact.page in org.pages, f"{fact.page} is not a saved page"
        assert fact.contains in org.pages[fact.page], f"'{fact.contains}' is not on {fact.page}"
    every_page = " ".join(org.pages.values()).lower()
    for item in org.absent:
        assert item not in every_page, f"'{item}' is listed as absent but appears in the pages"


# --- Scripted and replayed LLMs -----------------------------------------------------------------


async def test_scripted_plays_replies_in_order():
    llm = scripted("one", LLMUnavailable("down"), lambda messages: messages[-1].content.upper())
    assert (await llm.generate(HELLO)).text == "one"
    with pytest.raises(LLMUnavailable):
        await llm.generate(HELLO)
    assert (await llm.generate(HELLO)).text == "HELLO"


async def test_record_then_replay_is_identical_and_offline(tmp_path):
    path = tmp_path / "cassette.json"
    inner = FakeLLMClient(["first", "second", LLMInvalidJSON("bad json", raw="{oops")])
    recorder = ReplayLLMClient.record(path, inner)
    recorded = [await recorder.generate(HELLO), await recorder.generate(HELLO)]
    with pytest.raises(LLMInvalidJSON):
        await recorder.generate([Message.user("json please")], json_mode=True)
    recorder.save()
    assert "api_key" not in path.read_text()

    for _ in range(2):  # every replay gives the same answers, with no provider at all
        replay = ReplayLLMClient.replay(path)
        assert [await replay.generate(HELLO), await replay.generate(HELLO)] == recorded
        with pytest.raises(LLMInvalidJSON) as info:
            await replay.generate([Message.user("json please")], json_mode=True)
        assert info.value.raw == "{oops"
        with pytest.raises(CassetteMiss, match="more times than recorded"):
            await replay.generate(HELLO)


@pytest.mark.parametrize(
    "change",
    [
        {"messages": [Message.user("hello!")]},
        {"tier": "smart"},
        {"max_tokens": 10},
        {"temperature": 0.9},
        {"json_mode": True},
    ],
)
async def test_any_change_to_the_request_misses(tmp_path, change):
    path = tmp_path / "c.json"
    recorder = ReplayLLMClient.record(path, FakeLLMClient(["hi"]))
    await recorder.generate(HELLO)
    recorder.save()
    request = {"messages": HELLO, **change}
    messages = request.pop("messages")
    with pytest.raises(CassetteMiss, match="re-record"):
        await ReplayLLMClient.replay(path).generate(messages, **request)


def test_missing_cassette_says_how_to_record(tmp_path):
    with pytest.raises(CassetteMiss, match="pytest --record"):
        ReplayLLMClient.replay(tmp_path / "nope.json")
    with pytest.raises(ValueError, match="real client"):
        ReplayLLMClient(tmp_path / "x.json", "record")


async def test_committed_cassette_replays_through_structured_output(llm_cassette):
    """The convention agent tests follow: a cassette in tests/fixtures/llm, replayed by default."""
    llm = llm_cassette("harness_example")
    messages = [Message.user("List the clinic's opening hours as claims.")]
    result = await run_structured(llm, ClaimList, messages)
    assert result.attempts == 2  # the recorded invalid-JSON reply was repaired
    assert result.value.claims[0].status == "sourced"


# --- Eval runner and scoring --------------------------------------------------------------------


@pytest.fixture
def reports(tmp_path, monkeypatch):
    monkeypatch.setattr(eval_run, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(eval_run, "CASSETTES", tmp_path / "cassettes")
    return tmp_path


async def test_eval_runs_with_the_fake_provider_and_writes_a_report(reports, capsys):
    assert await eval_run.main(["--provider", "fake", "--min-score", "1"]) == 0
    (markdown,) = (reports / "reports").glob("*-fake.md")
    (report,) = (reports / "reports").glob("*-fake.json")
    results = json.loads(report.read_text())["results"]
    # One case per sample organization, plus cases that compare them (builder differentiation).
    assert set(org_slugs()) <= {r["case"] for r in results}
    assert all(r["score"] == 1 and r["error"] is None for r in results)
    assert "| example_claims | lotus_family_clinic | 100% |" in markdown.read_text()
    assert "Report:" in capsys.readouterr().out


async def test_eval_record_then_replay(reports, monkeypatch):
    case = example_claims.SUITE.cases[0]
    real = FakeLLMClient(list(case.fake_replies(load_org(case.org))))
    monkeypatch.setattr(eval_run, "get_llm_client", lambda settings, provider=None: real)

    # Only the first case has a reply scripted, so the others fail; the first is recorded.
    assert await eval_run.main(["--provider", "groq", "--suite", "example_claims", "--record"]) == 1
    assert (reports / "cassettes" / "example_claims" / f"{case.name}.json").is_file()

    # ...and now replays offline with the same result.
    result = await eval_run.run_case("replay", example_claims.SUITE, case, record=False)
    assert result.error is None and result.score == 1


async def test_eval_without_cassettes_reports_an_error(reports):
    assert await eval_run.main(["--provider", "replay"]) == 1


def test_unknown_suite_is_rejected():
    with pytest.raises(SystemExit, match="Unknown suite"):
        eval_run.load_suites(["nope"])


def test_scoring_catches_missing_facts_invented_quotes_and_absent_items():
    org = load_org("lotus_family_clinic")
    output = ClaimList(
        claims=[
            Claim(
                claim_text="Has 40 hospital beds.",
                category="size",
                status="sourced",
                source_url=org.website,
                source_excerpt="We have 40 hospital beds.",
            )
        ]
    )
    failed = {c.name for c in example_claims.score(output, org) if not c.passed}
    assert "does not claim hospital beds" in failed
    assert "real source: Has 40 hospital beds." in failed
    assert any(name.startswith("finds services") for name in failed)


async def test_invalid_model_output_is_reported_not_crashed(reports):
    case = example_claims.SUITE.cases[0]
    original = case.fake_replies
    case.fake_replies = lambda org: ["not json"] * 3
    try:
        result = await eval_run.run_case("fake", example_claims.SUITE, case, record=False)
    finally:
        case.fake_replies = original
    assert result.error and result.error.startswith(LLMOutputInvalid.__name__)
