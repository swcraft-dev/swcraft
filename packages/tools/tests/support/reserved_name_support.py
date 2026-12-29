"""The helpers and constants the parts of the reserved-name tests share.

The parts are ``test_reserved_name_policies.py`` and ``test_reserved_name_policies_forms.py``: the identifier
budgets, the writer's reserved suffixes, the seeded model roots and the import and reconciliation runs.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from engine_model import commit_on_scaffold
from model_files import arxml_layer_directories, make_empty_model_root, write_model_element, write_project_manifest
from swcraft_tools.arxml_import import (
    PathRegistry,
    reconcile_reserved_names,
    run_import,
)
from swcraft_tools.identifier import MAX_IDENTIFIER_LENGTH
from swcraft_tools.schema import (
    ApplicationDataType,
    EnumDataType,
    EnumLiteral,
)
from swcraft_tools.validator import data_type_layer
from swcraft_tools.writer import generate_arxml
from swcraft_tools.writer.arxml_generation import (
    CALL_POINT_PREFIX,
    COMPU_METHOD_SUFFIX,
    COMPU_SUFFIX,
    IMPLEMENTATION_SUFFIX,
    INIT_CONSTANT_SUFFIX,
    RANGE_SUFFIX,
    READ_ACCESS_PREFIX,
    TIMING_SUFFIX,
    UNIT_SUFFIX,
    WRITE_ACCESS_PREFIX,
)

#: The suffix of the ``{name}_impl`` twin the writer no longer generates. A literal
#: because both reserved-name parts still spell names ending in it, now ordinary names.
IMPL_SUFFIX = "_impl"


#: The same for the retired application *view*'s suffix and the fixed name of the
#: single ``DATA-TYPE-MAPPING-SET`` the writer no longer invents; the cases spelling
#: them record that each policy stopped refusing them.
APP_VIEW_SUFFIX = "_AppView"


#: The eighth generated form's joint budget: ``_`` and ``_Init`` cost six of the
#: 128, so an interface name and each of its data element names get **122
#: between them**.
JOINT_BUDGET = MAX_IDENTIFIER_LENGTH - len(INIT_CONSTANT_SUFFIX) - 1


#: The three access-point forms' joint budgets: a prefix and the separating ``_``
#: are what a port name and the member name it names share the 128 with, so
#: ``R_``/``W_`` leave **125** between them and ``Call_`` leaves **122**.
ACCESS_BUDGET = {
    prefix: MAX_IDENTIFIER_LENGTH - len(prefix) - 1
    for prefix in (READ_ACCESS_PREFIX, WRITE_ACCESS_PREFIX, CALL_POINT_PREFIX)
}


#: Which of a runnable's three lists each access-point form is derived from.
ACCESS_LIST_OF = {
    READ_ACCESS_PREFIX: "reads",
    WRITE_ACCESS_PREFIX: "writes",
    CALL_POINT_PREFIX: "calls",
}


#: Every suffix the ARXML writer reserves. Kept as literals of the constants so a
#: future rename has to come through this module. The three application-type forms
#: and ``_Timing`` are reserved only beside a declared field or a timed component,
#: but unconditionally in the token space this tuple is about: what the importer
#: may never mint.
WRITER_RESERVED_SUFFIXES = (
    COMPU_METHOD_SUFFIX,
    IMPLEMENTATION_SUFFIX,
    INIT_CONSTANT_SUFFIX,
    UNIT_SUFFIX,
    COMPU_SUFFIX,
    RANGE_SUFFIX,
    TIMING_SUFFIX,
)


def import_into_fresh_project(tmp_path: Path, source: Path) -> tuple[Path, object]:
    """Run the real ``run_import()`` into an empty project; return (model root, report).

    Never ``map_data_types()`` alone: reserved-name reconciliation is **phase B**,
    a pass in the orchestrator, and must stay out of the mapping pipeline that
    ``import component`` reuses and that must stay rename-free.
    """
    make_empty_model_root(tmp_path)
    manifest = write_project_manifest(tmp_path)
    report = run_import(str(source), str(manifest))
    return tmp_path / "model", report


def import_onto_the_scaffold(tmp_path: Path, source: Path) -> tuple[Path, object]:
    """Run the real ``run_import()`` into a project holding only the scaffold set; return (model root, report).

    The scaffold is committed through the engine before the import, because pass D refuses every change set
    on a baseline the import leaves broken on purpose.
    """
    make_empty_model_root(tmp_path)
    commit_on_scaffold(tmp_path / "model")
    report = run_import(str(source), str(tmp_path / "swcraft.yaml"))
    return tmp_path / "model", report


def enum_data_type(name: str) -> EnumDataType:
    """An enumeration type *name* with one literal."""
    return EnumDataType(name=name, kind="enum", literals=[EnumLiteral(name="ON", value=1)])


def application_data_type(name: str, **declared: object) -> ApplicationDataType:
    """An application type declaring exactly the fields *declared* names.

    Which of the three application-type forms it mints is a function of those
    fields alone (``generated_application_forms``).
    """
    return ApplicationDataType.model_validate({"name": name, "kind": "application_type", **declared})


def reconcile_elements(
    data_types: list | None = None,
    interfaces: list | None = None,
    swcs: list | None = None,
    connectors: list | None = None,
    registry: PathRegistry | None = None,
    compositions: list | None = None,
):
    """Run phase B over hand-built elements, registering each type first.

    The registry's path map is one of the two name structures a rename writes back
    to, so registration mirrors what the mapping passes did.
    """
    registry = registry if registry is not None else PathRegistry()
    data_types = data_types or []
    for dt in data_types:
        # Per layer: a same-name pair of two layers is two registrations, the
        # second at a path of its own.
        layer = data_type_layer(dt)
        if dt.name not in registry.claimed_names(layer):
            path = f"/Pkg/Types/{dt.name}"
            if registry.resolve(path) is not None:
                path = f"/Pkg/{layer}/{dt.name}"
            registry.register(path, dt.name, layer)
    # Beside the hand-built components (`/Pkg/{name}`), as `map_compositions` records every composition's path.
    for composition in compositions or []:
        registry.composition_source_paths.setdefault(composition.name, f"/Pkg/{composition.name}")
    return registry, reconcile_reserved_names(
        data_types=data_types,
        interfaces=interfaces or [],
        swcs=swcs or [],
        connectors=connectors or [],
        compositions=compositions or [],
        registry=registry,
        mapping_sets=[],
    )


#: A name failing the pattern half in the most ordinary way a human produces one.
BAD_NAME = "My SWC"


FLOAT32 = {
    "name": "float32",
    "kind": "base_type",
    "size": 32,
    "encoding": "IEEE754",
    "native_declaration": "float",
}


def write_yaml(path: Path, data: dict) -> None:
    """Write *data* to *path* as YAML, creating its directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n")


def seed_float32(root: Path) -> None:
    """Seed ``float32`` as a value type over the base type ``float32_base``.

    A base type may type no data element, and the writer refuses one that does.
    """
    write_model_element(root, {**FLOAT32, "name": "float32_base"})
    write_model_element(root, {"name": "float32", "kind": "value_type", "base": "float32_base"})


def layered_model_root(tmp_path: Path) -> Path:
    """A model root under *tmp_path* holding every layer directory the ARXML writer reads."""
    root = tmp_path / "model"
    # Every layer ``generate_arxml()`` reads exists, so a guard is never skipped
    # for a missing directory.
    for subdir in arxml_layer_directories():
        (root / subdir).mkdir(parents=True, exist_ok=True)
    return root


def swc_document(name: str, ports: list | None = None, runnables: list | None = None) -> dict:
    """One application component declaring ``no_support`` (a component without it is refused)."""
    return {
        "name": name,
        "type": "application",
        "ports": ports or [],
        "runnables": runnables or [],
        "handle_termination_and_restart": "no_support",
    }


def seed_swc(root: Path, swc: dict) -> None:
    """Write the component document *swc* into *root*'s ``swc/group`` layer."""
    write_yaml(root / "swc" / "group" / f"{swc['name'].replace('/', '_')}.yaml", swc)


def refused(root: Path, output: Path) -> str:
    """Generate, expect a refusal, and assert no output file was left behind.

    A refused model leaves nothing on disk, the guards that run at emit time (enum
    literals, record fields) included, so the assertion is made for all of them.
    """
    with pytest.raises(ValueError) as excinfo:
        generate_arxml(str(root), str(output))
    assert not output.exists(), "a refused model must leave no output file"
    return str(excinfo.value)
