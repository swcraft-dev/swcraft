"""``swcraft import model`` keeps each source ``UUID`` and mints the missing ones.

The export is SWCraft's own build of a model stating a UUID on one element or member of every kind the contract
gives the field (``uuid_model_support``); each expected value is read from that file with lxml, never from the
model. What this module does not cover: ``import component``'s held references (``test_component_dependencies.py``)
and the F13 lines of a generated form and a package (``test_uncarried_losses.py``).
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from arxml_import_shapes_support import shape_path
from engine_model import commit, create, layer_of, read
from fixed_uuids import fixed_uuid, unheld_uuid_places
from lxml import etree
from project_support import init_project
from swcraft_tools.arxml_import import run_import
from swcraft_tools.arxml_import.merge import MERGED
from swcraft_tools.arxml_import.merge_verdict import decide_merges
from swcraft_tools.arxml_reader import read_arxml
from swcraft_tools.element_identity import UUID_FIELD
from swcraft_tools.model_view import as_view
from swcraft_tools.validator import check_duplicate_uuids, uuid_holders
from swcraft_tools.writer.arxml_generation import generate_arxml
from uuid_model_support import EMITTED, every_uuid_kind_model, stated_uuid

NS = "{http://autosar.org/schema/r4.0}"


def _named(root: etree._Element, tag: str, short_name: str) -> list[etree._Element]:
    return [node for node in root.iter(f"{NS}{tag}") if node.findtext(f"{NS}SHORT-NAME") == short_name]


def _one(root: etree._Element, tag: str, short_name: str) -> etree._Element:
    (node,) = _named(root, tag, short_name)
    return node


def _import(source: Path, project: Path, *, force: bool = False):
    return run_import(str(source), str(project / "swcraft.yaml"), force=force)


def _held(model_root: Path) -> dict[str, str]:
    """``place -> uuid`` of every stated UUID of the model, read through the validator's own walk."""
    return {place: value for _subject, place, value in uuid_holders(as_view(model_root))}


def _uuid_lines(report) -> list[tuple[str, str]]:
    return [(entry.path, entry.reason) for entry in report.skip_entries if entry.tag == "UUID"]


def _save(tree: etree._ElementTree, path: Path) -> Path:
    path.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))
    return path


@pytest.fixture(scope="module")
def stated_export(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """SWCraft's export of the model stating a UUID on one element or member of every kind."""
    work = tmp_path_factory.mktemp("stated")
    source = work / "source.arxml"
    generate_arxml(str(every_uuid_kind_model(work / "authored" / "model")), str(source))
    return source


@pytest.fixture(scope="module")
def bare_export(stated_export: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The same export with every ``UUID`` attribute removed."""
    tree = etree.parse(str(stated_export))
    for node in tree.iter():
        node.attrib.pop("UUID", None)
    return _save(tree, tmp_path_factory.mktemp("bare") / "source.arxml")


@pytest.fixture(scope="module")
def imported(stated_export: Path, tmp_path_factory: pytest.TempPathFactory):
    """``(report, model root, the import's own ARXML build)`` of *stated_export*."""
    work = tmp_path_factory.mktemp("imported")
    project = init_project(work / "project")
    report = _import(stated_export, project)
    rebuilt = work / "rebuilt.arxml"
    generate_arxml(str(project / "model"), str(rebuilt))
    return report, project / "model", rebuilt


class TestEveryKindKeepsItsSourceUuid:
    @pytest.mark.parametrize("kind_id", sorted(EMITTED))
    def test_the_value_is_imported_unchanged_and_built_back(self, kind_id: str, stated_export: Path, imported) -> None:
        tag, short_name = EMITTED[kind_id]
        expected = _one(etree.parse(str(stated_export)).getroot(), tag, short_name).get("UUID")
        report, model_root, rebuilt = imported

        assert expected
        assert expected in _held(model_root).values()
        assert _one(etree.parse(str(rebuilt)).getroot(), tag, short_name).get("UUID") == expected
        assert report.uuid_lines == []

    def test_no_carried_uuid_is_reported_as_lost(self, imported) -> None:
        assert _uuid_lines(imported[0]) == []

    def test_a_4_3_0_source_keeps_every_value_as_the_4_2_2_one_does(self, tmp_path: Path, imported) -> None:
        source = tmp_path / "source.arxml"
        generate_arxml(str(every_uuid_kind_model(tmp_path / "authored" / "model")), str(source), version="4.3.0")
        project = init_project(tmp_path / "project")

        report = _import(source, project)

        stated = {stated_uuid(kind_id) for kind_id in EMITTED}
        assert stated <= set(_held(project / "model").values())
        assert {place: value for place, value in _held(project / "model").items() if value in stated} == {
            place: value for place, value in _held(imported[1]).items() if value in stated
        }
        assert report.uuid_lines == []
        assert _uuid_lines(report) == []


class TestTheMissingOnesAreMinted:
    def test_an_element_or_member_the_source_states_none_for_gets_a_minted_one(
        self, stated_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        # The engine minted a UUID for every part the model states none for; a source from another tool states
        # none there, so the export keeps the stated values alone.
        stated = {stated_uuid(kind_id) for kind_id in EMITTED}
        tree = etree.parse(str(stated_export))
        for node in tree.iter():
            if node.get("UUID") not in stated:
                node.attrib.pop("UUID", None)
        source = _save(tree, tmp_path / "partly.arxml")
        project = init_project(tmp_path / "project")
        _import(source, project)
        held = _held(project / "model")

        assert fixed_uuids
        assert held["Element 'Consumer' of layer `swc`"] in fixed_uuids
        assert unheld_uuid_places(project / "model") == []
        assert check_duplicate_uuids(str(project / "model")).consistent

    def test_an_empty_uuid_is_one_f13_line_and_the_element_imports_with_a_minted_one(
        self, stated_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        tree = etree.parse(str(stated_export))
        interface = _one(tree.getroot(), "SENDER-RECEIVER-INTERFACE", "IData")
        interface.set("UUID", "")
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        assert [path for path, _reason in _uuid_lines(report)] == ["/PortInterfaces/IData"]
        assert _held(project / "model")["Element 'IData' of layer `interfaces`"] in fixed_uuids


class TestAMintCollidingWithAStatedValue:
    def test_is_minted_again(self, bare_export: Path, tmp_path: Path, fixed_uuids: list[str]) -> None:
        tree = etree.parse(str(bare_export))
        _one(tree.getroot(), "SENDER-RECEIVER-INTERFACE", "IData").set("UUID", fixed_uuid(1))
        project = init_project(tmp_path / "project")

        _import(_save(tree, tmp_path / "source.arxml"), project)

        held = list(_held(project / "model").values())
        assert held.count(fixed_uuid(1)) == 1
        assert _held(project / "model")["Element 'IData' of layer `interfaces`"] == fixed_uuid(1)
        assert fixed_uuid(2) in held
        # Every part but IData was minted for, and the first mint, which collided, was drawn once more.
        assert len(fixed_uuids) == len(held)


class TestARepeatedSourceUuid:
    def test_the_first_holder_keeps_it_and_the_second_gets_a_minted_one_with_one_line(
        self, stated_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        tree = etree.parse(str(stated_export))
        root = tree.getroot()
        first, second = (
            node
            for node in root.iter(f"{NS}SENDER-RECEIVER-INTERFACE", f"{NS}CLIENT-SERVER-INTERFACE")
            if node.findtext(f"{NS}SHORT-NAME") in ("IData", "IServer")
        )
        second.set("UUID", first.get("UUID"))
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        held = _held(project / "model")
        first_place = f"Element '{first.findtext(f'{NS}SHORT-NAME')}' of layer `interfaces`"
        second_place = f"Element '{second.findtext(f'{NS}SHORT-NAME')}' of layer `interfaces`"
        assert held[first_place] == first.get("UUID")
        assert held[second_place] in fixed_uuids
        assert report.uuid_lines == [
            f"{second_place}: the source's UUID {first.get('UUID')!r} is held by {first_place} -- not kept"
        ]
        assert check_duplicate_uuids(str(project / "model")).consistent

    def test_another_spelling_of_the_first_holders_uuid_is_the_same_uuid(
        self, stated_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        tree = etree.parse(str(stated_export))
        root = tree.getroot()
        first = _one(root, "SENDER-RECEIVER-INTERFACE", "IData")
        second = _one(root, "CLIENT-SERVER-INTERFACE", "IServer")
        first.set("UUID", "1b4e28ba-2fa1-11d2-883f-0016d3cca427")
        second.set("UUID", "DCE:1B4E28BA-2FA1-11D2-883F-0016D3CCA427")
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        held = _held(project / "model")
        first_place, second_place = (f"Element '{name}' of layer `interfaces`" for name in ("IData", "IServer"))
        assert held[first_place] == first.get("UUID")
        assert held[second_place] in fixed_uuids
        assert report.uuid_lines == [
            f"{second_place}: the source's UUID {second.get('UUID')!r} is held by {first_place} -- not kept"
        ]
        assert check_duplicate_uuids(str(project / "model")).consistent

    @pytest.mark.parametrize(
        ("earlier", "later"),
        [
            (("TIMING-EVENT", "Tick"), ("RUNNABLE-ENTITY", "RunCyclic")),
            (("EXCLUSIVE-AREA", "Guard"), ("RUNNABLE-ENTITY", "RunCyclic")),
            (("VARIABLE-DATA-PROTOTYPE", "Shared"), ("RUNNABLE-ENTITY", "RunCyclic")),
            (("ASSEMBLY-SW-CONNECTOR", "DataLink"), ("DELEGATION-SW-CONNECTOR", "Out")),
        ],
    )
    def test_the_first_holder_is_the_first_in_document_order_whatever_the_model_nests_it_under(
        self,
        stated_export: Path,
        tmp_path: Path,
        fixed_uuids: list[str],
        earlier: tuple[str, str],
        later: tuple[str, str],
    ) -> None:
        tree = etree.parse(str(stated_export))
        root = tree.getroot()
        first, second = _one(root, *earlier), _one(root, *later)
        order = list(root.iter())
        assert order.index(first) < order.index(second)
        value = first.get("UUID")
        second.set("UUID", value)
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        held = _held(project / "model")
        (first_place,) = (place for place, uuid in held.items() if uuid == value)
        (line,) = report.uuid_lines
        assert earlier[1] in first_place
        assert line.endswith(f": the source's UUID {value!r} is held by {first_place} -- not kept")
        assert later[1] in line.split(":")[0]
        assert check_duplicate_uuids(str(project / "model")).consistent

    def test_a_holder_is_found_at_its_own_path_not_at_another_of_its_written_name(
        self, stated_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        # The access is walked before the event (RunCyclic before RunServe); the event comes first in the file.
        tree = etree.parse(str(stated_export))
        root = tree.getroot()
        event, access = _one(root, "OPERATION-INVOKED-EVENT", "Serve"), _one(root, "VARIABLE-ACCESS", "WriteValue")
        order = list(root.iter())
        assert order.index(event) < order.index(access)
        for node in (event, access):
            node.find(f"{NS}SHORT-NAME").text = "Same"
        value = event.get("UUID")
        access.set("UUID", value)
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        provider = read(project, "swc", "Provider")
        (serve,) = [each for each in provider["runnables"] if each["name"] == "RunServe"]
        (cyclic,) = [each for each in provider["runnables"] if each["name"] == "RunCyclic"]
        assert serve["events"][0]["uuid"] == value
        assert cyclic["writes"][0]["uuid"] in fixed_uuids
        (line,) = report.uuid_lines
        assert "RunCyclic" in line.split(":")[0]
        assert check_duplicate_uuids(str(project / "model")).consistent


class TestALossIsJudgedPerSourcePath:
    def test_a_generated_elements_uuid_another_imported_element_keeps_is_still_reported(
        self, stated_export: Path, tmp_path: Path
    ) -> None:
        tree = etree.parse(str(stated_export))
        root = tree.getroot()
        array = _one(root, "IMPLEMENTATION-DATA-TYPE", "Arr")
        (generated,) = array.iter(f"{NS}IMPLEMENTATION-DATA-TYPE-ELEMENT")
        generated.set("UUID", _one(root, "IMPLEMENTATION-DATA-TYPE", "u8").get("UUID"))
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        (path,) = [path for path, _reason in _uuid_lines(report)]
        assert path.startswith("/DataTypes/Implementation/Arr/")
        assert report.uuid_lines == []

    def test_a_generated_elements_uuid_alone_is_reported(self, stated_export: Path, tmp_path: Path) -> None:
        tree = etree.parse(str(stated_export))
        (generated,) = _one(tree.getroot(), "IMPLEMENTATION-DATA-TYPE", "Arr").iter(
            f"{NS}IMPLEMENTATION-DATA-TYPE-ELEMENT"
        )
        generated.set("UUID", fixed_uuid(931))
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        assert [path.startswith("/DataTypes/Implementation/Arr/") for path, _reason in _uuid_lines(report)] == [True]


class TestTheCollapseSites:
    def test_a_merged_group_keeps_its_first_members_uuid_and_reports_the_other(self, tmp_path: Path) -> None:
        tree = etree.parse(str(shape_path("identical_duplicates.arxml")))
        left, right = _named(tree.getroot(), "SW-BASE-TYPE", "Flag")
        left.set("UUID", fixed_uuid(901))
        right.set("UUID", fixed_uuid(902))
        source = _save(tree, tmp_path / "source.arxml")
        project = init_project(tmp_path / "project")

        report = _import(source, project)

        flag = decide_merges(read_arxml(str(source))).group_by_path["/Acme/Right/Types/Flag"]
        assert flag.verdict == MERGED
        assert _held(project / "model")["Element 'Flag' of layer `base_types`"] == fixed_uuid(901)
        assert [path for path, _reason in _uuid_lines(report)] == ["/Acme/Right/Types/Flag"]

    def test_a_twin_collapse_keeps_the_survivors_uuid_and_reports_the_dropped_one(self, tmp_path: Path) -> None:
        tree = etree.parse(str(shape_path("bare_application_twin.arxml")))
        _one(tree.getroot(), "IMPLEMENTATION-DATA-TYPE", "Level").set("UUID", fixed_uuid(911))
        _one(tree.getroot(), "APPLICATION-PRIMITIVE-DATA-TYPE", "Level").set("UUID", fixed_uuid(912))
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        assert _held(project / "model")["Element 'Level' of layer `implementation_types`"] == fixed_uuid(911)
        assert fixed_uuid(912) not in _held(project / "model").values()
        assert [path for path, _reason in _uuid_lines(report)] == ["/Acme/AppTypes/Level"]

    def test_an_access_collapse_keeps_the_survivors_uuid_and_reports_the_dropped_one(
        self, stated_export: Path, tmp_path: Path
    ) -> None:
        tree = etree.parse(str(stated_export))
        survivor = _one(tree.getroot(), "VARIABLE-ACCESS", "ReadValue")
        dropped = copy.deepcopy(survivor)
        dropped.find(f"{NS}SHORT-NAME").text = "ReadValueAgain"
        dropped.set("UUID", fixed_uuid(921))
        survivor.addnext(dropped)
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        assert report.access_collapse_lines
        held = _held(project / "model")
        assert survivor.get("UUID") in held.values()
        assert fixed_uuid(921) not in held.values()
        assert [path.rsplit("/", 1)[1] for path, _reason in _uuid_lines(report)] == ["ReadValueAgain"]


class TestACollapsedDuplicateStatingItsSurvivorsUuidIsNoLoss:
    def test_a_merged_groups_other_member(self, tmp_path: Path) -> None:
        tree = etree.parse(str(shape_path("identical_duplicates.arxml")))
        for node in _named(tree.getroot(), "SW-BASE-TYPE", "Flag"):
            node.set("UUID", fixed_uuid(901))
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        assert _held(project / "model")["Element 'Flag' of layer `base_types`"] == fixed_uuid(901)
        assert _uuid_lines(report) == []

    def test_a_collapsed_twin(self, tmp_path: Path) -> None:
        tree = etree.parse(str(shape_path("bare_application_twin.arxml")))
        _one(tree.getroot(), "IMPLEMENTATION-DATA-TYPE", "Level").set("UUID", fixed_uuid(911))
        _one(tree.getroot(), "APPLICATION-PRIMITIVE-DATA-TYPE", "Level").set("UUID", fixed_uuid(911))
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        assert _held(project / "model")["Element 'Level' of layer `implementation_types`"] == fixed_uuid(911)
        assert _uuid_lines(report) == []

    def test_a_collapsed_access(self, stated_export: Path, tmp_path: Path) -> None:
        tree = etree.parse(str(stated_export))
        survivor = _one(tree.getroot(), "VARIABLE-ACCESS", "ReadValue")
        dropped = copy.deepcopy(survivor)
        dropped.find(f"{NS}SHORT-NAME").text = "ReadValueAgain"
        survivor.addnext(dropped)
        project = init_project(tmp_path / "project")

        report = _import(_save(tree, tmp_path / "source.arxml"), project)

        assert report.access_collapse_lines
        assert survivor.get("UUID") in _held(project / "model").values()
        assert _uuid_lines(report) == []
        assert report.uuid_lines == []


class TestForceCarriesTheReplacedModelsUuids:
    @pytest.fixture
    def first(self, bare_export: Path, tmp_path: Path, fixed_uuids: list[str]) -> tuple[Path, dict[str, str]]:
        """A project the bare export was imported into, every UUID minted, and what it holds."""
        project = init_project(tmp_path / "project")
        _import(bare_export, project)
        return project, _held(project / "model")

    def test_a_replaced_element_and_its_members_keep_their_uuids(
        self, first, bare_export: Path, fixed_uuids: list[str]
    ) -> None:
        project, before = first
        minted = len(fixed_uuids)

        report = _import(bare_export, project, force=True)

        assert _held(project / "model") == before
        assert len(fixed_uuids) == minted
        assert report.uuid_lines == []

    def test_a_new_member_gets_a_minted_one(
        self, first, bare_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        project, before = first
        tree = etree.parse(str(bare_export))
        element = _one(tree.getroot(), "VARIABLE-DATA-PROTOTYPE", "value")
        added = copy.deepcopy(element)
        added.find(f"{NS}SHORT-NAME").text = "more"
        element.addnext(added)
        minted = len(fixed_uuids)

        _import(_save(tree, tmp_path / "more.arxml"), project, force=True)

        after = _held(project / "model")
        new_places = set(after) - set(before)
        assert len(new_places) == 1
        assert after[new_places.pop()] == fixed_uuids[-1]
        assert len(fixed_uuids) == minted + 1
        assert {place: after[place] for place in before} == before

    def test_a_source_uuid_wins_over_the_carried_one(self, first, bare_export: Path, tmp_path: Path) -> None:
        project, _before = first
        tree = etree.parse(str(bare_export))
        _one(tree.getroot(), "SENDER-RECEIVER-INTERFACE", "IData").set("UUID", fixed_uuid(931))

        _import(_save(tree, tmp_path / "stated.arxml"), project, force=True)

        assert _held(project / "model")["Element 'IData' of layer `interfaces`"] == fixed_uuid(931)

    def test_a_carried_uuid_another_element_of_the_import_holds_is_minted_afresh_with_one_line(
        self, first, bare_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        project, before = first
        data_place = "Element 'IData' of layer `interfaces`"
        server_place = "Element 'IServer' of layer `interfaces`"
        tree = etree.parse(str(bare_export))
        _one(tree.getroot(), "CLIENT-SERVER-INTERFACE", "IServer").set("UUID", before[data_place])

        report = _import(_save(tree, tmp_path / "taken.arxml"), project, force=True)

        after = _held(project / "model")
        assert after[server_place] == before[data_place]
        assert after[data_place] == fixed_uuids[-1]
        assert report.uuid_lines == [
            f"{data_place}: the replaced model's UUID {before[data_place]!r} is held by {server_place} -- given a "
            "fresh one"
        ]
        assert check_duplicate_uuids(str(project / "model")).consistent

    def test_a_repeated_source_uuid_that_is_the_later_holders_carried_one_is_one_line(
        self, first, bare_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        project, before = first
        tree = etree.parse(str(bare_export))
        root = tree.getroot()
        earlier, later = (
            node
            for node in root.iter(f"{NS}SENDER-RECEIVER-INTERFACE", f"{NS}CLIENT-SERVER-INTERFACE")
            if node.findtext(f"{NS}SHORT-NAME") in ("IData", "IServer")
        )
        earlier_place = f"Element '{earlier.findtext(f'{NS}SHORT-NAME')}' of layer `interfaces`"
        later_place = f"Element '{later.findtext(f'{NS}SHORT-NAME')}' of layer `interfaces`"
        value = before[later_place]
        earlier.set("UUID", value)
        later.set("UUID", value)

        report = _import(_save(tree, tmp_path / "repeated.arxml"), project, force=True)

        after = _held(project / "model")
        assert after[earlier_place] == value
        assert after[later_place] == fixed_uuids[-1]
        assert report.uuid_lines == [
            f"{later_place}: the source's UUID {value!r} is held by {earlier_place} -- not kept"
        ]
        assert check_duplicate_uuids(str(project / "model")).consistent

    def test_an_element_left_in_place_keeps_its_uuid_and_the_imported_holder_takes_another(
        self, first, bare_export: Path, tmp_path: Path
    ) -> None:
        """The imported element does not keep the source value; it takes its replaced counterpart's, as it would."""
        project, before = first
        data_place = "Element 'IData' of layer `interfaces`"
        extra = {
            "name": "Extra",
            "kind": "base_type",
            "size": 8,
            "encoding": "NONE",
            "native_declaration": "uint8",
            UUID_FIELD: fixed_uuid(941),
        }
        commit(project, create(layer_of("base_type"), "Extra", extra))
        extra_file = next((project / "model").rglob("Extra.yaml"))
        extra_bytes = extra_file.read_bytes()
        tree = etree.parse(str(bare_export))
        _one(tree.getroot(), "SENDER-RECEIVER-INTERFACE", "IData").set("UUID", fixed_uuid(941))

        report = _import(_save(tree, tmp_path / "retained.arxml"), project, force=True)

        held = _held(project / "model")
        assert extra_file.read_bytes() == extra_bytes
        assert held["Element 'Extra' of layer `base_types`"] == fixed_uuid(941)
        assert held[data_place] == before[data_place]
        assert report.uuid_lines == [
            f"{data_place}: the source's UUID {fixed_uuid(941)!r} is held by "
            "Element 'Extra' of layer `base_types` -- not kept"
        ]
        # The one loss is that line, and no second, F13, entry.
        assert _uuid_lines(report) == []
        assert check_duplicate_uuids(str(project / "model")).consistent

    def test_a_new_element_stating_a_retained_uuid_is_minted_afresh(
        self, first, bare_export: Path, tmp_path: Path, fixed_uuids: list[str]
    ) -> None:
        project, _before = first
        extra = {
            "name": "Extra",
            "kind": "base_type",
            "size": 8,
            "encoding": "NONE",
            "native_declaration": "uint8",
            UUID_FIELD: fixed_uuid(941),
        }
        commit(project, create(layer_of("base_type"), "Extra", extra))
        tree = etree.parse(str(bare_export))
        interface = _one(tree.getroot(), "SENDER-RECEIVER-INTERFACE", "IData")
        added = copy.deepcopy(interface)
        added.find(f"{NS}SHORT-NAME").text = "IMore"
        for node in added.iter():
            node.attrib.pop("UUID", None)
        added.set("UUID", fixed_uuid(941))
        interface.addnext(added)

        report = _import(_save(tree, tmp_path / "new.arxml"), project, force=True)

        held = _held(project / "model")
        assert held["Element 'Extra' of layer `base_types`"] == fixed_uuid(941)
        assert held["Element 'IMore' of layer `interfaces`"] in fixed_uuids
        assert report.uuid_lines == [
            f"Element 'IMore' of layer `interfaces`: the source's UUID {fixed_uuid(941)!r} is held by "
            "Element 'Extra' of layer `base_types` -- not kept"
        ]
        assert _uuid_lines(report) == []
        assert check_duplicate_uuids(str(project / "model")).consistent

    def test_a_layer_that_does_not_load_is_one_line_and_reserves_nothing(
        self, first, bare_export: Path, fixed_uuids: list[str]
    ) -> None:
        project, before = first
        broken = project / "model" / "connectors" / "Broken.yaml"
        broken.write_text("name: [\n", encoding="utf-8", newline="\n")

        report = _import(bare_export, project, force=True)
        broken.unlink()

        (line,) = report.uuid_lines
        assert line.startswith("UUIDs of layer `connectors` not read (")
        assert str(project) not in line
        assert {place: value for place, value in _held(project / "model").items() if "`connectors`" not in place} == {
            place: value for place, value in before.items() if "`connectors`" not in place
        }
