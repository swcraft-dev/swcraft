"""The merge verdict over ``swcraft import model``: two declarations of one name are one element, or none.

A group is keyed ``(layer, kind, SHORT-NAME)``. Most cases run on the shape corpus (``fixtures/arxml_import_shapes/``)
through ``read_arxml``; kinds the corpus carries no duplicate of are built as small inline ``ImportModel``s.

What this module does **not** cover:

* each kind's comparison signature, what two declarations of one name differ in
  (``test_arxml_import_merge_signatures.py``);
* the selection reach over every declaration kind and a selected group's other member
  (``test_arxml_import_merge_selection.py``);
* the rendered report beyond the merge and conflict lines; the summary counts, the ``--dry-run`` identity and the
  path-free rule are ``test_arxml_import_report.py``'s;
* ``--packages`` re-admitting the one surviving member of a conflicting group (``test_arxml_import_selection.py``);
* the unresolved-reference policy's own behaviour (``test_arxml_import_unresolved.py``); this module asserts only
  whether a reference compared as content is one the policy writes into the model;
* a real tool export.
"""

from __future__ import annotations

import ast
import shutil
import sys
from pathlib import Path

import pytest
from arxml_import_shapes_support import raw_element, read_shape_model, shape_path
from merge_verdict_support import (
    APPLICATION_DEST,
    group_named,
    make_base_type_info,
    make_port_info,
    make_sr_interface_info,
    make_swc_info,
    map_through_interfaces,
    map_types_under_verdict,
    map_whole_chain,
    root_composition_over,
)
from model_files import model_element_path
from swcraft_tools.arxml_import import (
    ExportDecisions,
    MappedInterfaces,
    map_data_types,
    map_interfaces,
    map_swcs,
    type_mappers,
)
from swcraft_tools.arxml_import.merge import CONFLICTING, MERGED, GroupKey
from swcraft_tools.arxml_import.merge_verdict import decide_merges
from swcraft_tools.arxml_import.report import _merged_lines
from swcraft_tools.arxml_import.unresolved import UnresolvedReferences
from swcraft_tools.arxml_reader import (
    AppPrimitiveDataTypeInfo,
    AssemblyConnectorInfo,
    ComponentPrototypeInfo,
    CompositionInfo,
    CompuMethodInfo,
    CompuScaleInfo,
    ConnectorPortRef,
    ConstantScalar,
    ConstantSpecInfo,
    CSArgumentInfo,
    CSInterfaceInfo,
    CSOperationInfo,
    DelegationConnectorInfo,
    ImplDataTypeInfo,
    ImportModel,
    SkipCategory,
    SRDataElementInfo,
    SRInterfaceInfo,
    StandardRule,
    SwBaseTypeInfo,
    read_arxml,
)
from swcraft_tools.cli import main


def _init_project(tmp_path: Path, name: str = "proj") -> Path:
    """Scaffold a fresh SWCraft project through the real ``swcraft init`` CLI path."""
    target = tmp_path / name
    argv = sys.argv
    try:
        sys.argv = ["swcraft", "init", str(target)]
        main()
    finally:
        sys.argv = argv
    return target


def _skip_reasons(skip_log, path: str) -> list[str]:
    return [entry.reason for entry in skip_log if entry.path == path]


class TestIdenticalDuplicatesAreOneElement:
    """Two declarations nothing SWCraft reads distinguishes are one element, every member path mapped onto it.

    Does not cover what the report prints, or a group of three members (every corpus group has two).
    """

    @pytest.fixture(scope="class")
    @staticmethod
    def mapped():
        return map_through_interfaces(read_shape_model("identical_duplicates.arxml"))

    def test_the_group_is_merged_and_names_both_declarations(self, mapped) -> None:
        decisions = mapped[0]
        group = group_named(decisions, "base_types/SW-BASE-TYPE/Flag")

        assert group.verdict == MERGED
        assert group.paths == ("/Acme/Left/Types/Flag", "/Acme/Right/Types/Flag")
        assert group.difference is None
        assert group.inherited_from is None
        assert group.cyclic is False

    def test_one_element_is_written_under_the_declared_name(self, mapped) -> None:
        _decisions, data_types, _registry, _skips, _interfaces, _iface_skips = mapped

        assert [dt.name for dt in data_types if dt.name.startswith("Flag")] == ["Flag"]

    def test_both_member_paths_resolve_to_that_one_name(self, mapped) -> None:
        _decisions, _data_types, registry, _skips, _interfaces, _iface_skips = mapped

        assert registry.resolve("/Acme/Left/Types/Flag") == "Flag"
        assert registry.resolve("/Acme/Right/Types/Flag") == "Flag"

    def test_the_second_declaration_is_not_a_skip_and_not_a_rename(self, mapped) -> None:
        # A merge is neither lossiness of the skip kind nor a rename: nothing is
        # lost and nothing is called something else. It has a category of its
        # own, which is what the verdict record is.
        _decisions, _data_types, registry, skips, _interfaces, _iface_skips = mapped

        assert _skip_reasons(skips, "/Acme/Right/Types/Flag") == []
        assert registry.renames == []

    def test_the_interface_group_is_one_interface_too(self, mapped) -> None:
        _decisions, _data_types, _registry, _skips, interfaces, iface_skips = mapped

        assert [iface.name for iface in interfaces] == ["ILevel"]
        assert _skip_reasons(iface_skips, "/Acme/Right/Interfaces/ILevel") == []


class TestADescriptionDifferingAloneIsAMerge:
    """``DESC`` is excluded from equality: the merge keeps the first member's text and records the other.

    A conflict drops both elements and dangles every reference, so a documentation difference must not cause one.
    """

    @pytest.fixture(scope="class")
    @staticmethod
    def mapped():
        return map_through_interfaces(read_shape_model("identical_duplicates.arxml"))

    def test_the_group_merges_although_the_two_descriptions_differ(self, mapped) -> None:
        group = group_named(mapped[0], "interfaces/SENDER-RECEIVER-INTERFACE/ILevel")

        assert group.verdict == MERGED

    def test_the_first_in_source_path_order_keeps_its_text(self, mapped) -> None:
        interfaces = mapped[4]
        group = group_named(mapped[0], "interfaces/SENDER-RECEIVER-INTERFACE/ILevel")

        assert group.primary == "/Acme/Left/Interfaces/ILevel"
        assert "left-hand" in interfaces[0].description

    def test_the_record_names_the_path_whose_description_was_not_carried(self, mapped) -> None:
        group = group_named(mapped[0], "interfaces/SENDER-RECEIVER-INTERFACE/ILevel")

        assert [path for path, _text in group.dropped_descriptions] == ["/Acme/Right/Interfaces/ILevel"]
        assert "right-hand" in group.dropped_descriptions[0][1]

    def test_a_description_declared_by_neither_drops_nothing(self, mapped) -> None:
        # The guard against a record that reports a loss on every merge: `Flag`
        # carries no description at all, and its record has to say so by
        # carrying nothing.
        assert group_named(mapped[0], "base_types/SW-BASE-TYPE/Flag").dropped_descriptions == ()


class TestWhatAMergeDropsIsNamedExactly:
    """A text the merged element does not keep is a line, compared exactly as read.

    A composition's ``LONG-NAME`` is treated as ``DESC`` is.
    """

    @staticmethod
    def _composition(package: str, *, description: str = "", long_name: str | None = None) -> CompositionInfo:
        return CompositionInfo(
            path=f"{package}/Top",
            name="Top",
            description=description,
            ports=[],
            prototypes=[],
            assembly_connectors=[],
            delegation_connectors=[],
            long_name=long_name,
        )

    def _merged(self, first: CompositionInfo, second: CompositionInfo):
        model = ImportModel(source_path="inline-test")
        model.compositions.extend([first, second])
        (group,) = decide_merges(model).groups
        assert group.verdict == MERGED
        return group

    def test_a_later_members_differing_long_name_is_named_with_its_path(self) -> None:
        group = self._merged(
            self._composition("/A", long_name="First title"), self._composition("/B", long_name="Second title")
        )

        assert group.dropped_long_names == (("/B/Top", "Second title"),)
        assert _merged_lines(group)[1:] == ["      title not carried, from /B/Top: Second title"]

    def test_a_long_name_where_the_primary_has_none_is_named(self) -> None:
        group = self._merged(self._composition("/A"), self._composition("/B", long_name="Only title"))

        assert group.dropped_long_names == (("/B/Top", "Only title"),)

    @pytest.mark.parametrize("long_name", [None, "Same title"])
    def test_an_equal_or_absent_long_name_drops_nothing(self, long_name: str | None) -> None:
        group = self._merged(
            self._composition("/A", long_name="Same title"), self._composition("/B", long_name=long_name)
        )

        assert group.dropped_long_names == ()
        assert len(_merged_lines(group)) == 1

    def test_a_description_differing_in_whitespace_alone_is_named(self) -> None:
        group = self._merged(self._composition("/A", description="Text"), self._composition("/B", description="Text "))

        assert group.dropped_descriptions == (("/B/Top", "Text "),)

    def test_an_equal_description_drops_nothing(self) -> None:
        group = self._merged(self._composition("/A", description="Text"), self._composition("/B", description="Text"))

        assert group.dropped_descriptions == ()


class TestAValueConflictImportsNothing:
    """A compu method conflicting on its scales is inherited by the enum naming it: neither group is imported."""

    @pytest.fixture(scope="class")
    @staticmethod
    def mapped():
        return map_types_under_verdict(read_shape_model("value_conflict_enum.arxml"))

    def test_the_group_conflicts_on_its_own_property(self, mapped) -> None:
        method = group_named(mapped[0], "compu_methods/COMPU-METHOD/DriveModeEnum_CompuMethod")
        group = group_named(mapped[0], "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/DriveModeEnum")

        assert (method.verdict, method.difference) == (CONFLICTING, "COMPU-SCALES")
        assert group.verdict == CONFLICTING
        assert group.difference is None
        assert group.inherited_from == method.key
        assert group.paths == ("/Acme/Left/AppTypes/DriveModeEnum", "/Acme/Right/AppTypes/DriveModeEnum")

    def test_neither_declaration_is_imported(self, mapped) -> None:
        _decisions, data_types, _registry, _skips = mapped

        assert [dt.name for dt in data_types if dt.name.startswith("DriveMode")] == []

    def test_no_member_path_resolves(self, mapped) -> None:
        _decisions, _data_types, registry, _skips = mapped

        assert registry.resolve("/Acme/Left/AppTypes/DriveModeEnum") is None
        assert registry.resolve("/Acme/Right/AppTypes/DriveModeEnum") is None

    def test_no_winner_is_picked_and_nothing_is_renamed(self, mapped) -> None:
        _decisions, _data_types, registry, _skips = mapped

        assert registry.renames == []
        assert registry.reductions == []


class TestAnOldAndANewSwcraftEnumDeclarationConflict:
    """An enum written as ``TEXTTABLE`` (SWCraft up to 0.13) and as ``VALUE`` conflicts; both ``VALUE`` merge.

    A stated limit, not a defect: the enum row compares the type's own ``CATEGORY``.
    """

    @staticmethod
    def _two_generations(old_category: str) -> ImportModel:
        model = ImportModel(source_path="inline")
        model.compu_methods.append(
            CompuMethodInfo(
                path="/Common/CompuMethods/Gear_CompuMethod",
                name="Gear_CompuMethod",
                category="TEXTTABLE",
                scales=[CompuScaleInfo(value=0, literal="PARK"), CompuScaleInfo(value=1, literal="DRIVE")],
                description="",
            )
        )
        for tree, category in (("Old", old_category), ("New", "VALUE")):
            model.app_primitive_data_types.append(
                AppPrimitiveDataTypeInfo(
                    path=f"/{tree}/DataTypes/Gear",
                    name="Gear",
                    compu_method_ref="/Common/CompuMethods/Gear_CompuMethod",
                    description="",
                    category=category,
                )
            )
        return model

    def test_a_texttable_and_a_value_declaration_conflict_on_the_category(self) -> None:
        decisions, data_types, registry, _skips = map_types_under_verdict(self._two_generations("TEXTTABLE"))

        group = group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Gear")
        assert group.verdict == CONFLICTING
        assert group.difference == "CATEGORY"
        assert group.inherited_from is None
        assert group.paths == ("/New/DataTypes/Gear", "/Old/DataTypes/Gear")
        assert [dt.name for dt in data_types if dt.name == "Gear"] == []
        assert registry.resolve("/Old/DataTypes/Gear") is None
        assert registry.resolve("/New/DataTypes/Gear") is None

    def test_two_value_declarations_are_one_enum(self) -> None:
        decisions, data_types, _registry, _skips = map_types_under_verdict(self._two_generations("VALUE"))

        assert group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Gear").verdict == MERGED
        assert [dt.kind for dt in data_types if dt.name == "Gear"] == ["enum"]

    @staticmethod
    def _two_generations_document(old_category: str) -> str:
        """The same pair as ARXML text: ``/Old`` and ``/New`` each declare ``Gear`` over one method."""
        types = "".join(
            f"""
    <AR-PACKAGE>
      <SHORT-NAME>{tree}</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>DataTypes</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-PRIMITIVE-DATA-TYPE>
              <SHORT-NAME>Gear</SHORT-NAME>
              <CATEGORY>{category}</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <COMPU-METHOD-REF DEST="COMPU-METHOD">/Common/CompuMethods/Gear_CompuMethod</COMPU-METHOD-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </APPLICATION-PRIMITIVE-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>"""
            for tree, category in (("Old", old_category), ("New", "VALUE"))
        )
        scales = "".join(
            f"""
                  <COMPU-SCALE>
                    <LOWER-LIMIT INTERVAL-TYPE="CLOSED">{value}</LOWER-LIMIT>
                    <UPPER-LIMIT INTERVAL-TYPE="CLOSED">{value}</UPPER-LIMIT>
                    <COMPU-CONST><VT>{literal}</VT></COMPU-CONST>
                  </COMPU-SCALE>"""
            for value, literal in ((0, "PARK"), (1, "DRIVE"))
        )
        return f"""<?xml version="1.0" encoding="utf-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Common</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>CompuMethods</SHORT-NAME>
          <ELEMENTS>
            <COMPU-METHOD>
              <SHORT-NAME>Gear_CompuMethod</SHORT-NAME>
              <CATEGORY>TEXTTABLE</CATEGORY>
              <COMPU-INTERNAL-TO-PHYS>
                <COMPU-SCALES>{scales}
                </COMPU-SCALES>
              </COMPU-INTERNAL-TO-PHYS>
            </COMPU-METHOD>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>{types}
  </AR-PACKAGES>
</AUTOSAR>
"""

    @pytest.mark.parametrize(("old_category", "conflicts"), [("TEXTTABLE", True), ("VALUE", False)])
    def test_import_model_lists_the_pair_as_conflicting_and_writes_neither(
        self, tmp_path: Path, old_category: str, conflicts: bool
    ) -> None:
        """Through ``import model``: a conflict is reported and no file written; a ``VALUE`` pair merges."""
        from swcraft_tools.arxml_import import run_import

        source = tmp_path / "two_generations.arxml"
        source.write_text(self._two_generations_document(old_category), encoding="utf-8", newline="\n")
        project = _init_project(tmp_path)

        report = run_import(str(source), str(project / "swcraft.yaml"))

        rendered = report.render()
        line = (
            "  - application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Gear declared at /New/DataTypes/Gear, "
            "/Old/DataTypes/Gear -- not imported: the declarations differ in CATEGORY"
        )
        assert (line in rendered.split("\n")) is conflicts
        assert ("Conflicting declarations" in rendered) is conflicts
        assert (model_element_path(project / "model", "Gear", kind="enum")).exists() is not conflicts


class TestATransitiveConflictNamesTheGroupItInherits:
    """A group conflicting only through the group it references names that group in its line."""

    @pytest.fixture(scope="class")
    @staticmethod
    def mapped():
        return map_types_under_verdict(read_shape_model("transitive_conflict.arxml"))

    def test_the_referenced_group_conflicts_on_its_own_property(self, mapped) -> None:
        group = group_named(mapped[0], "base_types/SW-BASE-TYPE/Word16")

        assert group.verdict == CONFLICTING
        assert group.difference == "BASE-TYPE-SIZE"

    def test_the_referring_group_conflicts_and_names_the_group_it_inherits_from(self, mapped) -> None:
        group = group_named(mapped[0], "implementation_types/IMPLEMENTATION-DATA-TYPE/Distance")

        assert group.verdict == CONFLICTING
        assert group.difference is None
        assert group.inherited_from == GroupKey("base_types", "SW-BASE-TYPE", "Word16")

    def test_neither_group_imports_anything(self, mapped) -> None:
        _decisions, data_types, _registry, _skips = mapped

        assert [dt.name for dt in data_types] == []


class TestASingletonOverAConflictedBaseTypeIsKeptUnresolved:
    """A value type declared once over a conflicting base type is kept unresolved, not skipped.

    Guards a defect where only an absent target reached the unresolved-reference policy and the value type was skipped.
    """

    @staticmethod
    def _model(*, right_size: int) -> ImportModel:
        """Two ``Word16`` declarations and a ``Speed`` value type over the first.

        *right_size* decides whether the pair conflicts or merges.
        """
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Left/Types/Word16", "Word16", size=16))
        model.sw_base_types.append(make_base_type_info("/Acme/Right/Types/Word16", "Word16", size=right_size))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Only/Impl/Speed",
                name="Speed",
                category="VALUE",
                base_type_ref="/Acme/Left/Types/Word16",
                impl_type_ref=None,
                description="",
            )
        )
        for declaration in (*model.sw_base_types, *model.impl_data_types):
            model.path_index[declaration.path] = raw_element(declaration.path)
        return model

    def test_the_value_type_is_kept_and_the_conflict_is_recorded(self) -> None:
        from swcraft_tools.arxml_import.unresolved import CAUSE_CONFLICT

        model = self._model(right_size=32)
        decisions = decide_merges(model)
        assert group_named(decisions, "base_types/SW-BASE-TYPE/Word16").verdict == CONFLICTING

        unresolved = UnresolvedReferences(model, decisions)
        data_types, _registry, skips = map_data_types(model, merges=decisions, unresolved=unresolved, elements=[])

        # The value type survives, carrying the path exactly as the export
        # spelled it -- `check-model` reports it under the rule the role has.
        assert [(dt.name, dt.kind, dt.base) for dt in data_types] == [
            ("Speed", "value_type", "/Acme/Left/Types/Word16")
        ]
        assert _skip_reasons(skips, "/Acme/Only/Impl/Speed") == []
        record = next(record for record in unresolved.references if record.target == "/Acme/Left/Types/Word16")
        assert record.cause == CAUSE_CONFLICT
        assert record.conflict_group == "base_types/SW-BASE-TYPE/Word16"
        assert [referrer.field for referrer in record.referrers] == ["implementation_types.value_type.base"]

    def test_a_selection_excluded_base_type_reaches_the_role_too(self) -> None:
        """A declared target excluded by the selection reaches the unresolved-reference policy the same way."""
        from swcraft_tools.arxml_import.merge import narrow_to_selection
        from swcraft_tools.arxml_import.unresolved import CAUSE_SELECTION

        model = self._model(right_size=32)
        decisions = narrow_to_selection(
            decide_merges(model),
            selected=frozenset({"/Acme/Right/Types/Word16"}),
            reached=frozenset(),
        )
        group = group_named(decisions, "base_types/SW-BASE-TYPE/Word16")
        assert (group.verdict, group.primary) == ("selected", "/Acme/Right/Types/Word16")

        unresolved = UnresolvedReferences(model, decisions)
        data_types, _registry, _skips = map_data_types(model, merges=decisions, unresolved=unresolved, elements=[])

        assert ("Speed", "/Acme/Left/Types/Word16") in [(dt.name, getattr(dt, "base", None)) for dt in data_types]
        assert [(record.target, record.cause) for record in unresolved.references] == [
            ("/Acme/Left/Types/Word16", CAUSE_SELECTION)
        ]

    def test_a_target_skipped_for_its_own_defect_still_keeps_todays_chain_skip(self) -> None:
        """A declared target refused for its own defect is no unresolved cause: the value type is still skipped."""
        model = ImportModel(source_path="inline")
        # `size=None` fails the base type's own mapping, so it is declared,
        # skipped, and in no group at all.
        model.sw_base_types.append(
            SwBaseTypeInfo(
                path="/Acme/Only/Types/Word16",
                name="Word16",
                size=None,
                encoding="NONE",
                native_declaration="uint16",
                description="",
            )
        )
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Only/Impl/Speed",
                name="Speed",
                category="VALUE",
                base_type_ref="/Acme/Only/Types/Word16",
                impl_type_ref=None,
                description="",
            )
        )
        for declaration in (*model.sw_base_types, *model.impl_data_types):
            model.path_index[declaration.path] = raw_element(declaration.path)

        unresolved = UnresolvedReferences(model, decide_merges(model))
        data_types, _registry, skips = map_data_types(
            model, merges=decide_merges(model), unresolved=unresolved, elements=[]
        )

        assert [dt.name for dt in data_types] == []
        assert any("base type was skipped" in reason for reason in _skip_reasons(skips, "/Acme/Only/Impl/Speed"))
        assert unresolved.references == ()


class TestTheFixpointIsNotADeclarationLocalPass:
    """Three stacked duplicate groups, only the bottom byte-identical, all merge at the fixpoint.

    A declaration-local comparison would answer one merge and two conflicts: the reference paths differ, the elements do
    not.
    """

    @pytest.fixture(scope="class")
    @staticmethod
    def mapped():
        return map_through_interfaces(read_shape_model("three_level_fixpoint.arxml"))

    def test_all_three_groups_merge(self, mapped) -> None:
        decisions = mapped[0]

        assert {str(group.key): group.verdict for group in decisions.groups} == {
            "base_types/SW-BASE-TYPE/Byte8": MERGED,
            "implementation_types/IMPLEMENTATION-DATA-TYPE/Level": MERGED,
            "interfaces/SENDER-RECEIVER-INTERFACE/ILevel": MERGED,
        }

    def test_only_the_bottom_group_is_identical_declaration_locally(self, mapped) -> None:
        # The upper groups differ only in the text of a reference.
        model = read_shape_model("three_level_fixpoint.arxml")
        left, right = sorted(model.impl_data_types, key=lambda info: info.path)

        assert left.base_type_ref != right.base_type_ref
        assert group_named(mapped[0], "implementation_types/IMPLEMENTATION-DATA-TYPE/Level").verdict == MERGED

    def test_one_element_per_layer_comes_out(self, mapped) -> None:
        _decisions, data_types, _registry, _skips, interfaces, _iface_skips = mapped

        assert sorted(dt.name for dt in data_types) == ["Byte8", "Level"]
        assert [iface.name for iface in interfaces] == ["ILevel"]

    def test_the_value_type_rests_on_the_merged_base_type(self, mapped) -> None:
        _decisions, data_types, registry, _skips, _interfaces, _iface_skips = mapped
        level = next(dt for dt in data_types if dt.name == "Level")

        assert level.base == "Byte8"
        assert registry.resolve("/Acme/Right/Types/Byte8") == "Byte8"


class TestAGroupInAReferenceCycleIsConflicting:
    """Two groups referencing each other in a cycle are both conflicting, recorded ``cyclic``.

    Fail-closed: the standard defines no equality of definition. The type graph cannot reach this (the reader refuses a
    cyclic ``TYPE_REFERENCE`` chain); a malformed composition graph can.
    """

    @pytest.fixture(scope="class")
    @staticmethod
    def decisions():
        return decide_merges(read_shape_model("cyclic_composition_graph.arxml"))

    def test_both_groups_in_the_cycle_conflict(self, decisions) -> None:
        assert {str(group.key): group.verdict for group in decisions.groups} == {
            "compositions/COMPOSITION-SW-COMPONENT-TYPE/Lower": CONFLICTING,
            "compositions/COMPOSITION-SW-COMPONENT-TYPE/Upper": CONFLICTING,
        }

    def test_the_record_says_cyclic_rather_than_naming_a_property(self, decisions) -> None:
        for group in decisions.groups:
            assert group.cyclic is True
            assert group.difference is None
            assert group.inherited_from is None

    def test_a_composition_that_places_its_own_type_is_a_cycle_of_length_one(self) -> None:
        # The self-edge, which the group graph keeps deliberately: dropping it
        # would decide the group merged on the strength of its own verdict.
        model = ImportModel(source_path="inline")
        for tree in ("Left", "Right"):
            model.compositions.append(
                CompositionInfo(
                    path=f"/Acme/{tree}/Comps/Holder",
                    name="Holder",
                    description="",
                    ports=[],
                    prototypes=[
                        ComponentPrototypeInfo(
                            path=f"/Acme/{tree}/Comps/Holder/self",
                            name="self",
                            type_ref=f"/Acme/{tree}/Comps/Holder",
                            dest="COMPOSITION-SW-COMPONENT-TYPE",
                        )
                    ],
                    assembly_connectors=[],
                    delegation_connectors=[],
                )
            )

        decisions = decide_merges(model)

        group = group_named(decisions, "compositions/COMPOSITION-SW-COMPONENT-TYPE/Holder")
        assert (group.verdict, group.cyclic) == (CONFLICTING, True)


class TestTheContestedNameStaysClaimed:
    """A conflicting group imports nothing but still claims its name against a cross-kind declaration.

    Otherwise repairing the conflict at the source would silently rename a different element.
    """

    @staticmethod
    def _model(*, with_the_conflicting_group: bool) -> ImportModel:
        from swcraft_tools.arxml_reader import (
            AppArrayDataTypeInfo,
            AppRecordDataTypeInfo,
            RecordElementInfo,
        )

        model = ImportModel(source_path="inline")
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(
                path="/Acme/Common/AppTypes/Flag", name="Flag", compu_method_ref=None, description=""
            )
        )
        if with_the_conflicting_group:
            for tree, element in (("Left", "a"), ("Right", "b")):
                model.app_record_data_types.append(
                    AppRecordDataTypeInfo(
                        path=f"/Acme/{tree}/Records/Speed",
                        name="Speed",
                        elements=[RecordElementInfo(name=element, type_ref="/Acme/Common/AppTypes/Flag")],
                        description="",
                    )
                )
        model.app_array_data_types.append(
            AppArrayDataTypeInfo(
                path="/Acme/Common/Arrays/Speed",
                name="Speed",
                element_type_ref="/Acme/Common/AppTypes/Flag",
                max_number_of_elements=4,
                description="",
            )
        )
        return model

    def test_the_group_is_dropped(self) -> None:
        decisions, data_types, _registry, _skips = map_types_under_verdict(self._model(with_the_conflicting_group=True))

        assert group_named(decisions, "application_types/APPLICATION-RECORD-DATA-TYPE/Speed").verdict == CONFLICTING
        assert "Speed" not in {dt.name for dt in data_types}

    def test_the_cross_kind_declaration_is_renamed_identically_in_both_worlds(self) -> None:
        with_group = map_types_under_verdict(self._model(with_the_conflicting_group=True))
        without_group = map_types_under_verdict(self._model(with_the_conflicting_group=False))

        assert with_group[2].resolve("/Acme/Common/Arrays/Speed") == "Speed_app"
        assert without_group[2].resolve("/Acme/Common/Arrays/Speed") == "Speed"

    def test_the_claim_is_what_does_it_and_not_a_rename_line(self) -> None:
        # A group that imported nothing may not appear in the rename category.
        decisions, _data_types, registry, _skips = map_types_under_verdict(self._model(with_the_conflicting_group=True))

        assert "Speed" in registry.claimed_names("application_types")
        assert [line for line in registry.renames if "Arrays/Speed" in line]
        assert not [line for line in registry.renames if "Left/Records/Speed" in line]
        assert decisions.conflicting[0].paths == ("/Acme/Left/Records/Speed", "/Acme/Right/Records/Speed")


class TestTheRegistrationGuardsRowsOneToThreeApply:
    """The guards ``merge._implementation_types_that_certainly_register`` rests on, read off the modules.

    Every ``skip_log.record`` under rows 1-3's tags in the ``arxml_import`` modules is classified below; a new guard
    fails by name until classified, a removed one until its row goes.

    Does not reach: a row that stops registering a type without recording a skip (the verdict, a ``--packages``
    exclusion), and whether the predicate implements this classification
    (``test_arxml_import_merge_signatures.py::TestEveryLayerLevelKindTakesTheVerdict``).
    """

    #: ``(tag, normalized reason)`` -> how the predicate answers that guard.
    #: *refuses* = the predicate reads the same condition and answers **no**;
    #: *not certain* = it cannot read it and answers **no** for that reason,
    #: which is the fail-closed direction. A base type and an implementation
    #: type of one name are two layers and both register.
    GUARDS: dict[tuple[str, str], str] = {
        ("SW-BASE-TYPE", "missing or blank SHORT-NAME"): "refuses: a blank base-type name",
        (
            "SW-BASE-TYPE",
            "missing BASE-TYPE-SIZE, or missing/blank BASE-TYPE-ENCODING",
        ): "refuses: an absent size or a blank encoding",
        ("SW-BASE-TYPE", "BASE-TYPE-SIZE must be > 0, got {}"): "refuses: a non-positive size",
        (
            "SW-BASE-TYPE",
            "referenced base type was itself skipped",
        ): "refuses: the same four guards, asked of the base type a VALUE type names",
        ("IMPLEMENTATION-DATA-TYPE", "cyclic type reference"): "refuses: a reference cycle is never certain",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "unresolved reference {}",
        ): "refuses: the path names no declared implementation type",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "unresolved reference {} (the file declares no implementation data type at that path)",
        ): "refuses: the path names no declared implementation type (the outside-the-file half)",
        ("IMPLEMENTATION-DATA-TYPE", "missing or blank SHORT-NAME"): "refuses: a blank implementation-type name",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "VALUE category impl type has no BASE-TYPE-REF",
        ): "refuses: a VALUE type without a BASE-TYPE-REF -- the third round's own case",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "unresolved reference {} (base type)",
        ): "not certain: the importer may keep the type with the export's own path instead",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "unresolved reference {} (the file declares no base type at that path)",
        ): "not certain: the importer may keep the type with the export's own path instead (the outside-the-file half)",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "unresolved reference {} (base type was skipped)",
        ): "refuses: the base type's own guards, asked recursively",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "TYPE_REFERENCE category impl type has no IMPLEMENTATION-DATA-TYPE-REF",
        ): "refuses: a TYPE_REFERENCE without its reference",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "TYPE_REFERENCE names the SW-BASE-TYPE {}; a reference type rests on an "
            "implementation data type, never on a base type",
        ): "refuses: the reference names a declared base type",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "unresolved reference {} (base implementation type)",
        ): "refuses: the referenced implementation type's own answer, recursively",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "unsupported category '{}'",
        ): "refuses: a category outside the five mapped ones registers nothing",
        # The STRUCTURE, ARRAY and DATA_REFERENCE rows: the predicate does not
        # walk their members and answers `not certain` for all three, so each of
        # their guards is already on the fail-closed side.
        (
            "IMPLEMENTATION-DATA-TYPE",
            "<shape>",
        ): "not certain: a composite category is never answered certain (`_unsupported_shape`'s sentence)",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "{} names the SW-BASE-TYPE {}; it names an implementation data type, never a base type",
        ): "not certain: a composite category is never answered certain (a member naming a base type)",
        (
            "IMPLEMENTATION-DATA-TYPE",
            "unresolved reference {} ({})",
        ): "not certain: a composite category is never answered certain (a member that registers nothing)",
    }

    @staticmethod
    def _reason(node: ast.expr) -> str:
        """One ``skip_log.record`` reason argument as a comparable string.

        A literal as itself, an f-string with ``{}`` per expression, a call by its name, a bare local as ``<name>``; so
        a reworded guard fails and a renamed local inside an f-string does not.
        """
        if isinstance(node, ast.Constant):
            return str(node.value)
        if isinstance(node, ast.JoinedStr):
            return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            # The reader's reason factories carry the sentence as their argument
            # (`blank_short_name()` its default), so they are read through.
            if node.func.id in {"blank_short_name", "not_supported"}:
                return (
                    TestTheRegistrationGuardsRowsOneToThreeApply._reason(node.args[0])
                    if node.args
                    else "missing or blank SHORT-NAME"
                )
            return f"{node.func.id}()"
        if isinstance(node, ast.Name):
            # A sentence held in a local (`_unsupported_shape`'s answer, `shape`)
            # is read by the local's name, so renaming it fails as a reworded
            # guard does.
            return f"<{node.id}>"
        raise AssertionError(f"unrecognized skip reason expression {ast.dump(node)}")

    def test_the_guards_rows_one_to_three_apply_are_the_ones_the_predicate_reads(self) -> None:
        # Rows 1-3 are mapped across the package's modules, so every module is read.
        trees = [
            ast.parse(path.read_text(encoding="utf-8")) for path in Path(type_mappers.__file__).parent.glob("*.py")
        ]
        nodes = [node for tree in trees for node in ast.walk(tree)]
        found: set[tuple[str, str]] = set()
        # `_implementation_member` records its two refusals from its arguments,
        # so they are read at each call site instead -- the base-type sentence
        # as written there, and the unresolved-reference sentence with the
        # site's own role -- and the helper's own two `record` calls, which
        # would read as `<base_type_refusal>` and `({})`, are not counted.
        (helper,) = (
            node for node in nodes if isinstance(node, ast.FunctionDef) and node.name == "_implementation_member"
        )
        inside_helper = {id(node) for node in ast.walk(helper)}
        for node in nodes:
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == helper.name:
                role = node.args[4]
                found.add(("IMPLEMENTATION-DATA-TYPE", self._reason(node.args[5])))
                found.add(
                    (
                        "IMPLEMENTATION-DATA-TYPE",
                        f"unresolved reference {{}} ({role.value})"
                        if isinstance(role, ast.Constant)
                        else "unresolved reference {} ({})",
                    )
                )
                continue
            if id(node) in inside_helper:
                continue
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "record_chained_to":
                # A guard recorded as a chain behind the type it names (the
                # import report's chain inheritance): `record_chained_to(log,
                # declared, path, tag, reason, ...)`, read the way a `record`
                # call is, so moving a guard onto it is no escape from this test.
                tag = node.args[3]
                if isinstance(tag, ast.Constant) and tag.value in {"SW-BASE-TYPE", "IMPLEMENTATION-DATA-TYPE"}:
                    found.add((str(tag.value), self._reason(node.args[4])))
                continue
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            # `record_reason` too: `_unsupported_shape` answers a `SkipReason`,
            # recorded whole.
            if node.func.attr not in {"record", "record_reason"} or len(node.args) != 3:
                continue
            tag = node.args[1]
            if not isinstance(tag, ast.Constant) or tag.value not in {"SW-BASE-TYPE", "IMPLEMENTATION-DATA-TYPE"}:
                continue
            found.add((str(tag.value), self._reason(node.args[2])))

        assert found == set(self.GUARDS)


class TestTheOwnerScopedDuplicateRulesAreUntouched:
    """Duplicate content inside one element keeps its own skip and reason under the verdict.

    Member names, a type placed twice, port names, connector and delegation links: the verdict judges a declaration's
    identity, not these.
    """

    @staticmethod
    def _model() -> ImportModel:
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Types/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Common/Impl/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/Common/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.sr_interfaces.append(
            make_sr_interface_info("/Acme/Common/If/ILevel", "ILevel", type_ref="/Acme/Common/Impl/Level")
        )
        # A duplicate base type, so the verdict really is active.
        model.sw_base_types.append(make_base_type_info("/Acme/Left/Types/Flag", "Flag"))
        model.sw_base_types.append(make_base_type_info("/Acme/Right/Types/Flag", "Flag"))
        model.swcs.append(
            make_swc_info(
                "/Acme/Common/Components/Sensor",
                "Sensor",
                [
                    make_port_info(
                        "/Acme/Common/Components/Sensor/pLevel", "pLevel", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                    ),
                    make_port_info(
                        "/Acme/Common/Components/Sensor/pLevel2", "pLevel", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                    ),
                ],
            )
        )
        model.swcs.append(
            make_swc_info(
                "/Acme/Common/Components/Brain",
                "Brain",
                [
                    make_port_info(
                        "/Acme/Common/Components/Brain/rLevel", "rLevel", "R-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                    )
                ],
            )
        )
        model.compositions.append(
            CompositionInfo(
                path="/Acme/Common/Comps/Cluster",
                name="Cluster",
                description="",
                ports=[
                    make_port_info(
                        "/Acme/Common/Comps/Cluster/pOut", "pOut", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                    ),
                ],
                prototypes=[
                    ComponentPrototypeInfo(
                        path="/Acme/Common/Comps/Cluster/sensor",
                        name="sensor",
                        type_ref="/Acme/Common/Components/Sensor",
                        dest=APPLICATION_DEST,
                    ),
                    # A duplicate MEMBER name.
                    ComponentPrototypeInfo(
                        path="/Acme/Common/Comps/Cluster/sensor2",
                        name="sensor",
                        type_ref="/Acme/Common/Components/Brain",
                        dest=APPLICATION_DEST,
                    ),
                    ComponentPrototypeInfo(
                        path="/Acme/Common/Comps/Cluster/brain",
                        name="brain",
                        type_ref="/Acme/Common/Components/Brain",
                        dest=APPLICATION_DEST,
                    ),
                    # The SAME TYPE placed a second time.
                    ComponentPrototypeInfo(
                        path="/Acme/Common/Comps/Cluster/brainAgain",
                        name="brainAgain",
                        type_ref="/Acme/Common/Components/Brain",
                        dest=APPLICATION_DEST,
                    ),
                ],
                assembly_connectors=[
                    AssemblyConnectorInfo(
                        path="/Acme/Common/Comps/Cluster/WireA",
                        name="WireA",
                        provider=ConnectorPortRef(
                            component_ref="/Acme/Common/Comps/Cluster/sensor",
                            port_ref="/Acme/Common/Components/Sensor/pLevel",
                        ),
                        requester=ConnectorPortRef(
                            component_ref="/Acme/Common/Comps/Cluster/brain",
                            port_ref="/Acme/Common/Components/Brain/rLevel",
                        ),
                    ),
                    # The SAME LINK under a second SHORT-NAME.
                    AssemblyConnectorInfo(
                        path="/Acme/Common/Comps/Cluster/WireB",
                        name="WireB",
                        provider=ConnectorPortRef(
                            component_ref="/Acme/Common/Comps/Cluster/sensor",
                            port_ref="/Acme/Common/Components/Sensor/pLevel",
                        ),
                        requester=ConnectorPortRef(
                            component_ref="/Acme/Common/Comps/Cluster/brain",
                            port_ref="/Acme/Common/Components/Brain/rLevel",
                        ),
                    ),
                ],
                delegation_connectors=[
                    DelegationConnectorInfo(
                        path="/Acme/Common/Comps/Cluster/DelA",
                        name="DelA",
                        inner=ConnectorPortRef(
                            component_ref="/Acme/Common/Comps/Cluster/sensor",
                            port_ref="/Acme/Common/Components/Sensor/pLevel",
                        ),
                        outer_port_ref="/Acme/Common/Comps/Cluster/pOut",
                    ),
                    # The SAME DELEGATION LINK under a second SHORT-NAME.
                    DelegationConnectorInfo(
                        path="/Acme/Common/Comps/Cluster/DelB",
                        name="DelB",
                        inner=ConnectorPortRef(
                            component_ref="/Acme/Common/Comps/Cluster/sensor",
                            port_ref="/Acme/Common/Components/Sensor/pLevel",
                        ),
                        outer_port_ref="/Acme/Common/Comps/Cluster/pOut",
                    ),
                ],
            )
        )
        return model

    @pytest.fixture(scope="class")
    @staticmethod
    def outcome():
        return map_whole_chain(TestTheOwnerScopedDuplicateRulesAreUntouched._model())

    def test_the_verdict_really_is_active(self, outcome) -> None:
        assert group_named(outcome["decisions"], "base_types/SW-BASE-TYPE/Flag").verdict == MERGED

    def test_a_duplicate_port_name_keeps_its_skip_and_its_reason(self, outcome) -> None:
        assert _skip_reasons(outcome["swc_skips"], "/Acme/Common/Components/Sensor/pLevel2") == [
            "duplicate port name 'pLevel' on SWC 'Sensor'"
        ]

    def test_a_duplicate_member_name_keeps_its_skip_and_its_reason(self, outcome) -> None:
        assert _skip_reasons(outcome["composition_skips"], "/Acme/Common/Comps/Cluster/sensor2") == [
            "duplicate member name 'sensor' in composition 'Cluster'"
        ]

    def test_a_type_placed_twice_keeps_its_skip_and_its_reason(self, outcome) -> None:
        reasons = _skip_reasons(outcome["composition_skips"], "/Acme/Common/Comps/Cluster/brainAgain")

        assert len(reasons) == 1
        assert "already places type 'Brain'" in reasons[0]

    def test_a_duplicate_connector_link_keeps_its_skip_and_its_reason(self, outcome) -> None:
        reasons = _skip_reasons(outcome["composition_skips"], "/Acme/Common/Comps/Cluster/WireB")

        assert len(reasons) == 1
        assert "duplicate connector link" in reasons[0]
        assert "`rule:connector.duplicate-link`" in reasons[0]

    def test_a_duplicate_delegation_link_keeps_its_skip_and_its_reason(self, outcome) -> None:
        reasons = _skip_reasons(outcome["composition_skips"], "/Acme/Common/Comps/Cluster/DelB")

        assert len(reasons) == 1
        assert "duplicate delegation link" in reasons[0]
        assert "`rule:composition.duplicate-delegation-link`" in reasons[0]


class TestImportComponentIsUnchanged:
    """The verdict is ``import model``'s alone: ``import component`` renames where the verdict drops both.

    Does not cover the unresolved-reference half of the same guarantee.
    """

    @pytest.fixture()
    def project(self, tmp_path: Path) -> Path:
        return _init_project(tmp_path) / "swcraft.yaml"

    def test_the_model_importer_drops_both_declarations(self) -> None:
        decisions, data_types, _registry, _skips = map_types_under_verdict(
            read_shape_model("component_same_name_pair.arxml")
        )

        assert group_named(decisions, "base_types/SW-BASE-TYPE/Octet").verdict == CONFLICTING
        assert "Octet" not in {dt.name for dt in data_types}

    def test_the_component_importer_refuses_the_rename_as_it_did_before(self, project, tmp_path) -> None:
        from swcraft_tools.component_exchange import import_component
        from swcraft_tools.component_exchange.import_ import ReservedNameError

        source = tmp_path / "component.arxml"
        shutil.copyfile(shape_path("component_same_name_pair.arxml"), source)

        with pytest.raises(ReservedNameError) as excinfo:
            import_component(str(source), str(project), dry_run=True)

        # `import component` refuses a rename inside a populated project; the
        # verdict would have dropped both declarations and never asked for a
        # rename, so that it still asks is the fence.
        assert "/Acme/Right/Types/Octet -> Octet_app" in str(excinfo.value)

    def test_the_component_importer_takes_no_verdict_at_all(self, tmp_path) -> None:
        # The mapping functions default to no policy.
        model = read_arxml(str(shape_path("component_same_name_pair.arxml")))

        data_types, registry, _skips = map_data_types(model, elements=[])

        assert {dt.name for dt in data_types} >= {"Octet", "Octet_app"}
        assert registry.resolve("/Acme/Left/Types/Octet") == "Octet"
        assert registry.resolve("/Acme/Right/Types/Octet") == "Octet_app"


class TestTheMergeAndConflictReportCategories:
    """A merged and a conflicting group each get a category of one line per group: kind, name, every source path.

    A conflict line ends in one sentence per way the verdict is reached (``difference``, ``inherited_from``,
    ``cyclic``). Does not cover the unresolved category a conflict leaves (``test_arxml_import_unresolved.py``), the
    summary counts, ``--dry-run`` or the path-free rule (``test_arxml_import_report.py``).
    """

    @staticmethod
    def _section(rendered: str, heading_word: str) -> list[str]:
        """The lines of the section whose heading starts with *heading_word*."""
        lines = rendered.split("\n")
        starts = [index for index, line in enumerate(lines) if line.startswith(heading_word)]
        assert len(starts) == 1, f"expected one {heading_word!r} heading, found {len(starts)}"
        start = starts[0]
        # The next blank line or the report's end: no fixed line closes every report.
        end = lines.index("", start) if "" in lines[start:] else len(lines)
        return lines[start:end]

    @staticmethod
    def _report(tmp_path: Path, fixture: str):
        from swcraft_tools.arxml_import import run_import

        project = _init_project(tmp_path)
        return run_import(str(shape_path(fixture)), str(project / "swcraft.yaml"), dry_run=True)

    def test_a_merged_group_is_one_line_naming_every_source_path(self, tmp_path: Path) -> None:
        report = self._report(tmp_path, "identical_duplicates.arxml")

        section = self._section(report.render(), "Merged declarations")

        assert section[0].startswith("Merged declarations (2;")
        assert (
            "  - base_types/SW-BASE-TYPE/Flag declared at /Acme/Left/Types/Flag, "
            "/Acme/Right/Types/Flag -- kept as one element"
        ) in section

    def test_a_description_the_merged_element_did_not_carry_is_named_with_its_path(self, tmp_path: Path) -> None:
        report = self._report(tmp_path, "identical_duplicates.arxml")

        section = self._section(report.render(), "Merged declarations")
        dropped = [line for line in section if "description not carried" in line]

        assert len(dropped) == 1
        assert dropped[0].startswith("      description not carried, from /Acme/Right/Interfaces/ILevel: ")
        assert dropped[0].endswith("deliberately different).")

    def test_a_conflict_of_its_own_names_the_property_the_declarations_differ_in(self, tmp_path: Path) -> None:
        report = self._report(tmp_path, "transitive_conflict.arxml")

        section = self._section(report.render(), "Conflicting declarations")

        assert section[0].startswith("Conflicting declarations (2;")
        assert (
            "  - base_types/SW-BASE-TYPE/Word16 declared at /Acme/Left/Types/Word16, "
            "/Acme/Right/Types/Word16 -- not imported: the declarations differ in BASE-TYPE-SIZE"
        ) in section

    def test_an_inherited_conflict_names_the_group_it_inherits_from(self, tmp_path: Path) -> None:
        report = self._report(tmp_path, "transitive_conflict.arxml")

        section = self._section(report.render(), "Conflicting declarations")
        line = next(line for line in section if "/Distance " in line)

        assert line == (
            "  - implementation_types/IMPLEMENTATION-DATA-TYPE/Distance declared at /Acme/Left/Types/Distance, "
            "/Acme/Right/Types/Distance -- not imported: it references base_types/SW-BASE-TYPE/Word16, "
            "which is itself declared more than once with different definitions"
        )
        # The difference is in the group it inherits from, not in this one.
        assert "differ in" not in line

    def test_a_cyclic_group_says_so_rather_than_naming_a_property(self, tmp_path: Path) -> None:
        import dataclasses

        decisions = decide_merges(read_shape_model("cyclic_composition_graph.arxml"))
        # The cyclic fixture has no root composition, so `run_import` refuses it
        # before any report exists; the renderer is asked directly.
        report = dataclasses.replace(
            self._report(tmp_path, "identical_duplicates.arxml"),
            merged_groups=[],
            conflicting_groups=list(decisions.conflicting),
        )

        section = self._section(report.render(), "Conflicting declarations")

        assert len(section) == 3
        for line in section[1:]:
            assert line.endswith("-- not imported: the verdict depends on itself through a reference cycle")

    def test_neither_category_is_rendered_when_the_export_declares_every_name_once(self, tmp_path: Path) -> None:
        report = self._report(tmp_path, "unresolved_reference_roles.arxml")

        rendered = report.render()

        assert (report.merged_groups, report.conflicting_groups) == ([], [])
        assert "Merged declarations" not in rendered
        assert "Conflicting declarations" not in rendered


class TestTheVerdictsCrossKindAndRootConsequences:
    """What the verdict costs the mapping layer **outside** the group's own layer."""

    @staticmethod
    def _component_group_beside_a_composition_of_that_name(composition_path: str = "/Acme/Comps/Sensor") -> ImportModel:
        """Two differing components named ``Sensor``, and a composition of that name placed by a root."""
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Types/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Common/Impl/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/Common/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.sr_interfaces.append(
            make_sr_interface_info("/Acme/Common/If/ILevel", "ILevel", type_ref="/Acme/Common/Impl/Level")
        )
        model.swcs.append(
            make_swc_info(
                "/Acme/Left/Components/Sensor",
                "Sensor",
                [
                    make_port_info(
                        "/Acme/Left/Components/Sensor/pLevel", "pLevel", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                    )
                ],
            )
        )
        model.swcs.append(make_swc_info("/Acme/Right/Components/Sensor", "Sensor", []))
        model.compositions.append(
            CompositionInfo(
                path=composition_path,
                name="Sensor",
                description="",
                ports=[],
                prototypes=[],
                assembly_connectors=[],
                delegation_connectors=[],
            )
        )
        root_composition_over(model, composition_path)
        return model

    @staticmethod
    def _same_package_skip(outcome: dict, path: str) -> tuple[SkipCategory, StandardRule | None]:
        (entry,) = [entry for entry in outcome["composition_skips"] if entry.path == path]
        assert entry.reason.startswith("duplicate component-type name 'Sensor'")
        return entry.category, entry.rule

    def test_a_conflicting_component_group_claims_its_name_only_in_its_own_packages(self) -> None:
        """A conflicting component group refuses no composition of that name declared in another package.

        The composition shares no name space with any of the group's declarations, so the import is the one a
        repaired export would give.
        """
        outcome = map_whole_chain(self._component_group_beside_a_composition_of_that_name())

        assert group_named(outcome["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/Sensor").verdict == CONFLICTING
        assert [imported.swc.name for imported in outcome["swcs"]] == []
        assert [c.name for c in outcome["mapped"].compositions] == ["Sensor", "Root"]
        assert [entry.reason for entry in outcome["composition_skips"] if entry.path == "/Acme/Comps/Sensor"] == []

    def test_a_composition_at_the_primary_of_a_merged_component_group_is_the_files_defect(self) -> None:
        """The mapped declaration's package is the composition's: one name space, ``[constr_2508]``."""
        path = "/Acme/Left/Components/Sensor"
        model = self._component_group_beside_a_composition_of_that_name(path)
        model.swcs[1] = make_swc_info(
            "/Acme/Right/Components/Sensor",
            "Sensor",
            [
                make_port_info(
                    "/Acme/Right/Components/Sensor/pLevel", "pLevel", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                )
            ],
        )

        outcome = map_whole_chain(model)

        group = group_named(outcome["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/Sensor")
        assert group.verdict == MERGED and [imported.path for imported in outcome["swcs"]] == [path]
        assert self._same_package_skip(outcome, path) == (SkipCategory.EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)
        assert [c.name for c in outcome["mapped"].compositions] == ["Root"]

    def test_the_composition_is_kept_in_both_worlds(self) -> None:
        """With identical components merged, the composition of that name in another package is kept the same way."""
        model = self._component_group_beside_a_composition_of_that_name()
        model.swcs[1] = make_swc_info(
            "/Acme/Right/Components/Sensor",
            "Sensor",
            [
                make_port_info(
                    "/Acme/Right/Components/Sensor/pLevel", "pLevel", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                )
            ],
        )

        outcome = map_whole_chain(model)

        assert group_named(outcome["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/Sensor").verdict == MERGED
        assert [imported.swc.name for imported in outcome["swcs"]] == ["Sensor"]
        assert [c.name for c in outcome["mapped"].compositions] == ["Sensor", "Root"]

    def test_a_merged_root_pair_is_one_root_and_not_a_refused_import(self) -> None:
        """``derive_root`` reads the verdict, not the raw declarations.

        Guards a defect where a merged pair of top compositions read as two roots and aborted the import.
        """
        from swcraft_tools.arxml_import.connectors import derive_root

        model = ImportModel(source_path="inline")
        for tree in ("Left", "Right"):
            model.compositions.append(
                CompositionInfo(
                    path=f"/Acme/{tree}/Top",
                    name="Top",
                    description="",
                    ports=[],
                    prototypes=[],
                    assembly_connectors=[],
                    delegation_connectors=[],
                )
            )
        decisions = decide_merges(model)

        assert group_named(decisions, "compositions/COMPOSITION-SW-COMPONENT-TYPE/Top").verdict == MERGED
        assert derive_root(model, decisions).path == "/Acme/Left/Top"
        # With no verdict -- ``import component``'s value -- two roots are refused.
        with pytest.raises(ValueError, match="no single root composition"):
            derive_root(model)

    def test_a_conflicting_root_pair_is_refused_naming_the_verdict(self) -> None:
        """A conflicting root pair imports nothing, so the import is refused for having no root."""
        from swcraft_tools.arxml_import.connectors import derive_root

        model = ImportModel(source_path="inline")
        model.compositions.append(
            CompositionInfo(
                path="/Acme/Left/Top",
                name="Top",
                description="",
                ports=[],
                prototypes=[
                    ComponentPrototypeInfo(
                        path="/Acme/Left/Top/part", name="part", type_ref="/Acme/Absent", dest=APPLICATION_DEST
                    )
                ],
                assembly_connectors=[],
                delegation_connectors=[],
            )
        )
        model.compositions.append(
            CompositionInfo(
                path="/Acme/Right/Top",
                name="Top",
                description="",
                ports=[],
                prototypes=[],
                assembly_connectors=[],
                delegation_connectors=[],
            )
        )
        decisions = decide_merges(model)

        assert group_named(decisions, "compositions/COMPOSITION-SW-COMPONENT-TYPE/Top").verdict == CONFLICTING
        with pytest.raises(ValueError, match="no root composition"):
            derive_root(model, decisions)

    def test_two_connectors_of_one_name_in_two_compositions_are_both_dropped(self) -> None:
        """A decided loss: two compositions' connectors of one name conflict on ``composition``.

        The ``connectors/`` layer is flat while a connector's name is composition-scoped; *first wins* would be silent.
        """
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Types/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Common/Impl/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/Common/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.sr_interfaces.append(
            make_sr_interface_info("/Acme/Common/If/ILevel", "ILevel", type_ref="/Acme/Common/Impl/Level")
        )
        model.swcs.append(
            make_swc_info(
                "/Acme/Common/Components/Producer",
                "Producer",
                [
                    make_port_info(
                        "/Acme/Common/Components/Producer/pLevel",
                        "pLevel",
                        "P-PORT-PROTOTYPE",
                        "/Acme/Common/If/ILevel",
                    )
                ],
            )
        )
        model.swcs.append(
            make_swc_info(
                "/Acme/Common/Components/Consumer",
                "Consumer",
                [
                    make_port_info(
                        "/Acme/Common/Components/Consumer/rLevel",
                        "rLevel",
                        "R-PORT-PROTOTYPE",
                        "/Acme/Common/If/ILevel",
                    )
                ],
            )
        )
        for owner in ("Alpha", "Beta"):
            model.compositions.append(
                CompositionInfo(
                    path=f"/Acme/Comps/{owner}",
                    name=owner,
                    description="",
                    ports=[],
                    prototypes=[
                        ComponentPrototypeInfo(
                            path=f"/Acme/Comps/{owner}/producer",
                            name="producer",
                            type_ref="/Acme/Common/Components/Producer",
                            dest=APPLICATION_DEST,
                        ),
                        ComponentPrototypeInfo(
                            path=f"/Acme/Comps/{owner}/consumer",
                            name="consumer",
                            type_ref="/Acme/Common/Components/Consumer",
                            dest=APPLICATION_DEST,
                        ),
                    ],
                    assembly_connectors=[
                        AssemblyConnectorInfo(
                            path=f"/Acme/Comps/{owner}/Wire",
                            name="Wire",
                            provider=ConnectorPortRef(
                                component_ref=f"/Acme/Comps/{owner}/producer",
                                port_ref="/Acme/Common/Components/Producer/pLevel",
                            ),
                            requester=ConnectorPortRef(
                                component_ref=f"/Acme/Comps/{owner}/consumer",
                                port_ref="/Acme/Common/Components/Consumer/rLevel",
                            ),
                        )
                    ],
                    delegation_connectors=[],
                )
            )
        root_composition_over(model, "/Acme/Comps/Alpha", "/Acme/Comps/Beta")

        outcome = map_whole_chain(model)
        group = group_named(outcome["decisions"], "connectors/ASSEMBLY-SW-CONNECTOR/Wire")

        assert (group.verdict, group.difference) == (CONFLICTING, "composition")
        assert [c.name for c in outcome["mapped"].connectors] == []
        # The loss is the conflict record's, not a duplicate-name skip's.
        assert [
            entry.reason for entry in outcome["composition_skips"] if "duplicate connector name" in entry.reason
        ] == []

    def test_an_excluded_member_binds_no_port_to_the_kept_twin(self) -> None:
        """A ``--packages``-excluded member records no alias, so a port naming it binds to nothing.

        Guards a defect where ``build_interface_path_index`` bound the port to the kept twin.
        """
        from swcraft_tools.arxml_import.merge import narrow_to_selection
        from swcraft_tools.arxml_import.unresolved import CAUSE_SELECTION

        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/App/Types/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/App/Impl/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/App/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.sr_interfaces.append(
            make_sr_interface_info("/Acme/TreeA/If/ISig", "ISig", element="alpha", type_ref="/Acme/App/Impl/Level")
        )
        model.sr_interfaces.append(
            make_sr_interface_info("/Acme/TreeB/If/ISig", "ISig", element="beta", type_ref="/Acme/App/Impl/Level")
        )
        model.swcs.append(
            make_swc_info(
                "/Acme/App/Components/Ctrl",
                "Ctrl",
                [make_port_info("/Acme/App/Components/Ctrl/rSig", "rSig", "R-PORT-PROTOTYPE", "/Acme/TreeB/If/ISig")],
            )
        )
        # `UnresolvedReferences` asks the path index whether the export declares
        # the target; without it the cause would be `absent`, not the selection.
        for declaration in (*model.sr_interfaces, *model.swcs):
            model.path_index[declaration.path] = raw_element(declaration.path)

        decisions = narrow_to_selection(
            decide_merges(model),
            selected=frozenset({"/Acme/TreeA/If/ISig", "/Acme/App/Components/Ctrl"}),
            reached=frozenset(),
        )
        group = group_named(decisions, "interfaces/SENDER-RECEIVER-INTERFACE/ISig")
        assert (group.verdict, group.primary) == ("selected", "/Acme/TreeA/If/ISig")

        forms: list = []
        data_types, registry, _ = map_data_types(model, merges=decisions, elements=forms)
        interfaces, iface_skips = map_interfaces(
            ExportDecisions(model, merges=decisions), registry, data_types, elements=forms
        )
        assert [(iface.name, [element.name for element in iface.data_elements]) for iface in interfaces] == [
            ("ISig", ["alpha"])
        ]

        unresolved = UnresolvedReferences(model, decisions)
        swcs, _ = map_swcs(
            ExportDecisions(model, merges=decisions, unresolved=unresolved),
            MappedInterfaces(interfaces, iface_skips),
            port_inits={},
            variable_types={},
        )

        # Kept with the export's own path, not bound to TreeA's `ISig`.
        assert [(port.name, port.interface) for port in swcs[0].swc.ports] == [("rSig", "/Acme/TreeB/If/ISig")]
        assert [(record.target, record.cause) for record in unresolved.references] == [
            ("/Acme/TreeB/If/ISig", CAUSE_SELECTION)
        ]

    def test_a_merged_group_whose_primary_was_skipped_binds_no_port_either(self) -> None:
        """An ``ALIAS`` member binds a port only while its group's primary was mapped.

        Guards a silent cross-kind binding onto a same-name sender-receiver interface; ``merges=None`` is the oracle.
        """
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/App/Types/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/App/Impl/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/App/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.sr_interfaces.append(
            make_sr_interface_info("/Acme/App/If/IX", "IX", element="alpha", type_ref="/Acme/App/Impl/Level")
        )
        for tree in ("TreeA", "TreeB"):
            model.cs_interfaces.append(
                CSInterfaceInfo(
                    path=f"/Acme/{tree}/If/IX",
                    name="IX",
                    description="",
                    operations=[
                        CSOperationInfo(
                            name="compute",
                            arguments=[CSArgumentInfo(name="request", type_ref="/Acme/App/Impl/Level", direction="IN")],
                        )
                    ],
                )
            )
        model.swcs.append(
            make_swc_info(
                "/Acme/App/Components/Ctrl",
                "Ctrl",
                [make_port_info("/Acme/App/Components/Ctrl/rX", "rX", "R-PORT-PROTOTYPE", "/Acme/TreeB/If/IX")],
            )
        )

        decisions = decide_merges(model)
        group = group_named(decisions, "interfaces/CLIENT-SERVER-INTERFACE/IX")
        assert (group.verdict, group.primary) == (MERGED, "/Acme/TreeA/If/IX")

        forms: list = []
        data_types, registry, _ = map_data_types(model, merges=decisions, elements=forms)
        interfaces, iface_skips = map_interfaces(
            ExportDecisions(model, merges=decisions), registry, data_types, elements=forms
        )
        assert [(iface.name, iface.kind) for iface in interfaces] == [("IX", "sender_receiver")]
        assert any(
            "duplicate interface name 'IX'" in reason for reason in _skip_reasons(iface_skips, "/Acme/TreeA/If/IX")
        )

        swcs, swc_skips = map_swcs(
            ExportDecisions(model, merges=decisions),
            MappedInterfaces(interfaces, iface_skips),
            port_inits={},
            variable_types={},
        )

        assert [port.name for port in swcs[0].swc.ports] == []
        assert any(
            "unresolved reference /Acme/TreeB/If/IX" in reason
            for reason in _skip_reasons(swc_skips, "/Acme/App/Components/Ctrl/rX")
        )

        # The oracle: `merges=None` answers the same.
        bare_types, bare_registry, _ = map_data_types(model, elements=forms)
        bare_interfaces, bare_iface_skips = map_interfaces(
            ExportDecisions(model), bare_registry, bare_types, elements=forms
        )
        bare_swcs, _ = map_swcs(
            ExportDecisions(model),
            MappedInterfaces(bare_interfaces, bare_iface_skips),
            port_inits={},
            variable_types={},
        )
        assert [port.name for port in bare_swcs[0].swc.ports] == []


class TestAContestedNameAlreadyTakenClaimsTheReplacement:
    """``PathRegistry.claim``'s collision branch: a taken contested name claims the replacement it would have had.

    Getting it wrong shifts every later cross-kind declaration one suffix.
    """

    @staticmethod
    def _model(*, with_the_conflicting_group: bool) -> ImportModel:
        from swcraft_tools.arxml_reader import (
            AppArrayDataTypeInfo,
            AppRecordDataTypeInfo,
            RecordElementInfo,
        )

        model = ImportModel(source_path="inline")
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(
                path="/Acme/Common/AppTypes/Speed", name="Speed", compu_method_ref=None, description=""
            )
        )
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(
                path="/Acme/Common/AppTypes/Level", name="Level", compu_method_ref=None, description=""
            )
        )
        if with_the_conflicting_group:
            for tree, element in (("Left", "a"), ("Right", "b")):
                model.app_record_data_types.append(
                    AppRecordDataTypeInfo(
                        path=f"/Acme/{tree}/Records/Speed",
                        name="Speed",
                        elements=[RecordElementInfo(name=element, type_ref="/Acme/Common/AppTypes/Level")],
                        description="",
                    )
                )
        model.app_array_data_types.append(
            AppArrayDataTypeInfo(
                path="/Acme/Common/Arrays/Speed",
                name="Speed",
                element_type_ref="/Acme/Common/AppTypes/Level",
                max_number_of_elements=4,
                description="",
            )
        )
        return model

    def test_the_claim_consumes_the_replacement_the_group_would_have_taken(self) -> None:
        decisions, _data_types, registry, _skips = map_types_under_verdict(self._model(with_the_conflicting_group=True))

        assert group_named(decisions, "application_types/APPLICATION-RECORD-DATA-TYPE/Speed").verdict == CONFLICTING
        # The group holds the first free suffix although nothing was imported under it.
        assert "Speed_app" in registry.claimed_names("application_types")

    def test_the_later_cross_kind_declaration_lands_one_candidate_beyond(self) -> None:
        with_group = map_types_under_verdict(self._model(with_the_conflicting_group=True))
        without_group = map_types_under_verdict(self._model(with_the_conflicting_group=False))

        assert with_group[2].resolve("/Acme/Common/Arrays/Speed") == "Speed_app_arrays"
        assert without_group[2].resolve("/Acme/Common/Arrays/Speed") == "Speed_app"
        # Repairing the record conflict moves the array's name and nothing else.
        assert with_group[2].resolve("/Acme/Common/AppTypes/Speed") == "Speed"
        assert without_group[2].resolve("/Acme/Common/AppTypes/Speed") == "Speed"


class TestABaseTypeAndASameNameImplementationTypeAreTwoLayers:
    """A same-name ``SW-BASE-TYPE`` and ``IMPLEMENTATION-DATA-TYPE`` are two layers.

    Nothing is refused, and a conflicting base-type group claims the name in ``base_types`` alone.
    """

    @staticmethod
    def _model(*, with_the_conflicting_group: bool) -> ImportModel:
        model = ImportModel(source_path="inline")
        if with_the_conflicting_group:
            model.sw_base_types.append(make_base_type_info("/Acme/Left/Types/Speed", "Speed", size=8))
            model.sw_base_types.append(make_base_type_info("/Acme/Right/Types/Speed", "Speed", size=16))
        else:
            model.sw_base_types.append(make_base_type_info("/Acme/Left/Types/Speed", "Speed", size=8))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Common/Impl/Speed",
                name="Speed",
                category="VALUE",
                base_type_ref="/Acme/Left/Types/Speed",
                impl_type_ref=None,
                description="",
            )
        )
        return model

    def test_the_group_claims_the_name_in_the_base_layer_alone(self) -> None:
        decisions, data_types, registry, skips = map_types_under_verdict(self._model(with_the_conflicting_group=True))

        assert group_named(decisions, "base_types/SW-BASE-TYPE/Speed").verdict == CONFLICTING
        assert [dt.name for dt in data_types] == []
        assert registry.claimed_names("base_types") == {"Speed"}
        assert registry.claimed_names("implementation_types") == frozenset()
        # Dropped only with its base type: no same-name refusal is recorded.
        assert [(entry.path, entry.reason) for entry in skips] == [
            ("/Acme/Common/Impl/Speed", "unresolved reference /Acme/Left/Types/Speed (base type was skipped)")
        ]

    def test_the_pair_alone_is_two_elements_under_one_name(self) -> None:
        """With no group, both are imported under the declared name, the value type resting on the base type."""
        _decisions, data_types, registry, skips = map_types_under_verdict(self._model(with_the_conflicting_group=False))

        assert [(dt.kind, dt.name) for dt in data_types] == [("base_type", "Speed"), ("value_type", "Speed")]
        assert data_types[1].base == "Speed"
        assert registry.claimed_names("base_types") == {"Speed"}
        assert registry.claimed_names("implementation_types") == {"Speed"}
        assert list(skips) == []
        assert registry.renames == []


class TestTheComparisonsFailClosedFallbacks:
    """Four fail-closed branches of ``_signature``'s helpers, each a stated decision."""

    @staticmethod
    def _interfaces_with_inits(left_ref: str | None, right_ref: str | None) -> ImportModel:
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Types/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Common/Impl/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/Common/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        for tree, ref in (("Left", left_ref), ("Right", right_ref)):
            model.sr_interfaces.append(
                SRInterfaceInfo(
                    path=f"/Acme/{tree}/If/ILevel",
                    name="ILevel",
                    description="",
                    data_elements=[SRDataElementInfo(name="value", type_ref="/Acme/Common/Impl/Level", init_ref=ref)],
                )
            )
        return model

    @staticmethod
    def _constant(path: str, value, unreadable: str | None = None):
        return ConstantSpecInfo(
            path=path,
            name=path.rsplit("/", 1)[-1],
            value=None if value is None else ConstantScalar(value),
            unreadable_reason=unreadable,
        )

    def test_two_interfaces_differing_only_in_an_init_value_conflict(self) -> None:
        """Two interfaces differing only in an init value conflict: the constant is compared by value, not reference."""
        model = self._interfaces_with_inits("/Acme/Left/Consts/Zero", "/Acme/Right/Consts/Zero")
        model.constant_specs.append(self._constant("/Acme/Left/Consts/Zero", 0))
        model.constant_specs.append(self._constant("/Acme/Right/Consts/Zero", 7))

        group = group_named(decide_merges(model), "interfaces/SENDER-RECEIVER-INTERFACE/ILevel")

        assert (group.verdict, group.difference) == (CONFLICTING, "DATA-ELEMENTS")

    def test_two_interfaces_whose_two_constants_carry_one_value_merge(self) -> None:
        model = self._interfaces_with_inits("/Acme/Left/Consts/Zero", "/Acme/Right/Consts/Zero")
        model.constant_specs.append(self._constant("/Acme/Left/Consts/Zero", 0))
        model.constant_specs.append(self._constant("/Acme/Right/Consts/Zero", 0))

        assert group_named(decide_merges(model), "interfaces/SENDER-RECEIVER-INTERFACE/ILevel").verdict == MERGED

    def test_a_constant_the_file_does_not_declare_falls_back_to_its_own_token(self) -> None:
        """Two undeclared constants at two paths are two tokens, so the pair conflicts."""
        model = self._interfaces_with_inits("/Acme/Left/Consts/Zero", "/Acme/Right/Consts/Zero")

        group = group_named(decide_merges(model), "interfaces/SENDER-RECEIVER-INTERFACE/ILevel")

        assert (group.verdict, group.difference) == (CONFLICTING, "DATA-ELEMENTS")

    def test_a_constant_the_reader_could_not_read_carries_its_reason_into_the_comparison(self) -> None:
        model = self._interfaces_with_inits("/Acme/Common/Consts/Zero", "/Acme/Common/Consts/Zero")
        model.constant_specs.append(self._constant("/Acme/Common/Consts/Zero", None, "unsupported value shape"))

        # One constant, one token: the fallback refuses to assume a value, not a
        # pair naming the same unreadable constant.
        assert group_named(decide_merges(model), "interfaces/SENDER-RECEIVER-INTERFACE/ILevel").verdict == MERGED

    def test_an_application_primitive_whose_compu_method_is_not_declared_conflicts(self) -> None:
        """``_enum_signature`` refuses a pair whose backing method cannot be resolved."""
        model = ImportModel(source_path="inline")
        for tree in ("Left", "Right"):
            model.app_primitive_data_types.append(
                AppPrimitiveDataTypeInfo(
                    path=f"/Acme/{tree}/Types/Mode",
                    name="Mode",
                    compu_method_ref=f"/Acme/{tree}/Compu/ModeMethod",
                    description="",
                )
            )

        group = group_named(decide_merges(model), "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Mode")

        assert (group.verdict, group.difference) == (CONFLICTING, "COMPU-METHOD")

    def test_a_blank_short_name_is_not_a_declaration_of_a_name(self) -> None:
        """Two blanks are not a group: that would refuse two elements over a defect each already has."""
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Left/Types/", "", size=8))
        model.sw_base_types.append(make_base_type_info("/Acme/Right/Types/", "  ", size=16))

        assert decide_merges(model).groups == ()

    def test_a_reference_to_nothing_is_compared_as_the_export_spelled_it(self) -> None:
        """An absent target is compared by its own path: two absent targets conflict, one shared merges."""
        model = ImportModel(source_path="inline")
        for tree, target in (("Left", "/Vendor/A"), ("Right", "/Vendor/B")):
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=f"/Acme/{tree}/Impl/Level",
                    name="Level",
                    category="TYPE_REFERENCE",
                    base_type_ref=None,
                    impl_type_ref=target,
                    description="",
                )
            )

        differing = group_named(decide_merges(model), "implementation_types/IMPLEMENTATION-DATA-TYPE/Level")
        assert (differing.verdict, differing.difference) == (CONFLICTING, "IMPLEMENTATION-DATA-TYPE-REF")

        model.impl_data_types[1] = ImplDataTypeInfo(
            path="/Acme/Right/Impl/Level",
            name="Level",
            category="TYPE_REFERENCE",
            base_type_ref=None,
            impl_type_ref="/Vendor/A",
            description="",
        )
        assert (
            group_named(decide_merges(model), "implementation_types/IMPLEMENTATION-DATA-TYPE/Level").verdict == MERGED
        )
