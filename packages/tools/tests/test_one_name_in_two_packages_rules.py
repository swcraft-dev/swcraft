"""The three composition name rules judge one package: a component and a composition of one name in two packages.

``rule:name.duplicate-component-type``, ``rule:name.composition-implementation-collision`` and
``rule:name.composition-timing-collision`` report a composition only where it and the component, or the form the
component generates, are written in one package of ``/ComponentTypes``. A ``SHORT-NAME`` is unique within the name
space of its nearest ``AR-PACKAGE`` (``[TPS_GST_00018]``, ``[constr_2508]``), so two packages are two name spaces.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
import yaml
from model_files import write_model_element
from repo_paths import REPO_ROOT
from swcraft_tools import element_identity, validator
from swcraft_tools.diagnostics import Subject
from swcraft_tools.editing.engine import handle_request
from swcraft_tools.editing.staging import baseline_token
from swcraft_tools.yaml_load import load_yaml_document

_BASIC_MODEL = REPO_ROOT / "examples" / "basic" / "model"
_COMPONENT_FILE = Path("swc") / "example" / "ExampleSWC.yaml"
_THREE_RULES = {
    "name.duplicate-component-type",
    "name.composition-implementation-collision",
    "name.composition-timing-collision",
}


@pytest.fixture
def model_root(tmp_path: Path) -> Path:
    destination = tmp_path / "model"
    shutil.copytree(_BASIC_MODEL, destination)
    return destination


def _edit_component(model_root: Path, **changes: Any) -> None:
    path = model_root / _COMPONENT_FILE
    document = load_yaml_document(path.read_text(encoding="utf-8"))
    document.update(changes)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def _add_composition(model_root: Path, name: str, package: str | None = None) -> None:
    payload: dict[str, Any] = {"name": name, "title": "A second composition"}
    if package is not None:
        payload["package"] = package
    payload["uuid"] = element_identity.mint_uuid()
    write_model_element(model_root, payload, layer="compositions")


def _records(model_root: Path) -> list[validator.ConsistencyIssue]:
    return [
        record for record in validator.check_name_uniqueness(str(model_root)).records if record.rule in _THREE_RULES
    ]


def _with_a_wcet(model_root: Path) -> None:
    document = load_yaml_document((model_root / _COMPONENT_FILE).read_text(encoding="utf-8"))
    runnable = document["runnables"][0]
    _edit_component(model_root, runnables=[{**runnable, "wcet": "100us", "wcet_type": "gross"}])


class TestTheExactPairInTwoPackages:
    @pytest.mark.parametrize(
        ("component_package", "composition_package"),
        [(None, "Compositions"), ("Swcs", None), ("Swcs", "Compositions")],
        ids=["composition-placed", "component-placed", "both-placed"],
    )
    def test_is_clean(self, model_root: Path, component_package: str | None, composition_package: str | None) -> None:
        if component_package is not None:
            _edit_component(model_root, package=component_package)
        _add_composition(model_root, "ExampleSWC", composition_package)

        assert _records(model_root) == []
        assert validator.check_cross_layer_consistency(str(model_root)).consistent

    @pytest.mark.parametrize("package", [None, "Shared"], ids=["home", "shared-sub-package"])
    def test_in_one_package_is_reported_on_the_composition(self, model_root: Path, package: str | None) -> None:
        if package is not None:
            _edit_component(model_root, package=package)
        _add_composition(model_root, "ExampleSWC", package)

        (record,) = _records(model_root)
        assert record.rule == "name.duplicate-component-type"
        assert record.subjects == (Subject("compositions", "ExampleSWC"),)
        written_in = "/ComponentTypes" if package is None else f"/ComponentTypes/{package}"
        assert f"'{written_in}'" in record.message
        assert "package" in record.message.split(f"'{written_in}'", 1)[1]


class TestTheGeneratedFormsPerPackage:
    @pytest.mark.parametrize(
        ("suffix", "rule"),
        [
            ("_Implementation", "name.composition-implementation-collision"),
            ("_Timing", "name.composition-timing-collision"),
        ],
    )
    def test_a_composition_named_like_a_form_in_the_components_package_is_reported(
        self, model_root: Path, suffix: str, rule: str
    ) -> None:
        _with_a_wcet(model_root)
        _edit_component(model_root, package="Shared")
        _add_composition(model_root, f"ExampleSWC{suffix}", "Shared")

        (record,) = _records(model_root)
        assert record.rule == rule
        assert record.target == "ExampleSWC"
        assert "'/ComponentTypes/Shared'" in record.message

    @pytest.mark.parametrize("suffix", ["_Implementation", "_Timing"])
    @pytest.mark.parametrize(
        ("component_package", "composition_package"),
        [(None, "Compositions"), ("Swcs", None)],
        ids=["composition-placed", "component-placed"],
    )
    def test_in_another_package_is_clean(
        self, model_root: Path, suffix: str, component_package: str | None, composition_package: str | None
    ) -> None:
        _with_a_wcet(model_root)
        if component_package is not None:
            _edit_component(model_root, package=component_package)
        _add_composition(model_root, f"ExampleSWC{suffix}", composition_package)

        assert _records(model_root) == []


class TestAnExternalStubClaimsTheHome:
    def _stub(self, model_root: Path, **fields: Any) -> None:
        stub = {
            "name": "Supplier",
            "type": "application",
            "external": True,
            "external_ref": "/Other/Supplier",
            "external_dest": "APPLICATION-SW-COMPONENT-TYPE",
            "uuid": element_identity.mint_uuid(),
            **fields,
        }
        path = model_root / "swc" / "external" / "Supplier.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(yaml.safe_dump(stub, sort_keys=False), encoding="utf-8", newline="\n")

    def test_a_composition_of_its_name_at_the_home_is_reported(self, model_root: Path) -> None:
        self._stub(model_root)
        _add_composition(model_root, "Supplier")

        (record,) = _records(model_root)
        assert record.rule == "name.duplicate-component-type"
        assert "set package on the composition" in record.message

    def test_a_package_on_the_stub_moves_no_claim(self, model_root: Path) -> None:
        """A stub writes no element, so its ``package`` places nothing: the repair is the composition's."""
        self._stub(model_root, package="Suppliers")
        _add_composition(model_root, "Supplier")

        assert [record.rule for record in _records(model_root)] == ["name.duplicate-component-type"]

    def test_a_composition_of_its_name_in_a_sub_package_is_clean(self, model_root: Path) -> None:
        self._stub(model_root)
        _add_composition(model_root, "Supplier", "Compositions")

        assert _records(model_root) == []


def test_a_component_s_own_name_claims_before_another_s_generated_form(model_root: Path) -> None:
    """``ExampleSWC_Implementation`` is a component's own name and ``ExampleSWC``'s form: the own name reports."""
    document = {"name": "ExampleSWC_Implementation", "type": "application", "uuid": element_identity.mint_uuid()}
    (model_root / "swc" / "example" / "ExampleSWC_Implementation.yaml").write_text(
        yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n"
    )
    _add_composition(model_root, "ExampleSWC_Implementation")

    (record,) = _records(model_root)
    assert (record.rule, record.target) == ("name.duplicate-component-type", "ExampleSWC_Implementation")


def test_a_case_only_pair_in_one_package_stays_the_name_space_rules(model_root: Path) -> None:
    _add_composition(model_root, "ExampleSwc")

    assert _records(model_root) == []
    rules = {record.rule for record in validator.check_name_space_collisions(str(model_root)).records}
    assert "name.name-space-collision" in rules


class TestPassD:
    def _create(self, tmp_path: Path, package: str | None) -> dict[str, Any]:
        project = fixtures.build_fixture(tmp_path / "project", "read-swc-element")
        value: dict[str, Any] = {"name": "ExampleSWC", "title": "A composition named like a component"}
        if package is not None:
            value["package"] = package
        return handle_request(
            {
                "operation": "change_set",
                "baseline": baseline_token(project / "model"),
                "intent": "declare a composition named like a component",
                "operations": [
                    {
                        "operation": "create",
                        "address": {"layer": "compositions", "element": "ExampleSWC"},
                        "value": value,
                    }
                ],
            },
            project=project,
        )

    def test_accepts_the_pair_in_two_packages(self, tmp_path: Path) -> None:
        response = self._create(tmp_path, "Compositions")

        assert response["response"] == "change_set", response
        assert response["status"] == "staged", response

    def test_refuses_the_pair_in_one_package(self, tmp_path: Path) -> None:
        response = self._create(tmp_path, None)

        assert response["response"] == "error", response
        assert response["error"] == "consistency-violation", response
