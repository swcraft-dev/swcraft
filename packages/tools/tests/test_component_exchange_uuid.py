"""``swcraft import component`` keeps the target's identity, and ``export component`` writes the model's.

The target is the engine-written model stating a UUID on one element or member of every kind
(``uuid_model_support``); the file is SWCraft's own export of its ``Provider``, with the ``UUID`` attributes a
case restates edited in, as another tool's export would state them. Each expected value is the model's stated one or
the file's, never read off the import.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml
from engine_model import commit_on_scaffold, create, layer_of
from fixed_uuids import without_uuid_lines
from lxml import etree
from swcraft_tools.component_exchange import export_component, import_component
from swcraft_tools.reader import read_swc_model
from swcraft_tools.validator import check_duplicate_uuids
from swcraft_tools.yaml_load import load_yaml_document
from uuid_model_support import EMITTED, every_uuid_kind_model, stated_uuid

NS = "{http://autosar.org/schema/r4.0}"


def _node(root: etree._Element, kind_id: str) -> etree._Element:
    tag, short_name = EMITTED[kind_id]
    (node,) = [each for each in root.iter(f"{NS}{tag}") if each.findtext(f"{NS}SHORT-NAME") == short_name]
    return node


def _restated(source: Path, target: Path, values: dict[str, str], *, period: str | None = None) -> Path:
    """Write *source* to *target* with each kind id's element ``UUID`` set; *period* sets the timing event's."""
    tree = etree.parse(str(source))
    for kind_id, value in values.items():
        _node(tree.getroot(), kind_id).set("UUID", value)
    if period is not None:
        _node(tree.getroot(), "kind:swc.timing_event").find(f"{NS}PERIOD").text = period
    target.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))
    return target


def _provider(model_root: Path):
    (provider,) = [swc for swc in read_swc_model(str(model_root)) if swc.name == "Provider"]
    return provider


def _runnable(swc, name: str):
    (runnable,) = [each for each in swc.runnables if each.name == name]
    return runnable


def _port(swc, name: str):
    (port,) = [each for each in swc.ports if each.name == name]
    return port


@pytest.fixture
def target(tmp_path: Path) -> Path:
    """The target's model root, every kind stating its UUID."""
    return every_uuid_kind_model(tmp_path / "target" / "model")


@pytest.fixture
def exported(target: Path, tmp_path: Path) -> Path:
    """SWCraft's export of the target's ``Provider``, stating the model's UUIDs."""
    path = tmp_path / "Provider.arxml"
    export_component(str(target), "Provider", str(path))
    return path


_OWN = ("kind:swc.swc", "kind:swc.port", "kind:swc.runnable")
_FILE_VALUES = {kind_id: f"file-{kind_id.rsplit('.', 1)[1]}" for kind_id in _OWN}


class TestExportWritesTheModels:
    def test_every_part_of_the_component_and_its_closure_carries_the_stated_uuid(self, exported: Path) -> None:
        root = etree.parse(str(exported)).getroot()
        for kind_id in (*_OWN, "kind:swc.timing_event", "kind:interfaces.sender_receiver", "kind:base_types.base_type"):
            assert _node(root, kind_id).get("UUID") == stated_uuid(kind_id), kind_id


class TestAComponentTheTargetHolds:
    def test_an_update_keeps_the_targets_uuids_and_reports_each_difference(
        self, target: Path, exported: Path, tmp_path: Path
    ) -> None:
        source = _restated(exported, tmp_path / "file.arxml", _FILE_VALUES, period="0.02")

        report = import_component(str(source), str(target), update=True)

        assert report.swc_action == "updated"
        provider = _provider(target)
        assert provider.uuid == stated_uuid("kind:swc.swc")
        assert _port(provider, "pData").uuid == stated_uuid("kind:swc.port")
        assert _runnable(provider, "RunCyclic").uuid == stated_uuid("kind:swc.runnable")
        assert len(report.uuids_not_taken_lines) == 3, report.uuids_not_taken_lines
        for kind_id, value in _FILE_VALUES.items():
            (line,) = [line for line in report.uuids_not_taken_lines if repr(value) in line]
            assert repr(stated_uuid(kind_id)) in line
        assert report.uuid_lines == []
        assert check_duplicate_uuids(str(target)).consistent

    def test_a_new_port_stating_a_kept_ports_uuid_is_minted_afresh_and_the_kept_port_keeps_it(
        self, target: Path, exported: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        # The new port comes first in the file, so it reaches the settlement before the port it steals from.
        tree = etree.parse(str(exported))
        data = _node(tree.getroot(), "kind:swc.port")
        new = copy.deepcopy(data)
        new.find(f"{NS}SHORT-NAME").text = "pAlpha"
        data.getparent().insert(0, new)
        source = tmp_path / "file.arxml"
        source.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))

        report = import_component(str(source), str(target), update=True)

        assert report.swc_action == "updated"
        provider = _provider(target)
        assert _port(provider, "pData").uuid == stated_uuid("kind:swc.port")
        assert _port(provider, "pAlpha").uuid in fixed_uuids
        (line,) = report.uuid_lines
        assert "'pAlpha'" in line and "'pData'" in line and repr(stated_uuid("kind:swc.port")) in line
        assert check_duplicate_uuids(str(target)).consistent

    def test_an_event_whose_value_the_update_changes_keeps_the_uuid_the_file_states(
        self, target: Path, exported: Path, tmp_path: Path
    ) -> None:
        source = _restated(exported, tmp_path / "file.arxml", {}, period="0.02")

        import_component(str(source), str(target), update=True)

        (event,) = _runnable(_provider(target), "RunCyclic").events
        assert (event.period, event.uuid) == (0.02, stated_uuid("kind:swc.timing_event"))

    def test_uuid_differences_alone_are_unchanged_reported_and_write_nothing(
        self, target: Path, exported: Path, tmp_path: Path
    ) -> None:
        source = _restated(exported, tmp_path / "file.arxml", _FILE_VALUES)
        before = {path: path.read_bytes() for path in target.rglob("*.yaml")}

        report = import_component(str(source), str(target))

        assert report.swc_action == "unchanged"
        assert len(report.uuids_not_taken_lines) == 3, report.uuids_not_taken_lines
        assert report.written_paths == []
        assert {path: path.read_bytes() for path in target.rglob("*.yaml")} == before


class TestASharedDefinitionTheTargetHolds:
    def test_an_interface_and_a_type_under_other_uuids_are_reused_with_the_targets_kept(
        self, target: Path, exported: Path, tmp_path: Path
    ) -> None:
        restated = {
            "kind:interfaces.sender_receiver": "file-interface",
            "kind:interfaces.data_element": "file-element",
            "kind:base_types.base_type": "file-type",
        }
        source = _restated(exported, tmp_path / "file.arxml", restated)
        before = {path: path.read_bytes() for path in target.rglob("*.yaml")}

        report = import_component(str(source), str(target))

        assert "IData" in report.reused_interfaces
        assert "uint8_base" in report.reused_data_types
        assert {path: path.read_bytes() for path in target.rglob("*.yaml")} == before
        assert len(report.uuids_not_taken_lines) == 3, report.uuids_not_taken_lines
        for kind_id, value in restated.items():
            (line,) = [line for line in report.uuids_not_taken_lines if repr(value) in line]
            assert repr(stated_uuid(kind_id)) in line
        assert "UUIDs not taken from the file (3; " in report.render()


@pytest.fixture
def fresh(tmp_path: Path) -> Path:
    """A target holding the scaffold and one interface stating the UUID ``taken``."""
    interface = {
        "name": "IOther",
        "kind": "sender_receiver",
        "data_elements": [{"name": "flag", "implementation_type": "u8"}],
        "uuid": "taken",
    }
    u8 = {"name": "u8", "kind": "value_type", "base": "uint8_base"}
    base = {"name": "uint8_base", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8"}
    return commit_on_scaffold(
        tmp_path / "fresh" / "model",
        create(layer_of("base_type"), "uint8_base", base),
        create(layer_of("value_type"), "u8", u8),
        create(layer_of("sender_receiver"), "IOther", interface),
    )


class TestANewComponent:
    def test_it_keeps_the_files_uuids_and_mints_the_missing_ones(
        self, exported: Path, fresh: Path, fixed_uuids: list[str]
    ) -> None:
        # Another tool's export states none for this port and this runnable: the engine minted the model's.
        tree = etree.parse(str(exported))
        for tag, short_name in (("P-PORT-PROTOTYPE", "pServer"), ("RUNNABLE-ENTITY", "RunInit")):
            (node,) = [each for each in tree.iter(f"{NS}{tag}") if each.findtext(f"{NS}SHORT-NAME") == short_name]
            del node.attrib["UUID"]
        exported.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))

        report = import_component(str(exported), str(fresh))

        assert report.swc_action == "created"
        provider = _provider(fresh)
        assert provider.uuid == stated_uuid("kind:swc.swc")
        assert _port(provider, "pData").uuid == stated_uuid("kind:swc.port")
        assert _runnable(provider, "RunCyclic").uuid == stated_uuid("kind:swc.runnable")
        assert _port(provider, "pServer").uuid in fixed_uuids
        assert _runnable(provider, "RunInit").uuid in fixed_uuids
        interface = load_yaml_document((fresh / "interfaces" / "IData.yaml").read_text(encoding="utf-8"))
        assert interface["uuid"] == stated_uuid("kind:interfaces.sender_receiver")
        assert report.uuid_lines == []
        assert check_duplicate_uuids(str(fresh)).consistent

    def test_a_uuid_a_target_element_holds_is_minted_afresh_with_one_line_naming_both(
        self, exported: Path, fresh: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        source = _restated(exported, tmp_path / "file.arxml", {"kind:swc.port": "taken"})

        report = import_component(str(source), str(fresh))

        assert _port(_provider(fresh), "pData").uuid in fixed_uuids
        (line,) = report.uuid_lines
        assert "'pData'" in line and "'IOther'" in line and "'taken'" in line
        assert check_duplicate_uuids(str(fresh)).consistent

    def test_a_uuid_the_file_repeats_stays_with_its_first_holder_and_the_second_is_minted(
        self, exported: Path, fresh: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        source = _restated(exported, tmp_path / "file.arxml", {"kind:swc.port": "twice", "kind:swc.runnable": "twice"})

        report = import_component(str(source), str(fresh))

        provider = _provider(fresh)
        assert _port(provider, "pData").uuid == "twice"
        assert _runnable(provider, "RunCyclic").uuid in fixed_uuids
        (line,) = report.uuid_lines
        assert "'RunCyclic'" in line and "'pData'" in line
        assert check_duplicate_uuids(str(fresh)).consistent

    @pytest.mark.parametrize(
        ("earlier", "later"),
        [
            ("kind:swc.timing_event", "kind:swc.runnable"),
            ("kind:swc.exclusive_area", "kind:swc.runnable"),
            ("kind:interfaces.sender_receiver", "kind:swc.port"),
        ],
    )
    def test_the_first_holder_of_a_repeated_uuid_is_the_first_in_document_order(
        self, exported: Path, fresh: Path, tmp_path: Path, earlier: str, later: str
    ) -> None:
        root = etree.parse(str(exported)).getroot()
        order = list(root.iter())
        assert order.index(_node(root, earlier)) < order.index(_node(root, later))
        source = _restated(exported, tmp_path / "file.arxml", {earlier: "twice", later: "twice"})

        report = import_component(str(source), str(fresh))

        (line,) = report.uuid_lines
        holder, _, first = line.removesuffix(" -- not kept").partition(": the source's UUID 'twice' is held by ")
        assert EMITTED[later][1] in holder
        assert EMITTED[earlier][1] in first
        assert check_duplicate_uuids(str(fresh)).consistent

    def test_a_holder_is_found_at_its_own_path_not_at_another_of_its_written_name(
        self, exported: Path, fresh: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        # The access is walked before the event (RunCyclic before RunServe); the event comes first in the file.
        tree = etree.parse(str(exported))
        root = tree.getroot()
        event, access = _node(root, "kind:swc.operation_event"), _node(root, "kind:swc.data_write")
        order = list(root.iter())
        assert order.index(event) < order.index(access)
        for node in (event, access):
            node.find(f"{NS}SHORT-NAME").text = "Same"
        access.set("UUID", event.get("UUID"))
        source = tmp_path / "file.arxml"
        source.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))

        report = import_component(str(source), str(fresh))

        provider = _provider(fresh)
        assert _runnable(provider, "RunServe").events[0].uuid == event.get("UUID")
        assert _runnable(provider, "RunCyclic").writes[0].uuid in fixed_uuids
        (line,) = report.uuid_lines
        assert "RunCyclic" in line.split(":")[0]
        assert check_duplicate_uuids(str(fresh)).consistent

    def test_a_collapsed_access_stating_its_survivors_uuid_is_no_loss(
        self, exported: Path, fresh: Path, tmp_path: Path
    ) -> None:
        tree = etree.parse(str(exported))
        survivor = _node(tree.getroot(), "kind:swc.data_write")
        dropped = copy.deepcopy(survivor)
        dropped.find(f"{NS}SHORT-NAME").text = "WriteAgain"
        survivor.addnext(dropped)
        source = tmp_path / "file.arxml"
        source.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))

        report = import_component(str(source), str(fresh))

        assert report.swc_action == "created"
        assert [line for line in report.not_carried_lines if line.startswith("UUID ")] == []
        assert report.uuid_lines == []
        assert _runnable(_provider(fresh), "RunCyclic").writes[0].uuid == survivor.get("UUID")

    def test_a_collapsed_access_stating_another_uuid_is_reported_at_its_own_path(
        self, exported: Path, fresh: Path, tmp_path: Path
    ) -> None:
        tree = etree.parse(str(exported))
        survivor = _node(tree.getroot(), "kind:swc.data_write")
        dropped = copy.deepcopy(survivor)
        dropped.find(f"{NS}SHORT-NAME").text = "WriteAgain"
        dropped.set("UUID", "dropped")
        survivor.addnext(dropped)
        source = tmp_path / "file.arxml"
        source.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))

        report = import_component(str(source), str(fresh))

        assert report.swc_action == "created"
        assert [line.split(":")[0] for line in report.not_carried_lines if line.startswith("UUID ")] == [
            "UUID /ComponentTypes/Provider/Provider_InternalBehavior/RunCyclic/WriteAgain"
        ]
        assert _runnable(_provider(fresh), "RunCyclic").writes[0].uuid == survivor.get("UUID")


def test_the_target_element_counterpart_is_not_a_conflict_with_itself(target: Path, exported: Path) -> None:
    """A re-import of the model's own export is unchanged: each part's UUID is its counterpart's, no line."""
    report = import_component(str(exported), str(target))

    assert report.swc_action == "unchanged"
    assert (report.uuids_not_taken_lines, report.uuid_lines) == ([], [])


def test_an_update_of_a_target_stating_none_takes_the_files(target: Path, exported: Path, tmp_path: Path) -> None:
    """A target component stating no UUID, as a model written before the field: the file's is taken."""
    (stored,) = (target / "swc").rglob("Provider.yaml")
    stored.write_text(without_uuid_lines(stored.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    source = _restated(exported, tmp_path / "file.arxml", {}, period="0.02")

    report = import_component(str(source), str(target), update=True)

    assert report.swc_action == "updated"
    provider = _provider(target)
    assert (provider.uuid, _port(provider, "pData").uuid) == (stated_uuid("kind:swc.swc"), stated_uuid("kind:swc.port"))
    assert report.uuids_not_taken_lines == []


def test_an_update_where_the_file_states_none_for_a_part_keeps_the_targets(
    target: Path, exported: Path, tmp_path: Path
) -> None:
    source = _restated(exported, tmp_path / "file.arxml", {}, period="0.02")
    tree = etree.parse(str(source))
    del _node(tree.getroot(), "kind:swc.port").attrib["UUID"]
    source.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))

    report = import_component(str(source), str(target), update=True)

    assert report.swc_action == "updated"
    assert _port(_provider(target), "pData").uuid == stated_uuid("kind:swc.port")
    assert report.uuids_not_taken_lines == []
    assert report.uuid_lines == []


def _without_port_uuid(target: Path) -> None:
    (stored,) = (target / "swc").rglob("Provider.yaml")
    document = load_yaml_document(stored.read_text(encoding="utf-8"))
    (port,) = [each for each in document["ports"] if each["name"] == "pData"]
    del port["uuid"]
    stored.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def test_an_updates_preview_shows_the_uuids_it_writes(
    target: Path, exported: Path, tmp_path: Path, fixed_uuids: list[str]
) -> None:
    """A part the target states none for, given a value another element holds, is minted: the preview agrees."""
    _without_port_uuid(target)
    taken = stated_uuid("kind:interfaces.sender_receiver")
    source = _restated(exported, tmp_path / "file.arxml", {"kind:swc.port": taken}, period="0.02")

    report = import_component(str(source), str(target), update=True)

    minted = _port(_provider(target), "pData").uuid
    assert minted in fixed_uuids
    assert "0.02" in report.swc_diff_preview
    assert taken not in report.swc_diff_preview
    assert minted in report.swc_diff_preview
    (line,) = report.uuid_lines
    assert repr(taken) in line and "'pData'" in line and "'IData'" in line
    assert check_duplicate_uuids(str(target)).consistent


def test_an_update_part_the_target_states_none_for_whose_file_uuid_an_earlier_holder_keeps_is_minted(
    target: Path, exported: Path, tmp_path: Path, fixed_uuids: list[str]
) -> None:
    _without_port_uuid(target)
    tree = etree.parse(str(exported))
    data = _node(tree.getroot(), "kind:swc.port")
    new = copy.deepcopy(data)
    new.find(f"{NS}SHORT-NAME").text = "pAlpha"
    new.set("UUID", "twice")
    data.set("UUID", "twice")
    data.getparent().insert(0, new)
    source = tmp_path / "file.arxml"
    source.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))

    report = import_component(str(source), str(target), update=True)

    provider = _provider(target)
    assert _port(provider, "pAlpha").uuid == "twice"
    assert _port(provider, "pData").uuid in fixed_uuids
    (line,) = report.uuid_lines
    assert "'pData'" in line.split(":")[0] and "'pAlpha'" in line and "'twice'" in line
    assert check_duplicate_uuids(str(target)).consistent


def test_a_target_layer_that_does_not_load_reserves_nothing_and_is_one_line(exported: Path, fresh: Path) -> None:
    (fresh / "connectors").mkdir(exist_ok=True)
    (fresh / "connectors" / "Broken.yaml").write_text("name: [\n", encoding="utf-8", newline="\n")

    report = import_component(str(exported), str(fresh))

    assert report.swc_action == "created"
    (line,) = report.uuid_lines
    assert line.startswith("UUIDs of layer `connectors` not read (")
    assert str(fresh) not in line
