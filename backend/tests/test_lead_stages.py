"""Lead stage matrix (7A): every move the pipeline allows, and the reasons it needs."""

import pytest

from app.core.errors import AppError
from app.services.lead_stages import (
    CLOSED,
    LABELS,
    TRANSITIONS,
    LeadStage,
    check_transition,
    matrix,
)

S = LeadStage


def test_eleven_stages_each_labelled():
    assert len(LeadStage) == 11
    assert set(LABELS) == set(LeadStage)
    assert [row["stage"] for row in matrix()] == [s.value for s in LeadStage]


@pytest.mark.parametrize("stage", [s for s in LeadStage if s not in CLOSED])
def test_every_open_stage_can_be_rejected_or_blocked(stage):
    assert {S.REJECTED, S.DO_NOT_CONTACT} <= TRANSITIONS[stage]


def test_converted_is_final_and_do_not_contact_only_reopens():
    assert TRANSITIONS[S.CONVERTED] == frozenset()
    assert TRANSITIONS[S.DO_NOT_CONTACT] == frozenset({S.DISCOVERED})
    assert TRANSITIONS[S.REJECTED] == frozenset({S.DISCOVERED, S.RESEARCHED})


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("discovered", "researched"),
        ("researched", "solution_prepared"),
        ("solution_prepared", "contacted"),
        ("contacted", "replied"),
        ("replied", "interested"),
        ("interested", "demo_scheduled"),
        ("demo_scheduled", "converted"),
        ("contacted", "human_intervention"),
        ("human_intervention", "interested"),
    ],
)
def test_forward_moves_are_allowed(current, target):
    assert check_transition(current, target, None) is None


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("discovered", "converted"),
        ("discovered", "demo_scheduled"),
        ("contacted", "discovered"),
        ("converted", "contacted"),
        ("do_not_contact", "contacted"),
        ("rejected", "converted"),
    ],
)
def test_illegal_moves_name_the_allowed_stages(current, target):
    with pytest.raises(AppError) as error:
        check_transition(current, target, "some reason")
    assert error.value.code == "illegal_transition"
    assert error.value.status_code == 422
    assert "Allowed:" in error.value.message


@pytest.mark.parametrize("target", ["rejected", "do_not_contact"])
def test_rejected_and_do_not_contact_need_a_reason(target):
    for reason in (None, "", "   ", "no"):
        with pytest.raises(AppError) as error:
            check_transition("contacted", target, reason)
        assert error.value.code == "reason_required"
    assert check_transition("contacted", target, "  Asked us to stop  ") == "Asked us to stop"


def test_leaving_do_not_contact_needs_a_reason():
    with pytest.raises(AppError) as error:
        check_transition("do_not_contact", "discovered", None)
    assert error.value.code == "reason_required"
    assert check_transition("do_not_contact", "discovered", "They wrote back asking for a demo")


def test_unknown_and_same_stage():
    with pytest.raises(AppError) as error:
        check_transition("discovered", "won", None)
    assert error.value.code == "unknown_stage"
    with pytest.raises(AppError) as error:
        check_transition("contacted", "contacted", None)
    assert error.value.code == "same_stage"
