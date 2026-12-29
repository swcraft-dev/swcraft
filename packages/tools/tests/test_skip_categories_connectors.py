"""Skip categories on connectors and compositions, chain inheritance, and the gate over every record site.

Each record site chooses its category and its effect where the entry is recorded. A same-direction assembly is
``[TPS_SWCT_01113]`` unless its ends' declared interface kinds differ (``[constr_1036]``); SWCraft's own flatter
name spaces stay section 2; a chained entry inherits its root's category, a section-1 root included.
"""

from __future__ import annotations

import ast
import functools
from collections import Counter
from pathlib import Path

import pytest
from arxml_import_shapes_support import raw_element
from component_import_support import export_target
from project_support import init_project
from skip_category_support import (
    ACME_COUNTER_REF,
    ACME_UINT8_REF,
    CATEGORY_EXPORT_DEFECT,
    CATEGORY_NOT_SUPPORTED,
    PACKAGE_ROOT,
    SWC_PATH,
    assert_duplicate_under_one_parent,
    com_spec_model,
    one_swc_skip,
    operation_event,
    runnable,
    swc_model,
    write_access,
)
from swcraft_tools.arxml_import import (
    ExportDecisions,
    MappedInterfaces,
    map_compositions,
    map_data_types,
    map_interfaces,
    map_swcs,
)
from swcraft_tools.arxml_import.merge import (
    CONFLICTING,
    LAYER_INTERFACES,
    chained_reason,
    narrow_to_selection,
    record_chained_to,
)
from swcraft_tools.arxml_import.merge_verdict import decide_merges
from swcraft_tools.arxml_import.type_mapping import UNNAMED_MEMBER, map_mapping_sets
from swcraft_tools.arxml_import.unresolved import ExternalStub, UnresolvedReferences
from swcraft_tools.arxml_reader import (
    AppArrayDataTypeInfo,
    AppPrimitiveDataTypeInfo,
    AppRecordDataTypeInfo,
    AssemblyConnectorInfo,
    ComponentPrototypeInfo,
    ConnectorPortRef,
    CSArgumentInfo,
    CSInterfaceInfo,
    CSOperationInfo,
    DataTypeMappingSetInfo,
    DelegationConnectorInfo,
    ImplDataTypeInfo,
    ImplSubElementInfo,
    ImportModel,
    RecordElementInfo,
    SkipCategory,
    SkipEntry,
    SkipLog,
    SRDataElementInfo,
    SRInterfaceInfo,
    StandardRule,
    SwBaseTypeInfo,
    SwcPortInfo,
    blank_short_name,
    duplicate_name_reason,
    not_supported,
    read_arxml,
)
from swcraft_tools.component_exchange import LossyComponentImportError, import_component
from test_arxml_import_compositions import (
    COMPOSITION_DEST,
    _a_composition_named_like_a_component,
    _add_swc,
    _base_inline_model,
    _composition_info,
    _map_full,
    _prototype,
)

# ---------------------------------------------------------------------------
# Connectors and compositions: the section-1 families on a connector or a
# delegation, the outside-the-file halves, and SWCraft's own name spaces
# staying section 2
# ---------------------------------------------------------------------------

_COMP = "/Pkg/Compositions/Comp1"
_PROTO_A = f"{_COMP}/SwcA_1"
_PROTO_B = f"{_COMP}/SwcB_1"
_PORT_A = "/Pkg/Components/SwcA/pA"
_PORT_B = "/Pkg/Components/SwcB/pB"
_STUB_TYPE = "/Vendor/Ext/ExtSwc"
_STUB_PROTO = f"{_COMP}/Ext"

_OF = SkipCategory.OUTSIDE_FILE


def _with_cs_interface(model: ImportModel) -> None:
    """``IServe``, one client-server interface of one operation, beside the shared ``ISig``."""
    model.cs_interfaces.append(
        CSInterfaceInfo(
            path="/Pkg/Interfaces/IServe",
            name="IServe",
            description="",
            operations=[
                CSOperationInfo(
                    name="Ping", arguments=[CSArgumentInfo(name="arg", type_ref="/Pkg/Types/Sig_impl", direction="IN")]
                )
            ],
        )
    )


def _end(component_ref: str, port_ref: str, dest: str | None = None, stated: str | None = None) -> ConnectorPortRef:
    return ConnectorPortRef(component_ref=component_ref, port_ref=port_ref, dest=dest, stated_direction=stated)


def _assembly(
    name: str, provider: ConnectorPortRef, requester: ConnectorPortRef, *, comp: str = _COMP
) -> AssemblyConnectorInfo:
    return AssemblyConnectorInfo(path=f"{comp}/{name}", name=name, provider=provider, requester=requester)


def _delegation(name: str, outer_port_ref: str | None, inner: ConnectorPortRef) -> DelegationConnectorInfo:
    return DelegationConnectorInfo(path=f"{_COMP}/{name}", name=name, inner=inner, outer_port_ref=outer_port_ref)


def _two_swcs(
    kind_a: str = "P-PORT-PROTOTYPE",
    kind_b: str = "R-PORT-PROTOTYPE",
    *,
    interface_a: str = "/Pkg/Interfaces/ISig",
    interface_b: str = "/Pkg/Interfaces/ISig",
) -> ImportModel:
    """``SwcA`` (port ``pA``) and ``SwcB`` (port ``pB``), each port on the interface given."""
    model, _paths = _base_inline_model()
    _with_cs_interface(model)
    _add_swc(model, "/Pkg/Components/SwcA", "SwcA", "pA", kind_a, interface_ref=interface_a)
    _add_swc(model, "/Pkg/Components/SwcB", "SwcB", "pB", kind_b, interface_ref=interface_b)
    return model


def _comp1(
    model: ImportModel,
    *,
    ports: list[SwcPortInfo] | None = None,
    prototypes: list[ComponentPrototypeInfo] | None = None,
    assembly: list[AssemblyConnectorInfo] | None = None,
    delegations: list[DelegationConnectorInfo] | None = None,
) -> None:
    """``Comp1``, the one root, placing ``SwcA`` and ``SwcB`` unless told otherwise."""
    model.compositions.append(
        _composition_info(
            _COMP,
            "Comp1",
            ports=ports,
            prototypes=prototypes
            if prototypes is not None
            else [
                _prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"),
                _prototype(_PROTO_B, "SwcB_1", "/Pkg/Components/SwcB"),
            ],
            assembly=assembly,
            delegations=delegations,
        )
    )


def _composition_skip(model: ImportModel, path: str) -> SkipEntry:
    _mapped, skips, _registry, _swcs = _map_full(model)
    (entry,) = [entry for entry in skips if entry.path == path]
    return entry


def _boundary_port(name: str, kind: str = "P-PORT-PROTOTYPE") -> SwcPortInfo:
    return SwcPortInfo(
        path=f"{_COMP}/{name}", name=name, kind=kind, interface_ref="/Pkg/Interfaces/ISig", description=""
    )


def _every_skip(model: ImportModel) -> list[SkipEntry]:
    """Every entry the five mappers record over *model*, with no merge or unresolved-reference policy."""
    forms: list = []
    data_types, registry, type_skips = map_data_types(model, elements=forms)
    _sets, set_skips = map_mapping_sets(model, registry, data_types)
    interfaces, iface_skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)
    swcs, swc_skips = map_swcs(
        ExportDecisions(model), MappedInterfaces(interfaces, iface_skips), port_inits={}, variable_types={}
    )
    _mapped, composition_skips = map_compositions(
        ExportDecisions(model), swcs, MappedInterfaces(interfaces, iface_skips), registry, swc_skip_log=swc_skips
    )
    return [*type_skips, *set_skips, *iface_skips, *swc_skips, *composition_skips]


_BLANK = "missing or blank SHORT-NAME"
_IMPL = "/Pkg/Types/Sig_impl"


def _blank_composition(model: ImportModel) -> None:
    """Placed inside ``Comp1``, so the root survives and the import goes on."""
    _comp1(
        model,
        prototypes=[
            _prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"),
            _prototype(f"{_COMP}/Blank_1", "Blank_1", "/Pkg/Compositions/", dest=COMPOSITION_DEST),
        ],
    )
    model.compositions.append(_composition_info("/Pkg/Compositions/", ""))


def _blank_prototype(model: ImportModel) -> None:
    _comp1(model, prototypes=[_prototype(f"{_COMP}/", "", "/Pkg/Components/SwcA")])


def _blank_connector(model: ImportModel) -> None:
    _comp1(model, assembly=[_assembly("", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))])


def _blank_delegation(model: ImportModel) -> None:
    _comp1(
        model,
        ports=[_boundary_port("pOuter")],
        delegations=[_delegation("", f"{_COMP}/pOuter", _end(_PROTO_A, _PORT_A))],
    )


def _blank_port(model: ImportModel) -> None:
    _add_swc(model, "/Pkg/Components/SwcC", "SwcC", "", "P-PORT-PROTOTYPE")


def _blank_component(model: ImportModel) -> None:
    _add_swc(model, "/Pkg/Components/", "", "pX", "P-PORT-PROTOTYPE")


def _blank_base_type(model: ImportModel) -> None:
    model.sw_base_types.append(
        SwBaseTypeInfo(path="/Pkg/Types/", name="", size=8, encoding="NONE", native_declaration="uint8", description="")
    )


def _blank_implementation_type(model: ImportModel) -> None:
    model.impl_data_types.append(
        ImplDataTypeInfo(
            path="/Pkg/Types/", name="", category="VALUE", base_type_ref="/Pkg/Types/uint8", impl_type_ref=None,
            description="",
        )
    )  # fmt: skip


def _blank_structure_member(model: ImportModel) -> None:
    member = ImplSubElementInfo(name="", category="TYPE_REFERENCE", impl_type_ref=_IMPL, base_type_ref=None)
    model.impl_data_types.append(
        ImplDataTypeInfo(
            path="/Pkg/Types/Pair", name="Pair", category="STRUCTURE", base_type_ref=None, impl_type_ref=None,
            description="", sub_elements=(member,),
        )
    )  # fmt: skip


def _blank_application_primitive(model: ImportModel) -> None:
    model.app_primitive_data_types.append(
        AppPrimitiveDataTypeInfo(path="/Pkg/AppTypes/", name="", compu_method_ref=None, description="")
    )


def _blank_record(model: ImportModel) -> None:
    model.app_record_data_types.append(
        AppRecordDataTypeInfo(
            path="/Pkg/AppTypes/", name="", elements=[RecordElementInfo(name="f", type_ref=_IMPL)], description=""
        )
    )


def _blank_record_element(model: ImportModel) -> None:
    model.app_record_data_types.append(
        AppRecordDataTypeInfo(
            path="/Pkg/AppTypes/Rec", name="Rec", elements=[RecordElementInfo(name="", type_ref=_IMPL)], description=""
        )
    )


def _blank_array(model: ImportModel) -> None:
    model.app_array_data_types.append(
        AppArrayDataTypeInfo(
            path="/Pkg/AppTypes/", name="", element_type_ref=_IMPL, max_number_of_elements=2, description=""
        )
    )


def _blank_mapping_set(model: ImportModel) -> None:
    model.data_type_mapping_sets.append(DataTypeMappingSetInfo(path="/Pkg/Maps/", name="", maps=[]))


def _blank_sr_interface(model: ImportModel) -> None:
    model.sr_interfaces.append(
        SRInterfaceInfo(
            path="/Pkg/Interfaces/",
            name="",
            description="",
            data_elements=[SRDataElementInfo(name="d", type_ref=_IMPL)],
        )
    )


def _blank_data_element(model: ImportModel) -> None:
    model.sr_interfaces.append(
        SRInterfaceInfo(
            path="/Pkg/Interfaces/IBlank",
            name="IBlank",
            description="",
            data_elements=[SRDataElementInfo(name="", type_ref=_IMPL)],
        )
    )


def _blank_cs_interface(model: ImportModel) -> None:
    model.cs_interfaces.append(
        CSInterfaceInfo(
            path="/Pkg/Interfaces/", name="", description="", operations=[CSOperationInfo(name="Op", arguments=[])]
        )
    )


def _blank_operation(model: ImportModel) -> None:
    model.cs_interfaces.append(
        CSInterfaceInfo(
            path="/Pkg/Interfaces/ICall",
            name="ICall",
            description="",
            operations=[CSOperationInfo(name="", arguments=[])],
        )
    )


def _blank_argument(model: ImportModel) -> None:
    argument = CSArgumentInfo(name="", type_ref=_IMPL, direction="IN")
    model.cs_interfaces.append(
        CSInterfaceInfo(
            path="/Pkg/Interfaces/ICall", name="ICall", description="",
            operations=[CSOperationInfo(name="Op", arguments=[argument])],
        )
    )  # fmt: skip


#: The nineteen missing or blank ``SHORT-NAME`` sites: (id, the mutation, the path, the tag, the unchanged sentence).
_BLANK_NAME_SITES = [
    (
        "composition",
        _blank_composition,
        "/Pkg/Compositions/",
        "COMPOSITION-SW-COMPONENT-TYPE",
        f"composition has {_BLANK}",
    ),
    (
        "component-prototype",
        _blank_prototype,
        f"{_COMP}/",
        "SW-COMPONENT-PROTOTYPE",
        f"component prototype has {_BLANK}",
    ),
    ("assembly-connector", _blank_connector, f"{_COMP}/", "ASSEMBLY-SW-CONNECTOR", f"connector has {_BLANK}"),
    ("delegation", _blank_delegation, f"{_COMP}/", "DELEGATION-SW-CONNECTOR", f"delegation has {_BLANK}"),
    ("port", _blank_port, "/Pkg/Components/SwcC/", "P-PORT-PROTOTYPE", f"port has {_BLANK}"),
    ("component", _blank_component, "/Pkg/Components/", "APPLICATION-SW-COMPONENT-TYPE", _BLANK),
    ("base-type", _blank_base_type, "/Pkg/Types/", "SW-BASE-TYPE", _BLANK),
    ("implementation-type", _blank_implementation_type, "/Pkg/Types/", "IMPLEMENTATION-DATA-TYPE", _BLANK),
    (
        "implementation-sub-element",
        _blank_structure_member,
        "/Pkg/Types/Pair",
        "IMPLEMENTATION-DATA-TYPE",
        f"STRUCTURE has a sub-element with {_BLANK}, and this release does not import it",
    ),
    (
        "application-primitive",
        _blank_application_primitive,
        "/Pkg/AppTypes/",
        "APPLICATION-PRIMITIVE-DATA-TYPE",
        _BLANK,
    ),
    ("application-record", _blank_record, "/Pkg/AppTypes/", "APPLICATION-RECORD-DATA-TYPE", _BLANK),
    (
        "record-element",
        _blank_record_element,
        "/Pkg/AppTypes/Rec",
        "APPLICATION-RECORD-DATA-TYPE",
        f"a record element has {_BLANK}",
    ),
    ("application-array", _blank_array, "/Pkg/AppTypes/", "APPLICATION-ARRAY-DATA-TYPE", _BLANK),
    ("mapping-set", _blank_mapping_set, "/Pkg/Maps/", "DATA-TYPE-MAPPING-SET", _BLANK),
    ("sr-interface", _blank_sr_interface, "/Pkg/Interfaces/", "SENDER-RECEIVER-INTERFACE", _BLANK),
    (
        "data-element",
        _blank_data_element,
        "/Pkg/Interfaces/IBlank",
        "SENDER-RECEIVER-INTERFACE",
        f"a data element has {_BLANK}",
    ),
    ("cs-interface", _blank_cs_interface, "/Pkg/Interfaces/", "CLIENT-SERVER-INTERFACE", _BLANK),
    (
        "operation",
        _blank_operation,
        f"/Pkg/Interfaces/ICall/{UNNAMED_MEMBER}",
        "CLIENT-SERVER-OPERATION",
        f"an operation has {_BLANK}",
    ),
    (
        "argument",
        _blank_argument,
        "/Pkg/Interfaces/ICall/Op",
        "CLIENT-SERVER-OPERATION",
        f"operation 'Op': an argument has {_BLANK}",
    ),
]


class TestAMissingOrBlankShortNameIsCited:
    """``[TPS_GST_00057]`` -- ``Referrable.shortName`` has multiplicity 1 and ``enforceMinMultiplicity``.

    Every site whose sentence reports a missing or blank ``SHORT-NAME`` records
    a defect of the export; each sentence is unchanged.
    """

    def test_the_sites_are_nineteen(self) -> None:
        assert len(_BLANK_NAME_SITES) == 19

    @pytest.mark.parametrize(
        ("mutate", "path", "tag", "reason"),
        [pytest.param(*site[1:], id=site[0]) for site in _BLANK_NAME_SITES],
    )
    def test_each_site(self, mutate, path: str, tag: str, reason: str) -> None:
        model = _two_swcs()
        mutate(model)
        entries = [entry for entry in _every_skip(model) if (entry.path, entry.tag) == (path, tag)]
        assert entries, f"no entry at {path} ({tag})"
        (entry,) = [entry for entry in entries if entry.reason == reason]
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.SHORT_NAME_REQUIRED)


class TestAComponentImportCitesABlankPortName:
    """``import component`` aborts on a blank port name, and lists it under *Defects of the export*."""

    def test_the_abort_names_the_rule_in_the_files_release(self, tmp_path: Path) -> None:
        _source, arxml = export_target(tmp_path)
        text = arxml.read_text(encoding="utf-8")
        assert text.count("<SHORT-NAME>rCalib</SHORT-NAME>") == 1
        arxml.write_text(
            text.replace("<SHORT-NAME>rCalib</SHORT-NAME>", "<SHORT-NAME></SHORT-NAME>"), encoding="utf-8", newline="\n"
        )
        project = init_project(tmp_path / "proj")
        with pytest.raises(LossyComponentImportError) as caught:
            import_component(str(arxml), str(project / "model"))
        line = (
            "R-PORT-PROTOTYPE /ComponentTypes/TargetSwc/ (R4.2.2 [TPS_GST_00057]): port has missing or blank SHORT-NAME"
        )
        assert line in caught.value.skip_lines
        assert f"Defects of the export (1; the file breaks a rule of the standard, cited): {line}" in str(caught.value)


class TestAConnectorEndBreaksTheInstanceReferenceRules:
    """Section 1 on an end: ``[TPS_GST_00162]`` for a target, ``[constr_2530]`` for a context."""

    def test_a_stub_end_whose_target_its_type_does_not_own(self) -> None:
        model = _two_swcs()
        ac = _assembly(
            "Ext_to_B",
            _end(_STUB_PROTO, "/Vendor/Other/ExtSwc/pOut", "P-PORT-PROTOTYPE", "provide"),
            _end(_PROTO_B, _PORT_B),
        )
        _comp1(
            model,
            prototypes=[
                _prototype(_PROTO_B, "SwcB_1", "/Pkg/Components/SwcB"),
                _prototype(_STUB_PROTO, "Ext", _STUB_TYPE),
            ],
            assembly=[ac],
        )
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.INSTANCE_REF_PATH)
        assert entry.reason == (
            "provider end: unresolved reference /Vendor/Other/ExtSwc/pOut (target port path is not owned by the "
            f"context component's type: member 'Ext' is the external stub 'ExtSwc_ext0' typed {_STUB_TYPE}; no port is "
            "minted from it)"
        )

    def test_a_mapped_members_end_naming_another_types_port(self) -> None:
        model = _two_swcs()
        ac = _assembly("A_to_B", _end(_PROTO_A, "/Pkg/Components/SwcB/pA"), _end(_PROTO_B, _PORT_B))
        _comp1(model, assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.INSTANCE_REF_PATH)
        assert entry.reason == (
            "provider end: unresolved reference /Pkg/Components/SwcB/pA (not a port of member 'SwcA_1's type 'SwcA')"
        )

    def test_a_context_component_that_is_not_a_member(self) -> None:
        model = _two_swcs()
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end("/Pkg/Compositions/Other/SwcB_1", _PORT_B))
        _comp1(model, assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.INSTANCE_REF_CONTEXT)
        assert (
            entry.reason
            == "requester end: unresolved reference /Pkg/Compositions/Other/SwcB_1 (not a member of 'Comp1')"
        )


class TestAConnectorOrDelegationBreaksAConnectionRule:
    def test_a_duplicate_connector_link(self) -> None:
        model = _two_swcs()
        first = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        second = _assembly("B_from_A", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        _comp1(model, assembly=[first, second])
        entry = _composition_skip(model, second.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.ONE_CONNECTOR_PER_PAIR)
        assert entry.reason.startswith("duplicate connector link SwcA.pA -> SwcB.pB inside composition 'Comp1'")

    def test_a_duplicate_delegation_link(self) -> None:
        model = _two_swcs()
        first = _delegation("D1", f"{_COMP}/pOuter", _end(_PROTO_A, _PORT_A))
        second = _delegation("D2", f"{_COMP}/pOuter", _end(_PROTO_A, _PORT_A))
        _comp1(model, ports=[_boundary_port("pOuter")], delegations=[first, second])
        entry = _composition_skip(model, second.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.ONE_CONNECTOR_PER_PAIR)
        assert entry.reason.startswith("duplicate delegation link pOuter -> SwcA_1.pA inside composition 'Comp1'")

    def test_a_delegation_between_a_provide_and_a_require_port(self) -> None:
        model = _two_swcs()
        deleg = _delegation("D1", f"{_COMP}/pOuter", _end(_PROTO_B, _PORT_B))
        _comp1(model, ports=[_boundary_port("pOuter")], delegations=[deleg])
        entry = _composition_skip(model, deleg.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.DELEGATION_SAME_KIND)
        assert "a delegation's two ports must declare the same direction" in entry.reason


_SR = "/Pkg/Interfaces/ISig"
_CS = "/Pkg/Interfaces/IServe"


class TestASameDirectionAssemblyIsCitedByItsEndsKinds:
    """Two declared interface kinds that differ are ``[constr_1036]``.

    Every other pair -- one kind on both ends, or an end whose interface the file does not declare -- is
    ``[TPS_SWCT_01113]``, one sentence."""

    SENTENCE = "resolved endpoints are both '{direction}' -- a connector needs exactly one provide and one require end"

    @pytest.mark.parametrize("interface", [_SR, _CS], ids=["sender-receiver", "client-server"])
    @pytest.mark.parametrize("kind", ["P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE"], ids=["provide", "require"])
    def test_one_kind_on_both_ends(self, kind: str, interface: str) -> None:
        entry = self._skip(kind, interface, interface)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.CONNECT_PROVIDE_TO_REQUIRE)
        direction = "provide" if kind.startswith("P") else "require"
        assert entry.reason == self.SENTENCE.format(direction=direction)

    @pytest.mark.parametrize(
        ("kind", "interface_a", "interface_b", "phrase"),
        [
            pytest.param(
                "P-PORT-PROTOTYPE",
                _SR,
                _CS,
                "one typed by a sender/receiver and one by a client/server interface",
                id="sr-provide-with-cs-provide",
            ),
            pytest.param(
                "R-PORT-PROTOTYPE",
                _CS,
                _SR,
                "one typed by a client/server and one by a sender/receiver interface",
                id="cs-require-with-sr-require",
            ),
        ],
    )
    def test_a_mixed_kind_pair_is_the_interface_kind_rule(
        self, kind: str, interface_a: str, interface_b: str, phrase: str
    ) -> None:
        entry = self._skip(kind, interface_a, interface_b)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.CONNECT_SAME_INTERFACE_KIND)
        direction = "provide" if kind.startswith("P") else "require"
        assert entry.reason == (
            f"resolved endpoints are both '{direction}', {phrase} -- ports typed by interfaces of different kinds "
            "cannot be connected"
        )

    @pytest.mark.parametrize("kind", ["P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE"], ids=["provide", "require"])
    def test_an_end_on_an_interface_the_file_does_not_declare(self, kind: str) -> None:
        """The measured shape: the undeclared interface is kept as its path."""
        model = _two_swcs(kind, kind, interface_b="/Bsw/Vendor/IGlobalTime")
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        _comp1(model, assembly=[ac])
        decisions = decide_merges(model)
        _mapped, skips, _registry, _swcs = _map_full_with_policy(model, decisions)
        (entry,) = [entry for entry in skips if entry.path == ac.path]
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.CONNECT_PROVIDE_TO_REQUIRE)
        direction = "provide" if kind.startswith("P") else "require"
        assert entry.reason == self.SENTENCE.format(direction=direction)

    @staticmethod
    def _skip(kind: str, interface_a: str, interface_b: str) -> SkipEntry:
        model = _two_swcs(kind, kind, interface_a=interface_a, interface_b=interface_b)
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        _comp1(model, assembly=[ac])
        return _composition_skip(model, ac.path)


def _map_full_with_policy(model: ImportModel, decisions):
    """``run_import``'s mapping order with both policies, so an undeclared interface is kept as its path."""
    unresolved = UnresolvedReferences(model, decisions)
    forms: list = []
    data_types, registry, _ = map_data_types(model, merges=decisions, unresolved=unresolved, elements=forms)
    interfaces, iface_skips = map_interfaces(
        ExportDecisions(model, merges=decisions, unresolved=unresolved), registry, data_types, elements=forms
    )
    swcs, swc_skips = map_swcs(
        ExportDecisions(model, merges=decisions, unresolved=unresolved),
        MappedInterfaces(interfaces, iface_skips),
        port_inits={},
        variable_types={},
    )
    mapped, skips = map_compositions(
        ExportDecisions(model, merges=decisions, unresolved=unresolved),
        swcs,
        MappedInterfaces(interfaces, iface_skips),
        registry,
        swc_skip_log=swc_skips,
    )
    return mapped, skips, registry, swcs


class TestADuplicateNameInsideOneComposition:
    """``[constr_2508]`` for a member or a connector SHORT-NAME of one composition, unless the file is variant-rich."""

    @pytest.mark.parametrize("variant_rich", [False, True])
    def test_a_duplicate_member_name(self, variant_rich: bool) -> None:
        model = _two_swcs()
        model.variant_rich = variant_rich
        twin = _prototype(f"{_COMP}/SwcA_1_twin", "SwcA_1", "/Pkg/Components/SwcB")
        _comp1(model, prototypes=[_prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"), twin])
        entry = _composition_skip(model, twin.path)
        assert_duplicate_under_one_parent(
            entry, "duplicate member name 'SwcA_1' in composition 'Comp1'", variant_rich=variant_rich
        )

    @pytest.mark.parametrize("variant_rich", [False, True])
    def test_a_duplicate_assembly_connector_name(self, variant_rich: bool) -> None:
        model = _two_swcs()
        model.variant_rich = variant_rich
        first = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        second = AssemblyConnectorInfo(
            path=f"{_COMP}/A_to_B_twin", name="A_to_B", provider=first.provider, requester=first.requester
        )
        _comp1(model, assembly=[first, second])
        entry = _composition_skip(model, second.path)
        assert_duplicate_under_one_parent(
            entry,
            f"duplicate connector SHORT-NAME 'A_to_B' inside composition 'Comp1' (already declared by {first.path})",
            variant_rich=variant_rich,
        )

    @pytest.mark.parametrize("variant_rich", [False, True])
    def test_a_delegation_named_like_a_connector_of_its_composition(self, variant_rich: bool) -> None:
        model = _two_swcs()
        model.variant_rich = variant_rich
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        deleg = DelegationConnectorInfo(
            path=f"{_COMP}/A_to_B_deleg", name="A_to_B", inner=_end(_PROTO_A, _PORT_A), outer_port_ref=f"{_COMP}/pOuter"
        )
        _comp1(model, ports=[_boundary_port("pOuter")], assembly=[ac], delegations=[deleg])
        entry = _composition_skip(model, deleg.path)
        assert_duplicate_under_one_parent(
            entry, "duplicate connector SHORT-NAME 'A_to_B' inside composition 'Comp1'", variant_rich=variant_rich
        )


class TestSwcraftsOwnNameSpacesStaySectionTwo:
    """A duplicate only in SWCraft's flatter name spaces is SWCraft's."""

    def test_one_connector_name_in_two_compositions(self) -> None:
        model = _two_swcs()
        inner = "/Pkg/Compositions/Comp2"
        model.compositions.append(
            _composition_info(
                inner,
                "Comp2",
                prototypes=[
                    _prototype(f"{inner}/SwcA_1", "SwcA_1", "/Pkg/Components/SwcA"),
                    _prototype(f"{inner}/SwcB_1", "SwcB_1", "/Pkg/Components/SwcB"),
                ],
                assembly=[
                    _assembly("A_to_B", _end(f"{inner}/SwcA_1", _PORT_A), _end(f"{inner}/SwcB_1", _PORT_B), comp=inner)
                ],
            )
        )
        _comp1(
            model,
            prototypes=[
                _prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"),
                _prototype(_PROTO_B, "SwcB_1", "/Pkg/Components/SwcB"),
                _prototype(f"{_COMP}/Comp2_1", "Comp2_1", inner, COMPOSITION_DEST),
            ],
            assembly=[_assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))],
        )
        entry = _composition_skip(model, f"{_COMP}/A_to_B")
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason.startswith("duplicate connector name 'A_to_B' (already produced by ")

    def test_a_composition_named_like_a_component_of_another_package_is_no_skip(self) -> None:
        assert [entry for entry in _every_skip(_a_composition_named_like_a_component()) if "SwcA" in entry.path] == []


class TestAComponentAndACompositionOfOnePackage:
    """``[constr_2508]`` for a composition declared beside a component of its name, unless the file is variant-rich."""

    @pytest.mark.parametrize("variant_rich", [False, True])
    def test_the_composition_is_skipped(self, variant_rich: bool) -> None:
        model = _a_composition_named_like_a_component("/Pkg/Components/SwcA")
        model.variant_rich = variant_rich
        entry = _composition_skip(model, "/Pkg/Components/SwcA")
        assert_duplicate_under_one_parent(
            entry,
            "duplicate component-type name 'SwcA' -- a composition and a component declared in one package "
            "(/Pkg/Components) share its name space -- this declaration is dropped",
            variant_rich=variant_rich,
        )


class TestAnUnresolvedEndIsSplitByWhatTheFileDeclares:
    """On a connector or a delegation: the chain half and the outside-the-file half."""

    def test_a_prototype_declared_nowhere_is_outside_the_file(self) -> None:
        model = _two_swcs()
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(f"{_COMP}/Ghost", _PORT_B))
        _comp1(model, assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (_OF, None)
        assert entry.reason == (
            f"requester end: unresolved reference {_COMP}/Ghost (the file declares no component prototype of "
            "composition 'Comp1' at that path)"
        )

    def test_a_declared_prototype_pass_one_skipped_is_the_chain_half(self) -> None:
        model = _two_swcs()
        typeless = _prototype(f"{_COMP}/Typeless", "Typeless", "")
        model.path_index[typeless.path] = raw_element(typeless.path)
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(typeless.path, _PORT_B))
        _comp1(model, prototypes=[_prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"), typeless], assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == f"requester end: unresolved reference {typeless.path} (component prototype was skipped)"

    def test_a_port_declared_nowhere_is_outside_the_file(self) -> None:
        model = _two_swcs()
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, "/Pkg/Components/SwcB/pGhost"))
        _comp1(model, assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (_OF, None)
        assert entry.reason == (
            "requester end: unresolved reference /Pkg/Components/SwcB/pGhost (the file declares no port of type "
            "'SwcB' at that path)"
        )

    def test_a_declared_port_the_mapper_skipped_is_the_chain_half(self) -> None:
        """The chain half inherits the port's own entry: the port's interface is declared nowhere."""
        model = _two_swcs(interface_b="/Pkg/Interfaces/Missing")
        model.path_index[_PORT_B] = raw_element(_PORT_B)
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        _comp1(model, assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (_OF, None)
        assert entry.reason == f"requester end: unresolved reference {_PORT_B} (port was skipped)"

    def test_a_boundary_port_declared_nowhere_is_outside_the_file(self) -> None:
        model = _two_swcs()
        deleg = _delegation("D1", f"{_COMP}/pGhost", _end(_PROTO_A, _PORT_A))
        _comp1(model, delegations=[deleg])
        entry = _composition_skip(model, deleg.path)
        assert (entry.category, entry.rule) == (_OF, None)
        assert entry.reason == (
            f"unresolved reference {_COMP}/pGhost (the file declares no port of composition 'Comp1' at that path)"
        )

    def test_a_declared_boundary_port_the_mapper_skipped_is_the_chain_half(self) -> None:
        model = _two_swcs()
        pr_port = _boundary_port("pBoth", "PR-PORT-PROTOTYPE")
        model.path_index[pr_port.path] = raw_element(pr_port.path)
        deleg = _delegation("D1", pr_port.path, _end(_PROTO_A, _PORT_A))
        _comp1(model, ports=[pr_port], delegations=[deleg])
        entry = _composition_skip(model, deleg.path)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == f"unresolved reference {pr_port.path} (boundary port was skipped)"

    def test_a_declared_connector_named_as_the_outer_port_inherits_nothing(self) -> None:
        """Declared under the composition but no boundary port: the connector's own citation is not the delegation's."""
        model = _two_swcs()
        stray = _assembly("Stray", _end(_PROTO_A, _PORT_A), _end("/Pkg/Compositions/Other/SwcB_1", _PORT_B))
        model.path_index[stray.path] = raw_element(stray.path)
        deleg = _delegation("D1", stray.path, _end(_PROTO_A, _PORT_A))
        _comp1(model, assembly=[stray], delegations=[deleg])
        _mapped, skips, _registry, _swcs = _map_full(model)
        root = skips.first_at(stray.path)
        assert root is not None and (root.category, root.rule) == (
            CATEGORY_EXPORT_DEFECT,
            StandardRule.INSTANCE_REF_CONTEXT,
        )
        entry = skips.first_at(deleg.path)
        assert entry is not None and (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == f"unresolved reference {stray.path} (names no port of composition 'Comp1')"

    def test_a_declared_non_port_of_the_members_type_named_as_its_port_inherits_nothing(self) -> None:
        """Declared under the member's type but no port: the element's own citation is not the end's."""
        model = _two_swcs()
        behavior = "/Pkg/Components/SwcB/Behavior"
        model.path_index[behavior] = raw_element(behavior)
        model.skip_log.record(
            behavior,
            "SWC-INTERNAL-BEHAVIOR",
            "a cited refusal",
            category=CATEGORY_EXPORT_DEFECT,
            rule=StandardRule.INSTANCE_REF_CONTEXT,
            effect="abort",
        )
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, behavior))
        _comp1(model, assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == f"requester end: unresolved reference {behavior} (names no port of type 'SwcB')"

    def test_a_delegation_with_no_outer_port_reference_is_swcrafts(self) -> None:
        model = _two_swcs()
        deleg = _delegation("D1", None, _end(_PROTO_A, _PORT_A))
        _comp1(model, delegations=[deleg])
        entry = _composition_skip(model, deleg.path)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == "delegation has no outer port reference"

    def test_a_stub_port_stated_with_contradicting_directions_is_outside_the_file(self) -> None:
        """Which ``DEST`` is wrong is judged only against a declaration no file SWCraft has carries."""
        model = _two_swcs()
        into_b = _assembly(
            "Ext_to_B", _end(_STUB_PROTO, f"{_STUB_TYPE}/pX", "P-PORT-PROTOTYPE", "provide"), _end(_PROTO_B, _PORT_B)
        )
        from_a = _assembly(
            "A_to_Ext", _end(_PROTO_A, _PORT_A), _end(_STUB_PROTO, f"{_STUB_TYPE}/pX", "R-PORT-PROTOTYPE", "require")
        )
        _comp1(
            model,
            prototypes=[
                _prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"),
                _prototype(_PROTO_B, "SwcB_1", "/Pkg/Components/SwcB"),
                _prototype(_STUB_PROTO, "Ext", _STUB_TYPE),
            ],
            assembly=[into_b, from_a],
        )
        _mapped, skips, _registry, _swcs = _map_full(model)
        entries = [entry for entry in skips if entry.path in {into_b.path, from_a.path}]
        assert len(entries) == 2
        for entry in entries:
            assert (entry.category, entry.rule) == (_OF, None)
            assert f"the export states contradicting directions for {_STUB_TYPE}/pX" in entry.reason


def _assert_the_count_points_at_section_one(mapped, skips: SkipLog) -> None:
    """Every path the report's stub count line counts is a section-1 ``[TPS_GST_00162]`` line."""
    counted = {path for paths in mapped.unowned_port_paths.values() for path in paths}
    assert counted
    assert counted <= {entry.path for entry in skips if entry.rule is StandardRule.INSTANCE_REF_PATH}


class TestADelegationsInnerEndBreaksTheInstanceReferenceRules:
    """The three end families of :class:`TestAConnectorEndBreaksTheInstanceReferenceRules`, on a delegation.

    The delegation records its inner end at two sites of its own, so each family
    is met there too: the section, the rule and the ``inner end:`` text.
    """

    def test_a_stub_inner_end_whose_target_its_type_does_not_own(self) -> None:
        model = _two_swcs()
        deleg = _delegation(
            "D1", f"{_COMP}/pOuter", _end(_STUB_PROTO, "/Vendor/Other/ExtSwc/pOut", "P-PORT-PROTOTYPE", "provide")
        )
        _comp1(
            model,
            ports=[_boundary_port("pOuter")],
            prototypes=[
                _prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"),
                _prototype(_STUB_PROTO, "Ext", _STUB_TYPE),
            ],
            delegations=[deleg],
        )
        mapped, skips, _registry, _swcs = _map_full(model)
        entry = skips.first_at(deleg.path)
        assert entry is not None and (entry.category, entry.rule) == (
            CATEGORY_EXPORT_DEFECT,
            StandardRule.INSTANCE_REF_PATH,
        )
        assert entry.reason == (
            "inner end: unresolved reference /Vendor/Other/ExtSwc/pOut (target port path is not owned by the "
            f"context component's type: member 'Ext' is the external stub 'ExtSwc_ext0' typed {_STUB_TYPE}; no port is "
            "minted from it)"
        )
        _assert_the_count_points_at_section_one(mapped, skips)

    def test_a_mapped_members_inner_end_naming_another_types_port(self) -> None:
        model = _two_swcs()
        deleg = _delegation("D1", f"{_COMP}/pOuter", _end(_PROTO_A, "/Pkg/Components/SwcB/pA"))
        _comp1(model, ports=[_boundary_port("pOuter")], delegations=[deleg])
        entry = _composition_skip(model, deleg.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.INSTANCE_REF_PATH)
        assert entry.reason == (
            "inner end: unresolved reference /Pkg/Components/SwcB/pA (not a port of member 'SwcA_1's type 'SwcA')"
        )

    def test_an_inner_context_component_that_is_not_a_member(self) -> None:
        model = _two_swcs()
        deleg = _delegation("D1", f"{_COMP}/pOuter", _end("/Pkg/Compositions/Other/SwcA_1", _PORT_A))
        _comp1(model, ports=[_boundary_port("pOuter")], delegations=[deleg])
        entry = _composition_skip(model, deleg.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.INSTANCE_REF_CONTEXT)
        assert (
            entry.reason == "inner end: unresolved reference /Pkg/Compositions/Other/SwcA_1 (not a member of 'Comp1')"
        )


class TestTheStubCountLinePointsAtSectionOne:
    def test_an_assemblys_unowned_stub_end_is_counted_and_cited(self) -> None:
        model = _two_swcs()
        ac = _assembly(
            "Ext_to_B",
            _end(_STUB_PROTO, "/Vendor/Other/ExtSwc/pOut", "P-PORT-PROTOTYPE", "provide"),
            _end(_PROTO_B, _PORT_B),
        )
        _comp1(
            model,
            prototypes=[
                _prototype(_PROTO_B, "SwcB_1", "/Pkg/Components/SwcB"),
                _prototype(_STUB_PROTO, "Ext", _STUB_TYPE),
            ],
            assembly=[ac],
        )
        mapped, skips, _registry, _swcs = _map_full(model)
        _assert_the_count_points_at_section_one(mapped, skips)


class TestAContextNamingSomethingElseOfTheComposition:
    def test_a_boundary_port_named_as_the_context_component_is_swcrafts(self) -> None:
        """Declared under the composition, but no prototype: no quoted rule, and no prototype was skipped."""
        model = _two_swcs()
        outer = _boundary_port("pOuter")
        model.path_index[outer.path] = raw_element(outer.path)
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(outer.path, _PORT_B))
        _comp1(model, ports=[outer], assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == (
            f"requester end: unresolved reference {outer.path} (names no component prototype of composition 'Comp1')"
        )


_COMP2 = "/Pkg/Compositions/Comp2"


class TestAnOuterPortOutsideItsComposition:
    """``[constr_1088]`` only when the outer port's owner is another composition of the file."""

    def _entry(self, outer_port_ref: str, *, declare: str | None = None) -> SkipEntry:
        model = _two_swcs()
        model.compositions.append(
            _composition_info(_COMP2, "Comp2", ports=[SwcPortInfo(
                path=f"{_COMP2}/pOuter", name="pOuter", kind="P-PORT-PROTOTYPE",
                interface_ref="/Pkg/Interfaces/ISig", description="",
            )])
        )  # fmt: skip
        if declare is not None:
            model.path_index[declare] = raw_element(declare)
        deleg = _delegation("D1", outer_port_ref, _end(_PROTO_A, _PORT_A))
        _comp1(
            model,
            prototypes=[
                _prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"),
                _prototype(_PROTO_B, "SwcB_1", "/Pkg/Components/SwcB"),
                _prototype(f"{_COMP}/Comp2_1", "Comp2_1", _COMP2, COMPOSITION_DEST),
            ],
            delegations=[deleg],
        )
        return _composition_skip(model, deleg.path)

    def test_a_port_of_another_composition_breaks_the_rule(self) -> None:
        entry = self._entry(f"{_COMP2}/pOuter")
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.DELEGATION_INSIDE_COMPOSITION)
        assert entry.reason == (
            f"outer port {_COMP2}/pOuter is not a port of composition 'Comp1' ({_COMP}), which owns the delegation"
        )

    def test_an_owner_the_file_declares_nowhere_is_outside_the_file(self) -> None:
        entry = self._entry("/Pkg/Compositions/Ghost/pOuter")
        assert (entry.category, entry.rule) == (_OF, None)
        assert entry.reason.endswith("and the file declares nothing at /Pkg/Compositions/Ghost")

    def test_a_port_of_an_atomic_component_is_swcrafts(self) -> None:
        entry = self._entry(_PORT_A, declare="/Pkg/Components/SwcA")
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason.endswith("and names no port of a composition")

    def test_a_reference_with_no_owner_is_swcrafts(self) -> None:
        entry = self._entry("pOuter")
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)


class TestADuplicateConnectorNameIsJudgedBeforeItsEnds:
    def test_an_assembly_whose_end_fails_is_still_the_duplicate(self) -> None:
        """The delegation's order: the name is asked first, so the defect is not hidden behind an end's reason."""
        model = _two_swcs()
        first = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        second = AssemblyConnectorInfo(
            path=f"{_COMP}/A_to_B_twin",
            name="A_to_B",
            provider=first.provider,
            requester=_end(f"{_COMP}/Ghost", _PORT_B),
        )
        _comp1(model, assembly=[first, second])
        entry = _composition_skip(model, second.path)
        assert_duplicate_under_one_parent(
            entry,
            f"duplicate connector SHORT-NAME 'A_to_B' inside composition 'Comp1' (already declared by {first.path})",
            variant_rich=False,
        )

    def test_a_conflicting_groups_name_is_claimed_inside_its_composition(self) -> None:
        """A group that imports nothing still names this composition's declarations.

        A delegation of that name is a duplicate."""
        model = _two_swcs()
        first = _assembly("Wire", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        other = AssemblyConnectorInfo(
            path="/Pkg/Compositions/Comp2/Wire", name="Wire", provider=_end("/Pkg/Compositions/Comp2/SwcB_1", _PORT_B),
            requester=_end("/Pkg/Compositions/Comp2/SwcA_1", _PORT_A),
        )  # fmt: skip
        model.compositions.append(
            _composition_info(
                _COMP2,
                "Comp2",
                prototypes=[
                    _prototype(f"{_COMP2}/SwcA_1", "SwcA_1", "/Pkg/Components/SwcA"),
                    _prototype(f"{_COMP2}/SwcB_1", "SwcB_1", "/Pkg/Components/SwcB"),
                ],
                assembly=[other],
            )
        )
        deleg = _delegation("Wire_deleg", f"{_COMP}/pOuter", _end(_PROTO_A, _PORT_A))
        deleg = DelegationConnectorInfo(
            path=deleg.path, name="Wire", inner=deleg.inner, outer_port_ref=deleg.outer_port_ref
        )
        _comp1(
            model,
            ports=[_boundary_port("pOuter")],
            prototypes=[
                _prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"),
                _prototype(_PROTO_B, "SwcB_1", "/Pkg/Components/SwcB"),
                _prototype(f"{_COMP}/Comp2_1", "Comp2_1", _COMP2, COMPOSITION_DEST),
            ],
            assembly=[first],
            delegations=[deleg],
        )
        for path in (first.path, other.path):
            model.path_index[path] = raw_element(path)
        decisions = decide_merges(model)
        group = decisions.group_of(first.path)
        assert group is not None and group.verdict == CONFLICTING
        _mapped, skips, _registry, _swcs = _map_full_with_policy(model, decisions)
        entry = skips.first_at(deleg.path)
        assert entry is not None
        assert_duplicate_under_one_parent(
            entry, "duplicate connector SHORT-NAME 'Wire' inside composition 'Comp1'", variant_rich=False
        )


class TestAnUnresolvedTypeWithoutAPolicy:
    """``import component``'s case: no policy keeps a reference the file declares nowhere."""

    def test_a_value_types_base_declared_nowhere_is_outside_the_file(self) -> None:
        model = ImportModel(source_path="inline-test")
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path=ACME_COUNTER_REF, name="Counter", category="VALUE", base_type_ref="/Vendor/Ghost",
                impl_type_ref=None, description="",
            )
        )  # fmt: skip
        _data_types, _registry, skips = map_data_types(model, elements=[])
        entry = skips.first_at(ACME_COUNTER_REF)
        assert entry is not None and (entry.category, entry.rule) == (_OF, None)
        assert entry.reason == "unresolved reference /Vendor/Ghost (the file declares no base type at that path)"

    def test_a_value_types_declared_base_that_is_no_base_type_is_chained(self) -> None:
        model = ImportModel(source_path="inline-test")
        root = _dup_reader_entry(model, "/Acme/Types/Twice", "SW-BASE-TYPE")
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path=ACME_COUNTER_REF, name="Counter", category="VALUE", base_type_ref="/Acme/Types/Twice",
                impl_type_ref=None, description="",
            )
        )  # fmt: skip
        _data_types, _registry, skips = map_data_types(model, elements=[])
        entry = skips.first_at(ACME_COUNTER_REF)
        _assert_inherits(entry, root)
        assert entry.reason == "unresolved reference /Acme/Types/Twice (base type)"

    def test_a_referenced_implementation_type_declared_nowhere_is_outside_the_file(self) -> None:
        model = ImportModel(source_path="inline-test")
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path="/Acme/Types/Ref", name="Ref", category="TYPE_REFERENCE", base_type_ref=None,
                impl_type_ref="/Vendor/Ghost", description="",
            )
        )  # fmt: skip
        _data_types, _registry, skips = map_data_types(model, elements=[])
        target = skips.first_at("/Vendor/Ghost")
        assert target is not None and (target.category, target.rule) == (_OF, None)
        assert target.reason == (
            "unresolved reference /Vendor/Ghost (the file declares no implementation data type at that path)"
        )
        _assert_inherits(skips.first_at("/Acme/Types/Ref"), target)

    def test_a_data_elements_type_declared_nowhere_puts_its_interface_outside_the_file(self) -> None:
        model = ImportModel(source_path="inline-test")
        model.sr_interfaces.append(
            SRInterfaceInfo(
                path="/Acme/Interfaces/ISig", name="ISig", description="",
                data_elements=[SRDataElementInfo(name="value", type_ref="/Vendor/Ghost")],
            )
        )  # fmt: skip
        forms: list = []
        data_types, registry, _type_skips = map_data_types(model, elements=forms)
        _interfaces, skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)
        entry = skips.first_at("/Acme/Interfaces/ISig")
        assert entry is not None and (entry.category, entry.rule) == (_OF, None)
        assert entry.reason == (
            "data element 'value': unresolved reference /Vendor/Ghost (the file declares no data type at that path)"
        )

    def test_a_data_elements_declared_type_swcraft_skipped_stays_swcrafts(self) -> None:
        """``map_interfaces`` receives no type mapper's log, so it cannot search a root: the line stays SWCraft's."""
        model = ImportModel(source_path="inline-test")
        model.path_index["/Acme/Types/Odd"] = raw_element("/Acme/Types/Odd")
        model.sr_interfaces.append(
            SRInterfaceInfo(
                path="/Acme/Interfaces/ISig", name="ISig", description="",
                data_elements=[SRDataElementInfo(name="value", type_ref="/Acme/Types/Odd")],
            )
        )  # fmt: skip
        forms: list = []
        data_types, registry, _type_skips = map_data_types(model, elements=forms)
        _interfaces, skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)
        entry = skips.first_at("/Acme/Interfaces/ISig")
        assert entry is not None and (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == "data element 'value': unresolved reference /Acme/Types/Odd"


_MERGED_TYPES_ARXML = """<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
    xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_4-2-2.xsd">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Acme</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Left</SHORT-NAME>
          <ELEMENTS>{counter}</ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>Right</SHORT-NAME>
          <ELEMENTS>{counter}</ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>Use</SHORT-NAME>
          <ELEMENTS>
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Ref</SHORT-NAME>
              <CATEGORY>TYPE_REFERENCE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <IMPLEMENTATION-DATA-TYPE-REF DEST="IMPLEMENTATION-DATA-TYPE"
                      >/Acme/Right/Counter</IMPLEMENTATION-DATA-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

_COUNTER_OVER_A_GHOST_BASE = """
            <IMPLEMENTATION-DATA-TYPE>
              <SHORT-NAME>Counter</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <BASE-TYPE-REF DEST="SW-BASE-TYPE">/Vendor/GhostBase</BASE-TYPE-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </IMPLEMENTATION-DATA-TYPE>"""


class TestATypeBehindAMergedGroupsMemberInheritsThePrimarysRoot:
    def test_the_root_is_searched_at_the_primarys_path(self, tmp_path: Path) -> None:
        """``cause_path``: the group's skipped primary holds the entry, not the member the reference names."""
        source = tmp_path / "merged.arxml"
        source.write_text(
            _MERGED_TYPES_ARXML.format(counter=_COUNTER_OVER_A_GHOST_BASE), encoding="utf-8", newline="\n"
        )
        model = read_arxml(str(source))
        decisions = decide_merges(model)
        assert decisions.primary_path("/Acme/Right/Counter") == "/Acme/Left/Counter"
        _data_types, _registry, skips = map_data_types(model, merges=decisions, elements=[])
        root = skips.first_at("/Acme/Left/Counter")
        assert root is not None and (root.category, root.rule) == (_OF, None)
        assert skips.first_at("/Acme/Right/Counter") is None
        entry = skips.first_at("/Acme/Use/Ref")
        _assert_inherits(entry, root)
        assert entry.reason == "unresolved reference /Acme/Right/Counter (base implementation type)"


# ---------------------------------------------------------------------------
# Chain inheritance: a chained entry carries its root's category and rule, a
# section-1 root included
# ---------------------------------------------------------------------------

_UNDECLARED_INTERFACE = "/Vendor/ISig"


def _dup_reader_entry(model: ImportModel, path: str, tag: str) -> SkipEntry:
    """The reader's duplicate full path at *path*: a section-1 root nothing else maps."""
    reason = duplicate_name_reason(f"duplicate full AUTOSAR path (already indexed as '{path}')", variant_rich=False)
    return model.skip_log.record(path, tag, reason.text, category=reason.category, rule=reason.rule, effect="abort")


def _assert_inherits(entry: SkipEntry | None, root: SkipEntry | None) -> None:
    assert entry is not None and root is not None
    assert (entry.category, entry.rule) == (root.category, root.rule)


class TestAnAccessOrEventBehindASkippedPortInheritsThePorts:
    """``PortOutcome.skip`` is the port's entry, and the access and event chains copy it."""

    @pytest.mark.parametrize("subject", ["access", "event"])
    def test_the_chained_line_carries_the_ports_category(self, subject: str) -> None:
        port = SwcPortInfo(
            path=f"{SWC_PATH}/rSig",
            name="rSig",
            kind="R-PORT-PROTOTYPE",
            interface_ref=_UNDECLARED_INTERFACE,
            description="",
        )
        if subject == "access":
            access = write_access(port.path)
            model, path = swc_model(ports=[port], runnables=[runnable(accesses=[access])]), access.path
        else:
            event = operation_event(port.path)
            model, path = swc_model(ports=[port], runnables=[runnable()], events=[event]), event.path
        _swcs, skips = map_swcs(
            ExportDecisions(model), MappedInterfaces([], SkipLog()), port_inits={}, variable_types={}
        )
        root, entry = skips.first_at(port.path), skips.first_at(path)
        _assert_inherits(entry, root)
        assert (root.category, root.rule) == (_OF, None)
        assert entry.reason == f"chain-skipped: port 'rSig' was skipped ({root.reason})"

    def test_a_section_one_port_root_is_inherited_with_its_rule(self) -> None:
        """A duplicate port the hand-built model gives a path of its own: its access lands in section 1."""
        first = SwcPortInfo(
            path=f"{SWC_PATH}/pSig", name="pSig", kind="P-PORT-PROTOTYPE", interface_ref=None, description=""
        )
        twin = SwcPortInfo(
            path=f"{SWC_PATH}/pSig_twin", name="pSig", kind="P-PORT-PROTOTYPE", interface_ref=None, description=""
        )
        access = write_access(twin.path)
        model = swc_model(ports=[first, twin], runnables=[runnable(accesses=[access])])
        _swcs, skips = map_swcs(
            ExportDecisions(model), MappedInterfaces([], SkipLog()), port_inits={}, variable_types={}
        )
        entry = skips.first_at(access.path)
        assert entry is not None
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)
        assert entry.reason == "chain-skipped: port 'pSig' was skipped (duplicate port name 'pSig' on SWC 'Ctrl')"


class TestTheAccessesOfASkippedRunnableInheritTheRunnables:
    """The runnable's own entry is kept, and each of its accesses is chained to it."""

    @pytest.mark.parametrize("variant_rich", [False, True])
    def test_a_duplicate_runnables_accesses(self, variant_rich: bool) -> None:
        access = write_access(f"{SWC_PATH}/pSig")
        model = swc_model(runnables=[runnable(), runnable(accesses=[access])], variant_rich=variant_rich)
        _swcs, skips = map_swcs(
            ExportDecisions(model), MappedInterfaces([], SkipLog()), port_inits={}, variable_types={}
        )
        (root,) = [entry for entry in skips if entry.tag == "RUNNABLE-ENTITY"]
        (entry,) = [entry for entry in skips if entry.path == access.path]
        _assert_inherits(entry, root)
        expected = (
            (CATEGORY_NOT_SUPPORTED, None) if variant_rich else (CATEGORY_EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)
        )
        assert (entry.category, entry.rule) == expected
        assert entry.reason == f"chain-skipped: runnable 'Run' was skipped ({root.reason})"


_RECORD = "/Acme/AppTypes/Rec"
_ARRAY = "/Acme/AppTypes/Arr"


def _type_skip(model: ImportModel, path: str) -> SkipEntry:
    _data_types, _registry, skips = map_data_types(model, elements=[])
    entry = skips.first_at(path)
    assert entry is not None
    return entry


def _composite_on(model: ImportModel, composite: str, type_ref: str) -> str:
    """An application record (one field) or array typed by *type_ref*; its path."""
    if composite == "record":
        model.app_record_data_types.append(
            AppRecordDataTypeInfo(
                path=_RECORD, name="Rec", elements=[RecordElementInfo(name="f", type_ref=type_ref)], description=""
            )
        )
        return _RECORD
    model.app_array_data_types.append(
        AppArrayDataTypeInfo(
            path=_ARRAY, name="Arr", element_type_ref=type_ref, max_number_of_elements=2, description=""
        )
    )
    return _ARRAY


class TestATypeBehindASkippedTypeInheritsItsRoot:
    """The type chains call ``record_chained_to`` with the path they name."""

    @pytest.mark.parametrize("composite", ["record", "array"])
    def test_a_type_behind_a_section_one_root(self, composite: str) -> None:
        model = ImportModel(source_path="inline-test")
        target = "/Acme/AppTypes/Twice"
        root = _dup_reader_entry(model, target, "APPLICATION-PRIMITIVE-DATA-TYPE")
        entry = _type_skip(model, _composite_on(model, composite, target))
        _assert_inherits(entry, root)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)
        cause = "field 'f' type was skipped" if composite == "record" else "element type was skipped"
        assert entry.reason == f"unresolved reference {target} ({cause})"

    @pytest.mark.parametrize("composite", ["record", "array"])
    def test_a_type_behind_a_type_the_file_declares_nowhere_is_outside_the_file(self, composite: str) -> None:
        """``import component``'s case: no policy keeps the path, so the chain takes the fallback."""
        model = ImportModel(source_path="inline-test")
        entry = _type_skip(model, _composite_on(model, composite, "/Vendor/Ghost"))
        assert (entry.category, entry.rule) == (_OF, None)

    def test_a_declared_type_dropped_without_an_entry_is_swcrafts(self) -> None:
        model = ImportModel(source_path="inline-test")
        model.path_index["/Acme/AppTypes/Quiet"] = raw_element("/Acme/AppTypes/Quiet")
        entry = _type_skip(model, _composite_on(model, "record", "/Acme/AppTypes/Quiet"))
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)

    def test_a_value_type_behind_its_skipped_base_type(self) -> None:
        model = ImportModel(source_path="inline-test")
        model.sw_base_types.append(
            SwBaseTypeInfo(
                path=ACME_UINT8_REF, name="uint8", size=0, encoding="NONE", native_declaration="uint8", description=""
            )
        )
        model.impl_data_types.append(
            ImplDataTypeInfo(
                path=ACME_COUNTER_REF,
                name="Counter",
                category="VALUE",
                base_type_ref=ACME_UINT8_REF,
                impl_type_ref=None,
                description="",
            )
        )
        _data_types, _registry, skips = map_data_types(model, elements=[])
        entry = skips.first_at(ACME_COUNTER_REF)
        _assert_inherits(entry, skips.first_at(ACME_UINT8_REF))
        assert entry.reason == f"unresolved reference {ACME_UINT8_REF} (base type was skipped)"

    def test_a_reference_type_behind_its_skipped_target(self) -> None:
        model = ImportModel(source_path="inline-test")
        target = "/Acme/Types/Odd"
        model.impl_data_types.extend(
            [
                ImplDataTypeInfo(
                    path=target, name="Odd", category="UNION", base_type_ref=None, impl_type_ref=None, description=""
                ),
                ImplDataTypeInfo(
                    path="/Acme/Types/Ref",
                    name="Ref",
                    category="TYPE_REFERENCE",
                    base_type_ref=None,
                    impl_type_ref=target,
                    description="",
                ),
            ]
        )
        _data_types, _registry, skips = map_data_types(model, elements=[])
        entry = skips.first_at("/Acme/Types/Ref")
        _assert_inherits(entry, skips.first_at(target))
        assert entry.reason == f"unresolved reference {target} (base implementation type)"


class TestAPortBehindASkippedInterfaceInheritsTheInterfaces:
    """``map_ports``' chain half searches ``map_interfaces``' log, then the reader's."""

    _INTERFACE = "/Acme/Interfaces/IDup"

    def _model(self) -> ImportModel:
        port = SwcPortInfo(
            path=f"{SWC_PATH}/rSig",
            name="rSig",
            kind="R-PORT-PROTOTYPE",
            interface_ref=self._INTERFACE,
            description="",
        )
        return swc_model(ports=[port])

    def test_a_section_one_root_in_the_readers_log(self) -> None:
        model = self._model()
        root = _dup_reader_entry(model, self._INTERFACE, "SENDER-RECEIVER-INTERFACE")
        entry = one_swc_skip(model, f"{SWC_PATH}/rSig")
        _assert_inherits(entry, root)
        assert entry.reason == f"unresolved reference {self._INTERFACE} (interface was skipped)"

    def test_the_interface_mappers_log_is_asked_before_the_readers(self) -> None:
        model = self._model()
        _dup_reader_entry(model, self._INTERFACE, "SENDER-RECEIVER-INTERFACE")
        iface_skips = SkipLog()
        root = iface_skips.record(
            self._INTERFACE,
            "SENDER-RECEIVER-INTERFACE",
            "no data elements",
            category=CATEGORY_NOT_SUPPORTED,
            effect="abort",
        )
        _swcs, skips = map_swcs(
            ExportDecisions(model), MappedInterfaces([], iface_skips), port_inits={}, variable_types={}
        )
        _assert_inherits(skips.first_at(f"{SWC_PATH}/rSig"), root)


class TestAConnectorEndBehindASkippedRootInheritsIt:
    """The connector and delegation chains search the composition pass's log, ``map_swcs``' and the reader's."""

    def test_an_end_behind_a_prototype_skipped_as_a_duplicate_member(self) -> None:
        model = _two_swcs()
        twin = _prototype(f"{_COMP}/SwcA_1_twin", "SwcA_1", "/Pkg/Components/SwcB")
        model.path_index[twin.path] = raw_element(twin.path)
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(twin.path, _PORT_B))
        _comp1(model, prototypes=[_prototype(_PROTO_A, "SwcA_1", "/Pkg/Components/SwcA"), twin], assembly=[ac])
        entry = _composition_skip(model, ac.path)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)
        assert entry.reason == f"requester end: unresolved reference {twin.path} (component prototype was skipped)"

    def test_an_end_behind_a_members_port_map_swcs_skipped(self) -> None:
        """The root is in ``map_swcs``' log, which ``map_compositions`` receives as ``swc_skip_log``."""
        model = _two_swcs(interface_b="/Pkg/Interfaces/Missing")
        model.path_index[_PORT_B] = raw_element(_PORT_B)
        ac = _assembly("A_to_B", _end(_PROTO_A, _PORT_A), _end(_PROTO_B, _PORT_B))
        _comp1(model, assembly=[ac])
        forms: list = []
        data_types, registry, _ = map_data_types(model, elements=forms)
        interfaces, iface_skips = map_interfaces(ExportDecisions(model), registry, data_types, elements=forms)
        swcs, swc_skips = map_swcs(
            ExportDecisions(model), MappedInterfaces(interfaces, iface_skips), port_inits={}, variable_types={}
        )
        root = swc_skips.first_at(_PORT_B)
        assert root is not None and (root.category, root.rule) == (_OF, None)
        _mapped, with_log = map_compositions(
            ExportDecisions(model), swcs, MappedInterfaces(interfaces, iface_skips), registry, swc_skip_log=swc_skips
        )
        _assert_inherits(with_log.first_at(ac.path), root)

    def test_a_delegation_behind_a_boundary_port_whose_interface_is_declared_nowhere(self) -> None:
        model = _two_swcs()
        outer = SwcPortInfo(
            path=f"{_COMP}/pOuter",
            name="pOuter",
            kind="P-PORT-PROTOTYPE",
            interface_ref=_UNDECLARED_INTERFACE,
            description="",
        )
        model.path_index[outer.path] = raw_element(outer.path)
        deleg = _delegation("D1", outer.path, _end(_PROTO_A, _PORT_A))
        _comp1(model, ports=[outer], delegations=[deleg])
        _mapped, skips, _registry, _swcs = _map_full(model)
        root, entry = skips.first_at(outer.path), skips.first_at(deleg.path)
        _assert_inherits(entry, root)
        assert (root.category, root.rule) == (_OF, None)
        assert entry.reason == f"unresolved reference {outer.path} (boundary port was skipped)"


class TestChainSkipDecidesByTheCause:
    """``chain_skip``'s four answers: absent, conflict, selection, and a declared target SWCraft skipped."""

    _ACCESS = "/Acme/X/access"

    def _chain(self, model: ImportModel, decisions, target: str) -> tuple[UnresolvedReferences, SkipLog]:
        unresolved = UnresolvedReferences(model, decisions)
        skip_log = SkipLog()
        unresolved.chain_skip(
            skip_log,
            self._ACCESS,
            "VARIABLE-ACCESS",
            "chained",
            target=target,
            layer=LAYER_INTERFACES,
            once_stubbed=lambda stub: f"through the stub {stub}",
            effect="abort",
        )
        return unresolved, skip_log

    def _entry(self, model: ImportModel, decisions, target: str) -> SkipEntry:
        _unresolved, skip_log = self._chain(model, decisions, target)
        (entry,) = skip_log.entries
        return entry

    def test_an_absent_target_is_outside_the_file(self) -> None:
        entry = self._entry(ImportModel(source_path="inline-test"), None, _UNDECLARED_INTERFACE)
        assert (entry.category, entry.rule) == (_OF, None)

    @staticmethod
    def _two_trees() -> ImportModel:
        return com_spec_model(
            trees={"TreeA": "alpha", "TreeB": "beta"}, port_interface="/Acme/TreeB/ISig", element_ref="/x"
        )

    def test_a_conflicting_target_is_swcrafts(self) -> None:
        model = self._two_trees()
        entry = self._entry(model, decide_merges(model), "/Acme/TreeB/ISig")
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)

    def test_a_target_the_selection_left_out_is_swcrafts(self) -> None:
        model = self._two_trees()
        decisions = narrow_to_selection(
            decide_merges(model), selected=frozenset({"/Acme/TreeA/ISig", SWC_PATH}), reached=frozenset()
        )
        entry = self._entry(model, decisions, "/Acme/TreeB/ISig")
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)

    def test_a_declared_target_swcraft_skipped_is_chained_to_its_entry(self) -> None:
        model = ImportModel(source_path="inline-test")
        root = _dup_reader_entry(model, "/Acme/Interfaces/IDup", "SENDER-RECEIVER-INTERFACE")
        entry = self._entry(model, None, "/Acme/Interfaces/IDup")
        _assert_inherits(entry, root)
        assert (entry.category, entry.rule) == (CATEGORY_EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)

    def test_a_declared_target_with_no_entry_is_swcrafts(self) -> None:
        model = ImportModel(source_path="inline-test")
        model.path_index["/Acme/Interfaces/IQuiet"] = raw_element("/Acme/Interfaces/IQuiet")
        entry = self._entry(model, None, "/Acme/Interfaces/IQuiet")
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)

    def test_name_written_stubs_rewords_the_text_and_keeps_both_fields(self) -> None:
        """The stub is planted by hand here; ``test_external_stubs_import.py`` meets it through ``mint_stubs``."""
        unresolved, skip_log = self._chain(ImportModel(source_path="inline-test"), None, _UNDECLARED_INTERFACE)
        unresolved._stubbed[_UNDECLARED_INTERFACE] = ExternalStub(
            layer=LAYER_INTERFACES,
            name="ISig",
            target=_UNDECLARED_INTERFACE,
            dest="SENDER-RECEIVER-INTERFACE",
            referrers=(),
        )
        unresolved.name_written_stubs(interface_names={"ISig"}, type_names=set())
        (entry,) = skip_log.entries
        assert entry.reason == "through the stub ISig"
        assert (entry.category, entry.rule) == (_OF, None)


class TestChainedReason:
    """``merge.chained_reason``: the chain half for a declared cause, returned for a wrapping caller.

    Every caller asks whether the file declares the cause first and words the
    outside-the-file half itself, so the answer is the root's, or SWCraft's.
    """

    def test_the_first_log_holding_an_entry_wins(self) -> None:
        near, far = SkipLog(), SkipLog()
        root = near.record("/p", "T", "near", category=_OF, effect="abort")
        far.record(
            "/p", "T", "far", category=CATEGORY_EXPORT_DEFECT, rule=StandardRule.SHORT_NAME_UNIQUE, effect="abort"
        )
        reason = chained_reason("text", cause_path="/p", chain_logs=(near, far))
        assert (reason.text, reason.category, reason.rule) == ("text", root.category, root.rule)

    def test_a_cause_with_no_entry_is_swcrafts(self) -> None:
        reason = chained_reason("text", cause_path="/p", chain_logs=(SkipLog(),))
        assert (reason.category, reason.rule) == (CATEGORY_NOT_SUPPORTED, None)

    def test_record_chained_to_asks_its_upstream_after_its_own_log(self) -> None:
        own, upstream = SkipLog(), SkipLog()
        root = upstream.record(
            "/p", "T", "root", category=CATEGORY_EXPORT_DEFECT, rule=StandardRule.SHORT_NAME_UNIQUE, effect="abort"
        )
        entry = record_chained_to(own, frozenset({"/p"}), "/q", "T", "chained", cause_path="/p", upstream=(upstream,))
        _assert_inherits(entry, root)


# ---------------------------------------------------------------------------
# The gate: every record site chooses a category
# ---------------------------------------------------------------------------

#: The calls the gate matches, by the name the call spells.
_NAMED_CALLS = frozenset(
    {"SkipEntry", "record_chained", "record_chained_to", "record_reason", "_skip_port", "chain_skip"}
)

#: Calls that pass no ``category``: the policy, the root or the reason decides it.
_CATEGORY_DECIDED_ELSEWHERE = frozenset(
    {"chain_skip", "record_chained", "record_chained_to", "record_reason", "_skip_port"}
)

#: Every matched call in ``packages/tools/src/swcraft_tools/``, by kind. A record site added or
#: removed moves its kind's figure on purpose. A category and rule decided where the cause is found
#: travel in a value, so the literal-defect check does not reach them; their own tests hold them:
#:
#: - an assembly connector's duplicate name inside **one** composition (``[constr_2508]``), apart
#:   from the same name across two (SWCraft's flat ``connectors/``);
#: - ``report.case_only_duplicate_skip``, from ``duplicate_name_reason`` (``[constr_2508]``, or
#:   section 2 in a variant-rich file; ``test_package_placement_import.py``);
#: - ``resolve_impl_type``'s blank sub-element name (``[TPS_GST_00057]``), ``_map_record``'s blank
#:   field name (``[TPS_GST_00057]``) and base-typed field (``[TPS_GST_00020]``), ``_map_array``'s
#:   element typed by an implementation type (``[TPS_GST_00020]``), and ``map_interfaces``' enum
#:   init matching no literal (``[constr_1221]``);
#: - the missing or blank ``SHORT-NAME`` sites, through the reader's ``blank_short_name``
#:   (``[TPS_GST_00057]``; :class:`TestTheReasonFactories`);
#: - ``port_mapping.report_refused_combination`` (``[TPS_SWCT_01219]``, ``[constr_1174]``,
#:   ``[constr_1277]``; ``test_import_refused_combinations.py``);
#: - ``settle_runnable_symbols``' stated symbol two runnables share (``[constr_2025]``), and the
#:   reader's ``report_linear_scale_short_label`` (``[constr_1375]``).
EXPECTED_SITES = {
    "skip_log.record": 169,
    "SkipEntry": 4,
    "chain_skip": 9,
    "_skip_port": 5,
    "record_chained": 17,
    "record_chained_to": 7,
    "record_reason": 54,
}


def _call_kind(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr == "record":
        receiver = func.value
        if (isinstance(receiver, ast.Name) and receiver.id == "skip_log") or (
            isinstance(receiver, ast.Attribute) and receiver.attr == "skip_log"
        ):
            return "skip_log.record"
        return None
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
    return name if name in _NAMED_CALLS else None


@functools.cache
def _sites() -> tuple[tuple[str, str, ast.Call], ...]:
    sites = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py"), key=lambda p: p.as_posix()):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (kind := _call_kind(node)) is not None:
                where = f"{path.relative_to(PACKAGE_ROOT).as_posix()}:{node.lineno}"
                sites.append((kind, where, node))
    return tuple(sites)


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_member(node: ast.expr | None, enum: str, member: str | None = None) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == enum
        and (member is None or node.attr == member)
    )


class TestEveryRecordSiteChoosesACategory:
    """An AST scan over ``packages/tools/src/swcraft_tools/``: every skip is recorded with a category.

    **What it matches:** a call of ``record`` on the name ``skip_log`` or on an
    attribute ending in ``.skip_log``; ``SkipEntry(``; ``record_chained(``;
    ``record_chained_to(``; ``record_reason(``; ``_skip_port(``; ``chain_skip(``.

    **What it asserts:** every matched call except ``chain_skip``,
    ``record_chained``, ``record_chained_to``, ``record_reason`` and
    ``_skip_port`` (which takes a ``SkipReason``) passes ``category=``;
    ``chain_skip`` and ``record_chained_to`` pass none (the policy or the cause
    decides it); a literal
    ``SkipCategory.EXPORT_DEFECT`` comes with a ``rule=`` that is a
    ``StandardRule.<member>`` attribute; ``record_chained`` passes ``root=``; and
    the number of matched calls per kind is :data:`EXPECTED_SITES`.

    **What it does not reach:** a category carried by a value -- a
    ``SkipReason`` handed to ``record_reason`` or ``_skip_port``,
    ``category=category`` inside a wrapper -- or chosen by
    an expression (a site
    that chooses by ``variant_rich`` or by a pair of interface kinds) -- the
    helpers' own returns and those choices are held by the per-family tests,
    not by this scan; a call through an alias of ``skip_log`` under another
    name, which the receiver rule does not know; the local ``record`` in
    ``connectors._census_stub_ports``, excluded by the receiver rule because it
    records no skip; and **whether a category is right** -- only the per-family
    tests and the closed real-export suites test that.
    """

    def test_the_site_count_is_the_counted_one(self) -> None:
        assert dict(Counter(kind for kind, _where, _call in _sites())) == EXPECTED_SITES

    def test_every_site_passes_a_category_or_is_decided_elsewhere(self) -> None:
        missing = [
            where
            for kind, where, call in _sites()
            if kind not in _CATEGORY_DECIDED_ELSEWHERE and _keyword(call, "category") is None
        ]
        assert missing == []

    def test_chain_skip_is_never_handed_a_category(self) -> None:
        handed = [
            where
            for kind, where, call in _sites()
            if kind in {"chain_skip", "record_chained_to"} and _keyword(call, "category") is not None
        ]
        assert handed == []

    def test_a_literal_defect_names_its_rule(self) -> None:
        unruled = [
            where
            for _kind, where, call in _sites()
            if _is_member(_keyword(call, "category"), "SkipCategory", "EXPORT_DEFECT")
            and not _is_member(_keyword(call, "rule"), "StandardRule")
        ]
        assert unruled == []

    def test_record_chained_passes_its_root(self) -> None:
        rootless = [
            where
            for kind, where, call in _sites()
            if kind == "record_chained" and (_keyword(call, "root") is None or _keyword(call, "category") is not None)
        ]
        assert rootless == []


class TestABlankTypeReferenceIsSwcraftsNotOutsideTheFile:
    """A data element, argument, record field or array element with no TYPE-TREF references nothing.

    The reader stores the absent reference as ``""``, which no path set holds,
    so an unguarded ``not in declared`` split filed it under *outside the
    file* -- "another file may declare it" said of nothing. Each
    is SWCraft's refusal, worded like ``map_ports``' "port has no interface
    reference", under ``import model``'s policy and without one alike.
    """

    @staticmethod
    def _interface_skip(model: ImportModel, path: str, *, policy: bool) -> SkipEntry:
        unresolved = UnresolvedReferences(model, decide_merges(model)) if policy else None
        forms: list = []
        data_types, registry, _type_skips = map_data_types(model, unresolved=unresolved, elements=forms)
        _interfaces, skips = map_interfaces(
            ExportDecisions(model, unresolved=unresolved), registry, data_types, elements=forms
        )
        entry = skips.first_at(path)
        assert entry is not None
        return entry

    @pytest.mark.parametrize("policy", [False, True])
    def test_a_data_element_without_a_type_reference(self, policy: bool) -> None:
        model = ImportModel(source_path="inline-test")
        model.sr_interfaces.append(
            SRInterfaceInfo(
                path="/Acme/Interfaces/ISig", name="ISig", description="",
                data_elements=[SRDataElementInfo(name="d", type_ref="")],
            )
        )  # fmt: skip
        entry = self._interface_skip(model, "/Acme/Interfaces/ISig", policy=policy)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == "data element 'd': has no TYPE-TREF"

    @pytest.mark.parametrize("policy", [False, True])
    def test_an_argument_without_a_type_reference(self, policy: bool) -> None:
        model = ImportModel(source_path="inline-test")
        argument = CSArgumentInfo(name="a", type_ref="", direction="IN")
        model.cs_interfaces.append(
            CSInterfaceInfo(
                path="/Acme/Interfaces/ICall", name="ICall", description="",
                operations=[CSOperationInfo(name="Op", arguments=[argument])],
            )
        )  # fmt: skip
        entry = self._interface_skip(model, "/Acme/Interfaces/ICall", policy=policy)
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == "operation 'Op' argument 'a': has no TYPE-TREF"

    @pytest.mark.parametrize("policy", [False, True])
    @pytest.mark.parametrize("composite", ["record", "array"])
    def test_a_composite_member_without_a_type_reference(self, composite: str, policy: bool) -> None:
        model = ImportModel(source_path="inline-test")
        path = _composite_on(model, composite, "")
        unresolved = UnresolvedReferences(model, decide_merges(model)) if policy else None
        _data_types, _registry, skips = map_data_types(model, unresolved=unresolved, elements=[])
        entry = skips.first_at(path)
        assert entry is not None
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        expected = "field 'f' has no TYPE-TREF" if composite == "record" else "array element has no TYPE-TREF"
        assert entry.reason == expected

    def test_record_chained_to_keeps_a_blank_cause_swcrafts(self) -> None:
        """The backstop: a blank *cause_path* is never *outside the file*, whatever the caller."""
        skip_log = SkipLog()
        entry = record_chained_to(skip_log, frozenset(), "/Acme/X", "TAG", "reason", cause_path="")
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)


class TestTheReasonFactories:
    """The reader's two reason factories decide the category (and the rule) their call sites no longer spell."""

    def test_a_blank_short_name_is_the_files_defect_citing_tps_gst_00057(self) -> None:
        for reason in (blank_short_name(), blank_short_name("port has missing or blank SHORT-NAME")):
            assert reason.category is SkipCategory.EXPORT_DEFECT
            assert reason.rule is StandardRule.SHORT_NAME_REQUIRED
        assert blank_short_name().text == "missing or blank SHORT-NAME"
        assert blank_short_name("port has missing or blank SHORT-NAME").text == "port has missing or blank SHORT-NAME"

    def test_not_supported_is_swcrafts_own_refusal_with_no_rule(self) -> None:
        reason = not_supported("has no TYPE-TREF")
        assert (reason.text, reason.category, reason.rule) == ("has no TYPE-TREF", SkipCategory.NOT_SUPPORTED, None)


# ---------------------------------------------------------------------------
# Every record site states its effect
# ---------------------------------------------------------------------------

#: The kinds that inherit their cause's effect instead of stating one.
_EFFECT_INHERITED = frozenset({"record_chained", "record_chained_to"})

#: Every site whose effect is not a literal ``"abort"`` / ``ABORT``, by module and
#: enclosing function, with what it states: ``report`` for a descriptive family
#: (F1, F9, F10, F12, F13, F14, F15, F19, F20, F22), ``passed on`` for
#: a wrapper handing its caller's keyword on, ``inherited`` for the chain helper
#: whose root decides. A site not named here states ``abort``.
EFFECT_EXCEPTIONS = {
    ("arxml_reader/reporting.py", "report_text_form"): ["report"],
    ("arxml_reader/reporting.py", "_report_uncarried_calibration_access"): ["report"],
    ("arxml_reader/reporting.py", "_report_unsupported_calibration_access"): ["report"],
    ("arxml_reader/reporting.py", "report_constr_level"): ["report"],
    ("arxml_reader/reporting.py", "report_scale_short_label"): ["report"],
    ("arxml_reader/reporting.py", "report_linear_scale_short_label"): ["report"],
    ("arxml_reader/reporting.py", "report_documentation_group"): ["report"],
    ("arxml_reader/reporting.py", "report_uncarried_uuid"): ["report"],
    ("arxml_reader/reporting.py", "report_package_content"): ["report"],
    ("arxml_import/type_mapping.py", "report_value_label"): ["report"],
    ("arxml_import/type_mapping.py", "report_value_line"): ["report"],
    ("arxml_import/port_mapping.py", "_report_port_value_line"): ["report"],
    ("arxml_import/port_mapping.py", "report_port_init_label_loss"): ["report"],
    # A carried variable value's descriptive lines, and a stated policy on a variable.
    ("arxml_import/swc_mapping.py", "map_variables"): ["report"],
    ("arxml_reader/component_readers.py", "_read_swc_variables"): ["<REPORT if policy == 'STANDARD' else ABORT>"],
    ("arxml_import/type_mappers.py", "_map_application_primitive"): ["report"],
    ("arxml_import/type_mappers.py", "_map_application_type"): ["report"],
    # The second: the self-map line -- `report` for the map row that caused the importer's own twin
    # collapse, folded into it, `abort` for every other self-map.
    ("arxml_import/type_mapping.py", "_map_set_row"): ["report", "<REPORT if folded else ABORT>"],
    # F23: the line's own `lost` decides -- an
    # own-side infinite limit carried as the absent bound is descriptive, a limit not carried is not.
    ("arxml_import/type_mapping.py", "report_linear_limits"): ["<ABORT if line.lost else REPORT>"],
    # The third: an execution-time budget's SWC-TIMING placed or split otherwise than the writer
    # writes it.
    ("arxml_import/report.py", "_record_generated_name_losses"): ["report", "report", "report"],
    # A port API option with both features off requests nothing ([TPS_SWCT_01355], [TPS_SWCT_01356]), so its
    # line is descriptive; every other option's line is behavioural -- decided by the reason's absence, never
    # by its text.
    ("arxml_import/port_mapping.py", "report_port_api_options"): ["report"],
    # Every com-spec value loss on a descriptive port -- F4 and its stub arm, F5, a port's own init value, the unread
    # and the unbindable port init, and the two stub passes over a port's own value -- is descriptive.
    ("arxml_import/port_mapping.py", "report_com_spec_loss"): ["report"],
    ("arxml_import/port_mapping.py", "report_stub_com_spec"): ["report"],
    ("arxml_import/port_mapping.py", "port_init_lines"): ["report", "report"],
    ("arxml_import/type_mapping.py", "port_com_spec_inits"): ["report"],
    ("arxml_import/type_mapping.py", "report_unread_port_com_spec_inits"): ["report", "report"],
    ("arxml_import/type_mapping.py", "record"): ["report", "report"],
    ("arxml_import/orchestrator.py", "without_port_inits_through_a_stub"): ["report"],
    ("arxml_import/orchestrator.py", "name_equivalent_port_inits_through_a_stub"): ["report"],
    ("arxml_import/unresolved.py", "chain_skip"): ["passed on", "passed on"],
    ("arxml_import/port_mapping.py", "_skip_port"): ["passed on"],
    ("arxml_import/merge.py", "record_chained_to"): ["inherited"],
    ("arxml_reader/model.py", "record"): ["passed on"],
    # What an SWC-TIMING holds that no budget is, a carried budget's minimum and traceable children and
    # a guarantee are descriptive; the index's ADMIN-DATA line is descriptive on a budget's two elements
    # alone and behavioural everywhere else.
    ("arxml_reader/component_readers.py", "_report_timing_loss"): ["report"],
    ("arxml_reader/walk.py", "_index_named_element"): [
        "<REPORT if local_tag(el.tag) in DESCRIPTIVE_ADMIN_DATA_OWNERS else ABORT>"
    ],
    ("arxml_import/swc_mapping.py", "record_budgets"): ["report", "report"],
}


def _effect_of(node: ast.expr | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant) and node.value in ("abort", "report"):
        return node.value
    if isinstance(node, ast.Name) and node.id in ("ABORT", "REPORT"):
        return node.id.lower()
    if isinstance(node, ast.Name) and node.id == "effect":
        return "passed on"
    if isinstance(node, ast.IfExp) and isinstance(node.body, ast.Attribute) and node.body.attr == "effect":
        return "inherited"
    return f"<{ast.unparse(node)}>"


@functools.cache
def _effect_sites() -> tuple[tuple[str, str, str, str | None], ...]:
    """``(kind, module, enclosing function, effect)`` for every matched call, in source order."""
    sites = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py"), key=lambda p: p.as_posix()):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module = path.relative_to(PACKAGE_ROOT).as_posix()

        def visit(node: ast.AST, function: str, module: str = module) -> None:
            for child in ast.iter_child_nodes(node):
                name = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else function
                if isinstance(child, ast.Call) and (kind := _call_kind(child)) is not None:
                    sites.append((kind, module, function, _effect_of(_keyword(child, "effect"))))
                visit(child, name)

        visit(tree, "<module>")
    return tuple(sites)


class TestEverySiteStatesItsEffect:
    """The twin of :class:`TestEveryRecordSiteChoosesACategory`, for ``effect``.

    **What it asserts:** every matched call of :data:`EXPECTED_SITES`' seven kinds except the
    two that inherit (``record_chained``, ``record_chained_to``) passes ``effect=``; a site's
    value is ``"abort"`` unless :data:`EFFECT_EXCEPTIONS` names its module and function; and each
    exception holds exactly the values listed -- so a descriptive family moved to ``abort``, or a
    behavioural one to ``report``, fails here by name.

    **What it does not reach:** whether a family's class is right -- decided per family and
    held by ``test_uncarried_losses.py`` behaviourally; and a site whose
    value is an expression other than the three shapes :func:`_effect_of` names, which it
    reports as ``<expression>`` and so fails.
    """

    def test_every_site_but_the_inheriting_two_passes_effect(self) -> None:
        missing = [
            (module, function)
            for kind, module, function, effect in _effect_sites()
            if kind not in _EFFECT_INHERITED and effect is None
        ]
        assert missing == []

    def test_the_inheriting_two_pass_none(self) -> None:
        handed = [
            (module, function)
            for kind, module, function, effect in _effect_sites()
            if kind in _EFFECT_INHERITED and effect is not None
        ]
        assert handed == []

    def test_every_site_states_abort_but_the_named_exceptions(self) -> None:
        exceptions: dict[tuple[str, str], list[str]] = {}
        for kind, module, function, effect in _effect_sites():
            if kind in _EFFECT_INHERITED:
                continue
            if effect != "abort":
                exceptions.setdefault((module, function), []).append(effect)
        assert exceptions == EFFECT_EXCEPTIONS

    def test_a_chained_entry_inherits_its_roots_effect(self) -> None:
        log = SkipLog()
        root = log.record("/P/X", "TAG", "root", category=SkipCategory.NOT_SUPPORTED, effect="report")
        chained = log.record_chained("/P/Y", "TAG", "chained", root=root)
        assert chained.effect == "report"

    def test_a_descriptive_entry_is_never_a_root(self) -> None:
        """A ``report`` entry documents an imported element, so it decides no fate (``SkipLog.first_at``)."""
        log = SkipLog()
        log.record("/P/X", "UUID", "documentation", category=SkipCategory.NOT_SUPPORTED, effect="report")
        assert log.first_at("/P/X") is None
        entry = log.record("/P/X", "TAG", "skipped", category=SkipCategory.NOT_SUPPORTED, effect="abort")
        assert log.first_at("/P/X") is entry

    def test_the_effect_has_no_default_and_is_one_of_two(self) -> None:
        with pytest.raises(TypeError):
            SkipLog().record("/P/X", "TAG", "reason", category=SkipCategory.NOT_SUPPORTED)  # type: ignore[call-arg]
        with pytest.raises(ValueError, match="effect must be one of"):
            SkipLog().record("/P/X", "TAG", "reason", category=SkipCategory.NOT_SUPPORTED, effect="warn")  # type: ignore[arg-type]
