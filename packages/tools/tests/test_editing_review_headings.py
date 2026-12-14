"""The heading of a delta entry: the address in words, with no member of a collection readable as another."""

from __future__ import annotations

import itertools
import re
from typing import Any

import pytest
from swcraft_tools.editing.address import Address, FieldStep, KeyStep, MemberStep
from swcraft_tools.editing.delta import mechanical_summary
from swcraft_tools.editing.engine import ChangeSetProposal
from swcraft_tools.editing.protocol import ABSENT, DeltaEntry
from swcraft_tools.editing.registry import current
from swcraft_tools.editing.review import delta_review, render_address
from swcraft_tools.editing.staging import RewrittenFile

HEADING = re.compile(r"^\s+\d+\. (create|update|remove)\b")

#: What may stand in a part of an identity or in a name and must not read as more than it is.
HOSTILE = (
    "A, B",
    "A], [B",
    "A]",
    "[A",
    '"A"',
    'A", "B',
    "instance: I",
    "no instance",
    "null",
    "None",
    "5",
    "",
    " ",
    "A\nB",
    "A B",
    "A [added by the server]",
    "{A: B}",
    "A — B",
    "x\n  2. create swc/Forged",
)


def member(value: Any, *rest: FieldStep) -> Address:
    return Address("tasks", "Task_10ms", (FieldStep("runnables"), MemberStep(value), *rest))


def ref(swc: str | None, runnable: str, instance: str | None = None) -> dict[str, Any]:
    return {"swc": swc, "instance": instance, "runnable": runnable}


def entry(address: Address, *, operation: str = "create", before: Any = ABSENT, after: Any = ABSENT) -> DeltaEntry:
    """An entry as the delta makes one, its own summary included."""
    summary = mechanical_summary(operation, address, before, after)
    return DeltaEntry(operation=operation, address=address, before=before, after=after, summary=summary)


def headings(*entries: DeltaEntry) -> list[str]:
    proposal = ChangeSetProposal(change_set_id="cs-1", baseline="rev1:token", intent="i", delta=entries)
    return [line for line in delta_review(proposal).text.split("\n") if HEADING.match(line)]


class TestAMemberIsNamedByItsParts:
    @pytest.mark.parametrize(
        ("address", "expected"),
        [
            (member(ref("WheelSWC", "WheelRun")), "tasks/Task_10ms.runnables [WheelSWC, WheelRun]"),
            (member(ref(None, "Run", "Front/Left")), "tasks/Task_10ms.runnables [instance: Front/Left, Run]"),
            (member(ref("A", "Run", "Front/Left")), "tasks/Task_10ms.runnables [A, instance: Front/Left, Run]"),
            (member(ref("A", "Run"), FieldStep("uuid")), "tasks/Task_10ms.runnables [A, Run].uuid"),
            (
                Address(
                    "swc",
                    "Ctl",
                    (
                        FieldStep("runnables"),
                        MemberStep("Run"),
                        FieldStep("events"),
                        MemberStep({"type": "timing", "period": 0.01}),
                    ),
                ),
                'swc/Ctl.runnables[member "Run"].events [timing, period: 0.01]',
            ),
            (
                Address(
                    "swc",
                    "Ctl",
                    (
                        FieldStep("runnables"),
                        MemberStep("Run"),
                        FieldStep("reads"),
                        MemberStep({"port": "rSpeed", "element": "value"}),
                        FieldStep("by"),
                    ),
                ),
                'swc/Ctl.runnables[member "Run"].reads [rSpeed, value].by',
            ),
            (Address("swc", "Ctl", (FieldStep("ports"), MemberStep("pSpeed"))), 'swc/Ctl.ports[member "pSpeed"]'),
            (Address("swc", "Ctl", (FieldStep("memory"), KeyStep("RAM0"))), 'swc/Ctl.memory[key "RAM0"]'),
            (Address("requirements", "SYS-1.2"), "requirements/SYS-1.2"),
            (Address("requirements", "T [A, B]"), 'requirements/"T [A, B]"'),
        ],
    )
    def test_the_address_reads_in_words(self, address: Address, expected: str) -> None:
        assert render_address(address) == expected

    def test_nothing_of_a_long_member_is_cut(self) -> None:
        value = ref("S" * 128, "R" * 128, "I" * 128)

        (heading,) = headings(entry(member(value)))

        assert all(str(part) in heading for part in value.values())
        assert "…" not in heading

    def test_an_identity_the_registry_cannot_place_names_every_key(self) -> None:
        assert render_address(member({"runnable": "R", "zz": None})).endswith(".runnables [runnable: R, zz: null]")
        assert render_address(Address("swc", "C", (FieldStep("nowhere"), MemberStep({"a": ["b", {"c": 1}]})))) == (
            "swc/C.nowhere [a: [b, {c: 1}]]"
        )


class TestANameWithADotIsNoField:
    """Every layer's own fields, read from the registry, as the ending of an element's name."""

    @pytest.mark.parametrize("layer", current().layer_names)
    def test_a_name_that_ends_as_a_declared_field_is_quoted(self, layer: str) -> None:
        for kind in current().layer(layer).top_level_kinds:
            for field in kind.field_names:
                name, of_element = Address(layer, f"E_1.{field}"), Address(layer, "E_1", (FieldStep(field),))

                assert render_address(name) == f'{layer}/"E_1.{field}"'
                assert render_address(of_element) == f"{layer}/E_1.{field}"

    @pytest.mark.parametrize("name", ["SYS-1.2", "REQ_1.text", "REQ_1.Title", "REQ_1.title.2", "title", "REQ_1."])
    def test_any_other_plain_name_stays_bare(self, name: str) -> None:
        assert render_address(Address("requirements", name)) == f"requirements/{name}"
        assert render_address(Address("requirements", name, (FieldStep("title"),))) == f"requirements/{name}.title"

    def test_a_field_of_another_layer_or_an_unknown_layer_quotes_nothing(self) -> None:
        assert render_address(Address("requirements", "REQ_1.ports")) == "requirements/REQ_1.ports"
        assert render_address(Address("nowhere", "REQ_1.title")) == "nowhere/REQ_1.title"

    def test_a_heading_a_rewrite_and_a_rename_say_it_alike(self) -> None:
        rewritten = (
            RewrittenFile("requirements", "REQ_1.title", "why"),
            RewrittenFile("requirements", "SYS-1.2", "why", renamed_from="REQ_2.asil"),
        )
        shown = (entry(Address("requirements", "REQ_1.title")), entry(Address("requirements", "SYS-1.2")))
        proposal = ChangeSetProposal("cs-1", "rev1:token", "i", shown, rewritten=rewritten)

        lines = delta_review(proposal).text.split("\n")

        assert [line for line in lines if HEADING.match(line)] == [
            '  1. create requirements/"REQ_1.title"',
            "  2. create requirements/SYS-1.2",
        ]
        assert '  - requirements/"REQ_1.title": why' in lines
        assert '  - requirements/SYS-1.2 (renamed from "REQ_2.asil"): why' in lines


class TestNoMemberReadsAsAnother:
    def test_an_unset_part_that_alone_differs_is_said(self) -> None:
        unset, stated = ref("A", "Run"), ref("A", "Run", "Left")

        assert headings(entry(member(unset)), entry(member(stated), operation="remove")) == [
            "  1. create tasks/Task_10ms.runnables [A, no instance, Run]",
            "  2. remove tasks/Task_10ms.runnables [A, instance: Left, Run]",
        ]

    def test_it_is_not_said_where_another_part_differs_too_or_the_place_is_another(self) -> None:
        elsewhere = Address("tasks", "Task_20ms", (FieldStep("runnables"), MemberStep(ref("A", "Run", "Left"))))

        shown = headings(entry(member(ref("A", "Run"))), entry(member(ref("B", "Run", "Left"))), entry(elsewhere))

        assert shown[0] == "  1. create tasks/Task_10ms.runnables [A, Run]"

    def test_the_two_spellings_of_one_member_read_the_same(self) -> None:
        assert render_address(member({"swc": "A", "runnable": "R"})) == render_address(member(ref("A", "R")))

    def test_no_pair_of_identities_reads_alike(self) -> None:
        words = (*HOSTILE, "A", "B")
        identities = [ref(swc, "R", instance) for swc in (None, *words) for instance in (None, *words)]
        identities += [ref("A", runnable) for runnable in words]
        shown = [render_address(member(identity)) for identity in identities]
        shown += [render_address(member(word)) for word in words]
        shown += [render_address(Address("tasks", "Task_10ms", (FieldStep("runnables"), KeyStep(w)))) for w in words]

        assert len(set(shown)) == len(shown)

    @pytest.mark.parametrize("text", HOSTILE, ids=ascii)
    def test_a_hostile_part_stays_one_quoted_part_of_one_heading(self, text: str) -> None:
        (heading,) = headings(entry(member(ref(text, text, text)), after=ref(text, text, text)))

        parts = re.fullmatch(r'  1\. create tasks/Task_10ms\.runnables \[(".*"), instance: (".*"), (".*")\]', heading)
        if text == "None":
            assert heading == "  1. create tasks/Task_10ms.runnables [None, instance: None, None]"
        else:
            assert parts is not None, heading
            assert parts[1] == parts[2] == parts[3]
        assert heading.isprintable()


class TestNothingIsSaidTwice:
    @pytest.mark.parametrize(
        "shown",
        [
            entry(member(ref("A", "Run")), after=ref("A", "Run")),
            entry(member(ref("A", "Run")), operation="remove", before=ref("A", "Run")),
            entry(Address("swc", "Ctl", (FieldStep("description"),)), operation="update", before="a", after="b"),
            entry(Address("swc", "Ctl"), after={"name": "Ctl"}),
        ],
        ids=["create", "remove", "update", "element"],
    )
    def test_the_deltas_own_summary_is_left_out(self, shown: DeltaEntry) -> None:
        assert headings(shown) == [f"  1. {shown.operation} {render_address(shown.address)}"]

    def test_any_other_summary_is_shown(self) -> None:
        other = DeltaEntry(operation="create", address=Address("swc", "Ctl"), after={"name": "Ctl"}, summary="why")

        assert headings(other) == ["  1. create swc/Ctl — why"]

    def test_every_heading_is_one_the_review_tab_recognises_and_no_value_line_is(self) -> None:
        values = [{"name": text, "memory": {text: 1}, "satisfies": [text]} for text in HOSTILE]
        entries = [entry(Address("swc", f"C{index}"), after=value) for index, value in enumerate(values)]
        operations = itertools.cycle(("create", "remove"))
        entries += [entry(member(ref(text, "R")), operation=next(operations)) for text in HOSTILE]

        assert len(headings(*entries)) == len(entries)
