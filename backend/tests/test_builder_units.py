"""Builder pieces that need no database (6B-6K): agent post-checks, guardrail rules, the impact
estimator, opportunity scoring and the blueprint schema."""

import json

import pytest
from pydantic import ValidationError

from app.agents.builder.automation_design import AutomationDesignOutput
from app.agents.builder.automation_design import post_check as automation_check
from app.agents.builder.blueprint import AcceptedOpportunity, BlueprintInvalid
from app.agents.builder.blueprint import post_check as blueprint_check
from app.agents.builder.common import Assumption, BuilderContext, ContextClaim, label_numbers
from app.agents.builder.inefficiency import WorkflowInput
from app.agents.builder.proposal import SECTION_KEYS
from app.agents.builder.workflow_discovery import DiscoveryOutput, discover_workflows
from app.agents.builder.workflow_discovery import post_check as discovery_check
from app.agents.org_research.extract import OrgBrief
from app.schemas.builder import Blueprint
from app.services.guardrails import LintContext, apply_overrides, lint
from app.services.impact_estimator import AutomationInput, estimate, get_rate_card
from app.services.industry_packs import pack_for
from app.services.opportunity_scoring import LinkedFinding, ScoreInput, Weights, rank
from tests.helpers.builder import SCHOOL_REPLIES, builder_llm


def school_context() -> BuilderContext:
    return BuilderContext(
        org=OrgBrief(name="Sunrise Public School", city="Patna", country="IN"),
        pack=pack_for("education"),
        industry="education",
        claims=[
            ContextClaim("Teachers take attendance in class registers.", "operations", "sourced"),
            ContextClaim("Fees are paid at the office counter.", "operations", "inferred"),
        ],
    )


# --- Workflow discovery (6B) ---------------------------------------------------------------------


def test_discovery_never_confirms_and_cites_only_real_claims():
    output = DiscoveryOutput.model_validate(
        {
            **SCHOOL_REPLIES["workflows"],
            "workflows": [
                {**SCHOOL_REPLIES["workflows"]["workflows"][0], "evidence": [1, 7]},
                {**SCHOOL_REPLIES["workflows"]["workflows"][1], "pack_workflow": "no_such_id"},
                SCHOOL_REPLIES["workflows"]["workflows"][2],
            ],
        }
    )
    result = discovery_check(output, school_context())
    by_name = {w.name: w for w in result.workflows}
    assert {w.status for w in result.workflows} == {"hypothesized"}
    assert [c.text for c in by_name["Daily attendance"].evidence] == [
        "Teachers take attendance in class registers."
    ]
    assert by_name["Daily attendance"].basis == "sourced"
    assert by_name["Fee collection"].basis == "hypothesis"  # cites an inferred claim only
    assert by_name["Fee collection"].pack_workflow is None
    assert [s["key"] for s in by_name["Daily attendance"].steps] == ["s1", "s2", "s3"]


async def test_school_discovery_maps_attendance_fees_and_admissions():
    result = await discover_workflows(builder_llm(SCHOOL_REPLIES), school_context())
    names = {w.name.lower() for w in result.workflows}
    assert any("attendance" in n for n in names)
    assert any("fee" in n for n in names)
    assert any("admission" in n for n in names)


# --- Numbers always labelled --------------------------------------------------------------------


def test_unlabelled_numbers_become_assumptions():
    assumptions = [Assumption(name="Registers", low=15, base=20, high=25, unit="per day")]
    added = label_numbers(["About 20 registers and 45 minutes a day"], assumptions)
    assert added == ["45"]
    assert assumptions[-1].basis == "assumption" and assumptions[-1].base == 45


def test_assumption_values_are_ordered():
    a = Assumption(name="x", low=9, base=1, high=5)
    assert (a.low, a.base, a.high) == (1, 5, 9)


# --- Blueprint (6G) ------------------------------------------------------------------------------


def test_blueprint_missing_a_required_section_fails_validation():
    data = json.loads(json.dumps(SCHOOL_REPLIES["blueprint"]))
    data["modules"] = [{**m, "opportunities": [1 + n]} for n, m in enumerate(data["modules"])]
    Blueprint.model_validate(data)
    for section in ("modules", "key_screens", "risks", "out_of_scope", "delivery_phases"):
        broken = {**data, section: []}
        with pytest.raises(ValidationError):
            Blueprint.model_validate(broken)
    Blueprint.model_validate({**data, "integrations": []})  # integrations may be empty


def test_blueprint_drops_modules_for_opportunities_not_accepted():
    data = json.loads(json.dumps(SCHOOL_REPLIES["blueprint"]))
    data["modules"] = [
        {**data["modules"][0], "opportunities": [1]},
        {**data["modules"][1], "opportunities": [2]},
    ]
    blueprint, notes = blueprint_check(Blueprint.model_validate(data), accepted=1)
    assert [m.name for m in blueprint.modules] == ["Attendance"]
    assert all(s.module == "Attendance" for s in blueprint.key_screens)
    assert notes


def test_blueprint_that_loses_every_module_is_invalid():
    data = json.loads(json.dumps(SCHOOL_REPLIES["blueprint"]))
    data["modules"] = [{**m, "opportunities": [5]} for m in data["modules"]]
    with pytest.raises(BlueprintInvalid):
        blueprint_check(Blueprint.model_validate(data), accepted=1)


# --- Automation design (6H) ----------------------------------------------------------------------


def workflow(name="Daily attendance") -> WorkflowInput:
    steps = tuple(
        {"key": f"s{n}", "description": d, "actor": "Clerk", "tool": "", "manual": True}
        for n, d in enumerate(["Mark register", "Copy to sheet", "Call parents"], start=1)
    )
    return WorkflowInput("w1", "l1", "Administration", name, "hypothesized", "sourced", steps)


def accepted() -> AcceptedOpportunity:
    return AcceptedOpportunity(
        "o1", "Digital attendance", "p", "a", "v", ("Attendance",), "low", capabilities=()
    )


def test_every_proposed_step_maps_to_a_current_step_or_is_new_and_a_checkpoint_exists():
    output = AutomationDesignOutput.model_validate(
        {
            "automations": [
                {
                    "opportunity": 1,
                    "workflow": 1,
                    "name": "Attendance alerts",
                    "trigger": "Register submitted",
                    "approver": "Office clerk",
                    "proposed_steps": [
                        {
                            "description": "Teacher marks on phone",
                            "actor": "Teacher",
                            "maps_to": ["s1"],
                        },
                        {
                            "description": "System compiles",
                            "actor": "System",
                            "automated": True,
                            "maps_to": ["s2", "s9"],
                        },
                        {
                            "description": "System texts parents",
                            "actor": "System",
                            "automated": True,
                        },
                    ],
                },
                {
                    "opportunity": 4,
                    "workflow": 1,
                    "name": "Bad",
                    "trigger": "t",
                    "approver": "a",
                    "proposed_steps": [{"description": "x", "actor": "y"}],
                },
            ]
        }
    )
    result = automation_check(output, [accepted()], [workflow()])
    assert len(result.automations) == 1
    steps = result.automations[0].proposed_steps
    assert all(s["maps_to"] or s["new"] for s in steps)
    assert steps[1]["maps_to"] == ["s2"]  # unknown key removed
    assert steps[-1]["new"] is True  # no current step: marked new
    assert any(s["human_checkpoint"] for s in steps)
    assert [s["key"] for s in steps] == [f"p{n}" for n in range(1, len(steps) + 1)]


# --- Guardrails (6J) -----------------------------------------------------------------------------


def test_guaranteed_savings_fail():
    result = lint({"summary": "We offer guaranteed 90% savings."})
    rules = {v.rule for v in result.violations}
    assert {"guaranteed_outcome", "unlabelled_figure"} <= rules
    assert not result.passed
    v = next(v for v in result.violations if v.rule == "guaranteed_outcome")
    assert "We offer guaranteed 90% savings."[v.start : v.end].lower().startswith("guarantee")


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("The system will replace your accountant.", "employee_replacement"),
        ("You will no longer need the office clerk.", "employee_replacement"),
        ("Act now, this is a limited time offer.", "pressure_language"),
        ("It cuts the work by 40%.", "unlabelled_figure"),
        ("Fee collection is done at the counter.", "unverified_fact"),
    ],
)
def test_each_rule_fires(text, rule):
    result = lint({"summary": text}, LintContext(unconfirmed=["Fee collection"]))
    assert rule in {v.rule for v in result.violations}


def test_clean_text_passes():
    sections = {
        "summary": "We suggest a simple attendance system, built in two phases.",
        "benefits": "We estimate it frees between 20 and 40 hours a month, based on assumptions.",
        "current_workflow": "We understand fee collection is done at the counter "
        "(to be confirmed).",
    }
    result = lint(sections, LintContext(unconfirmed=["fee collection"]))
    assert result.violations == [] and result.passed


def test_missing_required_sections_are_reported():
    result = lint({"summary": "Fine."}, LintContext(required_sections=list(SECTION_KEYS)))
    missing = {v.section for v in result.violations if v.rule == "missing_section"}
    assert missing == set(SECTION_KEYS) - {"summary"}


def test_override_marks_the_matching_violation():
    class Override:
        rule, section, excerpt = "pressure_language", "summary", "Act now"
        reason = "Client's own words."

    result = apply_overrides(lint({"summary": "Act now please."}), [Override()])
    assert result.violations[0].overridden and result.passed


# --- Impact estimator (6I) -----------------------------------------------------------------------


def automation_input(ref="a1", share_keys=("s2", "s3")) -> AutomationInput:
    current = tuple({"key": f"s{n}"} for n in range(1, 4))
    proposed = tuple({"automated": True, "maps_to": [k]} for k in share_keys)
    return AutomationInput(
        ref,
        "Attendance alerts",
        "hypothesized",
        current,
        proposed,
        assumptions=(
            {
                "name": "Registers",
                "low": 15,
                "base": 20,
                "high": 25,
                "unit": "per day",
                "basis": "assumption",
            },
        ),
    )


def blueprint() -> Blueprint:
    data = json.loads(json.dumps(SCHOOL_REPLIES["blueprint"]))
    data["modules"] = [{**m, "opportunities": [1]} for m in data["modules"]]
    return Blueprint.model_validate(data)


def test_same_inputs_give_the_same_estimate():
    first = estimate([automation_input()], blueprint())
    second = estimate([automation_input()], blueprint())
    assert first.hours_saved == second.hours_saved
    assert first.build_effort == second.build_effort


def test_estimates_are_ranges_never_a_single_figure():
    values = {"frequency": 100, "minutes": 10, "people": 2}
    confirmed = {"a1": {k: {"low": v, "base": v, "high": v} for k, v in values.items()}}
    result = estimate([automation_input()], blueprint(), overrides=confirmed)
    hours = result.hours_saved
    assert hours["low"] < hours["base"] < hours["high"]
    effort = result.build_effort
    assert effort["low"] < effort["base"] < effort["high"]
    assert all(a["label"] in {"assumption", "sourced", "confirmed"} for a in result.assumptions)


def test_frequency_comes_from_the_inefficiency_assumption():
    result = estimate([automation_input()], blueprint())
    frequency = result.workload[0]["inputs"]["frequency"]
    assert frequency["base"] == 20 * 22  # 20 per day, 22 working days
    assert frequency["label"] == "assumption"
    assert result.workload[0]["automated_share"] == pytest.approx(2 / 3, abs=1e-3)


def test_price_band_only_with_a_day_rate():
    none = estimate([automation_input()], blueprint())
    assert none.price_band is None and "Day rate" in none.price_note
    priced = estimate(
        [automation_input()], blueprint(), pricing_texts=["Day rate: INR 6,000 to 9,000"]
    )
    band = priced.price_band
    assert band["currency"] == "INR" and band["visibility"] == "owner_only"
    assert band["low"] < band["high"]


def test_rate_card_loads():
    card = get_rate_card()
    assert card.module_days.simple.low <= card.module_days.simple.high


# --- Opportunity scoring (6F) --------------------------------------------------------------------


def score_items():
    return [
        ScoreInput(
            "a",
            "Quick win",
            "low",
            (LinkedFinding("manual_repetition", "hypothesis", "hypothesized"),),
            (0.3,),
        ),
        ScoreInput(
            "b",
            "Big impact",
            "high",
            (
                LinkedFinding("bottleneck", "sourced", "confirmed"),
                LinkedFinding("duplicate_data_entry", "sourced", "confirmed"),
            ),
            (0.6,),
        ),
    ]


def test_scores_are_reproducible():
    first = rank(score_items(), Weights())
    second = rank(list(reversed(score_items())), Weights())
    assert [(s.ref, s.score) for s in first] == [(s.ref, s.score) for s in second]


def test_changing_weights_changes_order_predictably():
    impact_first = rank(score_items(), Weights(impact=1, effort=0, confidence=0, fit=0))
    ease_first = rank(score_items(), Weights(impact=0, effort=1, confidence=0, fit=0))
    assert [s.ref for s in impact_first] == ["b", "a"]
    assert [s.ref for s in ease_first] == ["a", "b"]
    assert "weight 1" in ease_first[0].rationale


def test_highlight_sentence_ends_once_in_both_languages():
    from app.agents.builder.proposal import first_sentence

    assert first_sentence("About 1.5 hours, based on x. More.") == "About 1.5 hours, based on x."
    assert first_sentence("लगभग 32 घंटे estimated। वास्तविक परिणाम।") == "लगभग 32 घंटे estimated।"


def test_suggestions_and_the_proposed_workflow_are_not_unverified_facts():
    context = LintContext(
        unconfirmed=["Vaccination reminders"], future_sections=["proposed_workflow"]
    )
    sections = {
        "summary": "We suggest online booking and vaccination reminders for the clinic.",
        "proposed_workflow": "Vaccination reminders\nSystem lists due vaccinations.",
        "current_workflow": "Vaccination reminders are made by phone.",
    }
    flagged = [v.section for v in lint(sections, context).violations]
    assert flagged == ["current_workflow"]
