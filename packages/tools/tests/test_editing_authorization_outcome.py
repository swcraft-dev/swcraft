"""Declared arguments that answer a finding, the partition fold and the outcome gate."""

from __future__ import annotations

import ast
import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from editing_authorization_support import (
    EXAMPLES_BASIC_MODEL,
    MEMBER_SITES,
    SWC,
    baseline_component,
    baseline_requirement,
    baseline_snapshot,
    component_port,
    delta_entry,
    delta_over,
    findings_after,
    fixture_verdict_rows,
    hardware,  # noqa: F401 - the fixture, found by name
    model_task,
    moved_to,
    outcome_delta,
    prepared_rules,
    read_yaml,
    remove_component,
    remove_file,
    rename_component,
    renames_of,
    safety_fixture_delta,
    safety_rules,
    sr_interface,
    terse_address,
    write_component,
    write_yaml,
)
from golden_models import SAFETY_MODEL_ROOT
from repo_paths import REPO_ROOT
from swcraft_tools import authorization as legacy_authorization
from swcraft_tools.authorization import SafetyVerdict
from swcraft_tools.editing.address import Address
from swcraft_tools.editing.authorization import HARDWARE_LAYER
from swcraft_tools.editing.delta import summarize_removed_elements
from swcraft_tools.editing.protocol import DeltaEntry
from swcraft_tools.editing.safety_guard import is_safety_relevant, safety_verdict
from swcraft_tools.schema import Hardware
from swcraft_tools.snapshot import ModelSnapshot, load_snapshot

# A declared argument that answers a finding, and the layer partition in front of the fold


class TestTheDeclaredArgumentsAreTheSixthDirection:
    """A `measures` entry and a `coexistence` text make a check stop refusing.

    * ``measures`` is the operation shape: a ``create`` at a four-step address
      ending in a key (a map entry is addressed by its key);
    * ``coexistence`` is the value shape: an ``update`` whose direction is
      ``"" -> text``, decided by the classifier.

    Removing a measure, blanking an argument and rewording either can only make
    a check refuse more.
    """

    MEASURE = terse_address("swc", "Dst", "ports", {"member": "rIn"}, "measures", {"key": "value"})
    COEXISTENCE = terse_address("tasks", "Task_10ms", "coexistence")

    def test_creating_a_measure_entry_fires_the_predicate(self) -> None:
        assert is_safety_relevant("create", self.MEASURE)

    def test_removing_one_does_not(self) -> None:
        """Withdrawing a measure makes `safety.consumer-above-element` refuse again."""
        assert not is_safety_relevant("remove", self.MEASURE)

    def test_updating_an_existing_entrys_text_does_not(self) -> None:
        """Rewording an argument removes no check; only declaring one does."""
        assert not is_safety_relevant("update", self.MEASURE)

    @pytest.mark.parametrize(
        "address",
        [
            terse_address("swc", "Dst", "ports", {"member": "rIn"}, "measures"),
            terse_address("swc", "Dst", "ports", {"member": "rIn"}, "measures", {"member": "value"}),
            terse_address("swc", "Dst", "runnables", {"member": "R"}, "reads", {"key": "value"}),
        ],
        ids=["the-field", "a-member-step-not-a-key", "another-collection"],
    )
    def test_no_neighbouring_address_shape_fires_it(self, address: Address) -> None:
        """Four steps, a key and the admitted pair are each required.

        A ``member`` step in place of the key is a shape the differ never emits
        for a map.
        """
        assert not is_safety_relevant("create", address)

    @pytest.mark.parametrize(
        ("direction", "declared", "weakens"),
        [
            ("require", {"speed": "E2E profile 4"}, True),
            ("require", {}, False),
            ("provide", {"speed": "E2E profile 4"}, False),
        ],
        ids=["carrying-a-measure", "carrying-none", "a-provide-port-carrying-one"],
    )
    def test_a_port_that_arrives_carrying_a_measure_is_the_same_declaration(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        direction: str,
        declared: dict[str, str],
        weakens: bool,
    ) -> None:
        """An argument does not escape the question by arriving inside a created port.

        The guard classifies by the entry's outcome. The direction is read off
        the entry: a ``provide`` port's measure answers nothing. The four-step key
        ``create`` does not read it: only the baseline's direction, possibly
        stale, is in reach there.
        """
        port = terse_address("swc", "Dst", "ports", {"member": "rIn"})
        after = {"name": "rIn", "direction": direction, "interface": "ISpeed", "measures": declared}
        interfaces = [sr_interface("ISpeed", speed="A")]

        verdict = safety_verdict(
            [delta_entry("create", port, after=after)],
            baseline_snapshot(hardware, swcs=[baseline_component("Dst", asil="D")], interfaces=interfaces),
            staged=baseline_snapshot(
                hardware,
                swcs=[
                    baseline_component("Dst", asil="D", ports=[component_port("rIn", direction, "ISpeed", declared)])
                ],
                interfaces=interfaces,
            ),
        )

        assert verdict.is_safety_act is weakens
        if weakens:
            (change,) = verdict.changes
            assert change.kind is legacy_authorization.SafetyChangeKind.DECLARE_MEASURE
            assert change.resource == "Dst.rIn"

    @pytest.mark.parametrize(
        ("direction", "declared", "weakens"),
        [
            ("require", {"speed": "E2E"}, True),
            ("provide", {"speed": "E2E"}, False),
            ("require", {}, False),
        ],
        ids=["the-require-port-that-carried-one", "a-provide-port", "a-require-port-carrying-none"],
    )
    def test_removing_the_require_port_that_carried_a_measure_is_classified(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        direction: str,
        declared: dict[str, str],
        weakens: bool,
    ) -> None:
        """Removing a ``require`` port that carried a measure takes the consumer rule's question away.

        A ``provide`` port, or one carrying nothing, withdraws nothing.
        """
        port = terse_address("swc", "Dst", "ports", {"member": "rIn"})
        before = {"name": "rIn", "direction": direction, "interface": "ISpeed", "measures": declared}
        interfaces = [sr_interface("ISpeed", speed="A")]

        verdict = safety_verdict(
            [delta_entry("remove", port, before=before)],
            baseline_snapshot(
                hardware,
                swcs=[
                    baseline_component("Dst", asil="D", ports=[component_port("rIn", direction, "ISpeed", declared)])
                ],
                interfaces=interfaces,
            ),
            staged=baseline_snapshot(hardware, swcs=[baseline_component("Dst", asil="D")], interfaces=interfaces),
        )

        assert verdict.is_safety_act is weakens
        if weakens:
            (change,) = verdict.changes
            assert change.kind is legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION
            assert (change.resource, change.field) == ("Dst.rIn", "measures")

    def test_a_declared_measure_is_classified_and_names_the_port_and_the_element(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        delta = [delta_entry("create", self.MEASURE, after="E2E profile 4")]
        interfaces = [sr_interface("IExample", value="A")]

        (change,) = safety_verdict(
            delta,
            baseline_snapshot(
                hardware,
                swcs=[baseline_component("Dst", asil="D", ports=[component_port("rIn", "require", "IExample")])],
                interfaces=interfaces,
            ),
            staged=baseline_snapshot(
                hardware,
                swcs=[
                    baseline_component(
                        "Dst",
                        asil="D",
                        ports=[component_port("rIn", "require", "IExample", {"value": "E2E profile 4"})],
                    )
                ],
                interfaces=interfaces,
            ),
        ).changes

        assert change.kind is legacy_authorization.SafetyChangeKind.DECLARE_MEASURE
        # The resource names the port and the signal, not only the component.
        assert change.resource == "Dst.rIn[value]"
        assert change.new == "E2E profile 4"
        assert "value" in change.describe()

    @pytest.mark.parametrize("operation", ["create", "remove"])
    def test_no_other_verb_at_coexistence_fires_the_predicate(self, operation: str) -> None:
        assert not is_safety_relevant(operation, self.COEXISTENCE)

    @pytest.mark.parametrize(
        ("before", "after", "weakens"),
        [("", "argued", True), ("argued", "", False), ("argued", "reworded", False)],
        ids=["declared", "withdrawn", "reworded"],
    )
    def test_only_declaring_a_coexistence_argument_is_a_weakening(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        before: str,
        after: str,
        weakens: bool,
    ) -> None:
        delta = [delta_entry("update", self.COEXISTENCE, before=before, after=after)]
        # Two levels, so the argument really answers a mixed task.
        swcs = [baseline_component("Hi", asil="D"), baseline_component("Lo", asil="QM")]
        runnables = [{"swc": "Hi", "runnable": "R"}, {"swc": "Lo", "runnable": "R"}]

        verdict = safety_verdict(
            delta,
            baseline_snapshot(
                hardware, swcs=swcs, tasks=[model_task("Task_10ms", coexistence=before, runnables=runnables)]
            ),
            staged=baseline_snapshot(
                hardware, swcs=swcs, tasks=[model_task("Task_10ms", coexistence=after, runnables=runnables)]
            ),
        )

        assert verdict.is_safety_act is weakens
        if weakens:
            (change,) = verdict.changes
            assert change.kind is legacy_authorization.SafetyChangeKind.DECLARE_COEXISTENCE
            assert change.resource == "Task_10ms"

    def test_a_data_elements_lowered_level_is_the_seventh_direction_one_layer_down(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        """A data element's lowered level is a weakening: three steps, the level the leaf."""
        address = terse_address("interfaces", "IExample", "data_elements", {"member": "value"}, "asil")

        assert is_safety_relevant("update", address)

        (change,) = safety_verdict(
            [delta_entry("update", address, before="D", after="A")],
            baseline_snapshot(hardware, interfaces=[sr_interface("IExample", value="D")]),
            staged=baseline_snapshot(hardware, interfaces=[sr_interface("IExample", value="A")]),
        ).changes

        assert change.kind is legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION
        assert change.resource == "IExample.value"

    def test_raising_a_data_elements_level_is_not(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        address = terse_address("interfaces", "IExample", "data_elements", {"member": "value"}, "asil")

        assert (
            safety_verdict(
                [delta_entry("update", address, before="A", after="D")],
                baseline_snapshot(hardware, interfaces=[sr_interface("IExample", value="A")]),
                staged=baseline_snapshot(hardware, interfaces=[sr_interface("IExample", value="D")]),
            ).changes
            == ()
        )

    def test_an_interface_field_that_is_not_a_level_does_not_fire(self) -> None:
        """The branch reads the whole path, so a neighbouring member field is out."""
        assert not is_safety_relevant(
            "update", terse_address("interfaces", "IExample", "data_elements", {"member": "value"}, "init")
        )


class TestAnArgumentInsideItsOwnerIsFoundAtANYDepth:
    """The guard reads a created value's arguments at any depth (`_declared_arguments`).

    An added element is one `create` carrying its whole value, so a component
    created with its measure never commits a `DECLARE_MEASURE` unasked. Matching
    one more nesting level would reproduce the defect at the next. Driven by the
    delta the differ really produces.
    """

    @staticmethod
    def _new_component(measured: bool) -> dict[str, Any]:
        port: dict[str, Any] = {"name": "rSpeed", "direction": "require", "interface": "ISafetySignals"}
        if measured:
            port["measures"] = {"speed": "End-to-end protection profile 4 on the speed signal."}
        return {
            "name": "NewConsumer",
            "type": "application",
            "description": "A new consumer created whole, carrying its own measure.",
            "asil": "D",
            "ports": [port],
            "runnables": [{"name": "Consume", "events": [{"type": "timing", "period": 0.01}]}],
        }

    @pytest.mark.parametrize("measured", [True, False], ids=["carrying-a-measure", "carrying-none"])
    def test_a_whole_component_created_with_a_nested_measure_is_the_same_declaration(
        self, tmp_path: Path, measured: bool
    ) -> None:
        """A whole component created with a nested measure is a ``DECLARE_MEASURE``, over a real projection."""
        delta, baseline, staged = safety_fixture_delta(
            tmp_path, lambda root: write_component(root, self._new_component(measured))
        )

        assert [(entry.operation, entry.address.layer, entry.address.path) for entry in delta][0] == (
            "create",
            "swc",
            (),
        ), "the projection must still carry a new element as ONE create with an empty path"

        verdict = safety_verdict(delta, baseline, staged=staged)

        assert verdict.is_safety_act is measured
        if measured:
            (change,) = verdict.changes
            assert change.kind is legacy_authorization.SafetyChangeKind.DECLARE_MEASURE
            assert change.resource == "NewConsumer.rSpeed"

    def test_the_measure_is_what_answers_the_finding(self, tmp_path: Path) -> None:
        """The nested map really closes a ``safety.consumer-above-element`` finding, so the question is owed."""
        with_measure = findings_after(tmp_path / "with", lambda root: write_component(root, self._new_component(True)))
        without = findings_after(tmp_path / "without", lambda root: write_component(root, self._new_component(False)))

        # Counted: the fixture already mints this finding, so a set comparison
        # would not see one closed.
        closed = Counter(without) - Counter(with_measure)
        assert dict(closed) == {"safety.consumer-above-element": 1}, (with_measure, without)
        assert not Counter(with_measure) - Counter(without), "the measure must close a finding and create none"

    def test_a_task_created_with_a_coexistence_text_is_classified_the_same_way(self, tmp_path: Path) -> None:
        """The sibling shape, over the same projection rather than a built entry."""
        task = {
            "name": "Task_New",
            "period": 0.02,
            "priority": 6,
            "partition": "PARTITION0",
            "wcet": "200us",
            "description": "A new task spanning two levels.",
            "coexistence": "Partitioned, with timing protection.",
            "runnables": [
                {"swc": "TorqueLimiter", "runnable": "Calibrate"},
                {"swc": "PlainWorker", "runnable": "WorkSlow"},
            ],
        }
        delta, baseline, staged = safety_fixture_delta(
            tmp_path, lambda root: write_yaml(root / "tasks/Task_New.yaml", task)
        )

        (change,) = safety_verdict(delta, baseline, staged=staged).changes

        assert change.kind is legacy_authorization.SafetyChangeKind.DECLARE_COEXISTENCE
        assert change.resource == "Task_New"

    def test_the_walk_reaches_a_depth_no_shipped_projection_produces(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """An attribution that cannot answer costs the wording, never the question.

        A port nested deeper than any published element is attributed to no
        owner; the real owner in the staged model still asks, with
        :func:`_decide`'s own sentence. Attribution names the entry and never
        decides.
        """
        after = {
            "name": "Deep",
            "variants": [
                {
                    "name": "vA",
                    "ports": [
                        {"name": "rIn", "direction": "require", "interface": "ISpeed", "measures": {"speed": "E2E"}}
                    ],
                }
            ],
        }

        # The decision is the port's owner in the staged model; the synthetic
        # value is what the attribution reads.
        interfaces = [sr_interface("ISpeed", speed="A")]
        (change,) = safety_verdict(
            [delta_entry("create", SWC, after=after)],
            baseline_snapshot(hardware, interfaces=interfaces),
            staged=baseline_snapshot(
                hardware,
                swcs=[
                    baseline_component(
                        "ExampleSWC",
                        asil="D",
                        ports=[component_port("rIn", "require", "ISpeed", {"speed": "E2E"})],
                    )
                ],
                interfaces=interfaces,
            ),
        ).changes

        assert change.kind is legacy_authorization.SafetyChangeKind.DECLARE_MEASURE
        assert change.resource == "ExampleSWC.rIn", (
            "the arm named `ExampleSWC.vA.rIn`, which resolves to no owner; the question must "
            "survive that with the model's own name on it"
        )
        assert change.new == {"speed": "E2E"}

    def test_the_argument_fields_are_declared_on_exactly_three_kinds(self) -> None:
        """What the walk does not reach, gated: arguments live on exactly three kinds.

        The walk covers the ``swc`` and ``tasks`` element-level ``create``; the
        partition's ``coexistence`` is decided by comparing two models. A fourth
        kind gaining an argument would need its own predicate.
        """
        contract = json.loads(
            (
                REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools" / "model_contract" / "model-contract.json"
            ).read_text(encoding="utf-8")
        )
        declared = {
            field["id"]
            for layer in contract["layers"]
            for kind in layer["kinds"]
            for field in kind["fields"]
            if field["id"].rsplit(".", 1)[-1] in {"measures", "coexistence"}
        }

        assert declared == {
            "field:swc.port.measures",
            "field:tasks.task.coexistence",
            "field:hardware.partition.coexistence",
        }

    def test_the_walks_layer_tables_are_the_contract_s_own_placement(self) -> None:
        """The walk's layer tables equal the contract's placement of each argument.

        An argument in one layer is data in another: a data element named
        ``coexistence`` is never read as a task's argument. Derived from the
        contract, so a new layer gaining an argument fails here.
        """
        from swcraft_tools.editing.authorization import (
            MAPPING_ARGUMENTS_BY_LAYER,
            SCALAR_ARGUMENTS_BY_LAYER,
        )

        contract = json.loads(
            (
                REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools" / "model_contract" / "model-contract.json"
            ).read_text(encoding="utf-8")
        )
        placement: dict[str, set[str]] = {}
        for layer in contract["layers"]:
            for kind in layer["kinds"]:
                for field in kind["fields"]:
                    name = field["id"].rsplit(".", 1)[-1]
                    if name in {"measures", "coexistence"}:
                        placement.setdefault(layer["name"], set()).add(name)

        assert placement == {"swc": {"measures"}, "tasks": {"coexistence"}, "hardware": {"coexistence"}}
        # No walk reads `hardware`: the partition's argument is the comparison's.
        assert {layer: set(fields) for layer, fields in SCALAR_ARGUMENTS_BY_LAYER.items()} == {
            "tasks": {"coexistence"},
            "hardware": {"coexistence"},
        }
        assert {layer: set(fields) for layer, fields in MAPPING_ARGUMENTS_BY_LAYER.items()} == {"swc": {"measures"}}


class TestRemovingABearerWholeWithdrawsWhatItCarried:
    """An element-level ``remove`` classifies in every bearer layer, only where the element was one.

    A bearer: a component whose effective level is an ASIL (not ``QM``) or with
    a ``require`` port carrying a map; a task whose ``coexistence`` covers
    runnables spanning two levels; an interface's rated data elements.
    Everything else is silent, as ``examples/basic`` asserts.
    """

    def _fixture(self, tmp_path: Path, relative: str) -> tuple[list[DeltaEntry], ModelSnapshot, ModelSnapshot]:
        return safety_fixture_delta(tmp_path, lambda root: (root / relative).unlink())

    def test_a_component_that_declares_a_level_and_carries_measures_withdraws_all_three(self, tmp_path: Path) -> None:
        """``TorqueLimiter`` (``asil: D``, two ``require`` ports carrying maps) withdraws three changes."""
        delta, baseline, staged = safety_fixture_delta(tmp_path, remove_component("TorqueLimiter"))

        changes = safety_verdict(delta, baseline, staged=staged).changes

        assert [(change.resource, change.field) for change in changes] == [
            ("TorqueLimiter", "asil"),
            ("TorqueLimiter.rPlain", "measures"),
            ("TorqueLimiter.rPlainMeasured", "measures"),
        ]
        assert {change.kind for change in changes} == {legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION}

    def test_a_component_that_carries_nothing_a_rule_reads_withdraws_nothing(self, tmp_path: Path) -> None:
        """``DiagnosticsAgent`` derives ``QM`` and no rule can read either of its maps: nothing withdrawn.

        The withdrawal is keyed on
        :meth:`~swcraft_tools.validator.SafetyReading.readable`, not on what the
        port declares.
        """
        delta, baseline, staged = safety_fixture_delta(tmp_path, remove_component("DiagnosticsAgent"))

        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_only_the_ARGUED_task_that_really_spans_two_levels_is_a_bearer(self, tmp_path: Path) -> None:
        """Of the fixture's three tasks, only ``Task_Argued`` (a text over two levels) is a bearer.

        ``Task_Homogeneous``'s text answered nothing; deleting ``Task_Mixed``
        (no text) escapes a finding rather than withdrawing protection.
        """
        argued, baseline, staged = self._fixture(tmp_path / "argued", "tasks/Task_Argued.yaml")
        homogeneous, homogeneous_baseline, homogeneous_staged = self._fixture(
            tmp_path / "homogeneous", "tasks/Task_Homogeneous.yaml"
        )
        mixed, mixed_baseline, mixed_staged = self._fixture(tmp_path / "mixed", "tasks/Task_Mixed.yaml")

        (change,) = safety_verdict(argued, baseline, staged=staged).changes
        assert (change.kind, change.resource, change.field) == (
            legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION,
            "Task_Argued",
            "coexistence",
        )
        assert safety_verdict(homogeneous, homogeneous_baseline, staged=homogeneous_staged).changes == ()
        assert safety_verdict(mixed, mixed_baseline, staged=mixed_staged).changes == ()

    def test_an_interface_withdraws_one_change_per_RATED_element(self, tmp_path: Path) -> None:
        """``ISafetySignals`` withdraws its two rated elements; ``IDiagnostics`` declares none."""
        rated, baseline, staged = self._fixture(tmp_path / "rated", "interfaces/ISafetySignals.yaml")
        client_server, cs_baseline, cs_staged = self._fixture(tmp_path / "cs", "interfaces/IDiagnostics.yaml")

        assert [(c.resource, c.old) for c in safety_verdict(rated, baseline, staged=staged).changes] == [
            ("ISafetySignals.torque", "D"),
            ("ISafetySignals.speed", "B"),
        ]
        assert safety_verdict(client_server, cs_baseline, staged=cs_staged).changes == ()

    @pytest.mark.parametrize(
        "removal",
        [
            remove_component("ExampleConsumerSWC"),
            remove_file("interfaces/IExample.yaml"),
            remove_file("tasks/Task_10ms.yaml"),
            remove_file("requirements/REQ_EXAMPLE_001.yaml"),
        ],
        ids=["a-component", "an-interface", "a-task", "a-requirement"],
    )
    def test_a_project_that_has_not_adopted_ASIL_is_asked_NOTHING(
        self, tmp_path: Path, removal: Callable[[Path], None]
    ) -> None:
        """On ``examples/basic``, which declares no level, measure or argument, every removal is silent."""
        delta, baseline, staged = delta_over(tmp_path, EXAMPLES_BASIC_MODEL, removal)

        assert delta, "the removal must actually produce a delta, or the silence proves nothing"
        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    @pytest.mark.parametrize("site", MEMBER_SITES, ids=["a-port", "a-runnable"])
    def test_a_component_carrying_its_link_on_a_member_withdraws_it_when_removed_whole(
        self, tmp_path: Path, site: tuple[str, str]
    ) -> None:
        """``SpeedSensor`` removed whole withdraws its derived ``B`` wherever in it the link sat."""
        assert fixture_verdict_rows(tmp_path, remove_component("SpeedSensor"), prepare=moved_to(site)) == (
            ("lower_allocation", "SpeedSensor", "asil", "B", None),
        )


class TestTheElisionAtTheEdgeNeverReachesTheGuard:
    """A summarised ``before`` is the edge's; the guard reads the engine's whole delta.

    The summary turns ports and data elements into counts, which the guard's
    removal arms read. Each case first asserts the edge really elided them.
    """

    def test_a_component_with_measured_require_ports_still_asks(self, tmp_path: Path) -> None:
        delta, baseline, staged = safety_fixture_delta(tmp_path, remove_component("TorqueLimiter"))
        (removed,) = [entry for entry in summarize_removed_elements(delta) if entry.address.element == "TorqueLimiter"]
        assert removed.before_form == "summary" and isinstance(removed.before["ports"], int)

        changes = safety_verdict(delta, baseline, staged=staged).changes

        assert [(change.resource, change.field) for change in changes] == [
            ("TorqueLimiter", "asil"),
            ("TorqueLimiter.rPlain", "measures"),
            ("TorqueLimiter.rPlainMeasured", "measures"),
        ]

    def test_an_interface_with_rated_data_elements_still_asks(self, tmp_path: Path) -> None:
        delta, baseline, staged = safety_fixture_delta(tmp_path, remove_file("interfaces/ISafetySignals.yaml"))
        (removed,) = summarize_removed_elements(delta)
        assert removed.before_form == "summary" and isinstance(removed.before["data_elements"], int)

        changes = safety_verdict(delta, baseline, staged=staged).changes

        assert [(change.resource, change.old) for change in changes] == [
            ("ISafetySignals.torque", "D"),
            ("ISafetySignals.speed", "B"),
        ]

    def test_the_engines_delta_is_whole_after_the_edge_ran(self, tmp_path: Path) -> None:
        delta, _baseline, _staged = safety_fixture_delta(tmp_path, remove_component("TorqueLimiter"))
        whole = [entry.to_json() for entry in delta]

        summarize_removed_elements(delta)

        assert [entry.to_json() for entry in delta] == whole
        assert all(entry.before_form is None for entry in delta)


class TestAnUnlinkIsMeasuredAgainstWhatTheComponentKEEPS:
    """An unlink is a weakening only where the maximum allocated to the component drops."""

    REMOVED = terse_address("swc", "Ctl", "satisfies", {"member": "REQ_1@1"})

    def _unlink_verdict(self, hardware: tuple[Hardware, ...], **layers: Any) -> SafetyVerdict:  # noqa: F811 - the imported fixture
        """The verdict for dropping ``REQ_1@1`` from ``Ctl``'s ``satisfies`` over *layers*."""
        baseline = baseline_snapshot(hardware, **layers)
        staged = baseline_snapshot(
            hardware,
            **{
                **layers,
                "swcs": [
                    held.model_copy(update={"satisfies": [link for link in held.satisfies if link != "REQ_1@1"]})
                    if held.name == "Ctl"
                    else held
                    for held in layers.get("swcs", [])
                ],
            },
        )
        return safety_verdict([delta_entry("remove", self.REMOVED, before="REQ_1@1")], baseline, staged=staged)

    def test_a_link_naming_no_declared_requirement_allocates_nothing(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """That dangling id is ``trace.link-unknown-requirement``'s finding."""
        verdict = self._unlink_verdict(
            hardware, requirements=[], swcs=[baseline_component("Ctl", satisfies=["REQ_1@1"])]
        )

        assert verdict.changes == ()

    def test_another_requirement_holding_the_same_level_keeps_the_maximum(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """Two requirements allocate ``D``; withdrawing one leaves the maximum at ``D``."""
        verdict = self._unlink_verdict(
            hardware,
            requirements=[baseline_requirement("REQ_1", asil="D"), baseline_requirement("REQ_2", asil="D")],
            swcs=[baseline_component("Ctl", satisfies=["REQ_1@1", "REQ_2@1"])],
        )

        assert verdict.changes == ()

    def test_a_requirement_holding_a_LOWER_level_does_not_keep_it(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """The positive control: ``D`` withdrawn over a remaining ``A`` really is a drop."""
        verdict = self._unlink_verdict(
            hardware,
            requirements=[baseline_requirement("REQ_1", asil="D"), baseline_requirement("REQ_2", asil="A")],
            swcs=[baseline_component("Ctl", satisfies=["REQ_1@1", "REQ_2@1"])],
        )

        (change,) = verdict.changes
        assert (change.resource, change.field, change.old, change.new) == ("Ctl", "satisfies", "REQ_1@1", None)


class TestTheGuardsEffectiveLevelIsTheVALIDATORS:
    """``_derived_component_level`` answers what ``validator.derived_asil_levels`` answers.

    Where nothing allocates a level the guard answers the validator's ``"QM"``,
    never ``None``, and never asks about withdrawing a declared ``QM``.
    """

    @pytest.mark.parametrize(
        ("declared", "allocated", "weakens"),
        [
            ("QM", None, False),
            ("D", None, True),
            ("D", "D", False),
            ("D", "A", True),
        ],
        ids=["QM-over-nothing", "D-over-nothing", "D-over-D", "D-over-A"],
    )
    def test_withdrawing_a_declaration_is_a_drop_only_where_the_effective_level_drops(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        declared: str,
        allocated: str | None,
        weakens: bool,
    ) -> None:
        requirements = [baseline_requirement("REQ_1", asil=allocated)] if allocated else []
        linked = ["REQ_1@1"] if allocated else []
        baseline = baseline_snapshot(
            hardware,
            requirements=requirements,
            swcs=[baseline_component("ExampleSWC", asil=declared, satisfies=linked)],
        )
        staged = baseline_snapshot(
            hardware, requirements=requirements, swcs=[baseline_component("ExampleSWC", satisfies=linked)]
        )
        delta = [delta_entry("update", terse_address("swc", "ExampleSWC", "asil"), before=declared, after=None)]

        assert safety_verdict(delta, baseline, staged=staged).is_safety_act is weakens

    def test_the_two_readings_agree_on_every_component_of_the_fixture(self) -> None:
        """The two readings agree on every component of the committed safety fixture."""
        from swcraft_tools.editing.safety_guard import _derived_component_level, _effective_level
        from swcraft_tools.validator import effective_asil_levels

        baseline = load_snapshot(str(SAFETY_MODEL_ROOT))
        validator_answer = effective_asil_levels(list(baseline.swcs), list(baseline.requirements))
        guard_answer = {
            swc.name: _effective_level(swc.asil, _derived_component_level(baseline, swc.name)) for swc in baseline.swcs
        }

        assert guard_answer == validator_answer


class TestADecomposedLevelIsReadByX:
    """The guard's derived level and its span read a decomposed value ``X(Y)`` as the rules do.

    The maximum goes through :func:`~swcraft_tools.safety.max_asil`;
    ``_levels_spanned`` counts distinct ``X``.
    """

    @pytest.mark.parametrize("order", [("REQ_1", "REQ_2"), ("REQ_2", "REQ_1")], ids=["B(C)-first", "B(D)-first"])
    def test_the_derived_level_is_the_validators_on_a_tie_of_x_in_either_order(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        order: tuple[str, str],
    ) -> None:
        from swcraft_tools.editing.safety_guard import _derived_component_level
        from swcraft_tools.validator import effective_asil_levels

        levels = {"REQ_1": "B(C)", "REQ_2": "B(D)"}
        requirements = [baseline_requirement(identity, asil=levels[identity]) for identity in order]
        baseline = baseline_snapshot(
            hardware, requirements=requirements, swcs=[baseline_component("Ctl", satisfies=["REQ_1@1", "REQ_2@1"])]
        )

        assert _derived_component_level(baseline, "Ctl") == "B(D)"
        assert effective_asil_levels(list(baseline.swcs), list(baseline.requirements)) == {"Ctl": "B(D)"}

    def test_a_plain_level_wins_the_tie_for_the_guard_as_for_the_validator(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        from swcraft_tools.editing.safety_guard import _derived_component_level
        from swcraft_tools.validator import effective_asil_levels

        requirements = [baseline_requirement("REQ_1", asil="B(D)"), baseline_requirement("REQ_2", asil="B")]
        baseline = baseline_snapshot(
            hardware, requirements=requirements, swcs=[baseline_component("Ctl", satisfies=["REQ_1@1", "REQ_2@1"])]
        )

        assert _derived_component_level(baseline, "Ctl") == "B"
        assert effective_asil_levels(list(baseline.swcs), list(baseline.requirements)) == {"Ctl": "B"}

    def _remove_argued_task(self, hardware: tuple[Hardware, ...], first: str, second: str) -> Any:  # noqa: F811 - the imported fixture
        swcs = [baseline_component("One", asil=first), baseline_component("Two", asil=second)]
        task = model_task(
            "Task_10ms",
            coexistence="argued",
            runnables=[{"swc": "One", "runnable": "R"}, {"swc": "Two", "runnable": "R"}],
        )
        delta = [delta_entry("remove", terse_address("tasks", "Task_10ms"), before=task.model_dump())]
        return safety_verdict(
            delta, baseline_snapshot(hardware, swcs=swcs, tasks=[task]), staged=baseline_snapshot(hardware, swcs=swcs)
        )

    def test_removing_the_argued_task_of_a_b_and_a_b_d_component_asks_nothing(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        """One level by ``X``: the argument answered no finding, so nothing is withdrawn."""
        assert self._remove_argued_task(hardware, "B", "B(D)").changes == ()

    def test_removing_the_argued_task_of_a_b_and_an_a_d_component_still_asks(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
    ) -> None:
        (change,) = self._remove_argued_task(hardware, "B", "A(D)").changes

        assert (change.kind, change.resource, change.field) == (
            legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION,
            "Task_10ms",
            "coexistence",
        )

    @pytest.mark.parametrize(
        ("before", "after", "lowers"),
        [("B", "B(D)", False), ("B(D)", "B", False), ("D(D)", "C(D)", True), ("A(D)", "B", False)],
    )
    def test_a_components_own_level_moves_by_x(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        before: str,
        after: str,
        lowers: bool,
    ) -> None:
        """``_decide``'s effective and allocated comparisons, fed a decomposed value."""
        delta = [delta_entry("update", terse_address("swc", "ExampleSWC", "asil"), before=before, after=after)]

        changes = safety_verdict(
            delta,
            baseline_snapshot(hardware, swcs=[baseline_component("ExampleSWC", asil=before)]),
            staged=baseline_snapshot(hardware, swcs=[baseline_component("ExampleSWC", asil=after)]),
        ).changes

        assert [(change.kind, change.resource) for change in changes] == (
            [(legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION, "ExampleSWC")] if lowers else []
        )

    @pytest.mark.parametrize(
        ("before", "after", "lowers"), [("B", "B(D)", False), ("B(D)", "B(C)", False), ("B(D)", "A(D)", True)]
    )
    def test_a_data_elements_level_moves_by_x(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        before: str,
        after: str,
        lowers: bool,
    ) -> None:
        address = terse_address("interfaces", "IExample", "data_elements", {"member": "value"}, "asil")

        changes = safety_verdict(
            [delta_entry("update", address, before=before, after=after)],
            baseline_snapshot(hardware, interfaces=[sr_interface("IExample", value=before)]),
            staged=baseline_snapshot(hardware, interfaces=[sr_interface("IExample", value=after)]),
        ).changes

        assert [(change.kind, change.resource) for change in changes] == (
            [(legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION, "IExample.value")] if lowers else []
        )

    @pytest.mark.parametrize(
        ("before", "after", "lowers"), [("B(D)", "B", False), ("B", "B(B)", False), ("B(D)", "A(D)", True)]
    )
    def test_a_partitions_level_moves_by_x(
        self,
        hardware: tuple[Hardware, ...],  # noqa: F811 - the imported fixture
        before: str,
        after: str,
        lowers: bool,
    ) -> None:
        """Family 7's comparison on a partition's declared level, fed a decomposed value."""
        from swcraft_tools.schema import Partition

        baseline = (*hardware, Partition(kind="partition", name="P_Rated", core="CORE0", asil=before))
        staged = (*hardware, Partition(kind="partition", name="P_Rated", core="CORE0", asil=after))
        delta = [delta_entry("update", terse_address(HARDWARE_LAYER, "P_Rated", "asil"), before=before, after=after)]

        changes = safety_verdict(delta, baseline_snapshot(baseline), staged=baseline_snapshot(staged)).changes

        assert [(change.kind, change.resource, change.new) for change in changes] == (
            [(legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION, "P_Rated", after)] if lowers else []
        )

    def test_the_span_counts_distinct_x(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        from swcraft_tools.editing.safety_guard import _levels_spanned

        swcs = [
            baseline_component("One", asil="B"),
            baseline_component("Two", asil="B(D)"),
            baseline_component("Three", asil="A(D)"),
        ]
        baseline = baseline_snapshot(hardware, swcs=swcs)
        task = {"runnables": [{"swc": name, "runnable": "R"} for name in ("One", "Two")]}

        assert len(_levels_spanned(task, baseline)) == 1
        task["runnables"].append({"swc": "Three", "runnable": "R"})
        assert len(_levels_spanned(task, baseline)) == 2


class TestThePartitionKeepsTheLayersApart:
    """The fold is hardware-shaped, so the entries that cannot survive it are routed round it.

    ``_group_by_element`` keys on the element name without a layer, looks every
    ``create`` up in the hardware layer and discards a ``remove``'s path; each
    case here is a defect that would cause.
    """

    def test_a_task_and_a_component_of_one_name_are_two_changes(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """A task and a component of one name stay two changes: the fold's key carries no layer."""
        delta = [
            delta_entry(
                "create",
                terse_address("swc", "Shared", "ports", {"member": "rIn"}, "measures", {"key": "value"}),
                after="measure",
            ),
            delta_entry("update", terse_address("tasks", "Shared", "coexistence"), before="", after="argued"),
        ]

        interfaces = [sr_interface("ISpeed", value="A")]
        runnables = [{"swc": "Hi", "runnable": "R"}, {"swc": "Lo", "runnable": "R"}]
        swcs = [baseline_component("Hi", asil="D"), baseline_component("Lo", asil="QM")]
        before_port = component_port("rIn", "require", "ISpeed")
        after_port = component_port("rIn", "require", "ISpeed", {"value": "measure"})
        changes = safety_verdict(
            delta,
            baseline_snapshot(
                hardware,
                interfaces=interfaces,
                swcs=[*swcs, baseline_component("Shared", asil="D", ports=[before_port])],
                tasks=[model_task("Shared", runnables=runnables)],
            ),
            staged=baseline_snapshot(
                hardware,
                interfaces=interfaces,
                swcs=[*swcs, baseline_component("Shared", asil="D", ports=[after_port])],
                tasks=[model_task("Shared", coexistence="argued", runnables=runnables)],
            ),
        ).changes

        assert [change.kind for change in changes] == [
            legacy_authorization.SafetyChangeKind.DECLARE_MEASURE,
            legacy_authorization.SafetyChangeKind.DECLARE_COEXISTENCE,
        ]

    def test_a_measures_create_never_reaches_the_hardware_lookup(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """A ``measures`` create answers a verdict rather than failing closed in the hardware lookup."""
        delta = [
            delta_entry(
                "create",
                terse_address("swc", "NotHardware", "ports", {"member": "rIn"}, "measures", {"key": "value"}),
                after="measure",
            )
        ]

        interfaces = [sr_interface("ISpeed", value="A")]
        staged_port = component_port("rIn", "require", "ISpeed", {"value": "measure"})

        assert (
            len(
                safety_verdict(
                    delta,
                    baseline_snapshot(
                        hardware,
                        interfaces=interfaces,
                        swcs=[
                            baseline_component(
                                "NotHardware", asil="D", ports=[component_port("rIn", "require", "ISpeed")]
                            )
                        ],
                    ),
                    staged=baseline_snapshot(
                        hardware,
                        interfaces=interfaces,
                        swcs=[baseline_component("NotHardware", asil="D", ports=[staged_port])],
                    ),
                ).changes
            )
            == 1
        )

    def test_an_unlink_keeps_its_path(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """An unlink keeps its path, which the fold's `DELETE_ELEMENT` routing would discard."""
        delta = [
            delta_entry("remove", terse_address("swc", "Ctl", "satisfies", {"member": "REQ_1@1"}), before="REQ_1@1")
        ]
        baseline = baseline_snapshot(
            hardware,
            requirements=[baseline_requirement("REQ_1", asil="D")],
            swcs=[baseline_component("Ctl", satisfies=["REQ_1@1"])],
        )

        staged = baseline_snapshot(
            hardware, requirements=[baseline_requirement("REQ_1", asil="D")], swcs=[baseline_component("Ctl")]
        )

        (change,) = safety_verdict(delta, baseline, staged=staged).changes

        assert (change.field, change.old) == ("satisfies", "REQ_1@1")

    def test_a_hardware_act_and_a_declared_argument_are_both_reported(self, hardware: tuple[Hardware, ...]) -> None:  # noqa: F811 - the imported fixture
        """One change set, two layers, and neither hides the other."""
        delta = [
            delta_entry(
                "create",
                terse_address("swc", "Dst", "ports", {"member": "rIn"}, "measures", {"key": "value"}),
                after="measure",
            ),
            delta_entry(
                "update", terse_address(HARDWARE_LAYER, "CORE0", "enforcement"), before="strict", after="advisory"
            ),
        ]

        interfaces = [sr_interface("ISpeed", value="A")]
        kinds = [
            change.kind
            for change in safety_verdict(
                delta,
                baseline_snapshot(
                    hardware,
                    interfaces=interfaces,
                    swcs=[baseline_component("Dst", asil="D", ports=[component_port("rIn", "require", "ISpeed")])],
                ),
                staged=baseline_snapshot(
                    hardware,
                    interfaces=interfaces,
                    swcs=[
                        baseline_component(
                            "Dst", asil="D", ports=[component_port("rIn", "require", "ISpeed", {"value": "measure"})]
                        )
                    ],
                ),
            ).changes
        ]

        assert legacy_authorization.SafetyChangeKind.DECLARE_MEASURE in kinds
        assert legacy_authorization.SafetyChangeKind.WEAKEN_ENFORCEMENT in kinds


# The outcome gate: what the model says, not what an address looks like


class TestTheGuardAsksTheModelAndNotTheAddress:
    """The model decides, not the address: a withdrawal the model does not suffer asks nothing.

    :func:`~swcraft_tools.editing.safety_guard._decide` compares the rules'
    conditions on the baseline and the staged model owner by owner; the cases
    assert the property, not the mechanism. A level moved in place is decided
    as a value: ``pass_d`` leaves the staged model no finding to read.
    """

    def test_the_shipped_rename_shape_asks_nothing(self, tmp_path: Path) -> None:
        """Renaming ``TorqueLimiter`` with every referrer carried asks nothing.

        No false question is asked (a wrong reading yields six); false questions
        get a safety guard ignored.
        """
        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, rename_component("TorqueLimiter", "TL2"))
        before = safety_rules(SAFETY_MODEL_ROOT)
        after = safety_rules(tmp_path / "model")

        assert sorted(before) == sorted(after), "the rename is a nil outcome or this case proves nothing"
        # The silence is structural: a `remove`/`create` pair identical up to
        # identity is a rename (`_detect_renames`), compared under one owner.
        assert renames_of(delta) == {("element", "swc", "TL2"): "TorqueLimiter"}

    def test_a_removal_the_model_really_suffers_still_asks(self, tmp_path: Path) -> None:
        """The other side of the same test, so the gate is not just "always silent"."""
        delta, baseline, staged = outcome_delta(
            tmp_path, SAFETY_MODEL_ROOT, remove_file("swc/safety/TorqueLimiter.yaml")
        )

        kinds = {change.kind for change in safety_verdict(delta, baseline, staged=staged).changes}

        assert kinds == {legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION}

    def test_a_level_lowered_in_place_asks_although_no_finding_moves(self, tmp_path: Path) -> None:
        """Lowering ``ISafetySignals.torque`` from D to B moves no finding, and still asks.

        A level is compared as a value; a finding-based reading would be silent.
        """

        def lower(root: Path) -> None:
            document = read_yaml(root / "interfaces" / "ISafetySignals.yaml")
            document["data_elements"][0]["asil"] = "B"
            write_yaml(root / "interfaces" / "ISafetySignals.yaml", document)

        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, lower)

        (change,) = safety_verdict(delta, baseline, staged=staged).changes
        assert (change.resource, change.field, change.old, change.new) == ("ISafetySignals.torque", "asil", "D", "B")

    def test_the_engine_hands_the_guard_the_staged_model(self) -> None:
        """The engine passes the staged snapshot to :func:`safety_verdict`, read off the source.

        A keyword the engine stopped passing would silently reopen every case above.
        """
        source = (REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools" / "editing" / "engine.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(source)
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "safety_verdict"
        ]

        assert calls, "the engine no longer calls the guard at all"
        for call in calls:
            assert "staged" in {keyword.arg for keyword in call.keywords}


class TestASwitchMayNotAnswerASafetyFindingEither:
    """A port edit that makes an inert or unreadable ``measures`` map live is a weakening.

    Updating ``direction`` or ``interface`` never commits with an empty
    verdict. The importer holds the same rule (``component_exchange/import_.py``).
    The trigger admits every update inside a port bar the argument's text, and
    ``_classify_port_interior`` compares what a rule reads before and after. The
    shapes on the far side of the relation are
    ``TestTheDiscriminatorMintsWhatNoAddressArmProduces``'.
    """

    @staticmethod
    def _flip(
        tmp_path: Path, prepare: Callable[[Path], None], edit: Callable[[Path], None]
    ) -> tuple[list[str], list[str], SafetyVerdict]:
        """The safety rules the baseline mints, the ones the staged model mints, and the verdict."""
        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, edit, prepare=prepare)
        return (
            prepared_rules(tmp_path, prepare),
            safety_rules(tmp_path / "model"),
            safety_verdict(delta, baseline, staged=staged),
        )

    def test_flipping_a_provide_port_to_require_declares_the_map_it_carried(self, tmp_path: Path) -> None:
        """Flipping a ``provide`` port to ``require`` makes its standing map answer a finding."""

        def prepare(root: Path) -> None:
            document = read_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml")
            port = next(candidate for candidate in document["ports"] if candidate["name"] == "rPlainMeasured")
            port["direction"] = "provide"
            write_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml", document)

        def flip(root: Path) -> None:
            document = read_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml")
            port = next(candidate for candidate in document["ports"] if candidate["name"] == "rPlainMeasured")
            port["direction"] = "require"
            write_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml", document)

        before, after, verdict = self._flip(tmp_path, prepare, flip)

        # Counted: the fixture carries a second, unrelated one.
        assert before.count("safety.measure-on-provide-port") == after.count("safety.measure-on-provide-port") + 1
        (change,) = [c for c in verdict.changes if c.kind is legacy_authorization.SafetyChangeKind.DECLARE_MEASURE]
        assert (change.resource, change.field) == ("TorqueLimiter.rPlainMeasured", "measures")
        assert change.new == {"status": "End-to-end protection profile 4 on the status signal."}

    def test_repointing_the_interface_so_a_dangling_key_resolves_declares_it(self, tmp_path: Path) -> None:
        """Re-pointing a port so its dangling map key resolves makes the map answer a finding."""

        def prepare(root: Path) -> None:
            write_yaml(
                root / "interfaces" / "IOtherSignals.yaml",
                {
                    "name": "IOtherSignals",
                    "kind": "sender_receiver",
                    "description": "Declares the element TorqueLimiter's rPlain port measures under another name.",
                    "data_elements": [{"name": "debug", "implementation_type": "uint8"}],
                },
            )
            document = read_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml")
            port = next(candidate for candidate in document["ports"] if candidate["name"] == "rPlainMeasured")
            port["interface"] = "IOtherSignals"
            write_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml", document)

        def repoint(root: Path) -> None:
            document = read_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml")
            port = next(candidate for candidate in document["ports"] if candidate["name"] == "rPlainMeasured")
            port["interface"] = "IPlainSignals"
            write_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml", document)

        before, after, verdict = self._flip(tmp_path, prepare, repoint)

        assert "safety.measure-unknown-element" in before
        assert [
            change.resource
            for change in verdict.changes
            if change.kind is legacy_authorization.SafetyChangeKind.DECLARE_MEASURE
        ] == ["TorqueLimiter.rPlainMeasured"]

    def test_rewording_a_measure_is_still_not_a_weakening(self, tmp_path: Path) -> None:
        """Rewording a measure is no weakening, asserted on the verdict."""

        def reword(root: Path) -> None:
            document = read_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml")
            port = next(candidate for candidate in document["ports"] if candidate["name"] == "rPlainMeasured")
            port["measures"]["status"] = "End-to-end protection profile 8 on the status signal."
            write_yaml(root / "swc" / "safety" / "TorqueLimiter.yaml", document)

        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, reword)

        assert safety_verdict(delta, baseline, staged=staged).changes == ()

    def test_a_data_element_named_coexistence_invents_no_task_argument(self, tmp_path: Path) -> None:
        """A data element named ``coexistence`` invents no task argument: the walk keys on the layer.

        Keyed on the field name, it rendered a false task line about a port.
        """

        def declare(root: Path) -> None:
            interfaces = root / "interfaces" / "IPlainSignals.yaml"
            document = read_yaml(interfaces)
            document["data_elements"].append({"name": "coexistence", "implementation_type": "uint8", "asil": "A"})
            write_yaml(interfaces, document)
            write_yaml(
                root / "swc" / "safety" / "Watcher.yaml",
                {
                    "name": "Watcher",
                    "type": "application",
                    "asil": "D",
                    "ports": [
                        {
                            "name": "rNew",
                            "direction": "require",
                            "interface": "IPlainSignals",
                            "measures": {
                                "status": "E2E on status.",
                                "coexistence": "watchdog on the coexistence signal",
                            },
                        }
                    ],
                    "runnables": [{"name": "Watch", "events": [{"type": "timing", "period": 0.02}]}],
                    "satisfies": ["REQ-SAFETY-001@1"],
                },
            )
            composition = root / "compositions" / "Root.yaml"
            held = read_yaml(composition)
            held["members"].append({"name": "Watcher", "type": "Watcher"})
            write_yaml(composition, held)

        delta, baseline, staged = outcome_delta(tmp_path, SAFETY_MODEL_ROOT, declare)

        changes = safety_verdict(delta, baseline, staged=staged).changes
        assert [change.kind for change in changes] == [legacy_authorization.SafetyChangeKind.DECLARE_MEASURE]
        assert changes[0].resource == "Watcher.rNew"


class TestTheTwoWAYSToWithdrawAnAllocationAgree:
    """A requirement removed whole and its one link removed are one outcome, with one verdict.

    The two arms answer it alike.
    """

    @staticmethod
    def _prepare(keep_a_duplicate: bool) -> Callable[[Path], None]:
        """A baseline where ``PlainWorker`` derives its level from ``REQ-PW``, and optionally a duplicate.

        Its own ``asil`` is stripped so the requirement is the only bearer; a
        second requirement holding the level makes both ways silent.
        """

        def prepare(root: Path) -> None:
            identities = ("REQ-PW", *(("REQ-PW-DUP",) if keep_a_duplicate else ()))
            worker = root / "swc" / "safety" / "PlainWorker.yaml"
            document = read_yaml(worker)
            del document["asil"]
            # The component names what it satisfies, no longer REQ-SAFETY-002.
            document["satisfies"] = [f"{identity}@1" for identity in identities]
            write_yaml(worker, document)
            for requirement_id in identities:
                write_yaml(
                    root / "requirements" / f"{requirement_id}.yaml",
                    {
                        "id": requirement_id,
                        "title": f"{requirement_id} allocates ASIL B to PlainWorker",
                        "description": "The component declares no level of its own and derives this one.",
                        "req_type": "req",
                        "version": 1,
                        "source": "architecture",
                        "asil": "B",
                    },
                )

        return prepare

    @classmethod
    def _both_ways(cls, tmp_path: Path, keep_a_duplicate: bool) -> tuple[SafetyVerdict, SafetyVerdict]:
        prepare = cls._prepare(keep_a_duplicate)

        def removed_whole(root: Path) -> None:
            (root / "requirements" / "REQ-PW.yaml").unlink()

        def unlinked(root: Path) -> None:
            worker = root / "swc" / "safety" / "PlainWorker.yaml"
            held = read_yaml(worker)
            held["satisfies"] = [link for link in held["satisfies"] if link != "REQ-PW@1"]
            write_yaml(worker, held)

        whole = outcome_delta(tmp_path / "whole", SAFETY_MODEL_ROOT, removed_whole, prepare=prepare)
        link = outcome_delta(tmp_path / "link", SAFETY_MODEL_ROOT, unlinked, prepare=prepare)
        return (
            safety_verdict(whole[0], whole[1], staged=whole[2]),
            safety_verdict(link[0], link[1], staged=link[2]),
        )

    def test_neither_asks_when_another_requirement_holds_the_level(self, tmp_path: Path) -> None:
        whole, link = self._both_ways(tmp_path, keep_a_duplicate=True)

        assert whole.changes == ()
        assert link.changes == ()

    def test_both_ask_when_nothing_else_holds_it(self, tmp_path: Path) -> None:
        whole, link = self._both_ways(tmp_path, keep_a_duplicate=False)

        assert {change.kind for change in whole.changes} == {legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION}
        assert {change.kind for change in link.changes} == {legacy_authorization.SafetyChangeKind.LOWER_ALLOCATION}
