"""The query engine's row helpers: the member path, the identity rows and the join.

They are `query/slicing.py`'s, `query/rows.py`'s and `query/answer.py`'s.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
import yaml
from model_files import write_model_element
from query_states import state_with_layers, three_port_state
from swcraft_tools import query
from swcraft_tools.editing import address
from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.protocol import WhereClause
from swcraft_tools.editing.read import read_value
from swcraft_tools.model_registry import current_registry
from swcraft_tools.model_state import load_model_state
from swcraft_tools.project import require_project
from swcraft_tools.query import ABSENT, Clause, QueryError, format_query, format_query_json, slice_layer
from swcraft_tools.query import answer as query_answer
from swcraft_tools.snapshot import load_snapshot

# ---------------------------------------------------------------------------
# The member path — `--members runnables.writes`
# ---------------------------------------------------------------------------
#
# The mirror of `test_editing_read_members_derived.py`'s path section, at this surface: the
# kernel's resolution of a dotted `members` and the protocol's are two
# statements of one rule (Rule 2 keeps the `query` package out of `editing/`), so beside
# the answers each case asserts, `test_every_declared_path_answers_what_the_protocol_answers`
# holds the two to one answer over every path the live registry declares.


#: The shipped vector whose seed the path cases read: the provider writes over
#: two runnables, the consumer reads behind a delegation.
PATH_SEED = "read-swc-members-path-runnable-writes"


def _path_model_root(tmp_path: Path, vector: str = PATH_SEED) -> Path:
    root = fixtures.build_fixture(tmp_path / vector, vector)
    return Path(require_project(str(root / "swcraft.yaml")).resolved_model_root)


def _edit(path: Path, change: Any) -> None:
    """Load one seeded element file, let *change* edit it, and write it back."""
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n")


def _with_disabled_modes(model_root: Path) -> None:
    """The provider's first runnable gains a timing event with a disabled mode, and an init event."""

    def change(document: dict[str, Any]) -> None:
        document["runnables"][0]["events"] = [
            {
                "type": "timing",
                "period": 0.01,
                "disabled_modes": [{"port": "mMode", "mode_group_ref": "/Modes/Group", "mode_ref": "/Modes/Group/OFF"}],
            },
            {"type": "init"},
        ]
        document["ports"].append({"name": "mMode", "direction": "require", "interface": "IExample"})

    _edit(model_root / "swc" / "example" / "ExampleSWC.yaml", change)


def _with_port_details(model_root: Path) -> None:
    """The consumer's ``rIn`` gains two measures and a com spec, and a runnable a call through a new port.

    So every dotted path the shipped contract declares has rows on a seed: ``ports.measures`` (the one
    map-ending path, rows ``{element, through, key}``), ``ports.com_specs`` (a field identity on
    ``data_element``), ``runnables.calls`` (the composite identity ``(port, operation)``),
    ``ports.satisfies`` and ``runnables.satisfies`` (a whole-value string, the link itself),
    ``runnables.reads_variables`` and ``runnables.writes_variables`` (a field identity on
    ``variable``), and ``runnables.can_enter`` and ``runnables.runs_inside`` (a field identity on
    ``area``).
    """

    def change(document: dict[str, Any]) -> None:
        document["ports"][0]["measures"] = {"value": "e2e", "other": "crc"}
        document["ports"][0]["com_specs"] = [{"data_element": "value", "queue_length": 2}]
        document["ports"][0]["satisfies"] = ["REQ_EXAMPLE_001@1"]
        document["ports"].append({"name": "rDiag", "direction": "require", "interface": "IDiagnosticService"})
        document["runnables"][0]["calls"] = [
            {"port": "rDiag", "operation": "ReadDtc"},
            {"port": "rDiag", "operation": "ClearDtc"},
        ]
        document["runnables"][0]["satisfies"] = ["REQ_EXAMPLE_001@1"]
        document["variables"] = [{"name": "Filtered", "access": "implicit", "implementation_type": "uint8"}]
        document["runnables"][0]["reads_variables"] = [{"variable": "Filtered"}]
        document["runnables"][0]["writes_variables"] = [{"variable": "Filtered"}]
        document["exclusive_areas"] = [{"name": "FilterState"}]
        document["runnables"][0]["can_enter"] = [{"area": "FilterState"}]
        document["runnables"][0]["runs_inside"] = [{"area": "FilterState"}]

    _edit(model_root / "swc" / "example" / "ExampleConsumerSWC.yaml", change)


def _with_an_interface_stub(model_root: Path) -> None:
    """An external interface stub listing member NAMES under both shared collection names."""
    write_model_element(
        model_root,
        {
            "name": "IOutside",
            "kind": "external_interface",
            "external_ref": "/Outside/IOutside",
            "external_dest": "SENDER-RECEIVER-INTERFACE",
            "data_elements": ["outsideSpeed"],
        },
    )
    write_model_element(
        model_root,
        {
            "name": "IOutsideServer",
            "kind": "external_interface",
            "external_ref": "/Outside/IOutsideServer",
            "external_dest": "CLIENT-SERVER-INTERFACE",
            "operations": ["Fetch"],
        },
    )


def _declared_paths() -> list[tuple[str, str]]:
    """Every ``(layer, members)`` path the live registry declares, in the kernel's vocabulary.

    The first step is a collection of a layer's top-level kinds and each later
    step a collection of the member kinds the step before it holds, following
    the first declaration of each name; a map ends a path. Derived, never listed.
    """
    registry = current_registry()
    known = registry.kinds
    found: list[tuple[str, str]] = []
    for layer in registry.layers:
        pending: list[tuple[str, tuple[Any, ...]]] = [("", tuple(layer.top_level_kinds))]
        while pending:
            prefix, kinds = pending.pop(0)
            chosen: dict[str, Any] = {}
            for kind in kinds:
                for facts in kind.fields:
                    if facts.collection is not None and facts.name not in chosen:
                        chosen[facts.name] = facts
            for name, facts in chosen.items():
                found.append((layer.name, f"{prefix}{name}"))
                members = tuple(known[k] for k in facts.collection.member_kinds if k in known)
                if members and facts.collection.collection_kind != "map":
                    pending.append((f"{prefix}{name}.", members))
    return found


class TestTheMemberPath:
    """``slice_layer(..., members="runnables.writes")`` — rows with their owner chain."""

    def test_a_path_answers_every_write_and_read_with_its_owner_chain(self, tmp_path: Path) -> None:
        state = load_model_state(str(_path_model_root(tmp_path)))
        assert slice_layer(state, "swc", members="runnables.writes").identities == (
            {"element": "ExampleSWC", "through": ["ExampleRun"], "member": {"port": "pOut", "element": "value"}},
            {"element": "ExampleSWC", "through": ["ExampleRun"], "member": {"port": "pPhysical", "element": "speed"}},
            {
                "element": "ExampleSWC",
                "through": ["ExampleSlowRun"],
                "member": {"port": "pPhysical", "element": "speed"},
            },
        )
        assert slice_layer(state, "swc", members="runnables.reads").identities == (
            {
                "element": "ExampleConsumerSWC",
                "through": ["ExampleConsumerRun"],
                "member": {"port": "rIn", "element": "value"},
            },
            {
                "element": "ExampleConsumerSWC",
                "through": ["ExampleConsumerRun"],
                "member": {"port": "rPhysical", "element": "speed"},
            },
        )

    def test_a_one_step_row_carries_no_through_key(self, tmp_path: Path) -> None:
        state = load_model_state(str(_path_model_root(tmp_path)))
        rows = slice_layer(state, "swc", members="runnables").identities
        assert rows and all(list(row) == ["element", "member"] for row in rows)

    def test_the_filter_at_a_path_selects_the_final_member(self, tmp_path: Path) -> None:
        state = load_model_state(str(_path_model_root(tmp_path)))
        rows = slice_layer(
            state, "swc", members="runnables.writes", where=[Clause(field="port", equals="pPhysical")]
        ).identities
        assert [row["through"] for row in rows] == [["ExampleRun"], ["ExampleSlowRun"]]
        # A field only the intermediate member declares is not in that vocabulary.
        with pytest.raises(QueryError, match="'min_start_interval'.*member kind of 'swc.runnables.writes'"):
            slice_layer(
                state, "swc", members="runnables.writes", where=[Clause(field="min_start_interval", exists=True)]
            )

    def test_a_page_continues_past_a_cursor_that_carries_through(self, tmp_path: Path) -> None:
        state = load_model_state(str(_path_model_root(tmp_path)))
        first = slice_layer(state, "swc", members="runnables.writes", limit=2)
        assert first.page is not None
        cursor = first.page.next
        assert cursor == {
            "element": "ExampleSWC",
            "through": ["ExampleRun"],
            "member": {"port": "pPhysical", "element": "speed"},
        }
        second = slice_layer(state, "swc", members="runnables.writes", limit=2, after=cursor)
        assert second.identities == (
            {
                "element": "ExampleSWC",
                "through": ["ExampleSlowRun"],
                "member": {"port": "pPhysical", "element": "speed"},
            },
        )
        assert second.page is not None and second.page.next is ABSENT

        whole = slice_layer(state, "swc", members="runnables.writes").identities
        walked: list[Any] = []
        after: Any = ABSENT
        while True:
            page = slice_layer(state, "swc", members="runnables.writes", limit=1, after=after)
            walked.extend(page.identities)
            assert page.page is not None
            if page.page.next is ABSENT:
                break
            after = page.page.next
        assert tuple(walked) == whole

        with pytest.raises(QueryError, match="no element or member of this slice carries that identity"):
            slice_layer(state, "swc", members="runnables.writes", limit=1, after=dict(cursor, through=["NoSuchRun"]))

    def test_a_three_step_path_skips_the_sibling_kinds_and_reduces_a_whole_value_owner(self, tmp_path: Path) -> None:
        """``runnables.events.disabled_modes``: only ``timing_event`` declares the last step.

        The intermediate event is a ``whole_value`` member, so its identity in
        the chain is the event without the fields at their declared default —
        no ``name: null`` — which is the protocol's reduction.
        """
        model_root = _path_model_root(tmp_path)
        _with_disabled_modes(model_root)
        state = load_model_state(str(model_root))
        (row,) = slice_layer(state, "swc", members="runnables.events.disabled_modes").identities
        assert row == {
            "element": "ExampleSWC",
            "through": [
                "ExampleRun",
                {
                    "type": "timing",
                    "period": 0.01,
                    "disabled_modes": [
                        {"port": "mMode", "mode_group_ref": "/Modes/Group", "mode_ref": "/Modes/Group/OFF"}
                    ],
                },
            ],
            "member": {"port": "mMode", "mode_group_ref": "/Modes/Group", "mode_ref": "/Modes/Group/OFF"},
        }

    def test_a_legacy_slice_keeps_its_duplicate_identities(self, tmp_path: Path) -> None:
        """Two equal timing events are two members, so a path through them answers two equal rows."""
        model_root = _path_model_root(tmp_path)
        _edit(
            model_root / "swc" / "example" / "ExampleSWC.yaml",
            lambda document: document["runnables"][1].update(
                events=[{"type": "timing", "period": 0.1}, {"type": "timing", "period": 0.1}]
            ),
        )
        state = load_model_state(str(model_root))
        rows = slice_layer(state, "swc", members="runnables.events").identities
        slow = [row for row in rows if row["through"] == ["ExampleSlowRun"]]
        assert len(slow) == 2 and slow[0] == slow[1]

    @pytest.mark.parametrize(
        ("members", "says"),
        [
            ("runnables.writez", "'writez' is not a declared field of any member kind the members 'runnables'"),
            ("ports.nope", "'nope' is not a declared field of any member kind the members 'ports'"),
            ("runnables.name", "every step of a member path names a collection"),
            ("memory.anything", "a map may only be the last step"),
            ("memory.writes", "'memory' is a map collection"),
            ("accessible.anything", "not a declared field of any top-level element kind of layer 'swc'"),
            ("connections", "not a declared field of any top-level element kind of layer 'swc'"),
            ("foo-bar", "not a declared field of any top-level element kind of layer 'swc'"),
            ("type", "--where type=VALUE"),
        ],
        ids=(
            "undeclared-second-step",
            "undeclared-under-ports",
            "scalar-step",
            "map-mid-path",
            "map-mid-path-before-a-declared-name",
            "undeclared-first-step",
            "undeclared-one-step",
            "odd-one-step",
            "scalar-one-step",
        ),
    )
    def test_each_refusal_names_its_step(self, tmp_path: Path, members: str, says: str) -> None:
        state = load_model_state(str(_path_model_root(tmp_path)))
        with pytest.raises(QueryError) as refused:
            slice_layer(state, "swc", members=members)
        assert says in str(refused.value)
        assert str(refused.value).startswith(f"--members '{members}':")

    def test_every_declared_path_answers_what_the_protocol_answers(self, tmp_path: Path) -> None:
        """The one-answer property, over every path the registry declares, on two seeds.

        Each ``(layer, members)`` the live registry declares — every one-step
        collection and every dotted path below it — is answered by
        :func:`slice_layer` and by the protocol's ``read`` at ``form: "index"``,
        and the two identity lists must be equal. The path seed is widened with
        a disabled mode (so the three-step path and the whole-value reduction
        have rows) and with port measures, a com spec and calls (so the
        map-ending path, the field-identity path and the composite-identity path
        have rows); both seeds get two interface stubs (so the sibling skip is
        exercised at the first step). Every **dotted** path must answer rows on
        at least one seed, so no path's equality is only two empty lists.

        What it does **not** reach: a path the registry does not declare is
        compared by the refusal cases above, not here; and a one-step
        collection neither seed populates (``literals``, ``fields``,
        ``elements``, ``entries``, ``maps``, the compositions' two) is compared
        only while both surfaces answer nothing.
        """
        with_rows: set[tuple[str, str]] = set()
        for vector in ("read-swc-element", PATH_SEED):
            model_root = _path_model_root(tmp_path / vector, vector)
            if vector == PATH_SEED:
                _with_disabled_modes(model_root)
                _with_port_details(model_root)
            _with_an_interface_stub(model_root)
            state = load_model_state(str(model_root))
            snapshot = load_snapshot(str(model_root))
            for layer, members in _declared_paths():
                expected = read_value(snapshot, address.Address(layer=layer), form="index", members=members)
                assert list(slice_layer(state, layer, members=members).identities) == expected["identities"], (
                    vector,
                    layer,
                    members,
                )
                if expected["identities"]:
                    with_rows.add((layer, members))
        dotted = {path for path in _declared_paths() if "." in path[1]}
        assert dotted, "the shipped contract declares no dotted path"
        assert sorted(dotted - with_rows) == [], "a dotted path answered no rows on either seed"

    def test_a_map_ending_path_answers_through_and_key_on_both_surfaces(self, tmp_path: Path) -> None:
        """``ports.measures``: the one map-ending path, a row ``{element, through, key}``, its cursor and its text."""
        model_root = _path_model_root(tmp_path)
        _with_port_details(model_root)
        state = load_model_state(str(model_root))
        snapshot = load_snapshot(str(model_root))
        rows = [
            {"element": "ExampleConsumerSWC", "through": ["rIn"], "key": "value"},
            {"element": "ExampleConsumerSWC", "through": ["rIn"], "key": "other"},
        ]
        assert list(slice_layer(state, "swc", members="ports.measures").identities) == rows
        swc = address.Address(layer="swc")
        assert read_value(snapshot, swc, form="index", members="ports.measures") == {"count": 2, "identities": rows}
        for form in ("summary", "full"):
            assert read_value(snapshot, swc, form=form, members="ports.measures") == [
                {**rows[0], "member": "e2e"},
                {**rows[1], "member": "crc"},
            ]
        # The cursor carries both `through` and `key`, and both surfaces continue past it to the same row.
        first = slice_layer(state, "swc", members="ports.measures", limit=1)
        assert first.page is not None and first.page.next == rows[0]
        assert slice_layer(state, "swc", members="ports.measures", limit=1, after=rows[0]).identities == (rows[1],)
        second = read_value(snapshot, swc, form="index", members="ports.measures", limit=1, after=rows[0])
        assert second["identities"] == [rows[1]]
        # The text form writes the key in brackets after the owner chain.
        assert format_query(first).splitlines()[0] == "swc: ExampleConsumerSWC.rIn[value]"

    @pytest.mark.parametrize(
        "clause",
        [
            {"field": "period", "equals": 0.01},
            {"field": "period", "exists": True},
            {"field": "period", "exists": False},
            {"field": "type", "equals": "init"},
        ],
        ids=("period-equals", "period-exists", "period-absent", "type-equals"),
    )
    def test_a_filter_at_a_multi_kind_path_answers_what_the_protocol_answers(
        self, tmp_path: Path, clause: dict[str, Any]
    ) -> None:
        """``runnables.events`` holds a timing event (with ``period``) and an init event (without one).

        A clause on a field only some member kinds declare is a selection, never
        a refusal, at the end of a path as at a layer.
        """
        model_root = _path_model_root(tmp_path)
        _with_disabled_modes(model_root)
        state = load_model_state(str(model_root))
        snapshot = load_snapshot(str(model_root))
        kernel = slice_layer(state, "swc", members="runnables.events", where=[Clause(**clause)])
        protocol = read_value(
            snapshot,
            address.Address(layer="swc"),
            form="index",
            members="runnables.events",
            where=[WhereClause(**clause)],
        )
        assert list(kernel.identities) == protocol["identities"]
        types = [row["member"]["type"] for row in kernel.identities]
        if clause.get("exists") is False or clause.get("equals") == "init":
            assert types == ["init"]
        else:
            assert types and set(types) == {"timing"}

    @pytest.mark.parametrize("members", ["operations", "data_elements"])
    def test_an_interface_stubs_member_names_are_rows_on_neither_surface(self, tmp_path: Path, members: str) -> None:
        """An interface stub's member names are skipped here as the protocol skips them.

        The stub declares the name as a list of member NAMES, a collection of another shape, so it is never a row with a
        ``null`` member."""
        model_root = _path_model_root(tmp_path)
        _with_an_interface_stub(model_root)
        state = load_model_state(str(model_root))
        rows = slice_layer(state, "interfaces", members=members).identities
        assert not {row["element"] for row in rows} & {"IOutside", "IOutsideServer"}
        assert all(row["member"] is not None for row in rows)
        protocol = read_value(
            load_snapshot(str(model_root)), address.Address(layer="interfaces"), form="index", members=members
        )
        assert list(rows) == protocol["identities"]

    def test_both_renderers_print_the_owner_chain(self, tmp_path: Path) -> None:
        state = load_model_state(str(_path_model_root(tmp_path)))
        result = slice_layer(state, "swc", members="runnables.writes", limit=1)
        text = format_query(result)
        assert text.splitlines()[0] == 'swc: ExampleSWC.ExampleRun.{"element": "value", "port": "pOut"}'
        assert "(members: runnables.writes; page: 1 of 3, truncated; next: after=" in text
        document = json.loads(format_query_json(result))
        assert document["schemaVersion"] == query.QUERY_SCHEMA_VERSION
        assert document["members"] == "runnables.writes"
        assert document["elements"] == [
            {"element": "ExampleSWC", "through": ["ExampleRun"], "member": {"port": "pOut", "element": "value"}}
        ]


class TestTheIdentityRowHelpers:
    """The enhanced-row branch's helpers, stated once for both surfaces.

    ``editing/read.py`` and :func:`query.answer_request` call the same four
    functions; the two-surface equality is ``test_cli_query.py``'s, and these pin
    each helper's own rule.
    """

    @staticmethod
    def _vocabulary() -> Any:
        from swcraft_tools.validator import DERIVED

        return DERIVED

    def test_a_name_applies_only_where_its_at_says(self) -> None:
        vocabulary = self._vocabulary()
        assert query.derived_refusal(vocabulary, ["connection_ends"], "connectors", None) is None
        assert query.derived_refusal(vocabulary, ["base_type"], "swc", "runnables.writes") is None
        assert query.derived_refusal(vocabulary, ["base_type"], "swc", "runnables.reads") is None
        unknown = query.derived_refusal(vocabulary, ["nope"], "swc", None)
        assert unknown is not None and unknown.kind == "unknown" and "`derived` names 'nope'" in unknown.message
        for name, layer, members in [
            ("connection_ends", "swc", None),
            ("connection_ends", "connectors", "from"),
            ("base_type", "swc", None),
            ("base_type", "swc", "runnables"),
            ("base_type", "connectors", "runnables.writes"),
        ]:
            refusal = query.derived_refusal(vocabulary, [name], layer, members)
            assert refusal is not None and refusal.kind == "not-applicable", (name, layer, members)

    def test_the_first_refused_name_is_the_one_named(self) -> None:
        refusal = query.derived_refusal(self._vocabulary(), ["connection_ends", "nope"], "connectors", None)
        assert refusal is not None and refusal.message.startswith("`derived` names 'nope'")

    def test_a_layer_identity_is_wrapped_and_a_member_row_copied(self) -> None:
        assert query.identity_rows(["A", "B"], sliced=False) == [{"element": "A"}, {"element": "B"}]
        member = {"element": "A", "through": ["Run"], "member": {"port": "p", "element": "e"}}
        rows = query.identity_rows([member], sliced=True)
        assert rows == [member] and rows[0] is not member

    def test_identical_rows_collapse_under_the_canonical_equality(self) -> None:
        rows = [{"element": "A", "derived": {"n": 1}}, {"element": "A", "derived": {"n": 1.0}}, {"element": "B"}]
        assert query.collapse_rows(rows) == [rows[0], rows[2]]
        assert query.collapse_rows([{"element": True}, {"element": 1}]) == [{"element": True}, {"element": 1}]

    def test_the_page_is_keyset_over_the_whole_row(self) -> None:
        rows = [{"element": "A"}, {"element": "B"}, {"element": "C"}]
        assert query.page_rows(rows, None) == (rows, None)
        window, page = query.page_rows(rows, 2)
        assert window == rows[:2]
        assert page == query.QueryPage(total=3, returned=2, truncated=True, next=rows[1])
        window, page = query.page_rows(rows, 2, rows[1])
        assert window == rows[2:]
        assert page == query.QueryPage(total=3, returned=1, truncated=True)
        assert query.page_rows(rows, 2, rows[2]) == ([], query.QueryPage(total=3, returned=0, truncated=True))
        with pytest.raises(query.RowCursorNotFound):
            query.page_rows(rows, 1, {"element": "Z"})
        with pytest.raises(ValueError):
            query.page_rows(rows, 0)

    def test_values_are_computed_then_collapsed_then_paged(self) -> None:
        state = state_with_layers()
        seen: list[Any] = []

        def derive(rows: Any, names: Any, given: Any) -> list[dict[str, Any]]:
            seen.append((list(rows), list(names), given))
            return [{**row, "derived": {"n": 1}} for row in rows for _ in range(2)]

        window, page = query.answer_rows(
            [{"element": "A"}, {"element": "B"}], ["n"], derive=derive, state=state, limit=1
        )
        assert seen == [([{"element": "A"}, {"element": "B"}], ["n"], state)]
        assert window == [{"element": "A", "derived": {"n": 1}}]
        assert page is not None and page.total == 2
        assert query.answer_rows([{"element": "A"}], [], derive=derive, state=state) == ([{"element": "A"}], None)

    def test_answer_request_answers_the_join_with_the_joined_reads_computed_values(self) -> None:
        from swcraft_tools.validator import derive_rows

        joined = query.parse_request(
            {
                "address": {"layer": "swc"},
                "form": "index",
                "join": [
                    {
                        "with": {"address": {"layer": "connectors"}, "derived": ["connection_ends"]},
                        "on": [{"left": "element", "right": "derived.connection_ends.requester.swc"}],
                        "as": "c",
                    }
                ],
            }
        )
        answered = query.answer_request(three_port_state(), joined, vocabulary=self._vocabulary(), derive=derive_rows)
        assert answered.is_rows and answered.join == joined.join
        assert answered.identities == (
            {
                "element": "BrakeConsumer",
                "c": {
                    "element": "Brake_link",
                    "derived": {
                        "connection_ends": {
                            "provider": {"swc": "BrakeController", "port": "pBrakeRequestAux"},
                            "requester": {"swc": "BrakeConsumer", "port": "pBrakeRequest"},
                        }
                    },
                },
            },
        )

    def test_a_rows_answer_is_its_own_document(self) -> None:
        result = query.Slice(
            layer="connectors",
            identity_field="name",
            identities=({"element": "C", "derived": {"n": "x"}},),
            derived=("n",),
        )
        document = json.loads(query.format_query_json(result))
        assert document["schemaVersion"] == query.QUERY_ROWS_SCHEMA_VERSION
        assert list(document) == ["schemaVersion", "layer", "identityField", "derived", "rows"]
        assert query.format_query(result) == '{"element":"C","derived":{"n":"x"}}\n\n(derived: n)\n'
        legacy = query.Slice(layer="connectors", identity_field="name", identities=("C",))
        assert json.loads(query.format_query_json(legacy))["schemaVersion"] == query.QUERY_SCHEMA_VERSION


class TestTheJoin:
    """The join's kernel statement, stated once for both surfaces.

    ``row_shape``, ``join_shape`` and ``join_rows`` are generic over rows and
    read no field; the two-surface equality is ``test_cli_query.py``'s and the
    protocol's matrix ``test_editing_read_members_derived.py``'s. These pin each helper's own
    rule.
    """

    WRITES = (query.RowStep("list", "field"), query.RowStep("list", "composite", ("port", "element")))

    @staticmethod
    def _vocabulary() -> Any:
        from swcraft_tools.validator import DERIVED

        return DERIVED

    def test_the_row_shape_follows_the_declarations(self) -> None:
        assert query.row_shape((), (), ()) == {"element": None}
        assert query.row_shape((query.RowStep("list", "field"),), (), ()) == {"element": None, "member": None}
        assert query.row_shape((query.RowStep("map", "whole_value"),), (), ()) == {"element": None, "key": None}
        assert query.row_shape(self.WRITES, ["base_type"], self._vocabulary()) == {
            "element": None,
            "through": {"0": None},
            "member": {"port": None, "element": None},
            "derived": {"base_type": {"implementation": None, "base": None}},
        }

    @pytest.mark.parametrize(
        "path",
        ["element", "through.0", "member.port", "member.element", "derived.base_type.base"],
    )
    def test_a_path_naming_one_value_is_accepted(self, path: str) -> None:
        left = query.row_shape(self.WRITES, ["base_type"], self._vocabulary())
        joined = query.join_shape(left, [(path, "element")], "other", {"element": None})
        assert joined["other"] == {"element": None}
        assert set(joined) == {"element", "through", "member", "derived", "other"}

    @pytest.mark.parametrize(
        "path",
        [
            "member",
            "through",
            "through.1",
            "through.0.name",
            "derived",
            "derived.base_type",
            "derived.nope",
            "key",
            "element.x",
            "member..port",
            "nope",
        ],
    )
    def test_a_path_naming_no_value_is_refused_on_either_side(self, path: str) -> None:
        shape = query.row_shape(self.WRITES, ["base_type"], self._vocabulary())
        with pytest.raises(query.JoinPathOutside, match="names no value of the row so far") as left:
            query.join_shape(shape, [(path, "element")], "a", {"element": None})
        assert (left.value.alias, left.value.side, left.value.path) == ("a", "left", path)
        with pytest.raises(query.JoinPathOutside, match="names no value of the joined read's row") as right:
            query.join_shape({"element": None}, [("element", path)], "a", shape)
        assert right.value.side == "right"
        assert isinstance(right.value, query.QueryError)

    def test_a_left_path_reaches_an_earlier_alias_and_prefix_sharing_aliases_are_two(self) -> None:
        first = query.join_shape({"element": None}, [("element", "element")], "reader", {"element": None})
        second = query.join_shape(first, [("reader.element", "element")], "reader2", {"element": None})
        assert set(second) == {"element", "reader", "reader2"}
        with pytest.raises(query.JoinPathOutside):
            query.join_shape(first, [("reader2.element", "element")], "reader3", {"element": None})

    def test_rows_match_in_outer_order_then_entry_order_and_a_non_match_is_dropped(self) -> None:
        outer = [{"element": "A"}, {"element": "B"}, {"element": "C"}]
        right = [
            {"element": "x", "derived": {"v": {"to": "B"}}},
            {"element": "y", "derived": {"v": {"to": "A"}}},
            {"element": "z", "derived": {"v": {"to": "B"}}},
        ]
        joined = query.join_rows(outer, [query.RowJoin(right, (("element", "derived.v.to"),), "j")])
        assert [(row["element"], row["j"]["element"]) for row in joined] == [("A", "y"), ("B", "x"), ("B", "z")]
        assert list(joined[0]) == ["element", "j"]

    def test_two_entries_compose_and_identical_rows_collapse_once_before_the_page(self) -> None:
        outer = [{"element": "A"}, {"element": "A"}]
        first = [{"element": "c1", "derived": {"e": {"p": "A", "r": "R"}}}]
        second = [{"element": "R", "member": "m1"}, {"element": "R", "member": "m2"}, {"element": "S", "member": "m3"}]
        joins = [
            query.RowJoin(first, (("element", "derived.e.p"),), "c"),
            query.RowJoin(second, (("c.derived.e.r", "element"),), "reader"),
        ]
        joined = query.join_rows(outer, joins)
        assert [row["reader"]["member"] for row in joined] == ["m1", "m2", "m1", "m2"]
        window, page = query.answer_rows(outer, [], derive=lambda *_: [], state=state_with_layers(), joins=joins)
        assert [row["reader"]["member"] for row in window] == ["m1", "m2"] and page is None

    @staticmethod
    def _counted(outer: Any, joins: Any) -> tuple[list[Any], list[query.JoinProduct]]:
        """The joined rows and every product the bound was handed, admitting each."""
        seen: list[query.JoinProduct] = []
        return query.join_rows(outer, joins, bound=seen.append), seen

    def test_one_entry_is_counted_exactly_before_it_is_built(self) -> None:
        """``sum(n_outer(key) * n_joined(key))`` over shared keys: 2 × 2 on ``A``, 1 × 1 on ``B``, ``C`` unmatched."""
        outer = [{"element": "A", "member": 1}, {"element": "A", "member": 2}, {"element": "B"}, {"element": "C"}]
        right = [{"element": "A", "member": 3}, {"element": "A", "member": 4}, {"element": "B"}, {"element": "D"}]
        joined, [product] = self._counted(outer, [query.RowJoin(right, (("element", "element"),), "j")])
        assert (product.position, product.alias, product.rows, product.built) == (0, "j", 5, 5)
        assert product.rows == len(joined)
        assert sorted((len(lefts), len(rights)) for lefts, rights in product.groups) == [(1, 1), (2, 2)]

    def test_a_fan_out_counts_every_pair(self) -> None:
        outer = [{"element": f"o{number}", "member": "k"} for number in range(30)]
        right = [{"element": f"r{number}", "member": "k"} for number in range(40)]
        joined, [product] = self._counted(outer, [query.RowJoin(right, (("member", "member"),), "j")])
        assert product.rows == len(joined) == 1_200

    def test_two_entries_are_counted_entry_by_entry_over_the_rows_the_last_one_built(self) -> None:
        """Entry 2's outer side is entry 1's product, so its count reads the rows entry 1 built."""
        outer = [{"element": "A"}, {"element": "B"}]
        first = [
            {"element": "c1", "derived": {"e": {"p": "A", "r": "R"}}},
            {"element": "c2", "derived": {"e": {"p": "A", "r": "S"}}},
            {"element": "c3", "derived": {"e": {"p": "B", "r": "R"}}},
        ]
        second = [{"element": "R", "member": "m1"}, {"element": "R", "member": "m2"}, {"element": "T", "member": "m3"}]
        joins = [
            query.RowJoin(first, (("element", "derived.e.p"),), "c"),
            query.RowJoin(second, (("c.derived.e.r", "element"),), "reader"),
        ]
        joined, products = self._counted(outer, joins)
        assert [(product.alias, product.rows) for product in products] == [("c", 3), ("reader", 4)]
        assert [product.built for product in products] == [3, 7], "the whole join's work so far, cumulative"
        assert len(joined) == 4

    def test_a_null_key_is_on_neither_side_of_the_count(self) -> None:
        outer = [{"element": "A", "member": None}, {"element": "B", "member": "k"}, {"element": "C"}]
        right = [{"element": "X", "member": None}, {"element": "Y", "member": "k"}, {"element": "Z"}]
        joined, [product] = self._counted(outer, [query.RowJoin(right, (("member", "member"),), "j")])
        assert product.rows == len(joined) == 1
        assert [(len(lefts), len(rights)) for lefts, rights in product.groups] == [(1, 1)]

    def test_a_refusing_bound_stops_the_entry_before_a_row_is_built(self) -> None:
        """The bound raises before the entry's product exists; nothing quadratic ran first."""

        class Refused(Exception):
            pass

        def refuse(product: query.JoinProduct) -> None:
            raise Refused(product.rows)

        outer = [{"element": "o", "member": "k"}] * 1_000
        right = [{"element": f"r{number}", "member": "k"} for number in range(1_000)]
        with pytest.raises(Refused) as refused:
            query.join_rows(outer, [query.RowJoin(right, (("member", "member"),), "j")], bound=refuse)
        assert refused.value.args == (1_000_000,)

    def test_the_count_is_the_answers_row_count_because_the_outer_rows_collapse_first(self) -> None:
        """Two identical outer rows are one before the join, so the product counted is the product answered."""
        outer = [{"element": "A"}, {"element": "A"}, {"element": "B"}]
        right = [{"element": "A", "member": 1}, {"element": "A", "member": 2}, {"element": "B", "member": 3}]
        seen: list[query.JoinProduct] = []
        window, page = query.answer_rows(
            outer,
            [],
            derive=lambda *_: [],
            state=state_with_layers(),
            joins=[query.RowJoin(right, (("element", "element"),), "j")],
            bound=seen.append,
        )
        assert [product.rows for product in seen] == [len(window)] == [3]
        assert page is None

    def test_a_join_on_a_through_step_indexes_the_list(self) -> None:
        outer = [
            {"element": "A", "through": ["Run1"], "member": "p"},
            {"element": "A", "through": ["Run2"], "member": "p"},
        ]
        right = [{"element": "T", "member": "Run2"}, {"element": "U", "member": "Run3"}]
        joined = query.join_rows(outer, [query.RowJoin(right, (("through.0", "member"),), "task")])
        assert joined == [{"element": "A", "through": ["Run2"], "member": "p", "task": right[0]}]

    def test_a_null_matches_nothing_on_either_side(self) -> None:
        outer = [
            {"element": "A", "derived": {"t": {"base": None}}},
            {"element": "B", "derived": {"t": {"base": "uint8"}}},
            {"element": "C"},
        ]
        right = [
            {"element": "X", "derived": {"t": {"base": None}}},
            {"element": "Y", "derived": {"t": {"base": "uint8"}}},
            {"element": "Z"},
        ]
        joined = query.join_rows(outer, [query.RowJoin(right, (("derived.t.base", "derived.t.base"),), "j")])
        assert [(row["element"], row["j"]["element"]) for row in joined] == [("B", "Y")]
        two_paths = query.join_rows(
            [{"element": "A", "member": None}],
            [query.RowJoin([{"element": "A", "member": None}], (("element", "element"), ("member", "member")), "j")],
        )
        assert two_paths == []

    def test_equality_is_values_equal_and_a_whole_key_must_match(self) -> None:
        outer = [{"element": "A", "member": {"port": "p", "element": 1}}]
        right = [
            {"element": "B", "member": {"port": "p", "element": 1.0}},
            {"element": "C", "member": {"port": "p", "element": True}},
        ]
        joined = query.join_rows(
            outer,
            [query.RowJoin(right, (("member.port", "member.port"), ("member.element", "member.element")), "j")],
        )
        assert [row["j"]["element"] for row in joined] == ["B"]

    def test_a_joined_reads_values_are_computed_by_the_outer_reads_rule_before_matching(self) -> None:
        state = state_with_layers()

        def derive(rows: Any, names: Any, _state: Any) -> list[dict[str, Any]]:
            return [{**row, "derived": {name: row["element"].lower() for name in names}} for row in rows]

        right = query.computed_rows([{"element": "A"}, {"element": "B"}], ["low"], derive=derive, state=state)
        assert query.computed_rows(right, [], derive=derive, state=state) == right
        window, page = query.answer_rows(
            [{"element": "a"}, {"element": "b"}],
            [],
            derive=derive,
            state=state,
            joins=[query.RowJoin(right, (("element", "derived.low"),), "j")],
            limit=1,
        )
        assert window == [{"element": "a", "j": {"element": "A", "derived": {"low": "a"}}}]
        assert page is not None and page.total == 2 and page.next == window[0]

    @staticmethod
    def _shaped_paths() -> list[tuple[str, str]]:
        """Every declared collection path, and every path the computed-value vocabulary's ``at`` names."""
        from swcraft_tools.validator import DERIVED

        named = [(entry.at["layer"], path) for entry in DERIVED for path in entry.at.get("members", ())]
        return sorted({*_declared_paths(), *named})

    def test_both_surfaces_read_one_row_shape_off_the_declarations(self) -> None:
        """``query.answer._row_steps`` (``CollectionFacts``) agrees with ``editing.read``'s (``CollectionDescriptor``).

        Each surface reads a step's container and identity rule off its own
        descriptor vocabulary, so a spelling drift in either would publish
        ``member`` on one surface where the other publishes ``key``. What it
        does not reach: a path no declaration names, which both refuse.
        """
        from swcraft_tools.editing.read import _row_steps as protocol_row_steps

        registry = current_registry()
        editing_registry = reg.or_current(None)
        paths = self._shaped_paths()
        assert any(len(members.split(".")) > 1 for _layer, members in paths)
        for layer, members in paths:
            kernel = query_answer._row_steps(registry.layer(layer), members, registry)
            protocol = protocol_row_steps(
                members,
                address.Address(layer=layer),
                layer=editing_registry.layer(layer),
                registry=editing_registry,
            )
            assert kernel == protocol, (layer, members)

    def test_a_bad_path_is_refused_on_an_empty_model(self) -> None:
        request = query.parse_request(
            {
                "address": {"layer": "swc"},
                "form": "index",
                "members": "runnables.writes",
                "join": [
                    {
                        "with": {"address": {"layer": "connectors"}, "derived": ["connection_ends"]},
                        "on": [{"left": "member", "right": "derived.connection_ends.provider.port"}],
                        "as": "connection",
                    }
                ],
            }
        )
        with pytest.raises(query.JoinPathOutside, match="join 'connection': `left` path 'member'"):
            query.answer_request(state_with_layers(), request, vocabulary=self._vocabulary(), derive=lambda *_: [])

    def test_a_joined_reads_own_refusal_names_its_alias(self) -> None:
        request = query.parse_request(
            {
                "address": {"layer": "swc"},
                "form": "index",
                "join": [
                    {
                        "with": {"address": {"layer": "swc"}, "members": "runnables.bogus"},
                        "on": [{"left": "element", "right": "element"}],
                        "as": "reader",
                    }
                ],
            }
        )
        with pytest.raises(query.QueryError, match="^join 'reader': `members` 'runnables.bogus'"):
            query.answer_request(state_with_layers(), request, vocabulary=self._vocabulary(), derive=lambda *_: [])
