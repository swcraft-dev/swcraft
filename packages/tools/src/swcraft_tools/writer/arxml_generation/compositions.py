"""The composition emitters: prototypes, assembly connectors, delegations and their endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from lxml import etree

from swcraft_tools.data_description import DataDescription
from swcraft_tools.model_view import ModelInput
from swcraft_tools.schema import (
    Composition,
    CompositionMember,
    CompositionPort,
    Connector,
    ConnectorEndpoint,
    Delegation,
    Interface,
    SWComponent,
)
from swcraft_tools.validator import (
    delegation_context,
    interface_compatibility,
)
from swcraft_tools.writer.arxml_generation.components import emit_port
from swcraft_tools.writer.arxml_generation.model_checks import check_connectors
from swcraft_tools.writer.arxml_generation.naming import (
    APPLICATION_SWC_TAG,
    COMPOSITION_SWC_TAG,
    HOME_PACKAGE,
    placed_path,
)
from swcraft_tools.writer.arxml_xml import (
    COMPOSITIONS_LAYER,
    SWC_LAYER,
    ArxmlPackage,
    ShortNameScope,
    reference_element,
    set_description,
    set_long_name,
    set_uuid,
    sub_element,
)
from swcraft_tools.writer.composition_structure import (
    check_composition_hierarchy,
    compositions_by_name,
    member_type_ref,
    root_composition,
)


def _component_type_path(
    field: str,
    name: str,
    swc_map: dict[str, SWComponent],
    composition_index: dict[str, Composition],
    *,
    owner: str,
) -> tuple[str, str]:
    """Return the ``(path, DEST)`` a reference to the component type *name* carries.

    *field* (``type`` for a ``swc`` element, ``composition`` for a composition) is the only thing dispatched on. An
    **external stub** carries the source's own ``external_ref`` and ``external_dest`` verbatim.

    Args:
        owner: the composition the reference is emitted inside, for the message.

    Raises:
        ValueError: if the layer *field* names does not declare *name* (``rule:composition.member-unknown-type`` /
            ``rule:composition.member-unknown-composition``).
    """
    if field == "type":
        swc = swc_map.get(name)
        if swc is None:
            raise ValueError(f"Composition '{owner}' places component '{name}', which is not declared in swc/.")
        if swc.external:
            return swc.external_ref, swc.external_dest
        return placed_path(HOME_PACKAGE.COMPONENT_TYPES, name, layer=SWC_LAYER), APPLICATION_SWC_TAG
    if name not in composition_index:
        raise ValueError(f"Composition '{owner}' places composition '{name}', which is not declared in compositions/.")
    return placed_path(HOME_PACKAGE.COMPONENT_TYPES, name, layer=COMPOSITIONS_LAYER), COMPOSITION_SWC_TAG


def _declared_ports(
    field: str,
    name: str,
    swc_map: dict[str, SWComponent],
    composition_index: dict[str, Composition],
) -> dict[str, Any]:
    """Return the ports of the component type *name*, by name, in the layer *field* names.

    A ``Port`` and a ``CompositionPort`` are interchangeable here: callers read
    only ``direction``. An undeclared *name* answers an empty map; the caller
    reports it against the port it was looking for.
    """
    if field == "type":
        swc = swc_map.get(name)
        return {} if swc is None else {port.name: port for port in swc.ports}
    composition = composition_index.get(name)
    return {} if composition is None else {port.name: port for port in composition.ports}


def _member_of_type(
    composition: Composition,
    endpoint: ConnectorEndpoint,
    connector_name: str,
) -> CompositionMember:
    """Return the member of *composition* whose type is *endpoint*'s, or raise.

    Unambiguous because a type is placed at most once per composition. The fields are matched by meaning (``swc``
    against ``type``, ``composition`` against ``composition``), so an endpoint naming a composition never resolves
    to a component of the same name.

    Raises:
        ValueError: if no member of *composition* has that type
            (``rule:composition.connector-endpoint-not-a-member``).
    """
    wanted = _endpoint_type_ref(endpoint)
    for member in composition.members:
        if member_type_ref(member) == wanted:
            return member
    raise ValueError(
        f"Connector '{connector_name}' names type '{wanted[1]}', which is not a member of "
        f"composition '{composition.name}' in compositions/."
    )


def _endpoint_type_ref(endpoint: ConnectorEndpoint) -> tuple[str, str]:
    """Return ``(field, type name)`` of what a connector endpoint names.

    Keyed on the member's field names (``swc`` -> ``type``) so the answer
    compares directly with
    :func:`~swcraft_tools.writer.composition_structure.member_type_ref`'s.
    """
    if endpoint.swc is not None:
        return "type", endpoint.swc
    return "composition", str(endpoint.composition)


def _emit_component_prototypes(
    node: etree._Element,
    composition: Composition,
    swc_map: dict[str, SWComponent],
    composition_index: dict[str, Composition],
) -> etree._Element | None:
    """Emit one ``SW-COMPONENT-PROTOTYPE`` per declared member, in declaration order.

    **A type may be placed at most once here**: a connector endpoint names a type, and with two members of it the
    connector would be silently mis-wired. Placing one type in *several* compositions stays legal.

    Returns:
        The ``COMPONENTS`` element, or None when the composition has no members.

    Raises:
        ValueError: if a member's type is declared in neither layer, if one type is placed twice, or if two members
            share a ``SHORT-NAME`` (``rule:composition.member-unknown-type`` /
            ``rule:composition.member-unknown-composition``, ``rule:composition.member-type-repeated`` and
            ``rule:composition.duplicate-member``).
    """
    if not composition.members:
        return None
    placed: dict[tuple[str, str], list[str]] = {}
    for member in composition.members:
        placed.setdefault(member_type_ref(member), []).append(member.name)
    repeated = sorted((name, members) for (_field, name), members in placed.items() if len(members) > 1)
    if repeated:
        raise ValueError(
            f"Composition '{composition.name}' in compositions/ places "
            + "; ".join(f"type '{type_name}' as members {', '.join(names)}" for type_name, names in repeated)
            + "; a type may be placed at most once per composition, because a connector endpoint "
            "names the type and is resolved to its member."
        )
    components = sub_element(node, "COMPONENTS")
    scope = ShortNameScope(components, f"COMPONENTS of composition {composition.name!r}")
    for member in composition.members:
        field, type_name = member_type_ref(member)
        path, dest = _component_type_path(
            field,
            type_name,
            swc_map,
            composition_index,
            owner=composition.name,
        )
        prototype = scope.create("SW-COMPONENT-PROTOTYPE", member.name, member.uuid)
        set_description(prototype, member.description)
        reference_element(prototype, "TYPE-TREF", path, dest=dest)
    return components


def _emit_assembly_connector(
    scope: ShortNameScope,
    connector: Connector,
    owner: Composition,
    swc_map: dict[str, SWComponent],
    composition_index: dict[str, Composition],
) -> etree._Element:
    """Emit one ``ASSEMBLY-SW-CONNECTOR``.

    ``PROVIDER-IREF``/``REQUESTER-IREF`` carry **no** ``DEST``: they are plain
    wrappers, and only their children are references. The two children point
    into **different** base paths: ``CONTEXT-COMPONENT-REF`` at the member of the
    endpoint's type *inside owner*, ``TARGET-*-PORT-REF`` at the port of the
    *component type*; they differ whenever a member's name differs from its type's.

    ``from_`` is always the provide side and ``to`` the require side, enforced
    by :func:`check_connectors` before this is reached.
    """
    node = scope.create("ASSEMBLY-SW-CONNECTOR", connector.name, connector.uuid)
    set_description(node, connector.description)
    for wrapper_tag, endpoint, target_tag, target_dest in (
        ("PROVIDER-IREF", connector.from_, "TARGET-P-PORT-REF", "P-PORT-PROTOTYPE"),
        ("REQUESTER-IREF", connector.to, "TARGET-R-PORT-REF", "R-PORT-PROTOTYPE"),
    ):
        member = _member_of_type(owner, endpoint, connector.name)
        member_field, member_type = member_type_ref(member)
        type_path, _dest = _component_type_path(
            member_field,
            member_type,
            swc_map,
            composition_index,
            owner=owner.name,
        )
        wrapper = sub_element(node, wrapper_tag)
        reference_element(
            wrapper,
            "CONTEXT-COMPONENT-REF",
            f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, owner.name, layer=COMPOSITIONS_LAYER)}/{member.name}",
            dest="SW-COMPONENT-PROTOTYPE",
        )
        reference_element(wrapper, target_tag, f"{type_path}/{endpoint.port}", dest=target_dest)
    return node


@dataclass(frozen=True, kw_only=True)
class _CompositionTables:
    """The lookups every composition and every delegation in it is emitted against.

    Attributes:
        swc_map: each declared component by name.
        composition_index: each declared composition by name.
        interface_registry: each declared interface by name.
        type_registry: the types a delegation's compatibility judgement resolves against.
    """

    swc_map: dict[str, SWComponent]
    composition_index: dict[str, Composition]
    interface_registry: dict[str, Interface]
    type_registry: DataDescription


def _emit_delegation(
    scope: ShortNameScope,
    composition: Composition,
    delegation: Delegation,
    tables: _CompositionTables,
) -> etree._Element:
    """Emit one ``DELEGATION-SW-CONNECTOR``.

    The shape is the two AUTOSAR XSDs', identical in every composition group: ``SHORT-NAME``; ``INNER-PORT-IREF``
    holding one ``P-``/``R-PORT-IN-COMPOSITION-INSTANCE-REF`` with ``CONTEXT-COMPONENT-REF`` (the **prototype**)
    then ``TARGET-{P,R}-PORT-REF`` (the **type's** port); ``OUTER-PORT-REF`` at the composition's own boundary port.
    The variant follows from the two ports' declared direction, which must agree.

    Raises:
        ValueError: if the delegation names no member of its composition, if either port is undeclared, if the two
            directions disagree, or if the interface the required side of the delegation asks for is not satisfied
            by the one the provided side offers (``rule:composition.delegation-unknown-member``,
            ``rule:composition.delegation-unknown-port``, ``rule:composition.delegation-port-direction-mismatch``
            and ``rule:composition.delegation-interface-mismatch``).
    """

    members = {member.name: member for member in composition.members}
    member = members.get(delegation.member)
    if member is None:
        raise ValueError(
            f"Delegation '{delegation.name}' of composition '{composition.name}' names member "
            f"'{delegation.member}', which that composition does not declare "
            f"(compositions/)."
        )

    outer_ports = {port.name: port for port in composition.ports}
    outer = outer_ports.get(delegation.port)
    if outer is None:
        raise ValueError(
            f"Delegation '{delegation.name}' of composition '{composition.name}' names port "
            f"'{delegation.port}', which that composition does not declare "
            f"(compositions/)."
        )

    member_field, type_name = member_type_ref(member)
    inner = _declared_ports(member_field, type_name, tables.swc_map, tables.composition_index).get(
        delegation.member_port
    )
    if inner is None:
        raise ValueError(
            f"Delegation '{delegation.name}' of composition '{composition.name}' names port "
            f"'{delegation.member_port}' on member '{member.name}' of type '{type_name}', "
            f"which that type does not declare (compositions/)."
        )

    if outer.direction != inner.direction:
        raise ValueError(
            f"Delegation '{delegation.name}' of composition '{composition.name}' joins "
            f"'{delegation.port}' ({outer.direction}) to '{member.name}.{delegation.member_port}' "
            f"({inner.direction}); a delegation's two ports must declare the same direction."
        )

    # The interface, after the direction, as the validator reports it: AUTOSAR
    # requires the inner and the outer port of a DELEGATION-SW-CONNECTOR to
    # reference compatible port interfaces, and the XSD cannot express it (a
    # CLIENT-SERVER boundary port delegated onto a SENDER-RECEIVER member port
    # validates at 4.2.2 and 4.3.0), so this refusal and
    # `check_composition_consistency`'s report are the whole gate.
    #
    # The INNER port's interface is the required side of both clauses --
    # `[constr_1070]`/`[constr_1080]` 1(a) for a `require` delegation, the
    # subset; clause 2(a) for a `provide` one, where ONE shared compatible member
    # suffices -- and the outer port's is the provided side. The clause is chosen
    # by the OUTER port's direction; the guard above has established that the two
    # ports agree. The same name on both sides needs no resolution.
    if outer.interface != inner.interface:
        incompatibility = interface_compatibility(
            inner.interface,
            outer.interface,
            # Asked of the validator so the reporting and the refusing half
            # choose the same clause for one pair of ports.
            context=delegation_context(outer.direction),
            interfaces=tables.interface_registry,
            data_types=tables.type_registry,
        )
        if incompatibility is not None:
            raise ValueError(
                f"Delegation '{delegation.name}' of composition '{composition.name}' joins "
                f"'{delegation.port}' ({outer.interface}) to '{member.name}.{delegation.member_port}' "
                f"({inner.interface}): {incompatibility.subject}."
            )

    provided = outer.direction == "provide"
    letter = "P" if provided else "R"
    port_dest = f"{letter}-PORT-PROTOTYPE"

    node = scope.create("DELEGATION-SW-CONNECTOR", delegation.name, delegation.uuid)
    set_description(node, delegation.description)
    inner_iref = sub_element(node, "INNER-PORT-IREF")
    instance = sub_element(inner_iref, f"{letter}-PORT-IN-COMPOSITION-INSTANCE-REF")
    reference_element(
        instance,
        "CONTEXT-COMPONENT-REF",
        f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, composition.name, layer=COMPOSITIONS_LAYER)}/{member.name}",
        dest="SW-COMPONENT-PROTOTYPE",
    )
    type_path, _dest = _component_type_path(
        member_field,
        type_name,
        tables.swc_map,
        tables.composition_index,
        owner=composition.name,
    )
    reference_element(instance, f"TARGET-{letter}-PORT-REF", f"{type_path}/{delegation.member_port}", dest=port_dest)
    reference_element(
        node,
        "OUTER-PORT-REF",
        f"{placed_path(HOME_PACKAGE.COMPONENT_TYPES, composition.name, layer=COMPOSITIONS_LAYER)}/{delegation.port}",
        dest=port_dest,
    )
    return node


def _emit_composition(
    package: ArxmlPackage,
    composition: Composition,
    connectors: list[Connector],
    tables: _CompositionTables,
) -> etree._Element:
    """Emit one declared composition as a package element.

    Its children, in the schema's order: ``SHORT-NAME``, ``LONG-NAME`` (only for a ``title`` other than the
    ``name``), ``DESC``, ``PORTS`` (emitted even when empty), ``COMPONENTS`` and ``CONNECTORS`` (omitted when
    empty). Boundary ports are in declaration order; ``CONNECTORS`` holds the assembly connectors in read order,
    then the delegations in declaration order.

    Args:
        connectors: the assembly connectors drawn inside it, in read order.

    Raises:
        ValueError: if a boundary port names an undeclared interface, if a member or endpoint type is undeclared, or
            if a delegation does not resolve.
    """
    interfaces = [
        _composition_port_interface(composition, port, tables.interface_registry) for port in composition.ports
    ]

    node = package.create_element(COMPOSITION_SWC_TAG, composition.name, composition.uuid, layer=COMPOSITIONS_LAYER)
    if composition.title != composition.name:
        set_long_name(node, composition.title)
    set_description(node, composition.description)
    ports_node = sub_element(node, "PORTS")
    port_scope = ShortNameScope(ports_node, f"PORTS of composition {composition.name!r}")
    for port, iface in zip(composition.ports, interfaces):
        set_uuid(emit_port(port_scope, port, iface), port.uuid)

    _emit_component_prototypes(node, composition, tables.swc_map, tables.composition_index)

    if connectors or composition.delegations:
        connectors_node = sub_element(node, "CONNECTORS")
        scope = ShortNameScope(connectors_node, f"CONNECTORS of composition {composition.name!r}")
        for connector in connectors:
            _emit_assembly_connector(scope, connector, composition, tables.swc_map, tables.composition_index)
        for delegation in composition.delegations:
            _emit_delegation(scope, composition, delegation, tables)
    return node


def _composition_port_interface(
    composition: Composition,
    port: CompositionPort,
    interface_registry: dict[str, Interface],
) -> Interface:
    """Resolve a boundary port's declared interface, or raise.

    Raises:
        ValueError: if the interface is not declared in
            ``model_root/interfaces/``.
    """
    iface = interface_registry.get(port.interface)
    if iface is None:
        raise ValueError(
            f"Interface '{port.interface}' referenced by composition '{composition.name}' port "
            f"'{port.name}' is not declared in interfaces/"
        )
    return iface


def emit_compositions(
    package: ArxmlPackage,
    compositions: list[Composition],
    swcs: list[SWComponent],
    connectors: list[Connector],
    interface_registry: dict[str, Interface],
    model_root: ModelInput,
    type_registry: DataDescription,
) -> list[etree._Element]:
    """Emit every declared composition, in read order, or nothing at all.

    A composition is emitted whether or not any connector exists. Every connector is attributed to a composition
    (``connector.composition``, or the root when it is ``None``) before the first element is created.

    Args:
        type_registry: the types a delegation's compatibility judgement resolves against. **Required**: with an
            empty default the delegation gate would silently lose its type half.

    Returns:
        Every emitted ``COMPOSITION-SW-COMPONENT-TYPE``, in read order.

    Raises:
        ValueError: if the connector consistency check fails, if the hierarchy contains a cycle, if no composition
            declares ``root: true`` while one is needed, if a connector names a composition that is not declared, or
            for any resolution failure the emitters below document; nothing is written in any case.
    """
    if not compositions:
        if connectors:
            raise ValueError(
                "connectors/ declares connectors but compositions/ declares no composition to draw them inside."
            )
        return []

    if connectors:
        check_connectors(model_root)

    composition_index = compositions_by_name(compositions)
    swc_map = {swc.name: swc for swc in swcs}

    # A cyclic hierarchy is emitted without recursing anywhere (one composition
    # per read-order slot and a closed loop of TYPE-TREFs), so nothing else would
    # notice it.
    check_composition_hierarchy(composition_index)

    # The root is only needed when a connector leaves `composition` unset;
    # `check-model`'s `rule:composition.no-root` holds it unconditionally.
    root: Composition | None = None
    by_composition: dict[str, list[Connector]] = {composition.name: [] for composition in compositions}
    for connector in connectors:
        if connector.composition is None:
            if root is None:
                root = root_composition(compositions)
            owner_name = root.name
        else:
            owner_name = connector.composition
            if owner_name not in composition_index:
                raise ValueError(
                    f"Connector '{connector.name}' names composition '{owner_name}', which is not "
                    f"declared in compositions/."
                )
        by_composition[owner_name].append(connector)

    tables = _CompositionTables(
        swc_map=swc_map,
        composition_index=composition_index,
        interface_registry=interface_registry,
        type_registry=type_registry,
    )
    return [
        _emit_composition(package, composition, by_composition[composition.name], tables)
        for composition in compositions
    ]
