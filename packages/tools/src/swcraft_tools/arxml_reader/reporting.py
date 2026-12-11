"""What the reader reports instead of reading: descriptions, long names and the closed child tables.

Every ``report_*`` helper records a :class:`~swcraft_tools.arxml_reader.model.SkipLog` entry for a child
the reader does not carry, with the tags it names.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass

from swcraft_tools.arxml_reader.model import (
    ABORT,
    AR_NS,
    REPORT,
    SHORT_NAME,
    SkipCategory,
    SkipLog,
    StandardRule,
    ar_tag,
    local_tag,
)
from swcraft_tools.arxml_reader.number_grammar import NUMBER_PADDING, declared_text

DESC = ar_tag("DESC")
L2 = ar_tag("L-2")


@dataclass(frozen=True)
class TextForm:
    """A text's wrapper and paragraph tags: ``DESC`` and ``L-2``, or ``LONG-NAME`` and ``L-4``.

    Attributes:
        wrapper: the wrapper's qualified tag.
        paragraph: the qualified tag of the paragraph whose first text is read.
    """

    wrapper: str
    paragraph: str


#: A description's form, built once: the reader's hottest text read.
DESC_FORM = TextForm(DESC, L2)


def _first_paragraph_text(el: ET.Element, form: TextForm) -> str:
    """The text of the form's *wrapper*'s first *paragraph* child on `el`, exactly as the file holds it.

    ``""`` when `el` has no *wrapper*, the wrapper no *paragraph*, or the paragraph no text node. The text is
    **never stripped**: the writer writes a description as held, whitespace included. What the paragraph holds
    besides its first text node (an inline child, a second language) is not read here.
    """
    wrapper_el = el.find(form.wrapper)
    if wrapper_el is None:
        return ""
    paragraph_el = wrapper_el.find(form.paragraph)
    if paragraph_el is None or paragraph_el.text is None:
        return ""
    return paragraph_el.text


def extract_description(el: ET.Element, path: str | None = None, skip_log: SkipLog | None = None) -> str:
    """First DESC/L-2 text on `el`, exactly as held, or "" if it has no DESC.

    The first language variant wins. An empty ``<L-2 L="FOR-ALL"/>`` is ``""``, no description; a text is read
    unstripped (:func:`_first_paragraph_text`).

    Given *path* -- the key the entry is recorded at: the element's own path, or
    ``{compu method}/COMPU-INTERNAL-TO-PHYS`` for an enumeration literal's ``COMPU-SCALE`` -- and *skip_log*, what
    the first ``L-2``'s text does not carry is one line (:func:`report_text_form`). A caller without a log is an
    indexed element's second read, which :func:`_index_named_element` has already judged.
    """
    if path is not None and skip_log is not None:
        report_text_form(el, DESC_FORM, path, skip_log)
    return _first_paragraph_text(el, DESC_FORM)


def extract_long_name(el: ET.Element, path: str | None = None, skip_log: SkipLog | None = None) -> str | None:
    """First LONG-NAME/L-4 text on `el`, exactly as held; ``None`` when `el` has no LONG-NAME.

    Read for a composition only, whose ``title`` it becomes whenever the composition **has** a ``LONG-NAME`` -- a
    blank text included, because the writer writes a title that differs from the name exactly, blank or not. A
    ``LONG-NAME`` whose first ``L-4`` holds no text is ``""``. ``None`` is the one case the title falls back on
    the ``SHORT-NAME``. Read and judged the way a ``DESC`` is when *path* and *skip_log* are given.
    """
    if el.find(_LONG_NAME) is None:
        return None
    if path is not None and skip_log is not None:
        report_text_form(el, _LONG_NAME_FORM, path, skip_log)
    return _first_paragraph_text(el, _LONG_NAME_FORM)


#: The one ``L`` the writer states (``arxml_xml.set_description``): the schema's
#: language-neutral value, spelled as its enumeration spells it.
_FOR_ALL = "FOR-ALL"


def _text_form_loss(wrappers: list[ET.Element], paragraph: str) -> str | None:
    """What a ``DESC`` / ``LONG-NAME`` holds beyond its first paragraph's plain text, or ``None``.

    The reader carries only the text node of the first ``L-2`` (``L-4``). Everything else the schema admits is
    named here, in a closed order, one phrase per shape: a second wrapper, an attribute on it (``S``, ``T``), a
    child other than the paragraph, a second paragraph, an element inside a paragraph (``BR``, ``FT``, ``TT``,
    ``XREF``, ``TRACE-REF``, ``E``, ``SUB``, ``SUP``, ``IE``, ``XREF-TARGET``), an attribute on a paragraph other
    than ``L``, and -- last -- an ``L`` other than ``FOR-ALL``.

    The writer states ``FOR-ALL``, so a paragraph given in one language would come back as applicable to all of
    them. That is a line whenever the paragraph is written back: a ``DESC``'s with text (an empty one is no
    ``DESC`` at all), and a ``LONG-NAME``'s always, because a composition's blank title is written too.
    """
    wrapper = wrappers[0]
    children = [child for child in list(wrapper) if isinstance(child.tag, str)]
    paragraphs = [child for child in children if child.tag == paragraph]
    if len(wrappers) > 1:
        return f"a second {local_tag(wrapper.tag)}"
    if wrapper.attrib:
        return f"an attribute on {local_tag(wrapper.tag)}"
    if len(paragraphs) != len(children):
        return f"a child other than {local_tag(paragraph)}"
    if len(paragraphs) > 1:
        return f"a second {local_tag(paragraph)}"
    for item in paragraphs:
        if len(item):
            return f"inline markup inside {local_tag(paragraph)}"
        if set(item.attrib) - {"L"}:
            return f"an attribute other than L on {local_tag(paragraph)}"
    for item in paragraphs:
        if item.get("L", _FOR_ALL) != _FOR_ALL and (item.text or paragraph == _L4):
            return f"a language other than {_FOR_ALL} on {local_tag(paragraph)}"
    return None


def report_text_form(
    el: ET.Element, form: TextForm, path: str, skip_log: SkipLog, *, uncarried: str | None = None
) -> None:
    """One family F14 line when *el*'s ``DESC`` / ``LONG-NAME`` (*form*) is not carried exactly.

    Descriptive: printed by ``import component``, never an abort. Recorded at most once per ``(path, tag, reason)``
    (:attr:`SkipLog.text_forms_reported`), because an indexed element's text is read twice.

    *uncarried* is the reason for a text the reader reads nowhere at all -- a ``LINEAR`` compu scale's, which no
    model field holds -- recorded whenever the first paragraph has text, in place of the form's reason.
    """
    wrappers = el.findall(form.wrapper)
    if not wrappers:
        return
    loss = _text_form_loss(wrappers, form.paragraph)
    tag = local_tag(form.wrapper)
    if uncarried is not None and _first_paragraph_text(el, form):
        reason = uncarried
    elif loss is not None:
        reason = (
            f"{tag} not carried exactly: it holds {loss} -- SWCraft carries the first "
            f"{local_tag(form.paragraph)}'s text alone"
        )
    else:
        return
    key = (path, tag, reason)
    if key in skip_log.text_forms_reported:
        return
    skip_log.text_forms_reported.add(key)
    skip_log.record(path, tag, reason, category=SkipCategory.NOT_SUPPORTED, effect=REPORT)


#: The reasons of the ``DESC``s the reader reads and the model has no field for. Each is recorded only when
#: :func:`extract_description` is not ``""``: an empty ``DESC`` loses nothing.
EVENT_DESC_REASON = "DESC not carried: the event's name is derived and the model holds no text for it"
ACCESS_POINT_DESC_REASON = "DESC not carried: the access point's name is derived and the model holds no text for it"
ARRAY_ELEMENT_DESC_REASON = "DESC not carried: the array's element is not a model element"


def report_uncarried_description(description: str, path: str, reason: str, skip_log: SkipLog) -> None:
    """One ``NOT_SUPPORTED`` entry, tagged ``DESC``, when *description* (an :func:`extract_description`) is not empty.

    The one record site for a ``DESC`` the reader reads and no model field holds: an event's, an access point's, an
    application array's ``ELEMENT``'s and an implementation array's element's. The entry is at the owning
    element's own path and aborts ``import component``.
    """
    if description:
        skip_log.record(path=path, tag="DESC", reason=reason, category=SkipCategory.NOT_SUPPORTED, effect="abort")


# ---------------------------------------------------------------------------
# The reader's report families and the closed child tables
# ---------------------------------------------------------------------------
#
# Every value the importer does not carry is one entry of one family -- unless it equals what SWCraft's output
# states for the element, in which case it is carried by equivalence and gets no line. An entry's key is one
# ``(path, tag)`` pair: at a referrable, its own path and the child's (or attribute's) tag; for content nested in
# non-referrable structure, the nearest referrable's path, ``/`` and the first child tag under it --
# ``{type}/SW-DATA-DEF-PROPS``, ``{compu method}/COMPU-INTERNAL-TO-PHYS``, ``{constraint}/DATA-CONSTR-RULES``,
# ``{event}/DISABLED-MODE-IREFS``. Each family is one record site, and each states its effect: ``ABORT`` for a
# behavioural value (it changes what an RTE or an integrator does, so ``import component`` refuses it) and
# ``REPORT`` for a descriptive one (printed and imported past).

#: Every ``Identifiable``'s documentation group, as the closed tables classify it: the name and the ``DESC`` are
#: read (a ``DESC`` not carried exactly is F14), ``ADMIN-DATA`` is the index's (:func:`_index_named_element`),
#: and the rest is family F13. The ``UUID`` attribute is read where the owner's tag is one of
#: :data:`UUID_CARRYING_TAGS` and F13 elsewhere, an empty one F13 everywhere. ``S`` and ``T`` (``AR-OBJECT``'s
#: checksum and timestamp) are read by no one.
_IDENTIFIABLE_TABLE: dict[str, str] = {
    "SHORT-NAME": "read",
    "SHORT-NAME-FRAGMENTS": "F13",
    "LONG-NAME": "F13",
    "DESC": "read|F14",
    "INTRODUCTION": "F13",
    "ANNOTATIONS": "F13",
    "ADMIN-DATA": "index",
    "VARIATION-POINT": "unread",
    "@UUID": "read|F13",
    "@S": "unread",
    "@T": "unread",
}

#: The closed child tables: for each covered owner, every child element and attribute (``@``) the 4.2.2 and 4.3.0
#: schemas admit (``xsd_child_sets.json``, held by ``test_closed_child_tables.py``), and what the reader does with
#: it. ``read`` -- read into a record; ``equivalent`` -- carried by equivalence (the value is what the writer writes
#: back); ``index`` -- reported by :func:`_index_named_element`; ``F1``..``F22`` -- reported under that family;
#: ``unread`` -- reported by :func:`report_closed_table` through :func:`report_unread_child` (one entry per item)
#: and :func:`_report_unread_attribute`. ``a|b`` is one or the other by the value or the owner's context, which the
#: reading site decides. A tag or attribute the table does not name is ``unread`` too.
#:
#: What the tables do not reach: an owner not listed. Its unread children stay what the other closed tables (a
#: behaviour's, a runnable's) and the index report.
CLOSED_CHILD_TABLES: dict[str, dict[str, str]] = {
    "AR-PACKAGE": {
        "SHORT-NAME": "read",
        "ELEMENTS": "read",
        "AR-PACKAGES": "read",
        **{
            tag: "F15"
            for tag in (
                "SHORT-NAME-FRAGMENTS",
                "LONG-NAME",
                "DESC",
                "CATEGORY",
                "ADMIN-DATA",
                "INTRODUCTION",
                "ANNOTATIONS",
                "VARIATION-POINT",
                "REFERENCE-BASES",
                "BLUEPRINT-POLICYS",
                "SHORT-NAME-PATTERN",
                "@UUID",
                "@S",
                "@T",
            )
        },
    },
    "VARIABLE-DATA-PROTOTYPE": {
        **_IDENTIFIABLE_TABLE,
        "CATEGORY": "unread",
        "SW-DATA-DEF-PROPS": "read",
        "TYPE-TREF": "read",
        "INIT-VALUE": "read",
    },
    "ARGUMENT-DATA-PROTOTYPE": {
        **_IDENTIFIABLE_TABLE,
        "CATEGORY": "unread",
        "SW-DATA-DEF-PROPS": "read",
        "TYPE-TREF": "read",
        "TYPE-BLUEPRINTS": "unread",
        "DIRECTION": "read",
        "SERVER-ARGUMENT-IMPL-POLICY": "equivalent|F6",
    },
    "IMPLEMENTATION-DATA-TYPE": {
        **_IDENTIFIABLE_TABLE,
        "CATEGORY": "read",
        "BLUEPRINT-POLICYS": "unread",
        "SHORT-NAME-PATTERN": "unread",
        "DYNAMIC-ARRAY-SIZE-PROFILE": "unread",
        "SUB-ELEMENTS": "read",
        "SW-DATA-DEF-PROPS": "read",
        "SYMBOL-PROPS": "unread",
        "TYPE-EMITTER": "unread",
    },
    "IMPLEMENTATION-DATA-TYPE-ELEMENT": {
        **_IDENTIFIABLE_TABLE,
        "CATEGORY": "read",
        "ARRAY-SIZE": "read",
        "ARRAY-SIZE-HANDLING": "read",
        "ARRAY-SIZE-SEMANTICS": "read",
        "SUB-ELEMENTS": "read",
        "SW-DATA-DEF-PROPS": "read",
    },
    "SENDER-RECEIVER-INTERFACE": {
        **_IDENTIFIABLE_TABLE,
        "CATEGORY": "unread",
        "BLUEPRINT-POLICYS": "unread",
        "SHORT-NAME-PATTERN": "unread",
        "IS-SERVICE": "read",
        "SERVICE-KIND": "unread",
        "DATA-ELEMENTS": "read",
        "INVALIDATION-POLICYS": "unread",
    },
    "CLIENT-SERVER-INTERFACE": {
        **_IDENTIFIABLE_TABLE,
        "CATEGORY": "unread",
        "BLUEPRINT-POLICYS": "unread",
        "SHORT-NAME-PATTERN": "unread",
        "IS-SERVICE": "read",
        "SERVICE-KIND": "unread",
        "OPERATIONS": "read",
        "POSSIBLE-ERRORS": "F7",
    },
    "TIMING-EVENT": {
        **_IDENTIFIABLE_TABLE,
        # An event's own DESC is read and reported whole: the model holds no text for a derived name.
        "CATEGORY": "unread",
        "ACTIVATION-REASON-REPRESENTATION-REF": "unread",
        "DISABLED-MODE-IREFS": "read|F16",
        "START-ON-EVENT-REF": "read",
        "PERIOD": "read",
    },
    "R-MODE-IN-ATOMIC-SWC-INSTANCE-REF": {
        "CONTEXT-PORT-REF": "read",
        "CONTEXT-MODE-DECLARATION-GROUP-PROTOTYPE-REF": "read",
        "TARGET-MODE-DECLARATION-REF": "read",
        "@S": "unread",
        "@T": "unread",
    },
    # The timing event's shape. The event's own VARIATION-POINT is read -- one loss line at the event
    # (`report_access_variation_point`), never one per item.
    "DATA-RECEIVED-EVENT": {
        **_IDENTIFIABLE_TABLE,
        "VARIATION-POINT": "read",
        "CATEGORY": "unread",
        "ACTIVATION-REASON-REPRESENTATION-REF": "unread",
        "DISABLED-MODE-IREFS": "read|F16",
        "START-ON-EVENT-REF": "read",
        "DATA-IREF": "read",
    },
    # The event's DATA-IREF, the disabled-mode IREF's shape.
    "R-VARIABLE-IN-ATOMIC-SWC-INSTANCE-REF": {
        "CONTEXT-R-PORT-REF": "read",
        "TARGET-DATA-ELEMENT-REF": "read",
        "@S": "unread",
        "@T": "unread",
    },
    "DATA-CONSTR-RULE": {
        "CONSTR-LEVEL": "F9",
        "PHYS-CONSTRS": "read",
        # An application type's range is its PHYS-CONSTRS and a value type's its INTERNAL-CONSTRS
        # ([TPS_SWCT_01288]). What no VALUE implementation type reads is reported by `_carry_value_type_ranges`.
        "INTERNAL-CONSTRS": "read",
        "@S": "unread",
        "@T": "unread",
    },
    "COMPU-SCALE": {
        # TEXTTABLE: the literal is VT and LOWER-LIMIT; the writer writes the SHORT-LABEL as the literal and
        # UPPER-LIMIT equal to LOWER-LIMIT, so a label or an upper limit that says the same is carried, and one that
        # does not is F10 / F11. LINEAR: the writer writes the coefficients and the limits the method carries, so a
        # limit is read or F23, and a label is F10's line in section 1 -- `[constr_1375]` admits none there.
        "SHORT-LABEL": "equivalent|F10",
        "SYMBOL": "unread",
        "DESC": "read|F14",
        "MASK": "unread",
        "LOWER-LIMIT": "read|F11|F23",
        "UPPER-LIMIT": "equivalent|read|F11|F23",
        "COMPU-INVERSE-VALUE": "unread",
        "COMPU-CONST": "read|unread",
        "COMPU-RATIONAL-COEFFS": "read|unread",
        "VARIATION-POINT": "unread",
        "@S": "unread",
        "@T": "unread",
    },
    "DESC": {"L-2": "read|F14", "@S": "F14", "@T": "F14"},
    "L-2": {
        **{
            tag: "F14"
            for tag in ("BR", "E", "FT", "IE", "SUB", "SUP", "TRACE-REF", "TT", "XREF", "XREF-TARGET", "@S", "@T")
        },
        "@L": "read",
    },
    "LONG-NAME": {"L-4": "read|F14", "@S": "F14", "@T": "F14"},
    "L-4": {**{tag: "F14" for tag in ("E", "IE", "SUB", "SUP", "TT", "@S", "@T")}, "@L": "read"},
    # Every com-spec child is read, carried by equivalence (the writer's silent value), or family F4, decided by
    # the mapper; every com-spec of a port on an external interface stub is F5.
    **{
        tag: {
            **{child: "F4" for child in children},
            **dict.fromkeys(read, "read|F4"),
            "@S": "F4",
            "@T": "F4",
        }
        for tag, children, read in (
            (
                "NONQUEUED-RECEIVER-COM-SPEC",
                (
                    "COMPOSITE-NETWORK-REPRESENTATIONS",
                    "EXTERNAL-REPLACEMENT-REF",
                    "HANDLE-DATA-STATUS",
                    "HANDLE-OUT-OF-RANGE-STATUS",
                    "MAX-DELTA-COUNTER-INIT",
                    "MAX-NO-NEW-OR-REPEATED-DATA",
                    "NETWORK-REPRESENTATION",
                    "REPLACE-WITH",
                    "SYNC-COUNTER-INIT",
                    "TIMEOUT-SUBSTITUTION-VALUE",
                    "TRANSFORMATION-COM-SPEC-PROPSS",
                ),
                (
                    "DATA-ELEMENT-REF",
                    "INIT-VALUE",
                    "ALIVE-TIMEOUT",
                    "ENABLE-UPDATE",
                    "FILTER",
                    "HANDLE-NEVER-RECEIVED",
                    "HANDLE-OUT-OF-RANGE",
                    "HANDLE-TIMEOUT-TYPE",
                    "USES-END-TO-END-PROTECTION",
                ),
            ),
            (
                "NONQUEUED-SENDER-COM-SPEC",
                ("COMPOSITE-NETWORK-REPRESENTATIONS", "NETWORK-REPRESENTATION", "TRANSMISSION-ACKNOWLEDGE"),
                ("DATA-ELEMENT-REF", "INIT-VALUE", "HANDLE-OUT-OF-RANGE", "USES-END-TO-END-PROTECTION"),
            ),
            (
                "QUEUED-RECEIVER-COM-SPEC",
                (
                    "COMPOSITE-NETWORK-REPRESENTATIONS",
                    "EXTERNAL-REPLACEMENT-REF",
                    "HANDLE-OUT-OF-RANGE-STATUS",
                    "MAX-DELTA-COUNTER-INIT",
                    "MAX-NO-NEW-OR-REPEATED-DATA",
                    "NETWORK-REPRESENTATION",
                    "REPLACE-WITH",
                    "SYNC-COUNTER-INIT",
                    "TRANSFORMATION-COM-SPEC-PROPSS",
                ),
                ("DATA-ELEMENT-REF", "HANDLE-OUT-OF-RANGE", "QUEUE-LENGTH", "USES-END-TO-END-PROTECTION"),
            ),
            (
                "QUEUED-SENDER-COM-SPEC",
                ("COMPOSITE-NETWORK-REPRESENTATIONS", "NETWORK-REPRESENTATION", "TRANSMISSION-ACKNOWLEDGE"),
                ("DATA-ELEMENT-REF", "HANDLE-OUT-OF-RANGE", "USES-END-TO-END-PROTECTION"),
            ),
            ("SERVER-COM-SPEC", ("TRANSFORMATION-COM-SPEC-PROPSS",), ("OPERATION-REF", "QUEUE-LENGTH")),
            ("CLIENT-COM-SPEC", ("TRANSFORMATION-COM-SPEC-PROPSS",), ("OPERATION-REF",)),
        )
    },
    # A FILTER is carried by equivalence exactly when it holds DATA-FILTER-TYPE ALWAYS and nothing else on a
    # NONQUEUED-RECEIVER-COM-SPEC, the one kind with a place for it; every other filter is one F4 line.
    "DATA-FILTER": {
        "DATA-FILTER-TYPE": "equivalent|F4",
        **{tag: "F4" for tag in ("MASK", "MAX", "MIN", "OFFSET", "PERIOD", "X", "@S", "@T")},
    },
    # Every child of an SWC-TIMING is read: its references, constraint containers and own VARIATION-POINT for the
    # mapper, its descriptions, conditions, resource, DESC and CATEGORY for the reader's own descriptive lines.
    # The documentation group is the index's.
    "SWC-TIMING": {
        **_IDENTIFIABLE_TABLE,
        "VARIATION-POINT": "read",
        "CATEGORY": "read",
        "TIMING-CONDITIONS": "read",
        "TIMING-DESCRIPTIONS": "read",
        "TIMING-GUARANTEES": "read",
        "TIMING-REQUIREMENTS": "read",
        "TIMING-RESOURCE": "read",
        "BEHAVIOR-REF": "read",
        "COMPONENT-REF": "read",
    },
    # Every member the mapper decides on and the traceable children it reports for a carried constraint.
    "EXECUTION-TIME-CONSTRAINT": {
        **_IDENTIFIABLE_TABLE,
        "VARIATION-POINT": "read",
        "CATEGORY": "read",
        "TRACE-REFS": "read",
        "TIMING-CONDITION-REF": "read",
        "COMPONENT-IREF": "read",
        "EXECUTABLE-REF": "read",
        "EXECUTION-TIME-TYPE": "read",
        "MAXIMUM": "read",
        "MINIMUM": "read",
    },
}

#: The owners whose own ``VARIATION-POINT`` is read rather than ``unread``: an ``SWC-TIMING``'s and an
#: execution-time constraint's, each a skip with its own reason in the mapper, and a ``DATA-RECEIVED-EVENT``'s, one
#: loss line at the event (:func:`report_access_variation_point`).
VARIATION_POINT_READ_OWNERS = frozenset({"SWC-TIMING", "EXECUTION-TIME-CONSTRAINT", "DATA-RECEIVED-EVENT"})

#: The owners whose ``ADMIN-DATA`` the index reports as descriptive: a budget carries no administrative data, and
#: losing it changes no budget.
DESCRIPTIVE_ADMIN_DATA_OWNERS = frozenset({"SWC-TIMING", "EXECUTION-TIME-CONSTRAINT"})

#: The ``SW-DATA-DEF-PROPS-CONDITIONAL`` tables, one per owner it is read on. A child an owner's table does not
#: name is family F3; the application primitive's other children are reported by
#: :func:`read_app_primitive_data_type`.
CONDITIONAL_TABLES: dict[str, dict[str, str]] = {
    "VARIABLE-DATA-PROTOTYPE": {
        "SW-CALIBRATION-ACCESS": "read|F22|F3",
        "SW-IMPL-POLICY": "read|F21|F3",
    },
    "ARGUMENT-DATA-PROTOTYPE": {"SW-CALIBRATION-ACCESS": "equivalent|F1"},
    "IMPLEMENTATION-DATA-TYPE": {
        "BASE-TYPE-REF": "read",
        "IMPLEMENTATION-DATA-TYPE-REF": "read",
        "SW-POINTER-TARGET-PROPS": "read",
        "COMPU-METHOD-REF": "F2",
        # Read on a VALUE type, whose range it is; F17 on any other category, which has no place for one.
        "DATA-CONSTR-REF": "read|F17",
        "SW-CALIBRATION-ACCESS": "equivalent|F1",
    },
    "IMPLEMENTATION-DATA-TYPE-ELEMENT": {
        "BASE-TYPE-REF": "read",
        "IMPLEMENTATION-DATA-TYPE-REF": "read",
        "SW-CALIBRATION-ACCESS": "equivalent|F1",
    },
    "APPLICATION-PRIMITIVE-DATA-TYPE": {
        "COMPU-METHOD-REF": "read",
        "UNIT-REF": "read",
        "DATA-CONSTR-REF": "read",
    },
}

#: The literals a data element's ``SW-IMPL-POLICY`` and ``SW-CALIBRATION-ACCESS`` are carried as, restated from
#: ``arxml_import.type_mapping``'s tables because the reader must not import the mapper;
#: ``packages/tools/tests/test_uncarried_losses.py`` pins the two equal.
CARRIED_SW_IMPL_POLICIES = frozenset({"STANDARD", "QUEUED"})
CARRIED_SW_CALIBRATION_ACCESSES = frozenset({"NOT-ACCESSIBLE", "READ-ONLY", "READ-WRITE"})
#: ``[constr_1017]`` over the two policies the model carries: ``QUEUED`` supports ``NOT-ACCESSIBLE`` alone
#: (Table 5.49 at R4.2.2, 5.50 at R4.3.0).
_QUEUED_SUPPORTED_ACCESS = "NOT-ACCESSIBLE"
#: The standard's default of ``swCalibrationAccess`` (``[TPS_SWCT_01559]``), which the writer states on an
#: argument and an implementation type: equal to it is carried by equivalence.
_DEFAULT_CALIBRATION_ACCESS = "NOT-ACCESSIBLE"


def _holds_text(el: ET.Element) -> bool:
    """Whether *el* holds text: a multi-language paragraph's text node, or any other non-blank character data.

    A paragraph (``L-1`` .. ``L-10``) is read **exactly** (:func:`_first_paragraph_text`), so its text node is a
    value whatever it holds, white space alone included. Everywhere else in *el* white space is the file's layout.
    """
    for node in el.iter():
        if local_tag(node.tag) in _PARAGRAPH_TAGS and node.text:
            return True
    return bool("".join(el.itertext()).strip())


def _carries_nothing(el: ET.Element) -> bool:
    """Whether *el* holds no text and no element but empty multi-language paragraphs.

    An ``<L-2 L="FOR-ALL"/>`` or an empty container holds nothing to lose, so a family reporting documentation
    records nothing for it. A paragraph of white space is text (:func:`_holds_text`).
    """
    if _holds_text(el):
        return False
    for node in el.iter():
        if node is el:
            if set(node.attrib):
                return False
            continue
        if local_tag(node.tag) not in _PARAGRAPH_TAGS or set(node.attrib) - {"L"}:
            return False
    return True


_PARAGRAPH_TAGS = frozenset({"L-1", "L-2", "L-3", "L-4", "L-5", "L-6", "L-7", "L-8", "L-9", "L-10"})


def _report_unread_attribute(path: str, attribute: str, owner_tag: str, skip_log: SkipLog) -> None:
    """One entry for an attribute a closed table names ``unread``: ``S``, ``T`` or a later one.

    Keyed as the attribute's element, with the attribute's name as the tag. Behavioural, as every unread child of
    a closed table is: the reader cannot tell what it means.
    """
    skip_log.record(
        path,
        attribute,
        f"attribute {attribute} of a {owner_tag} is not read by SWCraft -- not imported or preserved",
        category=SkipCategory.NOT_SUPPORTED,
        effect=ABORT,
    )


def report_closed_table(el: ET.Element, path: str, owner_tag: str, skip_log: SkipLog) -> None:
    """Report every child and attribute of *el* its closed table names ``unread``.

    *path* is the key the entries are recorded at: the owner's own path when it is referrable, else the nearest
    referrable's path and the first child tag under it. The children the table sends to a family or the index are
    that site's; this reports the rest through :func:`report_unread_child` (one entry per item of a container,
    none for an empty child). A tag the table does not name is ``unread`` too.
    """
    table = CLOSED_CHILD_TABLES[owner_tag]
    kept = first_claimants(el)
    for child in list(el):
        if not in_autosar_namespace(child):
            continue
        if table.get(local_tag(child.tag), "unread") == "unread":
            report_unread_child(child, path, owner_tag, kept, skip_log)
    for attribute in el.attrib:
        name = local_tag(attribute)
        if table.get(f"@{name}", "unread") == "unread":
            _report_unread_attribute(path, name, owner_tag, skip_log)


def _report_uncarried_calibration_access(path: str, owner_tag: str, literal: str, skip_log: SkipLog) -> None:
    """Family F1: ``SW-CALIBRATION-ACCESS`` other than ``NOT-ACCESSIBLE`` where the model holds none.

    On an argument, an implementation type or an implementation element the writer states ``NOT-ACCESSIBLE``
    (``[TPS_SWCT_01559]``'s default), so that value is carried by equivalence; any other is a
    measurement-and-calibration visibility the model does not carry. Descriptive (``[TPS_SWCT_01274]``).
    """
    skip_log.record(
        f"{path}/SW-DATA-DEF-PROPS",
        "SW-CALIBRATION-ACCESS",
        f"SW-CALIBRATION-ACCESS {literal} on a {owner_tag} not carried: SWCraft writes NOT-ACCESSIBLE there",
        category=SkipCategory.NOT_SUPPORTED,
        effect=REPORT,
    )


def _report_implementation_compu_method(path: str, skip_log: SkipLog) -> None:
    """Family F2: an implementation type's own ``COMPU-METHOD-REF``. Behavioural.

    Recorded for every such reference; the importers carry the reference to a ``texttable`` element and leave this
    line out of their reports, so the sentence is what a reader-level consumer of the skip log sees.
    """
    skip_log.record(
        f"{path}/SW-DATA-DEF-PROPS",
        "COMPU-METHOD-REF",
        "COMPU-METHOD-REF of an IMPLEMENTATION-DATA-TYPE not carried: SWCraft writes a compu method on the "
        "application type only",
        category=SkipCategory.NOT_SUPPORTED,
        effect=ABORT,
    )


def _report_unread_property(path: str, tag: str, reason: str, skip_log: SkipLog) -> None:
    """Family F3: a ``SW-DATA-DEF-PROPS`` child, attribute or further conditional the closed table does not read.

    Behavioural: a property of the data definition (an address method, a
    record layout, an invalid value, ...) the model has no field for.
    """
    skip_log.record(f"{path}/SW-DATA-DEF-PROPS", tag, reason, category=SkipCategory.NOT_SUPPORTED, effect=ABORT)


def report_value_type_constraint(
    path: str, what: str, skip_log: SkipLog, *, category: SkipCategory = SkipCategory.NOT_SUPPORTED
) -> None:
    """Family F17: an implementation type's constraint the reader does not carry. Behavioural.

    SWCraft reads a ``VALUE`` implementation type's range from its constraint's first rule's ``INTERNAL-CONSTRS``,
    as closed bounds; *what* names what is not carried. A constraint the file does not declare is
    :attr:`SkipCategory.OUTSIDE_FILE`.
    """
    skip_log.record(
        f"{path}/SW-DATA-DEF-PROPS",
        "DATA-CONSTR-REF",
        f"DATA-CONSTR-REF of an IMPLEMENTATION-DATA-TYPE not carried: {what}; SWCraft reads an implementation "
        "type's range from INTERNAL-CONSTRS, as closed bounds",
        category=category,
        effect=ABORT,
    )


def _report_measurement_point(path: str, skip_log: SkipLog) -> None:
    """Family F21: ``SW-IMPL-POLICY`` ``MEASUREMENT-POINT`` on a data element. Behavioural."""
    skip_log.record(
        f"{path}/SW-DATA-DEF-PROPS",
        "SW-IMPL-POLICY",
        "SW-IMPL-POLICY MEASUREMENT-POINT on a data element not carried: SWCraft carries STANDARD and QUEUED only",
        category=SkipCategory.NOT_SUPPORTED,
        effect=ABORT,
    )


def _report_unsupported_calibration_access(path: str, literal: str, skip_log: SkipLog) -> None:
    """Family F22: a calibration access ``[constr_1017]`` does not support beside ``QUEUED``.

    Section 1: the file breaks the rule. The policy is carried and the calibration access is not, so the import
    never writes a model the schema refuses at load. Descriptive.
    """
    skip_log.record(
        f"{path}/SW-DATA-DEF-PROPS",
        "SW-CALIBRATION-ACCESS",
        f"SW-CALIBRATION-ACCESS {literal} beside SW-IMPL-POLICY QUEUED is not a supported combination -- the "
        "policy is carried and the calibration access is not",
        category=SkipCategory.EXPORT_DEFECT,
        rule=StandardRule.CALIBRATION_ACCESS_SUPPORTED,
        effect=REPORT,
    )


def report_conditional(
    node: ET.Element, path: str, owner_tag: str, skip_log: SkipLog, *, variable: bool = False
) -> None:
    """Report what *node*'s ``SW-DATA-DEF-PROPS`` holds that the model does not carry.

    The reader takes the first ``SW-DATA-DEF-PROPS-CONDITIONAL`` (:func:`find_sw_data_def_props_conditional`);
    every further one is one F3 entry. In the first, each child is judged by the owner's table in
    :data:`CONDITIONAL_TABLES`, and a child no row names is F3, an attribute too. An empty child carries nothing.
    The application primitive's other children are reported by :func:`read_app_primitive_data_type`.

    *variable*: the prototype is an inter-runnable variable, not a data element. The model holds no policy on a
    variable, so a stated ``SW-IMPL-POLICY`` is :func:`_read_swc_variables`' own line whatever its literal, and the
    data element's ``[constr_1017]`` line is never recorded, because the mapping keeps the access and drops the
    policy.
    """
    props = node.find(SW_DATA_DEF_PROPS)
    variants = props.find(SW_DATA_DEF_PROPS_VARIANTS) if props is not None else None
    conditionals = variants.findall(SW_DATA_DEF_PROPS_CONDITIONAL) if variants is not None else []
    if not conditionals:
        return
    for _further in conditionals[1:]:
        _report_unread_property(
            path,
            "SW-DATA-DEF-PROPS-CONDITIONAL",
            f"a further SW-DATA-DEF-PROPS-CONDITIONAL of a {owner_tag} is not read by SWCraft -- only the first "
            "is read; not imported or preserved",
            skip_log,
        )
    conditional = conditionals[0]
    table = CONDITIONAL_TABLES[owner_tag]
    application = owner_tag == "APPLICATION-PRIMITIVE-DATA-TYPE"
    policy = declared_text(conditional, SW_IMPL_POLICY)
    for child in list(conditional):
        if not in_autosar_namespace(child):
            continue
        tag = local_tag(child.tag)
        row = table.get(tag)
        if row is None:
            if not application and not _carries_nothing(child):
                _report_unread_property(
                    path,
                    tag,
                    f"{tag} in the SW-DATA-DEF-PROPS of a {owner_tag} is not read by SWCraft -- not imported or "
                    "preserved",
                    skip_log,
                )
            continue
        literal = (child.text or "").strip(NUMBER_PADDING)
        if row == "F2":
            _report_implementation_compu_method(path, skip_log)
        elif row == "read|F17":
            if (declared_text(node, CATEGORY) or "") != "VALUE":
                report_value_type_constraint(path, "only a VALUE type has a place for a range", skip_log)
        elif row == "equivalent|F1":
            if literal != _DEFAULT_CALIBRATION_ACCESS:
                _report_uncarried_calibration_access(path, owner_tag, literal, skip_log)
        elif row == "read|F21|F3":
            if variable:
                continue
            if literal == "MEASUREMENT-POINT":
                _report_measurement_point(path, skip_log)
            elif literal not in CARRIED_SW_IMPL_POLICIES:
                _report_unread_property(
                    path,
                    tag,
                    f"SW-IMPL-POLICY {literal} on a data element is not a policy SWCraft carries -- not imported or "
                    "preserved",
                    skip_log,
                )
        elif row == "read|F22|F3":
            if literal not in CARRIED_SW_CALIBRATION_ACCESSES:
                owner = "an inter-runnable variable" if variable else "a data element"
                _report_unread_property(
                    path,
                    tag,
                    f"SW-CALIBRATION-ACCESS {literal} on {owner} is not a value SWCraft carries -- not "
                    "imported or preserved",
                    skip_log,
                )
            elif not variable and (policy or "") == "QUEUED" and literal != _QUEUED_SUPPORTED_ACCESS:
                _report_unsupported_calibration_access(path, literal, skip_log)
    for attribute in conditional.attrib:
        name = local_tag(attribute)
        if application:
            _report_unread_attribute(f"{path}/SW-DATA-DEF-PROPS", name, owner_tag, skip_log)
        else:
            _report_unread_property(
                path,
                name,
                f"attribute {name} of a {owner_tag}'s SW-DATA-DEF-PROPS-CONDITIONAL is not read by SWCraft -- not "
                "imported or preserved",
                skip_log,
            )


def report_application_errors(interface: ET.Element, path: str, skip_log: SkipLog) -> None:
    """Family F7: every ``APPLICATION-ERROR`` of a client-server interface, one entry each. Behavioural.

    SWCraft models no application error, so the error, its code and every
    ``POSSIBLE-ERROR-REFS`` naming it (F8) are not carried.
    """
    errors = interface.find(_POSSIBLE_ERRORS)
    for error in list(errors) if errors is not None else []:
        if not in_autosar_namespace(error):
            continue
        name = error.findtext(SHORT_NAME)
        skip_log.record(
            path if not name else f"{path}/{name}",
            local_tag(error.tag),
            "APPLICATION-ERROR of a CLIENT-SERVER-INTERFACE not carried: SWCraft models no application error",
            category=SkipCategory.NOT_SUPPORTED,
            effect=ABORT,
        )


def report_possible_error_refs(path: str, skip_log: SkipLog) -> None:
    """Family F8: an operation's ``POSSIBLE-ERROR-REFS``, one entry per operation. Behavioural."""
    skip_log.record(
        path,
        "POSSIBLE-ERROR-REFS",
        "POSSIBLE-ERROR-REFS of a CLIENT-SERVER-OPERATION not carried: SWCraft models no application error",
        category=SkipCategory.NOT_SUPPORTED,
        effect=ABORT,
    )


def report_constr_level(path: str, skip_log: SkipLog) -> None:
    """Family F9: a ``DATA-CONSTR-RULE``'s ``CONSTR-LEVEL``. Descriptive.

    A ``data_constr`` element holds a level, an integer, and the importers leave this line out where the level is
    carried. It stays for a constraint not imported as an element (several rules, internal limits, an unreadable or
    inexact limit, a merge conflict) and a level no integer states.

    ``[constr_2561]``: level ``0`` means hard limits.
    """
    skip_log.record(
        f"{path}/DATA-CONSTR-RULES",
        "CONSTR-LEVEL",
        "CONSTR-LEVEL of a DATA-CONSTR-RULE not carried: a level is held by a data_constr element alone, as an "
        "integer, and this rule's is not imported as one",
        category=SkipCategory.NOT_SUPPORTED,
        effect=REPORT,
    )


def report_scale_short_label(path: str, category: str, skip_log: SkipLog) -> None:
    """Family F10: a compu scale's ``SHORT-LABEL`` the writer does not write back. Descriptive.

    A scale's of a category other than ``TEXTTABLE`` and ``LINEAR`` (the writer writes the coefficients alone) and
    a ``TEXTTABLE`` scale's that differs from its literal (the writer writes the literal as the label). A
    ``LINEAR`` scale's is section 1's, :func:`report_linear_scale_short_label`.
    """
    skip_log.record(
        f"{path}/COMPU-INTERNAL-TO-PHYS",
        "SHORT-LABEL",
        f"SHORT-LABEL of a {category} COMPU-SCALE not carried: SWCraft writes "
        + ("the literal as the label" if category == "TEXTTABLE" else "no label on the scale"),
        category=SkipCategory.NOT_SUPPORTED,
        effect=REPORT,
    )


def report_linear_scale_short_label(path: str, skip_log: SkipLog) -> None:
    """A ``LINEAR`` scale's ``SHORT-LABEL``: section 1, ``[constr_1375]``. Descriptive.

    The standard admits no label on a ``LINEAR`` method's scale (:attr:`StandardRule.COMPU_ATTRIBUTES_BY_CATEGORY`),
    so the file breaks the rule and the label is not carried. Family F10's key; a label changes no behaviour.
    """
    skip_log.record(
        f"{path}/COMPU-INTERNAL-TO-PHYS",
        "SHORT-LABEL",
        "SHORT-LABEL of a LINEAR COMPU-SCALE not carried: the standard admits no label on the scale of a LINEAR "
        "compu method",
        category=SkipCategory.EXPORT_DEFECT,
        rule=StandardRule.COMPU_ATTRIBUTES_BY_CATEGORY,
        effect=REPORT,
    )


def report_documentation_group(el: ET.Element, path: str, tag: str, skip_log: SkipLog) -> None:
    """Family F13: an indexed element's documentation SWCraft does not carry. Descriptive.

    ``SHORT-NAME-FRAGMENTS``, ``LONG-NAME`` (but a composition's, its ``title``), ``INTRODUCTION`` and
    ``ANNOTATIONS`` holding anything, one entry each, and the ``UUID`` attribute of a tag outside
    :data:`UUID_CARRYING_TAGS` or an empty one. A behaviour's and a runnable's children are their own closed
    tables' (``_REPORTED_DOCUMENTATION_TAGS``); a behaviour's ``UUID`` is here.
    """
    reported = tag not in ("SWC-INTERNAL-BEHAVIOR", "RUNNABLE-ENTITY")
    items = [
        local_tag(child.tag)
        for child in list(el)
        if reported
        and in_autosar_namespace(child)
        and local_tag(child.tag) in DOCUMENTATION_GROUP_TAGS
        and not (local_tag(child.tag) == "LONG-NAME" and tag == "COMPOSITION-SW-COMPONENT-TYPE")
        and not _carries_nothing(child)
    ]
    for item in items:
        skip_log.record(
            path,
            item,
            f"{item} not carried: SWCraft carries no {item} of an element -- not imported or preserved",
            category=SkipCategory.NOT_SUPPORTED,
            effect=REPORT,
        )
    if "UUID" in el.attrib and (tag not in UUID_CARRYING_TAGS or not el.get("UUID")):
        report_uncarried_uuid(path, skip_log)


DOCUMENTATION_GROUP_TAGS = frozenset({"SHORT-NAME-FRAGMENTS", "LONG-NAME", "INTRODUCTION", "ANNOTATIONS"})

#: The tags whose element a reader reads into a record carrying its ``UUID``: every element the importer may map
#: to a kind declaring the field. Such a value is reported by the importer, once it knows whether the model it
#: writes holds it; every other tag's ``UUID`` is reported by :func:`report_documentation_group`.
UUID_CARRYING_TAGS = frozenset(
    {
        "SW-BASE-TYPE",
        "IMPLEMENTATION-DATA-TYPE",
        "IMPLEMENTATION-DATA-TYPE-ELEMENT",
        "APPLICATION-PRIMITIVE-DATA-TYPE",
        "APPLICATION-RECORD-DATA-TYPE",
        "APPLICATION-RECORD-ELEMENT",
        "APPLICATION-ARRAY-DATA-TYPE",
        "COMPU-METHOD",
        "UNIT",
        "DATA-CONSTR",
        "DATA-TYPE-MAPPING-SET",
        "SENDER-RECEIVER-INTERFACE",
        "VARIABLE-DATA-PROTOTYPE",
        "CLIENT-SERVER-INTERFACE",
        "CLIENT-SERVER-OPERATION",
        "ARGUMENT-DATA-PROTOTYPE",
        "APPLICATION-SW-COMPONENT-TYPE",
        "P-PORT-PROTOTYPE",
        "R-PORT-PROTOTYPE",
        "RUNNABLE-ENTITY",
        "TIMING-EVENT",
        "INIT-EVENT",
        "OPERATION-INVOKED-EVENT",
        "DATA-RECEIVED-EVENT",
        "ASYNCHRONOUS-SERVER-CALL-RETURNS-EVENT",
        "VARIABLE-ACCESS",
        "SYNCHRONOUS-SERVER-CALL-POINT",
        "ASYNCHRONOUS-SERVER-CALL-POINT",
        "EXCLUSIVE-AREA",
        "COMPOSITION-SW-COMPONENT-TYPE",
        "SW-COMPONENT-PROTOTYPE",
        "ASSEMBLY-SW-CONNECTOR",
        "DELEGATION-SW-CONNECTOR",
    }
)


def report_uncarried_uuid(path: str, skip_log: SkipLog) -> None:
    """Family F13: an element's ``UUID`` the model SWCraft writes does not hold. Descriptive."""
    skip_log.record(
        path,
        "UUID",
        "UUID not carried: the model holds no UUID for this element -- not imported or preserved",
        category=SkipCategory.NOT_SUPPORTED,
        effect=REPORT,
    )


def report_package_content(package: ET.Element, path: str, skip_log: SkipLog) -> None:
    """Family F15: an ``AR-PACKAGE``'s own content. Descriptive.

    Every child but ``SHORT-NAME``, ``ELEMENTS`` and ``AR-PACKAGES`` that holds anything, and every attribute
    (``UUID``, ``S``, ``T``), one entry each at the package's path. SWCraft writes its own package tree and no
    package content.
    """
    items = [
        local_tag(child.tag)
        for child in list(package)
        if in_autosar_namespace(child)
        and local_tag(child.tag) not in ("SHORT-NAME", "ELEMENTS", "AR-PACKAGES")
        and not _carries_nothing(child)
    ]
    for tag in [*items, *(local_tag(attribute) for attribute in package.attrib)]:
        skip_log.record(
            path,
            tag,
            f"{tag} of an AR-PACKAGE is package content SWCraft does not carry -- not imported or preserved",
            category=SkipCategory.NOT_SUPPORTED,
            effect=REPORT,
        )


# ---------------------------------------------------------------------------
# Typed data-type element content extraction
# ---------------------------------------------------------------------------

CATEGORY = ar_tag("CATEGORY")
SW_DATA_DEF_PROPS = ar_tag("SW-DATA-DEF-PROPS")
SW_DATA_DEF_PROPS_VARIANTS = ar_tag("SW-DATA-DEF-PROPS-VARIANTS")
SW_DATA_DEF_PROPS_CONDITIONAL = ar_tag("SW-DATA-DEF-PROPS-CONDITIONAL")
_POSSIBLE_ERRORS = ar_tag("POSSIBLE-ERRORS")
# --- Inter-runnable variables and the runnables' local accesses ---------------
# The two SWC-INTERNAL-BEHAVIOR wrappers of `[TPS_SWCT_01052]`'s two roles, each holding
# VARIABLE-DATA-PROTOTYPEs, and the two RUNNABLE-ENTITY containers of `[TPS_SWCT_01053]`'s two roles, each holding
# VARIABLE-ACCESSes (both schemas: an unbounded choice of the one element). Any other child of a wrapper is the
# selecting container's line (`SELECTED_CHILD`), and any other child of a container is
# `_read_runnable_local_accesses`' unrecognized-kind entry.
VARIABLE_ROLES = ("EXPLICIT-INTER-RUNNABLE-VARIABLES", "IMPLICIT-INTER-RUNNABLE-VARIABLES")
# The containers the reader reads (or compares) by selecting ONE child tag: any
# other child inside one is reported. EVENTS and the four access containers keep
# their own unrecognized-kind entries and are not listed, and so do the two local
# variable containers and the two exclusive area reference wrappers.
SELECTED_CHILD: dict[str, str] = {
    "RUNNABLES": "RUNNABLE-ENTITY",
    "DATA-TYPE-MAPPING-REFS": "DATA-TYPE-MAPPING-REF",
    "PORT-API-OPTIONS": "PORT-API-OPTION",
    # Each wrapper holds variables only.
    **{role: "VARIABLE-DATA-PROTOTYPE" for role in VARIABLE_ROLES},
    # The wrapper holds areas only.
    "EXCLUSIVE-AREAS": "EXCLUSIVE-AREA",
}
SW_IMPL_POLICY = ar_tag("SW-IMPL-POLICY")
_LONG_NAME = ar_tag("LONG-NAME")
_L4 = ar_tag("L-4")
_LONG_NAME_FORM = TextForm(_LONG_NAME, _L4)


def in_autosar_namespace(el: ET.Element) -> bool:
    return isinstance(el.tag, str) and el.tag.startswith(f"{{{AR_NS}}}")


def holds_content(el: ET.Element) -> bool:
    """Whether *el* holds an element, non-whitespace text or an attribute (an empty container does not)."""
    return bool(len(el) or (el.text or "").strip() or el.attrib)


def first_claimants(parent: ET.Element) -> set[int]:
    """The ``id``s of the named elements whose nearest named ancestor is *parent* and that the index keeps.

    Re-applies :func:`_index_named_element`'s decision without the index: containers without a ``SHORT-NAME`` are
    transparent, the first element to claim a name keeps it, and a later one -- which the index dropped and
    reported as a duplicate path -- is not a claimant, so it is not reported a second time. An element outside the
    AUTOSAR namespace is the index's own entry and is not walked.
    """
    kept: set[int] = set()
    claimed: set[str] = set()

    def walk(el: ET.Element) -> None:
        for child in list(el):
            if not in_autosar_namespace(child) or local_tag(child.tag) == "SHORT-NAME":
                continue
            name = child.findtext(SHORT_NAME)
            if name is None:
                walk(child)
            elif name not in claimed:
                claimed.add(name)
                kept.add(id(child))

    walk(parent)
    return kept


def _unread_reason(tag: str, parent_tag: str) -> str:
    return f"{tag} of a {parent_tag} is not read by SWCraft -- no SWCraft representation, not imported or preserved"


def record_item(item: ET.Element, parent_path: str, kept: set[int], reason: str, skip_log: SkipLog) -> None:
    """One skip entry for *item*: at its path when named, at *parent_path* when a reference.

    A named item that is not a first claimant is the index's duplicate-path line and gets none here. Every caller
    reports content SWCraft does not read, so the entry is :attr:`SkipCategory.NOT_SUPPORTED`.
    """
    name = item.findtext(SHORT_NAME)
    if name is not None and id(item) not in kept:
        return
    skip_log.record(
        path=parent_path if name is None else f"{parent_path}/{name}",
        tag=local_tag(item.tag),
        reason=reason,
        category=SkipCategory.NOT_SUPPORTED,
        effect="abort",
    )


def report_unread_child(
    child: ET.Element, parent_path: str, parent_tag: str, kept: set[int], skip_log: SkipLog
) -> None:
    """One entry per item of a child the closed table does not name.

    A container gives one entry per element it holds, tagged with the item's own tag, at the item's path when
    named and at *parent_path* when a reference; a scalar child with text or an attribute gives one entry of its
    own tag. An empty child gives none.
    """
    tag = local_tag(child.tag)
    items = [item for item in list(child) if in_autosar_namespace(item)]
    if items:
        for item in items:
            record_item(item, parent_path, kept, _unread_reason(tag, parent_tag), skip_log)
    elif len(child) == 0 and holds_content(child):
        skip_log.record(
            path=parent_path,
            tag=tag,
            reason=_unread_reason(tag, parent_tag),
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )


def report_documentation_child(child: ET.Element, parent_path: str, parent_tag: str, skip_log: SkipLog) -> None:
    """One entry for a documentation child of the closed tables' *reported* group.

    ``LONG-NAME``, ``CATEGORY``, ``INTRODUCTION``, ``ANNOTATIONS`` and a behaviour's own ``DESC``: the model holds
    none of them for a behaviour or a runnable. Unlike :func:`report_unread_child` the child is one entry
    whatever the number of ``L-2`` / ``L-4`` items it holds, at *parent_path*, and none when it holds no text
    (:func:`_holds_text`). It aborts ``import component``.
    """
    if _holds_text(child):
        tag = local_tag(child.tag)
        skip_log.record(
            path=parent_path,
            tag=tag,
            reason=f"{tag} of a {parent_tag} is documentation SWCraft does not carry -- not imported or preserved",
            category=SkipCategory.NOT_SUPPORTED,
            effect="abort",
        )


def report_unselected_children(container: ET.Element, parent_path: str, kept: set[int], skip_log: SkipLog) -> None:
    """Report every child of a selecting container that is not its one tag."""
    container_tag = local_tag(container.tag)
    expected = SELECTED_CHILD[container_tag]
    for item in list(container):
        if not in_autosar_namespace(item) or local_tag(item.tag) == expected:
            continue
        reason = f"unrecognized child inside {container_tag} (only {expected} is read)"
        record_item(item, parent_path, kept, reason, skip_log)


VARIATION_POINT = ar_tag("VARIATION-POINT")


def report_access_variation_point(element: ET.Element, path: str, tag: str, skip_log: SkipLog) -> None:
    """One line for a stated ``VARIATION-POINT`` on an element the reader reads.

    The writer writes the element unconditionally, so its condition is lost, and the line keeps that loss from
    being silent. The category,
    effect and sentence are the closed tables' unread child's (:func:`_unread_reason`) -- behavioural. One line at
    the element's path, whatever the point holds, and none for an empty one. Called for every runnable access kind
    the reader reads, each result point, each data-received event and each exclusive area.
    """
    point = element.find(VARIATION_POINT)
    if point is None or not holds_content(point):
        return
    skip_log.record(
        path=path,
        tag="VARIATION-POINT",
        reason=_unread_reason("VARIATION-POINT", tag),
        category=SkipCategory.NOT_SUPPORTED,
        effect="abort",
    )
