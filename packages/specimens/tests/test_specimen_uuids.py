"""The generator's UUIDs: one on every carrier it emits, last, canonical, deterministic and distinct.

The carrier table is held to SWCraft's model-contract file, read as JSON data: the generator never imports SWCraft.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from swcraft_specimens.architecture import build_architecture
from swcraft_specimens.contract import SCHEMAS
from swcraft_specimens.deterministic import SplitMix64
from swcraft_specimens.emit import build_file_map
from swcraft_specimens.packaged import preset_path
from swcraft_specimens.placement import architecture_to_project, build_placement
from swcraft_specimens.preset import load_preset
from swcraft_specimens.sidecar import project_tree_sha256
from swcraft_specimens.specimen.build import build_project
from swcraft_specimens.uuids import (
    CARRIERS,
    CONTRACT_KINDS,
    carrier_uuid,
    preset_uuid_seed,
    specimen_uuid_seed,
)
from tests.oracle.new_kinds import project_with_later_kinds
from tests.oracle.sidecar_golden import UUID_LINE
from tests.oracle.specimen_helpers import load_specimen

MODEL_CONTRACT = Path(__file__).parents[3] / "packages/tools/src/swcraft_tools/model_contract/model-contract.json"

#: The passport specimen whose file map the emission tests read beside the ``small`` preset's: of the packaged
#: specimens, the one that emits the most carrier kinds.
SPECIMEN = "shapes"

CANONICAL_V4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")

#: Each member collection's kind, by the kind of the mapping that holds it.
_MEMBERS: dict[str, dict[str, str]] = {
    "swc.swc": {"ports": "swc.port", "runnables": "swc.runnable"},
    "swc.runnable": {
        "events": "swc.timing_event",
        "reads": "swc.data_read",
        "writes": "swc.data_write",
        "calls": "swc.operation_call",
    },
    "interfaces.sender_receiver": {"data_elements": "interfaces.data_element"},
    "interfaces.client_server": {"operations": "interfaces.operation"},
    "interfaces.operation": {"arguments": "interfaces.argument"},
    "compositions.composition": {
        "ports": "compositions.port",
        "members": "compositions.member",
        "delegations": "compositions.delegation",
    },
    "data_types.implementation_record": {"elements": "data_types.implementation_element"},
    "data_types.texttable": {"entries": "data_types.table_entry"},
    "data_types.mapping_set": {"maps": "data_types.map"},
    "tasks.task": {"runnables": "tasks.runnable_reference"},
    "sequences.sequence": {"steps": "sequences.step"},
}

#: The kind of a layer's element: fixed, or ``<prefix>.<the element's kind>``.
_FIXED = {
    "requirements": "requirements.requirement",
    "compositions": "compositions.composition",
    "swc": "swc.swc",
    "connectors": "connectors.connector",
    "tasks": "tasks.task",
    "sequences": "sequences.sequence",
    "data_types/units": "data_types.unit",
    "data_types/constraints": "data_types.data_constr",
    "data_types/mapping_sets": "data_types.mapping_set",
}
_BY_KIND = {
    "interfaces": "interfaces",
    "hardware": "hardware",
    "data_types/base": "data_types",
    "data_types/implementation": "data_types",
    "data_types/application": "data_types",
    "data_types/compu_methods": "data_types",
}

Visit = tuple[str, dict[str, Any], tuple[str, ...]]


def _members(kind: str, value: dict[str, Any], address: tuple[str, ...]) -> Iterator[Visit]:
    yield kind, value, address
    for key, member_kind in _MEMBERS.get(kind, {}).items():
        for index, member in enumerate(value.get(key, [])):
            identity = member["name"] if "name" in member and member_kind != "tasks.runnable_reference" else str(index)
            yield from _members(member_kind, member, (*address, key, identity))
    if kind == "connectors.connector":
        for end in ("from", "to"):
            yield "connectors.endpoint", value[end], (*address, end)


def mappings(files: dict[str, bytes]) -> Iterator[Visit]:
    """Every model mapping of a file map: its schema kind, its value and its carrier address."""
    for path, data in files.items():
        if not path.startswith("model/") or not path.endswith(".yaml"):
            continue
        parts = path.split("/")
        layer = "/".join(parts[1:3]) if parts[1] == "data_types" else parts[1]
        value = yaml.safe_load(data.decode("utf-8"))
        kind = _FIXED[layer] if layer in _FIXED else f"{_BY_KIND[layer]}.{value['kind']}"
        contract_kind = CONTRACT_KINDS[kind]
        assert contract_kind is not None
        identity = value["id"] if layer == "requirements" else value["name"]
        yield from _members(kind, value, (contract_kind.split(".")[0], identity))


def _small(name: str = "small") -> tuple[bytes, dict[str, bytes]]:
    preset = load_preset(preset_path(name))
    rng = SplitMix64(preset.seed)
    architecture = build_architecture(preset, rng)
    project = architecture_to_project(build_placement(architecture, preset, rng), preset)
    return preset_uuid_seed(preset.name, preset.seed), build_file_map(project)


@cache
def outputs() -> tuple[tuple[bytes, dict[str, bytes]], ...]:
    """The file maps the emission tests read, each with the UUID seed it was built from.

    The ``small`` preset's, :data:`SPECIMEN`'s and the tiny project's with every later kind. The specimen's seed is
    taken here from its emitted model files with every ``uuid`` line removed, independently of the builder's.
    """
    # The tiny project is read because neither the ``small`` preset nor any packaged specimen emits an
    # implementation record (with its elements) or a texttable compu method.
    specimen = build_file_map(build_project(load_specimen(SPECIMEN)))
    later = project_with_later_kinds()
    assert later.uuid_seed is not None
    return (
        _small(),
        (specimen_uuid_seed(model_sha256_without_uuids(specimen)), specimen),
        (later.uuid_seed, build_file_map(later)),
    )


def model_sha256_without_uuids(files: dict[str, bytes]) -> str:
    """The tree digest of the model files of *files*, every ``uuid`` line removed."""
    return project_tree_sha256({p: UUID_LINE.sub(b"", d) for p, d in files.items() if p.startswith("model/")})


def uuids_of(files: dict[str, bytes]) -> list[str]:
    return [value["uuid"] for _, value, _ in mappings(files) if "uuid" in value]


def test_every_carrier_ends_with_its_uuid_at_its_address() -> None:
    visited = set()
    for seed, files in outputs():
        for kind, value, address in mappings(files):
            if kind in CARRIERS:
                visited.add(kind)
                assert list(value)[-1] == "uuid", (kind, address)
                assert value["uuid"] == carrier_uuid(seed, address), (kind, address)
    assert visited == set(CARRIERS)


def test_no_non_carrier_holds_a_uuid() -> None:
    seen = set()
    for _, files in outputs():
        for kind, value, address in mappings(files):
            if kind not in CARRIERS:
                seen.add(kind)
                assert "uuid" not in value, (kind, address)
    assert {"requirements.requirement", "sequences.sequence", "hardware.core", "connectors.endpoint"} <= seen


def test_every_value_is_canonical_and_distinct_within_its_model() -> None:
    for _, files in outputs():
        values = uuids_of(files)
        assert values
        assert all(CANONICAL_V4.fullmatch(v) and str(uuid.UUID(v)) == v for v in values)
        assert len(set(values)) == len(values)


def test_two_runs_are_byte_identical_and_two_presets_share_no_value() -> None:
    _, small = _small()
    assert _small()[1] == small
    _, medium = _small("medium")
    assert not set(uuids_of(small)) & set(uuids_of(medium))


def test_the_preset_seed_keeps_apart_two_names_of_one_seed() -> None:
    address = ("swc", "Swc0001")
    assert carrier_uuid(preset_uuid_seed("a", 1), address) != carrier_uuid(preset_uuid_seed("b", 1), address)
    assert carrier_uuid(specimen_uuid_seed("0" * 64), address) != carrier_uuid(preset_uuid_seed("a", 1), address)


# --- the carrier table, held to SWCraft's model contract read as data -----------------------------


@cache
def contract_kinds() -> dict[str, bool]:
    """Every contract kind id (``<layer>.<kind>``) and whether it declares a ``uuid`` field, ``field:<id>.uuid``."""
    document = json.loads(MODEL_CONTRACT.read_text(encoding="utf-8"))
    declared = {}
    for kind in (kind for layer in document["layers"] for kind in layer["kinds"]):
        name = kind["id"].removeprefix("kind:")
        uuids = [field["id"] for field in kind["fields"] if field["id"].endswith(".uuid")]
        assert uuids in ([], [f"field:{name}.uuid"]), (name, uuids)
        declared[name] = bool(uuids)
    return declared


def test_the_kind_map_is_total_over_the_schemas_and_names_contract_kinds() -> None:
    assert set(CONTRACT_KINDS) == set(SCHEMAS)
    assert {k for k in CONTRACT_KINDS.values() if k is not None} <= set(contract_kinds())


def test_the_carriers_are_exactly_the_schema_kinds_the_contract_gives_a_uuid() -> None:
    declared = {
        kind for kind, contract_kind in CONTRACT_KINDS.items() if contract_kind and contract_kinds()[contract_kind]
    }
    assert set(CARRIERS) == declared
