"""Two declarations of one composition's name space under one name: what ``import model`` keeps and what it says.

A composition is an ``Identifiable``, so its ports, its members and its connectors share one name space and a
``SHORT-NAME`` is unique in it ignoring case (``[constr_2508]``, GST R4.2.2 ``:2635``, R4.3.0 ``:2711``). A file
that breaks the rule is imported with one declaration of the name: the first in document order that the mapper keeps.
The later ones are skipped under the rule, and what names them is a chained skip. When the first is skipped for a
reason of its own, the later one is imported and the report says which declaration of the shared path it holds, among
the notices that cost nothing. The expected models are written by hand from that rule and the file's order.

A component's port and its internal behaviour of one name are both kept: the behaviour's name is SWCraft's own, and
its own line says so.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from project_support import init_project
from swcraft_tools.arxml_import import run_import
from swcraft_tools.arxml_reader import SkipCategory, StandardRule
from swcraft_tools.cli import main
from swcraft_tools.component_exchange import LossyComponentImportError, import_component
from swcraft_tools.reader import read_compositions, read_swc_model
from swcraft_tools.yaml_load import load_yaml_document

_INTERFACE = '<PROVIDED-INTERFACE-TREF DEST="CLIENT-SERVER-INTERFACE">/If/IPump</PROVIDED-INTERFACE-TREF>'
_REQUIRED = '<REQUIRED-INTERFACE-TREF DEST="CLIENT-SERVER-INTERFACE">/If/IPump</REQUIRED-INTERFACE-TREF>'
_PORT_TAGS = ("P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE")


def _port(name: str, *, interface: bool = True) -> str:
    return f"<P-PORT-PROTOTYPE><SHORT-NAME>{name}</SHORT-NAME>{_INTERFACE if interface else ''}</P-PORT-PROTOTYPE>"


def _member(name: str, type_name: str = "Pump", *, typed: bool = True) -> str:
    tref = f'<TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Swc/{type_name}</TYPE-TREF>' if typed else ""
    return f"<SW-COMPONENT-PROTOTYPE><SHORT-NAME>{name}</SHORT-NAME>{tref}</SW-COMPONENT-PROTOTYPE>"


def _delegation(name: str, member: str, outer: str = "pOut") -> str:
    return (
        f"<DELEGATION-SW-CONNECTOR><SHORT-NAME>{name}</SHORT-NAME><INNER-PORT-IREF><P-PORT-IN-COMPOSITION-INSTANCE-REF>"
        f'<CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Swc/Plant/{member}</CONTEXT-COMPONENT-REF>'
        '<TARGET-P-PORT-REF DEST="P-PORT-PROTOTYPE">/Swc/Pump/pRun</TARGET-P-PORT-REF>'
        "</P-PORT-IN-COMPOSITION-INSTANCE-REF></INNER-PORT-IREF>"
        f'<OUTER-PORT-REF DEST="P-PORT-PROTOTYPE">/Swc/Plant/{outer}</OUTER-PORT-REF></DELEGATION-SW-CONNECTOR>'
    )


def _assembly(name: str, provider: str = "Driver") -> str:
    return (
        f"<ASSEMBLY-SW-CONNECTOR><SHORT-NAME>{name}</SHORT-NAME><PROVIDER-IREF>"
        f'<CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Swc/Plant/{provider}</CONTEXT-COMPONENT-REF>'
        '<TARGET-P-PORT-REF DEST="P-PORT-PROTOTYPE">/Swc/Pump/pRun</TARGET-P-PORT-REF></PROVIDER-IREF><REQUESTER-IREF>'
        '<CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Swc/Plant/Panel</CONTEXT-COMPONENT-REF>'
        '<TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Swc/Valve/rRun</TARGET-R-PORT-REF></REQUESTER-IREF>'
        "</ASSEMBLY-SW-CONNECTOR>"
    )


def _component(name: str, ports: str, behaviour: str) -> str:
    return (
        f"<APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>{name}</SHORT-NAME><PORTS>{ports}</PORTS><INTERNAL-BEHAVIORS>"
        f"<SWC-INTERNAL-BEHAVIOR><SHORT-NAME>{behaviour}</SHORT-NAME>"
        "<HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>"
        "<SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>"
        "</SWC-INTERNAL-BEHAVIOR></INTERNAL-BEHAVIORS></APPLICATION-SW-COMPONENT-TYPE>"
    )


def _export(plant: str, extra: str = "", *, components: str | None = None) -> str:
    """A 4.3.0 export of one interface, the components ``Pump`` and ``Valve`` (or *components*) and *plant*."""
    valve_port = f"<R-PORT-PROTOTYPE><SHORT-NAME>rRun</SHORT-NAME>{_REQUIRED}</R-PORT-PROTOTYPE>"
    if components is None:
        components = _component("Pump", _port("pRun"), "Pump_IB") + _component("Valve", valve_port, "Valve_IB")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-3-0.xsd"><AR-PACKAGES>'
        "<AR-PACKAGE><SHORT-NAME>If</SHORT-NAME><ELEMENTS><CLIENT-SERVER-INTERFACE><SHORT-NAME>IPump</SHORT-NAME>"
        "<OPERATIONS><CLIENT-SERVER-OPERATION><SHORT-NAME>Start</SHORT-NAME></CLIENT-SERVER-OPERATION></OPERATIONS>"
        "</CLIENT-SERVER-INTERFACE></ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Swc</SHORT-NAME><ELEMENTS>"
        f"{components}{extra}{plant}"
        "</ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>"
    )


def _plant(ports: str | None, members: str | None, connectors: str, *, members_first: bool = False) -> str:
    """The composition ``Plant``; a ``None`` block is not written at all."""
    blocks = [
        f"<PORTS>{ports}</PORTS>" if ports is not None else "",
        f"<COMPONENTS>{members}</COMPONENTS>" if members is not None else "",
    ]
    if members_first:
        blocks.reverse()
    return (
        f"<COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Plant</SHORT-NAME>{''.join(blocks)}"
        f"<CONNECTORS>{connectors}</CONNECTORS></COMPOSITION-SW-COMPONENT-TYPE>"
    )


def _run(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setattr("sys.argv", ["swcraft", *argv])
    try:
        main()
    except SystemExit as exit_:
        return int(exit_.code or 0)
    return 0


def _project(base: Path) -> Path:
    """A project scaffolded by ``swcraft init``, written at 4.3.0 like the exports; its manifest."""
    manifest = init_project(base) / "swcraft.yaml"
    with manifest.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write('arxml_version: "4.3.0"\n')
    return manifest


def _imported(tmp_path: Path, text: str) -> tuple[Path, Any]:
    source = tmp_path / "export.arxml"
    source.write_text(text, encoding="utf-8", newline="\n")
    manifest = _project(tmp_path / "project")
    return manifest, run_import(str(source), str(manifest))


def _plant_of(manifest: Path) -> Any:
    (plant,) = [c for c in read_compositions(str(manifest.parent / "model")) if c.name == "Plant"]
    return plant


def _connector_names(manifest: Path) -> list[str]:
    folder = manifest.parent / "model" / "connectors"
    return sorted(load_yaml_document(p.read_text(encoding="utf-8"))["name"] for p in folder.glob("*.yaml"))


def _at(report: Any, path: str) -> list[tuple[str, Any]]:
    return [(entry.tag, entry) for entry in report.skip_entries if entry.path == path]


def _assert_the_report_agrees_with_the_model(report: Any, manifest: Path) -> None:
    """No declaration the model holds has a skip line at its path under its own tag, and every one skipped is absent."""
    plant = _plant_of(manifest)
    kept = {
        **{(f"/Swc/Plant/{port.name}", tag): True for port in plant.ports for tag in _PORT_TAGS},
        **{(f"/Swc/Plant/{member.name}", "SW-COMPONENT-PROTOTYPE"): True for member in plant.members},
        **{(f"/Swc/Plant/{d.name}", "DELEGATION-SW-CONNECTOR"): True for d in plant.delegations},
        **{(f"/Swc/Plant/{name}", "ASSEMBLY-SW-CONNECTOR"): True for name in _connector_names(manifest)},
    }
    contradicted = [(entry.path, entry.tag) for entry in report.skip_entries if (entry.path, entry.tag) in kept]
    assert contradicted == []
    assert not any("this declaration is dropped" in entry.reason for entry in report.skip_entries)


def _assert_check_model_accepts(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, manifest: Path) -> None:
    capsys.readouterr()
    code = _run(monkeypatch, "check-model", "--project", str(manifest), "--format", "json")
    errors = [f["rule"] for f in json.loads(capsys.readouterr().out)["findings"] if f["severity"] == "error"]
    assert (code, errors) == (0, [])


def _assert_one_name_rule(entry: Any) -> None:
    assert (entry.category, entry.rule) == (SkipCategory.EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)


class TestAPortAndAMemberOfOneName:
    def test_port_first_both_importable_keeps_the_port_and_chains_what_names_the_member(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        """The port comes first: the member is skipped under the rule, and the delegation through it is chained."""
        text = _export(_plant(_port("Driver") + _port("pOut"), _member("Driver"), _delegation("OutToDriver", "Driver")))
        manifest, report = _imported(tmp_path, text)

        plant = _plant_of(manifest)
        assert ([p.name for p in plant.ports], [m.name for m in plant.members], plant.delegations) == (
            ["Driver", "pOut"],
            [],
            [],
        )
        ((tag, member),) = _at(report, "/Swc/Plant/Driver")
        assert tag == "SW-COMPONENT-PROTOTYPE"
        _assert_one_name_rule(member)
        assert "port 'Driver'" in member.reason
        ((_, delegation),) = _at(report, "/Swc/Plant/OutToDriver")
        assert (delegation.category, delegation.rule) == (member.category, member.rule)
        assert report.shared_path_lines == []
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)

    def test_port_first_and_skipped_imports_the_member_and_says_which_declaration_it_is(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        """The port has no interface: the member is imported with its delegation, and the notice names the pair."""
        ports = _port("Driver", interface=False) + _port("pOut")
        manifest, report = _imported(tmp_path, _export(_plant(ports, _member("Driver"), _delegation("Out", "Driver"))))

        plant = _plant_of(manifest)
        assert [m.name for m in plant.members] == ["Driver"]
        assert [(d.name, d.member, d.member_port) for d in plant.delegations] == [("Out", "Driver", "pRun")]
        assert [tag for tag, _entry in _at(report, "/Swc/Plant/Driver")] == ["P-PORT-PROTOTYPE"]
        (line,) = report.shared_path_lines
        assert "/Swc/Plant/Driver" in line
        assert "SW-COMPONENT-PROTOTYPE is imported" in line
        assert f"  - {line}" in report.render().splitlines()
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)

    def test_member_first_both_importable_keeps_the_member_and_chains_what_names_the_port(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        """A file putting COMPONENTS before PORTS: the member is first, so the port is skipped, and its delegation."""
        plant_text = _plant(
            _port("Driver") + _port("pOut"),
            _member("Driver"),
            _delegation("OutToDriver", "Driver", outer="Driver"),
            members_first=True,
        )
        manifest, report = _imported(tmp_path, _export(plant_text))

        plant = _plant_of(manifest)
        assert ([p.name for p in plant.ports], [m.name for m in plant.members]) == (["pOut"], ["Driver"])
        assert plant.delegations == []
        ((tag, port),) = _at(report, "/Swc/Plant/Driver")
        assert tag == "P-PORT-PROTOTYPE"
        _assert_one_name_rule(port)
        ((_, delegation),) = _at(report, "/Swc/Plant/OutToDriver")
        assert (delegation.category, delegation.rule) == (port.category, port.rule)
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)

    def test_member_first_and_skipped_imports_the_port_and_says_which_declaration_it_is(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        """The member has no TYPE-TREF: the port is imported, and the notice names the pair."""
        plant_text = _plant(_port("Driver") + _port("pOut"), _member("Driver", typed=False), "", members_first=True)
        manifest, report = _imported(tmp_path, _export(plant_text))

        plant = _plant_of(manifest)
        assert ([p.name for p in plant.ports], plant.members) == (["Driver", "pOut"], [])
        assert [tag for tag, _entry in _at(report, "/Swc/Plant/Driver")] == ["SW-COMPONENT-PROTOTYPE"]
        (line,) = report.shared_path_lines
        assert "P-PORT-PROTOTYPE is imported" in line
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)

    def test_a_case_only_pair_is_decided_as_the_name_rule_compares(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        """``driver`` and ``Driver`` are one name to the rule: the later member is skipped, with no shared path."""
        text = _export(_plant(_port("driver") + _port("pOut"), _member("Driver"), _delegation("Out", "Driver")))
        manifest, report = _imported(tmp_path, text)

        plant = _plant_of(manifest)
        assert ([p.name for p in plant.ports], plant.members) == (["driver", "pOut"], [])
        ((tag, member),) = _at(report, "/Swc/Plant/Driver")
        assert tag == "SW-COMPONENT-PROTOTYPE"
        _assert_one_name_rule(member)
        assert report.shared_path_lines == []
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)


class TestAConnectorOfANameThePortsOrMembersHold:
    def test_an_assembly_connector_named_like_a_member_is_skipped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        """The connector comes last in the file, so the member keeps the name."""
        members = _member("Driver") + _member("Panel", "Valve")
        manifest, report = _imported(tmp_path, _export(_plant(_port("pOut"), members, _assembly("Driver"))))

        assert [m.name for m in _plant_of(manifest).members] == ["Driver", "Panel"]
        assert _connector_names(manifest) == []
        ((tag, connector),) = _at(report, "/Swc/Plant/Driver")
        assert tag == "ASSEMBLY-SW-CONNECTOR"
        _assert_one_name_rule(connector)
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)

    def test_a_delegation_named_like_a_port_is_skipped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        ports = _port("pOut") + _port("OutToDriver")
        manifest, report = _imported(
            tmp_path, _export(_plant(ports, _member("Driver"), _delegation("OutToDriver", "Driver")))
        )

        plant = _plant_of(manifest)
        assert ([p.name for p in plant.ports], plant.delegations) == (["pOut", "OutToDriver"], [])
        ((tag, delegation),) = _at(report, "/Swc/Plant/OutToDriver")
        assert tag == "DELEGATION-SW-CONNECTOR"
        _assert_one_name_rule(delegation)
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)

    def test_a_connector_named_like_a_skipped_port_is_imported_and_the_notice_says_so(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        ports = _port("pOut") + _port("Link", interface=False)
        members = _member("Driver") + _member("Panel", "Valve")
        manifest, report = _imported(tmp_path, _export(_plant(ports, members, _assembly("Link"))))

        assert _connector_names(manifest) == ["Link"]
        (line,) = report.shared_path_lines
        assert "/Swc/Plant/Link" in line
        assert "ASSEMBLY-SW-CONNECTOR is imported" in line
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)

    def test_a_composition_without_ports_keeps_the_member_a_connector_is_named_like(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        """No ``PORTS`` block: the blocks are read in the schema's order, and the connector is the later one."""
        members = _member("Driver") + _member("Panel", "Valve")
        manifest, report = _imported(tmp_path, _export(_plant(None, members, _assembly("Driver"))))

        plant = _plant_of(manifest)
        assert ([p.name for p in plant.ports], [m.name for m in plant.members]) == ([], ["Driver", "Panel"])
        assert _connector_names(manifest) == []
        ((tag, connector),) = _at(report, "/Swc/Plant/Driver")
        assert tag == "ASSEMBLY-SW-CONNECTOR"
        _assert_one_name_rule(connector)
        _assert_the_report_agrees_with_the_model(report, manifest)
        _assert_check_model_accepts(monkeypatch, capsys, manifest)

    def test_a_composition_without_members_keeps_the_port_a_connector_is_named_like(self, tmp_path: Path) -> None:
        """No ``COMPONENTS`` block: the port keeps the name, and the connector is skipped under the rule."""
        manifest, report = _imported(tmp_path, _export(_plant(_port("pOut") + _port("Link"), None, _assembly("Link"))))

        plant = _plant_of(manifest)
        assert ([p.name for p in plant.ports], plant.members) == (["pOut", "Link"], [])
        assert _connector_names(manifest) == []
        ((tag, connector),) = _at(report, "/Swc/Plant/Link")
        assert tag == "ASSEMBLY-SW-CONNECTOR"
        _assert_one_name_rule(connector)
        assert report.shared_path_lines == []
        _assert_the_report_agrees_with_the_model(report, manifest)


_ODD = _component("Odd", _port("Same"), "Same").replace(
    "<HANDLE-TERMINATION-AND-RESTART>",
    "<RUNNABLES><RUNNABLE-ENTITY><SHORT-NAME>Run</SHORT-NAME><MINIMUM-START-INTERVAL>0</MINIMUM-START-INTERVAL>"
    "<CAN-BE-INVOKED-CONCURRENTLY>false</CAN-BE-INVOKED-CONCURRENTLY><SYMBOL>Run</SYMBOL></RUNNABLE-ENTITY>"
    "</RUNNABLES><HANDLE-TERMINATION-AND-RESTART>",
)


class TestAComponentPortAndItsBehaviourOfOneName:
    def test_import_model_keeps_both_and_calls_neither_dropped(self, tmp_path: Path) -> None:
        text = _export(_plant(_port("pOut"), _member("Driver"), _delegation("Out", "Driver")), extra=_ODD)
        manifest, report = _imported(tmp_path, text)

        (odd,) = [swc for swc in read_swc_model(str(manifest.parent / "model")) if swc.name == "Odd"]
        assert ([p.name for p in odd.ports], [r.name for r in odd.runnables]) == (["Same"], ["Run"])
        assert [tag for tag, _entry in _at(report, "/Swc/Odd/Same") if tag != "SHORT-NAME"] == []
        assert report.shared_path_lines == []

    def test_import_component_imports_the_component(self, tmp_path: Path) -> None:
        source = tmp_path / "odd.arxml"
        source.write_text(_export("", components=_ODD), encoding="utf-8", newline="\n")
        model_root = _project(tmp_path / "project").parent / "model"

        report = import_component(str(source), str(model_root))

        assert (report.swc, report.swc_action) == ("Odd", "created")
        (odd,) = [swc for swc in read_swc_model(str(model_root)) if swc.name == "Odd"]
        assert ([p.name for p in odd.ports], [r.name for r in odd.runnables]) == (["Same"], ["Run"])
        assert not any("this declaration is dropped" in line for line in report.skip_lines)

    def test_the_behaviour_after_the_port_is_walked_and_judged(self, tmp_path: Path) -> None:
        source = tmp_path / "odd.arxml"
        vendor = '<ADMIN-DATA><SDGS><SDG GID="Vendor"><SD GID="Budget">512</SD></SDG></SDGS></ADMIN-DATA>'
        odd = _ODD.replace("<SYMBOL>Run</SYMBOL>", f"<SYMBOL>Run</SYMBOL>{vendor}")
        source.write_text(_export("", components=odd), encoding="utf-8", newline="\n")
        model_root = _project(tmp_path / "project").parent / "model"

        with pytest.raises(LossyComponentImportError) as exc:
            import_component(str(source), str(model_root))

        assert "ADMIN-DATA" in str(exc.value)

    def test_import_model_reads_the_behaviours_runnable_and_reports_its_admin_data(self, tmp_path: Path) -> None:
        vendor = '<ADMIN-DATA><SDGS><SDG GID="Vendor"><SD GID="Budget">512</SD></SDG></SDGS></ADMIN-DATA>'
        odd = _ODD.replace("<SYMBOL>Run</SYMBOL>", f"<SYMBOL>Run</SYMBOL>{vendor}")
        text = _export(_plant(_port("pOut"), _member("Driver"), _delegation("Out", "Driver")), extra=odd)
        manifest, report = _imported(tmp_path, text)

        (swc,) = [swc for swc in read_swc_model(str(manifest.parent / "model")) if swc.name == "Odd"]
        assert ([p.name for p in swc.ports], [r.name for r in swc.runnables]) == (["Same"], ["Run"])
        assert [tag for tag, _entry in _at(report, "/Swc/Odd/Same/Run")] == ["ADMIN-DATA"]


_BEHAVIOUR_IN_A_COMPOSITION = (
    "<INTERNAL-BEHAVIORS><SWC-INTERNAL-BEHAVIOR><SHORT-NAME>Driver</SHORT-NAME>"
    "</SWC-INTERNAL-BEHAVIOR></INTERNAL-BEHAVIORS>"
)


class TestAnInternalBehaviourInAComposition:
    @pytest.mark.parametrize("behaviour_first", [False, True], ids=["after-the-ports", "before-the-ports"])
    def test_one_named_like_a_port_is_skipped_and_the_port_imported(
        self, tmp_path: Path, behaviour_first: bool
    ) -> None:
        """A composition's internal behaviour sharing a port's path is skipped with a line, and the port imported.

        The file is schema-invalid: a composition reads no internal behaviour, wherever the file writes it.
        """
        plant_text = _plant(_port("Driver") + _port("pOut"), _member("Drv"), "")
        if behaviour_first:
            plant_text = plant_text.replace("<PORTS>", _BEHAVIOUR_IN_A_COMPOSITION + "<PORTS>")
        else:
            plant_text = plant_text.replace("<CONNECTORS>", _BEHAVIOUR_IN_A_COMPOSITION + "<CONNECTORS>")
        manifest, report = _imported(tmp_path, _export(plant_text))

        assert [p.name for p in _plant_of(manifest).ports] == ["Driver", "pOut"]
        ((tag, behaviour),) = _at(report, "/Swc/Plant/Driver")
        assert (tag, behaviour.category) == ("SWC-INTERNAL-BEHAVIOR", SkipCategory.NOT_SUPPORTED)
        (line,) = report.shared_path_lines
        assert "P-PORT-PROTOTYPE is imported" in line
        _assert_the_report_agrees_with_the_model(report, manifest)


#: The one stub the import mints for ``/Ext/IAbsent``: its leaf and ``_ext0``, no other stub path ending so
#: (the stub naming rule of the import's guide page).
_STUB_OF_THE_ABSENT_INTERFACE = "IAbsent_ext0"
_UUID_OF_THE_PORT = "6f1c2e7a-0b3d-4c55-9a1e-2d4f6b8c0a11"
_UUID_OF_THE_MEMBER = "0c9e8d7b-6a5f-4e3d-8c2b-1a0f9e8d7c6b"


class TestTheDeclarationKeptAtASharedPath:
    def test_a_member_named_like_a_port_places_no_type_for_a_later_member(self, tmp_path: Path) -> None:
        text = _export(_plant(_port("pOut") + _port("Drv"), _member("Drv") + _member("Drv2"), ""))
        manifest, report = _imported(tmp_path, text)

        assert [m.name for m in _plant_of(manifest).members] == ["Drv2"]
        assert _at(report, "/Swc/Plant/Drv2") == []

    def test_the_port_kept_after_a_member_reads_its_own_interface_reference(self, tmp_path: Path) -> None:
        absent = '<PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Ext/IAbsent</PROVIDED-INTERFACE-TREF>'
        port = f"<P-PORT-PROTOTYPE><SHORT-NAME>Driver</SHORT-NAME>{absent}</P-PORT-PROTOTYPE>"
        text = _export(_plant(_port("pOut") + port, _member("Driver", typed=False), "", members_first=True))
        manifest, _report = _imported(tmp_path, text)

        (kept,) = [p for p in _plant_of(manifest).ports if p.name == "Driver"]
        assert kept.interface == _STUB_OF_THE_ABSENT_INTERFACE
        stub = load_yaml_document(
            (manifest.parent / "model" / "interfaces" / f"{_STUB_OF_THE_ABSENT_INTERFACE}.yaml").read_text(
                encoding="utf-8"
            )
        )
        assert (stub["name"], stub["external_ref"]) == (_STUB_OF_THE_ABSENT_INTERFACE, "/Ext/IAbsent")

    def test_the_port_kept_after_a_member_keeps_its_own_uuid(self, tmp_path: Path) -> None:
        port = _port("Driver").replace("<P-PORT-PROTOTYPE>", f'<P-PORT-PROTOTYPE UUID="{_UUID_OF_THE_PORT}">')
        member = _member("Driver", typed=False).replace(
            "<SW-COMPONENT-PROTOTYPE>", f'<SW-COMPONENT-PROTOTYPE UUID="{_UUID_OF_THE_MEMBER}">'
        )
        text = _export(_plant(_port("pOut") + port, member, "", members_first=True))
        manifest, report = _imported(tmp_path, text)

        (kept,) = [p for p in _plant_of(manifest).ports if p.name == "Driver"]
        assert kept.uuid == _UUID_OF_THE_PORT
        assert [tag for tag, _entry in _at(report, "/Swc/Plant/Driver") if tag == "UUID"] == []
