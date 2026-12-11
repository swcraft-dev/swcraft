"""Tests for ``arxml_import`` and ``swcraft import model``: YAML emission, ImportReport, the CLI.

Fixture-driven tests run the whole pipeline against `composition_nested.arxml`
(`SensorSwc` instantiated twice inside `InnerComposition`, `ActuatorSwc` once): a
prototype is a composition **member**, and no file is named after one.
`unsupported_content.arxml` is the "skips alone" fixture: real content plus several
skip-worthy elements. Exports the shared fixtures cannot carry without perturbing
other tests are built inline in `tmp_path`.

The import writes no requirement and no ``satisfies``, and an imported component
without a link is no finding.

Names, init values, the report and ``--packages`` after the verdict are tested in
``test_arxml_import_names.py``, ``test_arxml_import_init_values.py``, ``test_arxml_import_report.py`` and
``test_arxml_import_selection.py``.
"""

from __future__ import annotations

from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

import pytest
import yaml
from engine_model import engine_twin
from fixed_uuids import without_uuids
from golden_models import relabel_arxml_version
from model_files import layer_directories, model_element_path
from model_import_support import (
    COMPOSITION_NESTED,
    TWO_GROUPS_ARXML,
    UNSUPPORTED_CONTENT,
    model_root_of,
    scaffold_import_project,
    yaml_tree_of,
)
from swcraft_tools.arxml_import import run_import
from swcraft_tools.arxml_import.pipeline import _refuse_existing_project
from swcraft_tools.arxml_import.report import (
    NO_REQUIREMENT_SENTENCE,
    ImportReport,
)
from swcraft_tools.arxml_version import ArxmlVersion
from swcraft_tools.cli import main
from swcraft_tools.cli.init_command import _default_file_plan
from swcraft_tools.model_view import ModelView
from swcraft_tools.reader import read_requirements
from swcraft_tools.validator import check_cross_layer_consistency, check_unknown_keys
from view_reads import count_view_reads_by_root

TRAVERSAL_GROUP_ARXML = """\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>..</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>EvilSwc</SHORT-NAME>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>EvilSwc_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>Components</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>GoodSwc</SHORT-NAME>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>GoodSwc_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""


PROTOTYPE_NAME_TRAVERSAL_ARXML = """\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Components</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>SensorSwc</SHORT-NAME>
              <INTERNAL-BEHAVIORS>
                <SWC-INTERNAL-BEHAVIOR>
                  <SHORT-NAME>SensorSwc_InternalBehavior</SHORT-NAME>
                  <HANDLE-TERMINATION-AND-RESTART>NO-SUPPORT</HANDLE-TERMINATION-AND-RESTART>
                  <SUPPORTS-MULTIPLE-INSTANTIATION>false</SUPPORTS-MULTIPLE-INSTANTIATION>
                </SWC-INTERNAL-BEHAVIOR>
              </INTERNAL-BEHAVIORS>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>Compositions</SHORT-NAME>
          <ELEMENTS>
            <COMPOSITION-SW-COMPONENT-TYPE>
              <SHORT-NAME>OuterComposition</SHORT-NAME>
              <COMPONENTS>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>SensorGood</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/Components/SensorSwc</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
                <SW-COMPONENT-PROTOTYPE>
                  <SHORT-NAME>../Evil</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Acme/Components/SensorSwc</TYPE-TREF>
                </SW-COMPONENT-PROTOTYPE>
              </COMPONENTS>
            </COMPOSITION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""


NOTHING_IMPORTABLE_ARXML = """\
<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <ELEMENTS>
        <CONSTANT-SPECIFICATION>
          <SHORT-NAME>UnusedConstant</SHORT-NAME>
        </CONSTANT-SPECIFICATION>
        <ACME-EXPORT-METADATA>
          <SHORT-NAME>Meta</SHORT-NAME>
        </ACME-EXPORT-METADATA>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""


# End-to-end: composition_nested.arxml


class TestRunImportEndToEnd:
    def test_full_import_totals_match_fixture_content(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert report.imported_data_types == 2  # uint16, SensorValue_impl
        assert report.imported_interfaces == 1  # ISensorValue
        # ONE file per TYPE: `SensorSwc_Rear` is the fixture's second member of
        # the same type, which the importer skip+reports.
        assert report.imported_swcs == 2
        assert report.imported_connectors == 1
        assert report.imported_compositions == 2
        assert report.total_imported == 8

        # 2 data types + 1 interface + 2 SWCs + 1 connector + 2 compositions = 8.
        assert len(report.written_paths) == 8
        assert all(Path(p).is_file() for p in report.written_paths)

    def test_one_swc_yaml_per_type_and_the_prototypes_are_the_compositions_members(self, tmp_path: Path) -> None:
        """One file per type, and the prototype's ``SHORT-NAME`` is a member's ``name``.

        A type placed twice in one composition is refused by
        ``rule:composition.member-type-repeated``, so one member survives.
        """
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        components = sorted(p.name for p in (model_root / "swc" / "Components").glob("*.yaml"))
        assert components == ["ActuatorSwc.yaml", "SensorSwc.yaml"]

        inner = yaml.safe_load((model_root / "compositions" / "InnerComposition.yaml").read_text(encoding="utf-8"))
        assert without_uuids(inner["members"]) == [{"name": "SensorSwc_Front", "type": "SensorSwc"}]
        assert without_uuids(inner["delegations"]) == [
            {"name": "DEL_Front", "port": "pFrontValue", "member": "SensorSwc_Front", "member_port": "pValue"}
        ]

        connector_files = list((model_root / "connectors").glob("*.yaml"))
        assert len(connector_files) == 1
        connector_data = yaml.safe_load(connector_files[0].read_text(encoding="utf-8"))
        assert connector_data["from"] == {"composition": "InnerComposition", "port": "pFrontValue"}
        assert connector_data["to"] == {"swc": "ActuatorSwc", "port": "rValue"}
        assert connector_data["composition"] == "OuterComposition"

        # A green import must also be a green model: the importer writes the
        # hierarchy itself, so the connector's endpoints are members unaided.
        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    def test_the_scaffolded_root_is_replaced_by_the_imported_one(self, tmp_path: Path) -> None:
        """The scaffolded empty root is removed and reported, or the project would hold two roots."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        assert (model_root / "compositions" / "Root.yaml").is_file()

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert not (model_root / "compositions" / "Root.yaml").exists()
        assert [p.name for p in sorted((model_root / "compositions").glob("*.yaml"), key=lambda p: p.as_posix())] == [
            "InnerComposition.yaml",
            "OuterComposition.yaml",
        ]
        assert report.replaced_scaffold_lines == [
            "compositions/Root.yaml: the empty root composition 'Root' was removed and replaced by the root "
            "this import mapped"
        ]
        assert "Replaced scaffolded compositions:" in report.render()

    def test_the_removal_line_names_a_storage_name_and_no_absolute_path(self, tmp_path: Path) -> None:
        """The removal line names the file relative to the model root, never where the project is stored."""
        project = scaffold_import_project(tmp_path)

        rendered = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml")).render()

        assert "  - compositions/Root.yaml: the empty root composition 'Root' was removed" in rendered
        for spelling in {str(tmp_path), tmp_path.as_posix(), str(project), project.as_posix()}:
            assert spelling not in rendered

    def test_the_import_writes_no_requirement_and_no_link(self, tmp_path: Path) -> None:
        """No requirement file, no ``satisfies``, and one sentence saying so, never a warning."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert list((model_root / "requirements").glob("*.yaml")) == []
        for path in (model_root / "swc").rglob("*.yaml"):
            assert "satisfies" not in yaml.safe_load(path.read_text(encoding="utf-8")), path.name
        for path in (model_root / "compositions").glob("*.yaml"):
            assert "satisfies" not in yaml.safe_load(path.read_text(encoding="utf-8")), path.name

        rendered = report.render()
        assert NO_REQUIREMENT_SENTENCE in rendered
        assert "warning" not in NO_REQUIREMENT_SENTENCE.casefold()
        assert "baseline requirement" not in rendered.casefold()

        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues
        assert result.warnings == ()

    def test_a_root_composition_the_architect_linked_survives_the_import(self, tmp_path: Path) -> None:
        """``satisfies`` is content, so a linked scaffold root is kept rather than deleted with its links.

        The project then holds two roots and ``rule:composition.multiple-roots`` reports them.
        """
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        root_file = model_root / "compositions" / "Root.yaml"
        document = yaml.safe_load(root_file.read_text(encoding="utf-8"))
        document["satisfies"] = ["REQ_ROOT@1"]
        root_file.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")

        # The emptiness guard counts the links as content too, so the import needs `force`.
        with pytest.raises(ValueError, match="is not empty"):
            run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), force=True)

        assert root_file.is_file()
        assert yaml.safe_load(root_file.read_text(encoding="utf-8"))["satisfies"] == ["REQ_ROOT@1"]
        assert report.replaced_scaffold_lines == []
        roots = [
            path.name
            for path in sorted((model_root / "compositions").glob("*.yaml"), key=lambda candidate: candidate.as_posix())
            if yaml.safe_load(path.read_text(encoding="utf-8")).get("root")
        ]
        assert roots == ["OuterComposition.yaml", "Root.yaml"]

    def test_check_cross_layer_consistency_passes_after_import(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues


# The import writes no key `rule:model.unknown-key` refuses

_FIXTURE_ROOT = Path(__file__).parent / "fixtures"

#: The readers the refusal of an existing project calls on an empty model: every layer but `hardware`.
_GUARD_READERS = (
    "read_swc_model",
    "read_interfaces",
    "read_data_description",
    "read_connectors",
    "read_requirements",
    "read_tasks",
    "read_sequences",
    "read_mapping_sets",
    "read_compositions",
)

#: Every synthetic export `import model` takes whole; the one left out is refused
#: by the import itself and writes nothing to look at.
_REFUSED_BY_THE_IMPORT = {"cyclic_composition_graph.arxml"}
_SYNTHETIC_EXPORTS = sorted(
    (
        path
        for directory in (
            "arxml",
            "arxml_import_shapes",
            "arxml_external_stubs",
            "operation_events",
            "component_exchange/earlier_release",
        )
        for path in (_FIXTURE_ROOT / directory).glob("*.arxml")
        if path.name not in _REFUSED_BY_THE_IMPORT
    ),
    key=lambda path: path.as_posix(),
)


class TestTheImportWritesNoUndeclaredKey:
    """`check_unknown_keys` is empty after `import model` of every synthetic export.

    Does not reach: an export shape no fixture holds, and the real tool exports
    (their closed suites carry the same assertion).
    """

    def test_the_corpus_is_the_fixture_directories(self) -> None:
        # The count holds the corpus to the directories.
        assert len(_SYNTHETIC_EXPORTS) > 40

    @pytest.mark.parametrize("export", _SYNTHETIC_EXPORTS, ids=lambda path: path.name)
    def test_no_written_file_holds_an_undeclared_key(self, tmp_path: Path, export: Path) -> None:
        project = scaffold_import_project(tmp_path)
        run_import(str(export), str(project / "swcraft.yaml"))

        assert check_unknown_keys(str(model_root_of(project))).issues == []


# Writer-identical dump style


class TestTheImportWritesWhatTheEngineWrites:
    """A file the import writes is byte for byte the file the editing engine writes for the same element."""

    @pytest.mark.parametrize(
        "storage_name",
        ["swc/Components/ActuatorSwc.yaml", "interfaces/ISensorValue.yaml", "data_types/base/uint16.yaml"],
    )
    def test_the_imported_file_is_the_engine_s_file(self, tmp_path: Path, storage_name: str) -> None:
        project = scaffold_import_project(tmp_path, name="imported")
        run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))
        imported_root = model_root_of(project)

        engine_root = engine_twin(imported_root, tmp_path / "engine" / "model")

        assert (imported_root / storage_name).read_bytes() == (engine_root / storage_name).read_bytes()


def written_by_the_scaffold() -> dict[str, list[str]]:
    """The scaffolded element filenames, per layer directory, read off `swcraft init`'s file plan.

    Derived, not declared: a hand-written table is a two-layer enumeration
    `test_layer_vocabulary_gate.py` refuses in a fixture module.
    """
    per_layer: dict[str, list[str]] = {}
    for relative in _default_file_plan("proj"):
        head, _, rest = relative.partition("/")
        if head != "model" or "/" not in rest:
            continue
        layer, _, filename = rest.partition("/")
        per_layer.setdefault(layer, []).append(filename)
    return {layer: sorted(names) for layer, names in per_layer.items()}


# --dry-run writes nothing


class TestRunImportDryRun:
    def test_dry_run_writes_nothing(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), dry_run=True)

        assert report.total_imported == 8
        assert report.dry_run is True
        # Every declared layer: "writes nothing" is a claim about the whole tree, and
        # the seeded layers must hold the scaffold's files and no others.
        assert written_by_the_scaffold(), "the scaffold seeds no layer; this comparison has no subject"
        for sub in layer_directories():
            written = sorted(path.name for path in (model_root / sub).rglob("*.yaml"))
            assert written == written_by_the_scaffold().get(sub, []), sub


# Non-empty project refusal / --force


class TestRunImportForceRefusal:
    def _seed_one_swc(self, model_root: Path) -> None:
        (model_root / "swc").mkdir(parents=True, exist_ok=True)
        (model_root / "swc" / "PreExisting.yaml").write_text(
            yaml.safe_dump(
                {"name": "PreExisting", "type": "application", "ports": [], "runnables": []},
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )

    def test_non_empty_without_force_refuses(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        self._seed_one_swc(model_root)

        with pytest.raises(ValueError, match="not empty"):
            run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert list((model_root / "interfaces").glob("*.yaml")) == []
        assert list((model_root / "data_types").rglob("*.yaml")) == []
        assert list((model_root / "connectors").glob("*.yaml")) == []
        assert list((model_root / "requirements").glob("*.yaml")) == []

    def test_a_tasks_only_project_is_not_empty(self, tmp_path: Path) -> None:
        """The guard covers every layer the reader reads but `hardware`, not just the ones this importer writes into."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        (model_root / "tasks").mkdir(parents=True, exist_ok=True)
        (model_root / "tasks" / "Task_10ms.yaml").write_text(
            yaml.safe_dump(
                {"name": "Task_10ms", "period": 0.01, "priority": 10, "partition": "PARTITION0"},
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="not empty"):
            run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert list((model_root / "swc").rglob("*.yaml")) == []

    @pytest.mark.parametrize(
        ("layer", "document"),
        [
            ("units", {"name": "ProbeKmh", "display_name": "km/h"}),
            ("compu_methods", {"name": "ProbeTable", "kind": "texttable", "entries": [{"name": "P", "value": 0}]}),
            ("data_constraints", {"name": "ProbeLimits", "max": 1}),
        ],
    )
    def test_a_project_holding_one_element_alone_is_not_empty(
        self, tmp_path: Path, layer: str, document: dict[str, object]
    ) -> None:
        """The three data description element layers are counted by the guard."""
        from swcraft_tools.model_registry import current_registry

        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        directory = current_registry().storage(layer).directory
        (model_root / directory).mkdir(parents=True, exist_ok=True)
        (model_root / directory / f"{document['name']}.yaml").write_text(
            yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n"
        )

        with pytest.raises(ValueError, match="not empty"):
            run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert list((model_root / "swc").rglob("*.yaml")) == []

    def test_a_freshly_scaffolded_project_is_still_empty_enough_to_import_into(self, tmp_path: Path) -> None:
        """Neither layer `swcraft init` seeds refuses an import.

        `hardware/` is excluded whole (the importer never writes there);
        `compositions/` is read for content: a composition declaring a port, a member
        or a delegation refuses, an empty one does not.
        """
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        assert sorted(path.name for path in (model_root / "hardware").glob("*.yaml")) == [
            "CORE0.yaml",
            "CPU.yaml",
            "PARTITION0.yaml",
        ]
        assert sorted(path.name for path in (model_root / "compositions").glob("*.yaml")) == ["Root.yaml"]

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert report.total_imported == 8

    def test_a_hand_authored_hierarchy_refuses_the_import_without_force(self, tmp_path: Path) -> None:
        """A composition that declares anything is content the guard protects; only the empty scaffold passes."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        (model_root / "compositions" / "Root.yaml").write_text(
            yaml.safe_dump(
                {
                    "name": "Root",
                    "title": "Root composition",
                    "root": True,
                    "members": [{"name": "Existing", "type": "PreExisting"}],
                },
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="not empty"):
            run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert list((model_root / "swc").rglob("*.yaml")) == []
        assert yaml.safe_load((model_root / "compositions" / "Root.yaml").read_text(encoding="utf-8"))["members"] == [
            {"name": "Existing", "type": "PreExisting"}
        ]

    def test_a_hand_authored_hardware_layer_is_imported_into_without_force(self, tmp_path: Path) -> None:
        """A hand-authored `hardware/` tree alone is imported into without `--force`, and survives byte for byte.

        Exact bytes, because a rewritten file of the same name is the failure.
        """
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        hardware = model_root / "hardware"
        for name, document in (
            ("CORE1", {"name": "CORE1", "kind": "core", "threshold": 0.6}),
            ("CORE2", {"name": "CORE2", "kind": "core", "threshold": 0.6}),
            (
                "RAM0",
                {
                    "name": "RAM0",
                    "kind": "memory",
                    "type": "RAM",
                    "size": 65536,
                    "accessible": ["CORE0", "CORE1", "CORE2"],
                    "threshold": 0.8,
                },
            ),
        ):
            (hardware / f"{name}.yaml").write_text(
                yaml.safe_dump(document, default_flow_style=False, sort_keys=False), encoding="utf-8"
            )
        before = {
            path.name: path.read_bytes() for path in sorted(hardware.glob("*.yaml"), key=lambda path: path.as_posix())
        }
        # The three scaffolded elements (processor, core, partition) and the three written here.
        assert len(before) == 6, sorted(before)

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert report.total_imported == 8
        after = {
            path.name: path.read_bytes() for path in sorted(hardware.glob("*.yaml"), key=lambda path: path.as_posix())
        }
        assert after == before, "the importer wrote into `hardware/`, the layer the guard excludes"

    def test_non_empty_with_force_proceeds(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        self._seed_one_swc(model_root)

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), force=True)

        assert report.total_imported == 8
        assert (model_root / "interfaces" / "ISensorValue.yaml").is_file()

    def test_on_a_view_the_guard_answers_as_for_the_root_and_a_second_check_reads_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The guard takes a view of the target and passes or refuses as it does for the root."""
        empty = str(model_root_of(scaffold_import_project(tmp_path, "empty")))
        seeded = model_root_of(scaffold_import_project(tmp_path, "seeded"))
        self._seed_one_swc(seeded)
        view = ModelView(empty)

        _refuse_existing_project(view)
        reads = count_view_reads_by_root(monkeypatch)
        _refuse_existing_project(view)
        _refuse_existing_project(empty)

        assert reads == {empty: dict.fromkeys(_GUARD_READERS, 1)}, (
            "the check on the warm view read again, or the check on the root did not read each layer once"
        )
        with pytest.raises(ValueError, match="not empty") as by_root:
            _refuse_existing_project(str(seeded))
        with pytest.raises(ValueError, match="not empty") as by_view:
            _refuse_existing_project(ModelView(str(seeded)))
        assert str(by_view.value) == str(by_root.value)


# --packages dependency closure


class TestRunImportPackagesClosure:
    def test_the_closure_follows_a_reference_types_base_down_its_chain(self) -> None:
        """The `--packages` closure walks a reference type's `base` as it walks a value type's."""
        from swcraft_tools.arxml_import.report import closure_data_type_names
        from swcraft_tools.schema import BaseDataType, DataElement, ReferenceDataType, SRInterface, ValueDataType

        data_types = [
            BaseDataType(name="u8", kind="base_type", size=8, encoding="NONE"),
            ValueDataType(name="Raw", kind="value_type", base="u8"),
            ReferenceDataType(name="Level", kind="reference_type", base="Raw"),
            ReferenceDataType(name="LevelRef", kind="reference_type", base="Level"),
            ValueDataType(name="Unused", kind="value_type", base="u8"),
        ]
        interface = SRInterface(
            name="ILevel", kind="sender_receiver", data_elements=[DataElement(name="v", implementation_type="LevelRef")]
        )

        assert closure_data_type_names([interface], data_types) == {
            ("implementation_types", "LevelRef"),
            ("implementation_types", "Level"),
            ("implementation_types", "Raw"),
            ("base_types", "u8"),
        }

    def test_packages_selection_filters_with_dependency_closure(self, tmp_path: Path) -> None:
        source = tmp_path / "two_groups.arxml"
        source.write_text(TWO_GROUPS_ARXML, encoding="utf-8")
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)

        report = run_import(str(source), str(project / "swcraft.yaml"), packages=["GroupA"])

        assert report.imported_swcs == 1
        assert report.imported_interfaces == 1
        assert report.packages == ["GroupA"]
        assert report.closure_lines

        swc_file = model_root / "swc" / "Components" / "SwcA.yaml"
        assert swc_file.is_file()
        assert not (model_root / "swc" / "Components" / "SwcB.yaml").exists()
        assert (model_root / "interfaces" / "IGroupA.yaml").is_file()
        assert not (model_root / "interfaces" / "IGroupB.yaml").exists()
        # `uint8A_impl` is a value type over `uint8A`, so the closure carries the base type too.
        assert (model_element_path(model_root, "uint8A", kind="base_type")).is_file()
        assert (model_element_path(model_root, "uint8A_impl", kind="value_type")).is_file()
        assert not (model_element_path(model_root, "uint8B_impl", kind="value_type")).exists()
        assert not (model_element_path(model_root, "uint8B", kind="base_type")).exists()

        assert list((model_root / "requirements").glob("*.yaml")) == []

        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    def test_packages_cli_flag_comma_space_separated_string_is_split_and_stripped(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """The raw `--packages "GroupA, GroupB"` string is split on commas and stripped through the real CLI."""
        source = tmp_path / "two_groups.arxml"
        source.write_text(TWO_GROUPS_ARXML, encoding="utf-8")
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--source",
                str(source),
                "--project",
                str(project / "swcraft.yaml"),
                "--packages",
                "GroupA, GroupB",
            ],
        )
        main()  # must not raise SystemExit

        assert (model_root / "swc" / "Components" / "SwcA.yaml").is_file()
        assert (model_root / "swc" / "Components" / "SwcB.yaml").is_file()

    def test_packages_selection_matching_nothing_is_import_error(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        with pytest.raises(ValueError, match="matched no SWC"):
            run_import(
                str(COMPOSITION_NESTED),
                str(project / "swcraft.yaml"),
                packages=["NoSuchPackage"],
            )

    def test_packages_selection_of_composition_package_recursively_pulls_in_leaf_swcs(self, tmp_path: Path) -> None:
        """Selecting a composition package pulls in its leaf SWCs and their interfaces across packages."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"), packages=["Compositions"])

        assert (model_root / "swc" / "Components" / "SensorSwc.yaml").is_file()
        assert (model_root / "swc" / "Components" / "ActuatorSwc.yaml").is_file()
        assert report.imported_swcs == 2
        # A member naming a dropped component would be refused by
        # `rule:composition.member-unknown-type`, so the members are pruned.
        assert sorted(p.stem for p in (model_root / "compositions").glob("*.yaml")) == [
            "InnerComposition",
            "OuterComposition",
        ]
        assert check_cross_layer_consistency(model_root=str(model_root)).consistent

        # `uint16` is pulled in: `SensorValue_impl`'s `base` names it.
        assert (model_root / "interfaces" / "ISensorValue.yaml").is_file()
        assert (model_element_path(model_root, "SensorValue_impl", kind="value_type")).is_file()
        assert (model_element_path(model_root, "uint16", kind="base_type")).is_file()
        assert report.imported_interfaces == 1
        assert report.imported_data_types == 2

        assert report.imported_connectors == 1

        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues


class TestRunImportPathTraversalGroupGuard:
    """A parent AR-PACKAGE SHORT-NAME of ".." does not let the write escape `model_root/swc/`.

    Checked on the filesystem after the full `run_import()`, not only in the skip log.
    """

    def test_traversal_group_swc_skipped_no_file_escapes_model_root(self, tmp_path: Path) -> None:
        source = tmp_path / "traversal_group.arxml"
        source.write_text(TRAVERSAL_GROUP_ARXML, encoding="utf-8")
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)

        report = run_import(str(source), str(project / "swcraft.yaml"))

        assert report.imported_swcs == 1
        assert (model_root / "swc" / "Components" / "GoodSwc.yaml").is_file()

        assert any("EvilSwc" in line for line in report.skip_lines)
        assert any("escape" in line.lower() for line in report.skip_lines if "EvilSwc" in line)

        # In particular not at model_root/EvilSwc.yaml, where `root / "swc" / ".."`
        # would have resolved.
        escaped_target = model_root / "EvilSwc.yaml"
        assert not escaped_target.exists()
        project_root = project
        all_written_names = {p.name for p in project_root.rglob("EvilSwc.yaml")}
        assert all_written_names == set()

        for written in report.written_paths:
            written_path = Path(written)
            assert written_path.is_file()
            assert written_path.resolve().is_relative_to(model_root.resolve())

        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues


class TestRunImportPathTraversalPrototypeNameGuard:
    """A prototype ``SHORT-NAME`` shaped like ``../Evil`` reaches no filesystem: it is skip+reported."""

    def test_traversal_prototype_name_is_skipped_no_file_escapes_group_dir(self, tmp_path: Path) -> None:
        source = tmp_path / "traversal_prototype.arxml"
        source.write_text(PROTOTYPE_NAME_TRAVERSAL_ARXML, encoding="utf-8")
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)

        report = run_import(str(source), str(project / "swcraft.yaml"))

        assert report.imported_swcs == 1
        assert (model_root / "swc" / "Components" / "SensorSwc.yaml").is_file()

        assert any("../Evil" in line or "Evil" in line for line in report.skip_lines)
        members = [
            member
            for path in (model_root / "compositions").glob("*.yaml")
            for member in yaml.safe_load(path.read_text(encoding="utf-8"))["members"]
        ]
        assert [m["name"] for m in members] == ["SensorGood"]

        escaped_target = model_root / "swc" / "Evil.yaml"
        assert not escaped_target.exists()
        assert {p.name for p in project.rglob("*Evil*")} == set()

        for written in report.written_paths:
            written_path = Path(written)
            assert written_path.is_file()
            assert written_path.resolve().is_relative_to(model_root.resolve())

        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues


# zero-elements-imported -> exit non-zero; skips-alone -> exit 0 (CLI level)


class TestCliImportExitCodes:
    def test_zero_elements_imported_exits_nonzero(self, tmp_path: Path, monkeypatch) -> None:
        source = tmp_path / "nothing.arxml"
        source.write_text(NOTHING_IMPORTABLE_ARXML, encoding="utf-8")
        project = scaffold_import_project(tmp_path)

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--source",
                str(source),
                "--project",
                str(project / "swcraft.yaml"),
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_zero_elements_imported_writes_nothing(self, tmp_path: Path) -> None:
        """A zero-import run writes nothing."""
        source = tmp_path / "nothing.arxml"
        source.write_text(NOTHING_IMPORTABLE_ARXML, encoding="utf-8")
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)

        report = run_import(str(source), str(project / "swcraft.yaml"))

        assert report.total_imported == 0
        assert report.written_paths == []
        assert read_requirements(str(model_root)) == []
        assert list((model_root / "requirements").glob("*.yaml")) == []

    def test_zero_elements_imported_run_does_not_lock_out_legitimate_retry(self, tmp_path: Path) -> None:
        """A retry after a zero-import run succeeds WITHOUT --force: the failed run left nothing to trip the guard."""
        source = tmp_path / "nothing.arxml"
        source.write_text(NOTHING_IMPORTABLE_ARXML, encoding="utf-8")
        project = scaffold_import_project(tmp_path)

        failed_report = run_import(str(source), str(project / "swcraft.yaml"))
        assert failed_report.total_imported == 0

        retry_report = run_import(str(UNSUPPORTED_CONTENT), str(project / "swcraft.yaml"))
        assert retry_report.total_imported > 0

    def test_skips_alone_exits_zero(self, tmp_path: Path, monkeypatch) -> None:
        """A non-empty skip list alone does not fail the import."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--source",
                str(UNSUPPORTED_CONTENT),
                "--project",
                str(project / "swcraft.yaml"),
            ],
        )
        main()  # must not raise SystemExit

        assert (model_root / "swc" / "Components" / "DiagnosticBridgeSwc.yaml").is_file()
        assert (model_root / "interfaces" / "IDiagnosticChannel.yaml").is_file()

    def test_skips_alone_report_lists_skip_reasons(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        report = run_import(str(UNSUPPORTED_CONTENT), str(project / "swcraft.yaml"))

        assert report.total_imported > 0
        assert report.total_skipped >= 3  # PR-port, unknown vendor tag, CONSTANT-SPECIFICATION
        tags = set(report.skipped_by_tag)
        assert "PR-PORT-PROTOTYPE" in tags
        assert "ACME-EXPORT-METADATA" in tags
        assert "CONSTANT-SPECIFICATION" in tags

    def test_a_constant_specifications_skip_reason_says_where_its_value_went(self, tmp_path: Path) -> None:
        """A constant is one skip line, whose sentence says where its value went.

        There is no constants layer; its value is carried where an INIT-VALUE references it.
        """
        project = scaffold_import_project(tmp_path)
        report = run_import(str(UNSUPPORTED_CONTENT), str(project / "swcraft.yaml"))

        lines = [line for line in report.skip_lines if line.startswith("CONSTANT-SPECIFICATION ")]
        assert len(lines) == 1
        assert "is not an SWCraft element" in lines[0]
        assert "INIT-VALUE references it" in lines[0]
        assert "has no SWCraft representation" not in lines[0]


# cmd_import's CLI-level error handling, through the wrapper in cli/import_commands.py


class TestCliImportErrorHandling:
    def test_unsupported_format_value_rejected_by_argparse_choices(self, tmp_path: Path, monkeypatch) -> None:
        """Argparse's closed `choices=` rejects an unsupported format with exit 2 before `cmd_import` runs."""
        project = scaffold_import_project(tmp_path)

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "not-a-real-format",
                "--source",
                str(COMPOSITION_NESTED),
                "--project",
                str(project / "swcraft.yaml"),
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 2

    def test_missing_source_exits_nonzero(self, tmp_path: Path, monkeypatch) -> None:
        project = scaffold_import_project(tmp_path)

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--project",
                str(project / "swcraft.yaml"),
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_run_import_error_propagates_through_cmd_import_to_nonzero_exit(self, tmp_path: Path, monkeypatch) -> None:
        """A `run_import()` error (a non-empty project without `--force`) is a clean non-zero exit, not a traceback."""
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        (model_root / "swc").mkdir(parents=True, exist_ok=True)
        (model_root / "swc" / "PreExisting.yaml").write_text(
            yaml.safe_dump(
                {"name": "PreExisting", "type": "application", "ports": [], "runnables": []},
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--source",
                str(COMPOSITION_NESTED),
                "--project",
                str(project / "swcraft.yaml"),
            ],
        )
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1


# The FORMAT value is a closed set of two words


class TestTheFormatArgumentIsAClosedSetOfTwoWords:
    """`model` and `component`, and nothing else, through the real ``main()``.

    The removed alias ``rhapsody`` is refused the way any other third word is.
    """

    @staticmethod
    def _argv(project: Path, form: str) -> list[str]:
        return [
            "swcraft",
            "import",
            form,
            "--source",
            str(COMPOSITION_NESTED),
            "--project",
            str(project / "swcraft.yaml"),
        ]

    def test_the_removed_alias_is_argparse_exit_2_naming_what_is_accepted(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """`rhapsody` is refused with exit 2, a usage line and the two accepted words.

        The words are asserted as substrings: CPython rewords argparse's sentence between releases.
        """
        project = scaffold_import_project(tmp_path)
        monkeypatch.setattr("sys.argv", self._argv(project, "rhapsody"))
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 2

        err = capsys.readouterr().err
        assert "usage:" in err, err
        assert "rhapsody" in err, err
        assert "model" in err and "component" in err, err

    def test_a_word_that_was_never_accepted_is_refused_the_same_way(self, tmp_path: Path, monkeypatch) -> None:
        """Non-vacuity: exit 2 is the closed set's answer and not the alias's own."""
        project = scaffold_import_project(tmp_path)
        monkeypatch.setattr("sys.argv", self._argv(project, "rhapsody-export"))
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 2

    def test_import_model_says_nothing_on_stderr(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A successful `import model` is silent on stderr."""
        project = scaffold_import_project(tmp_path)
        monkeypatch.setattr("sys.argv", self._argv(project, "model"))
        main()
        assert capsys.readouterr().err == ""


# --report writes the rendered text to a file


class TestCliImportReportFile:
    def test_report_flag_writes_rendered_text(self, tmp_path: Path, monkeypatch) -> None:
        project = scaffold_import_project(tmp_path)
        report_path = tmp_path / "report.txt"

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--source",
                str(COMPOSITION_NESTED),
                "--project",
                str(project / "swcraft.yaml"),
                "--report",
                str(report_path),
            ],
        )
        main()  # must not raise SystemExit

        assert report_path.is_file()
        rendered = report_path.read_text(encoding="utf-8")
        assert "IMPORTED 2 SWCs" in rendered
        assert "IMPORTED 2 compositions" in rendered

    def test_a_markdown_path_still_gets_the_text(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A ``.md`` path gets the text report: ``import model`` has no Markdown builder (``cli.is_markdown_report``)."""
        project = scaffold_import_project(tmp_path)
        capsys.readouterr()
        report_path = tmp_path / "report.md"
        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "import",
                "model",
                "--source",
                str(COMPOSITION_NESTED),
                "--project",
                str(project / "swcraft.yaml"),
                "--report",
                str(report_path),
            ],
        )
        main()  # must not raise SystemExit

        assert report_path.read_text(encoding="utf-8") == capsys.readouterr().out.removesuffix("\n")


# AUTOSAR 4.3.0 input


def _relabelled_composition(tmp_path: Path) -> Path:
    """``composition_nested.arxml``, relabelled 4.3.0, written under *tmp_path*.

    A relabel, not a fixture twin: the composition fixture reaches every layer, and
    version-*label* tolerance is the property under test.
    """
    relabelled = tmp_path / "composition_nested_4_3_0.arxml"
    relabelled.write_text(
        relabel_arxml_version(
            COMPOSITION_NESTED.read_text(encoding="utf-8"),
            source=ArxmlVersion.V4_2_2.schema_filename,
            target=ArxmlVersion.V4_3_0.schema_filename,
        ),
        encoding="utf-8",
    )
    return relabelled


class TestRunImportAt4_3_0:
    """``swcraft import model`` maps a 4.3.0-labelled source across every layer, file for file as 4.2.2.

    Does not reach: a real 4.3.0 export's dialect; the fixture is hand-crafted to SWCraft's own shapes.
    """

    def test_writes_the_same_model_tree_as_the_4_2_2_source(self, tmp_path: Path, fixed_uuids: list[str]) -> None:
        at_4_2_2 = scaffold_import_project(tmp_path, name="proj_4_2_2")
        fixed_uuids.clear()  # each scaffold mints its root composition's one value: both get fixed_uuid(1)
        at_4_3_0 = scaffold_import_project(tmp_path, name="proj_4_3_0")

        run_import(str(COMPOSITION_NESTED), str(at_4_2_2 / "swcraft.yaml"))
        # Each import mints from two, so the two trees are equal byte for byte, the minted lines included.
        del fixed_uuids[1:]
        run_import(str(_relabelled_composition(tmp_path)), str(at_4_3_0 / "swcraft.yaml"))

        assert yaml_tree_of(model_root_of(at_4_3_0)) == yaml_tree_of(model_root_of(at_4_2_2))

    def test_every_layer_is_imported(self, tmp_path: Path) -> None:
        """The counts, spelled out — two empty trees also compare equal."""
        project = scaffold_import_project(tmp_path)

        report = run_import(str(_relabelled_composition(tmp_path)), str(project / "swcraft.yaml"))

        assert report.imported_data_types == 2
        assert report.imported_interfaces == 1
        assert report.imported_swcs == 2
        assert report.imported_connectors == 1
        assert report.imported_compositions == 2
        assert report.total_imported == 8
        assert read_requirements(str(model_root_of(project))) == []

    def test_the_imported_model_is_consistent(self, tmp_path: Path) -> None:
        """Cross-layer consistency, the same bar the 4.2.2 import is held to."""
        project = scaffold_import_project(tmp_path)

        run_import(str(_relabelled_composition(tmp_path)), str(project / "swcraft.yaml"))

        result = check_cross_layer_consistency(model_root=str(model_root_of(project)))
        assert result.consistent, result.issues


class TestTheReportNamesAVersionTheManifestDoesNotHold:
    """``import model`` never changes the manifest; its report says when the source's version differs.

    The line is path-free (the schema file name is the only file name it carries).
    Does not reach: a source declaring no schema, or a schema SWCraft writes no release
    of, gets no line; ``import component`` prints no such line.
    """

    @staticmethod
    def _version_lines(rendered: str) -> list[str]:
        return [line for line in rendered.splitlines() if line.startswith("ARXML version:")]

    def test_a_4_3_0_source_into_a_4_2_2_project_names_both_versions(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        manifest = project / "swcraft.yaml"
        before = manifest.read_text(encoding="utf-8")

        report = run_import(str(_relabelled_composition(tmp_path)), str(manifest))

        assert manifest.read_text(encoding="utf-8") == before
        assert self._version_lines(report.render()) == [
            "ARXML version: the file declares AUTOSAR 4.3.0 (AUTOSAR_4-3-0.xsd); this project's "
            "arxml_version is 4.2.2, and import model does not change it -- set arxml_version: 4.3.0 "
            "in swcraft.yaml, or check-model applies 4.2.2's rules."
        ]

    def test_a_4_2_2_source_into_a_4_3_0_project_names_the_pair_the_other_way(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        manifest = project / "swcraft.yaml"
        text = manifest.read_text(encoding="utf-8")
        assert "arxml_version" not in text, text  # the scaffold states none: 4.2.2 by default
        manifest.write_text(text + "arxml_version: 4.3.0\n", encoding="utf-8", newline="")

        report = run_import(str(COMPOSITION_NESTED), str(manifest))

        assert self._version_lines(report.render()) == [
            "ARXML version: the file declares AUTOSAR 4.2.2 (AUTOSAR_4-2-2.xsd); this project's "
            "arxml_version is 4.3.0, and import model does not change it -- set arxml_version: 4.2.2 "
            "in swcraft.yaml, or check-model applies 4.3.0's rules."
        ]

    def test_an_agreeing_version_prints_no_line(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert self._version_lines(report.render()) == []

    def test_the_line_names_no_location(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)

        report = run_import(str(_relabelled_composition(tmp_path)), str(project / "swcraft.yaml"))

        (line,) = self._version_lines(report.render())
        assert str(tmp_path) not in line
        assert tmp_path.as_posix() not in line
        assert "/" not in line and "\\" not in line

    @staticmethod
    def _report(declared_schema: str | None, project_arxml_version: ArxmlVersion | None) -> ImportReport:
        return ImportReport(
            source="export.arxml",
            packages=None,
            dry_run=True,
            imported_data_types=0,
            imported_interfaces=0,
            imported_swcs=0,
            imported_connectors=0,
            imported_compositions=0,
            skipped_by_tag={},
            skip_entries=[],
            reduction_lines=[],
            rename_lines=[],
            init_radix_lines=[],
            closure_lines=[],
            declared_schema=declared_schema,
            project_arxml_version=project_arxml_version,
        )

    @pytest.mark.parametrize(
        ("declared_schema", "project_arxml_version"),
        [
            (None, ArxmlVersion.V4_2_2),
            ("AUTOSAR_00049.xsd", ArxmlVersion.V4_2_2),
            ("AUTOSAR_4-3-0.xsd", None),
        ],
        ids=["no-schema", "a-schema-of-an-unwritten-release", "no-project"],
    )
    def test_no_line_where_the_manifest_could_not_name_the_version_or_there_is_no_project(
        self, declared_schema: str | None, project_arxml_version: ArxmlVersion | None
    ) -> None:
        report = self._report(declared_schema, project_arxml_version)

        assert report.version_line is None
        assert self._version_lines(report.render()) == []

    def test_the_line_is_the_report_s_through_its_two_fields(self) -> None:
        report = self._report("AUTOSAR_4-3-0.xsd", ArxmlVersion.V4_2_2)

        assert report.version_line is not None
        assert self._version_lines(report.render()) == [report.version_line]

    def test_the_cli_prints_the_line(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = scaffold_import_project(tmp_path)
        source = _relabelled_composition(tmp_path)
        capsys.readouterr()
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "import", "model", "--source", str(source), "--project", str(project / "swcraft.yaml")],
        )

        main()  # must not raise SystemExit

        assert self._version_lines(capsys.readouterr().out) == [
            "ARXML version: the file declares AUTOSAR 4.3.0 (AUTOSAR_4-3-0.xsd); this project's "
            "arxml_version is 4.2.2, and import model does not change it -- set arxml_version: 4.3.0 "
            "in swcraft.yaml, or check-model applies 4.2.2's rules."
        ]


class TestOnlyAnEmptyRootCompositionIsReplaced:
    """Only the empty root composition is removed, and its file is found by reading the layer.

    A hand-authored empty placeholder is no root and stays; a root whose filename
    differs from its ``name`` is still found.
    """

    def test_a_hand_authored_empty_placeholder_is_not_removed(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        placeholder = model_root / "compositions" / "Placeholder.yaml"
        placeholder.write_text("name: Placeholder\ntitle: Reserved for the brake subsystem\n", encoding="utf-8")

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert placeholder.is_file(), "an empty NON-root composition is a placeholder, not scaffolding"
        assert not any("Placeholder" in line for line in report.replaced_scaffold_lines)

    def test_a_root_whose_filename_differs_from_its_name_is_still_found(self, tmp_path: Path) -> None:
        project = scaffold_import_project(tmp_path)
        model_root = model_root_of(project)
        scaffolded = model_root / "compositions" / "Root.yaml"
        renamed = model_root / "compositions" / "the-root.yaml"
        renamed.write_text(scaffolded.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        scaffolded.unlink()

        report = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml"))

        assert not renamed.exists(), "the root is located by its declared name, not by its filename"
        assert report.replaced_scaffold_lines == [
            "compositions/the-root.yaml: the empty root composition 'Root' was removed and replaced by the root "
            "this import mapped"
        ]
        result = check_cross_layer_consistency(model_root=str(model_root))
        assert result.consistent, result.issues

    def test_a_root_that_cannot_be_located_is_reported_without_a_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A root that cannot be located is reported without naming the ``compositions`` directory's path.

        Forced: no tree a user can write reaches it, since the reader and the file scan read one listing.
        """
        from swcraft_tools.arxml_import import orchestrator

        project = scaffold_import_project(tmp_path)
        monkeypatch.setattr(orchestrator, "find_element_file", lambda *_args, **_kwargs: None)

        rendered = run_import(str(COMPOSITION_NESTED), str(project / "swcraft.yaml")).render()

        assert (
            "  - the empty root composition 'Root' could not be located in compositions/ and was left in place "
            "-- the project now declares two roots"
        ) in rendered
        for spelling in {str(tmp_path), tmp_path.as_posix()}:
            assert spelling not in rendered

    @pytest.mark.parametrize(
        ("model_root", "target"),
        [
            (
                PurePosixPath("/home/architect/brake/model"),
                PurePosixPath("/home/architect/brake/model/compositions/Root.yaml"),
            ),
            (
                PureWindowsPath(r"C:\Users\architect\brake\model"),
                PureWindowsPath(r"C:\Users\architect\brake\model\compositions\Root.yaml"),
            ),
        ],
        ids=["posix", "windows"],
    )
    def test_the_storage_name_is_spelled_alike_on_both_hosts(self, model_root: PurePath, target: PurePath) -> None:
        """The Windows spelling from any host: the model-root-relative POSIX name, never ``str()`` of a path."""
        from swcraft_tools.arxml_import.orchestrator import _storage_name

        assert _storage_name(model_root, target) == "compositions/Root.yaml"
