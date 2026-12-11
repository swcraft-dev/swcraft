"""A finding at the two revisions is one finding when its rule and its subject agree, whatever its message says."""

from __future__ import annotations

from swcraft_tools.change_report import introduced_findings
from swcraft_tools.diagnostics import Subject, member_step
from swcraft_tools.validator import ConsistencyIssue

CTL = Subject(layer="swc", element="Ctl")
PLANT = Subject(layer="swc", element="Plant")


def _issue(
    message: str, *subjects: Subject, rule: str = "identity.missing-uuid", target: str | None = None
) -> ConsistencyIssue:
    return ConsistencyIssue(rule=rule, message=message, subjects=subjects, target=target)


def test_a_reworded_finding_on_one_subject_is_not_introduced() -> None:
    """A figure in the message moving, three places to two, leaves the finding the model already had."""
    assert introduced_findings([_issue("3 places hold no UUID", CTL)], [_issue("2 places hold no UUID", CTL)]) == ()


def test_the_same_rule_on_another_subject_is_introduced() -> None:
    plant = _issue("3 places hold no UUID", PLANT)
    assert introduced_findings([_issue("3 places hold no UUID", CTL)], [plant]) == (plant,)


def test_a_place_inside_an_element_is_its_own_subject() -> None:
    port = _issue("one place", CTL.at(member_step("pOut")))
    assert introduced_findings([_issue("one place", CTL)], [port]) == (port,)


def test_the_target_is_part_of_the_finding() -> None:
    later = _issue("names IMissing", CTL, rule="port.undeclared-interface", target="IMissing")
    earlier = _issue("names IOther", CTL, rule="port.undeclared-interface", target="IOther")
    assert introduced_findings([earlier], [later]) == (later,)


def test_the_message_decides_between_two_findings_of_one_rule_on_one_subject() -> None:
    """Of two findings of one rule on one subject, the one whose message the other revision holds is kept."""
    first = _issue("first", CTL, rule="safety.task-mixed-asil")
    second = _issue("second", CTL, rule="safety.task-mixed-asil")
    assert introduced_findings([first, second], [second]) == ()
    assert introduced_findings([second], [first, second]) == (first,)


def test_a_finding_with_no_subject_and_no_target_is_told_apart_by_its_message() -> None:
    """With nothing else to name it, the message is the finding's identity."""
    later = _issue("the model declares no processor", rule="hardware.no-processor")
    earlier = _issue("the model declares two processors", rule="hardware.no-processor")
    assert introduced_findings([earlier], [later]) == (later,)


def test_the_count_is_still_a_multiset() -> None:
    once = _issue("2 places", CTL)
    assert introduced_findings([once], [once, _issue("3 places", CTL)]) == (_issue("3 places", CTL),)
