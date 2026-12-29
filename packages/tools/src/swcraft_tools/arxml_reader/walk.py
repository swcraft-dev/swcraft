"""The walk over an ARXML file: :func:`read_arxml`, the package walk and the typed-element dispatch."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from swcraft_tools.arxml_reader.component_readers import (
    ADMIN_DATA,
    foreign_admin_data,
    is_the_writers_own_admin_data,
    own_marker_sdgs,
    read_application_swc,
    read_composition,
    read_swc_timing,
)
from swcraft_tools.arxml_reader.model import (
    ABORT,
    AR_NS,
    ELEMENTS,
    KNOWN_ELEMENT_TAGS,
    REPORT,
    SHORT_NAME,
    ImportModel,
    RawElement,
    SkipCategory,
    ar_tag,
    duplicate_name_reason,
    local_tag,
    source_uuid,
)
from swcraft_tools.arxml_reader.number_grammar import OTHER_LIMIT, is_infinite_limit, parse_exact_number
from swcraft_tools.arxml_reader.reporting import (
    DESCRIPTIVE_ADMIN_DATA_OWNERS,
    UUID_CARRYING_TAGS,
    extract_description,
    first_claimants,
    report_documentation_group,
    report_package_content,
    report_unread_child,
    report_value_type_constraint,
)
from swcraft_tools.arxml_reader.type_readers import (
    read_app_array_data_type,
    read_app_primitive_data_type,
    read_app_record_data_type,
    read_compu_method,
    read_constant_specification,
    read_cs_interface,
    read_data_constr,
    read_data_type_mapping_set,
    read_impl_data_type,
    read_sr_interface,
    read_sw_base_type,
    read_unit,
)
from swcraft_tools.arxml_version import (
    XSI_NAMESPACE,
    schema_filename_from_location,
)

_AR_PACKAGE = ar_tag("AR-PACKAGE")
_AR_PACKAGES = ar_tag("AR-PACKAGES")


_TYPED_ELEMENT_READERS = {
    "SW-BASE-TYPE": ("sw_base_types", read_sw_base_type),
    "IMPLEMENTATION-DATA-TYPE": ("impl_data_types", read_impl_data_type),
    "APPLICATION-PRIMITIVE-DATA-TYPE": ("app_primitive_data_types", read_app_primitive_data_type),
    "APPLICATION-RECORD-DATA-TYPE": ("app_record_data_types", read_app_record_data_type),
    "APPLICATION-ARRAY-DATA-TYPE": ("app_array_data_types", read_app_array_data_type),
    "COMPU-METHOD": ("compu_methods", read_compu_method),
    "UNIT": ("units", read_unit),
    "DATA-CONSTR": ("data_constrs", read_data_constr),
    "DATA-TYPE-MAPPING-SET": ("data_type_mapping_sets", read_data_type_mapping_set),
    "SENDER-RECEIVER-INTERFACE": ("sr_interfaces", read_sr_interface),
    "CLIENT-SERVER-INTERFACE": ("cs_interfaces", read_cs_interface),
    "APPLICATION-SW-COMPONENT-TYPE": ("swcs", read_application_swc),
    "COMPOSITION-SW-COMPONENT-TYPE": ("compositions", read_composition),
    "CONSTANT-SPECIFICATION": ("constant_specs", read_constant_specification),
    "SWC-TIMING": ("swc_timings", read_swc_timing),
}


#: The tags a component's or a composition's mapper reads straight from their container, by the list each is in.
#: A path two of them in two lists share is decided where both are mapped (``ImportModel.shared_paths``); two of one
#: list keep the walk's line, and that list's mapper refuses the second by name as well. A composition reads no
#: ``behaviours``: the composition mapper skips such a declaration of a shared path itself.
LIST_READ_FROM_ITS_CONTAINER = {
    "P-PORT-PROTOTYPE": "ports",
    "R-PORT-PROTOTYPE": "ports",
    "PR-PORT-PROTOTYPE": "ports",
    "SW-COMPONENT-PROTOTYPE": "members",
    "ASSEMBLY-SW-CONNECTOR": "connectors",
    "DELEGATION-SW-CONNECTOR": "connectors",
    "SWC-INTERNAL-BEHAVIOR": "behaviours",
}


def _decided_by_a_mapper(first: str, later: str) -> bool:
    """Whether a path declared as *first* and then as *later* is left to the mappers rather than dropped here."""
    lists = (LIST_READ_FROM_ITS_CONTAINER.get(first), LIST_READ_FROM_ITS_CONTAINER.get(later))
    return None not in lists and lists[0] != lists[1]


def _extract_typed_elements(model: ImportModel) -> None:
    """Post-pass over the path index: turn every recognized top-level element into its typed dataclass.

    Only entries whose *own* tag is a recognized top-level kind are extracted; nested descendants
    (APPLICATION-RECORD-ELEMENT, COMPU-SCALE, ...) are read from the owning element's node by the reader functions
    above, so they are never double-processed.
    """
    for entry in model.path_index.values():
        target = _TYPED_ELEMENT_READERS.get(entry.tag)
        if target is None:
            continue
        list_name, reader = target
        getattr(model, list_name).append(reader(entry, model.skip_log))
    _carry_value_type_ranges(model)


def _value_type_bound(side: str, text: str | None, interval: str | None, lost: list[str]) -> int | float | None:
    """One ``INTERNAL-CONSTRS`` limit of a value type's range, or ``None``; *lost* gains what is not carried.

    ``INFINITE`` and the side's own infinite spelling (:func:`is_infinite_limit`) state no bound and read back as
    an absent one, with nothing lost; ``CLOSED`` and an absent ``INTERVAL-TYPE`` (``Limit.intervalType``'s
    default) read back as the bound. The other side's infinity, ``OPEN`` and any other interval on a finite limit, a
    text that is not a finite number and a finite number no model value holds exactly are not carried. The bound
    is carried **exactly** (:func:`parse_exact_number`).
    """
    if text is None:
        return None
    if is_infinite_limit(text, OTHER_LIMIT[side]):
        lost.append(f"a {side} spelling the other side's infinity")
        return None
    if interval == "INFINITE" or is_infinite_limit(text, side):
        return None
    if interval not in (None, "CLOSED"):
        lost.append(f"an INTERVAL-TYPE {interval} {side}")
        return None
    value, no_exact_value = parse_exact_number(text, grammar="formula")
    if no_exact_value:
        lost.append(f"a {side} no model value holds exactly")
    elif value is None:
        lost.append(f"a {side} that is not a finite number")
    return value


def _carry_value_type_ranges(model: ImportModel) -> None:
    """Read every ``VALUE`` implementation type's range, and report what is not carried.

    Runs once every element is read, because a range is two elements: the type's ``DATA-CONSTR-REF`` and the
    ``DATA-CONSTR`` it names. The bounds are the first rule's ``INTERNAL-CONSTRS`` limits (``[TPS_SWCT_01288]``:
    internal constraints are interpreted with respect to implementation data types). Family F17, one line per type
    keyed ``({type}/SW-DATA-DEF-PROPS, DATA-CONSTR-REF)``, names everything else: a constraint the file does not
    declare (``OUTSIDE_FILE``), a second rule, no ``INTERNAL-CONSTRS`` in the first rule, a ``PHYS-CONSTRS`` no
    application primitive of the file reads, any element beside the two limits, an ``OPEN`` limit, one spelling the
    other side's infinity, one that is not a finite number, one no model value holds exactly, and a lower bound
    above the upper one (then neither bound is carried).

    A constraint no ``VALUE`` implementation type reads keeps its ``INTERNAL-CONSTRS`` reported as unread content:
    an application type's range is its ``PHYS-CONSTRS``.

    What this does not reach: whether the application primitive that reads a shared constraint's
    ``PHYS-CONSTRS`` is itself imported -- the mapper's later skip of that type does not turn the value type's
    line on.
    """
    constr_by_path = {constr.path: constr for constr in model.data_constrs}
    application_refs = {app.data_constr_ref for app in model.app_primitive_data_types if app.data_constr_ref}
    value_refs: set[str] = set()
    for impl in model.impl_data_types:
        if impl.category != "VALUE" or not impl.data_constr_ref:
            continue
        value_refs.add(impl.data_constr_ref)
        constr = constr_by_path.get(impl.data_constr_ref)
        if constr is None:
            report_value_type_constraint(
                impl.path,
                f"the DATA-CONSTR {impl.data_constr_ref} is not declared in this file",
                model.skip_log,
                category=SkipCategory.OUTSIDE_FILE,
            )
            continue
        lost: list[str] = []
        if constr.rule_count > 1:
            lost.append(f"{constr.rule_count - 1} further DATA-CONSTR-RULE(s)")
        if not constr.internal_present:
            lost.append("a DATA-CONSTR-RULE with no INTERNAL-CONSTRS")
        if constr.phys_present and impl.data_constr_ref not in application_refs:
            lost.append("PHYS-CONSTRS, an application data type's range")
        lost.extend(f"{tag} in INTERNAL-CONSTRS" for tag in constr.internal_other_tags)
        lower = _value_type_bound("LOWER-LIMIT", constr.internal_lower_text, constr.internal_lower_interval, lost)
        upper = _value_type_bound("UPPER-LIMIT", constr.internal_upper_text, constr.internal_upper_interval, lost)
        if lower is not None and upper is not None and lower > upper:
            lost.append("a LOWER-LIMIT above the UPPER-LIMIT, so neither bound")
            lower = upper = None
        impl.value_min, impl.value_max = lower, upper
        if lost:
            report_value_type_constraint(impl.path, ", ".join(lost), model.skip_log)
    for constr in model.data_constrs:
        if constr.path in value_refs:
            continue
        for rule, internal in constr.internal_constrs:
            report_unread_child(
                internal, f"{constr.path}/DATA-CONSTR-RULES", "DATA-CONSTR-RULE", first_claimants(rule), model.skip_log
            )


def _index_named_element(el: ET.Element, parent_path: str, model: ImportModel) -> None:
    """Recursively index `el` and every named descendant by AUTOSAR path.

    Called only for a KNOWN_ELEMENT_TAGS top-level ELEMENTS child or a descendant of one; everything nested inside
    is indexed. The path is extended only at elements carrying a direct SHORT-NAME child, so grouping containers
    (PORTS, RUNNABLES, ...) are transparent.

    Skipped and reported:

    * a second element computing an already indexed path: the first is kept, the colliding one and its subtree
      are not indexed -- unless the two are of two lists of :data:`LIST_READ_FROM_ITS_CONTAINER`: then the
      later one is judged and walked too, and kept in ``ImportModel.shared_paths`` for its mapper to decide;
    * an element outside the AUTOSAR namespace (checked first), tagged `{namespace}LOCAL` (`{}LOCAL` for none) so
      that it equals no deferred element tag, with nothing under it walked;
    * a direct `ADMIN-DATA` child, once per element, its content neither imported nor preserved -- except, on a
      `SWC-INTERNAL-BEHAVIOR`, exactly the block the writer mints (:func:`is_the_writers_own_admin_data`), which
      `read_application_swc` reads into `SwcInfo.swcraft_markers`. A `SWCRAFT` group anywhere else, or of any other
      shape, is foreign and still aborts a component import.

    **What the reader does not reach:**

    * (i) an element in the AUTOSAR namespace that no mapper reads is dropped without a skip entry (`LONG-NAME`
      and `INTRODUCTION` included), except where a mapper enumerates a container's children itself (`PORTS`,
      `_BEHAVIOUR_CHILDREN`, `_RUNNABLE_CHILDREN`);
    * (ii) the children of `AR-PACKAGE` and of the `AUTOSAR` root, a foreign `ADMIN-DATA` there included;
    * (iii) attributes in a foreign namespace;
    * (iv) XML comments and processing instructions, which `ET.parse` discards.

    So the rule that content the importer cannot represent aborts a component import does not hold for (i) and
    (ii).
    """
    if not el.tag.startswith(f"{{{AR_NS}}}"):
        namespace, _, local = el.tag[1:].partition("}") if el.tag.startswith("{") else ("", "", el.tag)
        model.skip_log.record(
            path=f"{parent_path}/{local}",
            tag=f"{{{namespace}}}{local}",
            reason=(
                f"element {local} outside the AUTOSAR namespace ({namespace or 'no namespace'}) "
                "has no SWCraft representation -- not imported or preserved"
            ),
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )
        return
    name = el.findtext(SHORT_NAME)
    if name is not None:
        path = f"{parent_path}/{name}"
        first = model.path_index.get(path)
        if first is not None and not _decided_by_a_mapper(first.tag, local_tag(el.tag)):
            # One file declaring one path twice is not a split (splitting is across files, GST R4.3.0
            # :1065-1071): the two share one parent and so one name space -- [constr_2508], unless the file is
            # variant-rich. There the line drops "malformed export", which the variant clause would contradict.
            malformed = "" if model.variant_rich else "malformed export, "
            model.skip_log.record_reason(
                path,
                local_tag(el.tag),
                duplicate_name_reason(
                    f"duplicate full AUTOSAR path (already indexed as {model.path_index[path].tag!r}) -- "
                    f"{malformed}this declaration is dropped",
                    variant_rich=model.variant_rich,
                ),
                effect="abort",
            )
            return
        tag = local_tag(el.tag)
        # The documentation group (family F13) and a DESC not carried exactly (F14) are judged here, once for
        # every indexed element. A behaviour's DESC is its closed table's, reported whole.
        report_documentation_group(el, path, tag, model.skip_log)
        uuid = source_uuid(el)
        if uuid is not None and tag in UUID_CARRYING_TAGS:
            # Of a shared path, the first stated: the first declaration is indexed before the walk can know that a
            # later one shares its path. The composition mapper replaces it with the kept declaration's
            # (`MappedCompositions.shared_path_uuids`); a component's port and behaviour keep this one.
            model.source_uuids.setdefault(path, uuid)
        judged = tag != "SWC-INTERNAL-BEHAVIOR"
        raw = RawElement(
            path=path,
            tag=tag,
            node=el,
            description=extract_description(el, path if judged else None, model.skip_log if judged else None),
        )
        if first is not None:
            model.shared_paths.setdefault(path, [first]).append(raw)
        else:
            model.path_index[path] = raw
    else:
        path = parent_path

    if el.findall(ADMIN_DATA) and not is_the_writers_own_admin_data(el):
        reason = (
            f"ADMIN-DATA/SDG vendor metadata on {local_tag(el.tag)} "
            f"'{name or path}' has no SWCraft representation -- not "
            "imported or preserved"
        )
        if own_marker_sdgs(el):
            # The mixed block: say what was not read, and that SWCraft's own group was. Appended only here, so
            # an export's purely foreign lines keep their exact text.
            reason += f" (foreign SDG {', '.join(foreign_admin_data(el))}; the SWCRAFT group beside it is read)"
        # Keyed at the element itself: the tag names the child. Descriptive on a budget's two elements,
        # behavioural elsewhere.
        model.skip_log.record(
            path=path,
            tag="ADMIN-DATA",
            reason=reason,
            category=SkipCategory.NOT_SUPPORTED,
            effect=REPORT if local_tag(el.tag) in DESCRIPTIVE_ADMIN_DATA_OWNERS else ABORT,
        )

    for child in list(el):
        if local_tag(child.tag) == "SHORT-NAME":
            continue
        _index_named_element(child, path, model)


def _walk_package(
    package_el: ET.Element,
    parent_path: str,
    model: ImportModel,
) -> None:
    """Recursively walk one AR-PACKAGE, indexing its ELEMENTS and recording package structure.

    No package selection happens here: `--packages` is a dependency-closure selection after mapping, because
    selecting a composition pulls in leaf SWCs declared in other packages.
    """
    name = package_el.findtext(SHORT_NAME)
    path = f"{parent_path}/{name}"
    model.packages.append(path)
    report_package_content(package_el, path, model.skip_log)

    elements_el = package_el.find(ELEMENTS)
    if elements_el is not None:
        for child in list(elements_el):
            tag = local_tag(child.tag)
            if tag not in KNOWN_ELEMENT_TAGS:
                child_name = child.findtext(SHORT_NAME) or "<unnamed>"
                model.skip_log.record(
                    path=f"{path}/{child_name}",
                    tag=tag,
                    reason="unrecognized element tag inside ELEMENTS",
                    category=SkipCategory.NOT_SUPPORTED,
                    effect="abort",
                )
                continue
            _index_named_element(child, path, model)

    sub_packages_el = package_el.find(_AR_PACKAGES)
    if sub_packages_el is not None:
        for sub_package_el in sub_packages_el.findall(_AR_PACKAGE):
            _walk_package(sub_package_el, path, model)


def read_arxml(path: str) -> ImportModel:
    """Parse one ARXML file into an ImportModel.

    Args:
        path: filesystem path to the ARXML export file.

    Raises:
        FileNotFoundError: `path` does not exist.
        ValueError: the file is not well-formed XML, with a one-line message (file + line/column).
    """
    try:
        tree = ET.parse(path)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"ARXML file not found: {path}") from exc
    except ET.ParseError as exc:
        raise ValueError(f"Malformed ARXML in {path}: {exc}") from exc

    root = tree.getroot()
    model = ImportModel(
        source_path=str(path),
        declared_schema=schema_filename_from_location(root.get(f"{{{XSI_NAMESPACE}}}schemaLocation")),
        variant_rich=next(root.iter(ar_tag("VARIATION-POINT")), None) is not None,
    )

    ar_packages_el = root.find(_AR_PACKAGES)
    if ar_packages_el is None:
        # No AR-PACKAGES at all is a valid (if useless) AUTOSAR document --
        # an empty ImportModel, not an error.
        return model

    for package_el in ar_packages_el.findall(_AR_PACKAGE):
        _walk_package(package_el, parent_path="", model=model)

    _extract_typed_elements(model)

    return model
