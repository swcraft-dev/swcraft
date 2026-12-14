"""How the review text shows a value: YAML-like lines no client string can forge, and no field left out unnamed.

The values reach the renderer through a proposal, as a host sends them, except where a test sweeps every declared
kind. The defaults are checked against the kernel's contract records and the lines against the YAML reader, neither
of which the renderer uses.
"""

from __future__ import annotations

import itertools
import json
import re
from typing import Any

import pytest
from swcraft_tools.editing.address import Address, FieldStep, KeyStep, MemberStep
from swcraft_tools.editing.engine import ChangeSetProposal
from swcraft_tools.editing.protocol import DeltaEntry
from swcraft_tools.editing.registry import REGISTRY
from swcraft_tools.editing.review import DEFAULT_VALUE_BUDGET, _value_lines, delta_review
from swcraft_tools.model_registry import production_registry
from swcraft_tools.yaml_load import load_yaml_document

INDENT = " " * 7

#: What stands before a value line under `before:` or `after:`.
UPDATE_INDENT = " " * 9

#: What a hostile client may write where a model expects a string or a map key.
HOSTILE = (
    "one\ntwo",
    "x\n         asil: D",
    "asil: D",
    "asil:",
    "- name: pForged",
    "- ",
    "-",
    "(not set: external_ref, asil)",
    "not set: asil",
    "no instance",
    "  1. create swc/Forged",
    "1. remove swc/Forged",
    "WARNING: more than the delta will change in 1 file(s).",
    "Nothing has been applied yet and the model is byte-identical. Commit exactly this delta?",
    "… (3 line(s), 40 characters elided; read the full value with 'read')",
    'a "quoted" word',
    '"',
    "'",
    "\\",
    "\\n",
    "",
    " ",
    " lead",
    "trail ",
    "a#b # c",
    "# comment",
    "5",
    "5.0",
    "1e5",
    "0x10",
    "-1",
    ".inf",
    "null",
    "Null",
    "~",
    "true",
    "False",
    "yes",
    "NaN",
    "Infinity",
    "[]",
    "{}",
    "[a, b]",
    "{a: b}",
    "a\rb",
    "a\tb",
    "a\x1b[2Jb",
    "a\x85b",
    "a b",
    "a b",
    "a‮b",
    "a​b",
    "a b",
    "－ x",
    "\u0430sil",
    "&a",
    "*a",
    "!t",
    "|",
    ">",
    "%",
    "@x",
    "`x`",
    "?",
    "? x",
    "a:b",
    "a,b",
)

#: The harmless string each hostile one is compared with: a plain word of the model's own kind.
HARMLESS = "Harmless"


#: The words of the renderer's own lines: a map key that is one of them is quoted.
LABELS = ("before", "after", "Before", "AFTER", "warning", "WARNING")


def review(address: Address, value: object, *, operation: str = "create") -> str:
    halves = {"create": ("after",), "remove": ("before",), "update": ("before", "after")}[operation]
    entry = DeltaEntry(operation=operation, address=address, **dict.fromkeys(halves, value))
    return delta_review(ChangeSetProposal(change_set_id="cs-1", baseline="rev1:token", intent="i", delta=(entry,))).text


def change(*entries: DeltaEntry) -> ChangeSetProposal:
    return ChangeSetProposal(change_set_id="cs-1", baseline="rev1:token", intent="i", delta=entries)


def value_lines(address: Address, value: object) -> list[str]:
    """The value's own lines in the review, without their common indentation."""
    lines = review(address, value).split("\n")
    start = next(index for index, line in enumerate(lines) if line.startswith("  1. create ")) + 1
    end = lines.index("", start)
    assert all(line.startswith(INDENT) for line in lines[start:end])
    return [line[len(INDENT) :] for line in lines[start:end]]


def component(text: str, key: str = "RAM0") -> dict[str, Any]:
    """A component with *text* at every depth a string stands at, and *key* in both maps."""
    return {
        "name": "Ctl",
        "group": text,
        # An empty description is the declared default, which is named and not listed.
        "description": text or " ",
        "external": False,
        "ports": [
            {"name": text, "direction": "require", "interface": text, "description": "", "measures": {key: text}},
        ],
        "runnables": [
            {
                "name": "Run",
                "events": [
                    {"type": "timing", "period": 0.01, "disabled_modes": [], "name": text},
                    {"type": "data", "port": text, "element": "value", "disabled_modes": [], "name": None},
                ],
                "reads": [{"port": text, "element": text, "by": None}],
            }
        ],
        "variables": [{"name": "V", "access": "explicit", "init": {key: [text, {key: text}, [text]]}}],
        "memory": {key: 512},
        "satisfies": [text, "REQ_1@1"],
        "zz_undeclared": text,
    }


SWC = Address("swc", "Ctl")


class TestAComponentReadsLikeItsFile:
    def test_one_field_a_line_in_contract_order_with_the_unset_fields_named(self) -> None:
        value = {
            # Not the contract's order: the renderer's is.
            "uuid": "7c52c81f-a296-4d63-a0fa-eb2e56ae4269",
            "satisfies": ["REQ_1@1", "REQ 2"],
            "memory": {"RAM0": 512, "x: y": 1},
            "runnables": [
                {
                    "name": "Run",
                    "min_start_interval": 0.0,
                    "events": [
                        {"type": "timing", "period": 0.01, "disabled_modes": [], "name": None, "uuid": None},
                        {"type": "init", "name": "Start", "uuid": None},
                    ],
                }
            ],
            "ports": [{"name": "rSpeed", "direction": "require", "interface": "ISpeed", "measures": {}}],
            "external": False,
            "asil": None,
            "description": "Reads the speed: every cycle",
            "group": "control",
            "name": "Ctl",
        }

        assert value_lines(SWC, value) == [
            "name: Ctl",
            "group: control",
            'description: "Reads the speed: every cycle"',
            "external: false",
            "ports:",
            "  - name: rSpeed",
            "    direction: require",
            "    interface: ISpeed",
            "    (not set: measures)",
            "runnables:",
            "  - name: Run",
            "    min_start_interval: 0.0",
            "    events:",
            "      - type: timing",
            "        period: 0.01",
            "        (not set: disabled_modes, name, uuid)",
            "      - type: init",
            "        name: Start",
            "        (not set: uuid)",
            "memory:",
            "  RAM0: 512",
            '  "x: y": 1',
            "satisfies:",
            "  - REQ_1@1",
            '  - "REQ 2"',
            "uuid: 7c52c81f-a296-4d63-a0fa-eb2e56ae4269",
            "(not set: asil)",
        ]

    @pytest.mark.parametrize(
        ("path", "value", "expected"),
        [
            (
                (FieldStep("ports"), MemberStep("pA")),
                {"name": "pA", "direction": "provide", "description": ""},
                ["name: pA", "direction: provide", "(not set: description)"],
            ),
            (
                (FieldStep("runnables"), MemberStep("Run"), FieldStep("events"), MemberStep({"type": "init"})),
                {"type": "init", "name": None},
                ["type: init", "(not set: name)"],
            ),
            (
                (FieldStep("ports"),),
                [{"name": "pA", "direction": "provide", "measures": {}}],
                ["- name: pA", "  direction: provide", "  (not set: measures)"],
            ),
            ((FieldStep("memory"),), {"external": False}, ["external: false"]),
            ((FieldStep("memory"), KeyStep("RAM0")), {"external": False}, ["external: false"]),
        ],
        ids=["member", "polymorphic-member", "whole-list", "whole-map", "map-entry"],
    )
    def test_the_address_says_what_the_value_is(
        self, path: tuple[Any, ...], value: object, expected: list[str]
    ) -> None:
        assert value_lines(Address("swc", "Ctl", path), value) == expected

    def test_an_object_field_is_described_by_its_own_kind(self) -> None:
        address = Address("data_types", "T", (FieldStep("conversion"),))

        assert value_lines(Address("connectors", "C", (FieldStep("from"),)), {"swc": "A", "port": "p"}) == [
            "swc: A",
            "port: p",
        ]
        # The declared default is `1`; the value the model holds is `1.0`, so it is listed.
        assert value_lines(
            Address("application_types", address.element, address.path),
            {"factor": 1.0, "offset": 0.5, "limits": None},
        ) == ["factor: 1.0", "offset: 0.5", "(not set: limits)"]

    @pytest.mark.parametrize(
        "address", [Address("no_such_layer", "X"), Address("swc", "Ctl", (FieldStep("no_such_field"),))]
    )
    def test_a_value_the_registry_does_not_describe_lists_every_key(self, address: Address) -> None:
        assert value_lines(address, {"external": False, "ports": []}) == ["external: false", "ports: []"]

    def test_an_element_of_no_declared_kind_lists_every_key(self) -> None:
        value = {"name": "I", "kind": "no_such_kind", "description": ""}

        assert value_lines(Address("interfaces", "I"), value) == ["name: I", "kind: no_such_kind", 'description: ""']


class TestNoFieldIsLeftOutUnnamed:
    """Swept over every kind of the contract, with the kernel's own records as the oracle."""

    @staticmethod
    def _lines(value: dict[str, Any], kind: str) -> list[str]:
        return _value_lines(value, REGISTRY.element_kind(kind), None, REGISTRY)

    @staticmethod
    def _defaults(kind: str) -> dict[str, Any]:
        fields = production_registry().kinds[kind].fields
        return {facts.name: facts.default for facts in fields if facts.has_default and not facts.required}

    @pytest.mark.parametrize("kind", sorted(REGISTRY.kinds))
    def test_every_optional_field_declares_a_default(self, kind: str) -> None:
        optional = {field.name for field in REGISTRY.element_kind(kind).fields if not field.required}

        assert optional == set(self._defaults(kind))

    @pytest.mark.parametrize("kind", sorted(REGISTRY.kinds))
    def test_an_empty_default_is_named_and_a_default_that_says_something_is_listed(self, kind: str) -> None:
        defaults = self._defaults(kind)

        lines = self._lines({**dict.fromkeys(REGISTRY.all_fields(kind), "set"), **defaults}, kind)

        unset = [name for name, default in defaults.items() if default in (None, "", [], {}) and default is not False]
        listed = {name: json.dumps(value).strip('"') for name, value in defaults.items() if name not in unset}
        assert lines == [
            f"{name}: {listed.get(name, 'set')}" for name in REGISTRY.all_fields(kind) if name not in unset
        ] + ([f"(not set: {', '.join(unset)})"] if unset else [])

    def test_the_defaults_that_say_something_are_the_ones_a_reviewer_must_see(self) -> None:
        shown = {
            f"{kind}.{name}"
            for kind in REGISTRY.kinds
            for name, default in self._defaults(kind).items()
            if f"{name}: " in "\n".join(self._lines({name: default}, kind)).replace("(not set: ", "")
        }

        assert {"swc.type", "swc.external", "core.enforcement", "memory.enforcement", "partition.trust"} <= shown
        assert "swc.asil" not in shown

    @pytest.mark.parametrize("kind", sorted(REGISTRY.kinds))
    @pytest.mark.parametrize("empty", [None, "", [], {}, 0, False], ids=repr)
    def test_an_empty_value_is_named_only_where_it_is_the_default(self, kind: str, empty: object) -> None:
        defaults = self._defaults(kind)

        lines = self._lines(dict.fromkeys(REGISTRY.all_fields(kind), empty), kind)

        unset = [
            name
            for name in REGISTRY.all_fields(kind)
            if type(empty) in (type(None), str, list, dict)
            and name in defaults
            and type(defaults[name]) is type(empty)
            and defaults[name] == empty
        ]
        listed = [line.split(":", 1)[0] for line in lines if not line.startswith("(")]
        assert listed == [name for name in REGISTRY.all_fields(kind) if name not in unset]
        assert [line for line in lines if line.startswith("(")] == ([f"(not set: {', '.join(unset)})"] if unset else [])


class TestAModelStringCannotForgeALine:
    @pytest.mark.parametrize("text", HOSTILE, ids=ascii)
    def test_a_hostile_string_keeps_every_line_and_its_prefix(self, text: str) -> None:
        benign = value_lines(SWC, component(HARMLESS))
        hostile = value_lines(SWC, component(text))

        assert len(hostile) == len(benign)
        for shown, harmless in zip(hostile, benign, strict=True):
            prefix, found, _ = harmless.partition(f" {HARMLESS}")
            if found:
                assert shown.startswith(f'{prefix} "'), shown
            else:
                assert shown == harmless

    @pytest.mark.parametrize("key", [*HOSTILE, *LABELS], ids=ascii)
    def test_a_hostile_map_key_keeps_every_line_and_its_prefix(self, key: str) -> None:
        benign = value_lines(SWC, component("text", HARMLESS))
        hostile = value_lines(SWC, component("text", key))

        assert len(hostile) == len(benign)
        for shown, harmless in zip(hostile, benign, strict=True):
            prefix, found, rest = harmless.partition(f"{HARMLESS}:")
            if found:
                assert shown.startswith(f'{prefix}"') and shown.endswith(f'":{rest}'), shown
            else:
                assert shown == harmless

    @pytest.mark.parametrize("text", HOSTILE, ids=ascii)
    def test_the_message_holds_one_entry_one_question_and_nothing_unprintable(self, text: str) -> None:
        message = review(SWC, component(text, text))
        lines = message.split("\n")

        assert all(line.isprintable() for line in lines)
        # The shape the review tab colours as an entry's headline.
        assert len([line for line in lines if re.match(r"\s+\d+\. (create|update|remove)\b", line)]) == 1
        assert len([line for line in lines if line.startswith("Nothing has been applied yet")]) == 1
        assert not [line for line in lines if line.startswith("WARNING")]
        assert message.splitlines() == lines

    @pytest.mark.parametrize("operation", ["create", "remove", "update"])
    @pytest.mark.parametrize("text", [*HOSTILE, *LABELS], ids=ascii)
    def test_the_first_line_under_a_heading_is_plainly_a_value(self, text: str, operation: str) -> None:
        """A value alone, as the first member, and as the first key of a map: the places nothing stands before."""
        member = Address("swc", "Ctl", (FieldStep("satisfies"), MemberStep("REQ_1@1")))
        memory = Address("swc", "Ctl", (FieldStep("memory"),))
        indent = INDENT if operation != "update" else UPDATE_INDENT

        def first(address: Address, value: object) -> str:
            lines = review(address, value, operation=operation).split("\n")
            heading = next(index for index, line in enumerate(lines) if line.startswith(f"  1. {operation} "))
            labels = [line for line in lines if line.startswith(("       before:", "       after:"))]
            assert len(labels) == (2 if operation == "update" else 0)
            return lines[heading + (2 if operation == "update" and not isinstance(value, str) else 1)]

        alone = first(member, text)
        assert alone.startswith(f'{indent}"' if operation != "update" else '       before: "')
        listed = first(Address("swc", "Ctl", (FieldStep("satisfies"),)), [text])
        assert listed.startswith(f"{indent}- ")
        keyed = first(memory, {text: 1})
        assert keyed.startswith(f'{indent}"') and keyed.endswith('": 1')

    def test_the_note_of_a_summary_cannot_be_written_by_the_model(self) -> None:
        note = "(this is a summary, the whole value is elided: 4 ports; read the full value with 'read')"
        for value in (note, [note], {note: note}, {"name": note}):
            assert not [line for line in review(SWC, value, operation="remove").split("\n") if line.strip()[:1] == "("]

    def test_every_unprintable_code_point_is_escaped_in_a_value_and_in_a_key(self) -> None:
        swept = [*range(0x0500), *range(0x2000, 0x2100), *range(0xFE00, 0xFF00), 0x110BD, 0x1D173, 0xE0001]
        forbidden = [chr(code) for code in swept if not chr(code).isprintable()]

        assert len(forbidden) > 100
        for character in forbidden:
            lines = value_lines(SWC, {"name": f"a{character}b", "memory": {f"k{character}": 1}})
            assert len(lines) == 3
            assert all(line.isprintable() for line in lines), ascii(character)

    def test_an_undeclared_key_is_quoted_beside_the_declared_ones(self) -> None:
        assert value_lines(SWC, {"name": "Ctl", "asil_note": "D"}) == ["name: Ctl", '"asil_note": D']


class TestAHostileValueIsHeldWholeAndCut:
    """The two ways a value is shown, whole and under a budget: neither gives a hostile string a line."""

    @pytest.mark.parametrize("text", [*HOSTILE, *LABELS], ids=ascii)
    def test_what_fits_reads_the_same_and_what_does_not_is_only_shortened(self, text: str) -> None:
        small = change(DeltaEntry(operation="create", address=SWC, after=component(text, text)))
        assert delta_review(small, value_budget=None).text == delta_review(small).text

        # Two values over the budget between them, each with the hostile text first, inside and last.
        members = {f"POOL_{index}": text for index in range(2_000)}
        big = {"name": text, "memory": {text: text, **members}, text: text}
        large = change(
            DeltaEntry(operation="create", address=SWC, after=big),
            DeltaEntry(operation="update", address=SWC, before=big, after=big),
        )
        whole, cut = delta_review(large, value_budget=None), delta_review(large)

        assert cut.is_after_cut and not whole.is_after_cut
        for message in (whole.text, cut.text):
            lines = message.split("\n")
            assert message.splitlines() == lines
            assert all(line.isprintable() for line in lines)
            assert len([line for line in lines if re.match(r"\s+\d+\. (create|update|remove)\b", line)]) == 2
            assert len([line for line in lines if line.startswith("Nothing has been applied yet")]) == 1
            assert not [line for line in lines if line.startswith("WARNING")]
        markers = [line for line in cut.text.split("\n") if line.lstrip().startswith("… (")]
        assert len(markers) == 3
        assert set(cut.text.split("\n")) - set(markers) <= set(whole.text.split("\n"))


class TestTwoValuesNeverReadTheSame:
    @staticmethod
    def _values() -> list[object]:
        scalars: list[object] = [*HOSTILE, HARMLESS, 5, 5.0, 100000.0, 16, -1, 0, 0.0, -0.0, None, True, False]
        nested: list[object] = [[], {}, [[]], [{}], [None], [["a"]], ["a", "b"], [["a", "b"]], [["a"], "b"]]
        nested += [{"a": "b"}, {"a": {"b": "c"}}, {"a": ["b"]}, [{"a": "b"}], [{"a": "b"}, "c"], {"a": "b", "c": "d"}]
        return [*scalars, *nested]

    def test_one_value_reads_differently_created_removed_and_updated(self) -> None:
        for value in self._values():
            assert len({review(SWC, value, operation=each) for each in ("create", "remove", "update")}) == 3

    def test_a_value_shaped_like_the_halves_of_an_update_is_not_one(self) -> None:
        memory = Address("swc", "Ctl", (FieldStep("memory"),))

        assert value_lines(memory, {"before": 1, "after": 2}) == ['"before": 1', '"after": 2']

    def test_no_pair_of_values_renders_alike_anywhere(self) -> None:
        values = self._values()
        shapes = {
            "alone": lambda value: review(SWC, value),
            "field": lambda value: review(SWC, {"name": "Ctl", "description": value}),
            "member": lambda value: review(SWC, {"name": "Ctl", "satisfies": [value]}),
            "map-value": lambda value: review(SWC, {"name": "Ctl", "memory": {"RAM0": value}}),
        }
        for shape, render in shapes.items():
            rendered = [render(value) for value in values]
            for (left, shown), (right, other) in itertools.combinations(zip(values, rendered, strict=True), 2):
                assert shown != other, (shape, left, right)

    @pytest.mark.parametrize(
        ("left", "right"),
        [
            ({"name": "C"}, {"name": "C", "external": False}),
            ({"name": "C", "external": False}, {"name": "C", "external": True}),
            ({"name": "C", "external": False}, {"name": "C", "external": None}),
            ({"name": "C", "ports": []}, {"name": "C", "ports": {}}),
            ({"name": "C", "ports": []}, {"name": "C", "ports": None}),
            ({"name": "C", "zz": "(not set: ports)"}, {"name": "C", "ports": []}),
            ({"name": "C", "memory": {"a": 1, "b": 2}}, {"name": "C", "memory": {"a": 1}, "b": 2}),
            ({"name": "C", "ports": [{"name": "a"}, {"direction": "b"}]}, {"ports": [{"name": "a", "direction": "b"}]}),
        ],
    )
    def test_a_default_or_a_place_never_hides_a_difference(self, left: object, right: object) -> None:
        assert review(SWC, left) != review(SWC, right)

    def test_the_yaml_reader_gets_the_value_back(self) -> None:
        """The lines are YAML but for the line of the fields not set, each of which is empty."""
        value = component("a, b: 'c' # d", "k: [1]")
        lines = value_lines(SWC, value)
        yaml = re.sub(r"\(not set: (.*)\)", r'"@not_set": [\1]', "\n".join(lines))

        def filled(read: Any, original: Any) -> Any:
            if isinstance(read, dict):
                named = {name: original[name] for name in read.pop("@not_set", [])}
                assert all(item in (None, "", [], {}) and item is not False for item in named.values())
                return {key: filled(item, original[key]) for key, item in read.items()} | named
            if isinstance(read, list):
                return [filled(*pair) for pair in zip(read, original, strict=True)]
            return read

        assert filled(load_yaml_document(yaml), value) == value


class TestACutValueEndsAtAWholeLine:
    def test_whole_lines_stand_and_the_rest_is_counted(self) -> None:
        value = {"name": "Ctl", "memory": {f"POOL_{index}": index for index in range(5000)}}
        full = [INDENT + line for line in _value_lines(value, REGISTRY.element_kind("swc"), None, REGISTRY)]

        shown = [INDENT + line for line in value_lines(SWC, value)]

        marker = re.fullmatch(INDENT + r"… \((\d+) line\(s\), (\d+) characters elided; not retrievable .*\)", shown[-1])
        assert marker is not None, shown[-1]
        assert shown[:-1] == full[: len(shown) - 1]
        assert int(marker[1]) == len(full) - (len(shown) - 1)
        kept = sum(len(line) + 1 for line in shown[:-1])
        assert int(marker[2]) == len("\n".join(full)) - kept
        # The next line did not fit: the cut is the budget's and not an earlier one.
        assert kept <= DEFAULT_VALUE_BUDGET < kept + len(full[len(shown) - 1]) + 1

    def test_a_line_longer_than_the_budget_is_never_shown_in_part(self) -> None:
        value = {"name": "Ctl", "group": "g", "description": "A" * 200_000, "asil": "D"}

        lines = value_lines(SWC, value)

        assert lines[:2] == ["name: Ctl", "group: g"]
        assert len(lines) == 3
        assert lines[2].startswith("… (2 line(s), ")

    def test_a_value_that_exactly_fits_is_whole(self) -> None:
        def sized(length: int) -> dict[str, str]:
            return {"name": "Ctl", "group": "g" * length}

        fits = DEFAULT_VALUE_BUDGET - len(f"{INDENT}name: Ctl\n{INDENT}group: ")

        assert "elided" not in review(SWC, sized(fits))
        assert "elided" in review(SWC, sized(fits + 1))
