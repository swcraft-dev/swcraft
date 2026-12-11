"""Requirements, and the trace links a component states to them, created through the editing engine.

A link is a member of the component's ``satisfies``, ``<id>@<version>``; the requirement's file is never written
by it. A refusal is asserted as the engine answers it (``engine_refusal.refused``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from engine_model import (
    application_component,
    commit,
    commit_on_scaffold,
    create,
    requirement,
    stored_document,
    stored_path,
)
from engine_refusal import refused
from swcraft_tools.reader import read_requirements, read_swc_model


def _requirement(req_id: str, **fields: Any) -> dict[str, Any]:
    operation = requirement(req_id, "Speed signal", "The system shall...")
    operation["value"].update(fields)
    return operation


def _swc(name: str, **fields: Any) -> dict[str, Any]:
    return create("swc", name, application_component(name, **fields))


def _link(component: str, text: str) -> dict[str, Any]:
    return create("swc", component, text, [{"field": "satisfies"}, {"member": text}])


@pytest.fixture
def project(tmp_path: Path) -> Path:
    commit_on_scaffold(tmp_path / "model")
    return tmp_path


def _satisfies(project: Path, component: str) -> list[str]:
    return next(swc for swc in read_swc_model(str(project / "model")) if swc.name == component).satisfies


# ---------------------------------------------------------------------------
# A requirement
# ---------------------------------------------------------------------------


def test_a_requirement_is_stored_and_reads_back_with_its_version_and_source(project: Path) -> None:
    commit(project, _requirement("REQ_001"), _requirement("REQ_002", version=3, source="external"))

    by_id = {req.id: req for req in read_requirements(str(project / "model"))}
    assert (by_id["REQ_001"].title, by_id["REQ_001"].req_type, by_id["REQ_001"].derived_from) == (
        "Speed signal",
        "req",
        [],
    )
    first = stored_document(project, "requirements", "REQ_001")
    second = stored_document(project, "requirements", "REQ_002")
    assert (first["version"], first["source"]) == (1, "architecture")
    assert (second["version"], second["source"]) == (3, "external")
    assert not {"derived_from", "links", "status"} & set(first)


@pytest.mark.parametrize("field", ["version", "source"])
def test_a_requirement_without_its_version_or_source_is_refused(project: Path, field: str) -> None:
    operation = _requirement("REQ_001")
    del operation["value"][field]

    response = refused(project, operation)

    assert response["error"] == "schema-violation"
    assert field in response["message"]


def test_a_specification_keeps_its_type(project: Path) -> None:
    commit(project, _requirement("SPEC_001", req_type="spec"))

    assert stored_document(project, "requirements", "SPEC_001")["req_type"] == "spec"


def test_an_id_the_layer_holds_is_refused(project: Path) -> None:
    commit(project, _requirement("REQ_001"))

    response = refused(project, _requirement("REQ_001", title="Another title"))

    assert response["error"] == "identity-conflict"
    assert response["addresses"] == [{"layer": "requirements", "element": "REQ_001"}]


def test_an_empty_id_is_refused(project: Path) -> None:
    assert refused(project, _requirement(""))["error"] == "schema-violation"


# ---------------------------------------------------------------------------
# A trace link
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("version", [1, 4])
def test_a_link_is_written_on_the_component_and_the_requirement_is_untouched(project: Path, version: int) -> None:
    commit(project, _requirement("REQ_001", version=version), _swc("SpeedCtrlSWC"))
    before = stored_path(project, "requirements", "REQ_001").read_bytes()

    commit(project, _link("SpeedCtrlSWC", f"REQ_001@{version}"))

    assert _satisfies(project, "SpeedCtrlSWC") == [f"REQ_001@{version}"]
    assert stored_path(project, "requirements", "REQ_001").read_bytes() == before


@pytest.mark.parametrize(
    ("component", "text"), [("SpeedCtrlSWC", "REQ_999@1"), ("GhostSWC", "REQ_001@1")], ids=["requirement", "component"]
)
def test_a_link_naming_an_absent_element_is_a_broken_reference(project: Path, component: str, text: str) -> None:
    commit(project, _requirement("REQ_001"), _swc("SpeedCtrlSWC"))
    operation = _link(component, text)

    response = refused(project, operation)

    assert response["error"] == "broken-reference"
    assert response["addresses"] == [operation["address"]]


def test_a_link_to_an_id_two_requirement_files_declare_is_refused(project: Path) -> None:
    """The address names two elements, so the engine refuses the change set before binding it."""
    commit(project, _requirement("REQ_001"), _swc("SpeedCtrlSWC"))
    source = stored_path(project, "requirements", "REQ_001")
    source.with_name("REQ_001_twin.yaml").write_bytes(source.read_bytes())

    response = refused(project, _link("SpeedCtrlSWC", "REQ_001@1"))

    assert response["error"] == "consistency-violation"
    assert response["addresses"] == [{"layer": "requirements", "element": "REQ_001"}]
    assert _satisfies(project, "SpeedCtrlSWC") == []


@pytest.mark.parametrize("held", ["REQ_001@2", "REQ_001@1"], ids=["the-same-link", "a-stale-link"])
def test_a_second_link_to_one_requirement_is_refused_and_the_held_one_kept(project: Path, held: str) -> None:
    """A link held at another version is never confirmed in silence: it is changed by an update, not a create."""
    commit(project, _requirement("REQ_001", version=2), _swc("SpeedCtrlSWC", satisfies=[held]))

    response = refused(project, _link("SpeedCtrlSWC", "REQ_001@2"))

    assert response["error"] == "consistency-violation"
    assert _satisfies(project, "SpeedCtrlSWC") == [held]


def test_two_components_each_carry_the_link_in_their_own_file(project: Path) -> None:
    commit(project, _requirement("REQ_001"), _swc("SWC1"), _swc("SWC2"))

    commit(project, _link("SWC1", "REQ_001@1"), _link("SWC2", "REQ_001@1"))

    assert (_satisfies(project, "SWC1"), _satisfies(project, "SWC2")) == (["REQ_001@1"], ["REQ_001@1"])


def test_links_to_two_requirements_keep_their_order(project: Path) -> None:
    commit(project, _requirement("REQ_B"), _requirement("REQ_A"), _swc("SWC1"))

    commit(project, _link("SWC1", "REQ_B@1"))
    commit(project, _link("SWC1", "REQ_A@1"))

    assert _satisfies(project, "SWC1") == ["REQ_B@1", "REQ_A@1"]
