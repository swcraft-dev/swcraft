"""Where the editing engine stores a created element, and what a create refuses about storage, for every layer.

Each case is a create of one element kind into a model committed through the engine: a file name another element
holds, an identity already declared under another file name, an unparseable file in the layer, a storage
declaration moved by a perturbed registry, and a placement value the kernel's path policy refuses. A refusal is
asserted as the engine answers it (``engine_refusal.refused``).
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from engine_model import (
    application_component,
    commit,
    commit_on_scaffold,
    create,
    float32_types,
    partition_operations,
    requirement,
    root_member,
    sender_receiver,
    timed_runnable,
)
from engine_refusal import fields_named, refused
from swcraft_tools.contract import load_binding, load_contract
from swcraft_tools.model_registry import (
    ModelRegistry,
    build_model_registry,
    compose_storage_path,
    path_refusal,
    production_registry,
    use_registry,
)
from swcraft_tools.model_state import StorageAddress, free_storage_path
from swcraft_tools.reader import find_element_file
from swcraft_tools.yaml_load import load_yaml_document


def _component(name: str, runnable: str, ports: list[dict[str, str]]) -> dict[str, Any]:
    return create("swc", name, application_component(name, runnables=[timed_runnable(runnable)], ports=ports))


def _swc(name: str, group: str = "probe") -> dict[str, Any]:
    return create("swc", name, application_component(name, group))


def _connector(name: str, ports: tuple[str, str]) -> dict[str, Any]:
    value = {"name": name, "from": {"swc": "Sensor", "port": ports[0]}, "to": {"swc": "Control", "port": ports[1]}}
    return create("connectors", name, value)


#: Per kind: its layer, a create of an element of it by name, and the probe's name. A connector takes a port pair
#: of its own, so the occupant and the probe never join the same two ports.
KINDS: dict[str, tuple[str, Callable[[str], dict[str, Any]], str]] = {
    "swc": ("swc", _swc, "ProbeSWC"),
    "sender_receiver": (
        "interfaces",
        lambda name: create(
            "interfaces",
            name,
            {
                "name": name,
                "kind": "sender_receiver",
                "data_elements": [{"name": "v", "implementation_type": "float32"}],
            },
        ),
        "IProbe",
    ),
    "client_server": (
        "interfaces",
        lambda name: create(
            "interfaces",
            name,
            {
                "name": name,
                "kind": "client_server",
                "operations": [
                    {"name": "Read", "arguments": [{"name": "a", "direction": "in", "implementation_type": "float32"}]}
                ],
            },
        ),
        "IProbeService",
    ),
    "requirement": ("requirements", lambda name: requirement(name, "Probe", "Probe requirement."), "REQ_PROBE_001"),
    "composition": (
        "compositions",
        lambda name: create("compositions", name, {"name": name, "title": "Probe composition"}),
        "ProbeComposition",
    ),
    "connector": (
        "connectors",
        lambda name: _connector(name, ("pOut", "rIn") if name.startswith("Probe") else ("pAux", "rAux")),
        "Probe_Connector",
    ),
    "task": (
        "tasks",
        lambda name: create(
            "tasks", name, {"name": name, "period": 0.05, "priority": 2, "partition": "P0", "wcet": "100us"}
        ),
        "Task_Probe",
    ),
    "sequence": (
        "sequences",
        lambda name: create(
            "sequences", name, {"name": name, "task": "T", "steps": [{"swc": "Sensor", "runnable": "SensorRun"}]}
        ),
        "probe_cycle",
    ),
    "base_type": (
        "base_types",
        lambda name: create(
            "base_types",
            name,
            {"name": name, "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8_t"},
        ),
        "ProbeType",
    ),
    "mapping_set": (
        "mapping_sets",
        lambda name: create(
            "mapping_sets", name, {"name": name, "maps": [{"application": "SpeedPhys", "implementation": "float32"}]}
        ),
        "ProbeMappingSet",
    ),
    "memory": (
        "hardware",
        lambda name: create(
            "hardware",
            name,
            {
                "name": name,
                "kind": "memory",
                "type": "RAM",
                "size": 4096,
                "accessible": ["CORE0"],
                "threshold": 0.5,
                "enforcement": "advisory",
            },
        ),
        "ProbePool",
    ),
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Every element a probe of :data:`KINDS` refers to: two components with two port pairs, a task, a partition."""
    ports = {"provide": ("pOut", "pAux"), "require": ("rIn", "rAux")}
    operations = [
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        _component(
            "Sensor",
            "SensorRun",
            [{"name": n, "direction": "provide", "interface": "ISpeed"} for n in ports["provide"]],
        ),
        _component(
            "Control",
            "ControlRun",
            [{"name": n, "direction": "require", "interface": "ISpeed"} for n in ports["require"]],
        ),
        root_member("Sensor"),
        root_member("Control"),
        *partition_operations("P0"),
        create(
            "tasks",
            "T",
            {
                "name": "T",
                "period": 0.01,
                "priority": 5,
                "partition": "P0",
                "runnables": [{"swc": "Sensor", "runnable": "SensorRun"}, {"swc": "Control", "runnable": "ControlRun"}],
            },
        ),
        create("application_types", "SpeedPhys", {"name": "SpeedPhys", "kind": "application_type"}),
    ]
    commit_on_scaffold(tmp_path / "model", *operations)
    return tmp_path


def _stored(project: Path, layer: str, identity: str) -> Path:
    found = find_element_file(str(project / "model"), layer, identity)
    assert found is not None, identity
    return Path(found)


def _declared(path: Path) -> Any:
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    return document.get("name", document.get("id"))


@pytest.mark.parametrize("case_only", [False, True], ids=["same-case", "case-only"])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_file_name_another_element_holds_takes_a_collision_suffix(project: Path, kind: str, case_only: bool) -> None:
    """The occupant keeps its file byte for byte and the create takes the nearest free ``~1``, on every filesystem."""
    layer, make, name = KINDS[kind]
    commit(project, make("Occupant"))
    occupant = _stored(project, layer, "Occupant")
    held = occupant.rename(occupant.with_name(f"{name.lower() if case_only else name}{occupant.suffix}"))
    before = held.read_bytes()

    commit(project, make(name))

    written = _stored(project, layer, name)
    assert written.name == f"{name}~1{held.suffix}"
    assert _declared(written) == name
    assert held.read_bytes() == before


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_identity_held_under_another_file_name_is_refused(project: Path, kind: str) -> None:
    layer, make, name = KINDS[kind]
    commit(project, make(name))
    stored = _stored(project, layer, name)
    stored.rename(stored.with_name(f"Elsewhere{stored.suffix}"))

    response = refused(project, make(name))

    assert response["error"] == "identity-conflict"
    assert response["addresses"] == [{"layer": layer, "element": name}]


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_unparseable_file_of_the_layer_refuses_a_create_naming_the_layer_and_the_file(
    project: Path, kind: str
) -> None:
    """The model on disk is what is wrong, so the create is refused and nothing is written."""
    layer, make, name = KINDS[kind]
    commit(project, make("Occupant"))
    directory = _stored(project, layer, "Occupant").parent
    (directory / "Broken.yaml").write_text("name: [unclosed\n", encoding="utf-8", newline="\n")

    response = refused(project, make(name))

    assert response["error"] == "consistency-violation"
    assert response["addresses"] == [{"layer": layer, "element": "Broken"}]


def _perturbed_registry(**storage_changes: dict[str, str]) -> ModelRegistry:
    """Return a registry over a deep copy of the shipped contract with the named layers' storage moved."""
    contract = copy.deepcopy(load_contract())
    for layer in contract["layers"]:
        if layer["name"] in storage_changes:
            layer["storage"].update(storage_changes[layer["name"]])
    return build_model_registry(contract=contract, binding=load_binding())


@pytest.fixture
def scaffold(tmp_path: Path) -> Path:
    """The scaffold alone: a perturbed storage would hide an element the shipped storage placed."""
    commit_on_scaffold(tmp_path / "model")
    return tmp_path


def _files(project: Path) -> list[str]:
    root = project / "model"
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def test_a_flat_layers_storage_perturbation_moves_the_file(scaffold: Path) -> None:
    with use_registry(_perturbed_registry(requirements={"directory": "deployments", "fileSuffix": ".yml"})):
        commit(scaffold, requirement("REQ_MOVED", "Moved", "Moved by the perturbation."))

    assert "deployments/REQ_MOVED.yml" in _files(scaffold)
    assert not any(path.startswith("requirements/") for path in _files(scaffold))


def test_a_nesting_layers_perturbation_keeps_the_placement_directory(scaffold: Path) -> None:
    with use_registry(_perturbed_registry(swc={"directory": "components"})):
        commit(scaffold, _swc("MovedSWC", group="moved"))

    assert "components/moved/MovedSWC.yaml" in _files(scaffold)


def test_outside_a_use_registry_block_the_shipped_storage_applies(scaffold: Path) -> None:
    with use_registry(_perturbed_registry(requirements={"directory": "deployments"})):
        pass

    commit(scaffold, requirement("REQ_SHIPPED", "Shipped", "Written under the shipped storage."))

    assert "requirements/REQ_SHIPPED.yaml" in _files(scaffold)


@pytest.mark.parametrize("group", [".", "A\x01B", "L" * 300], ids=["bare-dot", "control-character", "over-long"])
def test_the_kernel_composes_a_group_its_path_policy_refuses_and_the_engine_refuses_it(
    project: Path, group: str
) -> None:
    """``compose_storage_path`` validates nothing; ``path_refusal`` holds the policy the engine applies."""
    record = production_registry().storage("swc")

    composed = compose_storage_path(record, "ProbeSWC", {"group": group})

    assert composed == ("swc/ProbeSWC.yaml" if group == "." else f"swc/{group}/ProbeSWC.yaml")
    assert path_refusal(record, "ProbeSWC", {"group": group}, layer="swc") is not None
    response = refused(project, _swc("ProbeSWC", group=group))
    assert response["error"] == "schema-violation"
    assert fields_named(response) == ["group"]


def test_the_store_folds_a_bare_dot_group_into_the_layer_directory(tmp_path: Path) -> None:
    (tmp_path / "swc").mkdir()

    free = free_storage_path(
        StorageAddress(tmp_path, "swc", "ProbeDotSWC", {"group": "."}), registry=production_registry()
    )

    assert free.path == "swc/ProbeDotSWC.yaml"
