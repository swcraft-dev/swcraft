"""The writer tells a component and a composition of one name apart: each is placed by its own ``package``.

``/ComponentTypes`` is the one home of two layers, so ``arxml_xml.PackagePlacement`` keys an entry by home, layer and
name, and every path into that home names its layer. A component and a composition of one name written in two
packages are two elements in two name spaces (``[TPS_GST_00018]``, ``[constr_2508]``); in one package the writer
refuses them before anything is written, as ``rule:name.duplicate-component-type`` reports them.

The expected paths are written by hand from the placement rule (an element of ``package: P`` is
``/ComponentTypes/P/{name}``, its generated forms beside it), and the reference oracle (``reference_oracle.py``)
checks every reference of the output against the document's own path index and ``DEST``.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from engine_model import assign_uuids
from external_stubs_support import put
from lxml import etree
from model_files import make_empty_model_root, model_element_storage_name
from reference_oracle import reference_problems
from repo_paths import REPO_ROOT
from swcraft_tools import validator
from swcraft_tools.model_registry import production_registry
from swcraft_tools.schema import ApplicationDataType, Composition, SWComponent, ValueDataType
from swcraft_tools.validator import NameSpaceMembers
from swcraft_tools.writer import generate_arxml
from swcraft_tools.writer.arxml_generation.document import _package_placement
from swcraft_tools.writer.arxml_generation.naming import HOME_PACKAGE, placed_path
from swcraft_tools.writer.arxml_xml import (
    COMPOSITIONS_LAYER,
    SWC_LAYER,
    ArxmlDocument,
    PackagePlacement,
    ar_qname,
    find_element,
)

NAME = "BrakeSystem"

#: A processor, its core, a partition and a memory: the mandatory hardware layer, taken whole.
_HARDWARE = REPO_ROOT / "examples" / "basic" / "model" / "hardware"

#: ``(component package, composition package)``: every way the pair lies in two packages.
TWO_PACKAGES = [("Swcs", None), (None, "Compositions"), ("Swcs", "Compositions")]
_TWO_PACKAGE_IDS = ["component-placed", "composition-placed", "both-placed"]


def _package_path(package: str | None) -> str:
    return "/ComponentTypes" if package is None else f"/ComponentTypes/{package}"


def _with_package(document: dict[str, Any], package: str | None) -> dict[str, Any]:
    return document if package is None else {**document, "package": package}


def pair_model_root(base: Path, component_package: str | None, composition_package: str | None) -> Path:
    """Write a component and the root composition, both named :data:`NAME`, assign UUIDs, and return the model root.

    The composition places the component as ``brake`` beside a ``Sensor``, wires the two by an assembly connector
    and delegates its own port to ``brake``'s; the component budgets its runnable, so it emits ``_Timing`` too.
    """
    model_root = make_empty_model_root(base)
    shutil.copytree(_HARDWARE, model_root / "hardware", dirs_exist_ok=True)
    for document in (
        {"name": "uint8_base", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8_t"},
        {"name": "uint8", "kind": "value_type", "base": "uint8_base"},
    ):
        put(model_root, model_element_storage_name(document["name"], kind=document["kind"]), document)
    put(
        model_root,
        "interfaces/ISpeed.yaml",
        {
            "name": "ISpeed",
            "kind": "sender_receiver",
            "data_elements": [{"name": "raw", "implementation_type": "uint8"}],
        },
    )
    component = {
        "name": NAME,
        "ports": [{"name": "pOut", "direction": "provide", "interface": "ISpeed"}],
        "runnables": [
            {
                "name": "Tick",
                "events": [{"type": "timing", "period": 0.01}],
                "writes": [{"port": "pOut", "element": "raw"}],
                "wcet": "100us",
                "wcet_type": "gross",
            }
        ],
        "memory": {"RAM0": 64},
        "handle_termination_and_restart": "no_support",
    }
    put(model_root, f"swc/core/{NAME}.yaml", _with_package(component, component_package))
    sensor = {
        "name": "Sensor",
        "ports": [{"name": "rIn", "direction": "require", "interface": "ISpeed"}],
        "runnables": [
            {
                "name": "Run",
                "events": [{"type": "timing", "period": 0.01}],
                "reads": [{"port": "rIn", "element": "raw"}],
            }
        ],
        "memory": {"RAM0": 64},
        "handle_termination_and_restart": "no_support",
    }
    put(model_root, "swc/core/Sensor.yaml", sensor)
    composition = {
        "name": NAME,
        "title": "The root composition, named like the component it places",
        "root": True,
        "ports": [{"name": "pOut", "direction": "provide", "interface": "ISpeed"}],
        "members": [{"name": "brake", "type": NAME}, {"name": "sensor", "type": "Sensor"}],
        "delegations": [{"name": "Out", "port": "pOut", "member": "brake", "member_port": "pOut"}],
    }
    put(model_root, f"compositions/{NAME}.yaml", _with_package(composition, composition_package))
    put(
        model_root,
        "connectors/link.yaml",
        {"name": "link", "from": {"swc": NAME, "port": "pOut"}, "to": {"swc": "Sensor", "port": "rIn"}},
    )
    assign_uuids(model_root)
    return model_root


def _rewrite(path: Path, old: str, new: str) -> None:
    """Replace the one line *old* of *path* by *new*: how a valid, assigned model is broken on purpose."""
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def _generate(model_root: Path, tmp_path: Path) -> etree._Element:
    output = tmp_path / "out" / "model.arxml"
    generate_arxml(str(model_root), str(output))
    assert reference_problems(output) == []
    return etree.parse(str(output)).getroot()


#: The generated forms a composition may be named like, with the element the writer generates under that name.
_FORMS = [("_Implementation", "SWC-IMPLEMENTATION"), ("_Timing", "SWC-TIMING")]
_FORM_IDS = ["implementation", "timing"]


def _renamed_composition(model_root: Path, suffix: str) -> Path:
    """Rename the root composition to the component's generated form ``{NAME}{suffix}``; return the model root."""
    renamed = (model_root / "compositions" / f"{NAME}.yaml").rename(
        model_root / "compositions" / f"{NAME}{suffix}.yaml"
    )
    _rewrite(renamed, f"name: {NAME}\n", f"name: {NAME}{suffix}\n")
    return model_root


def _with_a_stub_named_like_the_composition(model_root: Path) -> Path:
    """Add the external component stub :data:`NAME`, the component renamed away, beside the root composition."""
    component = model_root / "swc" / "core" / f"{NAME}.yaml"
    component.rename(model_root / "swc" / "core" / "Brake.yaml")
    for path in (model_root / "swc" / "core" / "Brake.yaml", *model_root.rglob("link.yaml")):
        _rewrite(path, f"{NAME}\n", "Brake\n")
    _rewrite(model_root / "compositions" / f"{NAME}.yaml", f"type: {NAME}\n", "type: Brake\n")
    put(
        model_root,
        f"swc/external/{NAME}.yaml",
        {
            "name": NAME,
            "type": "application",
            "external": True,
            "external_ref": f"/Supplier/{NAME}",
            "external_dest": "APPLICATION-SW-COMPONENT-TYPE",
        },
    )
    assign_uuids(model_root)
    return model_root


def _texts(root: etree._Element, tag: str) -> list[str]:
    return [node.text for node in root.iter(ar_qname(tag))]


class TestThePairInTwoPackages:
    @pytest.mark.parametrize(("component_package", "composition_package"), TWO_PACKAGES, ids=_TWO_PACKAGE_IDS)
    def test_each_is_written_at_its_own_path(
        self, tmp_path: Path, component_package: str | None, composition_package: str | None
    ) -> None:
        model_root = pair_model_root(tmp_path, component_package, composition_package)
        assert validator.check_cross_layer_consistency(str(model_root)).consistent

        root = _generate(model_root, tmp_path)

        component_path = f"{_package_path(component_package)}/{NAME}"
        composition_path = f"{_package_path(composition_package)}/{NAME}"
        assert etree.QName(find_element(root, component_path)).localname == "APPLICATION-SW-COMPONENT-TYPE"
        assert etree.QName(find_element(root, composition_path)).localname == "COMPOSITION-SW-COMPONENT-TYPE"
        assert find_element(root, f"{_package_path(component_package)}/{NAME}_Implementation") is not None
        assert find_element(root, f"{_package_path(component_package)}/{NAME}_Timing") is not None

    @pytest.mark.parametrize(("component_package", "composition_package"), TWO_PACKAGES, ids=_TWO_PACKAGE_IDS)
    def test_every_reference_names_the_right_one(
        self, tmp_path: Path, component_package: str | None, composition_package: str | None
    ) -> None:
        root = _generate(pair_model_root(tmp_path, component_package, composition_package), tmp_path)

        component_path = f"{_package_path(component_package)}/{NAME}"
        composition_path = f"{_package_path(composition_package)}/{NAME}"
        behavior_path = f"{component_path}/{NAME}_InternalBehavior"
        type_trefs = {
            node.text: node.get("DEST") for node in root.iter(ar_qname("TYPE-TREF")) if node.text.endswith(NAME)
        }
        assert type_trefs == {component_path: "APPLICATION-SW-COMPONENT-TYPE"}
        assert set(_texts(root, "CONTEXT-COMPONENT-REF")) == {f"{composition_path}/brake", f"{composition_path}/sensor"}
        assert _texts(root, "TARGET-P-PORT-REF") == [f"{component_path}/pOut", f"{component_path}/pOut"]
        assert _texts(root, "TARGET-R-PORT-REF") == ["/ComponentTypes/Sensor/rIn"]
        assert _texts(root, "OUTER-PORT-REF") == [f"{composition_path}/pOut"]
        assert [path for path in _texts(root, "BEHAVIOR-REF") if NAME in path] == [behavior_path, behavior_path]

    @pytest.mark.parametrize(("suffix", "form"), _FORMS, ids=_FORM_IDS)
    @pytest.mark.parametrize("component_package", ["Swcs", None], ids=["component-placed", "component-at-home"])
    def test_a_composition_named_like_a_generated_form_in_another_package_is_written(
        self, tmp_path: Path, component_package: str | None, suffix: str, form: str
    ) -> None:
        composition_package = None if component_package else "Compositions"
        model_root = _renamed_composition(pair_model_root(tmp_path, component_package, composition_package), suffix)
        assert validator.check_cross_layer_consistency(str(model_root)).consistent

        root = _generate(model_root, tmp_path)

        generated = find_element(root, f"{_package_path(component_package)}/{NAME}{suffix}")
        composition = find_element(root, f"{_package_path(composition_package)}/{NAME}{suffix}")
        assert etree.QName(generated).localname == form
        assert etree.QName(composition).localname == "COMPOSITION-SW-COMPONENT-TYPE"


class TestThePairInOnePackage:
    @pytest.mark.parametrize("package", [None, "Shared"], ids=["home", "shared-sub-package"])
    def test_is_refused_before_anything_is_written(self, tmp_path: Path, package: str | None) -> None:
        model_root = pair_model_root(tmp_path, "Elsewhere", package)
        _rewrite(
            model_root / "swc" / "core" / f"{NAME}.yaml",
            "package: Elsewhere\n",
            f"package: {package}\n" if package else "",
        )
        output = tmp_path / "out" / "model.arxml"

        with pytest.raises(ValueError, match="Colliding /ComponentTypes SHORT-NAME") as refused:
            generate_arxml(str(model_root), str(output))

        assert f"composition '{NAME}' and the component of that name in swc/, both in '{_package_path(package)}'" in (
            str(refused.value)
        )
        assert "set package on one of them" in str(refused.value)
        assert not output.parent.exists()

    @pytest.mark.parametrize(("suffix", "form"), _FORMS, ids=_FORM_IDS)
    def test_a_composition_named_like_a_generated_form_in_a_shared_sub_package_is_refused(
        self, tmp_path: Path, suffix: str, form: str
    ) -> None:
        model_root = _renamed_composition(pair_model_root(tmp_path, "Shared", None), suffix)
        _rewrite(model_root / "compositions" / f"{NAME}{suffix}.yaml", "root: true\n", "root: true\npackage: Shared\n")
        output = tmp_path / "out" / "model.arxml"

        with pytest.raises(ValueError, match="Colliding /ComponentTypes SHORT-NAME") as refused:
            generate_arxml(str(model_root), str(output))

        assert (
            f"composition '{NAME}{suffix}' and the {form} generated for component '{NAME}', "
            "both in '/ComponentTypes/Shared'"
        ) in str(refused.value)
        assert not output.parent.exists()


class TestAnExternalStubClaimsTheHome:
    def test_a_composition_of_its_name_at_the_home_is_refused_naming_the_composition_as_the_one_to_move(
        self, tmp_path: Path
    ) -> None:
        model_root = _with_a_stub_named_like_the_composition(pair_model_root(tmp_path, None, "Compositions"))
        _rewrite(model_root / "compositions" / f"{NAME}.yaml", "package: Compositions\n", "")
        output = tmp_path / "out" / "model.arxml"

        with pytest.raises(ValueError, match="Colliding /ComponentTypes SHORT-NAME") as refused:
            generate_arxml(str(model_root), str(output))

        assert f"composition '{NAME}' and the external component stub of that name in swc/" in str(refused.value)
        assert "on the composition beside an external component stub" in str(refused.value)
        assert not output.parent.exists()

    def test_a_composition_of_its_name_in_a_sub_package_is_written(self, tmp_path: Path) -> None:
        model_root = _with_a_stub_named_like_the_composition(pair_model_root(tmp_path, None, "Compositions"))

        root = _generate(model_root, tmp_path)

        assert etree.QName(find_element(root, f"/ComponentTypes/Compositions/{NAME}")).localname == (
            "COMPOSITION-SW-COMPONENT-TYPE"
        )
        assert find_element(root, f"/ComponentTypes/{NAME}") is None


class TestTheLayerIsPartOfTheKey:
    def test_placed_path_into_component_types_names_its_layer(self) -> None:
        with pytest.raises(TypeError, match="name the element's layer"):
            placed_path(HOME_PACKAGE.COMPONENT_TYPES, NAME)
        assert placed_path(HOME_PACKAGE.COMPONENT_TYPES, NAME, layer=COMPOSITIONS_LAYER) == f"/ComponentTypes/{NAME}"

    def test_a_layer_the_home_does_not_hold_is_refused(self) -> None:
        with pytest.raises(TypeError, match="holds no layer 'swc'"):
            placed_path(HOME_PACKAGE.PORT_INTERFACES, "ISpeed", layer=SWC_LAYER)

    def test_creating_in_component_types_names_its_layer(self) -> None:
        document = ArxmlDocument()
        with pytest.raises(TypeError, match="name the element's layer"):
            document.component_types.create_element("APPLICATION-SW-COMPONENT-TYPE", NAME)
        assert document.component_types.element_claims == ()

    def test_every_homes_layers_are_contract_layers(self) -> None:
        layers = [layer for home in PackagePlacement.Home for layer in home.layers]
        assert sorted(layers) == sorted(set(layers))
        assert set(layers) <= set(production_registry().layer_names)
        assert PackagePlacement.Home.COMPONENT_TYPES.layers == (SWC_LAYER, COMPOSITIONS_LAYER)

    def test_one_name_of_two_layers_in_two_packages_is_two_entries(self) -> None:
        table = _package_placement(
            _space(
                swcs=[SWComponent(name=NAME, package="Swcs")],
                compositions=[Composition(name=NAME, title=NAME, package="Compositions")],
            )
        )
        assert table.package_of("ComponentTypes", NAME, layer=SWC_LAYER) == "Swcs"
        assert table.package_of("ComponentTypes", f"{NAME}_Implementation", layer=SWC_LAYER) == "Swcs"
        assert table.package_of("ComponentTypes", NAME, layer=COMPOSITIONS_LAYER) == "Compositions"
        assert table.declared == {("ComponentTypes", SWC_LAYER, NAME), ("ComponentTypes", COMPOSITIONS_LAYER, NAME)}

    def test_two_declared_entries_of_one_layer_in_two_packages_raise(self) -> None:
        with pytest.raises(ValueError, match=f"'{NAME}' is placed twice in ComponentTypes, in 'P' and in 'Q'"):
            _package_placement(_space(swcs=[SWComponent(name=NAME, package="P"), SWComponent(name=NAME, package="Q")]))

    def test_a_table_entry_under_a_layer_its_package_does_not_hold_is_refused(self) -> None:
        with pytest.raises(ValueError, match="names a layer its package does not hold"):
            PackagePlacement(entries={("PortInterfaces", SWC_LAYER, "I"): None})

    def test_a_declared_type_keeps_its_place_beside_a_form_that_is_never_emitted(self) -> None:
        """``A_Unit`` with its own ``package`` beside an application type ``A`` stating no ``unit``, in both orders."""
        app = ApplicationDataType.model_validate({"name": "A", "kind": "application_type"})
        unit = ValueDataType(name="A_Unit", kind="value_type", base="b", package="P")
        tables = [_package_placement(_space(data_types=types)) for types in ([unit, app], [app, unit])]
        assert tables[0].entries == tables[1].entries
        assert tables[0].package_of("DataTypes/Implementation", "A_Unit") == "P"
        assert tables[0].package_of("DataTypes/Application", "A_Unit") is None


def _space(**given: Any) -> NameSpaceMembers:
    """The name space of *given* layers; every other layer is empty."""
    layers: dict[str, Any] = {
        "swcs": [],
        "interfaces": [],
        "data_types": [],
        "compositions": [],
        "connectors": [],
        "mapping_sets": [],
        "elements": (),
    }
    return NameSpaceMembers(**{**layers, **given})
