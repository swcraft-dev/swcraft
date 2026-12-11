"""Inline ``ImportModel`` builders and the mapping chain under the merge verdict (``merge_verdict.decide_merges``)."""

from __future__ import annotations

from typing import Any

from swcraft_tools.arxml_import import (
    ExportDecisions,
    MappedInterfaces,
    PathRegistry,
    map_compositions,
    map_data_types,
    map_interfaces,
    map_swcs,
)
from swcraft_tools.arxml_import.merge import MergeDecisions, MergeGroup
from swcraft_tools.arxml_import.merge_verdict import decide_merges
from swcraft_tools.arxml_import.unresolved import UnresolvedReferences
from swcraft_tools.arxml_reader import (
    ComponentPrototypeInfo,
    CompositionInfo,
    ImportModel,
    SkipLog,
    SRDataElementInfo,
    SRInterfaceInfo,
    SwBaseTypeInfo,
    SwcInfo,
    SwcPortInfo,
)
from swcraft_tools.schema import DataDescriptionElement, DataType, Interface

APPLICATION_DEST = "APPLICATION-SW-COMPONENT-TYPE"


def group_named(decisions: MergeDecisions, key: str) -> MergeGroup:
    """Return the one group whose ``str(key)`` is *key*."""
    matches = [group for group in decisions.groups if str(group.key) == key]
    assert len(matches) == 1, f"expected exactly one group {key!r}, found {[str(g.key) for g in decisions.groups]}"
    return matches[0]


def map_types_under_verdict(model: ImportModel) -> tuple[MergeDecisions, list[DataType], PathRegistry, SkipLog]:
    """Run ``map_data_types`` under the verdict this model's own declarations take."""
    decisions = decide_merges(model)
    data_types, registry, skips = map_data_types(model, merges=decisions, elements=[])
    return decisions, data_types, registry, skips


def map_through_interfaces(
    model: ImportModel,
) -> tuple[MergeDecisions, list[DataType], PathRegistry, SkipLog, list[Interface], SkipLog]:
    """Run ``map_data_types`` then ``map_interfaces``, under the verdict this model's own declarations take."""
    decisions = decide_merges(model)
    forms: list[DataDescriptionElement] = []
    data_types, registry, type_skips = map_data_types(model, merges=decisions, elements=forms)
    interfaces, iface_skips = map_interfaces(
        ExportDecisions(model, merges=decisions), registry, data_types, elements=forms
    )
    return decisions, data_types, registry, type_skips, interfaces, iface_skips


def map_whole_chain(model: ImportModel) -> dict[str, Any]:
    """Run the whole mapping chain in ``run_import``'s order, under the verdict and the unresolved-reference policy.

    Both are threaded because ``run_import`` runs only that combination: without the policy a dangling reference drops
    its port, so a wrong merge of two such references would look harmless.
    """
    decisions = decide_merges(model)
    unresolved = UnresolvedReferences(model, decisions)
    forms: list[DataDescriptionElement] = []
    data_types, registry, type_skips = map_data_types(model, merges=decisions, unresolved=unresolved, elements=forms)
    interfaces, iface_skips = map_interfaces(
        ExportDecisions(model, merges=decisions, unresolved=unresolved), registry, data_types, elements=forms
    )
    swcs, swc_skips = map_swcs(
        ExportDecisions(model, merges=decisions, unresolved=unresolved),
        MappedInterfaces(interfaces, iface_skips),
        port_inits=registry.port_inits,
        variable_types={},
    )
    mapped, composition_skips = map_compositions(
        ExportDecisions(model, merges=decisions, unresolved=unresolved),
        swcs,
        MappedInterfaces(interfaces, iface_skips),
        registry,
        swc_skip_log=swc_skips,
    )
    return {
        "decisions": decisions,
        "unresolved": unresolved,
        "data_types": data_types,
        "registry": registry,
        "type_skips": type_skips,
        "interfaces": interfaces,
        "iface_skips": iface_skips,
        "swcs": swcs,
        "swc_skips": swc_skips,
        "mapped": mapped,
        "composition_skips": composition_skips,
    }


def make_base_type_info(path: str, name: str, *, size: int = 8, description: str = "") -> SwBaseTypeInfo:
    """Build a ``SwBaseTypeInfo`` of *size* bits, encoding ``NONE``, natively declared ``uint8``."""
    return SwBaseTypeInfo(
        path=path,
        name=name,
        size=size,
        encoding="NONE",
        native_declaration="uint8",
        description=description,
    )


def make_sr_interface_info(path: str, name: str, *, element: str = "value", type_ref: str) -> SRInterfaceInfo:
    """Build a sender-receiver interface with one data element *element* of type *type_ref*."""
    return SRInterfaceInfo(
        path=path,
        name=name,
        description="",
        data_elements=[SRDataElementInfo(name=element, type_ref=type_ref)],
    )


def make_port_info(path: str, name: str, kind: str, interface_ref: str) -> SwcPortInfo:
    """Build a port of *kind* (``P-PORT-PROTOTYPE`` or ``R-PORT-PROTOTYPE``) typed by *interface_ref*."""
    return SwcPortInfo(path=path, name=name, kind=kind, interface_ref=interface_ref, description="")


def make_swc_info(path: str, name: str, ports: list[SwcPortInfo]) -> SwcInfo:
    """Build a component holding *ports* and no runnable or event."""
    return SwcInfo(path=path, name=name, description="", ports=ports, runnables=[], events=[])


def root_composition_over(model: ImportModel, *paths: str) -> None:
    """Append to *model* a root composition placing *paths*.

    ``derive_root`` refuses two uninstantiated compositions, so a conflicting composition pair needs a root placing
    both.
    """
    model.compositions.append(
        CompositionInfo(
            path="/Acme/Root",
            name="Root",
            description="",
            ports=[],
            prototypes=[
                ComponentPrototypeInfo(
                    path=f"/Acme/Root/part{index}",
                    name=f"part{index}",
                    type_ref=path,
                    dest="COMPOSITION-SW-COMPONENT-TYPE",
                )
                for index, path in enumerate(paths)
            ],
            assembly_connectors=[],
            delegation_connectors=[],
        )
    )
