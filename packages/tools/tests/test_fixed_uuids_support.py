"""``fixed_uuids``: its readings of ``uuid`` lines, both spellings of the key, and the reset of its fixture."""

from __future__ import annotations

from fixed_uuids import UUID_KEY_LINE, fixed_uuid, stated_uuids, without_uuid_lines
from swcraft_tools import element_identity

#: A member list whose first item states its ``uuid`` first and whose second states it last, below a stated element.
TEXT = (
    "name: Ctl\n"
    "ports:\n"
    "- uuid: 00000000-0000-4000-8000-000000000001\n"
    "  name: pIn\n"
    "- name: pOut\n"
    "  uuid: 00000000-0000-4000-8000-000000000002\n"
    "uuid: 00000000-0000-4000-8000-000000000003\n"
)


def test_both_spellings_of_the_key_are_stated_values() -> None:
    assert stated_uuids(TEXT) == [f"00000000-0000-4000-8000-00000000000{n}" for n in (1, 2, 3)]


def test_a_key_stating_no_value_is_still_a_key_line() -> None:
    assert UUID_KEY_LINE.search("name: Ctl\nuuid:\n") is not None
    assert stated_uuids("name: Ctl\nuuid:\n") == [""]


def test_the_lines_are_left_out_and_a_first_key_gives_its_marker_to_the_next() -> None:
    assert without_uuid_lines(TEXT) == "name: Ctl\nports:\n- name: pIn\n- name: pOut\n"


def test_clearing_the_fixtures_list_starts_the_sequence_again(fixed_uuids: list[str]) -> None:
    first = [element_identity.mint_uuid(), element_identity.mint_uuid()]
    fixed_uuids.clear()
    assert [element_identity.mint_uuid(), element_identity.mint_uuid()] == first == [fixed_uuid(1), fixed_uuid(2)]
