"""The sender-receiver and client-server interface emitters and their data-element properties."""

from __future__ import annotations

from lxml import etree

from swcraft_tools.data_description import DataDescription
from swcraft_tools.schema import (
    ArrayDataType,
    CSInterface,
    DataElement,
    ImplementationArrayDataType,
    Interface,
    ReferenceDataType,
    SRInterface,
)
from swcraft_tools.validator.init_values import external_type_chain, reference_chain_end
from swcraft_tools.writer.arxml_generation.data_types import emit_type_reference, interface_type_ref
from swcraft_tools.writer.arxml_generation.init_values import emit_init_constants, emit_init_value_reference
from swcraft_tools.writer.arxml_generation.naming import (
    SW_CALIBRATION_ACCESS_LITERALS,
    SW_IMPL_POLICY_LITERALS,
    prototype_type,
    referenced_type,
)
from swcraft_tools.writer.arxml_xml import (
    ArxmlPackage,
    ShortNameScope,
    set_description,
    sub_element,
)


def _emit_sr_interface(
    package: ArxmlPackage,
    iface: SRInterface,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit a sender-receiver interface as a ``SENDER-RECEIVER-INTERFACE``.

    Every data element's type is resolved before the first element is created. ``IS-SERVICE`` states ``is_service``:
    ``isService`` is multiplicity 1 on ``PortInterface`` (Table 3.18 of SWCT R4.2.2) with no default, so a silent
    model states ``false``. A ``VARIABLE-DATA-PROTOTYPE`` carries ``SW-DATA-DEF-PROPS`` only when its data element
    states a ``sw_calibration_access`` or ``sw_impl_policy``, and an ``INIT-VALUE`` reference after its
    ``TYPE-TREF`` when it carries an ``init``.

    Raises:
        ValueError: if a data element's type is not declared.
    """
    for data_element in iface.data_elements:
        element_type, element_application = prototype_type(data_element)
        interface_type_ref(element_type, type_registry, application=element_application)
    node = package.create_element("SENDER-RECEIVER-INTERFACE", iface.name, iface.uuid)
    set_description(node, iface.description)
    sub_element(node, "IS-SERVICE", iface.is_service)
    elements = sub_element(node, "DATA-ELEMENTS")
    scope = ShortNameScope(elements, f"DATA-ELEMENTS of interface {iface.name!r}")
    for data_element in iface.data_elements:
        prototype = scope.create("VARIABLE-DATA-PROTOTYPE", data_element.name, data_element.uuid)
        set_description(prototype, data_element.description)
        _emit_data_element_props(prototype, data_element)
        element_type, element_application = prototype_type(data_element)
        emit_type_reference(prototype, "TYPE-TREF", element_type, type_registry, application=element_application)
        emit_init_value_reference(prototype, iface.name, data_element)
    return node


def _emit_data_element_props(prototype: etree._Element, data_element: DataElement) -> etree._Element | None:
    """Emit a data element's ``SW-DATA-DEF-PROPS``, or nothing when it states neither value.

    A stated ``sw_calibration_access`` and then a stated ``sw_impl_policy`` in one
    ``SW-DATA-DEF-PROPS-CONDITIONAL``, the order ``SW-DATA-DEF-PROPS-CONTENT`` gives them (XSD 4.2.2
    ``:59340``/``:59437``, 4.3.0 ``:68576``/``:68673``), under the ``SW-DATA-DEF-PROPS`` the ``DATA-PROTOTYPE``
    group puts before ``TYPE-TREF`` (4.2.2 ``:14935``, 4.3.0 ``:16772``); the caller appends it after the ``DESC``.

    An absent value writes nothing, which the standard defines: ``notAccessible`` (``[TPS_SWCT_01559]``, SWCT R4.2.2
    ``:15610``, R4.3.0 ``:16757``) and ``standard`` (``[TPS_SWCT_02000]``, R4.2.2 ``:15287``, R4.3.0 ``:16416``). A
    stated one is written, the explicit default included. The combination ``[constr_1017]`` refuses is refused by
    the model's load.
    """
    return emit_sw_data_def_props(prototype, data_element.sw_calibration_access, data_element.sw_impl_policy)


def emit_sw_data_def_props(
    prototype: etree._Element, access: str | None, policy: str | None = None
) -> etree._Element | None:
    """Emit ``SW-DATA-DEF-PROPS`` with a stated calibration access and implementation policy, or nothing.

    The one place the block's shape is written, for a data element
    (:func:`_emit_data_element_props`) and a variable
    (:func:`components._emit_inter_runnable_variables`). A variable has no
    ``sw_impl_policy`` field, so none is written: the standard's default,
    ``standard``, is the only value ``[constr_2038]`` / ``[constr_2039]`` admit
    for either role. An absent value writes nothing.
    """
    if access is None and policy is None:
        return None
    props = sub_element(prototype, "SW-DATA-DEF-PROPS")
    conditional = sub_element(sub_element(props, "SW-DATA-DEF-PROPS-VARIANTS"), "SW-DATA-DEF-PROPS-CONDITIONAL")
    if access is not None:
        sub_element(conditional, "SW-CALIBRATION-ACCESS", SW_CALIBRATION_ACCESS_LITERALS[access])
    if policy is not None:
        sub_element(conditional, "SW-IMPL-POLICY", SW_IMPL_POLICY_LITERALS[policy])
    return props


def _emit_cs_interface(
    package: ArxmlPackage,
    iface: CSInterface,
    type_registry: DataDescription,
) -> etree._Element:
    """Emit a client-server interface as a ``CLIENT-SERVER-INTERFACE``.

    Every argument's type is resolved before the first element is created, as in
    :func:`_emit_sr_interface`. An operation with no arguments emits no
    ``ARGUMENTS`` wrapper, and ``DIRECTION`` is the uppercased model value.
    ``IS-SERVICE`` states ``is_service``. Each ``ARGUMENT-DATA-PROTOTYPE``
    carries ``SW-CALIBRATION-ACCESS NOT-ACCESSIBLE`` and, after its
    ``DIRECTION``, ``SERVER-ARGUMENT-IMPL-POLICY USE-ARGUMENT-TYPE``, except
    where :func:`_argument_policy_omitted` says otherwise.

    Raises:
        ValueError: if an argument's type is not declared.
    """
    for operation in iface.operations:
        for argument in operation.arguments:
            argument_type, argument_application = prototype_type(argument)
            interface_type_ref(argument_type, type_registry, application=argument_application)
    node = package.create_element("CLIENT-SERVER-INTERFACE", iface.name, iface.uuid)
    set_description(node, iface.description)
    sub_element(node, "IS-SERVICE", iface.is_service)
    operations = sub_element(node, "OPERATIONS")
    operation_scope = ShortNameScope(operations, f"OPERATIONS of interface {iface.name!r}")
    for operation in iface.operations:
        operation_node = operation_scope.create("CLIENT-SERVER-OPERATION", operation.name, operation.uuid)
        set_description(operation_node, operation.description)
        if not operation.arguments:
            continue
        arguments = sub_element(operation_node, "ARGUMENTS")
        argument_scope = ShortNameScope(
            arguments, f"ARGUMENTS of operation {operation.name!r} in interface {iface.name!r}"
        )
        for argument in operation.arguments:
            prototype = argument_scope.create("ARGUMENT-DATA-PROTOTYPE", argument.name, argument.uuid)
            set_description(prototype, argument.description)
            props = sub_element(prototype, "SW-DATA-DEF-PROPS")
            variants = sub_element(props, "SW-DATA-DEF-PROPS-VARIANTS")
            conditional = sub_element(variants, "SW-DATA-DEF-PROPS-CONDITIONAL")
            sub_element(conditional, "SW-CALIBRATION-ACCESS", "NOT-ACCESSIBLE")
            argument_type, argument_application = prototype_type(argument)
            emit_type_reference(prototype, "TYPE-TREF", argument_type, type_registry, application=argument_application)
            sub_element(prototype, "DIRECTION", argument.direction.upper())
            if not _argument_policy_omitted(argument_type, type_registry, application=argument_application):
                sub_element(prototype, "SERVER-ARGUMENT-IMPL-POLICY", "USE-ARGUMENT-TYPE")
    return node


def _argument_policy_omitted(type_name: str, type_registry: DataDescription, *, application: bool) -> bool:
    """Return whether an argument typed *type_name* carries no ``SERVER-ARGUMENT-IMPL-POLICY``.

    True for an array-typed argument (:func:`argument_array_typed`) and for one whose type is, or resolves through a
    reference chain to, an external type stub: a stub's content is declared elsewhere, so the absent attribute means
    the standard's default for whatever the type is.
    """

    return (
        argument_array_typed(type_name, type_registry, application=application)
        or external_type_chain(type_name, type_registry, application=application) is not None
    )


def argument_array_typed(type_name: str, type_registry: DataDescription, *, application: bool) -> bool:
    """Return whether an argument typed *type_name* is array-typed, directly or at the end of its reference chain.

    Table 4.8 (SWCT R4.2.2 ``:4469``, R4.3.0 ``:4852``): an absent ``SERVER-ARGUMENT-IMPL-POLICY`` means
    ``useArgumentType`` for primitive arguments and structures and ``useArrayBaseType`` for arrays. Stating
    ``USE-ARGUMENT-TYPE`` on an array would state the opposite of the default, so the element is omitted there --
    rather than written as ``USE-ARRAY-BASE-TYPE``, which ``[constr_1297]`` (R4.2.2 ``:4618``) conditions on the
    mapped implementation type's category. An external type stub is not array-typed
    (:func:`_argument_policy_omitted` covers it).
    """
    declared: object | None = referenced_type(type_name, type_registry, implementation=not application)
    if isinstance(declared, ReferenceDataType):
        declared = reference_chain_end(declared, type_registry)
    return isinstance(declared, ArrayDataType | ImplementationArrayDataType)


def emit_interfaces(
    package: ArxmlPackage,
    interfaces: list[Interface],
    type_registry: DataDescription,
) -> list[etree._Element]:
    """Emit every port interface into *package*, in the order they were read.

    Interfaces have no ordering constraint among themselves: they reference data
    types only, and the ``DataTypes`` package is always emitted first.

    Returns:
        Every emitted element, in emission order.

    Raises:
        ValueError: if any referenced type is undeclared.
    """
    emitted: list[etree._Element] = []
    for iface in interfaces:
        if isinstance(iface, SRInterface):
            # Each interface's init constants immediately before it, so every
            # reference into them points backwards.
            emitted.extend(emit_init_constants(package, iface, type_registry))
            emitted.append(_emit_sr_interface(package, iface, type_registry))
        elif isinstance(iface, CSInterface):
            emitted.append(_emit_cs_interface(package, iface, type_registry))
        # An external interface stub emits nothing: its target is declared
        # outside the project, and a port naming it carries the stub's own
        # reference pair (`emit_port`).
    return emitted
