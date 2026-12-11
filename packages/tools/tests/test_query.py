"""The model query engine: two maps, two walks, two orders.

``swcraft_tools.query`` resolves the declared topology; ``impact.py`` renders over it. This suite
holds that:

- the **reverse** direction is the map ``impact`` publishes, and the proof is byte identity of
  ``format_impact`` on names the frozen oracle in ``fixtures/recorded_oracles/impact_edges.json`` does
  **not** carry — ``Speed`` and ``float32``, whose dependent sets span more than one layer *and* run
  through the diamond ``Speed -> {SpeedSensor, SpeedControl} -> Task_10ms``. The oracle's own names
  (``SpeedSensor``, ``Shared``, ``RAM0``, ``CORE0``) traverse no diamond, so the texts here are what
  pins the walk on it;
- the **forward** direction is the same edges read the other way rather than a second traversal;
- the two walks are pinned **separately**: from ``Speed``, the transitive walk reaches ``Task_10ms``
  through ``SpeedSensor`` and the bounded walk through ``SpeedControl``, so the two answers differ in
  a rendered *detail* and not only in order. A rewrite of one walk into the other cannot pass both.

**What this suite does not reach.** A baseline of ``swcraft impact`` on real tool exports: nothing
in this checkout can assert one. Which fields the contract *declares* an edge on — that is
``packages/tools/tests/test_model_relations.py``'s both-ways gate over ``_EDGE_DETAILS``, and a field
the contract declares no edge on is invisible to both suites alike. The identity-key uniqueness
refusal, which is ``differ.build_key_map``'s and is covered by ``test_impact.py``. And it pins the
bounded walk's order only as *this* graph walked from *this* start: neither walk promises a minimal
hop count, so no test here asserts one.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from impact_record_support import restore_requirement_rows
from query_states import RECORDED_ORACLES_ROOT, load_wide_state, state_with_layers, three_port_state
from swcraft_tools import impact, query
from swcraft_tools.impact import build_reference_graph, format_impact, impact_of
from swcraft_tools.model_registry import current_registry
from swcraft_tools.model_state import ModelState
from swcraft_tools.query import (
    Dependent,
    EdgeDetail,
    ElementRef,
    build_graphs,
    dependencies,
    dependents,
    format_query_json,
    format_related,
    format_related_json,
    slice_layer,
)
from swcraft_tools.query import edges as query_edges
from swcraft_tools.query import formatting as query_formatting
from swcraft_tools.schema import (
    ApplicationDataType,
    BaseDataType,
    Composition,
    CompositionMember,
    CompositionPort,
    Connector,
    Conversion,
    Core,
    DataElement,
    DataTypeMap,
    MappingSet,
    Memory,
    Partition,
    Port,
    Processor,
    RecordDataType,
    RecordField,
    Requirement,
    Runnable,
    Sequence,
    SequenceStep,
    SRInterface,
    SWComponent,
    Task,
    TaskRunnableRef,
    ValueDataType,
    ValueRange,
)
from swcraft_tools.snapshot import ModelSnapshot, load_snapshot

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def wide_state() -> ModelState:
    """The impact fixture, loaded once per module by :func:`query_states.load_wide_state`."""
    return load_wide_state()


@pytest.fixture(scope="module")
def wide_snapshot(wide_state: ModelState) -> ModelSnapshot:
    """The same model behind ``impact.py``'s ``ModelSnapshot`` surface, loaded once for both."""
    return ModelSnapshot.from_state(wide_state)


@pytest.fixture(scope="module")
def frozen_oracle() -> dict[str, Any]:
    """``impact_edges.json``, read and never written: the recorded oracle."""
    return json.loads((RECORDED_ORACLES_ROOT / "impact_edges.json").read_text(encoding="utf-8"))


def _rows(result: dict[str, list[Dependent]]) -> dict[str, list[tuple[str, str, str]]]:
    """A result as plain tuples, so a mismatch reads as a diff and not as reprs."""
    return {layer: [(d.ref.layer, d.ref.name, d.detail) for d in deps] for layer, deps in result.items()}


#: ``format_impact`` on the two diamond-traversing names of the wide fixture, recorded from the
#: traversal. They are literals rather than a regenerated file for the reason ``impact_edges.json``
#: is: a recorded oracle that a later run can rewrite proves nothing about the run that rewrote it.
#: An edit is made only when the model or a rendered detail moves, never the traversal: the
#: comparison is run first, and only the lines the moved model or detail explains change.
_FROZEN_DIAMOND_REPORTS: dict[str, str] = {
    "Speed": (
        "Impact of 'Speed':\n"
        "\n"
        "implementation_type:\n"
        "  interface ISpeed\n"
        "  implementation_type SpeedRef\n"
        "  mapping_set SpeedMapping\n"
        "  swc SpeedControl (via port rIn)\n"
        "  swc SpeedSensor (via port pOut)\n"
        "  composition Powertrain (via port pSpeedOut; members sensor, control)\n"
        "  connector Diag_to_Powertrain (via port Powertrain.rDiagIn)\n"
        "  connector Sensor_to_Control (via ports SpeedSensor.pOut, SpeedControl.rIn)\n"
        "  composition VehicleTop (member powertrain)\n"
        "  task Task_10ms (runnables SpeedSensor_Run, SpeedControl_Run)\n"
        "  requirement REQ_SPEED_001\n"
        "  sequence speed_cycle (steps: SpeedSensor_Run, SpeedControl_Run)"
    ),
    "float32_base": (
        "Impact of 'float32_base':\n"
        "\n"
        "base_type:\n"
        "  implementation_type Speed\n"
        "  implementation_type float32\n"
        "  interface ISpeed\n"
        "  implementation_type SpeedRef\n"
        "  mapping_set SpeedMapping\n"
        "  swc SpeedControl (via port rIn)\n"
        "  swc SpeedSensor (via port pOut)\n"
        "  composition Powertrain (via port pSpeedOut; members sensor, control)\n"
        "  connector Diag_to_Powertrain (via port Powertrain.rDiagIn)\n"
        "  connector Sensor_to_Control (via ports SpeedSensor.pOut, SpeedControl.rIn)\n"
        "  composition VehicleTop (member powertrain)\n"
        "  task Task_10ms (runnables SpeedSensor_Run, SpeedControl_Run)\n"
        "  requirement REQ_SPEED_001\n"
        "  sequence speed_cycle (steps: SpeedSensor_Run, SpeedControl_Run)"
    ),
}


# ---------------------------------------------------------------------------
# One pass, two maps
# ---------------------------------------------------------------------------


def test_the_two_maps_hold_exactly_the_same_edges(wide_state) -> None:
    """The forward map and the reverse map hold the same ``(referenced, dependent)`` pairs.

    ``build_graphs`` writes both directions from one resolved triple; a second resolution pass for
    the forward direction could differ here unnoticed, because no rendered surface prints the forward
    map.
    """
    graphs = build_graphs(wide_state)
    reverse_pairs = {(node, reached) for node, edges in graphs.reverse.items() for reached in edges}
    forward_pairs = {(reached, node) for node, edges in graphs.forward.items() for reached in edges}
    assert reverse_pairs == forward_pairs
    assert reverse_pairs, "the fixture resolved no edges at all"


def test_the_two_maps_agree_on_every_edges_detail(wide_state) -> None:
    """The detail names the EDGE, not the end it is read from: ``via port pOut`` both ways."""
    graphs = build_graphs(wide_state)
    # Non-vacuity here rather than only in the neighbouring test: a map that
    # came back empty would satisfy every comparison below by making none.
    assert graphs.reverse and any(detail for edges in graphs.reverse.values() for detail in edges.values())
    for node, edges in graphs.reverse.items():
        for reached, detail in edges.items():
            assert graphs.forward[reached][node] == detail, (node, reached)


def test_build_reference_graph_is_the_reverse_map(wide_state, wide_snapshot, frozen_oracle) -> None:
    """The published name and the engine's map are one object, not two builds."""
    graphs = build_graphs(wide_state)
    assert build_reference_graph(wide_snapshot) == graphs.reverse
    assert [
        {
            "layer": node.layer,
            "name": node.name,
            "dependents": [
                {
                    "layer": r.layer,
                    "name": r.name,
                    "detail": query_edges._render_details(d),
                    "details": [query_formatting._detail_json(detail) for detail in d],
                }
                for r, d in edges.items()
            ],
        }
        for node, edges in graphs.reverse.items()
    ] == _relabel_base_types(
        frozen_oracle["graph"],
        {element.name for element in wide_state["base_types"]},
        {element.name for element in wide_state["application_types"]},
    )


def _relabel_base_types(value: Any, base_names: set[str], application_names: set[str]) -> Any:
    """The frozen oracle with each ``data_type`` row under its layer's token.

    A base type becomes ``base_type``, an application type ``application_type`` and every other such
    row ``implementation_type``; every edge, detail and position is still the recorded one.
    """
    if isinstance(value, list):
        return [_relabel_base_types(item, base_names, application_names) for item in value]
    if isinstance(value, dict):
        relabelled = {key: _relabel_base_types(item, base_names, application_names) for key, item in value.items()}
        if relabelled.get("layer") == "data_type" and relabelled.get("name") in base_names:
            relabelled["layer"] = "base_type"
        if relabelled.get("layer") == "data_type" and relabelled.get("name") in application_names:
            relabelled["layer"] = "application_type"
        if relabelled.get("layer") == "data_type":
            relabelled["layer"] = "implementation_type"
        return relabelled
    return value


def test_an_unknown_direction_is_refused_and_names_both(wide_state) -> None:
    """A closed two-value vocabulary refuses rather than defaulting."""
    graphs = build_graphs(wide_state)
    with pytest.raises(ValueError) as excinfo:
        graphs.direction("dependants")
    message = str(excinfo.value)
    assert "dependants" in message
    assert "dependents" in message and "dependencies" in message


# ---------------------------------------------------------------------------
# The reverse direction: unchanged, and byte-identical where it is rendered
# ---------------------------------------------------------------------------


def test_dependents_reproduces_the_recorded_pre_restructure_rows(wide_state, frozen_oracle) -> None:
    """``dependents`` answers the rows ``impact_edges.json`` recorded, row for row.

    Compared against the **recorded values**, not a live ``impact_of`` call: ``impact_of`` delegates
    to ``query.related`` over the same ``ModelState``, so that comparison would be one call written
    twice; the oracle file, read and never written, is the only thing here that can disagree. What
    it does **not** reach: names other than the oracle's four; the names that traverse the
    diamond are pinned by ``format_impact``'s bytes below.
    """
    for name, expected in frozen_oracle["impact_of"].items():
        recorded = {
            layer: [(row["layer"], row["name"], row["detail"]) for row in rows] for layer, rows in expected.items()
        }
        assert _rows(dependents(wide_state, name)) == recorded, name


def test_impact_of_is_dependents_at_the_default_depth(wide_state, wide_snapshot, frozen_oracle) -> None:
    """The adapter's surface answers what the engine answers.

    Deliberately weaker than the test above: both sides read the same ``ModelState``, so the claim is
    only that the two *surfaces* agree.
    """
    for name in frozen_oracle["impact_of"]:
        assert _rows(dependents(wide_state, name)) == _rows(impact_of(wide_snapshot, name)), name


@pytest.mark.parametrize("name", sorted(_FROZEN_DIAMOND_REPORTS))
def test_format_impact_is_byte_identical_through_the_diamond(wide_snapshot, name) -> None:
    """The widened byte oracle: the names the frozen fixture file does not carry.

    Both walk the diamond, and ``float32_base`` walks it one hop further out through the ``base`` of
    the value type ``Speed``. A reordering of the transitive walk changes these bytes.
    """
    # The `requirement REQ_SPEED_001` row left both reports when the link moved into the element;
    # the record keeps it, so it is restored where it stood and its absence asserted.
    result = restore_requirement_rows(impact_of(wide_snapshot, name), _IMPACT_MODEL_ROOT, name)
    assert format_impact(name, result) == _FROZEN_DIAMOND_REPORTS[name]


def test_the_transitive_walk_marks_visited_at_push(wide_state) -> None:
    """One entry per reached element, carrying the details of every edge that reached it.

    ``Task_10ms`` is reachable from ``Speed`` through both ``SpeedSensor`` and ``SpeedControl``;
    visited-at-push is why it appears once, and the LIFO order is why the sensor's detail comes first.
    The control component's edge, met second, adds its detail to the row.
    """
    rows = _rows(dependents(wide_state, "Speed"))["implementation_type"]
    tasks = [row for row in rows if row[0] == "task"]
    assert tasks == [("task", "Task_10ms", "runnables SpeedSensor_Run, SpeedControl_Run")]


# ---------------------------------------------------------------------------
# The physical view, and the layer that pairs it
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def physics_state() -> ModelState:
    """The smallest model that carries the three mapping edges at once.

    Hand-built rather than added to ``impact_model/``: a mapping set the ``Speed`` walk reaches would
    move the hand-written level-by-level order pins out of ``Speed``. The shape is one signal, twice:
    ``Speed_Kph`` is the physical view, ``float32`` the implementation type that stores it,
    ``PhysicalMapping`` the pair, and ``SpeedSensor`` both names the set and carries the port whose
    interface types an element by the physical view.
    """
    return ModelSnapshot(
        compositions=[],
        swcs=[
            SWComponent(
                name="SpeedSensor",
                type="application",
                ports=[Port(name="pOut", direction="provide", interface="ISpeed")],
                data_type_mappings=["PhysicalMapping"],
            )
        ],
        interfaces=[
            SRInterface(
                name="ISpeed",
                kind="sender_receiver",
                data_elements=[DataElement(name="value", application_type="Speed_Kph")],
            )
        ],
        implementation_types=[
            ValueDataType(name="float32", kind="value_type", base="float32_base"),
        ],
        connectors=[],
        requirements=[],
        tasks=[],
        sequences=[],
        hardware=[],
        mapping_sets=[
            MappingSet(
                name="PhysicalMapping",
                maps=[DataTypeMap(application="Speed_Kph", implementation="float32")],
            )
        ],
        base_types=[
            BaseDataType(
                name="float32_base", kind="base_type", size=32, encoding="IEEE754", native_declaration="float"
            ),
        ],
        application_types=[
            ApplicationDataType(
                name="Speed_Kph",
                kind="application_type",
                unit="kph",
                conversion=Conversion(factor=0.1, offset=0.0),
                range=ValueRange(min=0.0, max=300.0),
            ),
        ],
        # The three layers of the forms a type names, empty.
        units=[],
        compu_methods=[],
        data_constraints=[],
    ).state


class TestTheWalkReachesThroughTheMappingLayer:
    """The three mapping edges, walked rather than only declared.

    What this class does **not** reach: the ``conversion``, the ``unit`` and the ``range`` of an
    application type are fields of one element and draw no edge, so no walk reports them — they reach
    a reader through ``read``, ``query``'s layer slice and ``diff``, and the address each takes is
    pinned in ``test_editing_delta.py``.
    """

    def test_impact_of_the_physical_view_names_the_set_the_component_and_the_port(self, physics_state) -> None:
        """The physical view's report, as the bytes the CLI prints.

        Three edges in one report: ``field:interfaces.data_element.application_type`` reaches
        the interface, ``field:mapping_sets.map.application`` the set, and
        ``field:swc.port.interface`` the component — which
        ``field:swc.swc.data_type_mappings`` reaches a second time, adding no
        detail, so the row keeps the port it was first reached with.
        """
        snapshot = ModelSnapshot.from_state(physics_state)
        assert format_impact("Speed_Kph", impact_of(snapshot, "Speed_Kph")) == (
            "Impact of 'Speed_Kph':\n"
            "\n"
            "application_type:\n"
            "  interface ISpeed\n"
            "  mapping_set PhysicalMapping\n"
            "  swc SpeedSensor (via port pOut)"
        )

    def test_the_implementation_side_reaches_the_component_through_the_set_alone(self, physics_state) -> None:
        """The discriminating case: ``float32`` names no interface.

        It is reached by ``field:mapping_sets.map.implementation`` and by nothing
        else, so the component's row carries **no** detail — which is what says
        the port detail above came from the port edge and not from the set.
        """
        snapshot = ModelSnapshot.from_state(physics_state)
        assert format_impact("float32", impact_of(snapshot, "float32")) == (
            "Impact of 'float32':\n\nimplementation_type:\n  mapping_set PhysicalMapping\n  swc SpeedSensor"
        )

    def test_the_set_itself_names_every_component_that_maps_with_it(self, physics_state) -> None:
        assert _rows(dependents(physics_state, "PhysicalMapping")) == {"mapping_set": [("swc", "SpeedSensor", "")]}

    def test_the_component_depends_on_the_set_and_on_both_sides_of_its_pairs(self, physics_state) -> None:
        """The forward direction: a component's closure now carries the physics.

        ``Speed_Kph`` is reached twice over — through the interface its port names
        and through the set the component maps with — and appears once.
        """
        reached = {(row[0], row[1]) for row in _rows(dependencies(physics_state, "SpeedSensor"))["swc"]}
        assert {
            ("mapping_set", "PhysicalMapping"),
            ("application_type", "Speed_Kph"),
            ("implementation_type", "float32"),
        } <= reached

    def test_the_walk_document_says_what_the_report_says(self, physics_state) -> None:
        """``query --dependents --format json`` over the new layer says what the report says.

        Row for row and in order, the rendered ``detail`` and the structured ``details`` agreeing: the
        check ``TestTheRecordedReportsMoveOnlyWhereTheLogSays`` runs over the recorded models.
        """
        document = json.loads(
            format_related_json("Speed_Kph", query.related(physics_state, "Speed_Kph", "dependents", None))
        )
        assert document["schemaVersion"] == 3
        (rows,) = document["matched"].values()
        snapshot = ModelSnapshot.from_state(physics_state)
        lines = format_impact("Speed_Kph", impact_of(snapshot, "Speed_Kph")).split("\n")[3:]
        assert [_report_line(row) for row in rows] == lines


# ---------------------------------------------------------------------------
# The forward direction
# ---------------------------------------------------------------------------


def test_the_forward_direction_walks_port_interface(wide_state) -> None:
    """The forward case: an SWC depends on the interfaces its ports name."""
    rows = _rows(dependencies(wide_state, "SpeedControl", depth=1))["swc"]
    assert rows[:2] == [
        ("interface", "ISpeed", "via port rIn"),
        ("interface", "IDiagnostics", "via port rDiag"),
    ]


def test_the_forward_direction_is_transitive(wide_state) -> None:
    """``SpeedControl -> ISpeed -> Speed -> float32_base``, in one unbounded call."""
    reached = {(row[0], row[1]) for row in _rows(dependencies(wide_state, "SpeedControl"))["swc"]}
    assert ("interface", "ISpeed") in reached
    assert ("implementation_type", "Speed") in reached
    assert ("base_type", "float32_base") in reached
    # And nothing that only DEPENDS on SpeedControl comes back.
    assert ("task", "Task_10ms") not in reached
    assert ("connector", "Sensor_to_Control") not in reached


def test_the_forward_direction_keeps_a_dangling_reference_visible(wide_state) -> None:
    """``ScratchPad`` is a memory budget key no memory answers to, and it is a node.

    Unchanged policy, asserted in the new direction: the traversal reports what
    the element *says*; the finding belongs to ``check_hardware_topology``.
    """
    rows = _rows(dependencies(wide_state, "SpeedSensor", depth=1))["swc"]
    assert ("hardware", "ScratchPad", "memory budget 512 bytes") in rows


def test_the_two_directions_are_not_each_others_answer(wide_state) -> None:
    """The mirror is of the EDGES, not of the result sets."""
    forward = _rows(dependencies(wide_state, "Task_10ms"))["task"]
    reverse = _rows(dependents(wide_state, "Task_10ms"))["task"]
    assert ("swc", "SpeedSensor", "runnable SpeedSensor_Run") in forward
    assert ("sequence", "speed_cycle", "") in reverse
    assert {row[1] for row in forward} & {row[1] for row in reverse} == set()


# ---------------------------------------------------------------------------
# The two walks and their two orders
# ---------------------------------------------------------------------------


def test_the_bounded_walk_is_breadth_first_level_order(wide_state) -> None:
    """``depth`` 1, 2 and 3 out from ``Speed``, pinned level by level.

    Each level extends the previous one — a bounded walk that reordered what it
    had already reported would fail the prefix assertions — and within a level
    the order is the frontier's, each node's edges in insertion order.
    """
    # The two composites name the PHYSICAL view (`SpeedPhys`), not `Speed`, so `Speed`'s one-hop
    # neighbourhood holds the mapping set that pairs the two. A mapping set's edge renders no detail:
    # a map is a composite member naming a type, which renders none.
    level_1 = [
        ("interface", "ISpeed", ""),
        ("implementation_type", "SpeedRef", ""),
        ("mapping_set", "SpeedMapping", ""),
    ]
    level_2 = level_1 + [
        ("swc", "SpeedControl", "via port rIn"),
        ("swc", "SpeedSensor", "via port pOut"),
        # A composition's boundary port names an interface exactly as a component's does, so
        # `Powertrain` is one hop from `ISpeed`.
        ("composition", "Powertrain", "via port pSpeedOut"),
    ]
    level_3_rows = [
        ("task", "Task_10ms", "runnables SpeedControl_Run, SpeedSensor_Run"),
        # A connector names, owner first, the endpoint of every level-2 component that reaches it.
        ("connector", "Sensor_to_Control", "via ports SpeedControl.rIn, SpeedSensor.pOut"),
        # No requirement row: the components name the requirement they satisfy, so it is what they
        # depend on, not their dependent.
        ("sequence", "speed_cycle", "steps: SpeedControl_Run, SpeedSensor_Run"),
        ("connector", "Diag_to_Powertrain", "via port Powertrain.rDiagIn"),
        ("composition", "VehicleTop", "member powertrain"),
    ]
    # Level 2's rows are not re-ordered by level 3 — but a row can GAIN details
    # from an edge between two elements of level 2: `Powertrain` places both
    # components, which a depth-3 walk expands and a depth-2 walk does not.
    level_3 = (
        level_2[:-1] + [("composition", "Powertrain", "via port pSpeedOut; members control, sensor")] + level_3_rows
    )
    assert _rows(dependents(wide_state, "Speed", depth=1))["implementation_type"] == level_1
    assert _rows(dependents(wide_state, "Speed", depth=2))["implementation_type"] == level_2
    assert _rows(dependents(wide_state, "Speed", depth=3))["implementation_type"] == level_3


def test_the_two_walks_differ_in_order_and_in_detail(wide_state) -> None:
    """The discriminating case: ``Task_10ms`` is three hops from ``Speed`` along two paths.

    The transitive walk reaches it through ``SpeedSensor`` first and the bounded walk through
    ``SpeedControl`` first; both rows carry both runnables in the order each walk met them, so serving
    ``depth: null`` with the bounded walk fails on a rendered string, not only on the sequence.
    """
    transitive = _rows(dependents(wide_state, "Speed"))["implementation_type"]
    bounded = _rows(dependents(wide_state, "Speed", depth=9))["implementation_type"]
    assert {row[:2] for row in transitive} == {row[:2] for row in bounded}
    assert transitive != bounded
    assert ("task", "Task_10ms", "runnables SpeedSensor_Run, SpeedControl_Run") in transitive
    assert ("task", "Task_10ms", "runnables SpeedControl_Run, SpeedSensor_Run") in bounded


def test_a_depth_beyond_the_graph_reaches_the_same_set_as_the_unbounded_walk(wide_state) -> None:
    """The bounded walk saturates; only the order and the details differ."""
    saturated = {row[:2] for row in _rows(dependents(wide_state, "Speed", depth=99))["implementation_type"]}
    unbounded = {row[:2] for row in _rows(dependents(wide_state, "Speed"))["implementation_type"]}
    assert saturated == unbounded


@pytest.mark.parametrize("depth", [0, -1])
@pytest.mark.parametrize("walk", [dependents, dependencies])
def test_a_depth_below_one_is_refused_in_both_directions(wide_state, walk, depth) -> None:
    """``depth: 0`` is not "no walk"; it is a question the vocabulary does not have.

    ``None`` is the transitive walk and ``1`` is the first level, so ``0`` can only be a caller's
    mistake, refused with the accepted values named.
    """
    with pytest.raises(ValueError) as excinfo:
        walk(wide_state, "Speed", depth=depth)
    assert str(depth) in str(excinfo.value)


@pytest.mark.parametrize("depth", [0, -1])
@pytest.mark.parametrize("walk", [dependents, dependencies])
def test_a_depth_below_one_is_refused_even_when_the_name_matches_nothing(wide_state, walk, depth) -> None:
    """An invalid argument is a property of the REQUEST, not of the model.

    Guards a defect where the check ran once per matched element, so a name no layer carries
    validated nothing and answered "not found" for a depth no walk could have run.
    """
    with pytest.raises(ValueError) as excinfo:
        walk(wide_state, "NoSuchElementAnywhere", depth=depth)
    assert "depth must be at least 1" in str(excinfo.value)
    assert str(depth) in str(excinfo.value)


@pytest.mark.parametrize("depth", [True, False, 1.0, 2.5, "1"])
@pytest.mark.parametrize("walk", [dependents, dependencies])
def test_a_depth_that_is_not_a_whole_number_is_refused_rather_than_walked(wide_state, walk, depth) -> None:
    """``depth < 1`` is not the whole guard: a bool, a float and a string are refused before any match.

    ``True`` is an ``int`` of value 1 and would walk one hop the caller never asked for; ``1.0`` and
    ``2.5`` would escape ``range()`` as a ``TypeError``; ``"1"`` fails the comparison itself.
    """
    with pytest.raises(ValueError, match="whole number or None"):
        walk(wide_state, "Speed", depth=depth)


@pytest.mark.parametrize("walk", [dependents, dependencies])
def test_a_name_that_matches_nothing_is_an_empty_answer_at_a_legal_depth(wide_state, walk) -> None:
    """The other half: refusing an invalid depth did not turn a miss into an error."""
    assert walk(wide_state, "NoSuchElementAnywhere") == {}
    assert walk(wide_state, "NoSuchElementAnywhere", depth=1) == {}


# ---------------------------------------------------------------------------
# The awkward shapes: cycles, composite identities, ambiguous names, empty layers
# ---------------------------------------------------------------------------


def test_a_cycle_terminates_and_reports_each_element_once() -> None:
    """Two records naming each other's type: the walk is cycle-safe both ways.

    The start element is in the visited set before the first pop, so it never
    reports itself — which is what a two-node cycle would otherwise produce.
    """
    a = RecordDataType(name="RecA", kind="record", fields=[RecordField(name="b", type="RecB")])
    b = RecordDataType(name="RecB", kind="record", fields=[RecordField(name="a", type="RecA")])
    state = state_with_layers(application_types=[a, b])

    assert _rows(dependents(state, "RecA")) == {"application_type": [("application_type", "RecB", "")]}
    assert _rows(dependencies(state, "RecA")) == {"application_type": [("application_type", "RecB", "")]}
    assert _rows(dependents(state, "RecA", depth=5)) == {"application_type": [("application_type", "RecB", "")]}


def test_the_member_walk_terminates_on_a_CYCLIC_member_of_graph() -> None:
    """``_members``' guard, at the cycle it is written for — a **kind** cycle, not a data one.

    Two kinds each declaring itself a member of the other: without ``seen`` the walk recurses into a
    ``RecursionError`` rather than a statement about the contract. The shipped ``member_of`` graph is
    acyclic, so the registry is stubbed rather than loaded.
    """

    class _Facts:
        def __init__(self, kind: str, member_of: tuple[tuple[str, str], ...]) -> None:
            self.kind = kind
            self.member_of = member_of

    class _CyclicRegistry:
        kinds = {"left": _Facts("left", (("right", "f"),)), "right": _Facts("right", (("left", "f"),))}

        def kind_of_model(self, _model: type) -> None:
            return None

    registry = _CyclicRegistry()
    owner = _Facts("owner", ())
    # Terminates, and answers nothing: no walk over this graph reaches an owner
    # of either kind, which is the honest answer for a contract that declares a
    # kind as a member of itself.
    assert list(query_edges._members(registry, object(), owner, "left")) == []


def test_a_composite_member_identity_yields_one_edge_per_target() -> None:
    """``task.runnables`` has a composite member identity; the graph node does not.

    Two runnable references on one task naming the SAME component are two members and one edge (a
    member is never a node); the edge carries both members' details, in emission order, and renders
    the plural.
    """
    swc = SWComponent(
        name="Multi",
        type="application",
        runnables=[Runnable(name="First"), Runnable(name="Second")],
    )
    task = Task(
        name="T",
        period=0.01,
        priority=1,
        partition="PARTITION0",
        runnables=[
            TaskRunnableRef(swc="Multi", runnable="First"),
            TaskRunnableRef(swc="Multi", runnable="Second"),
        ],
    )
    state = state_with_layers(
        swcs=[swc],
        tasks=[task],
        hardware=[Processor(name="CPU", kind="processor"), Core(name="CORE0", kind="core", threshold=0.7)],
    )

    assert _rows(dependents(state, "Multi")) == {"swc": [("task", "T", "runnables First, Second")]}


def test_a_name_two_layers_carry_is_reported_as_two_groups() -> None:
    """A bare name, no ``--type`` flag: each match is walked with its own visited set."""
    requirement = Requirement(
        id="Shared", title="A requirement", description="Links nothing", version=1, source="architecture"
    )
    swc = SWComponent(name="Shared", type="application", ports=[Port(name="p", direction="require", interface="I")])
    iface = SRInterface(
        name="I", kind="sender_receiver", data_elements=[DataElement(name="v", implementation_type="uint8")]
    )
    state = state_with_layers(requirements=[requirement], swcs=[swc], interfaces=[iface])

    result = _rows(dependencies(state, "Shared"))
    assert result == {
        "requirement": [],
        "swc": [("interface", "I", "via port p"), ("implementation_type", "uint8", "")],
    }
    assert list(result) == ["requirement", "swc"], "grouped out of the registry's display order"


def test_a_matched_element_with_no_edges_contributes_an_empty_list() -> None:
    """An empty list, not an absent key — the caller can tell "none" from "no such name"."""
    state = state_with_layers(base_types=[BaseDataType(name="uint8", kind="base_type", size=8, encoding="NONE")])
    assert dependents(state, "uint8") == {"base_type": []}
    assert dependencies(state, "uint8") == {"base_type": []}
    assert dependents(state, "NoSuchElement") == {}
    assert dependencies(state, "NoSuchElement") == {}


def test_an_entirely_empty_model_resolves_to_two_empty_maps() -> None:
    """Every layer empty: the key maps still cover every declared layer.

    The expected token set is derived from the registry, so a layer the contract adds belongs here
    without an edit. That the tokens are singular is ``test_model_relations.py``'s check.
    """
    registry = current_registry()
    graphs = build_graphs(state_with_layers())
    assert graphs.reverse == {}
    assert graphs.forward == {}
    assert set(graphs.key_maps) == {registry.layer(name).token for name in registry.display_order}
    assert len(graphs.key_maps) == len(registry.display_order)
    assert all(mapping == {} for mapping in graphs.key_maps.values())


def test_an_empty_layer_beside_a_populated_one_changes_no_answer() -> None:
    """The empty-layer case in the shape that could go wrong: a layer with no files.

    ``sequences``, ``connectors``, ``compositions`` and ``requirements`` are empty
    here while ``swc`` and ``interfaces`` are not, and the answer is exactly the
    populated layers' — an empty layer contributes no node and no group.
    """
    iface = SRInterface(
        name="ISpeed", kind="sender_receiver", data_elements=[DataElement(name="v", implementation_type="uint8")]
    )
    swc = SWComponent(
        name="Sensor",
        type="application",
        ports=[Port(name="pOut", direction="provide", interface="ISpeed")],
        memory={"RAM0": 128},
    )
    memory = Memory(name="RAM0", kind="memory", type="RAM", size=1024, accessible=["CORE0"], threshold=0.8)
    state = state_with_layers(
        swcs=[swc],
        interfaces=[iface],
        hardware=[Processor(name="CPU", kind="processor"), Core(name="CORE0", kind="core", threshold=0.7), memory],
    )

    assert _rows(dependents(state, "ISpeed")) == {"interface": [("swc", "Sensor", "via port pOut")]}
    assert list(dependents(state, "ISpeed")) == ["interface"]


# ---------------------------------------------------------------------------
# The delegation itself
# ---------------------------------------------------------------------------


def test_impact_publishes_the_engines_types_and_not_copies_of_them() -> None:
    """``impact.Dependent`` **is** ``query.Dependent``.

    A re-declared dataclass of the same shape would compare unequal to the
    engine's, which is the failure mode a caller that mixes the two imports
    would hit — and the one this assertion is cheaper than debugging.
    """
    assert impact.Dependent is Dependent
    assert impact.ElementRef is ElementRef


# ---------------------------------------------------------------------------
# Every detail of every edge that reached a dependent
#
# The adjacency map accumulates ``EdgeDetail(kind, value)`` tuples in emission order, deduplicated,
# and one rendering table turns a tuple into the parenthesis a report line carries. An edge into an
# element a walk already reached adds its details to the row. What that does not reach — an edge
# from an element at a bounded walk's bound — is asserted below rather than left to a docstring.
# ---------------------------------------------------------------------------


_THREE_PORTS = (
    EdgeDetail("port", "pBrakeRequest"),
    EdgeDetail("port", "pBrakeRequestAux"),
    EdgeDetail("port", "pBrakeRequestDiag"),
)


class TestEveryDetailOfTheReachingEdges:
    """The accumulating map, in both directions; the merging walks and their one named limit."""

    def test_three_ports_on_one_interface_are_one_dependent_with_three_details(self) -> None:
        state = three_port_state()
        rows = dependents(state, "IBrakeRequest")["interface"]
        assert rows[0] == Dependent(ElementRef("swc", "BrakeController"), _THREE_PORTS)
        assert [row.ref.name for row in rows].count("BrakeController") == 1, "one line per dependent"
        reverse = build_graphs(state).reverse
        assert reverse[ElementRef("interface", "IBrakeRequest")][ElementRef("swc", "BrakeController")] == _THREE_PORTS

    def test_a_port_reached_through_two_references_is_one_detail(self) -> None:
        """A connector whose two endpoints name the same port of one component."""
        loop = Connector.model_validate(
            {"name": "Loop", "from": {"swc": "A", "port": "p"}, "to": {"swc": "A", "port": "p"}}
        )
        state = state_with_layers(swcs=[SWComponent(name="A", type="application")], connectors=[loop])
        assert dependents(state, "A")["swc"] == [
            Dependent(ElementRef("connector", "Loop"), (EdgeDetail("endpoint", "A.p"),))
        ]

    def test_two_distinct_endpoint_ports_on_one_component_are_both_kept(self) -> None:
        loop = Connector.model_validate(
            {"name": "Loop", "from": {"swc": "A", "port": "pOut"}, "to": {"swc": "A", "port": "rIn"}}
        )
        state = state_with_layers(swcs=[SWComponent(name="A", type="application")], connectors=[loop])
        assert dependents(state, "A")["swc"] == [
            Dependent(
                ElementRef("connector", "Loop"), (EdgeDetail("endpoint", "A.pOut"), EdgeDetail("endpoint", "A.rIn"))
            )
        ]

    def test_dependencies_carries_the_same_tuples_read_the_other_way(self) -> None:
        state = three_port_state()
        graphs = build_graphs(state)
        for node, edges in graphs.reverse.items():
            for reached, details in edges.items():
                assert graphs.forward[reached][node] == details, (node, reached)
        forward = dependencies(state, "BrakeController", depth=1)["swc"]
        assert Dependent(ElementRef("interface", "IBrakeRequest"), _THREE_PORTS) in forward

    @pytest.mark.parametrize(
        ("start", "reached", "kind", "value", "rendered"),
        [
            ("ISpeed", ElementRef("swc", "SpeedControl"), "port", "rIn", "via port rIn"),
            ("ISpeed", ElementRef("composition", "Powertrain"), "port", "pSpeedOut", "via port pSpeedOut"),
            ("SpeedSensor", ElementRef("task", "Task_10ms"), "runnable", "SpeedSensor_Run", "runnable SpeedSensor_Run"),
            ("SpeedSensor", ElementRef("composition", "Powertrain"), "member", "sensor", "member sensor"),
            ("Powertrain", ElementRef("composition", "VehicleTop"), "member", "powertrain", "member powertrain"),
            ("SpeedSensor", ElementRef("sequence", "speed_cycle"), "step", "SpeedSensor_Run", "step: SpeedSensor_Run"),
            ("RAM0", ElementRef("swc", "SpeedControl"), "budget", "1024", "memory budget 1024 bytes"),
            # A task names its partition and the partition its core.
            ("PARTITION0", ElementRef("task", "Task_10ms"), "partition", "PARTITION0", "partition PARTITION0"),
            ("CORE0", ElementRef("hardware", "PARTITION0"), "core", "CORE0", "core CORE0"),
            ("CORE0", ElementRef("hardware", "RAM0"), "access", "CORE0", "accessible from CORE0"),
        ],
    )
    def test_every_single_detail_case_is_a_one_element_tuple_of_the_single_detail_string(
        self, wide_state, start, reached, kind, value, rendered
    ) -> None:
        """Every single-detail row of ``_EDGE_DETAILS``, one case each."""
        graph = build_graphs(wide_state).reverse
        start_ref = next(node for node in graph if node.name == start)
        details = graph[start_ref][reached]
        assert details == (EdgeDetail(kind, value),)
        assert query_edges._render_details(details) == rendered

    def test_no_pair_of_the_frozen_fixture_holds_more_than_one_detail(self, wide_state) -> None:
        """``impact_model`` holds no pair with more than one detail."""
        for node, edges in build_graphs(wide_state).reverse.items():
            for reached, details in edges.items():
                assert len(details) <= 1, (node, reached, details)

    def test_an_element_reached_again_gains_the_later_parents_details(self, wide_state) -> None:
        """An element reached again gains the later parents' details, on both walks.

        From ``Speed``, ``Task_10ms`` is reachable through ``SpeedSensor`` and through
        ``SpeedControl``, and ``Sensor_to_Control`` is first reached from ``Powertrain`` through the
        connector's own ``composition`` field, which carries no detail. Dropping the later edges would
        make the connector that carries the interface read exactly like one that does not. Each row
        carries the details of every edge that reached it, in the order the walk met them, and the
        rows and their order do not move.
        """
        graph = build_graphs(wide_state).reverse
        task = ElementRef("task", "Task_10ms")
        connector = ElementRef("connector", "Sensor_to_Control")
        assert graph[ElementRef("composition", "Powertrain")][connector] == ()

        rows = {row.ref: row.details for row in dependents(wide_state, "Speed")["implementation_type"]}
        assert rows[task] == (EdgeDetail("runnable", "SpeedSensor_Run"), EdgeDetail("runnable", "SpeedControl_Run"))
        assert rows[connector] == (
            EdgeDetail("endpoint", "SpeedSensor.pOut"),
            EdgeDetail("endpoint", "SpeedControl.rIn"),
        )
        bounded = {row.ref: row.details for row in dependents(wide_state, "Speed", depth=3)["implementation_type"]}
        assert bounded[connector] == (
            EdgeDetail("endpoint", "SpeedControl.rIn"),
            EdgeDetail("endpoint", "SpeedSensor.pOut"),
        )

    def test_a_connector_reached_from_its_composition_first_names_its_endpoint(self) -> None:
        """``sub_link`` on the compositions fixture: reached through its composition, it names its endpoint.

        ``Sub`` has a boundary port on ``ISignal`` and is popped before ``Beta``
        on the transitive walk, so ``sub_link`` — drawn inside ``Sub`` — is first
        reached through its ``composition`` field. It still names its endpoint on
        ``Beta``, the reached component, and the port it names is not the one
        ``Beta``'s own line names: the read that tells this connector does not
        carry the interface.
        """
        snapshot = load_snapshot(str(_REPO_ROOT / "packages/tools/tests/fixtures/compositions/model"), rev=None)
        rows = query.dependents(snapshot.state, "ISignal")["interface"]
        order = [row.ref for row in rows]
        assert order.index(ElementRef("composition", "Sub")) < order.index(ElementRef("connector", "sub_link"))
        details = {row.ref: row.details for row in rows}
        assert details[ElementRef("connector", "sub_link")] == (EdgeDetail("endpoint", "Beta.pInner"),)
        assert details[ElementRef("swc", "Beta")] == (EdgeDetail("port", "pOut"),)

    def test_an_edge_from_an_element_at_the_bound_is_not_read(self, wide_state) -> None:
        """The bounded walk's named limit: it reads the edges of the elements it expands.

        At ``depth=2`` the two components and ``Powertrain`` are all two hops from
        ``Speed`` — the bound — so none of them is expanded, and ``Powertrain``'s
        row does not name the two members through which the components lead back
        to it. At ``depth=3`` the components are expanded and the row names both.
        """
        powertrain = ElementRef("composition", "Powertrain")
        at_two = {row.ref: row.details for row in dependents(wide_state, "Speed", depth=2)["implementation_type"]}
        at_three = {row.ref: row.details for row in dependents(wide_state, "Speed", depth=3)["implementation_type"]}
        assert at_two[powertrain] == (EdgeDetail("port", "pSpeedOut"),)
        assert at_three[powertrain] == (
            EdgeDetail("port", "pSpeedOut"),
            EdgeDetail("member", "control"),
            EdgeDetail("member", "sensor"),
        )

    def test_the_start_is_never_a_row_whatever_leads_back_to_it(self) -> None:
        """A cycle back to the matched element adds no row and no detail."""
        loop = Connector.model_validate(
            {"name": "Loop", "from": {"swc": "A", "port": "pOut"}, "to": {"swc": "A", "port": "rIn"}}
        )
        state = state_with_layers(swcs=[SWComponent(name="A", type="application")], connectors=[loop])
        assert [row.ref for row in dependencies(state, "Loop")["connector"]] == [ElementRef("swc", "A")]


class TestTheRenderingTable:
    """One detail renders the singular; several render the plural; kinds in table order."""

    @pytest.mark.parametrize(
        ("kind", "value", "rendered"),
        [
            ("port", "pA", "via port pA"),
            ("endpoint", "A.pA", "via port A.pA"),
            ("runnable", "R1", "runnable R1"),
            ("member", "M1", "member M1"),
            ("step", "R1", "step: R1"),
            ("budget", "512", "memory budget 512 bytes"),
            ("core", "C0", "core C0"),
            ("access", "C0", "accessible from C0"),
            ("partition", "P0", "partition P0"),
        ],
    )
    def test_one_detail_of_each_kind_renders_the_single_detail_bytes(self, kind, value, rendered) -> None:
        assert query_edges._render_details((EdgeDetail(kind, value),)) == rendered

    def test_the_table_has_exactly_the_nine_kinds_in_its_declared_order(self) -> None:
        """The nine kinds, in the declared order."""
        assert list(query_edges._DETAIL_RENDERING) == [
            "port",
            "endpoint",
            "runnable",
            "member",
            "step",
            "budget",
            "core",
            "access",
            "partition",
        ]

    @pytest.mark.parametrize(
        ("kind", "values", "rendered"),
        [
            ("port", ("pA", "pB", "pC"), "via ports pA, pB, pC"),
            ("endpoint", ("A.pOut", "B.rIn"), "via ports A.pOut, B.rIn"),
            ("runnable", ("R1", "R2"), "runnables R1, R2"),
            ("step", ("R1", "R2"), "steps: R1, R2"),
            # Reached on a walk row only, from several parents (see _DETAIL_RENDERING).
            ("member", ("M1", "M2"), "members M1, M2"),
            ("budget", ("512", "1024"), "memory budgets 512, 1024 bytes"),
            ("core", ("C0", "C1"), "cores C0, C1"),
            ("access", ("C0", "C1"), "accessible from C0, C1"),
            ("partition", ("P0", "P1"), "partitions P0, P1"),
        ],
    )
    def test_several_details_of_one_kind_render_the_plural(self, kind, values, rendered) -> None:
        assert query_edges._render_details(tuple(EdgeDetail(kind, value) for value in values)) == rendered

    def test_mixed_kinds_render_in_table_order_joined_by_a_semicolon(self) -> None:
        details = (EdgeDetail("runnable", "R1"), EdgeDetail("port", "pA"), EdgeDetail("port", "pB"))
        assert query_edges._render_details(details) == "via ports pA, pB; runnable R1"

    def test_values_keep_emission_order_and_are_never_sorted(self) -> None:
        details = (EdgeDetail("port", "pZ"), EdgeDetail("port", "pA"))
        assert query_edges._render_details(details) == "via ports pZ, pA"

    def test_a_qualified_detail_renders_its_owner_first(self) -> None:
        details = (EdgeDetail("budget", "2048", owner="A"), EdgeDetail("budget", "2048", owner="B"))
        assert query_edges._render_details(details) == "memory budgets A.2048, B.2048 bytes"
        assert EdgeDetail("port", "p").text == "p"

    def test_no_detail_renders_nothing(self) -> None:
        assert query_edges._render_details(()) == ""

    def test_a_kind_the_table_does_not_declare_is_refused_at_construction(self) -> None:
        with pytest.raises(ValueError, match="nonesuch"):
            EdgeDetail("nonesuch", "x")

    @pytest.mark.parametrize(
        "details",
        ["", "via port p", [EdgeDetail("port", "p")], ("via port p",)],
        ids=["empty-string", "rendered-string", "list", "tuple-of-strings"],
    )
    def test_anything_but_a_tuple_of_edge_details_is_refused(self, details) -> None:
        """A positional ``Dependent(ref, "")`` must not silently mean no detail."""
        with pytest.raises(TypeError):
            Dependent(ElementRef("swc", "S"), details)  # type: ignore[arg-type]

    def test_both_text_renderers_print_the_plural_line(self) -> None:
        walked = dependents(three_port_state(), "IBrakeRequest")
        line = "  swc BrakeController (via ports pBrakeRequest, pBrakeRequestAux, pBrakeRequestDiag)"
        assert line in format_impact("IBrakeRequest", walked).splitlines()
        assert line in format_related("IBrakeRequest", walked).splitlines()


class TestTheConnectorEndpointDetail:
    """``field:connectors.connector_endpoint.swc`` / ``.composition`` name the endpoint, owner first."""

    def test_a_components_connectors_carry_the_endpoint(self, wide_state) -> None:
        rows = {row.ref: row.details for row in dependents(wide_state, "SpeedSensor", depth=1)["swc"]}
        assert rows[ElementRef("connector", "Sensor_to_Control")] == (EdgeDetail("endpoint", "SpeedSensor.pOut"),)

    def test_a_compositions_connectors_carry_the_endpoint(self, wide_state) -> None:
        rows = {row.ref: row.details for row in dependents(wide_state, "Diagnostics", depth=1)["composition"]}
        assert rows[ElementRef("connector", "Diag_to_Powertrain")] == (EdgeDetail("endpoint", "Diagnostics.pDiag"),)

    def test_the_connectors_own_composition_field_carries_none(self, wide_state) -> None:
        """``connector.composition`` names where the connector is drawn, not a port."""
        rows = {row.ref: row.details for row in dependents(wide_state, "Powertrain", depth=1)["composition"]}
        assert rows[ElementRef("connector", "Sensor_to_Control")] == ()
        assert rows[ElementRef("connector", "Diag_to_Powertrain")] == (EdgeDetail("endpoint", "Powertrain.rDiagIn"),)

    def test_the_showcase_cases_connector_carries_its_port(self) -> None:
        rendered = format_impact("BrakeController", dependents(three_port_state(), "BrakeController"))
        assert "  connector Brake_link (via port BrakeController.pBrakeRequestAux)" in rendered.splitlines()

    def test_a_repeated_port_name_is_told_apart_by_its_owner(self) -> None:
        """Both components declare a ``pBrakeRequest``; the connector names the one it wires."""
        rendered = format_impact("IBrakeRequest", dependents(three_port_state(), "IBrakeRequest")).splitlines()
        assert "  swc BrakeConsumer (via port pBrakeRequest)" in rendered
        assert (
            "  connector Brake_link (via ports BrakeConsumer.pBrakeRequest, BrakeController.pBrakeRequestAux)"
            in rendered
        )

    def test_the_forward_direction_names_the_same_endpoint(self, wide_state) -> None:
        rows = {row.ref: row.details for row in dependencies(wide_state, "Sensor_to_Control", depth=1)["connector"]}
        assert rows[ElementRef("swc", "SpeedSensor")] == (EdgeDetail("endpoint", "SpeedSensor.pOut"),)
        assert rows[ElementRef("swc", "SpeedControl")] == (EdgeDetail("endpoint", "SpeedControl.rIn"),)


def _equal_values_state(*, b_runnable: str = "Run", b_port: str = "pOut") -> ModelState:
    """Two components whose edges carry equal text: one runnable name, one port name, one budget.

    ``A`` and ``B`` each declare a runnable ``Run`` mapped into ``T``, a port
    ``pOut`` on ``ISig`` and a ``2048``-byte budget on ``RAM0`` — names a model
    may repeat across components. The keywords give ``B`` distinct names, the
    case in which nothing needs qualifying.
    """
    a = SWComponent(
        name="A",
        type="application",
        ports=[Port(name="pOut", direction="provide", interface="ISig")],
        runnables=[Runnable(name="Run")],
        memory={"RAM0": 2048},
    )
    b = SWComponent(
        name="B",
        type="application",
        ports=[Port(name=b_port, direction="require", interface="ISig")],
        runnables=[Runnable(name=b_runnable)],
        memory={"RAM0": 2048},
    )
    task = Task(
        name="T",
        period=0.01,
        priority=1,
        partition="PARTITION0",
        runnables=[TaskRunnableRef(swc="A", runnable="Run"), TaskRunnableRef(swc="B", runnable=b_runnable)],
    )
    iface = SRInterface(
        name="ISig", kind="sender_receiver", data_elements=[DataElement(name="v", implementation_type="uint8")]
    )
    hardware = [
        Processor(name="CPU", kind="processor"),
        Core(name="CORE0", kind="core", threshold=0.7),
        Memory(name="RAM0", kind="memory", type="RAM", size=8192, accessible=["CORE0"], threshold=0.8),
        Partition(name="PARTITION0", kind="partition", core="CORE0"),
    ]
    return state_with_layers(swcs=[a, b], interfaces=[iface], tasks=[task], hardware=hardware)


class TestADetailIsKeptPerEdgeNotPerText:
    """Equal values from two parents are two edges: both kept, and that kind qualified by parent."""

    def test_two_components_sharing_a_runnable_name_in_one_task(self) -> None:
        state = _equal_values_state()
        task = ElementRef("task", "T")
        transitive = {row.ref: row.details for row in dependents(state, "ISig")["interface"]}
        assert transitive[task] == (
            EdgeDetail("runnable", "Run", owner="B"),
            EdgeDetail("runnable", "Run", owner="A"),
        )
        bounded = {row.ref: row.details for row in dependents(state, "ISig", depth=2)["interface"]}
        assert bounded[task] == (
            EdgeDetail("runnable", "Run", owner="A"),
            EdgeDetail("runnable", "Run", owner="B"),
        )
        assert "  task T (runnables A.Run, B.Run)" in format_impact("ISig", dependents(state, "ISig", depth=2))

    def test_two_components_charging_equal_budgets_to_one_memory(self) -> None:
        """A consumer summing the budgets gets both, not half."""
        state = _equal_values_state()
        rows = {row.ref: row.details for row in dependencies(state, "T", depth=2)["task"]}
        budgets = rows[ElementRef("hardware", "RAM0")]
        assert budgets == (EdgeDetail("budget", "2048", owner="A"), EdgeDetail("budget", "2048", owner="B"))
        assert sum(int(detail.value) for detail in budgets) == 4096
        rendered = format_related("T", dependencies(state, "T", depth=2), direction="dependencies")
        assert "  hardware RAM0 (memory budgets A.2048, B.2048 bytes)" in rendered.splitlines()

    def test_the_dependencies_direction_port_names_its_component(self) -> None:
        rows = {row.ref: row.details for row in dependencies(_equal_values_state(), "T", depth=2)["task"]}
        assert rows[ElementRef("interface", "ISig")] == (
            EdgeDetail("port", "pOut", owner="A"),
            EdgeDetail("port", "pOut", owner="B"),
        )

    def test_only_the_kind_that_collided_is_qualified(self) -> None:
        """``T`` is reached from ``PARTITION0`` (one partition) and from both components (two ``Run``).

        The task names a partition and the partition the core, so the walk from ``CORE0`` reaches
        ``T`` through ``PARTITION0``.
        """
        rendered = format_impact("CORE0", dependents(_equal_values_state(), "CORE0")).splitlines()
        assert "  task T (runnables B.Run, A.Run; partition PARTITION0)" in rendered

    def test_distinct_values_from_several_parents_stay_bare(self) -> None:
        """No equal text, nothing to keep apart: the row stays bare."""
        state = _equal_values_state(b_runnable="Init", b_port="rIn")
        assert "  task T (runnables Init, Run)" in format_impact("ISig", dependents(state, "ISig")).splitlines()
        rows = {row.ref: row.details for row in dependencies(state, "T")["task"]}
        assert rows[ElementRef("interface", "ISig")] == (EdgeDetail("port", "rIn"), EdgeDetail("port", "pOut"))

    def test_a_row_reached_from_one_parent_is_never_qualified(self) -> None:
        state = _equal_values_state()
        for walked in (dependencies(state, "A", depth=1), dependents(state, "RAM0", depth=1)):
            for rows in walked.values():
                assert all(detail.owner is None for row in rows for detail in row.details), rows

    def test_the_walk_document_carries_the_owner_only_where_it_qualifies(self) -> None:
        state = _equal_values_state()
        document = json.loads(
            format_related_json("T", dependencies(state, "T", depth=2), direction="dependencies", depth=2)
        )
        rows = {row["name"]: row for row in document["matched"]["task"]}
        assert rows["RAM0"]["details"] == [
            {"kind": "budget", "value": "2048", "owner": "A"},
            {"kind": "budget", "value": "2048", "owner": "B"},
        ]
        assert rows["RAM0"]["detail"] == "memory budgets A.2048, B.2048 bytes"
        assert rows["PARTITION0"]["details"] == [{"kind": "partition", "value": "PARTITION0"}]

    def test_two_qualifying_parents_sharing_a_name_across_layers_are_told_apart_by_layer(self) -> None:
        """A component and a composition named ``X`` load (``check-model`` reports them): two owners ``X``.

        ``Root`` places both, each declares a port ``p`` on ``I``, and a connector
        wires the two ports — so the interface row (dependencies) and the
        connector row (dependents) each carry one value from two parents named
        ``X``, and only the layer tells them apart.
        """
        swc = SWComponent(name="X", ports=[Port(name="p", direction="provide", interface="I")])
        inner = Composition(name="X", title="X", ports=[CompositionPort(name="p", direction="require", interface="I")])
        root = Composition(
            name="Root",
            title="Root",
            root=True,
            members=[CompositionMember(name="a", type="X"), CompositionMember(name="b", composition="X")],
        )
        link = Connector.model_validate(
            {"name": "L", "from": {"swc": "X", "port": "p"}, "to": {"composition": "X", "port": "p"}}
        )
        iface = SRInterface(
            name="I", kind="sender_receiver", data_elements=[DataElement(name="v", implementation_type="uint8")]
        )
        state = state_with_layers(swcs=[swc], compositions=[inner, root], interfaces=[iface], connectors=[link])

        forward = format_related("Root", dependencies(state, "Root"), direction="dependencies").splitlines()
        assert "  interface I (via ports composition X.p, swc X.p)" in forward
        assert "  swc X (member a)" in forward
        reverse = format_impact("I", dependents(state, "I")).splitlines()
        assert "  connector L (via ports composition X.X.p, swc X.X.p)" in reverse
        assert "  swc X (via port p)" in reverse

        document = json.loads(format_related_json("I", dependents(state, "I")))
        connector = next(row for row in document["matched"]["interface"] if row["name"] == "L")
        assert connector["details"] == [
            {"kind": "endpoint", "value": "X.p", "owner": "X", "ownerLayer": "composition"},
            {"kind": "endpoint", "value": "X.p", "owner": "X", "ownerLayer": "swc"},
        ]

    def test_the_layer_is_named_only_beside_a_shared_name(self) -> None:
        """Owners ``A`` and ``B`` are distinct names, so the qualified values carry no layer."""
        rows = {row.ref: row.details for row in dependencies(_equal_values_state(), "T", depth=2)["task"]}
        assert all(detail.owner_layer is None for details in rows.values() for detail in details)


#: ``format_impact`` as recorded before the details accumulated. The only lines a report may change
#: are the ones :data:`_EXTENDED_LINES` names — a connector line gaining the endpoints it was
#: reached through, and a line gaining the details of an edge from a later parent. No graph pair of
#: these fixtures collapses.
_RECORDED_REPORTS: dict[tuple[str, str], str] = {
    ("examples/basic/model", "IExample"): (
        "Impact of 'IExample':\n\ninterface:\n"
        "  swc ExampleConsumerSWC (via port rIn)\n  swc ExampleSWC (via port pOut)\n"
        "  connector Example_to_Consumer\n  composition Root (member ExampleSWC)\n"
        "  requirement REQ_EXAMPLE_001\n  task Task_10ms (runnable ExampleConsumerRun)\n"
        "  sequence task10ms_consumer_cycle (step: ExampleConsumerRun)"
    ),
    ("examples/basic/model", "ExampleSWC"): (
        "Impact of 'ExampleSWC':\n\nswc:\n"
        "  connector Example_to_Consumer\n  composition Root (member ExampleSWC)\n  requirement REQ_EXAMPLE_001"
    ),
    ("examples/basic/model", "Task_10ms"): "Impact of 'Task_10ms':\n\ntask:\n  sequence task10ms_consumer_cycle",
    ("packages/tools/tests/fixtures/showcase/model", "IBrakeRequest"): (
        "Impact of 'IBrakeRequest':\n\ninterface:\n"
        "  swc BrakeController (via port pBrakeRequest)\n  task Task_50ms (runnable ProcessBrakeRequest)\n"
        "  composition VehicleControl (member BrakeController)\n  requirement REQ_SHOWCASE_BASELINE_001\n"
        "  sequence baseline_50ms_cycle (step: ProcessBrakeRequest)"
    ),
    ("packages/tools/tests/fixtures/showcase/model", "BrakeController"): (
        "Impact of 'BrakeController':\n\nswc:\n"
        "  task Task_50ms (runnable ProcessBrakeRequest)\n  composition VehicleControl (member BrakeController)\n"
        "  requirement REQ_SHOWCASE_BASELINE_001\n  sequence baseline_50ms_cycle (step: ProcessBrakeRequest)"
    ),
    ("packages/tools/tests/fixtures/showcase/model", "Task_50ms"): (
        "Impact of 'Task_50ms':\n\ntask:\n  sequence baseline_50ms_cycle"
    ),
    ("packages/tools/tests/fixtures/compositions/model", "ISignal"): (
        "Impact of 'ISignal':\n\ninterface:\n"
        "  swc Beta (via port pOut)\n  swc Consumer (via port rIn)\n  composition Sink (via port rSignalIn)\n"
        "  composition Sub (via port pSignalOut)\n  connector root_link\n  connector sub_link\n"
        "  composition Root (member Sub)\n  requirement REQ_COMPOSITIONS_001"
    ),
    ("packages/tools/tests/fixtures/compositions/model", "Consumer"): (
        "Impact of 'Consumer':\n\nswc:\n"
        "  composition Sink (member Consumer)\n  requirement REQ_COMPOSITIONS_001\n"
        "  connector root_link\n  composition Root (member Sink)"
    ),
    ("packages/tools/tests/fixtures/compositions/model", "Sub"): (
        "Impact of 'Sub':\n\ncomposition:\n  connector root_link\n  connector sub_link\n  composition Root (member Sub)"
    ),
}


#: The permitted extensions, per report. ``sub_link`` stays bare under ``Sub``:
#: the walk from ``Sub`` reaches neither ``Beta`` nor ``Gamma``, so the one edge
#: into it is its own ``composition`` field, which names no port. Under
#: ``ISignal`` it names ``Beta.pInner`` — reached from ``Sub`` first, it gains the
#: endpoint when ``Beta`` is expanded later — a port ``Beta``'s own line does not
#: carry, which is how a reader tells it does not carry the interface.
_EXTENDED_LINES: dict[tuple[str, str], dict[str, str]] = {
    ("examples/basic/model", "IExample"): {
        "  connector Example_to_Consumer": (
            "  connector Example_to_Consumer (via ports ExampleSWC.pOut, ExampleConsumerSWC.rIn)"
        ),
        "  composition Root (member ExampleSWC)": "  composition Root (members ExampleSWC, ExampleConsumerSWC)",
    },
    ("examples/basic/model", "ExampleSWC"): {
        "  connector Example_to_Consumer": "  connector Example_to_Consumer (via port ExampleSWC.pOut)"
    },
    ("packages/tools/tests/fixtures/compositions/model", "ISignal"): {
        "  composition Sink (via port rSignalIn)": "  composition Sink (via port rSignalIn; member Consumer)",
        "  composition Sub (via port pSignalOut)": "  composition Sub (via port pSignalOut; member Alpha)",
        "  connector root_link": "  connector root_link (via ports Sub.pSignalOut, Sink.rSignalIn)",
        "  connector sub_link": "  connector sub_link (via port Beta.pInner)",
        "  composition Root (member Sub)": "  composition Root (members Sub, Sink)",
    },
    ("packages/tools/tests/fixtures/compositions/model", "Consumer"): {
        "  connector root_link": "  connector root_link (via port Sink.rSignalIn)"
    },
    ("packages/tools/tests/fixtures/compositions/model", "Sub"): {
        "  connector root_link": "  connector root_link (via port Sub.pSignalOut)"
    },
}


_IMPACT_MODEL_ROOT = "packages/tools/tests/fixtures/recorded_oracles/impact_model"


#: ``format_impact_summary``'s text and ``page_impact``'s windows (``limit=2``, followed to the last
#: page), as SHA-256 prefixes. Neither reads a detail, so neither may move *for a detail*. A row is
#: re-recorded only when the model or a layer token under it moves, and only after the old pair is
#: reconstructed from today's result with that move undone.
_RECORDED_NARROW_FORMS: dict[tuple[str, str], tuple[str, str]] = {
    ("examples/basic/model", "IExample"): ("9f8e614575fee71b", "7bddfc4732d2b515"),
    ("examples/basic/model", "ExampleSWC"): ("5f373ed7c58dc144", "6b6122d976b2e3e8"),
    ("examples/basic/model", "Task_10ms"): ("8e495e69a83402dc", "498e5dc40450d51e"),
    ("packages/tools/tests/fixtures/showcase/model", "IBrakeRequest"): ("5929e1210d970ab2", "6f590f7d58826861"),
    ("packages/tools/tests/fixtures/showcase/model", "BrakeController"): ("62bad65601a7230e", "733d94f5d1e65b22"),
    ("packages/tools/tests/fixtures/showcase/model", "Task_50ms"): ("3fad846b12cd47ca", "c03e65c16f9cbd5b"),
    ("packages/tools/tests/fixtures/compositions/model", "ISignal"): ("c96954bfe0053455", "534e7077de67d63d"),
    ("packages/tools/tests/fixtures/compositions/model", "Consumer"): ("bb72564db4b5bdf0", "7627e5e340436cdd"),
    ("packages/tools/tests/fixtures/compositions/model", "Sub"): ("13a2a4c4e37dce88", "6fd35c1cbb182769"),
    (_IMPACT_MODEL_ROOT, "Speed"): ("0b9e4dab743f0e6d", "d80bb37d073f5191"),
    (_IMPACT_MODEL_ROOT, "SpeedSensor"): ("096dd52b82cfd50d", "f28adeed45e7467d"),
    (_IMPACT_MODEL_ROOT, "Shared"): ("225db5f3f186e104", "65e609fb3ee9e8c1"),
    (_IMPACT_MODEL_ROOT, "RAM0"): ("ac4154f36a2856ec", "616feac51a690b7e"),
    (_IMPACT_MODEL_ROOT, "CORE0"): ("1f648451be5ad5c3", "5b1d4c33b0600065"),
}


_REPO_ROOT = Path(__file__).resolve().parents[3]


#: The rendering table written out independently of ``query.edges._DETAIL_RENDERING``,
#: so the walk document's ``details`` can be checked against its ``detail``
#: without asking the renderer under test to grade itself.
_INDEPENDENT_TEMPLATES: dict[str, tuple[str, str]] = {
    "port": ("via port {}", "via ports {}"),
    "endpoint": ("via port {}", "via ports {}"),
    "runnable": ("runnable {}", "runnables {}"),
    "member": ("member {}", "members {}"),
    "step": ("step: {}", "steps: {}"),
    "budget": ("memory budget {} bytes", "memory budgets {} bytes"),
    "core": ("core {}", "cores {}"),
    "access": ("accessible from {}", "accessible from {}"),
    "partition": ("partition {}", "partitions {}"),
}


def _independent_rendering(details: list[dict[str, str]]) -> str:
    parts = []
    for kind, (one, several) in _INDEPENDENT_TEMPLATES.items():
        values = [
            f"{detail['owner']}.{detail['value']}" if "owner" in detail else detail["value"]
            for detail in details
            if detail["kind"] == kind
        ]
        if values:
            parts.append((one if len(values) == 1 else several).format(", ".join(values)))
    assert {detail["kind"] for detail in details} <= set(_INDEPENDENT_TEMPLATES), details
    return "; ".join(parts)


def _report_line(row: dict[str, Any]) -> str:
    rendered = _independent_rendering(row["details"])
    assert rendered == row["detail"], row
    suffix = f" ({rendered})" if rendered else ""
    return f"  {row['layer']} {row['name']}{suffix}"


class TestTheRecordedReportsMoveOnlyWhereTheLogSays:
    """The recorded byte-identity baseline, with every permitted delta named."""

    @pytest.mark.parametrize("case", sorted(_RECORDED_REPORTS))
    def test_every_recorded_line_is_unchanged_or_a_named_extension(self, case) -> None:
        root, name = case
        extensions = _EXTENDED_LINES.get(case, {})
        recorded = _RECORDED_REPORTS[case].split("\n")
        assert set(extensions) <= set(recorded), "an extension names a line the record does not carry"
        expected = "\n".join(extensions.get(line, line) for line in recorded)
        # Requirement rows left these reports when the link moved into the element; they are
        # restored where they stood (asserted absent), not re-recorded.
        result = restore_requirement_rows(impact_of(load_snapshot(str(_REPO_ROOT / root), rev=None), name), root, name)
        assert format_impact(name, result) == expected

    @pytest.mark.parametrize("case", sorted(_RECORDED_REPORTS))
    def test_the_walk_document_rows_say_what_the_report_lines_say(self, case) -> None:
        root, name = case
        snapshot = load_snapshot(str(_REPO_ROOT / root), rev=None)
        document = json.loads(format_related_json(name, query.related(snapshot.state, name, "dependents", None)))
        assert len(document["matched"]) == 1, "the line slice below assumes one matched layer"
        (rows,) = document["matched"].values()
        assert rows, "the line slice below assumes the report is not '(no dependents)'"
        lines = format_impact(name, impact_of(snapshot, name)).split("\n")[3:]
        assert [_report_line(row) for row in rows] == lines

    @pytest.mark.parametrize("case", sorted(_RECORDED_NARROW_FORMS))
    def test_the_summary_and_the_page_do_not_move(self, case) -> None:
        root, name = case
        # The requirement rows, restored where they stood so the recorded digests still grade every
        # other row.
        result = restore_requirement_rows(impact_of(load_snapshot(str(_REPO_ROOT / root), rev=None), name), root, name)
        summary = impact.format_impact_summary(name, result)
        windows = []
        after = None
        while True:
            window, page = impact.page_impact(result, 2, after)
            # The digests are a record and are not re-recorded: the digested
            # scope is the one recorded before a truncated page named its
            # per-kind totals, and the assertion below says the scope the page
            # now renders is that one with exactly the `in all:` part inserted.
            legacy = impact.format_impact_scope(page=dataclasses.replace(page, kinds=()))
            scope = impact.format_impact_scope(page=page)
            if page.truncated:
                in_all = "in all: " + ", ".join(f"{token} {count}" for token, count in page.kinds)
                figures = f"page: {page.returned} of {page.total}, truncated"
                assert scope == legacy.replace(figures, f"{figures}; {in_all}", 1), (legacy, scope)
                assert sum(count for _, count in page.kinds) == page.total
            else:
                assert scope == legacy
            windows.append(
                {
                    "rows": {layer: [[d.ref.layer, d.ref.name] for d in deps] for layer, deps in window.items()},
                    "page": [page.total, page.returned, page.truncated, page.next],
                    "scope": legacy,
                }
            )
            if page.next is None:
                break
            after = page.next
        digests = (
            hashlib.sha256(summary.encode("utf-8")).hexdigest()[:16],
            hashlib.sha256(json.dumps(windows, sort_keys=True).encode("utf-8")).hexdigest()[:16],
        )
        assert digests == _RECORDED_NARROW_FORMS[case]


class TestTheWalkDocumentAtVersionTwo:
    """The row gains ``details``; the one shared version constant moves to 2."""

    def test_the_walk_row_carries_the_rendered_detail_and_the_structured_details(self) -> None:
        document = json.loads(format_related_json("IBrakeRequest", dependents(three_port_state(), "IBrakeRequest")))
        assert document["schemaVersion"] == 3
        assert document["matched"]["interface"][0] == {
            "layer": "swc",
            "name": "BrakeController",
            "detail": "via ports pBrakeRequest, pBrakeRequestAux, pBrakeRequestDiag",
            "details": [
                {"kind": "port", "value": "pBrakeRequest"},
                {"kind": "port", "value": "pBrakeRequestAux"},
                {"kind": "port", "value": "pBrakeRequestDiag"},
            ],
        }

    def test_a_row_with_no_detail_carries_an_empty_list(self, wide_state) -> None:
        document = json.loads(format_related_json("Task_10ms", dependents(wide_state, "Task_10ms")))
        assert document["matched"]["task"] == [
            {"layer": "sequence", "name": "speed_cycle", "detail": "", "details": []}
        ]

    def test_the_slice_document_moves_its_version_and_nothing_else(self, wide_state) -> None:
        # Version 3 carries the three-key member identity; over a layer without members the
        # document's shape is the earlier one.
        assert query.QUERY_SCHEMA_VERSION == 3
        assert json.loads(format_query_json(slice_layer(wide_state, "tasks"))) == {
            "schemaVersion": 3,
            "layer": "tasks",
            "identityField": "name",
            "elements": ["Task_10ms", "Task_20ms"],
        }


def test_dependents_does_not_follow_an_instance_selector() -> None:
    """A stated limitation: ``query --dependents`` walks declared references, and an ``instance`` value is not one.

    An ``instance`` value is a path. A task entry and a sequence step naming ``Ctrl``'s one occurrence by ``instance``
    are not its dependents; the same entries written with ``swc`` are. If the first half fails because they ARE listed,
    the limitation is lifted: say so in the YAML conventions and the guide, and delete that half."""

    def state(selector: dict[str, str]) -> ModelState:
        return state_with_layers(
            swcs=[SWComponent(name="Ctrl")],
            compositions=[
                Composition(name="Root", title="Root", root=True, members=[CompositionMember(name="c", type="Ctrl")])
            ],
            tasks=[
                Task(
                    name="T",
                    period=0.01,
                    priority=1,
                    partition="PARTITION0",
                    runnables=[TaskRunnableRef(runnable="Run", **selector)],
                )
            ],
            sequences=[Sequence(name="S", task="T", steps=[SequenceStep(runnable="Run", **selector)])],
        )

    def names(walked: Any) -> set[tuple[str, str]]:
        return {(row.ref.layer, row.ref.name) for rows in walked.values() for row in rows}

    by_instance = names(query.related(state({"instance": "c"}), "Ctrl", "dependents", None))
    assert ("task", "T") not in by_instance and ("sequence", "S") not in by_instance
    assert ("composition", "Root") in by_instance
    by_swc = names(query.related(state({"swc": "Ctrl"}), "Ctrl", "dependents", None))
    assert {("task", "T"), ("sequence", "S"), ("composition", "Root")} <= by_swc
