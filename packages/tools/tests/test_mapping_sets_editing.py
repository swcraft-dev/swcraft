"""Mapping sets created through the editing engine: the file it writes, where it stores it, and what it refuses.

A refusal is asserted as the engine answers it (``engine_refusal.refused``). The cross-file rules of the layer
(an application or implementation type a pair names must be declared) are pass D's and are not repeated here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from engine_model import commit, commit_on_scaffold, create, float32_types, stored_document
from engine_refusal import refused
from fixed_uuids import without_uuids
from model_files import model_element_path
from swcraft_tools.reader import find_element_file, read_mapping_sets
from swcraft_tools.schema import DataTypeMap, MappingSet

PAIR = {"application": "VehicleSpeed_Kph", "implementation": "float32"}


def _set(name: str, **fields: Any) -> dict[str, Any]:
    return create("mapping_sets", name, {"name": name, **fields})


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project declaring the two types :data:`PAIR` names, and a second application type."""
    application = [
        create("application_types", name, {"name": name, "kind": "application_type"})
        for name in ("VehicleSpeed_Kph", "Other_Kph")
    ]
    commit_on_scaffold(tmp_path / "model", *float32_types(), *application)
    return tmp_path


def _directory(project: Path) -> Path:
    return model_element_path(project / "model", "Any", layer="mapping_sets").parent


def test_a_created_set_is_stored_under_its_name_and_reads_back(project: Path) -> None:
    commit(project, _set("PhysicalMapping", maps=[PAIR]))

    assert model_element_path(project / "model", "PhysicalMapping", layer="mapping_sets").is_file()
    assert without_uuids(read_mapping_sets(str(project / "model"))) == [
        MappingSet(name="PhysicalMapping", maps=[DataTypeMap(application="VehicleSpeed_Kph", implementation="float32")])
    ]
    assert find_element_file(str(project / "model"), "mapping_sets", "PhysicalMapping") is not None


def test_the_file_writes_every_declared_field_in_declaration_order(project: Path) -> None:
    """``maps`` is written even when empty; ``description`` is left out at its default."""
    commit(project, _set("PhysicalMapping", maps=[PAIR], description="The physical view of the speed signals."))

    document = stored_document(project, "mapping_sets", "PhysicalMapping")
    assert list(document) == ["name", "maps", "description", "uuid"]
    assert document["maps"] == [PAIR]
    assert document["description"] == "The physical view of the speed signals."


def test_an_empty_set_is_written_with_an_empty_maps_list(project: Path) -> None:
    commit(project, _set("Empty"))

    assert without_uuids(stored_document(project, "mapping_sets", "Empty")) == {
        "name": "Empty",
        "maps": [],
    }


@pytest.mark.parametrize("name", ["", "   ", "A/B", "A\\B", "A..B"])
def test_a_name_that_is_no_single_path_segment_is_refused(project: Path, name: str) -> None:
    assert refused(project, _set(name, maps=[PAIR]))["error"] == "schema-violation"
    assert not _directory(project).exists()


def test_a_name_that_is_no_autosar_identifier_is_refused(project: Path) -> None:
    """A set's name is emitted as a ``DATA-TYPE-MAPPING-SET`` ``SHORT-NAME``."""
    response = refused(project, _set("9Sets", maps=[PAIR]))

    assert response["error"] == "invalid-identifier"
    assert response["addresses"] == [{"layer": "mapping_sets", "element": "9Sets"}]
    assert not _directory(project).exists()


def test_a_name_the_layer_holds_is_refused(project: Path) -> None:
    commit(project, _set("PhysicalMapping"))

    assert refused(project, _set("PhysicalMapping", maps=[PAIR]))["error"] == "identity-conflict"


@pytest.mark.parametrize(
    "maps",
    [
        pytest.param([{"application": " ", "implementation": "float32"}], id="blank-side"),
        pytest.param([PAIR, {"application": "VehicleSpeed_Kph", "implementation": "float32_base"}], id="mapped-twice"),
    ],
)
def test_a_pair_the_schema_refuses_is_a_schema_violation(project: Path, maps: list[dict[str, str]]) -> None:
    response = refused(project, _set("PhysicalMapping", maps=maps))

    assert response["error"] == "schema-violation"
    assert response["addresses"] == [{"layer": "mapping_sets", "element": "PhysicalMapping"}]


@pytest.mark.parametrize("occupied", ["PhysicalMapping.yaml", "physicalmapping.yaml"], ids=["same-case", "case-only"])
def test_a_file_name_another_set_holds_takes_a_collision_suffix(project: Path, occupied: str) -> None:
    """The identity is what refuses; the file name takes the nearest free ``~N`` and the occupant is untouched."""
    directory = _directory(project)
    directory.mkdir(parents=True)
    occupant = "name: Occupant\nmaps: []\n"
    (directory / occupied).write_text(occupant, encoding="utf-8", newline="\n")

    commit(project, _set("PhysicalMapping"))

    assert stored_document(project, "mapping_sets", "PhysicalMapping~1")["name"] == "PhysicalMapping"
    assert (directory / occupied).read_text(encoding="utf-8") == occupant


def test_the_identity_is_refused_under_any_file_name(project: Path) -> None:
    directory = _directory(project)
    directory.mkdir(parents=True)
    (directory / "Elsewhere.yaml").write_text("name: PhysicalMapping\nmaps: []\n", encoding="utf-8", newline="\n")

    assert refused(project, _set("PhysicalMapping"))["error"] == "identity-conflict"
