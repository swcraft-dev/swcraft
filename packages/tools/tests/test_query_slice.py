"""The query engine's layer slice: the read order, the canonical equality, the filter, the member slice, the page.

Also the renderers and what the slice reaches of the safety fields (`query/slicing.py`, `query/formatting.py`).
"""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from golden_models import SAFETY_MODEL_ROOT
from model_files import write_project_manifest
from query_states import load_wide_state, state_with_layers
from swcraft_tools import query
from swcraft_tools.differ import collection_rule
from swcraft_tools.editing import address
from swcraft_tools.editing import registry as reg
from swcraft_tools.editing.protocol import WhereClause
from swcraft_tools.impact import format_impact, impact_of
from swcraft_tools.model_registry import current_registry
from swcraft_tools.model_state import ModelState, load_model_state
from swcraft_tools.query import (
    ABSENT,
    Clause,
    QueryError,
    QueryPage,
    Slice,
    format_query,
    format_query_json,
    format_related,
    format_related_json,
    slice_layer,
)
from swcraft_tools.query import edges as query_edges
from swcraft_tools.query import slicing as query_slicing
from swcraft_tools.schema import Core, Memory, Port, Processor, Requirement, SWComponent, Task
from swcraft_tools.snapshot import ModelSnapshot
from swcraft_tools.validator import effective_asil_levels


@pytest.fixture(scope="module")
def wide_state() -> ModelState:
    """The impact fixture, loaded once per module by :func:`query_states.load_wide_state`."""
    return load_wide_state()


@pytest.fixture(scope="module")
def wide_snapshot(wide_state: ModelState) -> ModelSnapshot:
    """The same model behind ``impact.py``'s ``ModelSnapshot`` surface, loaded once for both."""
    return ModelSnapshot.from_state(wide_state)


# ---------------------------------------------------------------------------
# The set projections — the filter, the member slice and the page
# ---------------------------------------------------------------------------
#
# These restate what `editing/read.py` does for the protocol, in the kernel's vocabulary, because
# the `cli` package may not import `editing/`. So two properties are asserted that one mechanism
# would not need: the canonical equality is the protocol's
# (`test_the_canonical_equality_is_the_protocols`), and the read order is the one every form
# publishes in, not the readers' order `swcraft list` answers. The end-to-end equality of the two
# backends is `test_cli_query.py`'s.


def test_the_slice_reads_in_the_read_order_and_not_the_readers_order(wide_state) -> None:
    """The slice answers in the read order and not in the readers' order.

    ``implementation_types`` discriminates: several of its kinds are populated and the readers'
    ordinal identity sort interleaves them. Ranking by declared kind — ``value_type``, then
    ``reference_type`` and on — is what ``swcraft query`` and every form of the editing protocol answer
    in, and what ``swcraft list`` deliberately does **not** do.
    """
    # Base and application types are other layers', asserted after this one.
    assert slice_layer(wide_state, "implementation_types").identities == (
        "ProbeGearValue",
        "Speed",
        "float32",
        "uint16",
        "uint8",  # the value types — `Probe…` and `Speed` first, because 'P' < 'S' < 'f' ordinally
        "ProbeGearRef",
        "SpeedRef",  # the reference types
        "SpeedFrame",  # the implementation record
        "SpeedFrames",  # the implementation array
        "SpeedFramesPtr",  # the pointer, last in the kind rank
    )
    readers_order = [element.name for element in wide_state["implementation_types"]]
    assert readers_order != list(slice_layer(wide_state, "implementation_types").identities)
    assert sorted(readers_order) == sorted(slice_layer(wide_state, "implementation_types").identities)
    assert slice_layer(wide_state, "base_types").identities == (
        "ProbeGearBase",
        "float32_base",
        "uint16_base",
        "uint8_base",
    )
    assert slice_layer(wide_state, "application_types").identities == (
        "ProbeGear",  # the enumeration naming a compu method
        "SpeedRecord",  # the record
        "SpeedHistory",  # the array
        "ProbeSpeedPhys",
        "Quality",
        "SpeedPhys",  # the application types
    )
    application_readers_order = [element.name for element in wide_state["application_types"]]
    assert application_readers_order != list(slice_layer(wide_state, "application_types").identities)
    assert sorted(application_readers_order) == sorted(slice_layer(wide_state, "application_types").identities)


def test_a_file_name_takes_no_part_in_the_slice_or_its_pages(tmp_path: Path) -> None:
    """Inside one kind, the read order's second key is identity, not file name.

    ``b.yaml`` declares ``A`` and ``a.yaml`` declares ``B``, both base types, so the kind rank ties and
    the reader's order decides. Read off disk through the one loader, because a state built in memory
    has no files to disagree with; the whole slice and a one-element page both start at ``A``.
    """
    model_root = tmp_path / "model"
    for filename, identity in (("b.yaml", "A"), ("a.yaml", "B")):
        path = model_root / "data_types" / "base" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"name: {identity}\nkind: base_type\nsize: 8\nencoding: unsigned\n", encoding="utf-8", newline="\n"
        )
    state = load_model_state(model_root)

    assert slice_layer(state, "base_types").identities == ("A", "B")
    first = slice_layer(state, "base_types", limit=1)
    assert first.identities == ("A",)
    assert slice_layer(state, "base_types", limit=1, after="A").identities == ("B",)


def test_the_canonical_equality_is_the_protocols(wide_state) -> None:
    """The two spellings of the canonical equality give one answer.

    ``query`` may not import ``editing`` (Rule 2 of ``test_editing_package_boundaries.py``), so the
    canonical equality a clause and a cursor are compared by is spelled twice. The values below are the
    rules that make it *not* Python's ``==``: a boolean is not an integer, and an integer and a float of
    the same value are one number.
    """
    pairs = [
        (1, 1.0),
        (True, True),
        (True, 1),
        (False, 0),
        ("a", "a"),
        ("1", 1),
        (None, None),
        (None, ""),
        ({"swc": "S", "runnable": "R"}, {"runnable": "R", "swc": "S"}),
        ({"swc": "S"}, {"swc": "T"}),
        ([1, 2], [1.0, 2.0]),
        ([1, 2], [2, 1]),
        # The third rule: an `int` too wide for a `float` is keyed as itself rather than raising
        # `OverflowError`; this pair crashes both surfaces if either spelling loses the arm.
        (10**400, 10**400),
        (10**400, 10**400 + 1),
        (10**400, 1),
        (10**400, 1.0),
        ({"x": 10**400}, {"x": 10**400}),
        # The same arm, narrower: an `int` a `float` ROUNDS rather than
        # refuses. Two 64-bit bounds one apart are two numbers, an integer a
        # float holds exactly is still that float, and a wide integer is not
        # the float it rounds to.
        (2**64 - 1, 2**64 - 1),
        (2**64 - 1, 2**64 - 2),
        (2**64 - 1, float(2**64)),
        (2**64, float(2**64)),
        (2**53 + 1, 2**53),
        (-(2**63), float(-(2**63))),
        ([2**63 - 1], [2**63]),
    ]
    for left, right in pairs:
        assert query.values_equal(left, right) is address.values_equal(left, right), (left, right)
    # The negative control: a table on which both answered the same way could
    # still be two tables agreeing by accident, so the two rules are named.
    assert not query.values_equal(True, 1)
    assert query.values_equal(1, 1.0)
    assert query.values_equal(10**400, 10**400) and not query.values_equal(10**400, 1)
    assert not query.values_equal(2**64 - 1, 2**64 - 2)
    assert query.values_equal(2**64, float(2**64))


def test_the_canonical_equality_is_the_protocols_for_a_model_and_for_an_object() -> None:
    """The model branch and the ``repr`` fallback, which the scalar table cannot reach.

    A clause composed from a parsed model value hands a ``BaseModel`` in, and any other object falls
    through to the repr. The impostor guards a divergence: one spelling dispatched on "has a
    ``model_dump`` attribute" and the other on ``isinstance(BaseModel)``, so such an object was reduced
    by one surface and compared whole by the other.
    """
    port = Port(name="pOut", direction="provide", interface="ISpeed")
    same = Port(name="pOut", direction="provide", interface="ISpeed")
    other = Port(name="pIn", direction="require", interface="ISpeed")

    for left, right in ((port, same), (port, other), (port, {"name": "pOut"})):
        assert query.values_equal(left, right) is address.values_equal(left, right), (left, right)
    assert query.values_equal(port, same)
    assert not query.values_equal(port, other)

    class _Impostor:
        """Not a ``BaseModel``, and carrying the method the old dispatch looked for."""

        def model_dump(self, **_kwargs: Any) -> dict[str, str]:
            return {"name": "pOut", "direction": "provide", "interface": "ISpeed"}

    impostor = _Impostor()
    assert query.values_equal(impostor, impostor) is address.values_equal(impostor, impostor)
    assert not query.values_equal(impostor, port)
    assert not address.values_equal(impostor, port)


class TestTheFilter:
    """``where`` at a layer and at a member slice."""

    def test_equals_selects_on_a_declared_scalar(self, wide_state) -> None:
        assert slice_layer(wide_state, "base_types", where=[Clause(field="kind", equals="base_type")]).identities == (
            "ProbeGearBase",
            "float32_base",
            "uint16_base",
            "uint8_base",
        )

    def test_clauses_are_and_composed(self, wide_state) -> None:
        result = slice_layer(
            wide_state,
            "base_types",
            where=[Clause(field="kind", equals="base_type"), Clause(field="size", equals=8)],
        )
        assert result.identities == ("uint8_base",)

    def test_an_integer_argument_reaches_a_number_field(self, wide_state) -> None:
        """``--where size=8`` is JSON's ``8`` and the field an ``int``; a bare ``==`` would match nothing."""
        assert slice_layer(wide_state, "base_types", where=[Clause(field="size", equals=8.0)]).identities == (
            "uint8_base",
        )
        assert slice_layer(wide_state, "base_types", where=[Clause(field="size", equals="8")]).identities == ()

    def test_exists_answers_both_ways_over_one_field(self, wide_state) -> None:
        """``unit`` is declared by ``value_type`` and ``application_type``, and each carries it.

        The partition is the assertion: every element is on exactly one side, so ``exists`` cannot read
        "declared by this kind" for one answer and "carried by this element" for the other. ``exists``
        asks whether a VALUE is carried and the empty string is none, so ``Quality``, carrying the
        default ``""``, is on the *absent* side like a value type with no unit.
        """
        # The two kinds are in two layers, so the partition is asserted in each.
        carried = slice_layer(wide_state, "implementation_types", where=[Clause(field="unit", exists=True)]).identities
        absent = slice_layer(wide_state, "implementation_types", where=[Clause(field="unit", exists=False)]).identities
        assert carried == ("Speed",)
        assert set(carried) | set(absent) == set(slice_layer(wide_state, "implementation_types").identities)
        assert not set(carried) & set(absent)
        carried = slice_layer(wide_state, "application_types", where=[Clause(field="unit", exists=True)]).identities
        absent = slice_layer(wide_state, "application_types", where=[Clause(field="unit", exists=False)]).identities
        assert "Quality" in absent
        assert "Quality" not in carried
        assert set(carried) | set(absent) == set(slice_layer(wide_state, "application_types").identities)
        assert not set(carried) & set(absent)

    def test_a_declared_field_holding_null_exists_and_a_field_no_kind_declares_does_not(self) -> None:
        """``--where wcet=null`` matches a task that does not state ``wcet``; ``--exists wcet`` does not.

        The cleared value is a value, but nothing is carried; a ``_row_matches`` that read the two the
        same way would answer both alike. The layer's other task carries the field, so the partition
        is the assertion.
        """
        state = state_with_layers(
            tasks=[
                Task(name="T_bare", period=0.01, priority=1, partition="PARTITION0"),
                Task(name="T_timed", period=0.02, priority=2, partition="PARTITION0", wcet="500us"),
            ]
        )
        assert slice_layer(state, "tasks", where=[Clause(field="wcet", exists=True)]).identities == ("T_timed",)
        assert slice_layer(state, "tasks", where=[Clause(field="wcet", exists=False)]).identities == ("T_bare",)
        assert slice_layer(state, "tasks", where=[Clause(field="wcet", equals=None)]).identities == ("T_bare",)
        assert slice_layer(state, "tasks", where=[Clause(field="wcet", equals="500us")]).identities == ("T_timed",)

    def test_a_placement_field_is_filterable(self, wide_state) -> None:
        """``group`` lives in the directory beside the element, not in it.

        A filter reading fields off the model alone would refuse the field ``swc`` is most likely sliced
        by, so the placement table is read exactly as ``editing.read._raw_placement`` reads it.
        """
        assert slice_layer(wide_state, "swc", where=[Clause(field="group", equals="control")]).identities == (
            "SpeedControl",
        )

    def test_an_empty_result_is_an_answer(self, wide_state) -> None:
        """An empty result is a fact about the model, which is why an undeclared field is refused."""
        result = slice_layer(wide_state, "implementation_types", where=[Clause(field="kind", equals="enum")])
        assert result.identities == ()
        assert result.where == (Clause(field="kind", equals="enum"),)

    def test_an_undeclared_field_is_refused_and_names_the_layer(self, wide_state) -> None:
        with pytest.raises(QueryError, match="'colour'.*layer 'implementation_types'"):
            slice_layer(wide_state, "implementation_types", where=[Clause(field="colour", equals="red")])

    def test_a_collection_field_is_refused_and_names_the_slice_that_answers_it(self, wide_state) -> None:
        with pytest.raises(QueryError, match="--members ports"):
            slice_layer(wide_state, "swc", where=[Clause(field="ports", equals="rIn")])

    def test_every_clause_is_checked_before_any_element_is_tested(self, wide_state) -> None:
        """A third clause naming an undeclared field refuses the request whole."""
        with pytest.raises(QueryError, match="'colour'"):
            slice_layer(
                wide_state,
                "base_types",
                where=[
                    Clause(field="kind", equals="base_type"),
                    Clause(field="size", equals=8),
                    Clause(field="colour", equals="red"),
                ],
            )

    def test_a_clause_carries_exactly_one_of_equals_and_exists(self) -> None:
        with pytest.raises(ValueError, match="exactly one"):
            Clause(field="kind")
        with pytest.raises(ValueError, match="exactly one"):
            Clause(field="kind", equals="base_type", exists=True)


#: A field the tested thing does not carry at all, as distinct from every value.
_NOT_CARRIED = object()


@pytest.mark.parametrize(
    ("value", "carried"),
    [
        ("", False),
        (None, False),
        (_NOT_CARRIED, False),
        ("x", True),
        ("  ", True),
        (0, True),
        (False, True),
        ({}, True),
    ],
    ids=["empty-string", "null", "not-carried", "text", "whitespace", "zero", "false", "empty-map"],
)
def test_exists_is_one_answer_in_both_evaluators(value: Any, carried: bool) -> None:
    """The two statements of the ``exists`` rule give one answer.

    ``query.slicing._row_matches`` (this surface) and ``editing.read._clause_matches`` (the protocol)
    each test a not-carried sentinel first and then ask :func:`query.holds_no_value`. A field
    not carried, a ``null`` and the empty string are no value; whitespace, ``0``, ``false`` and an empty
    map are values. Asserted on the evaluators because no non-collection field of the contract holds a
    map, so ``{}`` reaches this rule nowhere else.
    """
    from swcraft_tools.editing import read as protocol_read

    dumped = {} if value is _NOT_CARRIED else {"field": value}
    protocol_value = protocol_read._MISSING if value is _NOT_CARRIED else value
    for exists in (True, False):
        kernel = query_slicing._row_matches(dumped, [Clause(field="field", exists=exists)], None)
        protocol = protocol_read._clause_matches(WhereClause(field="field", exists=exists), protocol_value)
        assert kernel == protocol == (carried == exists)
    if value is not _NOT_CARRIED:
        assert query.holds_no_value(value) is not carried


class TestTheDeclaredSafetyLevelIsTheOnlyOneQueryAnswers:
    """``query`` answers the declared safety level, never the derived one: a documented limit.

    ``query`` reads the **loaded element**, so ``--where asil=D`` names the components that *declare*
    ``D``. A component that declares nothing has an effective level, the maximum of the requirements
    allocated to it (what ``check_component_asil`` compares against), and **no clause of query reaches
    it**: the derived level is computed here through the validator's own function and shown to be a
    value the query does not answer.

    The field has **no default**, so three states are distinguishable: ``--where asil=QM`` answers the
    components that declare ``QM`` (no ASIL allocated), ``--where asil=D`` those that declare ``D``,
    and a component that declares nothing is answered by **neither**, because an omitted field dumps
    as ``None`` and ``_row_matches`` reads present-and-null as not existing. ``--exists asil`` is
    therefore "which components have taken a position".

    **What this does not reach**: the rule. Nothing on any read surface answers "what level does this
    component derive?", and no ``impact`` edge does.
    """

    _REQUIREMENT = Requirement(
        id="REQ_SAFETY_001",
        title="Braking",
        description="The system shall brake.",
        asil="D",
        version=1,
        source="architecture",
    )
    _SWCS = (
        SWComponent(name="DeclaresD", asil="D", satisfies=["REQ_SAFETY_001@1"]),
        SWComponent(name="DeclaresQM", asil="QM", satisfies=["REQ_SAFETY_001@1"]),
        SWComponent(name="DeclaresNothing", satisfies=["REQ_SAFETY_001@1"]),
    )

    @pytest.fixture
    def levelled(self) -> ModelState:
        return state_with_layers(swcs=list(self._SWCS), requirements=[self._REQUIREMENT])

    def test_a_component_that_only_derives_the_level_is_not_answered(self, levelled: ModelState) -> None:
        """The limit itself, against the derivation it does not see.

        ``DeclaresNothing`` really is at ASIL D — the validator says so — and
        ``--where asil=D`` still names only the component that wrote it down.
        """
        derived = effective_asil_levels(list(self._SWCS), [self._REQUIREMENT])
        assert derived["DeclaresNothing"] == "D"

        assert slice_layer(levelled, "swc", where=[Clause(field="asil", equals="D")]).identities == ("DeclaresD",)

    def test_a_declared_qm_is_answered_and_an_omission_is_not(self, levelled: ModelState) -> None:
        """``QM`` is a declaration: ``--where asil=QM`` does not name every component in the model."""
        assert slice_layer(levelled, "swc", where=[Clause(field="asil", equals="QM")]).identities == ("DeclaresQM",)

    def test_exists_partitions_the_layer_into_declared_and_omitted(self, levelled: ModelState) -> None:
        carried = slice_layer(levelled, "swc", where=[Clause(field="asil", exists=True)]).identities
        absent = slice_layer(levelled, "swc", where=[Clause(field="asil", exists=False)]).identities

        assert carried == ("DeclaresD", "DeclaresQM")
        assert absent == ("DeclaresNothing",)
        assert set(carried) | set(absent) == set(slice_layer(levelled, "swc").identities)

    def test_the_requirements_layer_filters_on_its_own_declaration(self, levelled: ModelState) -> None:
        """The field is declared on two kinds, and each layer answers for its own.

        Asserted because the rule reads both and a reader could take the
        component-side cases above for the whole story.
        """
        assert slice_layer(levelled, "requirements", where=[Clause(field="asil", equals="D")]).identities == (
            "REQ_SAFETY_001",
        )
        assert slice_layer(levelled, "requirements", where=[Clause(field="asil", equals="B")]).identities == ()


class TestTheMemberSlice:
    """``members``: one collection, sliced across the layer."""

    def test_a_list_collection_answers_rows_across_elements_with_their_owners(self, wide_state) -> None:
        """The question no address asks: every port of the layer, beside its owner.

        The rows span two elements, which is precisely what a collection address
        — one element's ``ports`` — cannot do.
        """
        assert slice_layer(wide_state, "swc", members="ports").identities == (
            {"element": "SpeedControl", "member": "rIn"},
            {"element": "SpeedControl", "member": "rDiag"},
            {"element": "SpeedSensor", "member": "pOut"},
        )

    def test_a_map_collection_answers_its_key_and_not_a_member(self, wide_state) -> None:
        """A map entry is reached by a ``key`` step and a list member by a ``member`` one.

        The row says the same word the address does, so a client composes the address from the row
        with no rule to learn.
        """
        rows = slice_layer(wide_state, "swc", members="memory").identities
        assert rows == (
            {"element": "SpeedControl", "key": "RAM0"},
            {"element": "SpeedSensor", "key": "RAM0"},
            {"element": "SpeedSensor", "key": "ScratchPad"},
            {"element": "Shared", "key": "RAM0"},
        )
        assert not any("member" in row for row in rows)

    def test_a_composite_member_identity_is_an_object(self, wide_state) -> None:
        """``task.runnables``: a composite member identity is an object, never an array."""
        assert slice_layer(wide_state, "tasks", members="runnables").identities[0] == {
            "element": "Task_10ms",
            # Three keys, the absent selector spelled `None`.
            "member": {"swc": "SpeedSensor", "instance": None, "runnable": "SpeedSensor_Run"},
        }

    def test_a_whole_value_collection_answers_its_members_verbatim(self, wide_state) -> None:
        """``composition.satisfies`` is a ``list[str]``: the member *is* its identity, version and all."""
        assert slice_layer(wide_state, "compositions", members="satisfies").identities == (
            {"element": "Powertrain", "member": "REQ_SPEED_001@1"},
            {"element": "Powertrain", "member": "REQ_SPEED_002@1"},
        )

    def test_a_clause_at_a_slice_tests_the_member(self, wide_state) -> None:
        """The filter is about the thing that was sliced, not about its owner."""
        assert slice_layer(
            wide_state, "swc", members="ports", where=[Clause(field="direction", equals="require")]
        ).identities == (
            {"element": "SpeedControl", "member": "rIn"},
            {"element": "SpeedControl", "member": "rDiag"},
        )

    def test_a_clause_the_member_kinds_do_not_declare_is_refused(self, wide_state) -> None:
        with pytest.raises(QueryError, match="'group'.*member kind of 'swc.ports'"):
            slice_layer(wide_state, "swc", members="ports", where=[Clause(field="group", equals="control")])

    def test_an_element_whose_kind_carries_no_such_collection_is_not_a_refusal(self, wide_state) -> None:
        """``Shared`` declares no ports, which is a selection and not an error.

        A layer holds several kinds and only some of them answer this question."""
        assert "Shared" not in {row["element"] for row in slice_layer(wide_state, "swc", members="ports").identities}

    def test_an_undeclared_collection_name_is_refused(self, wide_state) -> None:
        with pytest.raises(QueryError, match="--members 'sockets'"):
            slice_layer(wide_state, "swc", members="sockets")

    def test_a_declared_scalar_is_refused_and_names_the_filter_instead(self, wide_state) -> None:
        with pytest.raises(QueryError, match="--where type=VALUE"):
            slice_layer(wide_state, "swc", members="type")


class TestTheCompositionsLayerNeededNoCodeHere:
    """The ``compositions`` layer through the slice, with no code of its own.

    Three collections on one kind, two of them holding a member kind with a reference of its own, each
    answered by the projection that answers ``swc.ports``: the layer resolved through
    ``current_registry()``, the collection through the kind's declared fields and the member identity
    through the collection's declared ``identityField``. These cases are the observable half;
    :func:`test_the_slice_names_no_layer_of_its_own` reads the code.
    """

    def test_the_layer_slices_by_identity_in_the_read_order(self, wide_state) -> None:
        assert slice_layer(wide_state, "compositions").identities == ("Diagnostics", "Powertrain", "VehicleTop")

    def test_members_slices_the_hierarchy_across_the_layer_with_its_owners(self, wide_state) -> None:
        """``--members members``: every member of every composition, beside the one declaring it.

        A member is not a graph node, so this projection is the only surface that answers "which types
        are placed, and where".
        """
        assert slice_layer(wide_state, "compositions", members="members").identities == (
            {"element": "Diagnostics", "member": "shared"},
            {"element": "Powertrain", "member": "sensor"},
            {"element": "Powertrain", "member": "control"},
            {"element": "VehicleTop", "member": "powertrain"},
            {"element": "VehicleTop", "member": "diag"},
        )

    def test_the_other_two_collections_slice_the_same_way(self, wide_state) -> None:
        """``ports`` and ``delegations`` — one kind, three collections, one rule.

        Asserted beside ``members`` rather than instead of it because they
        differ in a way a single case would hide: ``delegations`` is declared on
        one of the three compositions only, so its rows span *fewer* elements
        than the layer has.
        """
        assert slice_layer(wide_state, "compositions", members="ports").identities == (
            {"element": "Diagnostics", "member": "pDiag"},
            {"element": "Powertrain", "member": "pSpeedOut"},
            {"element": "Powertrain", "member": "rDiagIn"},
        )
        assert slice_layer(wide_state, "compositions", members="delegations").identities == (
            {"element": "Powertrain", "member": "dSpeedOut"},
            {"element": "Powertrain", "member": "dDiagIn"},
        )

    def test_a_clause_filters_the_layer_on_a_field_of_its_own(self, wide_state) -> None:
        """``root`` is a declared boolean, and the filter reads it like any other.

        The negative half matters more than the positive one: two of the three
        compositions omit ``root`` on disk (``omitAtDefault``), so a filter that
        compared the *written* document rather than the loaded element would
        answer nothing at all.
        """
        assert slice_layer(wide_state, "compositions", where=[Clause(field="root", equals=True)]).identities == (
            "VehicleTop",
        )
        assert slice_layer(wide_state, "compositions", where=[Clause(field="root", equals=False)]).identities == (
            "Diagnostics",
            "Powertrain",
        )

    def test_a_member_clause_tests_the_member_and_not_its_owner(self, wide_state) -> None:
        """A composition-typed member declares ``composition``; a component-typed one ``type``."""
        assert slice_layer(
            wide_state, "compositions", members="members", where=[Clause(field="composition", exists=True)]
        ).identities == (
            {"element": "VehicleTop", "member": "powertrain"},
            {"element": "VehicleTop", "member": "diag"},
        )

    def test_a_collection_this_layer_does_not_declare_is_refused_by_name(self, wide_state) -> None:
        with pytest.raises(QueryError, match="--members 'runnables'"):
            slice_layer(wide_state, "compositions", members="runnables")

    def test_the_slice_names_no_layer_of_its_own(self) -> None:
        """The genericity claim, read off the code rather than off the answers.

        The ``query`` package may spell ``compositions`` only in field ids, the
        :data:`~swcraft_tools.query.edges._EDGE_DETAILS` rows. The scan is over the string literals of
        every module of the package, docstrings and the edge table's keys excluded, the keys asserted
        non-empty so the exclusion cannot be what makes the case pass.

        What it does **not** reach: a branch that named no layer but keyed on a layer's *shape* — a kind
        count, a nesting depth. The synthetic layer of ``test_model_relations.py`` and
        ``test_listing.py`` covers that.
        """
        package = Path(inspect.getfile(slice_layer)).parent
        modules = sorted(package.rglob("*.py"), key=lambda path: path.as_posix())
        assert len(modules) > 1, "the package scan found one module; the union below would be one file"
        literals: set[str] = set()
        for module in modules:
            tree = ast.parse(module.read_text(encoding="utf-8"))
            docstrings = {
                id(node.body[0].value)
                for node in ast.walk(tree)
                if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
                and node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            }
            literals |= {
                node.value
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
            }
        assert literals, "the literal scan read nothing; the assertion below would be vacuous"

        edge_rows = {key for key in query_edges._EDGE_DETAILS if "compositions" in key}
        assert edge_rows, "the edge table carries no compositions row; the exclusion below is unearned"

        named = sorted(
            value
            for value in literals - set(query_edges._EDGE_DETAILS)
            if value in {layer.name for layer in current_registry().layers}
        )
        assert named == [], f"the query package spells a layer name outside the edge table: {named}"


def test_a_member_that_does_not_carry_its_declared_identity_has_none() -> None:
    """``_member_identity``'s fallback answers ``None``, as ``editing.address.member_identity_of`` does.

    The answer becomes a page **cursor**, so a wrong one silently mis-positions ``--after`` rather than
    refusing; ``None`` matches only another member that also has none.
    """
    registry = current_registry()
    collection = registry.layer("swc").top_level_kinds[0].get_field("ports").collection
    rule = collection_rule(registry.bound_class(collection.kind), collection.field, registry=registry)
    descriptor = reg.REGISTRY.layer("swc").top_level_kinds[0].get_field("ports").collection

    faceless = {"direction": "provide", "interface": "ISpeed"}
    assert query_slicing._member_identity(rule, faceless) is None
    assert address.member_identity_of(faceless, descriptor) is None
    # And the identity-carrying member answers the same value on both surfaces.
    named = {"name": "pOut", "direction": "provide", "interface": "ISpeed"}
    assert query_slicing._member_identity(rule, named) == address.member_identity_of(named, descriptor) == "pOut"


class TestThePage:
    """``limit`` / ``after``: a keyset window in the read order."""

    def test_a_window_carries_the_total_the_truncation_and_the_cursor(self, wide_state) -> None:
        # The layer's ten implementation types.
        result = slice_layer(wide_state, "implementation_types", limit=3)
        assert result.identities == ("ProbeGearValue", "Speed", "float32")
        assert result.page == QueryPage(total=10, returned=3, truncated=True, next="float32")

    def test_the_cursor_continues_the_walk_in_the_read_order(self, wide_state) -> None:
        first = slice_layer(wide_state, "implementation_types", limit=3)
        second = slice_layer(wide_state, "implementation_types", limit=3, after=first.page.next)
        assert second.identities == ("uint16", "uint8", "ProbeGearRef")
        assert first.identities + second.identities == slice_layer(wide_state, "implementation_types").identities[:6]

    def test_truncated_is_not_the_cursors_presence(self, wide_state) -> None:
        """The two come apart at both ends of a walk, and both ends are asserted.

        A ``limit`` above the set is complete with no cursor; the **last** window
        of a walk is truncated with no cursor; a window past the end is truncated
        and empty. Deriving the flag from ``next`` answers the first row wrongly
        in one direction and the second in the other.
        """
        whole = slice_layer(wide_state, "implementation_types", limit=99).page
        assert (whole.returned, whole.truncated, whole.next) == (10, False, ABSENT)
        last = slice_layer(wide_state, "implementation_types", limit=2, after="SpeedFrames").page
        assert (last.returned, last.truncated, last.next) == (1, True, ABSENT)
        past = slice_layer(wide_state, "implementation_types", limit=2, after="SpeedFramesPtr").page
        assert (past.returned, past.truncated, past.next) == (0, True, ABSENT)

    def test_the_filter_runs_before_the_page_and_the_total_is_the_filtered_set(self, wide_state) -> None:
        result = slice_layer(wide_state, "base_types", where=[Clause(field="kind", equals="base_type")], limit=2)
        assert result.identities == ("ProbeGearBase", "float32_base")
        assert result.page.total == 4

    def test_a_slice_pages_by_the_row_and_not_by_the_member(self, wide_state) -> None:
        """The cursor carries the owner because a member identity is not unique.

        ``RAM0`` is a key of three different components here, so a cursor naming
        only the member would continue past whichever row came first.
        """
        first = slice_layer(wide_state, "swc", members="memory", limit=2)
        assert first.page.next == {"element": "SpeedSensor", "key": "RAM0"}
        second = slice_layer(wide_state, "swc", members="memory", limit=2, after=first.page.next)
        assert second.identities == (
            {"element": "SpeedSensor", "key": "ScratchPad"},
            {"element": "Shared", "key": "RAM0"},
        )

    def test_a_composite_cursor_is_replayed_verbatim(self, wide_state) -> None:
        first = slice_layer(wide_state, "tasks", members="runnables", limit=1)
        second = slice_layer(wide_state, "tasks", members="runnables", limit=1, after=first.page.next)
        assert second.identities == (
            {
                "element": "Task_10ms",
                "member": {"swc": "SpeedControl", "instance": None, "runnable": "SpeedControl_Run"},
            },
        )
        # The cursor itself is the emitted three-key identity (QUERY_SCHEMA_VERSION 3).
        assert first.page.next == {
            "element": "Task_10ms",
            "member": {"swc": "SpeedSensor", "instance": None, "runnable": "SpeedSensor_Run"},
        }

    def test_a_composite_cursor_without_the_unset_selector_continues_the_same_page(self, wide_state) -> None:
        """The absent selector reads as ``null`` in a cursor, so a two-key identity continues the page."""
        three_key = slice_layer(wide_state, "tasks", members="runnables", limit=1).page.next
        two_key = {"element": three_key["element"], "member": {"swc": "SpeedSensor", "runnable": "SpeedSensor_Run"}}
        expected = slice_layer(wide_state, "tasks", members="runnables", limit=1, after=three_key).identities
        assert slice_layer(wide_state, "tasks", members="runnables", limit=1, after=two_key).identities == expected
        # A missing REQUIRED identity field is not completed, and the cursor is refused.
        with pytest.raises(QueryError, match="--after"):
            slice_layer(
                wide_state,
                "tasks",
                members="runnables",
                limit=1,
                after={"element": three_key["element"], "member": {"swc": "SpeedSensor"}},
            )

    def test_a_cursor_the_slice_does_not_carry_is_refused(self, wide_state) -> None:
        """A walk crossing an edit that removed the cursor element is refused.

        The keyset's whole argument: it is refused rather than answered with a different window."""
        with pytest.raises(QueryError, match="--after NoSuchType"):
            slice_layer(wide_state, "implementation_types", limit=2, after="NoSuchType")

    def test_a_limit_below_one_is_refused(self, wide_state) -> None:
        with pytest.raises(ValueError, match="at least 1"):
            slice_layer(wide_state, "implementation_types", limit=0)

    @pytest.mark.parametrize("limit", [True, False, 1.0, 2.5, "2"])
    def test_a_limit_that_is_not_a_whole_number_is_refused_rather_than_read_or_escaped(self, wide_state, limit) -> None:
        """The bound alone was not the guard: the type is half of it.

        ``limit < 1`` admits ``True`` (``bool`` is an ``int`` subclass, so the page became one row) and
        ``1.0``, which escaped as an undocumented ``TypeError``. ``query.integral`` reads ``1.0`` as
        ``1`` on the JSON half, as JSON Schema does; this Python half keeps an exact ``int`` and raises
        ``ValueError`` so the CLI's one refusal clause catches it.
        """
        with pytest.raises(ValueError, match="whole number of rows"):
            slice_layer(wide_state, "implementation_types", limit=limit)

    def test_a_cursor_naming_an_element_the_filter_removed_is_refused(self, wide_state) -> None:
        """The interaction of the two keys, which neither key's own tests reach.

        ``uint8`` is in this layer and **not** in this slice, because the clause
        selected it out. The cursor is searched in the *post-filter* set, so it
        is refused — which is right, and is what fixes the order of the two
        operations in place: a page taken before the filter would find the
        cursor, window from it, and then filter, answering a different set from
        a position in another one.
        """
        with pytest.raises(QueryError, match="--after uint8"):
            slice_layer(
                wide_state,
                "implementation_types",
                where=[Clause(field="kind", equals="record")],
                limit=2,
                after="uint8",
            )

    def test_a_page_over_a_selection_that_matched_nothing_is_an_answer(self, wide_state) -> None:
        """Zero of zero, complete — never a refusal, and never an absent page.

        "No element carries that value" is a fact about the model and a page of
        it is an empty window, so the three figures are reported exactly as they
        would be for a non-empty set. A ``page`` omitted here would make a client
        that reads ``total`` branch on whether the answer was interesting.
        """
        empty = slice_layer(
            wide_state, "implementation_types", where=[Clause(field="kind", equals="nosuchkind")], limit=5
        )
        assert empty.identities == ()
        assert empty.page == QueryPage(total=0, returned=0, truncated=False, next=ABSENT)

    def test_a_cursor_carrying_a_non_ascii_identity_round_trips(self) -> None:
        """A cursor is a model identity, and a model identity is not ASCII by rule.

        ``format_query`` writes it with ``ensure_ascii=False`` and the CLI reads
        it back through ``json.loads``, so a name outside ASCII has to survive
        both. Nothing else in this suite carries one.
        """
        state = state_with_layers(
            requirements=[
                Requirement(id="REQ_ÜBER_001", title="a", description="a", version=1, source="architecture"),
                Requirement(id="REQ_ЖЮРИ_002", title="b", description="b", version=1, source="architecture"),
                Requirement(id="REQ_z_003", title="c", description="c", version=1, source="architecture"),
            ]
        )
        first = slice_layer(state, "requirements", limit=1)
        assert first.page.next == "REQ_ÜBER_001"
        second = slice_layer(state, "requirements", limit=1, after=first.page.next)
        assert second.identities == ("REQ_ЖЮРИ_002",)
        assert "REQ_ÜBER_001" in format_query(first)

    def test_a_cursor_without_a_limit_is_refused_here_too(self, wide_state) -> None:
        """The library refuses a cursor without a limit, as the wire, the schema and the terminal do.

        ``ReadRequest.__post_init__``, ``$defs/readRequest``'s ``dependentRequired`` and ``cmd_query``
        refuse it; guards a defect where the library answered the unpaged listing and dropped the cursor.
        """
        with pytest.raises(QueryError, match="`after` continues a page"):
            slice_layer(wide_state, "implementation_types", after="uint8")
        # And a cursor the slice does not carry is refused the same way, rather
        # than being answered because no `limit` made anyone look.
        with pytest.raises(QueryError, match="`after` continues a page"):
            slice_layer(wide_state, "implementation_types", after="NoSuchType")

    def test_an_unpaged_slice_reports_no_page_at_all(self, wide_state) -> None:
        assert slice_layer(wide_state, "implementation_types").page is None


class TestTheRenderers:
    """The bytes ``swcraft query`` prints, which are this module's and not the ``cli`` package's."""

    def test_an_unfiltered_slice_is_the_plain_identity_listing(self, wide_state) -> None:
        assert format_query(slice_layer(wide_state, "tasks")) == "tasks: Task_10ms\ntasks: Task_20ms\n"

    def test_the_scope_footer_names_only_what_was_narrowed(self, wide_state) -> None:
        rendered = format_query(
            slice_layer(wide_state, "base_types", where=[Clause(field="kind", equals="base_type")], limit=2)
        )
        # The base types are the `base_types` layer's.
        assert rendered.splitlines() == [
            "base_types: ProbeGearBase",
            "base_types: float32_base",
            "",
            "(where: kind=base_type; page: 2 of 4, truncated; next: after=float32_base)",
        ]

    def test_the_scope_footer_names_an_absent_clause_as_absent(self, wide_state) -> None:
        """``Clause.as_text``'s second existence branch, which no other test renders.

        ``exists`` and ``absent`` are two questions and the footer has to name
        which one was asked — a reader looking at ``(where: unit exists)`` above
        a one-line answer must be able to tell it from the five-line one. The
        branch is reachable from the protocol half today and from
        ``swcraft query`` only through a ``Clause`` composed in Python, which
        is the one filter question the CLI cannot ask.
        """
        absent = slice_layer(wide_state, "implementation_types", where=[Clause(field="unit", exists=False)])
        rendered = format_query(absent)
        assert "(where: unit absent)" in rendered
        assert "unit exists" not in rendered
        assert format_query(
            slice_layer(wide_state, "implementation_types", where=[Clause(field="unit", exists=True)])
        ).endswith("(where: unit exists)\n")

    def test_a_member_row_is_written_the_way_its_address_reads(self, wide_state) -> None:
        """``_rendered_identity``'s three branches, none of which a layer slice reaches.

        A list member is ``Owner.member``, a map entry is ``Owner[key]``, and a
        composite member identity falls back to its JSON object because there is
        no shorter spelling that is still replayable as ``--after``. All three
        are rendered through ``format_query`` rather than asserted on the helper,
        because the bytes are what a reader copies back onto the command line.
        """
        listed = format_query(slice_layer(wide_state, "swc", members="ports", limit=1))
        assert listed.splitlines()[0] == "swc: SpeedControl.rIn"

        mapped = format_query(slice_layer(wide_state, "swc", members="memory", limit=1))
        assert mapped.splitlines()[0] == "swc: SpeedControl[RAM0]"

        composite = format_query(slice_layer(wide_state, "tasks", members="runnables", limit=1))
        assert composite.splitlines()[0] == (
            'tasks: Task_10ms.{"instance": null, "runnable": "SpeedSensor_Run", "swc": "SpeedSensor"}'
        )

    def test_an_empty_answer_under_no_scope_prints_nothing(self) -> None:
        """``listing.format_listing``'s contract.

        An unfiltered ``query`` and a ``list`` differ in the order of the lines and in nothing else."""
        assert format_query(Slice(layer="tasks", identity_field="name", identities=())) == ""

    def test_an_empty_answer_under_a_scope_still_states_the_scope(self, wide_state) -> None:
        """Otherwise "nothing matched" and "there is nothing here" print the same."""
        assert (
            format_query(slice_layer(wide_state, "implementation_types", where=[Clause(field="kind", equals="enum")]))
            == "(where: kind=enum)\n"
        )

    def test_the_json_document_echoes_only_the_keys_the_request_carried(self, wide_state) -> None:
        document = json.loads(format_query_json(slice_layer(wide_state, "tasks")))
        assert document == {
            "schemaVersion": 3,
            "layer": "tasks",
            "identityField": "name",
            "elements": ["Task_10ms", "Task_20ms"],
        }

    def test_the_json_document_carries_the_echo_and_the_page_when_they_were_asked_for(self, wide_state) -> None:
        document = json.loads(
            format_query_json(
                slice_layer(wide_state, "swc", members="ports", where=[Clause(field="direction", exists=True)], limit=2)
            )
        )
        assert document["members"] == "ports"
        assert document["where"] == [{"field": "direction", "exists": True}]
        assert document["page"] == {
            "total": 3,
            "returned": 2,
            "truncated": True,
            "next": {"element": "SpeedControl", "member": "rDiag"},
        }

    def test_the_walk_renderer_is_not_format_impacts_bytes(self, wide_snapshot, wide_state) -> None:
        """The walk renderer does not print ``format_impact``'s byte-frozen report.

        One output printed by two commands would be both commands' contract. The two answer about
        the same set, which makes the difference a rendering choice rather than a different question.
        """
        walked = query.related(wide_state, "ISpeed", "dependents", None)
        rendered = format_related("ISpeed", walked)
        frozen = format_impact("ISpeed", impact_of(wide_snapshot, "ISpeed"))
        assert rendered.rstrip("\n") != frozen
        assert rendered.startswith("Dependents of 'ISpeed':")
        assert frozen.startswith("Impact of 'ISpeed':")
        names = {row.ref.name for rows in walked.values() for row in rows}
        assert all(name in rendered for name in names)

    def test_the_walk_renderer_names_the_direction_it_walked(self, wide_state) -> None:
        assert (
            format_related(
                "SpeedControl",
                query.related(wide_state, "SpeedControl", "dependencies", 1),
                direction="dependencies",
                depth=1,
            ).splitlines()[0]
            == "Dependencies of 'SpeedControl':"
        )

    def test_the_depth_is_a_footer_and_is_absent_at_the_default(self, wide_state) -> None:
        bounded = format_related("ISpeed", query.related(wide_state, "ISpeed", "dependents", 1), depth=1)
        unbounded = format_related("ISpeed", query.related(wide_state, "ISpeed", "dependents", None))
        assert bounded.rstrip("\n").endswith("(depth: 1)")
        assert "(depth" not in unbounded

    def test_a_matched_element_with_no_rows_says_none_and_not_no_dependents(self, wide_state) -> None:
        """``(none)``, because this renderer answers both directions.

        ``(no dependents)`` is the frozen report's word for one of them."""
        rendered = format_related("speed_cycle", query.related(wide_state, "speed_cycle", "dependents", None))
        assert "  (none)" in rendered

    def test_a_name_no_layer_carries_is_an_answer_and_not_a_refusal(self, wide_state) -> None:
        assert format_related("NoSuchThing", query.related(wide_state, "NoSuchThing", "dependents", None)) == (
            "No element named 'NoSuchThing' in any layer.\n"
        )
        assert json.loads(format_related_json("NoSuchThing", {}))["matched"] == {}

    def test_the_walk_json_document_carries_every_field_a_dependent_holds(self, wide_state) -> None:
        document = json.loads(
            format_related_json("ISpeed", query.related(wide_state, "ISpeed", "dependents", 1), depth=1)
        )
        assert document["direction"] == "dependents"
        assert document["depth"] == 1
        rows = document["matched"]["interface"]
        assert {"layer", "name", "detail", "details"} == set(rows[0])
        assert {
            "layer": "swc",
            "name": "SpeedControl",
            "detail": "via port rIn",
            "details": [{"kind": "port", "value": "rIn"}],
        } in rows

    def test_both_json_renderers_refuse_a_non_finite_value_rather_than_emit_one(self, wide_state) -> None:
        """`_json_document` renders with `allow_nan=False`, at both `return`s.

        Both documents echo the client's own request — a `--where` value reaches
        the slice document and `format_related_json` shares the renderer — and
        `_query_value` accepts `NaN` / `Infinity` / `-Infinity` because
        `json.loads` does. A bare `NaN` literal is not RFC 8259; the encoder
        raising is what turns it into the CLI's ordinary `Error:` refusal.
        """
        for value in (float("nan"), float("inf"), float("-inf")):
            with pytest.raises(ValueError, match="not JSON compliant"):
                format_query_json(slice_layer(wide_state, "tasks", where=[Clause(field="period", equals=value)]))
        with pytest.raises(ValueError, match="not JSON compliant"):
            format_related_json("ISpeed", query.related(wide_state, "ISpeed", "dependents", None), depth=float("nan"))

    def test_every_renderer_is_newline_terminated(self, wide_state) -> None:
        """The CLI writes them bare, so a missing terminator is a joined line."""
        for rendered in (
            format_query(slice_layer(wide_state, "tasks")),
            format_query_json(slice_layer(wide_state, "tasks")),
            format_related("ISpeed", query.related(wide_state, "ISpeed", "dependents", None)),
            format_related_json("ISpeed", query.related(wide_state, "ISpeed", "dependents", None)),
        ):
            assert rendered.endswith("\n")


def test_an_undeclared_layer_is_a_key_error(wide_state) -> None:
    """``registry.layer``'s own refusal, not a second one.

    The CLI never reaches it (argparse's ``choices`` come from the same registry), which is why this is asserted here
    rather than at the CLI boundary."""
    with pytest.raises(KeyError):
        slice_layer(wide_state, "nope")


def test_a_layer_the_state_does_not_carry_answers_an_empty_slice(wide_state) -> None:
    """A layer with no directory is an answer, and an empty one — never a miss.

    ``load_model_state`` gives such a layer an empty list, and the projection
    reads it through ``state.layers.get`` rather than through ``state[...]`` so
    that a state built without the key answers the same way.
    """
    empty = ModelState(layers={})
    assert slice_layer(empty, "tasks").identities == ()
    assert slice_layer(empty, "swc", members="ports").identities == ()
    assert slice_layer(empty, "tasks", limit=5).page == QueryPage(total=0, returned=0, truncated=False, next=ABSENT)


# ---------------------------------------------------------------------------
# What the read surfaces reach of the safety fields, and what they do not
#
# Measured over the acceptance fixture, and every one is a limit rather than a defect: the filter,
# the member slice and the existence test are keyed on a layer's TOP-LEVEL declared fields, and two
# of the three safety fields are not top-level on any layer element.
# ---------------------------------------------------------------------------


class TestWhatQueryReachesOfTheCapabilityField:
    """`asil_capability` is a TOP-LEVEL declared field of two `hardware` kinds: the filter reaches it.

    Unlike `coexistence`, the field has **no default**, so an unrated core does not carry it and
    `--exists` separates the rated elements from the unrated ones. Both halves are asserted.
    """

    def test_where_answers_the_rated_elements_of_the_acceptance_fixture(self) -> None:
        state = load_model_state(str(SAFETY_MODEL_ROOT))

        assert slice_layer(state, "hardware", where=(Clause("asil_capability", equals="B"),)).identities == (
            "CORE0",
            "RAM0",
        )

    def test_exists_answers_exactly_the_declaring_elements_because_the_field_has_no_default(self) -> None:
        state = state_with_layers(
            hardware=[
                Processor(name="CPU", kind="processor"),
                Core(name="CORE0", kind="core", threshold=0.7, asil_capability="B"),
                Core(name="CORE1", kind="core", threshold=0.7),
                Memory(
                    name="RAM0",
                    kind="memory",
                    type="RAM",
                    size=1,
                    accessible=["CORE0"],
                    threshold=1.0,
                    asil_capability="QM",
                ),
            ]
        )

        carried = slice_layer(state, "hardware", where=(Clause("asil_capability", exists=True),)).identities
        absent = slice_layer(state, "hardware", where=(Clause("asil_capability", exists=False),)).identities

        assert set(carried) == {"CORE0", "RAM0"}
        assert set(absent) == {"CPU", "CORE1"}

    def test_list_is_byte_identical_with_and_without_the_two_capabilities(self, tmp_path: Path) -> None:
        """`list` reads only each layer's identity field: the two fields add no read to it."""
        import shutil

        from swcraft_tools.listing import list_model
        from test_safety_byte_identity import strip_capability

        declared = tmp_path / "declared"
        bare = tmp_path / "bare"
        shutil.copytree(SAFETY_MODEL_ROOT, declared)
        shutil.copytree(SAFETY_MODEL_ROOT, bare)

        assert strip_capability(bare) == 2
        assert list_model(str(bare)) == list_model(str(declared))

    def test_the_cli_answers_the_rated_elements_by_filter_and_by_existence(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The two reads through ``swcraft query`` itself, over a copy of the acceptance fixture."""
        import shutil

        from swcraft_tools.cli import main

        shutil.copytree(SAFETY_MODEL_ROOT, tmp_path / "model")
        manifest = write_project_manifest(tmp_path)

        for clause, footer in (
            (["--where", "asil_capability=B"], "(where: asil_capability=B)"),
            (["--exists", "asil_capability"], "(where: asil_capability exists)"),
        ):
            monkeypatch.setattr("sys.argv", ["swcraft", "query", "hardware", *clause, "--project", str(manifest)])
            main()  # a successful read: must not raise SystemExit
            assert capsys.readouterr().out.splitlines() == ["hardware: CORE0", "hardware: RAM0", "", footer]


class TestWhatQueryReachesOfTheCoexistenceFields:
    """Measured on `fixtures/safety/model`, the acceptance fixture.

    No read surface exposes a component's *effective* level. A client asking about the three declared
    fields meets three different answers depending on where the field sits.
    """

    @pytest.fixture(scope="class")
    @staticmethod
    def safety_state() -> ModelState:
        return load_model_state(str(SAFETY_MODEL_ROOT))

    def test_a_top_level_level_is_filterable(self, safety_state: ModelState) -> None:
        """`swc.asil` IS top-level, so the ordinary filter reaches it."""
        assert slice_layer(safety_state, "swc", where=(Clause("asil", equals="D"),)).identities == ("TorqueLimiter",)

    def test_a_ports_measures_map_is_not_filterable_and_the_refusal_says_why(self, safety_state: ModelState) -> None:
        """`measures` sits on a PORT, and the filter reads a layer element's own fields.

        This is the limit, stated rather than worked around: a client that wants
        the ports carrying a measure reads the elements and looks, or asks the
        editing protocol, whose member slice publishes a member's summary.
        """
        with pytest.raises(QueryError, match="not a declared field"):
            slice_layer(safety_state, "swc", where=(Clause("measures", equals="x"),))

    def test_a_data_elements_level_is_not_filterable_either(self, safety_state: ModelState) -> None:
        """`interfaces.data_element.asil` sits on a member of an interface."""
        with pytest.raises(QueryError, match="not a declared field"):
            slice_layer(safety_state, "interfaces", where=(Clause("asil", equals="D"),))

    def test_measures_is_not_a_sliceable_collection_because_it_is_not_top_level(self, safety_state: ModelState) -> None:
        """`--members` takes a layer element's own collection; `measures` is a port's."""
        with pytest.raises(QueryError, match="not a declared field"):
            slice_layer(safety_state, "swc", members="measures")

    def test_the_ports_slice_answers_every_port_with_its_owner_and_its_identity_alone(
        self, safety_state: ModelState
    ) -> None:
        """What `--members ports` really publishes, measured.

        Each row is `(owner, member identity)` — the port's NAME — and not the port's fields, so it
        does not show which ports carry a measure. That is the surface's shape: the same holds for a
        port's `description`.
        """
        answer = slice_layer(safety_state, "swc", members="ports")

        assert {"element": "DiagnosticsAgent", "member": "pDiag"} in answer.identities
        assert {"element": "DiagnosticsAgent", "member": "rSafety"} in answer.identities
        # And nothing else: each row is the owner plus the member's IDENTITY, so
        # a client cannot tell from this answer which ports carry a measure.
        assert {tuple(sorted(row)) for row in answer.identities} == {("element", "member")}

    def test_exists_on_coexistence_tells_an_argued_task_from_a_blank_one(self, safety_state: ModelState) -> None:
        """`--exists coexistence` tells an argued task from a blank one.

        `coexistence` defaults to `""`, and `exists` asks whether a value is carried, the empty string
        being none: `--exists coexistence` answers exactly the argued tasks and its negation the blank
        one — the set `--where coexistence=` finds, asserted beside it so the two spellings cannot
        drift apart.
        """
        existing = slice_layer(safety_state, "tasks", where=(Clause("coexistence", exists=True),)).identities
        absent = slice_layer(safety_state, "tasks", where=(Clause("coexistence", exists=False),)).identities
        blank = slice_layer(safety_state, "tasks", where=(Clause("coexistence", equals=""),)).identities

        assert set(existing) == {"Task_Argued", "Task_Homogeneous"}
        assert absent == blank == ("Task_Mixed",)

    def test_list_is_byte_identical_with_and_without_the_three_fields(self, tmp_path: Path) -> None:
        """`list` answers identities in reader order, so none of the three moves it.

        The bare tree is stripped by `test_safety_byte_identity.py`'s own helper, which removes **all
        three** fields and asserts it found at least six.
        """
        import shutil

        from test_safety_byte_identity import _strip_coexistence_fields

        declared = tmp_path / "declared"
        bare = tmp_path / "bare"
        shutil.copytree(SAFETY_MODEL_ROOT, declared)
        shutil.copytree(SAFETY_MODEL_ROOT, bare)

        assert _strip_coexistence_fields(bare) >= 6

        from swcraft_tools.listing import list_model

        assert list_model(str(bare)) == list_model(str(declared))
