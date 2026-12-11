"""Each declaration kind's comparison signature: what two declarations of one name differ in (``merge_verdict.py``)."""

from __future__ import annotations

from pathlib import Path

import pytest
from arxml_import_shapes_support import read_shape_model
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
from swcraft_tools.arxml_import import (
    ExportDecisions,
    map_data_types,
    map_interfaces,
)
from swcraft_tools.arxml_import.merge import CONFLICTING, MERGED
from swcraft_tools.arxml_import.merge_verdict import decide_merges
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
    DataTypeMapInfo,
    DataTypeMappingSetInfo,
    DisabledModeInfo,
    ImplDataTypeInfo,
    ImportModel,
    SkipCategory,
    SRDataElementInfo,
    SRInterfaceInfo,
    SwBaseTypeInfo,
    SwcEventInfo,
    SwcInfo,
    SwcRunnableInfo,
    ValueForm,
    read_arxml,
)


class TestEveryLayerLevelKindTakesTheVerdict:
    """The verdict reaches every layer-level kind the importer maps, and no *first wins* skip line remains."""

    @staticmethod
    def _interface_pair(*, differing: bool) -> ImportModel:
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
            make_sr_interface_info("/Acme/Left/If/ILevel", "ILevel", type_ref="/Acme/Common/Impl/Level")
        )
        model.sr_interfaces.append(
            make_sr_interface_info(
                "/Acme/Right/If/ILevel",
                "ILevel",
                element="other" if differing else "value",
                type_ref="/Acme/Common/Impl/Level",
            )
        )
        return model

    @staticmethod
    def _client_server_pair(*, differing: bool) -> ImportModel:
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
        for tree, direction in (("Left", "IN"), ("Right", "OUT" if differing else "IN")):
            model.cs_interfaces.append(
                CSInterfaceInfo(
                    path=f"/Acme/{tree}/If/ICalc",
                    name="ICalc",
                    description="",
                    operations=[
                        CSOperationInfo(
                            name="Compute",
                            arguments=[
                                CSArgumentInfo(
                                    name="value",
                                    type_ref="/Acme/Common/Impl/Level",
                                    direction=direction,
                                )
                            ],
                        )
                    ],
                )
            )
        return model

    @staticmethod
    def _component_pair(*, differing: bool) -> ImportModel:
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
        for tree, kind in (
            ("Left", "P-PORT-PROTOTYPE"),
            ("Right", "R-PORT-PROTOTYPE" if differing else "P-PORT-PROTOTYPE"),
        ):
            model.swcs.append(
                make_swc_info(
                    f"/Acme/{tree}/Components/Sensor",
                    "Sensor",
                    [
                        make_port_info(
                            f"/Acme/{tree}/Components/Sensor/pLevel", "pLevel", kind, "/Acme/Common/If/ILevel"
                        )
                    ],
                )
            )
        return model

    @staticmethod
    def _composition_pair(*, differing: bool) -> ImportModel:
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
                "/Acme/Common/Components/Sensor",
                "Sensor",
                [
                    make_port_info(
                        "/Acme/Common/Components/Sensor/pLevel", "pLevel", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                    )
                ],
            )
        )
        model.swcs.append(
            make_swc_info(
                "/Acme/Common/Components/Other",
                "Other",
                [
                    make_port_info(
                        "/Acme/Common/Components/Other/pLevel", "pLevel", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                    )
                ],
            )
        )
        for tree, member_type in (("Left", "Sensor"), ("Right", "Other" if differing else "Sensor")):
            model.compositions.append(
                CompositionInfo(
                    path=f"/Acme/{tree}/Comps/Cluster",
                    name="Cluster",
                    description="",
                    ports=[],
                    prototypes=[
                        ComponentPrototypeInfo(
                            path=f"/Acme/{tree}/Comps/Cluster/part",
                            name="part",
                            type_ref=f"/Acme/Common/Components/{member_type}",
                            dest=APPLICATION_DEST,
                        )
                    ],
                    assembly_connectors=[],
                    delegation_connectors=[],
                )
            )
        root_composition_over(model, "/Acme/Left/Comps/Cluster", "/Acme/Right/Comps/Cluster")
        return model

    @staticmethod
    def _connector_pair(*, differing: bool) -> ImportModel:
        """Two same-name assembly connectors, one per copy of a duplicated composition.

        *differing* wires another requester in the second copy, so the connector and composition groups conflict.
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
                "/Acme/Common/Components/Sensor",
                "Sensor",
                [
                    make_port_info(
                        "/Acme/Common/Components/Sensor/pLevel", "pLevel", "P-PORT-PROTOTYPE", "/Acme/Common/If/ILevel"
                    )
                ],
            )
        )
        for consumer in ("Brain", "Spare"):
            model.swcs.append(
                make_swc_info(
                    f"/Acme/Common/Components/{consumer}",
                    consumer,
                    [
                        make_port_info(
                            f"/Acme/Common/Components/{consumer}/rLevel",
                            "rLevel",
                            "R-PORT-PROTOTYPE",
                            "/Acme/Common/If/ILevel",
                        )
                    ],
                )
            )
        for tree, consumer in (("Left", "Brain"), ("Right", "Spare" if differing else "Brain")):
            model.compositions.append(
                CompositionInfo(
                    path=f"/Acme/{tree}/Comps/Cluster",
                    name="Cluster",
                    description="",
                    ports=[],
                    prototypes=[
                        ComponentPrototypeInfo(
                            path=f"/Acme/{tree}/Comps/Cluster/sensor",
                            name="sensor",
                            type_ref="/Acme/Common/Components/Sensor",
                            dest=APPLICATION_DEST,
                        ),
                        ComponentPrototypeInfo(
                            path=f"/Acme/{tree}/Comps/Cluster/consumer",
                            name="consumer",
                            type_ref=f"/Acme/Common/Components/{consumer}",
                            dest=APPLICATION_DEST,
                        ),
                    ],
                    assembly_connectors=[
                        AssemblyConnectorInfo(
                            path=f"/Acme/{tree}/Comps/Cluster/Wire",
                            name="Wire",
                            provider=ConnectorPortRef(
                                component_ref=f"/Acme/{tree}/Comps/Cluster/sensor",
                                port_ref="/Acme/Common/Components/Sensor/pLevel",
                            ),
                            requester=ConnectorPortRef(
                                component_ref=f"/Acme/{tree}/Comps/Cluster/consumer",
                                port_ref=f"/Acme/Common/Components/{consumer}/rLevel",
                            ),
                        )
                    ],
                    delegation_connectors=[],
                )
            )
        root_composition_over(model, "/Acme/Left/Comps/Cluster", "/Acme/Right/Comps/Cluster")
        return model

    @pytest.mark.parametrize(
        ("field", "left", "right", "expected"),
        [
            ("byte_order", "MOST-SIGNIFICANT-BYTE-FIRST", "MOST-SIGNIFICANT-BYTE-LAST", "BYTE-ORDER"),
            ("mem_alignment", "8", "16", "MEM-ALIGNMENT"),
            ("category", "FIXED_LENGTH", "VARIABLE_LENGTH", "CATEGORY"),
        ],
    )
    def test_a_base_type_pairs_three_comparison_only_properties_are_consulted(
        self, field: str, left: str, right: str, expected: str
    ) -> None:
        """A base type's three comparison-only properties decide the verdict.

        Guards a wrong merge of base types differing only in byte order or alignment.
        """
        model = ImportModel(source_path="inline")
        for tree, value in (("Left", left), ("Right", right)):
            base = make_base_type_info(f"/Acme/{tree}/Types/Word", "Word")
            setattr(base, field, value)
            model.sw_base_types.append(base)

        group = group_named(decide_merges(model), "base_types/SW-BASE-TYPE/Word")

        assert (group.verdict, group.difference) == (CONFLICTING, expected)

    def test_an_implementation_pair_of_two_categories_is_one_group_whose_category_conflicts(self) -> None:
        """``value_type`` and ``reference_type`` share one ARXML tag: one group whose ``CATEGORY`` conflicts."""
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Types/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Left/Impl/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/Common/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Right/Impl/Level",
                name="Level",
                category="TYPE_REFERENCE",
                base_type_ref=None,
                impl_type_ref="/Acme/Left/Impl/Level",
                description="",
            )
        )

        decisions = decide_merges(model)
        group = group_named(decisions, "implementation_types/IMPLEMENTATION-DATA-TYPE/Level")

        assert (group.verdict, group.difference) == (CONFLICTING, "CATEGORY")
        assert group.paths == ("/Acme/Left/Impl/Level", "/Acme/Right/Impl/Level")

    def test_a_non_twin_mapping_entry_now_tells_the_SETS_apart_and_not_the_primitives(self) -> None:
        """Two mapping sets binding one name to different types conflict; the primitives merge.

        Guards a silent retyping of one tree's interfaces onto the other tree's type.
        """
        model = ImportModel(source_path="inline")
        for tree, size in (("Left", 8), ("Right", 32)):
            model.sw_base_types.append(make_base_type_info(f"/Acme/{tree}/Types/Word", f"Word{size}", size=size))
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=f"/Acme/{tree}/Impl/Raw{size}",
                    name=f"Raw{size}",
                    category="VALUE",
                    base_type_ref=f"/Acme/{tree}/Types/Word",
                    impl_type_ref=None,
                    description="",
                )
            )
            model.app_primitive_data_types.append(
                AppPrimitiveDataTypeInfo(
                    path=f"/Acme/{tree}/Types/Speed", name="Speed", compu_method_ref=None, description=""
                )
            )
            model.data_type_mapping_sets.append(
                DataTypeMappingSetInfo(
                    path=f"/Acme/{tree}/Maps/Set",
                    name="Set",
                    maps=[
                        DataTypeMapInfo(
                            application_ref=f"/Acme/{tree}/Types/Speed",
                            implementation_ref=f"/Acme/{tree}/Impl/Raw{size}",
                        )
                    ],
                )
            )

        decisions = decide_merges(model)

        assert group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Speed").verdict == MERGED
        sets = group_named(decisions, "mapping_sets/DATA-TYPE-MAPPING-SET/Set")
        assert (sets.verdict, sets.difference) == (CONFLICTING, "DATA-TYPE-MAPS")

    def test_two_application_primitives_mapped_onto_one_merged_type_still_merge(self) -> None:
        """The mapping target is compared resolved: two targets that merged are one type."""
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Left/Types/Word", "Word"))
        model.sw_base_types.append(make_base_type_info("/Acme/Right/Types/Word", "Word"))
        for tree in ("Left", "Right"):
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=f"/Acme/{tree}/Impl/Raw",
                    name="Raw",
                    category="VALUE",
                    base_type_ref=f"/Acme/{tree}/Types/Word",
                    impl_type_ref=None,
                    description="",
                )
            )
            model.app_primitive_data_types.append(
                AppPrimitiveDataTypeInfo(
                    path=f"/Acme/{tree}/Types/Speed", name="Speed", compu_method_ref=None, description=""
                )
            )
            model.data_type_mapping_sets.append(
                DataTypeMappingSetInfo(
                    path=f"/Acme/{tree}/Maps/Set",
                    name="Set",
                    maps=[
                        DataTypeMapInfo(
                            application_ref=f"/Acme/{tree}/Types/Speed",
                            implementation_ref=f"/Acme/{tree}/Impl/Raw",
                        )
                    ],
                )
            )

        decisions = decide_merges(model)

        assert group_named(decisions, "implementation_types/IMPLEMENTATION-DATA-TYPE/Raw").verdict == MERGED
        assert group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Speed").verdict == MERGED

    #: The ways a twin can be **declared** and still register nothing, one per
    #: guard ``merge._implementation_types_that_certainly_register`` models.
    #: Each is applied identically in both trees, so the twins still merge.
    TWIN_DEFECTS = ("no-base-type-ref", "unsupported-category", "reference-onto-a-base-type", "base-type-unreadable")

    @staticmethod
    def _twin_and_generic_model(
        *,
        compu_by_tree: dict[str, str | None] | None = None,
        twin_defect: str | None = None,
        generic_entry: bool = True,
    ) -> ImportModel:
        """Two copies of one cluster, each primitive mapped by a tree-local generic entry first and its twin last.

        The twins merge; the generic entries name two different implementation types. *twin_defect* breaks the twin in
        both trees so it registers nothing; ``generic_entry=False`` leaves the twin as the only entry.
        """
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Types/Word", "Word"))
        if twin_defect == "base-type-unreadable":
            # Skipped for a missing BASE-TYPE-SIZE, so the VALUE type over it is
            # skipped in turn -- the only guard that is a property of another
            # declaration.
            model.sw_base_types.append(
                SwBaseTypeInfo(
                    path="/Acme/Common/Types/Unreadable",
                    name="Unreadable",
                    size=None,
                    encoding="NONE",
                    native_declaration="uint8",
                    description="",
                )
            )
        for tree, size in (("Left", 8), ("Right", 32)):
            model.sw_base_types.append(make_base_type_info(f"/Acme/{tree}/Types/Spare", f"Spare{size}", size=size))
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=f"/Acme/{tree}/Impl/Spare{size}",
                    name=f"Spare{size}",
                    category="VALUE",
                    base_type_ref=f"/Acme/{tree}/Types/Spare",
                    impl_type_ref=None,
                    description="",
                )
            )
            twin = ImplDataTypeInfo(
                path=f"/Acme/{tree}/Impl/Speed",
                name="Speed",
                category="VALUE",
                base_type_ref="/Acme/Common/Types/Word",
                impl_type_ref=None,
                description="",
            )
            if twin_defect == "no-base-type-ref":
                twin.base_type_ref = None
            elif twin_defect == "unsupported-category":
                twin.category = "STRUCTURE"
            elif twin_defect == "reference-onto-a-base-type":
                twin.category = "TYPE_REFERENCE"
                twin.base_type_ref = None
                twin.impl_type_ref = "/Acme/Common/Types/Word"
            elif twin_defect == "base-type-unreadable":
                twin.base_type_ref = "/Acme/Common/Types/Unreadable"
            elif twin_defect is not None:
                raise AssertionError(f"unknown twin defect {twin_defect!r}")
            model.impl_data_types.append(twin)
            model.app_primitive_data_types.append(
                AppPrimitiveDataTypeInfo(
                    path=f"/Acme/{tree}/Types/Speed",
                    name="Speed",
                    compu_method_ref=(compu_by_tree or {}).get(tree),
                    description="",
                )
            )
            entries = [
                DataTypeMapInfo(
                    application_ref=f"/Acme/{tree}/Types/Speed",
                    implementation_ref=f"/Acme/{tree}/Impl/Spare{size}",
                ),
                DataTypeMapInfo(
                    application_ref=f"/Acme/{tree}/Types/Speed",
                    implementation_ref=f"/Acme/{tree}/Impl/Speed",
                ),
            ]
            if not generic_entry:
                del entries[0]
            model.data_type_mapping_sets.append(
                DataTypeMappingSetInfo(path=f"/Acme/{tree}/Maps/Set", name="Set", maps=entries)
            )
            model.sr_interfaces.append(
                make_sr_interface_info(
                    f"/Acme/{tree}/If/ISpeed", "ISpeed", element="speed", type_ref=f"/Acme/{tree}/Types/Speed"
                )
            )
        return model

    def test_an_unused_generic_entry_does_not_refuse_a_pair_the_twin_collapses(self) -> None:
        """The entry compared is the one the mapping layer acts on.

        Guards an over-conflict where two unread generic entries refused the pair.
        """
        decisions, _data_types, _registry, _type_skips, interfaces, _iface_skips = map_through_interfaces(
            self._twin_and_generic_model()
        )

        assert group_named(decisions, "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed").verdict == MERGED
        assert group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Speed").verdict == MERGED
        assert group_named(decisions, "interfaces/SENDER-RECEIVER-INTERFACE/ISpeed").verdict == MERGED
        assert [(iface.name, iface.data_elements[0].implementation_type) for iface in interfaces] == [
            ("ISpeed", "Speed")
        ]

    def test_a_twin_collapse_still_compares_the_backing_compu_method(self) -> None:
        """A deliberate over-conflict: two primitives on one twin with different compu methods conflict.

        A twin that fails to register falls back to the enum branch, where the compu method decides the element.
        """
        model = self._twin_and_generic_model(compu_by_tree={"Left": "/Acme/Left/Compu/Mode", "Right": None})
        model.compu_methods.append(
            CompuMethodInfo(
                path="/Acme/Left/Compu/Mode",
                name="Mode",
                category="TEXTTABLE",
                scales=[CompuScaleInfo(value=0, literal="OFF")],
                description="",
            )
        )

        group = group_named(decide_merges(model), "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Speed")

        assert (group.verdict, group.difference) == (CONFLICTING, "COMPU-METHOD")

    @pytest.mark.parametrize("twin_defect", TWIN_DEFECTS)
    def test_a_declared_twin_that_registers_nothing_no_longer_drops_the_pair(self, twin_defect: str) -> None:
        """A declared twin that registers nothing leaves the primitives one element; the sets conflict.

        One case per guard of ``merge._implementation_types_that_certainly_register``.
        """
        model = self._twin_and_generic_model(twin_defect=twin_defect)

        decisions, data_types, registry, _type_skips, interfaces, _iface_skips = map_through_interfaces(model)

        assert group_named(decisions, "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed").verdict == MERGED
        assert group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Speed").verdict == MERGED
        sets = group_named(decisions, "mapping_sets/DATA-TYPE-MAPPING-SET/Set")
        assert (sets.verdict, sets.difference) == (CONFLICTING, "DATA-TYPE-MAPS")
        assert "Speed" in [data_type.name for data_type in data_types]
        assert registry.resolve("/Acme/Left/Types/Speed") == "Speed"
        assert registry.resolve("/Acme/Right/Types/Speed") == "Speed"
        assert [iface.name for iface in interfaces] == ["ISpeed"]

    def test_a_twin_that_registers_nothing_but_falls_back_to_itself_still_merges(self) -> None:
        """A twin that is the only mapping entry falls back to itself, so the two copies still merge."""
        model = self._twin_and_generic_model(twin_defect="no-base-type-ref", generic_entry=False)

        decisions = decide_merges(model)

        assert group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Speed").verdict == MERGED
        assert group_named(decisions, "interfaces/SENDER-RECEIVER-INTERFACE/ISpeed").verdict == MERGED

    def test_a_primitive_whose_twin_group_conflicts_inherits_that_conflict(self) -> None:
        """A twin group's conflict is inherited by the primitive group, not merged over.

        ``_implementation_types_that_certainly_register`` does not read the verdict, so it answers a conflicting twin
        *certain*; that is safe only because the target is a graph edge.
        """
        model = self._twin_and_generic_model()
        model.sw_base_types.append(make_base_type_info("/Acme/Right/Types/Other", "Other", size=32))
        twin = next(impl for impl in model.impl_data_types if impl.path == "/Acme/Right/Impl/Speed")
        twin.base_type_ref = "/Acme/Right/Types/Other"

        decisions = decide_merges(model)

        twins = group_named(decisions, "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed")
        assert (twins.verdict, twins.difference) == (CONFLICTING, "BASE-TYPE-REF")
        primitives = group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Speed")
        assert primitives.verdict == CONFLICTING
        assert primitives.difference is None
        assert primitives.inherited_from == twins.key

    def test_two_enums_whose_entries_differ_merge_and_their_SETS_do_not(self) -> None:
        """Two enums with equal literals merge whatever their mapping entries say; the sets conflict."""
        model = ImportModel(source_path="inline")
        for tree, size in (("Left", 8), ("Right", 32)):
            model.sw_base_types.append(make_base_type_info(f"/Acme/{tree}/Types/Word", f"Word{size}", size=size))
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=f"/Acme/{tree}/Impl/Raw{size}",
                    name=f"Raw{size}",
                    category="VALUE",
                    base_type_ref=f"/Acme/{tree}/Types/Word",
                    impl_type_ref=None,
                    description="",
                )
            )
            model.compu_methods.append(
                CompuMethodInfo(
                    path=f"/Acme/{tree}/Compu/Mode",
                    name="Mode",
                    category="TEXTTABLE",
                    scales=[CompuScaleInfo(value=0, literal="OFF"), CompuScaleInfo(value=1, literal="ON")],
                    description="",
                )
            )
            model.app_primitive_data_types.append(
                AppPrimitiveDataTypeInfo(
                    path=f"/Acme/{tree}/Types/Mode",
                    name="Mode",
                    compu_method_ref=f"/Acme/{tree}/Compu/Mode",
                    description="",
                )
            )
            model.data_type_mapping_sets.append(
                DataTypeMappingSetInfo(
                    path=f"/Acme/{tree}/Maps/Set",
                    name="Set",
                    maps=[
                        DataTypeMapInfo(
                            application_ref=f"/Acme/{tree}/Types/Mode",
                            implementation_ref=f"/Acme/{tree}/Impl/Raw{size}",
                        )
                    ],
                )
            )

        decisions = decide_merges(model)

        assert group_named(decisions, "application_types/APPLICATION-PRIMITIVE-DATA-TYPE/Mode").verdict == MERGED
        sets = group_named(decisions, "mapping_sets/DATA-TYPE-MAPPING-SET/Set")
        assert (sets.verdict, sets.difference) == (CONFLICTING, "DATA-TYPE-MAPS")

    def test_the_three_primitive_data_type_tags_group(self) -> None:
        # Three of the five data-type tags; the record and array tags are the
        # next test's. A base type beside an implementation type of one name is
        # never a group at all.
        keys = set()
        for filename in (
            "identical_duplicates.arxml",
            "three_level_fixpoint.arxml",
            "value_conflict_enum.arxml",
        ):
            keys |= {group.key.kind for group in decide_merges(read_shape_model(filename)).groups}
        keys |= {
            group.key.kind
            for group in decide_merges(read_shape_model("same_name_base_and_implementation.arxml")).groups
        }

        assert "SW-BASE-TYPE" in keys
        assert "IMPLEMENTATION-DATA-TYPE" in keys
        assert "APPLICATION-PRIMITIVE-DATA-TYPE" in keys

    def test_a_record_pair_and_an_array_pair_take_the_verdict(self) -> None:
        model = read_shape_model("identical_duplicates.arxml")
        from swcraft_tools.arxml_reader import (
            AppArrayDataTypeInfo,
            AppRecordDataTypeInfo,
            RecordElementInfo,
        )

        for tree, length in (("Left", 4), ("Right", 4)):
            model.app_record_data_types.append(
                AppRecordDataTypeInfo(
                    path=f"/Acme/{tree}/Types/Pair",
                    name="Pair",
                    elements=[RecordElementInfo(name="a", type_ref="/Acme/Common/Types/LevelValue")],
                    description="",
                )
            )
            model.app_array_data_types.append(
                AppArrayDataTypeInfo(
                    path=f"/Acme/{tree}/Types/Buffer",
                    name="Buffer",
                    element_type_ref="/Acme/Common/Types/LevelValue",
                    max_number_of_elements=length,
                    description="",
                )
            )
        model.app_array_data_types[-1] = AppArrayDataTypeInfo(
            path="/Acme/Right/Types/Buffer",
            name="Buffer",
            element_type_ref="/Acme/Common/Types/LevelValue",
            max_number_of_elements=8,
            description="",
        )

        decisions = decide_merges(model)

        assert group_named(decisions, "application_types/APPLICATION-RECORD-DATA-TYPE/Pair").verdict == MERGED
        buffer = group_named(decisions, "application_types/APPLICATION-ARRAY-DATA-TYPE/Buffer")
        assert (buffer.verdict, buffer.difference) == (CONFLICTING, "MAX-NUMBER-OF-ELEMENTS")

    @pytest.mark.parametrize("differing", [False, True])
    def test_a_sender_receiver_pair_takes_the_verdict(self, differing) -> None:
        model = self._interface_pair(differing=differing)
        decisions, _data_types, registry, _skips = map_types_under_verdict(model)
        interfaces, iface_skips = map_interfaces(
            ExportDecisions(model, merges=decisions), registry, _data_types, elements=()
        )

        expected = CONFLICTING if differing else MERGED
        assert group_named(decisions, "interfaces/SENDER-RECEIVER-INTERFACE/ILevel").verdict == expected
        assert [iface.name for iface in interfaces] == ([] if differing else ["ILevel"])
        # Neither a merge nor a conflict is a skip.
        assert [entry.reason for entry in iface_skips if "duplicate interface name" in entry.reason] == []

    @pytest.mark.parametrize("differing", [False, True])
    def test_a_client_server_pair_takes_the_verdict(self, differing) -> None:
        model = self._client_server_pair(differing=differing)
        decisions, _data_types, registry, _skips = map_types_under_verdict(model)
        interfaces, iface_skips = map_interfaces(
            ExportDecisions(model, merges=decisions), registry, _data_types, elements=()
        )

        expected = CONFLICTING if differing else MERGED
        assert group_named(decisions, "interfaces/CLIENT-SERVER-INTERFACE/ICalc").verdict == expected
        assert [iface.name for iface in interfaces] == ([] if differing else ["ICalc"])
        assert [entry.reason for entry in iface_skips if "duplicate interface name" in entry.reason] == []

    @pytest.mark.parametrize("differing", [False, True])
    def test_a_component_pair_takes_the_verdict(self, differing) -> None:
        outcome = map_whole_chain(self._component_pair(differing=differing))

        expected = CONFLICTING if differing else MERGED
        assert group_named(outcome["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/Sensor").verdict == expected
        assert [imported.swc.name for imported in outcome["swcs"]] == ([] if differing else ["Sensor"])
        assert [entry.reason for entry in outcome["swc_skips"] if "duplicate SWC name" in entry.reason] == []

    @pytest.mark.parametrize("differing", [False, True])
    def test_a_composition_pair_takes_the_verdict(self, differing) -> None:
        outcome = map_whole_chain(self._composition_pair(differing=differing))

        expected = CONFLICTING if differing else MERGED
        assert (
            group_named(outcome["decisions"], "compositions/COMPOSITION-SW-COMPONENT-TYPE/Cluster").verdict == expected
        )
        assert [c.name for c in outcome["mapped"].compositions] == (["Root"] if differing else ["Cluster", "Root"])
        assert [
            entry.reason for entry in outcome["composition_skips"] if "duplicate component-type name" in entry.reason
        ] == []
        assert [c.name for c in outcome["mapped"].compositions if c.name == "Root"] == ["Root"]

    @pytest.mark.parametrize("differing", [False, True])
    def test_a_connector_pair_takes_the_verdict(self, differing) -> None:
        outcome = map_whole_chain(self._connector_pair(differing=differing))

        expected = CONFLICTING if differing else MERGED
        assert group_named(outcome["decisions"], "connectors/ASSEMBLY-SW-CONNECTOR/Wire").verdict == expected
        assert [c.name for c in outcome["mapped"].connectors] == ([] if differing else ["Wire"])
        assert [
            entry.reason for entry in outcome["composition_skips"] if "duplicate connector name" in entry.reason
        ] == []

    def test_the_two_compositions_case_of_the_component_type_skip_is_retired(self) -> None:
        # Two compositions of one name take the verdict; only a composition colliding
        # with a component (cross-kind) takes `duplicate component-type name`.
        outcome = map_whole_chain(self._composition_pair(differing=True))

        assert (
            group_named(outcome["decisions"], "compositions/COMPOSITION-SW-COMPONENT-TYPE/Cluster").verdict
            == CONFLICTING
        )
        assert [
            entry.reason for entry in outcome["composition_skips"] if "duplicate component-type name" in entry.reason
        ] == []


class TestAnExportersIndentationIsNotAPropertyTwoDeclarationsDifferIn:
    """Whitespace inside a whitespace-collapsing element is not a difference.

    Guards a defect where a pretty-printed ``CATEGORY`` made two identical base types conflict. Not bought: ``8``
    against ``08`` and an absent against a declared empty property still differ.
    """

    _SOURCE = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">\n'
        "  <AR-PACKAGES>\n"
        "    <AR-PACKAGE>\n"
        "      <SHORT-NAME>Acme</SHORT-NAME>\n"
        "      <AR-PACKAGES>\n"
        "        <AR-PACKAGE>\n"
        "          <SHORT-NAME>Left</SHORT-NAME>\n"
        "          <ELEMENTS>\n"
        "            <SW-BASE-TYPE>\n"
        "              <SHORT-NAME>Flag</SHORT-NAME>\n"
        "              <CATEGORY>FIXED_LENGTH</CATEGORY>\n"
        "              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>\n"
        "              <BASE-TYPE-ENCODING>BOOLEAN</BASE-TYPE-ENCODING>\n"
        "              {LEFT}\n"
        "              <NATIVE-DECLARATION>boolean</NATIVE-DECLARATION>\n"
        "            </SW-BASE-TYPE>\n"
        "          </ELEMENTS>\n"
        "        </AR-PACKAGE>\n"
        "        <AR-PACKAGE>\n"
        "          <SHORT-NAME>Right</SHORT-NAME>\n"
        "          <ELEMENTS>\n"
        "            <SW-BASE-TYPE>\n"
        "              <SHORT-NAME>Flag</SHORT-NAME>\n"
        "              <CATEGORY>\n                FIXED_LENGTH\n              </CATEGORY>\n"
        "              <BASE-TYPE-SIZE>8</BASE-TYPE-SIZE>\n"
        "              <BASE-TYPE-ENCODING>BOOLEAN</BASE-TYPE-ENCODING>\n"
        "              {RIGHT}\n"
        "              <NATIVE-DECLARATION>\n                boolean\n              </NATIVE-DECLARATION>\n"
        "            </SW-BASE-TYPE>\n"
        "          </ELEMENTS>\n"
        "        </AR-PACKAGE>\n"
        "      </AR-PACKAGES>\n"
        "    </AR-PACKAGE>\n"
        "  </AR-PACKAGES>\n"
        "</AUTOSAR>\n"
    )

    def _decide(self, tmp_path: Path, left: str, right: str):
        source = tmp_path / "indentation.arxml"
        body = self._SOURCE.replace("{LEFT}", left).replace("{RIGHT}", right)
        source.write_text(body, encoding="utf-8", newline="\n")
        model = read_arxml(str(source))
        return decide_merges(model), model

    @pytest.mark.parametrize(
        ("left", "right"),
        [
            (
                "<MEM-ALIGNMENT>8</MEM-ALIGNMENT>",
                "<MEM-ALIGNMENT>\n                8\n              </MEM-ALIGNMENT>",
            ),
            ("<MEM-ALIGNMENT/>", "<MEM-ALIGNMENT>\n              </MEM-ALIGNMENT>"),
            (
                "<BYTE-ORDER>MOST-SIGNIFICANT-BYTE-FIRST</BYTE-ORDER>",
                "<BYTE-ORDER>\n                MOST-SIGNIFICANT-BYTE-FIRST\n              </BYTE-ORDER>",
            ),
        ],
    )
    def test_two_declarations_differing_only_in_indentation_merge(self, tmp_path: Path, left: str, right: str) -> None:
        decisions, model = self._decide(tmp_path, left, right)

        assert group_named(decisions, "base_types/SW-BASE-TYPE/Flag").verdict == MERGED
        data_types, _registry, _skips = map_data_types(model, merges=decisions, elements=[])
        assert [dt.name for dt in data_types] == ["Flag"]

    def test_the_native_declaration_written_is_still_the_export_own_text(self, tmp_path: Path) -> None:
        """``NATIVE-DECLARATION`` is a schema string read RAW; only the comparison strips it."""
        _decisions, model = self._decide(tmp_path, "<MEM-ALIGNMENT/>", "<MEM-ALIGNMENT/>")

        by_path = {info.path: info for info in model.sw_base_types}
        assert by_path["/Acme/Left/Flag"].native_declaration == "boolean"
        assert by_path["/Acme/Right/Flag"].native_declaration == "\n                boolean\n              "

    def test_an_absent_property_still_differs_from_a_declared_empty_one(self, tmp_path: Path) -> None:
        """*The export does not say* is not *the export says nothing*, and a merge may assume neither."""
        decisions, _model = self._decide(tmp_path, "<MEM-ALIGNMENT/>", "")

        group = group_named(decisions, "base_types/SW-BASE-TYPE/Flag")
        assert (group.verdict, group.difference) == (CONFLICTING, "MEM-ALIGNMENT")

    def test_a_lexical_difference_is_still_a_difference(self, tmp_path: Path) -> None:
        """``8`` and ``08`` are one AUTOSAR alignment and stay two texts: the deliberate fail-closed trade."""
        decisions, _model = self._decide(
            tmp_path, "<MEM-ALIGNMENT>8</MEM-ALIGNMENT>", "<MEM-ALIGNMENT>08</MEM-ALIGNMENT>"
        )

        group = group_named(decisions, "base_types/SW-BASE-TYPE/Flag")
        assert (group.verdict, group.difference) == (CONFLICTING, "MEM-ALIGNMENT")


class TestANoBreakSpaceIsATextTwoDeclarationsDifferIn:
    """A no-break space is a difference: only XML white space is stripped from a compared leaf.

    A no-break space is no XML white space and no character these fields' grammars admit; ``str.strip()`` made the two
    one.
    """

    @staticmethod
    def _source(left: str, right: str) -> str:
        packages = "".join(
            f"<AR-PACKAGE><SHORT-NAME>{side}</SHORT-NAME><ELEMENTS>{element}</ELEMENTS></AR-PACKAGE>"
            for side, element in (("Left", left), ("Right", right))
        )
        return (
            '<?xml version="1.0" encoding="utf-8"?>\n<AUTOSAR xmlns="http://autosar.org/schema/r4.0"><AR-PACKAGES>'
            f"<AR-PACKAGE><SHORT-NAME>Acme</SHORT-NAME><AR-PACKAGES>{packages}</AR-PACKAGES></AR-PACKAGE>"
            "</AR-PACKAGES></AUTOSAR>\n"
        )

    def _decide(self, tmp_path: Path, left: str, right: str):
        source = tmp_path / "padding.arxml"
        source.write_text(self._source(left, right), encoding="utf-8", newline="\n")
        return decide_merges(read_arxml(str(source)))

    _BASE = (
        "<SW-BASE-TYPE><SHORT-NAME>Flag</SHORT-NAME><CATEGORY>FIXED_LENGTH</CATEGORY>"
        "<BASE-TYPE-SIZE>8</BASE-TYPE-SIZE><BASE-TYPE-ENCODING>BOOLEAN</BASE-TYPE-ENCODING>{PROPERTY}"
        "<NATIVE-DECLARATION>boolean</NATIVE-DECLARATION></SW-BASE-TYPE>"
    )
    _UNIT = "<UNIT><SHORT-NAME>Kmh</SHORT-NAME><DISPLAY-NAME>km/h</DISPLAY-NAME>{PROPERTY}</UNIT>"
    _CONSTR = (
        "<DATA-CONSTR><SHORT-NAME>Range</SHORT-NAME><DATA-CONSTR-RULES><DATA-CONSTR-RULE>{PROPERTY}"
        '<PHYS-CONSTRS><LOWER-LIMIT INTERVAL-TYPE="CLOSED">0</LOWER-LIMIT></PHYS-CONSTRS>'
        "</DATA-CONSTR-RULE></DATA-CONSTR-RULES></DATA-CONSTR>"
    )

    CASES = [
        pytest.param(
            _BASE, "<MEM-ALIGNMENT>{TEXT}</MEM-ALIGNMENT>", "8", "base_types/SW-BASE-TYPE/Flag", id="mem-alignment"
        ),
        pytest.param(
            _BASE,
            "<BYTE-ORDER>{TEXT}</BYTE-ORDER>",
            "MOST-SIGNIFICANT-BYTE-FIRST",
            "base_types/SW-BASE-TYPE/Flag",
            id="byte-order",
        ),
        pytest.param(
            _UNIT, "<FACTOR-SI-TO-UNIT>{TEXT}</FACTOR-SI-TO-UNIT>", "3.6", "units/UNIT/Kmh", id="factor-si-to-unit"
        ),
        pytest.param(
            _CONSTR, "<CONSTR-LEVEL>{TEXT}</CONSTR-LEVEL>", "1", "data_constraints/DATA-CONSTR/Range", id="constr-level"
        ),
        pytest.param(
            _CONSTR.replace("{PROPERTY}", ""),
            "",
            "",
            "data_constraints/DATA-CONSTR/Range",
            id="phys-constrs-limit",
        ),
    ]

    @staticmethod
    def _pair(element: str, prop: str, token: str, pad: str) -> tuple[str, str]:
        if not prop:
            # The PHYS-CONSTRS limit itself is the padded text.
            return element, element.replace(">0</LOWER-LIMIT>", f">{pad}0{pad}</LOWER-LIMIT>")
        plain = element.replace("{PROPERTY}", prop.replace("{TEXT}", token))
        padded = element.replace("{PROPERTY}", prop.replace("{TEXT}", f"{pad}{token}{pad}"))
        return plain, padded

    @pytest.mark.parametrize(("element", "prop", "token", "key"), CASES)
    def test_a_no_break_space_is_a_difference(self, tmp_path: Path, element, prop, token, key) -> None:
        group = group_named(self._decide(tmp_path, *self._pair(element, prop, token, "\u00a0")), key)

        assert group.verdict == CONFLICTING

    @pytest.mark.parametrize(("element", "prop", "token", "key"), CASES)
    def test_xml_whitespace_is_still_none(self, tmp_path: Path, element, prop, token, key) -> None:
        group = group_named(self._decide(tmp_path, *self._pair(element, prop, token, " \t\r\n")), key)

        assert group.verdict == MERGED


class TestAnInitValuesSourceRadixIsNotPartOfTheValue:
    """``0x0A`` and ``10`` are one init value.

    ``radix_source`` reaches no written file. Guards a defect where comparing it dropped both interfaces.
    """

    @staticmethod
    def _model(left_hex: bool, *, right_value: int = 10) -> ImportModel:
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Common/Count",
                name="Count",
                category="VALUE",
                base_type_ref="/Acme/Common/Word",
                impl_type_ref=None,
                description="",
            )
        )
        for tree, hexed, value in (("Left", left_hex, 10), ("Right", False, right_value)):
            model.constant_specs.append(
                ConstantSpecInfo(
                    path=f"/Acme/{tree}/ISig_v_Init",
                    name="ISig_v_Init",
                    value=ConstantScalar(value=value, radix_source="0x0A" if hexed else None),
                    unreadable_reason=None,
                )
            )
            model.sr_interfaces.append(
                SRInterfaceInfo(
                    path=f"/Acme/{tree}/ISig",
                    name="ISig",
                    description="",
                    data_elements=[
                        SRDataElementInfo(
                            name="v",
                            type_ref="/Acme/Common/Count",
                            init_ref=f"/Acme/{tree}/ISig_v_Init",
                        )
                    ],
                )
            )
        return model

    @pytest.mark.parametrize("left_hex", [True, False])
    def test_the_spelling_alone_does_not_conflict(self, left_hex: bool) -> None:
        decisions, _dt, _registry, _skips, interfaces, _iface_skips = map_through_interfaces(self._model(left_hex))

        assert group_named(decisions, "interfaces/SENDER-RECEIVER-INTERFACE/ISig").verdict == MERGED
        assert [(iface.name, iface.data_elements[0].init) for iface in interfaces] == [("ISig", 10)]

    def test_a_different_value_still_conflicts(self) -> None:
        """The control: a real difference in the value still conflicts."""
        decisions, _dt, _registry, _skips, _interfaces, _iface_skips = map_through_interfaces(
            self._model(True, right_value=11)
        )

        group = group_named(decisions, "interfaces/SENDER-RECEIVER-INTERFACE/ISig")
        assert (group.verdict, group.difference) == (CONFLICTING, "DATA-ELEMENTS")


class TestAnInitValuesFormIsNotPartOfTheValueAndItsTextIs:
    """The value key signs a text leaf as text and not its form: a leaf differing only in form is one value."""

    @staticmethod
    def _model(left: ConstantScalar, right: ConstantScalar) -> ImportModel:
        model = TestAnInitValuesSourceRadixIsNotPartOfTheValue._model(False)
        for constant, value in zip(model.constant_specs, (left, right), strict=True):
            constant.value = value
        return model

    def _verdict(self, left: ConstantScalar, right: ConstantScalar) -> tuple[str, str | None]:
        decisions, _dt, _registry, _skips, _interfaces, _iface_skips = map_through_interfaces(self._model(left, right))
        group = group_named(decisions, "interfaces/SENDER-RECEIVER-INTERFACE/ISig")
        return group.verdict, group.difference

    def test_one_number_in_two_forms_is_one_value(self) -> None:
        application = ConstantScalar(value=10, form=ValueForm.APPLICATION, unit_ref="/Acme/Units/U")
        assert self._verdict(application, ConstantScalar(value=10)) == (MERGED, None)

    def test_one_text_in_two_forms_is_one_value(self) -> None:
        vt = ConstantScalar(value="ON", form=ValueForm.APPLICATION)
        text = ConstantScalar(value="ON", form=ValueForm.TEXT)
        assert self._verdict(vt, text) == (MERGED, None)

    def test_a_text_that_spells_a_number_is_not_that_number(self) -> None:
        text = ConstantScalar(value="10", form=ValueForm.APPLICATION)
        assert self._verdict(text, ConstantScalar(value=10)) == (CONFLICTING, "DATA-ELEMENTS")

    def test_two_texts_differ_as_texts(self) -> None:
        on = ConstantScalar(value="ON", form=ValueForm.APPLICATION)
        off = ConstantScalar(value="OFF", form=ValueForm.APPLICATION)
        assert self._verdict(on, off) == (CONFLICTING, "DATA-ELEMENTS")

    def test_the_key_names_the_text_as_a_text(self) -> None:
        from swcraft_tools.arxml_import.merge_verdict import _value_key

        assert _value_key(ConstantScalar(value="10", form=ValueForm.TEXT)) == ("text", "10")
        assert _value_key(ConstantScalar(value=10, form=ValueForm.APPLICATION)) == ("scalar", 10)


class TestAReferenceToAKindTheImporterNeverReadsIsComparedByItsShortName:
    """A mode, trigger, parameter or NV port onto a declared path does not make two copies conflict.

    ``map_ports`` drops such a port, so the path reaches no model field and is compared by short name. A target
    declared nowhere takes the opposite answer (the class below), so the fixture records the declaration.
    """

    @staticmethod
    def _model(*, second_tree: bool, mode_port: bool, mode_name: str = "MStates", declared: bool = True) -> ImportModel:
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Common/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/Common/Word",
                impl_type_ref=None,
                description="",
            )
        )
        trees = ("TreeA", "TreeB") if second_tree else ("TreeA",)
        for tree in trees:
            model.sr_interfaces.append(
                make_sr_interface_info(f"/Acme/{tree}/ILevel", "ILevel", type_ref="/Acme/Common/Level")
            )
            ports = [
                make_port_info(f"/Acme/{tree}/LevelSwc/pLevel", "pLevel", "P-PORT-PROTOTYPE", f"/Acme/{tree}/ILevel")
            ]
            if mode_port:
                name = mode_name if tree == "TreeA" else "MStates"
                if declared:
                    # What `read_arxml` does with a MODE-SWITCH-INTERFACE:
                    # recorded under its own path and never indexed.
                    model.skip_log.record(
                        f"/Acme/{tree}/{name}",
                        "MODE-SWITCH-INTERFACE",
                        "unrecognized element tag inside ELEMENTS",
                        category=SkipCategory.NOT_SUPPORTED,
                        effect="abort",
                    )
                ports.append(
                    make_port_info(f"/Acme/{tree}/LevelSwc/pMode", "pMode", "R-PORT-PROTOTYPE", f"/Acme/{tree}/{name}")
                )
            model.swcs.append(make_swc_info(f"/Acme/{tree}/LevelSwc", "LevelSwc", ports))
        return model

    def test_two_copies_carrying_one_merge(self) -> None:
        result = map_whole_chain(self._model(second_tree=True, mode_port=True))

        assert group_named(result["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/LevelSwc").verdict == MERGED
        assert [entry.swc.name for entry in result["swcs"]] == ["LevelSwc"]
        # The merge buys the component, never the port.
        assert [entry.path for entry in result["swc_skips"]] == ["/Acme/TreeA/LevelSwc/pMode"]
        # The comparison's premise: neither path reaches a model field or an unresolved-reference
        # record. (Other records exist: an inline `ImportModel` has no
        # `path_index`, so lower references read as absent here.)
        assert [port.interface for entry in result["swcs"] for port in entry.swc.ports] == ["ILevel"]
        assert [record.target for record in result["unresolved"].references if record.target.endswith("MStates")] == []

    def test_two_copies_naming_two_different_short_names_still_conflict(self) -> None:
        """The fail-closed half: prefix-free is not name-free."""
        result = map_whole_chain(self._model(second_tree=True, mode_port=True, mode_name="MOther"))

        group = group_named(result["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/LevelSwc")
        assert (group.verdict, group.difference) == (CONFLICTING, "PORTS")

    def test_one_copy_alone_is_unchanged(self) -> None:
        """The control: with no group the port keeps its skip."""
        result = map_whole_chain(self._model(second_tree=False, mode_port=True))

        assert [entry.swc.name for entry in result["swcs"]] == ["LevelSwc"]
        assert [entry.path for entry in result["swc_skips"]] == ["/Acme/TreeA/LevelSwc/pMode"]

    def test_the_declaration_is_what_decides_it_on_one_fixture(self) -> None:
        """The same two paths declared by nothing are two absent targets, so the pair conflicts."""
        result = map_whole_chain(self._model(second_tree=True, mode_port=True, declared=False))

        group = group_named(result["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/LevelSwc")
        assert (group.verdict, group.difference) == (CONFLICTING, "PORTS")


class TestAReferenceToAPathTheExportDeclaresNowhereIsComparedWhole:
    """A port's reference to a target declared nowhere is compared by its whole path.

    ``map_ports`` keeps such a port with the path in the model, so the reference is content.

    Does not cover the unresolved-reference report lines (``test_arxml_import_unresolved.py``) or what ``check-model``
    makes of the path.
    """

    @staticmethod
    def _swc_model(*, tree_b_target: str) -> ImportModel:
        """Two copies of one component, each with an R-port onto a missing interface (``TreeB``'s is the caller's)."""
        model = ImportModel(source_path="inline")
        for tree, target in (("TreeA", "/Acme/TreeA/Interfaces/IMissing"), ("TreeB", tree_b_target)):
            model.swcs.append(
                make_swc_info(
                    f"/Acme/{tree}/Components/Ctrl",
                    "Ctrl",
                    [make_port_info(f"/Acme/{tree}/Components/Ctrl/pIn", "pIn", "R-PORT-PROTOTYPE", target)],
                )
            )
        return model

    @staticmethod
    def _composition_model(*, tree_b_target: str) -> ImportModel:
        model = ImportModel(source_path="inline")
        for tree, target in (("TreeA", "/Acme/TreeA/Interfaces/IMissing"), ("TreeB", tree_b_target)):
            model.compositions.append(
                CompositionInfo(
                    path=f"/Acme/{tree}/Comps/Cluster",
                    name="Cluster",
                    description="",
                    ports=[make_port_info(f"/Acme/{tree}/Comps/Cluster/pIn", "pIn", "R-PORT-PROTOTYPE", target)],
                    prototypes=[],
                    assembly_connectors=[],
                    delegation_connectors=[],
                )
            )
        root_composition_over(model, "/Acme/TreeA/Comps/Cluster", "/Acme/TreeB/Comps/Cluster")
        return model

    def test_one_copy_alone_writes_the_absent_path_into_the_model(self) -> None:
        """With no group, the port is kept with the export's own path in it."""
        model = ImportModel(source_path="inline")
        model.swcs.append(
            make_swc_info(
                "/Acme/TreeA/Components/Ctrl",
                "Ctrl",
                [
                    make_port_info(
                        "/Acme/TreeA/Components/Ctrl/pIn", "pIn", "R-PORT-PROTOTYPE", "/Acme/TreeA/Interfaces/IMissing"
                    )
                ],
            )
        )

        result = map_whole_chain(model)

        assert [port.interface for entry in result["swcs"] for port in entry.swc.ports] == [
            "/Acme/TreeA/Interfaces/IMissing"
        ]
        assert [record.target for record in result["unresolved"].references] == ["/Acme/TreeA/Interfaces/IMissing"]

    def test_two_copies_naming_two_different_absent_targets_conflict(self) -> None:
        """Two absent targets differing only by the package prefix conflict; neither path is written over the other."""
        result = map_whole_chain(self._swc_model(tree_b_target="/Acme/TreeB/Interfaces/IMissing"))

        group = group_named(result["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/Ctrl")
        assert (group.verdict, group.difference) == (CONFLICTING, "PORTS")
        assert result["swcs"] == []
        assert [record.target for record in result["unresolved"].references] == []

    def test_a_composition_port_takes_the_same_answer(self) -> None:
        """``_port_signature`` signs a composition's boundary ports too."""
        result = map_whole_chain(self._composition_model(tree_b_target="/Acme/TreeB/Interfaces/IMissing"))

        group = group_named(result["decisions"], "compositions/COMPOSITION-SW-COMPONENT-TYPE/Cluster")
        assert (group.verdict, group.difference) == (CONFLICTING, "PORTS")
        assert [composition.name for composition in result["mapped"].compositions] == ["Root"]

    def test_an_absent_target_does_not_merge_with_a_declared_unmapped_one(self) -> None:
        """A declared-but-refused target (port dropped) and an absent one (port kept) conflict."""
        model = self._swc_model(tree_b_target="/Acme/TreeB/Interfaces/IMissing")
        model.skip_log.record(
            "/Acme/TreeA/Interfaces/IMissing",
            "MODE-SWITCH-INTERFACE",
            "unrecognized element tag inside ELEMENTS",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )

        result = map_whole_chain(model)

        group = group_named(result["decisions"], "swc/APPLICATION-SW-COMPONENT-TYPE/Ctrl")
        assert (group.verdict, group.difference) == (CONFLICTING, "PORTS")
        assert result["swcs"] == []


# An operation event's IREF and a runnable's concurrency sign


class TestAnOperationEventAndConcurrencyJoinTheComponentRow:
    """The component row signs an operation event's IREF and ``CAN-BE-INVOKED-CONCURRENTLY``.

    The model writes both, so merging a difference there would drop a server binding.
    """

    SERVER = "swc/APPLICATION-SW-COMPONENT-TYPE/Server"

    @staticmethod
    def _declaration(
        tree: str,
        *,
        port: str = "pServe",
        operation: str = "Get",
        concurrent: bool | None = False,
        unreadable: str | None = None,
        unreadable_interval: str | None = None,
        unreadable_period: str | None = None,
    ) -> SwcInfo:
        swc_path = f"/Acme/{tree}/Components/Server"
        behavior = f"{swc_path}/Server_InternalBehavior"
        return SwcInfo(
            path=swc_path,
            name="Server",
            description="",
            ports=[
                make_port_info(f"{swc_path}/pServe", "pServe", "P-PORT-PROTOTYPE", "/Acme/Common/If/IServe"),
                make_port_info(f"{swc_path}/pOther", "pOther", "P-PORT-PROTOTYPE", "/Acme/Common/If/IServe"),
            ],
            runnables=[
                SwcRunnableInfo(
                    path=f"{behavior}/Serve",
                    name="Serve",
                    min_start_interval=None,
                    description="",
                    can_be_invoked_concurrently=concurrent,
                    unreadable_concurrency=unreadable,
                    unreadable_min_start_interval=unreadable_interval,
                )
            ],
            events=[
                SwcEventInfo(
                    path=f"{behavior}/OIT_Serve",
                    name="OIT_Serve",
                    kind="OPERATION-INVOKED-EVENT",
                    runnable_ref=f"{behavior}/Serve",
                    period=None,
                    context_port_ref=f"{swc_path}/{port}",
                    target_operation_ref=f"/Acme/Common/If/IServe/{operation}",
                    unreadable_period=unreadable_period,
                )
            ],
        )

    @classmethod
    def _pair(
        cls,
        *,
        port: str = "pServe",
        operation: str = "Get",
        concurrent: bool | None = False,
        unreadable: str | None = None,
        unreadable_interval: str | None = None,
        unreadable_period: str | None = None,
    ) -> ImportModel:
        model = ImportModel(source_path="inline")
        model.cs_interfaces.append(
            CSInterfaceInfo(
                path="/Acme/Common/If/IServe",
                name="IServe",
                description="",
                operations=[
                    CSOperationInfo(name="Get", arguments=[]),
                    CSOperationInfo(name="Set", arguments=[]),
                ],
            )
        )
        model.swcs.append(cls._declaration("Left"))
        model.swcs.append(
            cls._declaration(
                "Right",
                port=port,
                operation=operation,
                concurrent=concurrent,
                unreadable=unreadable,
                unreadable_interval=unreadable_interval,
                unreadable_period=unreadable_period,
            )
        )
        return model

    def test_two_identical_server_declarations_still_merge(self) -> None:
        assert group_named(decide_merges(self._pair()), self.SERVER).verdict == MERGED

    def test_an_event_naming_another_port_conflicts_on_the_events(self) -> None:
        group = group_named(decide_merges(self._pair(port="pOther")), self.SERVER)

        assert (group.verdict, group.difference) == (CONFLICTING, "EVENTS")

    def test_an_event_naming_another_operation_conflicts_on_the_events(self) -> None:
        group = group_named(decide_merges(self._pair(operation="Set")), self.SERVER)

        assert (group.verdict, group.difference) == (CONFLICTING, "EVENTS")

    @pytest.mark.parametrize(
        ("concurrent", "unreadable"),
        [pytest.param(True, None, id="true"), pytest.param(None, "yes", id="unreadable")],
    )
    def test_a_runnable_differing_in_concurrency_conflicts_on_the_runnables(
        self, concurrent: bool | None, unreadable: str | None
    ) -> None:
        """``true`` beside ``false``, or an unreadable value, is two components (fail-closed)."""
        group = group_named(decide_merges(self._pair(concurrent=concurrent, unreadable=unreadable)), self.SERVER)

        assert (group.verdict, group.difference) == (CONFLICTING, "RUNNABLES")

    def test_an_unreadable_minimum_start_interval_beside_an_absent_one_conflicts_on_the_runnables(self) -> None:
        """An unreadable ``MINIMUM-START-INTERVAL`` beside an absent one (written 0) is two components."""
        group = group_named(decide_merges(self._pair(unreadable_interval="1_000")), self.SERVER)

        assert (group.verdict, group.difference) == (CONFLICTING, "RUNNABLES")

    def test_an_unreadable_period_beside_an_absent_one_conflicts_on_the_events(self) -> None:
        group = group_named(decide_merges(self._pair(unreadable_period="1_000")), self.SERVER)

        assert (group.verdict, group.difference) == (CONFLICTING, "EVENTS")

    def test_an_absent_concurrency_beside_false_still_merges(self) -> None:
        """The two write the same ``concurrent: false``, so they are one value."""
        assert group_named(decide_merges(self._pair(concurrent=None)), self.SERVER).verdict == MERGED


class TestAStandaloneConstraintsInfiniteLimitIsInfiniteOnBothSides:
    """``_signature`` compares a ``DATA-CONSTR`` limit with its ``INTERVAL-TYPE``, absent read as ``CLOSED``.

    An ``INFINITE`` limit bounds nothing whatever its number, so two are one limit; ``NaN`` is compared as spelled.
    """

    KEY = "data_constraints/DATA-CONSTR/Range"

    @staticmethod
    def _constraint(upper: str) -> str:
        return (
            "<DATA-CONSTR><SHORT-NAME>Range</SHORT-NAME><DATA-CONSTR-RULES><DATA-CONSTR-RULE><PHYS-CONSTRS>"
            f'<LOWER-LIMIT INTERVAL-TYPE="CLOSED">0</LOWER-LIMIT>{upper}'
            "</PHYS-CONSTRS></DATA-CONSTR-RULE></DATA-CONSTR-RULES></DATA-CONSTR>"
        )

    @pytest.mark.parametrize(
        ("left", "right", "verdict"),
        [
            pytest.param(
                '<UPPER-LIMIT INTERVAL-TYPE="INFINITE">5</UPPER-LIMIT>',
                '<UPPER-LIMIT INTERVAL-TYPE="INFINITE">9</UPPER-LIMIT>',
                MERGED,
                id="infinite-5-vs-infinite-9",
            ),
            pytest.param(
                '<UPPER-LIMIT INTERVAL-TYPE="INFINITE">5</UPPER-LIMIT>',
                '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">5</UPPER-LIMIT>',
                CONFLICTING,
                id="infinite-5-vs-closed-5",
            ),
            pytest.param(
                "<UPPER-LIMIT>5</UPPER-LIMIT>",
                '<UPPER-LIMIT INTERVAL-TYPE="CLOSED">5</UPPER-LIMIT>',
                MERGED,
                id="omitted-vs-closed",
            ),
            pytest.param(
                '<UPPER-LIMIT INTERVAL-TYPE="INFINITE">5</UPPER-LIMIT>',
                "<UPPER-LIMIT>INF</UPPER-LIMIT>",
                MERGED,
                id="infinite-number-vs-infinite-spelling",
            ),
            pytest.param(
                '<UPPER-LIMIT INTERVAL-TYPE="INFINITE">NaN</UPPER-LIMIT>',
                '<UPPER-LIMIT INTERVAL-TYPE="INFINITE">9</UPPER-LIMIT>',
                CONFLICTING,
                id="infinite-nan-is-no-absent-limit",
            ),
        ],
    )
    def test_the_merge_row(self, tmp_path: Path, left: str, right: str, verdict: str) -> None:
        source = tmp_path / "constraints.arxml"
        source.write_text(
            TestANoBreakSpaceIsATextTwoDeclarationsDifferIn._source(self._constraint(left), self._constraint(right)),
            encoding="utf-8",
            newline="\n",
        )

        group = group_named(decide_merges(read_arxml(str(source))), self.KEY)

        assert group.verdict == verdict


# A data-received event's IREF and its port's DEST sign


class TestADataReceivedEventJoinsTheComponentRow:
    """The component row signs a data-received event's ``DATA-IREF`` and the context port's ``DEST``.

    The identical pair under two package prefixes shows the halves are compared resolved, not by path.
    """

    RECEIVER = "swc/APPLICATION-SW-COMPONENT-TYPE/Receiver"

    @staticmethod
    def _declaration(
        tree: str,
        *,
        port: str = "rSpeed",
        element: str = "FrontLeft",
        dest: str = "R-PORT-PROTOTYPE",
        mode_ref: str | None = None,
    ) -> SwcInfo:
        swc_path = f"/Acme/{tree}/Components/Receiver"
        behavior = f"{swc_path}/Receiver_InternalBehavior"
        modes = (
            [] if mode_ref is None else [DisabledModeInfo(f"{swc_path}/rMode", "/Acme/Common/If/IMode/mode", mode_ref)]
        )
        return SwcInfo(
            path=swc_path,
            name="Receiver",
            description="",
            ports=[
                make_port_info(f"{swc_path}/rSpeed", "rSpeed", "R-PORT-PROTOTYPE", "/Acme/Common/If/ISpeed"),
                make_port_info(f"{swc_path}/rOther", "rOther", "R-PORT-PROTOTYPE", "/Acme/Common/If/ISpeed"),
            ],
            runnables=[
                SwcRunnableInfo(path=f"{behavior}/Filter", name="Filter", min_start_interval=None, description="")
            ],
            events=[
                SwcEventInfo(
                    path=f"{behavior}/DRT_rSpeed_FrontLeft",
                    name="DRT_rSpeed_FrontLeft",
                    kind="DATA-RECEIVED-EVENT",
                    runnable_ref=f"{behavior}/Filter",
                    period=None,
                    disabled_modes=modes,
                    context_r_port_ref=f"{swc_path}/{port}",
                    context_r_port_dest=dest,
                    target_data_element_ref=f"/Acme/Common/If/ISpeed/{element}",
                )
            ],
        )

    @classmethod
    def _pair(cls, **right: str) -> ImportModel:
        model = ImportModel(source_path="inline")
        model.sr_interfaces.append(
            SRInterfaceInfo(
                path="/Acme/Common/If/ISpeed",
                name="ISpeed",
                description="",
                data_elements=[
                    SRDataElementInfo(name="FrontLeft", type_ref="/Acme/Common/Impl/Speed"),
                    SRDataElementInfo(name="FrontRight", type_ref="/Acme/Common/Impl/Speed"),
                ],
            )
        )
        model.swcs.append(cls._declaration("Left", mode_ref="/Acme/Common/Modes/M/OFF"))
        model.swcs.append(cls._declaration("Right", **{"mode_ref": "/Acme/Common/Modes/M/OFF", **right}))
        return model

    def test_the_infos_default_the_three_fields_so_a_hand_built_one_still_constructs(self) -> None:
        event = SwcEventInfo(path="/P/B/T", name="T", kind="TIMING-EVENT", runnable_ref="/P/B/R", period=0.01)

        assert (event.context_r_port_ref, event.context_r_port_dest, event.target_data_element_ref) == (
            None,
            None,
            None,
        )

    def test_two_identical_receiver_declarations_still_merge(self) -> None:
        assert group_named(decide_merges(self._pair()), self.RECEIVER).verdict == MERGED

    @pytest.mark.parametrize(
        "right",
        [
            pytest.param({"port": "rOther"}, id="port"),
            pytest.param({"element": "FrontRight"}, id="element"),
            pytest.param({"dest": "PR-PORT-PROTOTYPE"}, id="port-dest"),
            pytest.param({"mode_ref": "/Acme/Common/Modes/M/ON"}, id="disabled-mode"),
        ],
    )
    def test_an_event_differing_in_its_trigger_conflicts_on_the_events(self, right: dict[str, str]) -> None:
        group = group_named(decide_merges(self._pair(**right)), self.RECEIVER)

        assert (group.verdict, group.difference) == (CONFLICTING, "EVENTS")
