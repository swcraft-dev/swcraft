"""The selection reach over every declaration kind and a selected group's other member (``report.selection_reach``)."""

from __future__ import annotations

import pytest
from merge_verdict_support import (
    APPLICATION_DEST,
    group_named,
    make_base_type_info,
    make_port_info,
    make_sr_interface_info,
    make_swc_info,
    map_through_interfaces,
)
from swcraft_tools.arxml_import import (
    ExportDecisions,
    MappedInterfaces,
    map_compositions,
    map_data_types,
    map_interfaces,
    map_swcs,
)
from swcraft_tools.arxml_import.merge import CONFLICTING, MERGED
from swcraft_tools.arxml_import.merge_verdict import decide_merges
from swcraft_tools.arxml_import.report import selection_reach
from swcraft_tools.arxml_reader import (
    AppPrimitiveDataTypeInfo,
    AssemblyConnectorInfo,
    ComponentPrototypeInfo,
    CompositionInfo,
    ConnectorPortRef,
    CSArgumentInfo,
    CSInterfaceInfo,
    CSOperationInfo,
    DataTypeMapInfo,
    DataTypeMappingSetInfo,
    ImplDataTypeInfo,
    ImportModel,
    SwcPortInfo,
)


def _reach(model, selection: set[str]):
    """``report.selection_reach`` under the un-narrowed verdict, as ``run_import`` calls it."""
    return selection_reach(model, selection, decide_merges(model))


class TestTheSelectionReachWalksEveryDeclarationKind:
    """``report.selection_reach`` over every declaration kind, and a diamond.

    It reads the closure off paths, not emitted names; a wrong answer refuses a narrowed import or re-admits the wrong
    member. It must declare every target the mapping layer can rest on, since the twin branch is decided after
    narrowing. A component's ``DATA-TYPE-MAPPING-REF`` is followed; a map's two sides from the set are not (they would
    re-admit every type one global set names).

    Does not reach the references the walk deliberately skips (a compu method, a constant, a map's sides from the set),
    a delegation connector, or a connector's or delegation's endpoint; the function's docstring argues each.
    """

    @staticmethod
    def _model() -> ImportModel:
        """One root placing one component whose interface reaches one base type through record, array and operation.

        The base type is a diamond, so the walk meets it more than once and the already-reached guard runs.
        """
        from swcraft_tools.arxml_reader import (
            AppArrayDataTypeInfo,
            AppRecordDataTypeInfo,
            RecordElementInfo,
        )

        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Deep/Types/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Deep/Impl/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/Deep/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(
                path="/Acme/Deep/AppTypes/Mode", name="Mode", compu_method_ref=None, description=""
            )
        )
        model.app_record_data_types.append(
            AppRecordDataTypeInfo(
                path="/Acme/Deep/AppTypes/Status",
                name="Status",
                elements=[RecordElementInfo(name="level", type_ref="/Acme/Deep/Impl/Level")],
                description="",
            )
        )
        model.app_array_data_types.append(
            AppArrayDataTypeInfo(
                path="/Acme/Deep/AppTypes/History",
                name="History",
                element_type_ref="/Acme/Deep/AppTypes/Status",
                max_number_of_elements=4,
                description="",
            )
        )
        model.sr_interfaces.append(
            make_sr_interface_info("/Acme/Deep/If/IHistory", "IHistory", type_ref="/Acme/Deep/AppTypes/History")
        )
        model.cs_interfaces.append(
            CSInterfaceInfo(
                path="/Acme/Deep/If/ICalc",
                name="ICalc",
                description="",
                operations=[
                    CSOperationInfo(
                        name="compute",
                        arguments=[CSArgumentInfo(name="request", type_ref="/Acme/Deep/Impl/Level", direction="IN")],
                    )
                ],
            )
        )
        model.swcs.append(
            make_swc_info(
                "/Acme/Deep/Components/Sensor",
                "Sensor",
                [
                    make_port_info(
                        "/Acme/Deep/Components/Sensor/rHistory",
                        "rHistory",
                        "R-PORT-PROTOTYPE",
                        "/Acme/Deep/If/IHistory",
                    ),
                    make_port_info(
                        "/Acme/Deep/Components/Sensor/rCalc", "rCalc", "R-PORT-PROTOTYPE", "/Acme/Deep/If/ICalc"
                    ),
                ],
            )
        )
        model.compositions.append(
            CompositionInfo(
                path="/Acme/App/Comps/Root",
                name="Root",
                description="",
                ports=[
                    SwcPortInfo(
                        path="/Acme/App/Comps/Root/rHistory",
                        name="rHistory",
                        kind="R-PORT-PROTOTYPE",
                        interface_ref="/Acme/Deep/If/IHistory",
                        description="",
                    )
                ],
                prototypes=[
                    ComponentPrototypeInfo(
                        path="/Acme/App/Comps/Root/sensor",
                        name="sensor",
                        type_ref="/Acme/Deep/Components/Sensor",
                        dest=APPLICATION_DEST,
                    )
                ],
                assembly_connectors=[],
                delegation_connectors=[],
            )
        )
        return model

    def test_the_closure_reaches_every_kind_on_the_path_and_nothing_beside_it(self) -> None:

        inside, reached = _reach(self._model(), {"App"})

        assert inside == frozenset({"/Acme/App/Comps/Root"})
        assert reached == frozenset(
            {
                "/Acme/App/Comps/Root",
                "/Acme/Deep/Components/Sensor",
                "/Acme/Deep/If/IHistory",
                "/Acme/Deep/If/ICalc",
                "/Acme/Deep/AppTypes/History",
                "/Acme/Deep/AppTypes/Status",
                "/Acme/Deep/Impl/Level",
                "/Acme/Deep/Types/Word",
            }
        )
        # What makes the assertion above a closure and not a listing.
        assert "/Acme/Deep/AppTypes/Mode" not in reached

    def test_every_kind_that_takes_a_verdict_is_declared(self) -> None:
        """One declaration of each ``merge.LAYER_BY_TAG`` tag in one selected package; ``inside`` names each.

        A kind added to the verdict without a ``declare`` call fails by name. The three form tags are declared by no
        call: a form has no place in the closure, so a conflicting form group stays conflicting.
        """
        from swcraft_tools.arxml_import.merge import LAYER_BY_TAG
        from swcraft_tools.arxml_reader import (
            AppArrayDataTypeInfo,
            AppRecordDataTypeInfo,
            RecordElementInfo,
        )

        model = ImportModel(source_path="inline")
        path_by_tag: dict[str, str] = {}

        path_by_tag["SW-BASE-TYPE"] = "/Acme/App/Word"
        model.sw_base_types.append(make_base_type_info("/Acme/App/Word", "Word"))
        path_by_tag["IMPLEMENTATION-DATA-TYPE"] = "/Acme/App/Level"
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/App/Level",
                name="Level",
                category="VALUE",
                base_type_ref="/Acme/App/Word",
                impl_type_ref=None,
                description="",
            )
        )
        path_by_tag["APPLICATION-PRIMITIVE-DATA-TYPE"] = "/Acme/App/Mode"
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(path="/Acme/App/Mode", name="Mode", compu_method_ref=None, description="")
        )
        path_by_tag["DATA-TYPE-MAPPING-SET"] = "/Acme/App/Maps"
        model.data_type_mapping_sets.append(
            DataTypeMappingSetInfo(
                path="/Acme/App/Maps",
                name="Maps",
                maps=[DataTypeMapInfo(application_ref="/Acme/App/Mode", implementation_ref="/Acme/App/Level")],
            )
        )
        path_by_tag["APPLICATION-RECORD-DATA-TYPE"] = "/Acme/App/Status"
        model.app_record_data_types.append(
            AppRecordDataTypeInfo(
                path="/Acme/App/Status",
                name="Status",
                elements=[RecordElementInfo(name="level", type_ref="/Acme/App/Level")],
                description="",
            )
        )
        path_by_tag["APPLICATION-ARRAY-DATA-TYPE"] = "/Acme/App/History"
        model.app_array_data_types.append(
            AppArrayDataTypeInfo(
                path="/Acme/App/History",
                name="History",
                element_type_ref="/Acme/App/Status",
                max_number_of_elements=4,
                description="",
            )
        )
        path_by_tag["SENDER-RECEIVER-INTERFACE"] = "/Acme/App/ISig"
        model.sr_interfaces.append(make_sr_interface_info("/Acme/App/ISig", "ISig", type_ref="/Acme/App/History"))
        path_by_tag["CLIENT-SERVER-INTERFACE"] = "/Acme/App/ICalc"
        model.cs_interfaces.append(
            CSInterfaceInfo(
                path="/Acme/App/ICalc",
                name="ICalc",
                description="",
                operations=[
                    CSOperationInfo(
                        name="compute",
                        arguments=[CSArgumentInfo(name="request", type_ref="/Acme/App/Level", direction="IN")],
                    )
                ],
            )
        )
        path_by_tag["APPLICATION-SW-COMPONENT-TYPE"] = "/Acme/App/Sensor"
        model.swcs.append(
            make_swc_info(
                "/Acme/App/Sensor",
                "Sensor",
                [make_port_info("/Acme/App/Sensor/rSig", "rSig", "R-PORT-PROTOTYPE", "/Acme/App/ISig")],
            )
        )
        path_by_tag["COMPOSITION-SW-COMPONENT-TYPE"] = "/Acme/App/Root"
        path_by_tag["ASSEMBLY-SW-CONNECTOR"] = "/Acme/App/Root/Wire"
        model.compositions.append(
            CompositionInfo(
                path="/Acme/App/Root",
                name="Root",
                description="",
                ports=[],
                prototypes=[
                    ComponentPrototypeInfo(
                        path="/Acme/App/Root/sensor",
                        name="sensor",
                        type_ref="/Acme/App/Sensor",
                        dest=APPLICATION_DEST,
                    )
                ],
                assembly_connectors=[
                    AssemblyConnectorInfo(
                        path="/Acme/App/Root/Wire",
                        name="Wire",
                        provider=ConnectorPortRef(
                            component_ref="/Acme/App/Root/sensor", port_ref="/Acme/App/Sensor/rSig"
                        ),
                        requester=ConnectorPortRef(
                            component_ref="/Acme/App/Root/sensor", port_ref="/Acme/App/Sensor/rSig"
                        ),
                    )
                ],
                delegation_connectors=[],
            )
        )

        assert set(path_by_tag) == set(LAYER_BY_TAG) - {"UNIT", "COMPU-METHOD", "DATA-CONSTR"}, (
            "every tag that takes a verdict needs a declaration in this model, and a declare() "
            "call in `selection_reach`"
        )

        inside, reached = _reach(model, {"App"})

        assert inside == set(path_by_tag.values())
        # The connector joins the closure by containment in its composition.
        assert "/Acme/App/Root/Wire" in reached

    def test_the_walk_terminates_on_a_cycle(self) -> None:
        """The already-reached guard stops the walk on two implementation types naming each other."""

        model = ImportModel(source_path="inline")
        for left, right in (("A", "B"), ("B", "A")):
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=f"/Acme/Deep/Impl/{left}",
                    name=left,
                    category="TYPE_REFERENCE",
                    base_type_ref=None,
                    impl_type_ref=f"/Acme/Deep/Impl/{right}",
                    description="",
                )
            )
        model.swcs.append(make_swc_info("/Acme/App/Components/Sensor", "Sensor", []))
        model.impl_data_types[0].impl_type_ref = "/Acme/Deep/Impl/B"
        model.swcs[0] = make_swc_info(
            "/Acme/App/Components/Sensor",
            "Sensor",
            [make_port_info("/Acme/App/Components/Sensor/rA", "rA", "R-PORT-PROTOTYPE", "/Acme/Deep/Impl/A")],
        )

        _inside, reached = _reach(model, {"App"})

        assert reached == frozenset({"/Acme/App/Components/Sensor", "/Acme/Deep/Impl/A", "/Acme/Deep/Impl/B"})

    def _mapping_set_model(self, generic_target_name: str) -> ImportModel:
        """One selected primitive whose set carries a generic entry first and its twin last.

        *generic_target_name* equal to the twin's puts the generic target in the twin's group; different, its own.
        """
        from swcraft_tools.arxml_reader import DataTypeMapInfo, DataTypeMappingSetInfo

        model = ImportModel(source_path="inline")
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Deep/Impl/Raw",
                name="Raw",
                category="VALUE",
                base_type_ref="/Acme/Deep/Types/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Other/Impl/Fallback",
                name=generic_target_name,
                category="VALUE",
                base_type_ref="/Acme/Other/Types/Octet",
                impl_type_ref=None,
                description="",
            )
        )
        model.sw_base_types.append(make_base_type_info("/Acme/Deep/Types/Word", "Word"))
        model.sw_base_types.append(make_base_type_info("/Acme/Other/Types/Octet", "Octet"))
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(path="/Acme/App/Types/Raw", name="Raw", compu_method_ref=None, description="")
        )
        model.data_type_mapping_sets.append(
            DataTypeMappingSetInfo(
                path="/Acme/App/Maps/Set",
                name="Set",
                maps=[
                    DataTypeMapInfo(
                        application_ref="/Acme/App/Types/Raw",
                        implementation_ref="/Acme/Other/Impl/Fallback",
                    ),
                    DataTypeMapInfo(application_ref="/Acme/App/Types/Raw", implementation_ref="/Acme/Deep/Impl/Raw"),
                ],
            )
        )
        model.sr_interfaces.append(make_sr_interface_info("/Acme/App/If/IRaw", "IRaw", type_ref="/Acme/App/Types/Raw"))
        model.swcs.append(
            make_swc_info(
                "/Acme/App/Components/Sensor",
                "Sensor",
                [make_port_info("/Acme/App/Components/Sensor/rRaw", "rRaw", "R-PORT-PROTOTYPE", "/Acme/App/If/IRaw")],
            )
        )
        return model

    def test_an_application_primitives_fall_back_mapping_target_is_an_edge_too(self) -> None:
        """Every ``DATA-TYPE-MAP`` target the mapping layer can come to rest on is an edge.

        A twin narrowed to another member registers nothing and the layer falls through to the generic entry, so that
        entry and its base type must be reached too.
        """

        _inside, reached = _reach(self._mapping_set_model("Fallback"), {"App"})

        assert reached == frozenset(
            {
                "/Acme/App/Components/Sensor",
                "/Acme/App/If/IRaw",
                "/Acme/App/Types/Raw",
                "/Acme/Deep/Impl/Raw",
                "/Acme/Other/Impl/Fallback",
                "/Acme/Deep/Types/Word",
                "/Acme/Other/Types/Octet",
            }
        )

    def test_a_fall_back_inside_the_twins_own_group_is_not_a_second_edge(self) -> None:
        """A generic target in the twin's own group is not a second edge.

        Reaching two members keeps the group conflicting, so declaring both would drop the member one edge re-admits.
        """

        _inside, reached = _reach(self._mapping_set_model("Raw"), {"App"})

        assert reached == frozenset(
            {
                "/Acme/App/Components/Sensor",
                "/Acme/App/If/IRaw",
                "/Acme/App/Types/Raw",
                "/Acme/Deep/Impl/Raw",
                "/Acme/Deep/Types/Word",
                # Not `/Acme/Other/Impl/Fallback`, the second member of the
                # twin's own group, nor the base type under it.
            }
        )

    @pytest.mark.parametrize(
        ("selection", "member", "member_base"),
        [
            pytest.param(
                {"App", "Other"},
                "/Acme/Other/Impl/Fallback",
                "/Acme/Other/Types/Octet",
                id="the-packages-name-the-fall-back",
            ),
            pytest.param(
                {"App", "Deep"},
                "/Acme/Deep/Impl/Raw",
                "/Acme/Deep/Types/Word",
                id="the-packages-name-the-twin",
            ),
        ],
    )
    def test_the_one_group_exception_declares_the_member_the_packages_name(
        self, selection: set[str], member: str, member_base: str
    ) -> None:
        """Of one group's two candidates the walk declares the member the packages name.

        Guards a defect where the walk followed the twin's base type, narrowing a downstream group to an unwritten
        member.
        """

        _inside, reached = _reach(self._mapping_set_model("Raw"), selection)

        assert reached == frozenset(
            {
                "/Acme/App/Components/Sensor",
                "/Acme/App/If/IRaw",
                "/Acme/App/Types/Raw",
                member,
                member_base,
            }
        )

    def test_a_one_group_pair_the_packages_name_both_of_is_no_edge_at_all(self) -> None:
        """Both members named: the group stays conflicting, so the primitive rests on none and there is no edge."""

        _inside, reached = _reach(self._mapping_set_model("Raw"), {"App", "Deep", "Other"})

        assert reached == frozenset(
            {
                "/Acme/App/Components/Sensor",
                "/Acme/App/If/IRaw",
                "/Acme/App/Types/Raw",
            }
        )

    @staticmethod
    def _merged_one_group_model() -> ImportModel:
        """A merged one-group row with both members named, over a conflicting group one singleton further down.

        ``Word``'s two identical implementation declarations merge and rest on the singleton ``/Acme/Shared/Level``,
        which rests on one member of the conflicting ``Speed`` group, a group with no member inside a selected
        package. Edge inheritance does not reach past the singleton, so the merged group keeps its verdict.
        """
        from swcraft_tools.arxml_reader import DataTypeMapInfo, DataTypeMappingSetInfo

        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Bits/Uint16", "Uint16", size=16))
        model.sw_base_types.append(make_base_type_info("/Acme/Bits/Uint32", "Uint32", size=32))
        for path, base in (("/Acme/TreeX/Speed", "/Acme/Bits/Uint16"), ("/Acme/TreeY/Speed", "/Acme/Bits/Uint32")):
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=path,
                    name="Speed",
                    category="VALUE",
                    base_type_ref=base,
                    impl_type_ref=None,
                    description="",
                )
            )
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Shared/Level",
                name="Level",
                category="TYPE_REFERENCE",
                base_type_ref=None,
                impl_type_ref="/Acme/TreeX/Speed",
                description="",
            )
        )
        for path in ("/Acme/Selected/TreeA/Word", "/Acme/Selected/TreeB/Word"):
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=path,
                    name="Word",
                    category="TYPE_REFERENCE",
                    base_type_ref=None,
                    impl_type_ref="/Acme/Shared/Level",
                    description="",
                )
            )
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(path="/Acme/Selected/App/Word", name="Word", compu_method_ref=None, description="")
        )
        model.data_type_mapping_sets.append(
            DataTypeMappingSetInfo(
                path="/Acme/Selected/Maps/Set",
                name="Set",
                # One entry, so the twin and the generic entry are one path, a
                # member of the merged pair above.
                maps=[
                    DataTypeMapInfo(
                        application_ref="/Acme/Selected/App/Word",
                        implementation_ref="/Acme/Selected/TreeA/Word",
                    )
                ],
            )
        )
        model.sr_interfaces.append(
            make_sr_interface_info("/Acme/Selected/If/IWord", "IWord", type_ref="/Acme/Selected/App/Word")
        )
        model.swcs.append(
            make_swc_info(
                "/Acme/Selected/Components/Sensor",
                "Sensor",
                [
                    make_port_info(
                        "/Acme/Selected/Components/Sensor/rWord", "rWord", "R-PORT-PROTOTYPE", "/Acme/Selected/If/IWord"
                    )
                ],
            )
        )
        return model

    def test_a_merged_one_group_pair_the_packages_name_both_of_is_still_an_edge(self) -> None:
        """A merged group both of whose members are named is still an edge, at its primary.

        Guards a defect where the walk answered *no edge* and never reached the singleton or the group below it.
        """
        _inside, reached = _reach(self._merged_one_group_model(), {"Selected"})

        assert reached == frozenset(
            {
                "/Acme/Selected/Components/Sensor",
                "/Acme/Selected/If/IWord",
                "/Acme/Selected/App/Word",
                # The merged group's primary, and on through what it rests on.
                "/Acme/Selected/TreeA/Word",
                "/Acme/Shared/Level",
                "/Acme/TreeX/Speed",
                "/Acme/Bits/Uint16",
            }
        )

    def test_the_merged_pairs_edge_re_admits_the_group_below_the_singleton(self) -> None:
        """The merged pair's edge narrows the conflicting group below the singleton.

        Without it the conflict line would name a declaration from a package the user excluded.
        """
        from swcraft_tools.arxml_import.merge import SELECTED, narrow_to_selection

        model = self._merged_one_group_model()
        inside, reached = _reach(model, {"Selected"})
        narrowed = narrow_to_selection(decide_merges(model), selected=inside, reached=reached)

        speed = group_named(narrowed, "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed")
        assert (speed.verdict, speed.selected_path) == (SELECTED, "/Acme/TreeX/Speed")
        assert group_named(narrowed, "implementation_types/IMPLEMENTATION-DATA-TYPE/Word").verdict == MERGED

    def test_a_group_the_packages_keep_at_a_third_member_is_no_edge_either(self) -> None:
        """The group is read whole: kept at a third named member, neither the twin nor the generic entry is an edge."""

        model = self._mapping_set_model("Raw")
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Third/Impl/Raw",
                name="Raw",
                category="VALUE",
                base_type_ref="/Acme/Third/Types/Byte",
                impl_type_ref=None,
                description="",
            )
        )
        model.sw_base_types.append(make_base_type_info("/Acme/Third/Types/Byte", "Byte"))

        _inside, reached = _reach(model, {"App", "Third"})

        assert reached == frozenset(
            {
                "/Acme/App/Components/Sensor",
                "/Acme/App/If/IRaw",
                "/Acme/App/Types/Raw",
            }
        )

    def _one_group_model_whose_twin_cannot_register(self, trigger: str) -> ImportModel:
        """:meth:`_mapping_set_model`'s one-group row with the twin broken so rows 1-3 register nothing for it.

        Two triggers, so the branch is tied to neither: a base type without ``BASE-TYPE-SIZE`` and an unmapped
        ``CATEGORY``.
        """
        model = self._mapping_set_model("Raw")
        if trigger == "an-unregisterable-base-type":
            # `/Acme/Deep/Types/Word`, the twin's own base type.
            model.sw_base_types[0].size = None
        else:
            model.impl_data_types[0].category = "STRUCTURE"
        return model

    @pytest.mark.parametrize(
        "trigger",
        [
            pytest.param("an-unregisterable-base-type", id="an-unregisterable-base-type"),
            pytest.param("an-unsupported-category", id="an-unsupported-category"),
        ],
    )
    def test_the_one_group_exception_declares_the_member_the_declarations_say_registers(self, trigger: str) -> None:
        """A twin the declarations say registers nothing yields to the generic entry.

        Declaring the twin would exclude the entry the layer falls through to, losing the primitive and its ports.
        """
        from swcraft_tools.arxml_import.merge import SELECTED, narrow_to_selection

        model = self._one_group_model_whose_twin_cannot_register(trigger)
        inside, reached = _reach(model, {"App"})

        assert reached == frozenset(
            {
                "/Acme/App/Components/Sensor",
                "/Acme/App/If/IRaw",
                "/Acme/App/Types/Raw",
                "/Acme/Other/Impl/Fallback",
                "/Acme/Other/Types/Octet",
            }
        )
        narrowed = narrow_to_selection(decide_merges(model), selected=inside, reached=reached)
        group = group_named(narrowed, "implementation_types/IMPLEMENTATION-DATA-TYPE/Raw")
        assert (group.verdict, group.selected_path) == (SELECTED, "/Acme/Other/Impl/Fallback")

    @pytest.mark.parametrize(
        "break_the_fallback_too",
        [
            pytest.param(False, id="the-twin-registers"),
            pytest.param(True, id="neither-member-registers"),
        ],
    )
    def test_the_one_group_exception_stays_with_the_twin_unless_told_otherwise(
        self, break_the_fallback_too: bool
    ) -> None:
        """The walk leaves the twin only when the twin registers nothing and the fallback registers."""
        model = self._mapping_set_model("Raw")
        if break_the_fallback_too:
            model.sw_base_types[0].size = None
            model.sw_base_types[1].size = None

        _inside, reached = _reach(model, {"App"})

        assert reached == frozenset(
            {
                "/Acme/App/Components/Sensor",
                "/Acme/App/If/IRaw",
                "/Acme/App/Types/Raw",
                "/Acme/Deep/Impl/Raw",
                "/Acme/Deep/Types/Word",
            }
        )

    def test_two_candidates_in_two_groups_are_both_walked_over_reach_and_all(self) -> None:
        """A known limit: two candidates in two groups are both walked, over-reaching one group deeper.

        ``SHORT-NAME`` equality cannot answer which branch the layer takes; closing it needs the un-narrowed verdict
        passed into the walk.
        """
        from swcraft_tools.arxml_import.merge import narrow_to_selection
        from swcraft_tools.arxml_reader import DataTypeMapInfo, DataTypeMappingSetInfo

        model = ImportModel(source_path="inline")
        for path, name, base in (
            ("/Acme/Deep/Impl/Raw", "Raw", "/Acme/Deep/Types/Word"),
            ("/Acme/Other/Impl/Fallback", "Fallback", "/Acme/Other/Types/Word"),
        ):
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=path,
                    name=name,
                    category="VALUE",
                    base_type_ref=base,
                    impl_type_ref=None,
                    description="",
                )
            )
        # One name, two sizes: a conflicting group under BOTH candidates.
        model.sw_base_types.append(make_base_type_info("/Acme/Deep/Types/Word", "Word", size=8))
        model.sw_base_types.append(make_base_type_info("/Acme/Other/Types/Word", "Word", size=32))
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(path="/Acme/App/Types/Raw", name="Raw", compu_method_ref=None, description="")
        )
        model.data_type_mapping_sets.append(
            DataTypeMappingSetInfo(
                path="/Acme/App/Maps/Set",
                name="Set",
                maps=[
                    DataTypeMapInfo(
                        application_ref="/Acme/App/Types/Raw",
                        implementation_ref="/Acme/Other/Impl/Fallback",
                    ),
                    DataTypeMapInfo(application_ref="/Acme/App/Types/Raw", implementation_ref="/Acme/Deep/Impl/Raw"),
                ],
            )
        )
        model.sr_interfaces.append(make_sr_interface_info("/Acme/App/If/IRaw", "IRaw", type_ref="/Acme/App/Types/Raw"))
        model.swcs.append(
            make_swc_info(
                "/Acme/App/Components/Sensor",
                "Sensor",
                [make_port_info("/Acme/App/Components/Sensor/rRaw", "rRaw", "R-PORT-PROTOTYPE", "/Acme/App/If/IRaw")],
            )
        )

        inside, reached = _reach(model, {"App"})

        assert {"/Acme/Deep/Types/Word", "/Acme/Other/Types/Word"} <= reached
        narrowed = narrow_to_selection(decide_merges(model), selected=inside, reached=reached)
        assert group_named(narrowed, "base_types/SW-BASE-TYPE/Word").verdict == CONFLICTING

    def test_narrowing_leaves_a_merged_group_alone(self) -> None:
        """``narrow_to_selection`` over both verdicts narrows the conflicting group and keeps the merged one."""
        from swcraft_tools.arxml_import.merge import SELECTED, narrow_to_selection

        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/TreeA/Types/Flag", "Flag"))
        model.sw_base_types.append(make_base_type_info("/Acme/TreeB/Types/Flag", "Flag"))
        model.sw_base_types.append(make_base_type_info("/Acme/TreeA/Types/Speed", "Speed", size=8))
        model.sw_base_types.append(make_base_type_info("/Acme/TreeB/Types/Speed", "Speed", size=16))

        decisions = decide_merges(model)
        assert group_named(decisions, "base_types/SW-BASE-TYPE/Flag").verdict == MERGED
        assert group_named(decisions, "base_types/SW-BASE-TYPE/Speed").verdict == CONFLICTING

        narrowed = narrow_to_selection(
            decisions,
            selected=frozenset({"/Acme/TreeA/Types/Flag", "/Acme/TreeA/Types/Speed"}),
            reached=frozenset(),
        )

        assert group_named(narrowed, "base_types/SW-BASE-TYPE/Flag").verdict == MERGED
        speed = group_named(narrowed, "base_types/SW-BASE-TYPE/Speed")
        assert (speed.verdict, speed.selected_path) == (SELECTED, "/Acme/TreeA/Types/Speed")


# Ways the comparison or the mapping could read a difference that is not one,
# and a silent drop


class TestAMergedGroupsOtherMemberIsNeverRegisteredUnderAnInventedName:
    """``register_twin`` resolves the implementation path through the merge.

    Guards a defect where an entry naming a non-primary member re-registered it under ``_app``, overriding the merge.
    """

    @staticmethod
    def _model(mapped_onto: str) -> ImportModel:
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Acme/Common/Word", "Word"))
        for tree in ("Left", "Right"):
            model.impl_data_types.append(
                ImplDataTypeInfo(
                    path=f"/Acme/{tree}/Speed",
                    name="Speed",
                    category="VALUE",
                    base_type_ref="/Acme/Common/Word",
                    impl_type_ref=None,
                    description="",
                )
            )
        model.app_primitive_data_types.append(
            AppPrimitiveDataTypeInfo(
                path="/Acme/App/Speed",
                name="Speed",
                compu_method_ref=None,
                description="",
            )
        )
        model.data_type_mapping_sets.append(
            DataTypeMappingSetInfo(
                path="/Acme/Maps/Map1",
                name="Map1",
                maps=[DataTypeMapInfo(application_ref="/Acme/App/Speed", implementation_ref=mapped_onto)],
            )
        )
        model.sr_interfaces.append(make_sr_interface_info("/Acme/If/ISpeed", "ISpeed", type_ref="/Acme/App/Speed"))
        return model

    @pytest.mark.parametrize("mapped_onto", ["/Acme/Left/Speed", "/Acme/Right/Speed"])
    def test_the_twin_collapses_onto_the_merged_name_whichever_member_is_mapped(self, mapped_onto: str) -> None:
        decisions, data_types, registry, _skips, interfaces, _iface_skips = map_through_interfaces(
            self._model(mapped_onto)
        )

        assert group_named(decisions, "implementation_types/IMPLEMENTATION-DATA-TYPE/Speed").verdict == MERGED
        assert registry.resolve("/Acme/Left/Speed") == "Speed"
        assert registry.resolve("/Acme/Right/Speed") == "Speed"
        assert registry.resolve("/Acme/App/Speed") == "Speed"
        assert [dt.name for dt in data_types] == ["Word", "Speed"]
        # No rename: a group reported MERGED may not also be reported renamed.
        assert registry.source_names == {}
        assert [(iface.name, iface.data_elements[0].implementation_type) for iface in interfaces] == [
            ("ISpeed", "Speed")
        ]


class TestASelectedConnectorGroupsExcludedMemberIsReported:
    """The connector member a ``--packages`` selection did not keep gets a report line.

    Its composition can still enter through the closure, but ``connectors/`` is flat, so the line is what is owed.
    """

    @staticmethod
    def _model() -> ImportModel:
        """Two differently named compositions, each with a connector ``Wire``, placed by one root.

        Same-named compositions would form a group and narrow whole; the connector key has no composition in it.
        """
        model = ImportModel(source_path="inline")
        model.sw_base_types.append(make_base_type_info("/Common/Word", "Word"))
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Common/Count",
                name="Count",
                category="VALUE",
                base_type_ref="/Common/Word",
                impl_type_ref=None,
                description="",
            )
        )
        model.sr_interfaces.append(make_sr_interface_info("/Common/ISig", "ISig", type_ref="/Common/Count"))
        model.swcs.append(
            make_swc_info(
                "/Common/SwcX",
                "SwcX",
                [make_port_info("/Common/SwcX/pOut", "pOut", "P-PORT-PROTOTYPE", "/Common/ISig")],
            )
        )
        model.swcs.append(
            make_swc_info(
                "/Common/SwcY", "SwcY", [make_port_info("/Common/SwcY/rIn", "rIn", "R-PORT-PROTOTYPE", "/Common/ISig")]
            )
        )
        for package, composition, provider, requester in (
            ("PkgA", "CompA", "mX", "mY"),
            ("PkgB", "CompB", "mP", "mQ"),
        ):
            model.compositions.append(
                CompositionInfo(
                    path=f"/{package}/{composition}",
                    name=composition,
                    description="",
                    ports=[],
                    prototypes=[
                        ComponentPrototypeInfo(
                            path=f"/{package}/{composition}/{provider}",
                            name=provider,
                            type_ref="/Common/SwcX",
                            dest=APPLICATION_DEST,
                        ),
                        ComponentPrototypeInfo(
                            path=f"/{package}/{composition}/{requester}",
                            name=requester,
                            type_ref="/Common/SwcY",
                            dest=APPLICATION_DEST,
                        ),
                    ],
                    assembly_connectors=[
                        AssemblyConnectorInfo(
                            path=f"/{package}/{composition}/Wire",
                            name="Wire",
                            provider=ConnectorPortRef(
                                component_ref=f"/{package}/{composition}/{provider}",
                                port_ref="/Common/SwcX/pOut",
                            ),
                            requester=ConnectorPortRef(
                                component_ref=f"/{package}/{composition}/{requester}",
                                port_ref="/Common/SwcY/rIn",
                            ),
                        )
                    ],
                    delegation_connectors=[],
                )
            )
        model.compositions.append(
            CompositionInfo(
                path="/Common/Top",
                name="Top",
                description="",
                ports=[],
                prototypes=[
                    ComponentPrototypeInfo(
                        path="/Common/Top/a",
                        name="a",
                        type_ref="/PkgA/CompA",
                        dest="COMPOSITION-SW-COMPONENT-TYPE",
                    ),
                    ComponentPrototypeInfo(
                        path="/Common/Top/b",
                        name="b",
                        type_ref="/PkgB/CompB",
                        dest="COMPOSITION-SW-COMPONENT-TYPE",
                    ),
                ],
                assembly_connectors=[],
                delegation_connectors=[],
            )
        )
        return model

    def test_the_excluded_member_is_skipped_with_a_reason_naming_the_kept_one(self) -> None:
        from swcraft_tools.arxml_import.merge import SELECTED, narrow_to_selection

        model = self._model()
        decisions = decide_merges(model)
        assert group_named(decisions, "connectors/ASSEMBLY-SW-CONNECTOR/Wire").verdict == CONFLICTING

        narrowed = narrow_to_selection(
            decisions,
            selected=frozenset({"/PkgA/CompA", "/PkgA/CompA/Wire"}),
            reached=frozenset(),
        )
        assert group_named(narrowed, "connectors/ASSEMBLY-SW-CONNECTOR/Wire").verdict == SELECTED

        forms: list = []
        data_types, registry, _dt_skips = map_data_types(model, merges=narrowed, elements=forms)
        interfaces, iface_skips = map_interfaces(
            ExportDecisions(model, merges=narrowed), registry, data_types, elements=forms
        )
        swcs, swc_skips = map_swcs(
            ExportDecisions(model, merges=narrowed),
            MappedInterfaces(interfaces, iface_skips),
            port_inits={},
            variable_types={},
        )
        mapped, composition_skips = map_compositions(
            ExportDecisions(model, merges=narrowed),
            swcs,
            MappedInterfaces(interfaces, iface_skips),
            registry,
            swc_skip_log=swc_skips,
        )

        # The composition holding the excluded member is kept.
        assert sorted(composition.name for composition in mapped.compositions) == ["CompA", "CompB", "Top"]
        assert [connector.name for connector in mapped.connectors] == ["Wire"]
        excluded = [entry for entry in composition_skips if entry.path == "/PkgB/CompB/Wire"]
        assert len(excluded) == 1
        assert excluded[0].tag == "ASSEMBLY-SW-CONNECTOR"
        # The kept declaration, the contested name and this one's composition.
        assert "/PkgA/CompA/Wire" in excluded[0].reason
        assert "'Wire'" in excluded[0].reason
        assert "'CompB'" in excluded[0].reason
