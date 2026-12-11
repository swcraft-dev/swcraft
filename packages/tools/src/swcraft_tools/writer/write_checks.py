"""The checks a model write runs before it touches a file.

Identifier conformance of declared and generated names, the reserved SWC and data-type names, the
writability of port and variable init values, the interface init constants and the runnable access
names, with :class:`ReservedNameError`, the refusal the editing engine classifies. Nothing here writes;
``elements`` calls these checks before its writes.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable

import yaml

from swcraft_tools.identifier import MAX_IDENTIFIER_LENGTH, GeneratedForm, check_identifier
from swcraft_tools.model_view import ModelInput, ModelView, as_view
from swcraft_tools.rendering import render_model_scalar
from swcraft_tools.schema import (
    DataElement,
    DataType,
    EnumDataType,
    ExternalDataType,
    ExternalInterface,
    ImplementationArrayDataType,
    ImplementationRecordDataType,
    RecordDataType,
    Runnable,
    SWComponent,
)
from swcraft_tools.validator import (
    access_point_collision_repair,
    data_description_package_path,
    data_type_layer,
    emitted_access_point_names,
    is_unwritable_integer,
    result_point_sites,
    shared_access_point_names,
    stated_access_point_names,
    suggest_identifier,
    variable_access_entries,
)

# The SHORT-NAMEs the ARXML writer generates for itself, imported from the
# generator's facade so the write-time and generation-time guards cannot
# disagree; ``arxml_generation`` imports nothing from here.
from swcraft_tools.writer.arxml_generation import (
    ACCESS_LIST_PREFIXES,
    IMPLEMENTATION_SUFFIX,
    INIT_CONSTANT_ADDED_LENGTH,
    RESERVED_DATA_TYPE_FORM_RULES,
    RESERVED_DATA_TYPE_RULES,
    RESULT_POINT_PREFIX,
    TIMING_SUFFIX,
    VARIABLE_ACCESS_LIST_PREFIXES,
    access_point_added_length,
    emits_swc_timing,
    generated_data_type_forms,
    generates_kind_form,
    init_constant_name,
    runnable_access_entries,
)
from swcraft_tools.yaml_load import load_yaml_document


class ReservedNameError(ValueError):
    """A write the ARXML exporter's own rules refuse, carrying the element it is about.

    A :class:`ValueError` subclass, so every ``except ValueError`` around the
    writers still catches it; it adds the layer and the element, so the editing
    engine can classify the refusal without reading the message. The writer guards
    run during materialization, before pass D, so without it the
    ``consistency-violation`` the validator declares for these conditions would
    never be reached and a well-formed change set would die with an uncaught
    ``ValueError``. The messages stay prose.

    The class is wider than its name: :func:`_check_init_value_writable` raises it
    for an unwritable integer *value* (``interface.init-unwritable-integer``), which
    wants the same answer, ``consistency-violation`` at ``{layer, element}``. Read
    it as "a writer refusal pass D would have reported"; the message says which rule.
    """

    def __init__(self, layer: str, element: str, message: str) -> None:
        super().__init__(message)
        #: The registry layer name — ``swc``, ``data_types`` or ``interfaces``.
        self.layer = layer
        #: The declared name of the element the refusal is about.
        self.element = element


# ---------------------------------------------------------------------------
# Identifier conformance on write
# ---------------------------------------------------------------------------


def _suggest(name: str, max_length: int) -> str:
    """Return a conforming name to offer, worded as ``check-model`` words it.

    Borrows ``validator.suggest_identifier`` so a caller is never told two
    different things about one name.
    """

    return suggest_identifier(name, max_length=max_length)


def require_identifier(name: str, subject: str) -> None:
    """Reject a name that is not a legal AUTOSAR ``Identifier``.

    The write-path twin of the generation and ``check-model`` checks, so a create never succeeds into a state a later
    ``validate`` refuses. *name* is the name as it will be **emitted**; *subject* leads the message.

    Raises:
        ValueError: naming the offender, the reason and a conforming suggestion.
    """
    reason = check_identifier(name)
    if reason is None:
        return
    raise ValueError(
        f"{subject} '{name}' is not a legal AUTOSAR Identifier: {reason}. "
        f"Choose another name — for example '{_suggest(name, MAX_IDENTIFIER_LENGTH)}'."
    )


def check_generated_identifier(declared: str, emitted: str, added_length: int, subject: str) -> None:
    """Reject a *generated* ``SHORT-NAME`` the declared name does not predict.

    A legal declared name can produce an illegal emitted one: ``_InternalBehavior`` costs 17 characters, so a
    112-character component has a legal ``_Implementation`` and an illegal ``_InternalBehavior``.

    The parts are passed flat: one name, and a message that offers no stated field.
    :func:`_check_generated_pair_identifier` takes a :class:`GeneratedForm` for its two names and that field.

    Args:
        declared: the name the caller passed, which the suggestion derives from.
        emitted: the generated ``SHORT-NAME``, in its final shape.
        added_length: how many characters the writer adds to *declared* (a count, since an event name's ``_0``/``_1``
            counter adds a prefix and a suffix).
        subject: what the generated name is, e.g. ``"SWC 'A' generated SWC-INTERNAL-BEHAVIOR name"``.

    Raises:
        ValueError: naming the emitted form, its length, the reason and a
            conforming suggestion for the declared name.
    """
    reason = check_identifier(emitted)
    if reason is None:
        return
    budget = MAX_IDENTIFIER_LENGTH - added_length
    raise ValueError(
        f"{subject} '{emitted}' ({len(emitted)} characters) is not a legal AUTOSAR Identifier: "
        f"{reason}. Choose a name of at most {budget} characters — for example "
        f"'{_suggest(declared, budget)}'."
    )


def _check_generated_pair_identifier(form: GeneratedForm, subject: str) -> None:
    """Check a form derived from **two** names: the twin of :func:`check_generated_identifier`.

    The two names share ``MAX_IDENTIFIER_LENGTH - form.added_length`` characters (122 for
    ``{Interface}_{Element}_Init``, 125 for ``R_``/``W_``, 122 for ``Call_``). The message suggests shortening the
    longer one, on a tie the second (the member, referenced from nowhere else).

    Args:
        form: the generated form; ``form.declared`` holds the interface (init guard) or the port (access guard), then
            the member name; ``form.stated_field`` is offered as a repair, None when there is none.
        subject: what the generated name is, for the message.

    Raises:
        ValueError: naming both names, the emitted form, its length, the reason,
            the joint budget and a suggestion for the longer name.
    """
    first, second = form.declared
    reason = check_identifier(form.emitted)
    if reason is None:
        return
    budget = MAX_IDENTIFIER_LENGTH - form.added_length
    longer = first if len(first) > len(second) else second
    allowance = max(1, len(longer) - max(0, len(form.emitted) - MAX_IDENTIFIER_LENGTH))
    raise ValueError(
        f"{subject} '{form.emitted}' ({len(form.emitted)} characters) is not a legal AUTOSAR Identifier: "
        f"{reason}. '{first}' and '{second}' get {budget} characters between them; shorten "
        f"'{longer}' to at most {allowance} characters — for example '{_suggest(longer, allowance)}'."
        + (
            f" Or state {form.stated_field}: a stated name is written in place of the generated one."
            if form.stated_field
            else ""
        )
    )


def check_operation_event_identifier(
    swc_name: str, runnable_name: str, port: str, operation: str, emitted: str
) -> None:
    """Check ``OIT_{port}_{operation}``, the operation event's pair-named form.

    *emitted* is the **final** name, after ``_unique_event_names``' collision suffix. An illegal port or operation
    name is not charged here: one root cause, one offender.

    Raises:
        ValueError: naming the component, the runnable, the pair, the emitted form and the joint budget, if the
            emitted form is not a legal ``Identifier``.
    """
    _check_pair_event_identifier(
        swc_name, runnable_name, port, operation, emitted, "operation event", "OPERATION-INVOKED-EVENT"
    )


def _generated_data_type_forms(dt: DataType) -> tuple[tuple[str, str], ...]:
    """Return which field-scoped generated forms *dt* generates, whatever its kind.

    The predicate is :func:`~swcraft_tools.writer.arxml_generation.generated_data_type_forms`'s.

    Returns:
        ``(suffix, emitted element)`` pairs, in the writer's declared order.
    """
    minted = generated_data_type_forms(dt)
    return tuple(
        (suffix, what)
        for suffix, what, kind, _fields in RESERVED_DATA_TYPE_FORM_RULES
        if isinstance(dt, kind) and suffix in minted
    )


def check_data_type_identifiers(dt: DataType) -> None:
    """Run the identifier rule over every name a data type's file writes.

    Four groups a declared-name-only check would miss:

    * the kind-scoped generated forms of
      :data:`~swcraft_tools.writer.arxml_generation.RESERVED_DATA_TYPE_RULES`
      (``{x}_CompuMethod`` for an enum);
    * the field-scoped forms (:func:`_generated_data_type_forms`);
    * enum literal names, which become ``COMPU-SCALE``/``TEXT-TABLE`` entries;
    * record field names, which become ``APPLICATION-RECORD-ELEMENT``s.

    Called after the kind dispatch, because the rules are kind-scoped and the kind
    is only trustworthy once Pydantic has accepted the object.

    Raises:
        ValueError: on the first non-conforming generated or member name.
    """
    for suffix, what, base_kinds in RESERVED_DATA_TYPE_RULES:
        if generates_kind_form(dt, base_kinds):
            check_generated_identifier(
                dt.name,
                f"{dt.name}{suffix}",
                len(suffix),
                f"Data type '{dt.name}' generated {what} name",
            )
    for suffix, what in _generated_data_type_forms(dt):
        check_generated_identifier(
            dt.name,
            f"{dt.name}{suffix}",
            len(suffix),
            f"Data type '{dt.name}' generated {what} name",
        )
    if isinstance(dt, EnumDataType):
        # An enumeration naming a texttable states no literal.
        for literal in dt.literals or ():
            require_identifier(literal.name, f"Enum '{dt.name}' literal name")
    elif isinstance(dt, RecordDataType):
        for record_field in dt.fields:
            require_identifier(record_field.name, f"Record '{dt.name}' field name")
    elif isinstance(dt, ImplementationRecordDataType):
        # Each element is an IMPLEMENTATION-DATA-TYPE-ELEMENT named by its `name`.
        for implementation_element in dt.elements:
            require_identifier(implementation_element.name, f"Implementation record '{dt.name}' element name")
    elif isinstance(dt, ImplementationArrayDataType):
        # The array's one sub-element carries `element_name` as its SHORT-NAME.
        require_identifier(dt.element_name, f"Implementation array '{dt.name}' element name")


# ---------------------------------------------------------------------------
# the component's reserved names
# ---------------------------------------------------------------------------


def check_reserved_swc_name(
    model_root: ModelInput, name: str, *, external: bool = False, budgeted: bool = False
) -> None:
    """Reject an SWC name the ARXML writer generates for itself.

    Checked in both directions: ``A_Implementation`` beside an existing ``A``, and ``A`` beside an existing
    ``A_Implementation`` (``_InternalBehavior`` is nested in its component, so it is not reserved). A collision needs
    a component that EMITS the ``SWC-IMPLEMENTATION``, which an external stub never does: ``A_Implementation`` beside a
    stub ``A`` is free, and so is a stub ``A`` (*external*) beside ``A_Implementation``, as
    ``name.swc-implementation-collision`` judges it; a stub named ``A_Implementation`` beside an emitting ``A`` is
    still refused. ``{base}_Timing`` is reserved the same way for a component one of whose runnables declares a
    ``wcet``; the reverse direction is checked only when the caller says the component it writes is *budgeted*.

    Raises:
        ReservedNameError: if *name* would collide with a ``SWC-IMPLEMENTATION``
            or a ``SWC-TIMING`` in either direction.
    """
    view = as_view(model_root)
    if name.endswith(IMPLEMENTATION_SUFFIX):
        base = name[: -len(IMPLEMENTATION_SUFFIX)]
        if base and _emits_implementation(view, view.stored_path_of("swc", base)):
            raise ReservedNameError(
                "swc",
                name,
                f"SWC name '{name}' collides with the auto-generated SWC-IMPLEMENTATION name for "
                f"'{base}'. Choose another name.",
            )
    twin = f"{name}{IMPLEMENTATION_SUFFIX}"
    if not external and view.stored_path_of("swc", twin) is not None:
        raise ReservedNameError(
            "swc",
            name,
            f"SWC name '{name}' collides with the existing SWC '{twin}', which would then share a "
            "SHORT-NAME with this component's auto-generated SWC-IMPLEMENTATION. Choose another name.",
        )
    if name.endswith(TIMING_SUFFIX):
        base = name[: -len(TIMING_SUFFIX)]
        if base and _emits_timing(view, view.stored_path_of("swc", base)):
            raise ReservedNameError(
                "swc",
                name,
                f"SWC name '{name}' collides with the auto-generated SWC-TIMING name for '{base}', one of whose "
                "runnables declares a wcet. Choose another name.",
            )
    timing_twin = f"{name}{TIMING_SUFFIX}"
    if budgeted and view.stored_path_of("swc", timing_twin) is not None:
        raise ReservedNameError(
            "swc",
            name,
            f"SWC name '{name}' collides with the existing SWC '{timing_twin}', which would then share a "
            "SHORT-NAME with this component's auto-generated SWC-TIMING (one of its runnables declares a wcet). "
            "Choose another name.",
        )


def _emits_timing(view: ModelView, swc_file: str | None) -> bool:
    """Return whether the component stored at the root-relative *swc_file* emits a ``SWC-TIMING``.

    ``False`` for no file and for a file that does not load: no budget can be read
    off an unreadable file, and ``check-model`` reports that file first.
    """
    if swc_file is None:
        return False
    try:
        swc = SWComponent.model_validate(load_yaml_document(view.stored_text("swc", swc_file)))
    except (OSError, yaml.YAMLError, ValueError):  # ValidationError and UnicodeDecodeError are ValueErrors
        # An unreadable base lets `X_Timing` be created where a readable budgeted `X`
        # would refuse it; refusing would block a name on a file nothing can read. The
        # model is unbuildable until the file is fixed, and `check-model` then reports
        # the collision too.
        return False
    return emits_swc_timing(swc)


def _emits_implementation(view: ModelView, swc_file: str | None) -> bool:
    """Return whether the component stored at the root-relative *swc_file* emits a ``SWC-IMPLEMENTATION``.

    ``False`` for no file and for an external stub, read through ``SWComponent``
    so the flag is the one ``check-model`` loads. A file that does not load counts
    as emitting, so an unreadable base keeps its refusal.
    """
    if swc_file is None:
        return False
    try:
        swc = SWComponent.model_validate(load_yaml_document(view.stored_text("swc", swc_file)))
    except (OSError, yaml.YAMLError, ValueError):  # ValidationError and UnicodeDecodeError are ValueErrors
        return True
    return not swc.external


def check_reserved_data_type_name(model_root: ModelInput, dt: DataType) -> None:
    """Reject a data type name the ARXML writer generates for itself.

    The data-type twin of :func:`check_reserved_swc_name`: it refuses on write what
    ``arxml_generation.naming.check_data_type_names()`` refuses at generation, so no call
    creates a file the next build fails on. Checked in both directions:
    ``Mode_CompuMethod`` beside an enum ``Mode``, and an enum ``Mode`` beside an
    existing ``Mode_CompuMethod``. Only inside the package the form lies in
    (``data_description_package_path``): a type of another data description package
    may carry the name. Kind scoping is
    :data:`~swcraft_tools.writer.arxml_generation.RESERVED_DATA_TYPE_RULES` and
    :func:`~swcraft_tools.writer.arxml_generation.generates_kind_form`, read rather
    than restated, so this guard cannot disagree with generation.

    Raises:
        ReservedNameError: if *dt*'s name collides with a generated ``SHORT-NAME``
            in either direction. No fixed name is reserved: a mapping set is a
            declared element of its own layer.
    """

    name = dt.name
    # A type stub holds no SHORT-NAME, so it is never the twin a generated name
    # collides with; and only a type of *dt*'s own package is a sibling of a form
    # either of them generates.
    package = data_description_package_path(dt)
    declared = {
        existing.name: existing
        for existing in as_view(model_root).data_description.data_types
        if not isinstance(existing, ExternalDataType) and data_description_package_path(existing) == package
    }
    for suffix, what, base_kinds in RESERVED_DATA_TYPE_RULES:
        if name.endswith(suffix):
            base = name[: -len(suffix)]
            if base and generates_kind_form(declared.get(base), base_kinds):
                raise ReservedNameError(
                    data_type_layer(dt),
                    name,
                    f"Data type name '{name}' collides with the {what} auto-generated for "
                    f"'{base}'. Choose another name.",
                )
        if not generates_kind_form(dt, base_kinds):
            continue
        twin = f"{name}{suffix}"
        if twin in declared:
            raise ReservedNameError(
                data_type_layer(dt),
                name,
                f"Data type name '{name}' collides with the existing data type '{twin}', which "
                f"would then share a SHORT-NAME with this type's auto-generated {what}. "
                "Choose another name.",
            )

    # The field-scoped forms, in both directions: the stem's reservation depends
    # on what that stem DECLARES, not on its kind, so each direction asks
    # `_generated_data_type_forms` of the type at the other end.
    for suffix, what in _generated_data_type_forms(dt):
        twin = f"{name}{suffix}"
        if twin in declared:
            raise ReservedNameError(
                data_type_layer(dt),
                name,
                f"Data type name '{name}' collides with the existing data type '{twin}', which "
                f"would then share a SHORT-NAME with this type's auto-generated {what}. "
                "Choose another name.",
            )
    for suffix, what in dict.fromkeys((suffix, what) for suffix, what, _kind, _fields in RESERVED_DATA_TYPE_FORM_RULES):
        if not name.endswith(suffix):
            continue
        base = name[: -len(suffix)]
        stem = declared.get(base)
        # Which kinds generate a form is `generated_data_type_forms`' to say, for
        # every kind: asked of whatever the stem declares, never of a list here.
        if base and stem is not None and suffix in generated_data_type_forms(stem):
            raise ReservedNameError(
                data_type_layer(dt),
                name,
                f"Data type name '{name}' collides with the {what} auto-generated for '{base}'. Choose another name.",
            )


def _check_init_value_writable(interface_name: str, element_name: str, init: object) -> None:
    """Refuse an ``init`` carrying an integer this interpreter cannot write out.

    A value above ``sys.get_int_max_str_digits()`` would make every dump of the interface die; the detection is
    :func:`~swcraft_tools.validator.is_unwritable_integer`, so the refusal and ``interface.init-unwritable-integer``
    agree (with the limit disabled nothing is refused). The message names the value by ``bit_length()``.

    Raises:
        ReservedNameError: with ``layer="interfaces"``, so the editing engine
            answers it with ``consistency-violation``.
    """
    unwritable = _unwritable_init_integer(init)
    if unwritable is None:
        return
    path, value = unwritable
    raise ReservedNameError(
        "interfaces",
        interface_name,
        f"Interface '{interface_name}' data element '{element_name}' init value at "
        f"'{path}' is {render_model_scalar(value)}: writing it into the model file means "
        f"converting it to its decimal string, which is above this interpreter's "
        f"{sys.get_int_max_str_digits()}-digit limit "
        "(interface.init-unwritable-integer). Choose a value it can write.",
    )


def _unwritable_init_integer(init: object) -> tuple[str, object] | None:
    """Return the first integer in *init* this interpreter cannot write out, with its place, or ``None``.

    Depth first, the place spelled ``init``, ``.field``, ``[index]``; shared by
    :func:`_check_init_value_writable` and :func:`check_port_init_values_writable`.
    """

    def _walk(value: object, path: str) -> tuple[str, object] | None:
        if isinstance(value, dict):
            for key, member in value.items():
                found = _walk(member, f"{path}.{key}")
                if found is not None:
                    return found
            return None
        if isinstance(value, list):
            for index, member in enumerate(value):
                found = _walk(member, f"{path}[{index}]")
                if found is not None:
                    return found
            return None
        return (path, value) if is_unwritable_integer(value) else None

    return _walk(init, "init")


def check_port_init_values_writable(swc: SWComponent) -> None:
    """Refuse a port's own ``init`` carrying an integer this interpreter cannot write out.

    :func:`_check_init_value_writable`'s twin for a ``com_specs`` entry, for the
    same reason; called by ``writer.elements``' component guard, before the dump.
    It does not reach the ARXML import and the component exchange, which do not
    call it.

    Raises:
        ReservedNameError: with ``layer="swc"``, so the editing engine answers
            it with ``consistency-violation``.
    """
    for port in swc.ports:
        for entry in port.com_specs:
            if entry.init is None:
                continue
            unwritable = _unwritable_init_integer(entry.init)
            if unwritable is None:
                continue
            path, value = unwritable
            raise ReservedNameError(
                "swc",
                swc.name,
                f"SWC '{swc.name}' port '{port.name}' com_specs init value for data element "
                f"'{entry.data_element}' at '{path}' is {render_model_scalar(value)}: writing it into the model "
                f"file means converting it to its decimal string, which is above this interpreter's "
                f"{sys.get_int_max_str_digits()}-digit limit "
                "(interface.init-unwritable-integer). Choose a value it can write.",
            )


def check_variable_init_values_writable(swc: SWComponent) -> None:
    """Refuse a variable's ``init`` carrying an integer this interpreter cannot write out.

    :func:`check_port_init_values_writable`'s twin for the component's
    ``variables``, for the same reason; called by ``writer.elements``' component
    guard, before the dump. It does not reach the ARXML import and the component
    exchange, which do not call it.

    Raises:
        ReservedNameError: with ``layer="swc"``, so the editing engine answers
            it with ``consistency-violation``.
    """
    for variable in swc.variables:
        if variable.init is None:
            continue
        unwritable = _unwritable_init_integer(variable.init)
        if unwritable is None:
            continue
        path, value = unwritable
        raise ReservedNameError(
            "swc",
            swc.name,
            f"SWC '{swc.name}' variable '{variable.name}' init value at '{path}' is {render_model_scalar(value)}: "
            "writing it into the model file means converting it to its decimal string, which is above this "
            f"interpreter's {sys.get_int_max_str_digits()}-digit limit "
            "(interface.init-unwritable-integer). Choose a value it can write.",
        )


def check_interface_init_constants(model_root: ModelInput, name: str, elements: Iterable[DataElement]) -> None:
    """Run every guard one interface write owes its ``init`` fields.

    Three refusals about the name ``{I}_{E}_Init``, all unconditional (whether or not an element carries an ``init``):

    * the joint budget (:func:`_check_generated_pair_identifier`), a plain
      ``ValueError``, which the editing protocol answers as ``invalid-identifier``;
    * a collision with a declared interface name, in both directions;
    * two pairs deriving one constant: ``A_B``/``C`` and ``A``/``B_C`` both give
      ``A_B_C_Init``.

    A fourth, :func:`_check_init_value_writable`, runs last. An interface already stored under *name* is excluded.
    *elements* is empty for a client-server interface, which derives no constant but can still *be* named like one.

    Raises:
        ValueError: a derived constant is not a legal AUTOSAR ``Identifier``.
        ReservedNameError: a derived constant collides with a declared interface
            name, two pairs derive one constant, or an ``init`` is unwritable.
    """
    data_elements = list(elements)
    element_names = [element.name for element in data_elements]
    for element_name in element_names:
        _check_generated_pair_identifier(
            GeneratedForm((name, element_name), init_constant_name(name, element_name), INIT_CONSTANT_ADDED_LENGTH),
            f"Interface '{name}' data element '{element_name}' generated CONSTANT-SPECIFICATION name",
        )

    others = [existing for existing in as_view(model_root).interfaces if existing.name != name]
    # A stub holds no SHORT-NAME, so no derived constant collides with it, and its
    # listed data elements are names with no `init`, so they derive none.
    declared = {existing.name for existing in others if not isinstance(existing, ExternalInterface)}
    existing_constants: dict[str, tuple[str, str]] = {}
    for existing in others:
        if isinstance(existing, ExternalInterface):
            continue
        for member in getattr(existing, "data_elements", ()):
            existing_constants.setdefault(init_constant_name(existing.name, member.name), (existing.name, member.name))

    for element_name in element_names:
        emitted = init_constant_name(name, element_name)
        if emitted in declared:
            raise ReservedNameError(
                "interfaces",
                name,
                f"Interface '{name}' data element '{element_name}' generates the "
                f"CONSTANT-SPECIFICATION SHORT-NAME '{emitted}', which collides with the existing "
                f"interface '{emitted}'. Choose another name.",
            )
        owner = existing_constants.get(emitted)
        if owner is not None:
            raise ReservedNameError(
                "interfaces",
                name,
                f"Interface '{name}' data element '{element_name}' generates the "
                f"CONSTANT-SPECIFICATION SHORT-NAME '{emitted}', which interface '{owner[0]}' data "
                f"element '{owner[1]}' already generates. An interface name and a data element name "
                "may both contain '_', so the derivation is not injective; choose another name.",
            )

    if name in existing_constants:
        owner = existing_constants[name]
        raise ReservedNameError(
            "interfaces",
            name,
            f"Interface name '{name}' collides with the CONSTANT-SPECIFICATION SHORT-NAME "
            f"auto-generated for interface '{owner[0]}' data element '{owner[1]}'. Choose another name.",
        )

    for element in data_elements:
        _check_init_value_writable(name, element.name, element.init)


def check_runnable_access_names(swc_name: str, runnable: Runnable) -> None:
    """Run every guard one runnable's access lists and result points owe their names.

    Two refusals, among ``RUNNABLE-ENTITY`` siblings:

    * the identifier rule: a stated name as a declared name; an unstated one
      charged as ``R_``/``W_`` (joint 125), ``Call_`` (122) or ``Result_`` (120)
      for its pair, or ``RV_``/``WV_`` (125) for a variable. A plain
      ``ValueError``, answered as ``invalid-identifier``;
    * two entries of one runnable written with one name, e.g. port ``a_b``
      reading ``c`` and port ``a`` reading ``b_c`` (``R_a_b_c``), compared as
      written. The scope is the runnable.

    No other file is read.

    Raises:
        ValueError: a stated or derived access point or result point is not a legal AUTOSAR ``Identifier``.
        ReservedNameError: two entries of *runnable* are written with one access point name (``layer="swc"``).
    """
    for (list_name, port_name, _member_field, member), emitted, stated in zip(
        runnable_access_entries(runnable),
        emitted_access_point_names(runnable),
        stated_access_point_names(runnable),
        strict=True,
    ):
        prefix = ACCESS_LIST_PREFIXES[list_name]
        if stated is not None:
            require_identifier(
                stated,
                f"SWC '{swc_name}' runnable '{runnable.name}' {list_name} entry '{port_name}'.'{member}' stated name",
            )
            continue
        if check_identifier(port_name) is not None or check_identifier(member) is not None:
            continue  # one root cause, one offender: the declared name is the one to fix
        element = "SYNCHRONOUS-SERVER-CALL-POINT" if list_name == "calls" else "VARIABLE-ACCESS"
        _check_generated_pair_identifier(
            GeneratedForm(
                (port_name, member), emitted, access_point_added_length(prefix), stated_field="the entry's name"
            ),
            f"SWC '{swc_name}' runnable '{runnable.name}' {list_name} entry generated {element} name",
        )

    # A variable access is charged only when the variable name conforms: an
    # illegal declared variable is `_check_swc_names`' offender, and an
    # undeclared one pass D's.
    for list_name, variable, stated in variable_access_entries(runnable):
        subject = f"SWC '{swc_name}' runnable '{runnable.name}' {list_name} entry '{variable}'"
        if stated is not None:
            require_identifier(stated, f"{subject} stated name")
            continue
        if check_identifier(variable) is not None:
            continue  # one root cause, one offender
        prefix = VARIABLE_ACCESS_LIST_PREFIXES[list_name]
        check_generated_identifier(
            variable, f"{prefix}{variable}", len(prefix), f"{subject} generated VARIABLE-ACCESS name"
        )

    # The result points, charged only when both declared names conform, as
    # `check_identifier_conformance` reads them.
    for subject, port_name, operation, stated, _steps, stated_field in result_point_sites(swc_name, runnable):
        if stated is not None:
            require_identifier(stated, f"{subject} name")
            continue
        if check_identifier(port_name) is not None or check_identifier(operation) is not None:
            continue  # one root cause, one offender
        _check_generated_pair_identifier(
            GeneratedForm(
                (port_name, operation),
                f"{RESULT_POINT_PREFIX}{port_name}_{operation}",
                access_point_added_length(RESULT_POINT_PREFIX),
                stated_field=stated_field,
            ),
            f"{subject} generated ASYNCHRONOUS-SERVER-CALL-RESULT-POINT name",
        )

    collisions = shared_access_point_names(runnable)
    if collisions:
        shared = [
            f"'{emitted}' is {'written for' if stated else 'derived from'} {claimants}"
            for emitted, claimants, stated in collisions
        ]
        raise ReservedNameError(
            "swc",
            swc_name,
            f"SWC '{swc_name}' runnable '{runnable.name}' declares access entries that are written with one "
            f"access point SHORT-NAME: {'; '.join(shared)}. "
            + access_point_collision_repair(any(stated for *_shared, stated in collisions)),
        )


# ---------------------------------------------------------------------------
# The data-received event's pair guard.
# ---------------------------------------------------------------------------


def check_data_event_identifier(swc_name: str, runnable_name: str, port: str, element: str, emitted: str) -> None:
    """Check ``DRT_{port}_{element}``, the data-received event's pair-named form.

    As :func:`check_operation_event_identifier`: *emitted* is the **final** name, and an illegal port or element name
    is not charged here.

    Raises:
        ValueError: naming the component, the runnable, the pair, the emitted form and the joint budget, if the
            emitted form is not a legal ``Identifier``.
    """
    _check_pair_event_identifier(
        swc_name, runnable_name, port, element, emitted, "data-received event", "DATA-RECEIVED-EVENT"
    )


# ---------------------------------------------------------------------------
# The call-returned event's pair guard.
# ---------------------------------------------------------------------------


def check_call_returned_event_identifier(
    swc_name: str, runnable_name: str, port: str, operation: str, emitted: str
) -> None:
    """Check ``ASRT_{port}_{operation}``, the call-returned event's pair-named form.

    As :func:`check_operation_event_identifier`: *emitted* is the **final** name, and an illegal port or operation
    name is not charged here.

    Raises:
        ValueError: naming the component, the runnable, the pair, the emitted form and the joint budget, if the
            emitted form is not a legal ``Identifier``.
    """
    _check_pair_event_identifier(
        swc_name,
        runnable_name,
        port,
        operation,
        emitted,
        "call-returned event",
        "ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT",
    )


def _check_pair_event_identifier(
    swc_name: str, runnable_name: str, port: str, member: str, emitted: str, words: str, element: str
) -> None:
    """Check *emitted* against *port* and *member* jointly: the one body of the three pair-named event guards.

    The overhead is read off the **final** name, so a collision suffix is charged
    to the pair; a port or member name that is itself illegal is not charged here
    -- one root cause, one offender. *words* names the event kind in the message,
    *element* the ARXML element it is the ``SHORT-NAME`` of.
    """
    if check_identifier(port) is not None or check_identifier(member) is not None:
        return
    _check_generated_pair_identifier(
        GeneratedForm((port, member), emitted, len(emitted) - len(port) - len(member)),
        f"SWC '{swc_name}' runnable '{runnable_name}' {words} '{port}'.'{member}' generated {element} name",
    )
