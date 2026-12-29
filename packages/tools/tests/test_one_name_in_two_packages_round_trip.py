"""A component and a composition of one name in two packages, from a hand-written export and back.

Two hand-written fixtures (``fixtures/arxml/``) carry the pair: ``one_name_in_two_packages.arxml`` a component and the
root composition both named ``BrakeSystem``, ``one_name_generated_form.arxml`` a composition named like the
``_Implementation`` SWCraft writes for a component of another package. An ``AR-PACKAGE`` is an ``Identifiable`` and so
a name space of its own (``[TPS_GST_00018]``, ``[constr_2508]``), so both files are legal. The expected models and
ARXML paths below are written by hand from that rule and the placement order (the member whose full source path sorts
first keeps the root of ``/ComponentTypes``, the other takes its source package's last segment). The XSD evidence for
the fixtures and their exports is ``test_arxml_xsd_conformance.py``'s.

The same pair in one package is refused end to end through the CLI: ``check-model``, ``generate arxml``,
``import model`` and ``import component``.

Through a file the one-package pair never reaches the name rules: the reader drops the second declaration of one
path itself, and ``import model`` refuses whichever of the two is declared first, whatever names the path; two
components at one path stay the reader's ``[constr_2508]`` line. What it does not reach: the name rules' own refusal
of the pair, which only a hand-built model meets
(``test_arxml_import_compositions.py::TestADerivedRootThatDoesNotSurviveIsRefused``).
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from component_import_support import write_source_yaml
from fixed_uuids import without_uuids
from lxml import etree
from model_files import make_empty_model_root, write_project_manifest
from model_import_support import FIXTURES_DIR
from project_support import files_of
from reference_oracle import reference_problems
from repo_paths import REPO_ROOT
from swcraft_tools.arxml_import import run_import
from swcraft_tools.arxml_reader import SkipCategory, StandardRule
from swcraft_tools.cli import main
from swcraft_tools.reader import read_compositions, read_data_types, read_interfaces, read_layer, read_swc_model
from swcraft_tools.writer import generate_arxml
from swcraft_tools.writer.arxml_xml import find_element
from test_package_placement_import import composition_beside, incoming_export, target_model_root

#: A processor, its core, a partition and a memory: the mandatory hardware layer.
_HARDWARE = REPO_ROOT / "examples" / "basic" / "model" / "hardware"

EXACT_PAIR = FIXTURES_DIR / "one_name_in_two_packages.arxml"
GENERATED_FORM = FIXTURES_DIR / "one_name_generated_form.arxml"

#: The UUIDs the two fixtures state on their component and composition.
_BRAKE_SYSTEM_UUIDS = {
    ("swc", "BrakeSystem"): "6f1d2c3a-0b4e-4c5d-8e6f-7a8b9c0d1e2f",
    ("compositions", "BrakeSystem"): "0a9b8c7d-6e5f-4a3b-9c2d-1e0f2a3b4c5d",
}
_PEDAL_SENSOR_UUIDS = {
    ("swc", "PedalSensor"): "3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f",
    ("compositions", "PedalSensor_Implementation"): "9e8d7c6b-5a4f-4e3d-ac2b-1a0f9e8d7c6b",
}


def project(base: Path) -> Path:
    """Create an empty project at *base*, written at AUTOSAR 4.3.0 like the fixtures, and return its manifest."""
    make_empty_model_root(base)
    return write_project_manifest(
        base,
        {
            "name": "one-name",
            "schema_version": "1.0",
            "model_root": "model",
            "dist_root": "dist",
            "views_root": "views",
            "arxml_version": "4.3.0",
            "outputs": {"arxml": "dist/model.arxml"},
        },
    )


def imported(source: Path, base: Path) -> tuple[Path, Any]:
    """``import model`` of *source* into a new project at *base*; return the model root and the report."""
    return base / "model", run_import(str(source), str(project(base)))


def _everything(model_root: Path) -> list[Any]:
    root = str(model_root)
    return [
        *read_layer(root, "base_types"),
        *read_data_types(root),
        *read_interfaces(root),
        *read_swc_model(root),
        *read_compositions(root),
    ]


def _pair(model_root: Path) -> dict[tuple[str, str], Any]:
    root = str(model_root)
    return {
        **{("swc", swc.name): swc for swc in read_swc_model(root)},
        **{("compositions", composition.name): composition for composition in read_compositions(root)},
    }


def _as_written(element: Any) -> dict[str, Any]:
    return without_uuids(element).model_dump(exclude_defaults=True)


def _built(model_root: Path, output: Path) -> etree._Element:
    generate_arxml(str(model_root), str(output), version="4.3.0")
    assert reference_problems(output) == []
    return etree.parse(str(output)).getroot()


def _local_name(root: etree._Element, path: str) -> str | None:
    element = find_element(root, path)
    return None if element is None else etree.QName(element).localname


def _references(root: etree._Element, tag: str) -> list[tuple[str | None, str]]:
    return [(element.get("DEST"), element.text) for element in root.iter(f"{{{root.nsmap[None]}}}{tag}")]


def _prototype_types(root: etree._Element) -> list[tuple[str | None, str]]:
    """The ``TYPE-TREF`` of every ``SW-COMPONENT-PROTOTYPE``, whatever else the document types."""
    namespace = root.nsmap[None]
    return [
        (reference.get("DEST"), reference.text)
        for prototype in root.iter(f"{{{namespace}}}SW-COMPONENT-PROTOTYPE")
        for reference in prototype.iterfind(f"{{{namespace}}}TYPE-TREF")
    ]


def _component(name: str, port: str, interface: str, **fields: Any) -> dict[str, Any]:
    return {
        "name": name,
        "ports": [{"name": port, "direction": "provide", "interface": interface}],
        "handle_termination_and_restart": "no_support",
        **fields,
    }


def _composition(
    name: str, member: str, member_type: str, delegation: str, port: str, interface: str
) -> dict[str, Any]:
    return {
        "name": name,
        "title": name,
        "root": True,
        "ports": [{"name": port, "direction": "provide", "interface": interface}],
        "members": [{"name": member, "type": member_type}],
        "delegations": [{"name": delegation, "port": port, "member": member, "member_port": port}],
    }


class TestTheExactPair:
    """Component ``/Acme/Chassis/Swcs/BrakeSystem`` and the root composition ``/Acme/Chassis/Compositions/BrakeSystem``.

    ``.../Compositions/BrakeSystem`` sorts first, so the composition keeps ``/ComponentTypes`` and the component takes
    ``Swcs``.
    """

    def test_the_import_keeps_both_and_places_the_component(self, tmp_path: Path) -> None:
        model_root, report = imported(EXACT_PAIR, tmp_path / "first")

        pair = _pair(model_root)
        assert {key: _as_written(element) for key, element in pair.items()} == {
            ("swc", "BrakeSystem"): _component("BrakeSystem", "pForce", "IBrakeForce", package="Swcs"),
            ("compositions", "BrakeSystem"): _composition(
                "BrakeSystem", "BrakeSystem_1", "BrakeSystem", "DEL_Force", "pForce", "IBrakeForce"
            ),
        }
        assert {key: element.uuid for key, element in pair.items()} == _BRAKE_SYSTEM_UUIDS
        assert report.package_placement_lines == [
            "SWC 'BrakeSystem' (/Acme/Chassis/Swcs/BrakeSystem) placed in /ComponentTypes/Swcs"
        ]
        assert report.rename_lines == [] and report.total_skipped == 0

    def test_the_export_writes_each_at_its_own_path_and_every_reference_names_the_right_one(
        self, tmp_path: Path
    ) -> None:
        model_root, _report = imported(EXACT_PAIR, tmp_path / "first")

        root = _built(model_root, tmp_path / "out" / "model.arxml")

        assert _local_name(root, "/ComponentTypes/BrakeSystem") == "COMPOSITION-SW-COMPONENT-TYPE"
        assert _local_name(root, "/ComponentTypes/Swcs/BrakeSystem") == "APPLICATION-SW-COMPONENT-TYPE"
        assert _local_name(root, "/ComponentTypes/Swcs/BrakeSystem_Implementation") == "SWC-IMPLEMENTATION"
        assert _local_name(root, "/ComponentTypes/BrakeSystem_Implementation") is None
        assert _prototype_types(root) == [("APPLICATION-SW-COMPONENT-TYPE", "/ComponentTypes/Swcs/BrakeSystem")]
        assert _references(root, "CONTEXT-COMPONENT-REF") == [
            ("SW-COMPONENT-PROTOTYPE", "/ComponentTypes/BrakeSystem/BrakeSystem_1")
        ]
        assert _references(root, "TARGET-P-PORT-REF") == [
            ("P-PORT-PROTOTYPE", "/ComponentTypes/Swcs/BrakeSystem/pForce")
        ]
        assert _references(root, "OUTER-PORT-REF") == [("P-PORT-PROTOTYPE", "/ComponentTypes/BrakeSystem/pForce")]
        assert _references(root, "BEHAVIOR-REF") == [
            ("SWC-INTERNAL-BEHAVIOR", "/ComponentTypes/Swcs/BrakeSystem/BrakeSystem_InternalBehavior")
        ]

    def test_the_export_imports_back_to_an_equal_model(self, tmp_path: Path) -> None:
        first, _report = imported(EXACT_PAIR, tmp_path / "first")
        output = tmp_path / "out" / "model.arxml"
        _built(first, output)

        second, report = imported(output, tmp_path / "second")

        assert _everything(second) == _everything(first)
        assert report.package_placement_lines == []

    def test_a_permuted_source_gives_the_same_model(self, tmp_path: Path) -> None:
        text = EXACT_PAIR.read_text(encoding="utf-8")
        packages = re.findall(r"\n            <AR-PACKAGE>.*?\n            </AR-PACKAGE>", text, re.S)
        assert len(packages) == 4, "non-vacuity: the fixture's four packages are permuted"
        reordered = text.replace("".join(packages), "".join(reversed(packages)))
        assert reordered.index("<APPLICATION-SW-COMPONENT-TYPE") < reordered.index("<COMPOSITION-SW-COMPONENT-TYPE")
        permuted = tmp_path / "permuted.arxml"
        permuted.write_text(reordered, encoding="utf-8", newline="\n")

        forward, _ = imported(EXACT_PAIR, tmp_path / "forward")
        backward, _ = imported(permuted, tmp_path / "backward")

        assert [without_uuids(e) for e in _everything(backward)] == [without_uuids(e) for e in _everything(forward)]
        assert {key: e.package for key, e in _pair(backward).items()} == {
            ("swc", "BrakeSystem"): "Swcs",
            ("compositions", "BrakeSystem"): None,
        }


class TestTheGeneratedFormPair:
    """Component ``.../Components/PedalSensor`` and composition ``.../Compositions/PedalSensor_Implementation``.

    The component's path sorts first, so it keeps ``/ComponentTypes`` with its ``PedalSensor_Implementation``, and the
    composition keeps its name in ``Compositions``.
    """

    def test_the_composition_keeps_its_name_and_is_placed(self, tmp_path: Path) -> None:
        model_root, report = imported(GENERATED_FORM, tmp_path / "first")

        pair = _pair(model_root)
        assert {key: _as_written(element) for key, element in pair.items()} == {
            ("swc", "PedalSensor"): _component("PedalSensor", "pPosition", "IPedalPosition"),
            ("compositions", "PedalSensor_Implementation"): {
                **_composition(
                    "PedalSensor_Implementation",
                    "PedalSensor_1",
                    "PedalSensor",
                    "DEL_Position",
                    "pPosition",
                    "IPedalPosition",
                ),
                "package": "Compositions",
            },
        }
        assert {key: element.uuid for key, element in pair.items()} == _PEDAL_SENSOR_UUIDS
        assert report.rename_lines == [] and report.total_skipped == 0
        assert report.package_placement_lines == [
            "composition 'PedalSensor_Implementation' (/Acme/Chassis/Compositions/PedalSensor_Implementation) "
            "placed in /ComponentTypes/Compositions"
        ]

    def test_the_export_writes_each_at_its_own_path(self, tmp_path: Path) -> None:
        model_root, _report = imported(GENERATED_FORM, tmp_path / "first")

        root = _built(model_root, tmp_path / "out" / "model.arxml")

        assert _local_name(root, "/ComponentTypes/PedalSensor") == "APPLICATION-SW-COMPONENT-TYPE"
        assert _local_name(root, "/ComponentTypes/PedalSensor_Implementation") == "SWC-IMPLEMENTATION"
        assert (
            _local_name(root, "/ComponentTypes/Compositions/PedalSensor_Implementation")
            == "COMPOSITION-SW-COMPONENT-TYPE"
        )
        assert _prototype_types(root) == [("APPLICATION-SW-COMPONENT-TYPE", "/ComponentTypes/PedalSensor")]
        assert _references(root, "OUTER-PORT-REF") == [
            ("P-PORT-PROTOTYPE", "/ComponentTypes/Compositions/PedalSensor_Implementation/pPosition")
        ]

    def test_the_export_imports_back_to_an_equal_model(self, tmp_path: Path) -> None:
        first, _report = imported(GENERATED_FORM, tmp_path / "first")
        output = tmp_path / "out" / "model.arxml"
        _built(first, output)

        second, report = imported(output, tmp_path / "second")

        assert _everything(second) == _everything(first)
        assert report.rename_lines == []


def _component_in_types_package(tmp_path: Path, component: str) -> Path:
    """:data:`EXACT_PAIR` with its component, named *component*, at ``/ComponentTypes/BrakeSystem/{component}``."""
    text = EXACT_PAIR.read_text(encoding="utf-8")
    swcs = re.search(r"\n            <AR-PACKAGE>\s*<SHORT-NAME>Swcs<.*?\n            </AR-PACKAGE>", text, re.S)
    assert swcs
    declared = swcs.group(0).replace("<SHORT-NAME>Swcs</SHORT-NAME>", "<SHORT-NAME>ComponentTypes</SHORT-NAME>", 1)
    declared = re.sub(
        r"(<APPLICATION-SW-COMPONENT-TYPE [^>]*>\s*<SHORT-NAME>)BrakeSystem<",
        rf"\g<1>{component}<",
        declared.replace("BrakeSystem_InternalBehavior", f"{component}_InternalBehavior"),
    )
    types_package = (
        "\n    <AR-PACKAGE><SHORT-NAME>ComponentTypes</SHORT-NAME><AR-PACKAGES>"
        + declared.replace("<SHORT-NAME>ComponentTypes</SHORT-NAME>", "<SHORT-NAME>BrakeSystem</SHORT-NAME>", 1)
        + "</AR-PACKAGES></AR-PACKAGE>\n  </AR-PACKAGES>\n</AUTOSAR>"
    )
    moved = (
        text.replace(swcs.group(0), "")
        .replace("/Acme/Chassis/Swcs/BrakeSystem", f"/ComponentTypes/BrakeSystem/{component}")
        .replace("\n  </AR-PACKAGES>\n</AUTOSAR>", types_package)
    )
    source = tmp_path / "types_package.arxml"
    source.write_text(moved, encoding="utf-8", newline="\n")
    return source


class TestACompositionNamedLikeAComponentsKeptPackage:
    """Component ``/ComponentTypes/BrakeSystem/{X}``, root composition ``/Acme/Chassis/Compositions/BrakeSystem``.

    The component keeps ``package: BrakeSystem``, the round trip of SWCraft's own layout, so ``BrakeSystem`` names a
    sub-package of ``/ComponentTypes``. An element of that name beside it would break ``[constr_2508]``, so the
    composition takes its own source segment, ``Compositions``; in the file the two lie in two packages
    (``[TPS_GST_00018]``). Both with the pair (``X`` = ``BrakeSystem``) and without it (``X`` = ``Actuator``).
    """

    @pytest.mark.parametrize("component", ["BrakeSystem", "Actuator"], ids=["the-pair", "no-pair"])
    def test_both_are_kept_the_composition_placed_and_the_export_writes_each_at_its_own_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, component: str
    ) -> None:
        model_root, report = imported(_component_in_types_package(tmp_path, component), tmp_path / "first")

        pair = _pair(model_root)
        assert {key: _as_written(element) for key, element in pair.items()} == {
            ("swc", component): _component(component, "pForce", "IBrakeForce", package="BrakeSystem"),
            ("compositions", "BrakeSystem"): {
                **_composition("BrakeSystem", "BrakeSystem_1", component, "DEL_Force", "pForce", "IBrakeForce"),
                "package": "Compositions",
            },
        }
        assert report.package_placement_lines == [
            "composition 'BrakeSystem' (/Acme/Chassis/Compositions/BrakeSystem) placed in /ComponentTypes/Compositions"
        ]
        assert report.rename_lines == [] and report.total_skipped == 0

        shutil.copytree(_HARDWARE, model_root / "hardware")
        (stored,) = model_root.joinpath("swc").rglob(f"{component}.yaml")
        write_source_yaml(stored, {**_load(stored), "memory": {"RAM0": 0}})
        manifest = model_root.parent / "swcraft.yaml"
        assert _run(monkeypatch, "check-model", "--project", str(manifest)) == 0

        root = _built(model_root, tmp_path / "out" / "model.arxml")
        assert _local_name(root, f"/ComponentTypes/BrakeSystem/{component}") == "APPLICATION-SW-COMPONENT-TYPE"
        assert _local_name(root, f"/ComponentTypes/BrakeSystem/{component}_Implementation") == "SWC-IMPLEMENTATION"
        assert _local_name(root, "/ComponentTypes/Compositions/BrakeSystem") == "COMPOSITION-SW-COMPONENT-TYPE"
        assert _local_name(root, "/ComponentTypes/BrakeSystem") == "AR-PACKAGE"
        assert _prototype_types(root) == [("APPLICATION-SW-COMPONENT-TYPE", f"/ComponentTypes/BrakeSystem/{component}")]
        assert _references(root, "OUTER-PORT-REF") == [
            ("P-PORT-PROTOTYPE", "/ComponentTypes/Compositions/BrakeSystem/pForce")
        ]


# ---------------------------------------------------------------------------
# The same pair in one package, refused end to end
# ---------------------------------------------------------------------------


def _run(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setattr("sys.argv", ["swcraft", *argv])
    try:
        main()
    except SystemExit as exit_:
        return int(exit_.code or 0)
    return 0


def _valid_pair(tmp_path: Path) -> Path:
    """Import :data:`EXACT_PAIR` and complete it into a project ``check-model`` accepts; return the manifest.

    The completion is what an export does not carry: the mandatory hardware layer, taken whole from
    ``examples/basic``, and the component's budget for its one memory.
    """
    model_root, _report = imported(EXACT_PAIR, tmp_path / "pair")
    shutil.copytree(_HARDWARE, model_root / "hardware")
    (stored,) = model_root.joinpath("swc").rglob("BrakeSystem.yaml")
    write_source_yaml(stored, {**_load(stored), "memory": {"RAM0": 0}})
    return model_root.parent / "swcraft.yaml"


def _in_one_package(tmp_path: Path, package: str | None) -> Path:
    """:func:`_valid_pair`, broken by the one field that writes the component and the composition in *package*."""
    manifest = _valid_pair(tmp_path)
    model_root = manifest.parent / "model"
    for path in [
        *model_root.joinpath("swc").rglob("BrakeSystem.yaml"),
        model_root / "compositions" / "BrakeSystem.yaml",
    ]:
        document = {key: value for key, value in _load(path).items() if key != "package"}
        write_source_yaml(path, document if package is None else {**document, "package": package})
    return manifest


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _one_package_export(tmp_path: Path, *, component_first: bool) -> Path:
    """:data:`EXACT_PAIR` with the composition declared beside the component, at ``/Acme/Chassis/Swcs/BrakeSystem``."""
    text = EXACT_PAIR.read_text(encoding="utf-8")
    compositions = re.search(
        r"\n            <AR-PACKAGE>\s*<SHORT-NAME>Compositions<.*?\n            </AR-PACKAGE>", text, re.S
    )
    composition = re.search(r"\n *<COMPOSITION-SW-COMPONENT-TYPE .*?</COMPOSITION-SW-COMPONENT-TYPE>", text, re.S)
    component = re.search(r"\n *<APPLICATION-SW-COMPONENT-TYPE .*?</APPLICATION-SW-COMPONENT-TYPE>", text, re.S)
    assert compositions and composition and component
    moved = composition.group(0).replace("/Acme/Chassis/Compositions/BrakeSystem", "/Acme/Chassis/Swcs/BrakeSystem")
    pair = component.group(0) + moved if component_first else moved + component.group(0)
    source = tmp_path / "one_package.arxml"
    source.write_text(
        text.replace(compositions.group(0), "").replace(component.group(0), pair), encoding="utf-8", newline="\n"
    )
    return source


def _bare_component(name: str) -> str:
    return f"<APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>{name}</SHORT-NAME></APPLICATION-SW-COMPONENT-TYPE>"


def _placing(name: str, *types: tuple[str, str]) -> str:
    """A composition placing one prototype per ``(TYPE-TREF, DEST)`` pair."""
    prototypes = "".join(
        f'<SW-COMPONENT-PROTOTYPE><SHORT-NAME>Part_{index}</SHORT-NAME><TYPE-TREF DEST="{dest}">{ref}</TYPE-TREF>'
        "</SW-COMPONENT-PROTOTYPE>"
        for index, (ref, dest) in enumerate(types)
    )
    components = f"<COMPONENTS>{prototypes}</COMPONENTS>" if prototypes else ""
    return f"<COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>{name}</SHORT-NAME>{components}</COMPOSITION-SW-COMPONENT-TYPE>"


def _flat_export(tmp_path: Path, packages: dict[str, list[str]]) -> Path:
    """A 4.3.0 file declaring each list of elements in the top-level package its key names, in the dict's order."""
    body = "".join(
        f"<AR-PACKAGE><SHORT-NAME>{name}</SHORT-NAME><ELEMENTS>{''.join(elements)}</ELEMENTS></AR-PACKAGE>"
        for name, elements in packages.items()
    )
    source = tmp_path / "flat.arxml"
    source.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<AUTOSAR xmlns="http://autosar.org/schema/r4.0" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-3-0.xsd">'
        f"<AR-PACKAGES>{body}</AR-PACKAGES></AUTOSAR>\n",
        encoding="utf-8",
        newline="\n",
    )
    return source


_APPLICATION = "APPLICATION-SW-COMPONENT-TYPE"
_COMPOSITION = "COMPOSITION-SW-COMPONENT-TYPE"


def _refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], source: Path) -> str:
    """Run ``import model`` of *source* into a new project, assert it fails with nothing written; return the output."""
    manifest = project(tmp_path / "project")
    before = files_of(manifest.parent)
    capsys.readouterr()

    assert _run(monkeypatch, "import", "model", "--source", str(source), "--project", str(manifest)) == 1

    output = capsys.readouterr()
    assert files_of(manifest.parent) == before
    return output.out + output.err


class TestTheSamePairInOnePackageIsRefused:
    def test_the_pair_in_two_packages_passes_check_model_and_generates(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manifest = _valid_pair(tmp_path)

        assert _run(monkeypatch, "check-model", "--project", str(manifest)) == 0
        assert _run(monkeypatch, "generate", "arxml", "--project", str(manifest)) == 0
        assert (manifest.parent / "dist" / "model.arxml").is_file()

    @pytest.mark.parametrize("package", [None, "Swcs"], ids=["root", "shared-sub-package"])
    def test_check_model_reports_it_on_the_composition_with_the_way_out(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], package: str | None
    ) -> None:
        manifest = _in_one_package(tmp_path, package)
        capsys.readouterr()

        assert _run(monkeypatch, "check-model", "--project", str(manifest), "--format", "json") == 1

        (finding,) = json.loads(capsys.readouterr().out)["findings"]
        assert finding["rule"] == "name.duplicate-component-type"
        assert finding["subjects"] == [{"layer": "compositions", "element": "BrakeSystem"}]
        assert "package on one of them" in finding["message"]

    @pytest.mark.parametrize("package", [None, "Swcs"], ids=["root", "shared-sub-package"])
    def test_generate_arxml_refuses_with_nothing_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], package: str | None
    ) -> None:
        manifest = _in_one_package(tmp_path, package)
        capsys.readouterr()

        assert _run(monkeypatch, "generate", "arxml", "--project", str(manifest)) == 1

        output = capsys.readouterr()
        assert "Colliding /ComponentTypes SHORT-NAME" in output.out + output.err
        assert not (manifest.parent / "dist" / "model.arxml").exists()

    @pytest.mark.parametrize("component_first", [True, False], ids=["component-first", "composition-first"])
    def test_import_model_refuses_the_pair_at_one_path_with_nothing_written(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        component_first: bool,
    ) -> None:
        """The reader keeps the first declaration of the path and drops the other: the import refuses either way."""
        source = _one_package_export(tmp_path, component_first=component_first)

        refusal = _refused(tmp_path, monkeypatch, capsys, source)

        dropped = _COMPOSITION if component_first else _APPLICATION
        assert "/Acme/Chassis/Swcs/BrakeSystem twice in one package" in refusal
        assert f"the reader dropped the {dropped} (R4.3.0 [constr_2508])" in refusal

    @pytest.mark.parametrize(
        ("packages", "path"),
        [
            pytest.param(
                {
                    "Leaf": [_bare_component("Wheel"), _bare_component("Brake")],
                    "Swcs": [_bare_component("X"), _placing("X", ("/Subs/S", _COMPOSITION))],
                    "Subs": [_placing("S", ("/Other/X", _COMPOSITION), ("/Leaf/Brake", _APPLICATION))],
                    "Other": [_placing("X", ("/Leaf/Wheel", _APPLICATION))],
                },
                "/Swcs/X",
                id="a-dropped-root-beside-a-differing-namesake-it-places",
            ),
            pytest.param(
                {
                    "Leaf": [_bare_component("Wheel")],
                    "Swcs": [_bare_component("X"), _placing("X", ("/Subs/Sub", _COMPOSITION))],
                    "Subs": [_placing("Sub", ("/Swcs/X", _COMPOSITION), ("/Leaf/Wheel", _APPLICATION))],
                },
                "/Swcs/X",
                id="a-dropped-root-its-sub-composition-places-back",
            ),
            pytest.param(
                {
                    "Leaf": [_bare_component("Wheel")],
                    "Swcs": [_bare_component("X"), _placing("X")],
                    "Top": [_placing("T", ("/Leaf/Wheel", _APPLICATION), ("/Swcs/X", _APPLICATION))],
                },
                "/Swcs/X",
                id="a-dropped-orphan-beside-a-kept-root",
            ),
            pytest.param(
                {
                    "Swcs": [_bare_component("Unit"), _placing("Unit")],
                    "Top": [_placing("Vehicle", ("/Swcs/Unit", _COMPOSITION))],
                },
                "/Swcs/Unit",
                id="a-composition-typed-prototype-of-the-dropped-composition",
            ),
            pytest.param(
                {
                    "Leaf": [_bare_component("Wheel")],
                    "Swcs": [_placing("Unit", ("/Leaf/Wheel", _APPLICATION)), _bare_component("Unit")],
                    "Top": [_placing("Vehicle", ("/Swcs/Unit", _APPLICATION))],
                },
                "/Swcs/Unit",
                id="a-component-typed-prototype-of-the-dropped-component",
            ),
            pytest.param(
                {
                    "Swcs": [_bare_component("Unit"), _placing("Unit")],
                    "Top": [_placing("Vehicle", ("/Swcs/Unit", _APPLICATION))],
                },
                "/Swcs/Unit",
                id="a-component-typed-prototype-of-the-kept-component",
            ),
            pytest.param(
                {
                    "Leaf": [_bare_component("Wheel")],
                    "Parts": [_bare_component("Unit"), _placing("Unit", ("/Leaf/Wheel", _APPLICATION))],
                    "Other": [_placing("Unit", ("/Leaf/Wheel", _APPLICATION))],
                    "Top": [_placing("Vehicle", ("/Other/Unit", _COMPOSITION))],
                },
                "/Parts/Unit",
                id="a-dropped-composition-like-a-placed-namesake",
            ),
        ],
    )
    def test_import_model_refuses_a_file_whatever_names_the_path(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        packages: dict[str, list[str]],
        path: str,
    ) -> None:
        refusal = _refused(tmp_path, monkeypatch, capsys, _flat_export(tmp_path, packages))

        assert f"{path} twice in one package" in refusal
        assert "(R4.3.0 [constr_2508])" in refusal

    def test_import_model_keeps_two_components_at_one_path_as_the_readers_line(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Two declarations of one kind at one path: the reader keeps the first and the import goes on."""
        source = _flat_export(
            tmp_path,
            {
                "Swcs": [_bare_component("Unit"), _bare_component("Unit")],
                "Top": [_placing("Vehicle", ("/Swcs/Unit", _APPLICATION))],
            },
        )
        manifest = project(tmp_path / "project")
        (entry,) = run_import(str(source), str(manifest), dry_run=True).skip_entries
        capsys.readouterr()

        assert _run(monkeypatch, "import", "model", "--source", str(source), "--project", str(manifest)) == 0

        assert (entry.path, entry.tag) == ("/Swcs/Unit", _APPLICATION)
        assert (entry.category, entry.rule) == (SkipCategory.EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)
        assert f"{_APPLICATION} (R4.3.0 [constr_2508])" in capsys.readouterr().out
        model_root = str(manifest.parent / "model")
        assert [swc.name for swc in read_swc_model(model_root)] == ["Unit"]
        (root,) = read_compositions(model_root)
        assert (root.name, root.root, [member.type for member in root.members]) == ("Vehicle", True, ["Unit"])

    def test_import_component_refuses_one_at_the_root_beside_a_root_composition_with_nothing_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        arxml = incoming_export(tmp_path, "root")
        model_root = target_model_root(tmp_path)
        composition_beside(model_root, "PlaceSwc")
        before = files_of(model_root)
        capsys.readouterr()

        code = _run(
            monkeypatch,
            "import",
            "component",
            "--source",
            str(arxml),
            "--project",
            str(model_root.parent / "swcraft.yaml"),
        )

        assert code == 1
        output = capsys.readouterr()
        assert "also declared as a composition" in output.out + output.err
        assert files_of(model_root) == before
