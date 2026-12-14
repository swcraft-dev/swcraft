"""The inter-runnable variables through the write paths.

``writer/elements.py``'s ``element_to_dict`` is what both importers, the component export and the editing
protocol's ``write_element`` write through. Guards a defect: a hand-written serializer once dropped a
component's ``variables`` and a runnable's access lists, and the writer once wrote them without checking the
names they emit. The serializer writes the three lists only when non-empty, over a component populating every
field of the ``swc`` layer; an engine edit of the component and the export's closure keep them;
``write_element`` refuses an illegal or overlong name before anything is written; the editing protocol creates,
updates and removes them, with an **empty** safety verdict beside the ordinary scope review.

**Not reached:** the ARXML, the importer, the component import's regimes and the differ; every rated
model's safety verdict (the safety rules read no variable, and one rated shape shows it); the
protocol's ``check-model`` findings beyond the one dangling access
(``test_inter_runnable_variable_validator.py``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
import yaml
from engine_model import commit, create, float32_types, remove, sender_receiver, update
from engine_refusal import model_tree, refused
from external_stubs_support import change, put
from fixed_uuids import fixed_uuid, without_uuids
from inter_runnable_variable_support import (
    COMPONENT,
    COMPONENT_FILE,
    FILTERED,
    LOGGER,
    MONITOR,
    PEAK,
    SPARE,
    WRITER,
    variable_model,
)
from swcraft_tools.component_exchange.closure import compute_closure
from swcraft_tools.component_exchange.export import _materialize_closure
from swcraft_tools.editing.authorization import ApprovalDecision
from swcraft_tools.editing.engine import HostChannel, handle_request
from swcraft_tools.model_registry import production_registry
from swcraft_tools.reader import read_swc_model
from swcraft_tools.schema import (
    CallReturnedEvent,
    DataEvent,
    InitEvent,
    OperationEvent,
    Port,
    PortComSpec,
    Runnable,
    SWComponent,
    TimingEvent,
)
from swcraft_tools.validator import check_cross_layer_consistency
from swcraft_tools.writer.elements import element_to_dict, write_element
from swcraft_tools.writer.write_checks import ReservedNameError


def _load(model_root: Path, relative: str = COMPONENT_FILE) -> dict[str, Any]:
    return yaml.safe_load((model_root / relative).read_text(encoding="utf-8"))


def _component(model_root: Path) -> SWComponent:
    (swc,) = (swc for swc in read_swc_model(str(model_root)) if swc.name == COMPONENT)
    return swc


def _variable_lists(document: dict[str, Any]) -> dict[str, Any]:
    """The three lists of a component document: its variables, and each runnable's two access lists."""
    return {
        "variables": document.get("variables", []),
        "accesses": {
            runnable["name"]: (runnable.get("reads_variables", []), runnable.get("writes_variables", []))
            for runnable in document["runnables"]
        },
    }


@pytest.fixture
def model(tmp_path: Path) -> Path:
    return variable_model(tmp_path / "model")


# The serializer


def _populated() -> SWComponent:
    """One component populating every field of every kind of the ``swc`` layer.

    Nothing here is meant to pass ``check-model``: the serializers do not judge, they write.
    """
    return SWComponent(
        name="Populated",
        type="service",
        description="Every field.",
        external=True,
        external_ref="/Elsewhere/Populated",
        external_dest="APPLICATION-SW-COMPONENT-TYPE",
        ports=[
            Port(
                name="pIn",
                direction="require",
                interface="IIn",
                observed_interface="IObserved",
                description="A port.",
                measures={"Speed": "REQ_M@1"},
                com_specs=[
                    PortComSpec(
                        data_element="Speed",
                        enable_update=True,
                        alive_timeout=0.5,
                        handle_never_received=True,
                        handle_timeout_type="replace",
                        handle_out_of_range="saturate",
                        uses_end_to_end_protection=False,
                        queue_length=4,
                        init=3,
                    )
                ],
                satisfies=["REQ_P@1"],
                uuid=fixed_uuid(2),
            )
        ],
        runnables=[
            Runnable(
                name="Run",
                min_start_interval=0.01,
                concurrent=True,
                events=[
                    TimingEvent(
                        type="timing",
                        period=0.01,
                        disabled_modes=[{"port": "pMode", "mode_group_ref": "/M/G", "mode_ref": "/M/G/OFF"}],
                        name="TMT_Stated",
                        uuid=fixed_uuid(4),
                    ),
                    InitEvent(type="init", name="INIT_Stated", uuid=fixed_uuid(5)),
                    OperationEvent(
                        type="operation", port="pServe", operation="Op", name="OIT_Stated", uuid=fixed_uuid(6)
                    ),
                    DataEvent(
                        type="data",
                        port="pIn",
                        element="Speed",
                        disabled_modes=[{"port": "pMode", "mode_group_ref": "/M/G", "mode_ref": "/M/G/OFF"}],
                        name="DRT_Stated",
                        uuid=fixed_uuid(7),
                    ),
                    CallReturnedEvent(
                        type="call_returned",
                        port="pCall",
                        operation="Op",
                        result="Returned",
                        name="ASRT_Stated",
                        uuid=fixed_uuid(8),
                    ),
                ],
                reads=[{"port": "pIn", "element": "Speed", "by": "value", "name": "R_Stated", "uuid": fixed_uuid(9)}],
                writes=[
                    {"port": "pOut", "element": "Speed", "by": "implicit", "name": "W_Stated", "uuid": fixed_uuid(10)}
                ],
                calls=[
                    {
                        "port": "pCall",
                        "operation": "Op",
                        "asynchronous": True,
                        "poll": True,
                        "result": "Polled",
                        "timeout": 0.5,
                        "name": "Call_Stated",
                        "uuid": fixed_uuid(11),
                    }
                ],
                reads_variables=[{"variable": "Shared", "name": "RV_Stated", "uuid": fixed_uuid(12)}],
                writes_variables=[{"variable": "Other", "name": "WV_Stated", "uuid": fixed_uuid(13)}],
                can_enter=[{"area": "Guard"}],
                runs_inside=[{"area": "Guard"}],
                description="A runnable.",
                symbol="Run_Symbol",
                wcet="400us",
                wcet_type="gross",
                satisfies=["REQ_R@1"],
                uuid=fixed_uuid(3),
            )
        ],
        variables=[
            {
                "name": "Shared",
                "access": "implicit",
                "application_type": "VehicleSpeed",
                "init": 0,
                "description": "A variable.",
                "sw_calibration_access": "read_only",
                "uuid": fixed_uuid(14),
            },
            {"name": "Other", "access": "explicit", "implementation_type": "uint8", "init": [1, 2]},
        ],
        exclusive_areas=[{"name": "Guard", "description": "An area.", "uuid": fixed_uuid(15)}],
        memory={"RAM0": 64},
        asil="B",
        handle_termination_and_restart="no_support",
        data_type_mappings=["SpeedMapping"],
        behavior_name="PopulatedBehaviour",
        package="Chassis",
        satisfies=["REQ_C@1"],
        # The AUTOSAR UUID, a stated value, written last.
        uuid=fixed_uuid(1),
    )


class TestTheHandWrittenSerializer:
    def test_it_writes_the_fixture_s_three_lists_in_field_order(self, model: Path) -> None:
        written = element_to_dict(_component(model))

        assert _variable_lists(written) == _variable_lists(_load(model))
        assert list(written).index("variables") == list(written).index("runnables") + 1
        (monitor,) = (runnable for runnable in written["runnables"] if runnable["name"] == MONITOR)
        assert list(monitor) == ["name", "events", "reads_variables", "writes_variables", "uuid"]

    def test_a_component_without_them_writes_no_key(self) -> None:
        written = element_to_dict(SWComponent(name="Plain", runnables=[Runnable(name="Run")]))

        assert "variables" not in written
        assert list(written["runnables"][0]) == ["name", "events"]

    def test_an_access_writes_its_name_only_when_stated(self, model: Path) -> None:
        (logger,) = (runnable for runnable in _component(model).runnables if runnable.name == LOGGER)
        (monitor,) = (runnable for runnable in _component(model).runnables if runnable.name == MONITOR)

        assert element_to_dict(logger)["reads_variables"] == [
            {"variable": FILTERED, "name": "RV_Logged", "uuid": "40fe081c-54b1-471b-951a-dc86acf7a573"}
        ]
        assert element_to_dict(monitor)["writes_variables"] == [
            {"variable": PEAK, "uuid": "0660a975-ee0a-43f2-a7ad-ed7aee4a6312"}
        ]

    def test_the_written_file_is_the_serializers_document(self, tmp_path: Path) -> None:
        swc = _populated()
        written = Path(write_element(str(tmp_path), "swc/chassis/Populated.yaml", swc, create=True))

        assert written.read_text(encoding="utf-8") == yaml.safe_dump(
            element_to_dict(swc), default_flow_style=False, sort_keys=False
        )

    def test_the_populated_component_really_populates_every_declared_field(self) -> None:
        """The populated component writes every declared field of the ``swc`` layer's kinds.

        ``element_to_dict`` omits a field at an omittable default, so the equality alone cannot state it;
        derived from the shipped registry, so a new field written by neither serializer fails by name.
        **Not reached:** that the value is a meaningful one.
        """
        document = element_to_dict(_populated())
        runnables = document["runnables"]
        events = [event for runnable in runnables for event in runnable["events"]]
        com_specs = [entry for port in document["ports"] for entry in port["com_specs"]]

        def keys(entries: list[dict[str, Any]]) -> set[str]:
            return {key for entry in entries for key in entry}

        written: dict[str, set[str]] = {
            "swc": set(document),
            "port": keys(document["ports"]),
            "port_com_spec": keys(com_specs),
            "runnable": keys(runnables),
            "timing_event": keys([event for event in events if event["type"] == "timing"]),
            "disabled_mode": keys([mode for event in events for mode in event.get("disabled_modes", [])]),
            "init_event": keys([event for event in events if event["type"] == "init"]),
            "operation_event": keys([event for event in events if event["type"] == "operation"]),
            "data_event": keys([event for event in events if event["type"] == "data"]),
            "call_returned_event": keys([event for event in events if event["type"] == "call_returned"]),
            "data_read": keys([read for runnable in runnables for read in runnable["reads"]]),
            "data_write": keys([write for runnable in runnables for write in runnable["writes"]]),
            "operation_call": keys([call for runnable in runnables for call in runnable["calls"]]),
            "variable": keys(document["variables"]),
            "variable_read": keys([read for runnable in runnables for read in runnable["reads_variables"]]),
            "variable_write": keys([write for runnable in runnables for write in runnable["writes_variables"]]),
            "exclusive_area": keys(document["exclusive_areas"]),
            "can_enter_area": keys([entry for runnable in runnables for entry in runnable["can_enter"]]),
            "runs_inside_area": keys([entry for runnable in runnables for entry in runnable["runs_inside"]]),
        }
        layer = next(facts for facts in production_registry().layers if facts.name == "swc")

        assert {kind.kind for kind in layer.kinds} == set(written)
        for kind in layer.kinds:
            declared = {field.name for field in kind.fields if not field.placement}
            missing = declared - written[kind.kind]
            assert not missing, (
                f"`_populated()` leaves {sorted(missing)} of `{kind.id}` at a default, so the serializer "
                "equality above compares two documents that are both missing it. Populate it here."
            )


# An engine edit of the component


#: A declared memory, so the two budget edits have a pool to name: advisory, so the fixture's other components may
#: leave it unbudgeted.
RAM0: dict[str, Any] = {
    "name": "RAM0",
    "kind": "memory",
    "type": "RAM",
    "size": 4096,
    "accessible": ["CORE0"],
    "threshold": 0.8,
    "enforcement": "advisory",
}

#: A requirement the trace-link edit can link the component to.
REQUIREMENT: dict[str, Any] = {
    "id": "REQ_SPEED_001",
    "title": "Estimate the vehicle speed",
    "description": "The component shall estimate the vehicle speed.",
    "req_type": "req",
    "version": 1,
    "source": "architecture",
}

_OTHER = create("swc", COMPONENT, {"name": "Other"}, [{"field": "runnables"}, {"member": "Other"}])
_BUDGET = [create("hardware", "RAM0", RAM0), create("swc", COMPONENT, 64, [{"field": "memory"}, {"key": "RAM0"}])]
_LINK = "REQ_SPEED_001@1"


def _other_event(event: dict[str, Any]) -> dict[str, Any]:
    path = [{"field": "runnables"}, {"member": "Other"}, {"field": "events"}, {"member": event}]
    return create("swc", COMPONENT, event, path)


#: An engine edit of each shape that rewrites an existing component's file, keyed by what it adds or changes:
#: ``(setup, edit)``, committed in turn.
REWRITING_EDITS: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {
    "a-port": (
        [*float32_types(), sender_receiver("ISpeed", "speed", "float32")],
        create(
            "swc",
            COMPONENT,
            {"name": "pSpeed", "direction": "require", "interface": "ISpeed"},
            [{"field": "ports"}, {"member": "pSpeed"}],
        ),
    ),
    "a-runnable": ([], _OTHER),
    "a-timing-event": ([_OTHER], _other_event({"type": "timing", "period": 0.02})),
    "an-init-event": ([_OTHER], _other_event({"type": "init"})),
    "a-memory-budget": (_BUDGET, update("swc", COMPONENT, [{"field": "memory"}, {"key": "RAM0"}], 128)),
    "no-memory-budget": (_BUDGET, remove("swc", COMPONENT, [{"field": "memory"}, {"key": "RAM0"}])),
    "a-trace-link": (
        [create("requirements", REQUIREMENT["id"], REQUIREMENT)],
        create("swc", COMPONENT, _LINK, [{"field": "satisfies"}, {"member": _LINK}]),
    ),
}


class TestEveryRewritingEditKeepsTheVariables:
    """An engine edit of the component keeps the variables and every access it does not name."""

    @pytest.mark.parametrize("shape", sorted(REWRITING_EDITS))
    def test_it_keeps_the_variables_and_every_access(self, project: Path, shape: str) -> None:
        setup, edit = REWRITING_EDITS[shape]
        if setup:
            commit(project, *setup)
        before = _variable_lists(_load(project / "model"))
        assert before["variables"] and before["accesses"][MONITOR][0]

        commit(project, edit)

        after = _variable_lists(_load(project / "model"))
        assert after["variables"] == before["variables"]
        for runnable, accesses in before["accesses"].items():
            assert after["accesses"][runnable] == accesses


# The component export's closure


class TestTheComponentExportClosure:
    def test_the_materialized_component_keeps_the_variables_and_every_access(self, model: Path, tmp_path: Path) -> None:
        """The mini model ``_materialize_closure`` writes keeps the variables and accesses."""
        root = tmp_path / "closure"
        _materialize_closure(compute_closure(str(model), COMPONENT), root)

        (component_file,) = (root / "swc").rglob(f"{COMPONENT}.yaml")
        assert _variable_lists(yaml.safe_load(component_file.read_text(encoding="utf-8"))) == _variable_lists(
            _load(model)
        )


# The write-path name guards


def _with(model_root: Path, mutate: Any) -> SWComponent:
    document = _load(model_root)
    mutate(document)
    return SWComponent.model_validate(document)


def _runnable_of(document: dict[str, Any], name: str) -> dict[str, Any]:
    (runnable,) = (runnable for runnable in document["runnables"] if runnable["name"] == name)
    return runnable


class TestTheWritePathGuards:
    def test_an_illegal_variable_name_is_refused_before_anything_is_written(self, model: Path) -> None:
        swc = _with(model, lambda document: document["variables"].append({**document["variables"][2], "name": "a b"}))
        before = model_tree(model)

        with pytest.raises(ValueError, match="variable name") as raised:
            write_element(str(model), COMPONENT_FILE, swc)

        assert not isinstance(raised.value, ReservedNameError)
        assert "'a b'" in str(raised.value)
        assert model_tree(model) == before

    def test_an_illegal_stated_access_name_is_refused(self, model: Path) -> None:
        swc = _with(model, lambda document: _runnable_of(document, LOGGER)["reads_variables"][0].update(name="RV a"))
        before = model_tree(model)

        with pytest.raises(ValueError, match="stated name"):
            write_element(str(model), COMPONENT_FILE, swc)

        assert model_tree(model) == before

    @pytest.mark.parametrize(("list_name", "prefix"), [("reads_variables", "RV_"), ("writes_variables", "WV_")])
    def test_an_overlong_derived_access_name_is_refused(self, model: Path, list_name: str, prefix: str) -> None:
        long_name = "V" * 126

        def mutate(document: dict[str, Any]) -> None:
            document["variables"].append({"name": long_name, "access": "explicit", "implementation_type": "uint8"})
            _runnable_of(document, WRITER).setdefault(list_name, []).append({"variable": long_name})

        swc = _with(model, mutate)
        before = model_tree(model)

        with pytest.raises(ValueError, match=f"{prefix}{long_name}"):
            write_element(str(model), COMPONENT_FILE, swc)

        assert model_tree(model) == before

    def test_a_derived_access_name_on_its_budget_is_written(self, model: Path) -> None:
        name = "V" * 125

        def mutate(document: dict[str, Any]) -> None:
            document["variables"].append({"name": name, "access": "explicit", "implementation_type": "uint8"})
            _runnable_of(document, WRITER)["writes_variables"].append({"variable": name})

        write_element(str(model), COMPONENT_FILE, _with(model, mutate))

        assert {"variable": name} in _runnable_of(_load(model), WRITER)["writes_variables"]

    def test_a_stated_name_replaces_the_derived_form_and_is_not_charged_its_budget(self, model: Path) -> None:
        long_name = "V" * 126

        def mutate(document: dict[str, Any]) -> None:
            document["variables"].append({"name": long_name, "access": "explicit", "implementation_type": "uint8"})
            _runnable_of(document, WRITER)["writes_variables"].append({"variable": long_name, "name": "WV_Long"})

        write_element(str(model), COMPONENT_FILE, _with(model, mutate))

        assert {"variable": long_name, "name": "WV_Long"} in _runnable_of(_load(model), WRITER)["writes_variables"]

    def test_a_stated_access_name_equal_to_a_derived_one_is_refused_as_a_collision(self, model: Path) -> None:
        swc = _with(
            model, lambda document: _runnable_of(document, MONITOR)["writes_variables"][0].update(name=f"RV_{PEAK}")
        )

        with pytest.raises(ReservedNameError, match=f"RV_{PEAK}"):
            write_element(str(model), COMPONENT_FILE, swc)

    def test_a_variable_init_the_dump_cannot_write_is_refused_as_the_rule(self, model: Path) -> None:
        swc = _with(model, lambda document: document["variables"][1].update(init=10**5000))
        before = model_tree(model)

        with pytest.raises(ReservedNameError, match="interface.init-unwritable-integer") as raised:
            write_element(str(model), COMPONENT_FILE, swc)

        assert f"variable '{PEAK}'" in str(raised.value)
        assert model_tree(model) == before


# The editing protocol


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The variable fixture as a project: the ``examples/basic`` manifest beside it."""
    root = tmp_path / "variable-project"
    root.mkdir()
    manifest = yaml.safe_load(fixtures.BASE_MANIFEST.read_text(encoding="utf-8"))
    (root / "swcraft.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8", newline="\n")
    variable_model(root / "model")
    return root


class _Review:
    """A host that approves the delta, DECLINES any safety question, and records what it was shown."""

    def __init__(self) -> None:
        self.proposals: list[Any] = []

    def __call__(self, proposal: Any) -> ApprovalDecision:
        self.proposals.append(proposal)
        return ApprovalDecision(
            change_set_id=proposal.change_set_id, baseline=proposal.baseline, approved=True, safety_approved=False
        )


def _change_set(
    project: Path,
    operations: list[dict[str, Any]],
    review: _Review | None = None,
    approved_scope: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    token = handle_request({"operation": "discover"}, project=str(project))["baseline"]
    return handle_request(
        {"operation": "change_set", "baseline": token, "intent": "variable edit", "operations": operations},
        project=str(project),
        host=HostChannel(
            review=review or _Review(),
            approved_scope=approved_scope,
            scope_id=None if approved_scope is None else "turn-1",
        ),
    )


def _variable_address(name: str | None = None, *tail: dict[str, Any]) -> dict[str, Any]:
    path: list[dict[str, Any]] = [{"field": "variables"}]
    if name is not None:
        path.append({"member": name})
    return {"layer": "swc", "element": COMPONENT, "path": [*path, *tail]}


def _access_address(runnable: str, list_name: str, variable: str, *tail: dict[str, Any]) -> dict[str, Any]:
    return {
        "layer": "swc",
        "element": COMPONENT,
        "path": [{"field": "runnables"}, {"member": runnable}, {"field": list_name}, {"member": variable}, *tail],
    }


def _create(address: dict[str, Any], value: Any) -> dict[str, Any]:
    return {"operation": "create", "address": address, "value": value}


def _update(address: dict[str, Any], value: Any) -> dict[str, Any]:
    return {"operation": "update", "address": address, "value": value}


def _remove(address: dict[str, Any]) -> dict[str, Any]:
    return {"operation": "remove", "address": address}


def _variables(project: Path) -> list[dict[str, Any]]:
    return without_uuids(_load(project / "model").get("variables", []))


def _accesses(project: Path, runnable: str, list_name: str) -> list[dict[str, Any]]:
    return without_uuids(_runnable_of(_load(project / "model"), runnable).get(list_name, []))


def _findings(project: Path) -> list[Any]:
    return list(check_cross_layer_consistency(str(project / "model")).records)


NEW_VARIABLE: dict[str, Any] = {"name": "ResetRequest", "access": "explicit", "implementation_type": "uint8", "init": 0}


class TestTheProtocolOnAVariable:
    def test_a_create_with_no_refusal_and_no_finding(self, project: Path) -> None:
        response = _change_set(project, [_create(_variable_address(NEW_VARIABLE["name"]), NEW_VARIABLE)])

        assert response["status"] == "committed", response
        assert _variables(project)[-1] == NEW_VARIABLE
        assert _findings(project) == []

    def test_an_access_change_is_an_update(self, project: Path) -> None:
        response = _change_set(project, [_update(_variable_address(SPARE, {"field": "access"}), "implicit")])

        assert response["status"] == "committed", response
        assert _variables(project)[2] == {"name": SPARE, "access": "implicit", "implementation_type": "uint8"}

    def test_an_init_and_a_description_are_updates(self, project: Path) -> None:
        response = _change_set(
            project,
            [
                _update(_variable_address(SPARE, {"field": "init"}), 7),
                _update(_variable_address(SPARE, {"field": "description"}), "Spare."),
            ],
        )

        assert response["status"] == "committed", response
        assert _variables(project)[2]["init"] == 7
        assert _variables(project)[2]["description"] == "Spare."

    def test_a_rename_by_update_is_refused(self, project: Path) -> None:
        response = refused(project, _update(_variable_address(SPARE, {"field": "name"}), "Renamed"))

        assert response.get("error") == "immutable-field", response

    def test_a_rename_is_a_remove_and_a_create(self, project: Path) -> None:
        renamed = {"name": "SpareCount", "access": "explicit", "implementation_type": "uint8"}

        response = _change_set(
            project, [_remove(_variable_address(SPARE)), _create(_variable_address("SpareCount"), renamed)]
        )

        assert response["status"] == "committed", response
        assert [variable["name"] for variable in _variables(project)] == [FILTERED, PEAK, "SpareCount"]

    def test_a_remove(self, project: Path) -> None:
        response = _change_set(project, [_remove(_variable_address(SPARE))])

        assert response["status"] == "committed", response
        assert [variable["name"] for variable in _variables(project)] == [FILTERED, PEAK]

    def test_removing_a_variable_an_access_names_is_refused_at_pass_d(self, project: Path) -> None:
        """The dangling access: every entry naming the removed variable is the broken reference."""
        response = refused(project, _remove(_variable_address(PEAK)))

        assert response.get("error") == "broken-reference", response
        assert f"declares no variable '{PEAK}'" in response["message"], response

    def test_a_read_answers_the_full_values(self, project: Path) -> None:
        response = handle_request({"operation": "read", "address": _variable_address(SPARE)}, project=str(project))

        assert response["value"] == {
            "name": SPARE,
            "access": "explicit",
            "application_type": None,
            "implementation_type": "uint8",
            "init": None,
            "description": "",
            "sw_calibration_access": None,
            "uuid": "8362dad5-14d3-416d-b88b-ea815ba33390",
        }


class TestTheProtocolOnAnAccess:
    @pytest.mark.parametrize(("list_name", "runnable"), [("reads_variables", WRITER), ("writes_variables", LOGGER)])
    def test_a_create(self, project: Path, list_name: str, runnable: str) -> None:
        response = _change_set(project, [_create(_access_address(runnable, list_name, PEAK), {"variable": PEAK})])

        assert response["status"] == "committed", response
        assert _accesses(project, runnable, list_name) == [{"variable": PEAK}]
        assert _findings(project) == []

    def test_a_stated_name_is_an_update_and_clearing_it_is_one_too(self, project: Path) -> None:
        address = _access_address(MONITOR, "writes_variables", PEAK, {"field": "name"})

        response = _change_set(project, [_update(address, "WV_Peak")])
        assert response["status"] == "committed", response
        assert _accesses(project, MONITOR, "writes_variables") == [{"variable": PEAK, "name": "WV_Peak"}]

        response = _change_set(project, [_update(address, None)])
        assert response["status"] == "committed", response
        assert _accesses(project, MONITOR, "writes_variables") == [{"variable": PEAK}]

    def test_repointing_an_access_by_update_is_refused(self, project: Path) -> None:
        response = refused(
            project, _update(_access_address(MONITOR, "reads_variables", PEAK, {"field": "variable"}), SPARE)
        )

        assert response.get("error") == "immutable-field", response

    @pytest.mark.parametrize(
        ("runnable", "list_name", "variable", "kept"),
        [
            (MONITOR, "reads_variables", PEAK, [{"variable": FILTERED}]),
            (MONITOR, "writes_variables", PEAK, []),
        ],
    )
    def test_a_remove(self, project: Path, runnable: str, list_name: str, variable: str, kept: list[Any]) -> None:
        response = _change_set(project, [_remove(_access_address(runnable, list_name, variable))])

        assert response["status"] == "committed", response
        assert _accesses(project, runnable, list_name) == kept

    def test_an_access_to_a_variable_created_in_the_same_change_set(self, project: Path) -> None:
        response = _change_set(
            project,
            [
                _create(_variable_address(NEW_VARIABLE["name"]), NEW_VARIABLE),
                _create(
                    _access_address(WRITER, "writes_variables", NEW_VARIABLE["name"]), {"variable": "ResetRequest"}
                ),
                _create(_access_address(LOGGER, "reads_variables", NEW_VARIABLE["name"]), {"variable": "ResetRequest"}),
            ],
        )

        assert response["status"] == "committed", response
        assert {"variable": "ResetRequest"} in _accesses(project, WRITER, "writes_variables")
        assert _findings(project) == []

    def test_an_illegal_stated_access_name_is_refused_with_its_code(self, project: Path) -> None:
        response = refused(
            project, _update(_access_address(LOGGER, "reads_variables", FILTERED, {"field": "name"}), "RV a")
        )

        assert response.get("error") == "invalid-identifier", response

    def test_a_variable_init_the_dump_cannot_write_is_refused_as_the_rule_s_code(self, project: Path) -> None:
        response = refused(project, _update(_variable_address(PEAK, {"field": "init"}), 10**5000))

        assert response.get("error") == "consistency-violation", response


# The authorization boundary: an empty safety verdict, the ordinary review


def _rated(project: Path) -> None:
    """Rate the component and link a rated requirement, so the safety guard has levels to compare."""
    put(project / "model", "requirements/REQ_SPEED_001.yaml", {**REQUIREMENT, "asil": "B"})
    change(
        project / "model",
        COMPONENT_FILE,
        lambda document: document.update({"asil": "B", "satisfies": ["REQ_SPEED_001@1"]}),
    )


#: The acts, each as a list of operations against the fixture.
SAFETY_CASES: dict[str, list[dict[str, Any]]] = {
    "create a variable": [_create(_variable_address(NEW_VARIABLE["name"]), NEW_VARIABLE)],
    "change a variable's access": [_update(_variable_address(SPARE, {"field": "access"}), "implicit")],
    "remove a variable": [_remove(_variable_address(SPARE))],
    "create a read": [_create(_access_address(WRITER, "reads_variables", PEAK), {"variable": PEAK})],
    "remove a write": [_remove(_access_address(MONITOR, "writes_variables", PEAK))],
}


class TestNoSafetyQuestionAndTheOrdinaryReview:
    @pytest.mark.parametrize("case", sorted(SAFETY_CASES))
    def test_the_safety_verdict_is_empty_and_a_declined_answer_still_commits(self, project: Path, case: str) -> None:
        operations = SAFETY_CASES[case]
        _rated(project)
        assert _findings(project) == []
        review = _Review()

        response = _change_set(project, operations, review)

        assert response["status"] == "committed", response
        (proposal,) = review.proposals
        assert proposal.safety.changes == ()
        assert len(proposal.delta) == len(operations)

    @pytest.mark.parametrize("case", sorted(SAFETY_CASES))
    def test_an_empty_scope_refuses_it(self, project: Path, case: str) -> None:
        before = model_tree(project / "model")

        response = _change_set(project, SAFETY_CASES[case], approved_scope=[])

        assert response.get("error") == "unauthorized-delta", response
        assert model_tree(project / "model") == before

    @pytest.mark.parametrize("case", sorted(SAFETY_CASES))
    def test_the_scope_that_covers_it_commits(self, project: Path, case: str) -> None:
        operations = SAFETY_CASES[case]
        scope = [{"operation": operation["operation"], "address": operation["address"]} for operation in operations]

        response = _change_set(project, operations, approved_scope=scope)

        assert response["status"] == "committed", response
