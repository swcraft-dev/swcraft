"""The document: the checks and the data-type pass before it, its assembly, and the entry points.

:func:`build_workspace`, :func:`generate_arxml`, its CLI shim and :func:`generate_component_arxml`;
the package containment, name-space and termination refusals and the access-form check.
"""

from __future__ import annotations

import sys

from lxml import etree

from swcraft_tools.arxml_version import (
    DEFAULT_ARXML_VERSION,
    ArxmlVersion,
)
from swcraft_tools.capability_markers import COMPONENT_EXPORT_MARKERS
from swcraft_tools.data_description import DataDescription
from swcraft_tools.model_view import ModelInput, ModelView, as_view
from swcraft_tools.schema import (
    ApplicationDataType,
    ArrayDataType,
    BaseDataType,
    Composition,
    Connector,
    DataType,
    EnumDataType,
    ExternalDataType,
    ExternalInterface,
    Interface,
    MappingSet,
    RecordDataType,
    SRInterface,
    SWComponent,
    ValueDataType,
)
from swcraft_tools.validator import (
    NameSpaceMembers,
    async_call_records,
    components_without_termination_handling,
    implicit_read_records,
    name_space_collisions,
    termination_handling_message,
)
from swcraft_tools.writer.arxml_generation.components import emit_marker, emit_swcs
from swcraft_tools.writer.arxml_generation.compositions import emit_compositions
from swcraft_tools.writer.arxml_generation.data_types import (
    IMPLEMENTATION_PASS_EMITTERS,
    check_base_type_native_declarations,
    emit_application_type,
    emit_composite_types,
    emit_data_description_elements,
    emit_implementation_types,
    emit_mapping_sets,
    emit_sw_base_type,
    emit_value_type,
)
from swcraft_tools.writer.arxml_generation.interfaces import emit_interfaces
from swcraft_tools.writer.arxml_generation.model_checks import (
    check_application_type_double_mappings,
    check_application_type_mappings,
    check_component_type_names,
    check_composition_names,
    check_connector_names,
    check_conversion_units,
    check_data_description_element_names,
    check_data_description_elements,
    check_data_events,
    check_disabled_modes,
    check_exclusive_areas,
    check_inter_runnable_variables,
    check_mapping_set_names,
    check_port_com_specs,
    check_queued_reads,
    check_queued_receivers,
    check_runnable_symbols,
    check_service_composition_ports,
    refuse_duplicate_uuids,
    refuse_operation_event_findings,
    refuse_rule_records,
)
from swcraft_tools.writer.arxml_generation.naming import (
    COMPU_METHOD_SUFFIX,
    HOME_PACKAGE,
    IMPLEMENTATION_SUFFIX,
    PACKAGE_PLACEMENT,
    RESERVED_DATA_TYPE_FORM_RULES,
    TIMING_SUFFIX,
    check_component_names,
    check_data_type_names,
    check_interface_names,
    emits_swc_timing,
    generates_kind_form,
    home_of,
    init_constant_name,
)
from swcraft_tools.writer.arxml_xml import (
    COMPOSITIONS_LAYER,
    SWC_LAYER,
    ArxmlDocument,
    PackagePlacement,
    PlacementKey,
)
from swcraft_tools.writer.composition_structure import check_external_stubs

#: Every data-type class :func:`_build_document` accounts for: the classes its
#: passes select, and the external type stub, which no pass emits by design (a
#: reference naming one carries the stub's own pair). Any other class is refused
#: (``TypeError``, fail-closed), and ``packages/tools/tests/test_impl_composites_arxml.py``
#: pins this set equal to the ``DataType`` union's members, so a new kind cannot
#: be left out of the document silently.
_DATA_TYPE_PASS_KINDS: frozenset[type] = frozenset(
    {
        BaseDataType,
        ValueDataType,
        *IMPLEMENTATION_PASS_EMITTERS,
        ApplicationDataType,
        EnumDataType,
        RecordDataType,
        ArrayDataType,
        ExternalDataType,
    }
)


def _check_model_and_build_type_registry(
    view: ModelView,
    version: ArxmlVersion,
    swcs: list[SWComponent],
    interfaces: list[Interface],
    connectors: list[Connector],
    description: DataDescription,
    compositions: list[Composition],
    mapping_sets: list[MappingSet],
) -> DataDescription:
    """Run every up-front guard over the model, in ``check-model``'s order, and return the type registry.

    The guards run before the first element is created, so a model one of them
    refuses never reaches an emitter. The returned registry is the data
    description in which a name declared twice resolves to its last declaration;
    it is built once, before the first guard that resolves a type through it, and
    the emitters resolve through it too.

    Returns:
        The data description with last-declaration-wins resolution.

    Raises:
        ValueError: on the first model one of the guards refuses.
    """
    data_types = list(description.data_types)

    # The units, compu methods and data constraints first: a reference naming no
    # element, or a compu method of the wrong category, would otherwise meet a
    # guard that resolves it.
    check_data_description_elements(description)

    # Duplicate names, collisions with generated names and illegal identifiers
    # are rejected before the registries are built: a `{x.name: x}` dict
    # silently drops the duplicate. These guards are unconditional; an empty
    # layer makes each a no-op.
    check_data_type_names(data_types)
    check_data_description_element_names(description)
    check_base_type_native_declarations(data_types)
    check_interface_names(interfaces)
    check_component_names(swcs)
    check_connector_names(connectors)
    check_composition_names(compositions)
    check_component_type_names(swcs, compositions)
    check_mapping_set_names(mapping_sets)
    check_application_type_mappings(swcs, interfaces, data_types, mapping_sets)
    check_application_type_double_mappings(swcs, mapping_sets)
    check_external_stubs(swcs, interfaces, data_types)
    # After the stub shapes (a stub declares no runnable) and the name guards (a
    # duplicated port or runnable name is refused first).
    refuse_operation_event_findings(swcs, view)
    # Last declaration wins here, where `read_data_description`'s view and
    # `validator.interface_index` are first-wins. That is unobservable only
    # because the name guards above refused a name declared twice; removing one
    # would let the writer and the validator judge different elements. The view
    # holds the units, compu methods and data constraints too, so a validator
    # predicate asked with it resolves a reference field as `check-model` does.
    type_registry = DataDescription.last_declared([*data_types, *description.elements])
    # The remaining twins run in `check_cross_layer_consistency`'s order, so of
    # two offenders the one `check-model` lists first is refused.
    check_port_com_specs(swcs, interfaces, type_registry)
    check_runnable_symbols(swcs)
    check_queued_receivers(swcs, interfaces)
    check_disabled_modes(swcs, interfaces)
    check_queued_reads(swcs, interfaces)
    check_service_composition_ports(compositions, interfaces)
    check_conversion_units(description)
    check_inter_runnable_variables(swcs, type_registry, mapping_sets)
    check_exclusive_areas(swcs)
    check_data_events(swcs, interfaces)
    # The asynchronous call's result count is judged at the version this run generates.
    _check_access_forms(swcs, interfaces, version)
    return type_registry


def _emit_data_type_layers(
    document: ArxmlDocument,
    description: DataDescription,
    data_types: list[DataType],
    mapping_sets: list[MappingSet],
    type_registry: DataDescription,
) -> None:
    """Emit every data type layer into *document*, each into its own package, in dependency order.

    The order: base types, units, compu methods and data constraints, value
    types, the implementation pass, application types (each preceded by its
    derived ``UNIT``/``COMPU-METHOD``/``DATA-CONSTR``), composites topologically
    sorted, and the declared mapping sets last.
    """
    # Each pass emits into its layer's package under /DataTypes, which the
    # document opens with its first element, so the packages appear in the
    # passes' order and a layer with no element emits none.
    #
    # Pass 1 — base types: one SW-BASE-TYPE each, and nothing else.
    for dt in data_types:
        if isinstance(dt, BaseDataType):
            emit_sw_base_type(document.home(HOME_PACKAGE.BASE_TYPES), dt)

    # Pass 1a — units, compu methods and data constraints, each layer in its
    # reader's order, before every type that names one.
    emit_data_description_elements(document, description)

    # Pass 2 — value types: an IMPLEMENTATION-DATA-TYPE of category VALUE over the base type.
    for dt in data_types:
        if isinstance(dt, ValueDataType):
            emit_value_type(document.home(HOME_PACKAGE.IMPLEMENTATION_TYPES), dt, type_registry)

    # Pass 3 — the implementation pass: every reference type (TYPE_REFERENCE),
    # implementation record (STRUCTURE), implementation array (ARRAY) and pointer
    # (DATA_REFERENCE), in one dependency order, so every reference points back.
    emit_implementation_types(document.home(HOME_PACKAGE.IMPLEMENTATION_TYPES), data_types, type_registry)

    # Pass 4 — the declared application types, each preceded by the UNIT, the
    # COMPU-METHOD and the DATA-CONSTR its own fields derive.
    for dt in data_types:
        if isinstance(dt, ApplicationDataType):
            emit_application_type(document.home(HOME_PACKAGE.APPLICATION_TYPES), dt)

    # Pass 5 — composites (enum/record/array), in dependency order.
    composites = [dt for dt in data_types if isinstance(dt, (EnumDataType, RecordDataType, ArrayDataType))]
    emit_composite_types(document.home(HOME_PACKAGE.APPLICATION_TYPES), composites, type_registry)

    # Pass 6 — the declared mapping sets, last in the package, after every type
    # a map may name.
    emit_mapping_sets(document.home(HOME_PACKAGE.MAPPING_SETS), mapping_sets, type_registry)


def _build_document(model_root: ModelInput, version: ArxmlVersion | str = DEFAULT_ARXML_VERSION) -> ArxmlDocument:
    """Read every generated layer of *model_root* through one view and emit the whole document.

    The view is handed to the two validator checks the guards call, so each layer is read once.

    Nothing is written before this returns, so a failed build leaves no outputs. The order is DataTypes ->
    PortInterfaces -> ComponentTypes; a reference points forward in two places only: a ``SW-COMPONENT-PROTOTYPE``
    naming a composition emitted after it, and a reference from a root's own element into one of its sub-packages.

    Raises:
        ValueError: on a YAML file failing schema validation (naming its path); an unsupported *version*; an illegal
            or colliding ``SHORT-NAME``, declared or generated; an undeclared or wrongly kinded reference; a
            dependency cycle; a non-``application`` SWC; any model an up-front guard refuses (each the writer's half
            of a ``check-model`` rule); a composition or connector that does not resolve; a free text XML 1.0 cannot
            carry (``rule:text.xml-unrepresentable-character``); an element created outside its placement (a writer
            defect); two names of one AUTOSAR name space equal ignoring case (``rule:name.name-space-collision``,
            after emission, or during it for a package-level pair); a non-stub component without
            ``handle_termination_and_restart`` (``rule:swc.undeclared-termination-and-restart``); and last one
            ``uuid`` two holders hold (``rule:identity.duplicate-uuid``).
        TypeError: if a declared data type kind is selected by no emission pass.
    """
    # Parsed before the first layer is read: a bad version is the caller's typo,
    # not the model's, and reading the whole model to reject it would report it
    # behind whatever model error happened to come first.
    version = ArxmlVersion.from_string(version)

    view = as_view(model_root)
    swcs = view.swcs
    interfaces = view.interfaces
    connectors = view.connectors
    description = view.data_description
    data_types = list(description.data_types)
    compositions = view.compositions
    mapping_sets = view.mapping_sets

    elements = description.elements
    type_registry = _check_model_and_build_type_registry(
        view, version, swcs, interfaces, connectors, description, compositions, mapping_sets
    )
    interface_registry: dict[str, Interface] = {iface.name: iface for iface in interfaces}

    # Fail-closed: every declared kind is one some pass selects, or the external
    # type stub, which a reference carries as its own pair and no pass emits.
    unemitted = sorted({dt.kind for dt in data_types if type(dt) not in _DATA_TYPE_PASS_KINDS})
    if unemitted:
        raise TypeError(f"no data-type pass emits the kind(s) {unemitted}")
    space = NameSpaceMembers(
        swcs=swcs,
        interfaces=interfaces,
        data_types=data_types,
        compositions=compositions,
        connectors=connectors,
        mapping_sets=mapping_sets,
        elements=elements,
    )
    # The reset in `finally` keeps the placement from leaking into a later caller
    # of an emitter when a pass refuses the model.
    placement = _package_placement(space)
    document = ArxmlDocument(version, placement=placement)
    placement_token = PACKAGE_PLACEMENT.set(placement)
    try:
        _emit_data_type_layers(document, description, data_types, mapping_sets, type_registry)
        emit_interfaces(document.port_interfaces, interfaces, type_registry)
        emit_swcs(
            document.component_types,
            swcs,
            interface_registry,
            frozenset(ms.name for ms in mapping_sets),
            type_registry,
        )
        # The compositions come after every component type they place.
        emit_compositions(
            document.component_types, compositions, swcs, connectors, interface_registry, view, type_registry
        )
    finally:
        PACKAGE_PLACEMENT.reset(placement_token)
    # The post-emission guards run before anything is written, in this order, so
    # a model that failed an earlier guard, an emitter or `check_connectors`
    # keeps its first error. A package-level case-only pair never gets here:
    # `ArxmlPackage`'s case-folding claim refused it during emission.
    _check_package_containment(document)
    _check_name_space_collisions(space)
    # The emitter writes nothing for `None`, so this is the one refusal of a
    # missing termination handling.
    _check_termination_and_restart(swcs)
    # Last, as `check-model` reports the rule last.
    refuse_duplicate_uuids(view)

    return document


def build_workspace(model_root: ModelInput) -> ArxmlDocument:
    """Read all SWCs, interfaces, connectors and data types from *model_root* (a root or a view).

    Returns a populated :class:`ArxmlDocument` at the default AUTOSAR version (another version enters at
    :func:`generate_arxml`); raises every ``ValueError`` :func:`_build_document` documents.
    """
    return _build_document(model_root)


def generate_arxml(
    model_root: ModelInput,
    output_path: str,
    *,
    version: ArxmlVersion | str = DEFAULT_ARXML_VERSION,
) -> str:
    """Generate ARXML from the YAML model at model_root and write it to output_path.

    Creates parent directories of output_path if they do not exist. Nothing is written or moved when the model is
    rejected: the whole document is built and validated in memory first. Then a file at output_path whose bytes
    differ is moved to ``<stem>_old<suffix>`` beside it, one kept, an identical one never
    (:meth:`ArxmlDocument.save` has the whole rule).

    Returns:
        The output path as a string, spelled for the platform: relative stays relative, separators come back native.

    Raises:
        ValueError: for an unsupported *version* (refused before the first layer is read), and for every model error
            :func:`_build_document` documents.
    """
    return _build_document(model_root, version).save(output_path, keep_previous=True)


def generate_arxml_cli() -> None:
    """Run the CLI entry point: swcraft-generate-arxml <model_root> <output_path> (keeps a ``_old`` file, silently)."""
    if len(sys.argv) < 3:
        print("Usage: swcraft-generate-arxml <model_root> <output_path>", file=sys.stderr)
        sys.exit(1)
    model_root = sys.argv[1]
    output_path = sys.argv[2]
    generate_arxml(model_root, output_path)


# ---------------------------------------------------------------------------
# The component export's capability markers
# ---------------------------------------------------------------------------


def generate_component_arxml(
    model_root: ModelInput,
    output_path: str,
    *,
    version: ArxmlVersion | str = DEFAULT_ARXML_VERSION,
) -> str:
    """Run :func:`generate_arxml` for a component export: the same document plus the capability markers.

    Every ``SWC-INTERNAL-BEHAVIOR`` gets each of ``capability_markers.COMPONENT_EXPORT_MARKERS``, in order
    (:func:`emit_marker`). A marker is a statement about the **exporter**, never about the component; the
    whole-model ``generate arxml`` never emits them.

    Raises:
        ValueError: exactly what :func:`generate_arxml` raises.
    """
    document = _build_document(model_root, version)
    behaviors = [node for node in document.root.iter() if etree.QName(node).localname == "SWC-INTERNAL-BEHAVIOR"]
    for behavior in behaviors:
        for marker in COMPONENT_EXPORT_MARKERS:
            emit_marker(behavior, marker)
    return document.save(output_path)


def _package_placement(space: NameSpaceMembers) -> PackagePlacement:
    """Read the model's package placement into one table, before the first element is created.

    Every declared non-external root-level element enters under its home and layer with its own ``package``, and
    every generated form it can produce with its owner's home, layer and package, whether or not the emitter will
    create it; the exception is ``{swc}_Timing``, entered only where emitted. External stubs enter nothing. A
    declared element wins over a generated form of its name. Nothing is moved to avoid a collision.

    Raises:
        ValueError: when two declared elements, or two generated forms, of one home and layer name one element in two
            places (a defect of the table: the up-front guards refuse such a name first).
    """
    entries: dict[PlacementKey, str | None] = {}
    declared: set[PlacementKey] = set()

    def enter(
        home: PackagePlacement.Home,
        name: str,
        package: str | None,
        *,
        layer: str | None = None,
        is_declared: bool = False,
    ) -> None:
        key = (home.value, PackagePlacement.layer_at(home.value, layer), name)
        if key in declared and not is_declared:
            return
        if key in entries and entries[key] != package and (is_declared == (key in declared)):
            raise ValueError(
                f"{name!r} is placed twice in {home.value}, in {entries[key]!r} and in {package!r}: "
                "the writer cannot emit one element in two packages"
            )
        entries[key] = package
        if is_declared:
            declared.add(key)

    for dt in space.data_types:
        if isinstance(dt, ExternalDataType):
            continue
        home = home_of(dt)
        enter(home, dt.name, dt.package, is_declared=True)
        if generates_kind_form(dt, (EnumDataType,)):  # from `literals` alone
            enter(home, f"{dt.name}{COMPU_METHOD_SUFFIX}", dt.package)
        for suffix, _what, kind, _fields in RESERVED_DATA_TYPE_FORM_RULES:
            if isinstance(dt, kind):
                enter(home, f"{dt.name}{suffix}", dt.package)
    for element in space.elements:
        enter(home_of(element), element.name, element.package, is_declared=True)
    for mapping_set in space.mapping_sets:
        enter(home_of(mapping_set), mapping_set.name, mapping_set.package, is_declared=True)
    for iface in space.interfaces:
        if isinstance(iface, ExternalInterface):
            continue
        enter(HOME_PACKAGE.PORT_INTERFACES, iface.name, iface.package, is_declared=True)
        if isinstance(iface, SRInterface):
            for data_element in iface.data_elements:
                enter(HOME_PACKAGE.PORT_INTERFACES, init_constant_name(iface.name, data_element.name), iface.package)
    for swc in space.swcs:
        if swc.external:
            continue
        enter(HOME_PACKAGE.COMPONENT_TYPES, swc.name, swc.package, layer=SWC_LAYER, is_declared=True)
        enter(HOME_PACKAGE.COMPONENT_TYPES, f"{swc.name}{IMPLEMENTATION_SUFFIX}", swc.package, layer=SWC_LAYER)
        if emits_swc_timing(swc):  # scoped to emission
            enter(HOME_PACKAGE.COMPONENT_TYPES, f"{swc.name}{TIMING_SUFFIX}", swc.package, layer=SWC_LAYER)
    for composition in space.compositions:
        enter(
            HOME_PACKAGE.COMPONENT_TYPES,
            composition.name,
            composition.package,
            layer=COMPOSITIONS_LAYER,
            is_declared=True,
        )
    return PackagePlacement(entries=entries, declared=frozenset(declared))


def _check_package_containment(document: ArxmlDocument, placement: PackagePlacement | None = None) -> None:
    """Prove, after emission, that the document holds what its placement table says, or raise.

    Containment, deliberately not equality (equality would restate every emitter's own condition):

    1. every element a root or an open layer package created is one of the table's entries under that package's key,
       in the package the entry names, and every sub-package it created is in the table's sub-package set for that
       key;
    2. every declared non-external root-level element was created.

    A failure is a writer defect, never a model one.

    Args:
        placement: the table to check against; the document's own when ``None``.

    Raises:
        ValueError: naming every element and sub-package outside the table, and every declared element that was not
            created.
    """
    placement = document.placement if placement is None else placement
    problems: list[str] = []
    created: set[PlacementKey] = set()
    for package in document.placed_packages():
        key = package.key
        stray = sorted(set(package.sub_package_claims) - placement.sub_packages[key])
        problems.extend(f"sub-package {key}/{name} is not in the placement table" for name in stray)
        for placed, layer, name in package.element_claims:
            created.add((key, layer, name))
            if not placement.knows(key, name, layer=layer):
                problems.append(f"{key} element {name!r} is not in the placement table")
            elif placement.package_of(key, name, layer=layer) != placed:
                problems.append(
                    f"{key} element {name!r} was created in {placed!r}, "
                    f"the table places it in {placement.package_of(key, name, layer=layer)!r}"
                )
    problems.extend(
        f"declared {root} element {name!r} was never created"
        for root, _layer, name in sorted(placement.declared - created, key=str)
    )
    if problems:
        raise ValueError("Package placement containment failed: " + "; ".join(problems))


def _check_name_space_collisions(space: NameSpaceMembers) -> None:
    """Refuse a model two of whose names share one AUTOSAR name space ignoring case.

    The writer's twin of ``rule:name.name-space-collision``. ``[constr_2508]``: a ``SHORT-NAME`` is unique ignoring
    case within the name space of its nearest ``Identifiable`` (``[TPS_GST_00018]``), and the nested per-container
    ``ShortNameScope`` objects compare exactly, one container at a time, so none of them sees a case-only pair or a
    name repeated across two containers of one owner.

    It runs after emission and before anything is written; a package-level case-only pair is refused earlier, during
    emission, by ``ArxmlPackage``.

    Raises:
        ValueError: naming every group, each in the predicate's one sentence.
    """

    collisions = name_space_collisions(space)
    if collisions:
        raise ValueError("rule:name.name-space-collision: " + "; ".join(collision.sentence for collision in collisions))


def _check_termination_and_restart(swcs: list[SWComponent]) -> None:
    """Refuse a model with a component that sets no termination handling.

    The writer's twin of ``rule:swc.undeclared-termination-and-restart``. ``handleTerminationAndRestart`` has
    multiplicity 1 at R4.2.2 and R4.3.0, the only versions SWCraft writes. It runs **last**, after emission and
    before anything is written, so an earlier error is reported first.

    Raises:
        ValueError: listing every offending component, each in the rule's one sentence.
    """

    missing = components_without_termination_handling(swcs)
    if missing:
        raise ValueError(
            "rule:swc.undeclared-termination-and-restart: "
            + "; ".join(termination_handling_message(swc.name) for swc in missing)
        )


def _check_access_forms(swcs: list[SWComponent], interfaces: list[Interface], version: ArxmlVersion) -> None:
    """Refuse an implicit read or an asynchronous call ``check-model`` refuses, before emission.

    The calls are judged at the version this run **generates**, so ``--arxml-version`` decides whether an
    asynchronous call with no result point is refused (``[constr_2006]`` of R4.2.2) or not (R4.3.0).

    Raises:
        ValueError: listing every finding, ``rule:<id>: <message>`` each.
    """

    refuse_rule_records([*implicit_read_records(swcs, interfaces), *async_call_records(swcs, version)])
