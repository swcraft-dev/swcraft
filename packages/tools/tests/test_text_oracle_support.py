"""``text_oracle_support.earned_unproved``: each of its three failure sentences fires on the case it names."""

from __future__ import annotations

from swcraft_tools.writer.elements import EditedText
from text_oracle_support import canonical, earned_unproved

#: The staged element, and a whole write's outcome that warns: no text, a file not in the writer's form.
NEW = {"name": "Ctl", "uuid": "00000000-0000-4000-8000-000000000001"}
WARNED = EditedText(text=None, reason="a reason")


def test_a_warned_whole_write_holding_the_staged_element_is_proved() -> None:
    assert earned_unproved(WARNED, canonical(NEW), NEW) == []


def test_an_outcome_with_text_carries_no_row() -> None:
    edited = EditedText(text="name: Ctl\n", reason=None)
    assert earned_unproved(edited, canonical(NEW), NEW) == ["the whole write would carry no rewritten-file row"]


def test_an_outcome_in_the_writers_form_carries_no_row() -> None:
    in_form = EditedText(text=None, reason="a reason", in_writer_form=True)
    assert earned_unproved(in_form, canonical(NEW), NEW) == ["the whole write would carry no rewritten-file row"]


def test_a_refused_whole_write_is_named() -> None:
    assert earned_unproved(WARNED, None, NEW) == ["the whole write was refused"]


def test_a_whole_write_of_another_value_is_named() -> None:
    other = canonical({**NEW, "uuid": "00000000-0000-4000-8000-000000000002"})
    assert earned_unproved(WARNED, other, NEW) == ["the whole write holds another value than the staged element"]
