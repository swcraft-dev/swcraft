"""The traceability page's data, read from the model alone: every requirement, every link and its state.

:func:`build_trace_data` reads the model through one :class:`~swcraft_tools.model_view.ModelView` and classifies
each holder's links with :func:`swcraft_tools.trace.split_requirement_links`, the classification ``needs.json``
publishes, so the page and that file cannot disagree on a link. It refuses no model and writes nothing.

**A link site** is one holder's link to one requirement id. A holder is what ``needs.json`` publishes as a need of
its own: a component, each of its ports and runnables, and an interface, composition, task or hardware element. An
unconfirmed site to a requirement the model holds carries one reason, the first of :data:`REASONS` that applies; a
site to a stub or to an undeclared id is a link to a requirement the model does not hold
(:attr:`TraceData.not_held`), never a row's reason.

**A row** is one requirement file that is not a stub, in id order (``trace_address.id_order_key``), then storage
order, so an id two files declare is two rows. Its state is :data:`NOT_LINKED` with no site naming its id,
:data:`CONFIRM_AGAIN` with an unconfirmed one, and :data:`LINKED` otherwise. Its parents are its own
``derived_from`` members, never a path through them, so the parent graph is held once whatever its shape.

**An element** is a top-level element that holds a site or that a row's ``derived_from`` names, in storage order;
two files declaring one element are two elements, each with its own storage name.

**The page** (:func:`render_trace_page`) is self-contained HTML: the data as one JSON block
(:data:`DATA_SCRIPT_ID`), the package's ``trace_page.js`` and ``trace_page.css`` inlined as they stand, no time stamp,
no URL, no absolute path. :func:`generate_trace_page` writes it as ``needs.json`` is written.

What it does not reach: an element-form ``derived_from`` member naming no linkable layer (``foo:bar``) or no name
(``swc:``) is no parent, as it is no link in ``needs.json``; and a requirement-form parent whose id equals an
element-form parent's need id (``SWC-Ctl@1`` beside ``swc:Ctl``, the id not a row) is two parents here, the requirement
unconfirmed and the element confirmed, where ``needs.json`` publishes one confirmed link.
"""

from __future__ import annotations

import base64
import contextlib
import functools
import hashlib
import html
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from swcraft_tools.exclusive_create import replace_with_text
from swcraft_tools.model_view import ModelInput, ModelView, as_view
from swcraft_tools.trace import (
    element_kind,
    element_link_sites,
    is_element_form,
    link_sites,
    parse_element_reference,
    parse_link,
    requirement_stubs,
    requirement_versions,
    split_requirement_links,
)
from swcraft_tools.trace_address import exact_decimal, id_order_key

__all__ = [
    "CONFIRM_AGAIN",
    "DATA_SCRIPT_ID",
    "LINKED",
    "NOT_HELD_STUB",
    "NOT_HELD_UNDECLARED",
    "NOT_LINKED",
    "REASONS",
    "REASON_DECLARED_TWICE",
    "REASON_NOT_A_VERSION",
    "REASON_NO_VERSION",
    "REASON_STALE",
    "TRACE_LINK",
    "TraceData",
    "TraceElement",
    "TraceParent",
    "TraceRow",
    "TraceSite",
    "build_trace_data",
    "document_names",
    "generate_trace_page",
    "page_script",
    "page_script_sha256",
    "page_style",
    "render_trace_page",
    "shown_document_names",
    "write_trace_page",
]

#: A row's three states.
LINKED = "linked"
CONFIRM_AGAIN = "confirm-again"
NOT_LINKED = "not-linked"

#: Why a site to a requirement the model holds is unconfirmed, in the order they are decided.
REASON_DECLARED_TWICE = "declared-twice"
REASON_NOT_A_VERSION = "not-a-version"
REASON_NO_VERSION = "no-version"
REASON_STALE = "stale"
REASONS = (REASON_DECLARED_TWICE, REASON_NOT_A_VERSION, REASON_NO_VERSION, REASON_STALE)

#: Why a site names a requirement the model does not hold.
NOT_HELD_STUB = "stub"
NOT_HELD_UNDECLARED = "not-declared"


#: Words that name no document of their own: a path segment made only of them is skipped.
GENERIC_DOCUMENT_WORDS = frozenset(
    {
        "index",
        "readme",
        "doc",
        "docs",
        "req",
        "reqs",
        "requirement",
        "requirements",
        "feature",
        "features",
        "component",
        "components",
        "module",
        "modules",
        "src",
        "architecture",
    }
)

# JavaScript's ``.`` stops at these four line terminators, Python's at ``\n`` alone.
_EXTENSION = re.compile(r"([^\n\r\u2028\u2029]+)\.[A-Za-z][A-Za-z0-9]*")
_WORD_SEPARATORS = re.compile(r"[_\- ]+")
# The generic words are ASCII and hold no ``k``, the one letter another character (the Kelvin sign) lowers to, so
# lowering A to Z alone decides a word as JavaScript's ``toLowerCase()`` does.
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _without_extension(segment: str) -> str:
    match = _EXTENSION.fullmatch(segment)
    return segment if match is None else match.group(1)


def _is_generic(segment: str) -> bool:
    return all(
        word == "" or word.translate(_ASCII_LOWER) in GENERIC_DOCUMENT_WORDS for word in _WORD_SEPARATORS.split(segment)
    )


def _name_segments(value: str) -> list[str]:
    segments = [segment for segment in value.split("/") if segment != ""]
    if "/" not in value or not segments:
        return [value]
    segments[-1] = _without_extension(segments[-1])
    kept = [segment for segment in segments if not _is_generic(segment)]
    return kept or segments[-1:]


def document_names(values: Iterable[str]) -> dict[str, str]:
    """Return the name the Link Requirements tab shows of each document value, by value.

    The last segment of the value's path that is not made of generic words, its extension dropped; names that collide
    take the next such segment in front (``score / time``) until they differ or a value's segments run out, so two
    names can stay equal. The tab's own rule (``linkingCore.ts::documentNames``), held alike by a shared vector.
    """
    segments = {value: _name_segments(value) for value in values}
    depth = dict.fromkeys(segments, 1)

    def name_of(value: str) -> str:
        return " / ".join(segments[value][-depth[value] :])

    grew = True
    while grew:
        grew = False
        holders: dict[str, list[str]] = {}
        for value in segments:
            holders.setdefault(name_of(value), []).append(value)
        for group in holders.values():
            for value in group if len(group) > 1 else ():
                if depth[value] < len(segments[value]):
                    depth[value] += 1
                    grew = True
    return {value: name_of(value) for value in segments}


def shown_document_names(values: Iterable[str]) -> dict[str, str]:
    """Return the name the trace page shows of each document value: :func:`document_names`, the value where equal."""
    names = document_names(values)
    counts: dict[str, int] = {}
    for name in names.values():
        counts[name] = counts.get(name, 0) + 1
    return {value: value if counts[name] > 1 else name for value, name in names.items()}


@dataclass(frozen=True)
class TraceElement:
    """A top-level element of a linkable layer, as the page names it."""

    layer: str
    #: The element's kind in ``trace.site_kind``'s vocabulary (``swc``, ``interface``, ``core``, ...).
    kind: str
    name: str
    #: The model-root-relative POSIX storage name of the file declaring it.
    storage: str


@dataclass(frozen=True)
class TraceSite:
    """One holder's link to one requirement id."""

    #: The index of the holder's top-level element in :attr:`TraceData.elements`.
    element: int
    #: ``("port", <name>)`` or ``("runnable", <name>)`` for a component's member; ``None`` for the element's own list.
    member: tuple[str, str] | None
    requirement: str
    confirmed: bool
    #: ``None`` when confirmed; one of :data:`REASONS`, :data:`NOT_HELD_STUB` or :data:`NOT_HELD_UNDECLARED` otherwise.
    reason: str | None = None
    #: The stated and the current version of a :data:`REASON_STALE` site.
    stated: int | None = None
    current: int | None = None

    @property
    def held(self) -> bool:
        """Whether the site names a requirement the model holds as a row."""
        return self.reason not in (NOT_HELD_STUB, NOT_HELD_UNDECLARED)


@dataclass(frozen=True)
class TraceParent:
    """One ``derived_from`` member of a row: a requirement id, or an element."""

    confirmed: bool
    #: The id of a requirement-form parent; it may name a stub or an id the model does not hold.
    requirement: str | None = None
    #: The index in :attr:`TraceData.elements` of an element-form parent the model holds.
    element: int | None = None
    #: ``(layer, name)`` of an element-form parent the model does not hold.
    reference: tuple[str, str] | None = None


@dataclass(frozen=True)
class TraceRow:
    """One requirement file that is not a stub."""

    id: str
    title: str
    description: str
    #: The requirement's ``document``; ``None`` when it names none.
    document: str | None
    version: int
    source: str
    asil: str | None
    storage: str
    #: :data:`LINKED`, :data:`CONFIRM_AGAIN` or :data:`NOT_LINKED`.
    state: str
    #: Requirement parents in id order, then element parents in file order.
    parents: tuple[TraceParent, ...]


@dataclass(frozen=True)
class TraceData:
    """Everything the page shows, each part in a fixed order, so one model gives one value."""

    rows: tuple[TraceRow, ...]
    elements: tuple[TraceElement, ...]
    #: Per element, per holder (its own list, then each port, then each runnable), in id order.
    sites: tuple[TraceSite, ...]

    @property
    def not_held(self) -> tuple[TraceSite, ...]:
        """The sites naming a stub or an id no requirement declares: the links to what the model does not hold."""
        return tuple(site for site in self.sites if not site.held)

    def to_json(self) -> dict[str, Any]:
        """Return the data as plain JSON values, a version as its exact decimal text so no reader rounds it."""
        return {
            "rows": [_row_json(row) for row in self.rows],
            "elements": [
                {"layer": element.layer, "kind": element.kind, "name": element.name, "storage": element.storage}
                for element in self.elements
            ],
            "sites": [_site_json(site) for site in self.sites],
            "documents": sorted(
                [value, name]
                for value, name in shown_document_names(
                    row.document for row in self.rows if row.document is not None
                ).items()
            ),
        }


def _row_json(row: TraceRow) -> dict[str, Any]:
    """Return *row* as JSON values."""
    parents = []
    for parent in row.parents:
        entry: dict[str, Any] = {"confirmed": parent.confirmed}
        if parent.requirement is not None:
            entry["requirement"] = parent.requirement
        if parent.element is not None:
            entry["element"] = parent.element
        if parent.reference is not None:
            entry["layer"], entry["name"] = parent.reference
        parents.append(entry)
    return {
        "id": row.id,
        "title": row.title,
        "description": row.description,
        "document": row.document,
        "version": exact_decimal(row.version),
        "source": row.source,
        "asil": row.asil,
        "storage": row.storage,
        "state": row.state,
        "parents": parents,
    }


def _site_json(site: TraceSite) -> dict[str, Any]:
    """Return *site* as JSON values, its optional keys left out when unset."""
    entry: dict[str, Any] = {"element": site.element, "requirement": site.requirement, "confirmed": site.confirmed}
    if site.member is not None:
        entry["member"] = {"kind": site.member[0], "name": site.member[1]}
    if site.reason is not None:
        entry["reason"] = site.reason
    if site.stated is not None:
        entry["stated"] = exact_decimal(site.stated)
    if site.current is not None:
        entry["current"] = exact_decimal(site.current)
    return entry


def _storage_names(view: ModelView, layer: str, identities: Iterable[str]) -> list[str]:
    """Return each element's storage name in *layer*, its identity's files taken in turn when several declare it."""
    stored = view.storage_names(layer)
    taken: dict[str, int] = {}
    names = []
    for identity in identities:
        files = stored.get(identity) or [""]
        index = taken.get(identity, 0)
        taken[identity] = index + 1
        names.append(files[min(index, len(files) - 1)])
    return names


@dataclass(frozen=True)
class _Classified:
    """What a site's reason is decided against: the declared versions, the stubs, and the ids rows hold."""

    versions: Mapping[str, Sequence[int]]
    stubs: AbstractSet[str]
    rows: AbstractSet[str]


def _unconfirmed_reason(
    identifier: str, members: Sequence[str], known: _Classified
) -> tuple[str, int | None, int | None]:
    """Return why a site to *identifier* is unconfirmed, given the holder's *members* naming it, in their order.

    Returns:
        The reason, and for :data:`REASON_STALE` the stated and the current version.
    """
    if identifier not in known.rows:
        return (NOT_HELD_STUB if identifier in known.versions else NOT_HELD_UNDECLARED), None, None
    if len(known.versions[identifier]) > 1:
        return REASON_DECLARED_TWICE, None, None
    parsed = [parse_link(value) for value in members]
    if any(link.suffix is not None and link.version is None for link in parsed):
        return REASON_NOT_A_VERSION, None, None
    if any(link.suffix is None for link in parsed):
        return REASON_NO_VERSION, None, None
    # One declaration, not a stub, and every member states a version: each states another one.
    return REASON_STALE, parsed[0].version, known.versions[identifier][0]


def _holder_sites(
    element: int, member: tuple[str, str] | None, values: list[str], known: _Classified
) -> list[TraceSite]:
    """Return the sites of one holder whose ``satisfies`` members are *values*, in id order."""
    confirmed, unconfirmed = split_requirement_links(values, known.versions, known.stubs)
    sites = [TraceSite(element, member, identifier, True) for identifier in confirmed]
    # Grouped once, so a holder with many unconfirmed links is one pass over its values, not one per id.
    members_of: dict[str, list[str]] = {}
    for value in values:
        if not is_element_form(value):
            members_of.setdefault(parse_link(value).id, []).append(value)
    for identifier in unconfirmed:
        reason, stated, current = _unconfirmed_reason(identifier, members_of[identifier], known)
        sites.append(TraceSite(element, member, identifier, False, reason, stated, current))
    return sorted(sites, key=lambda site: id_order_key(site.requirement))


def _holders(layer: str, element: Any) -> dict[tuple[str, str] | None, list[str]]:
    """Return *element*'s ``satisfies`` members by holder: its own list (``None``), then each port's and runnable's.

    *element* is a ``schema`` element of a linkable *layer*, typed ``Any`` because this module imports no ``schema``
    class.
    """
    sites = link_sites(element) if layer == "swc" else element_link_sites(element)
    holders: dict[tuple[str, str] | None, list[str]] = {}
    for site in sites:
        holders.setdefault(site.owner, []).append(site.value)
    return holders


def _parents(
    derived_from: list[str], known: _Classified, held: Mapping[tuple[str, str], int]
) -> tuple[TraceParent, ...]:
    """Return a row's parents: its requirement-form members in id order, then its element-form ones in file order."""
    confirmed, unconfirmed = split_requirement_links(derived_from, known.versions, known.stubs)
    requirements = [TraceParent(True, requirement=identifier) for identifier in confirmed]
    requirements += [TraceParent(False, requirement=identifier) for identifier in unconfirmed]
    requirements.sort(key=lambda parent: id_order_key(parent.requirement or ""))
    elements: dict[tuple[str, str], TraceParent] = {}
    for value in derived_from:
        reference = parse_element_reference(value)
        if reference is None or not reference[1] or reference in elements:
            continue
        index = held.get(reference)
        elements[reference] = (
            TraceParent(True, element=index) if index is not None else TraceParent(False, reference=reference)
        )
    return (*requirements, *elements.values())


def _state(sites: Sequence[TraceSite]) -> str:
    """Return a row's state from the sites naming its id."""
    if not sites:
        return NOT_LINKED
    return LINKED if all(site.confirmed for site in sites) else CONFIRM_AGAIN


def build_trace_data(model_root: ModelInput) -> TraceData:
    """Return the page's data for the model under *model_root* (a root or a view).

    Raises:
        ValueError: if a file of a layer it reads is malformed (propagated from the reader).
    """
    view = as_view(model_root)
    requirements = view.requirements
    rows_of = [requirement for requirement in requirements if not requirement.stub]
    known = _Classified(
        requirement_versions(requirements),
        requirement_stubs(requirements),
        {requirement.id for requirement in rows_of},
    )
    named = {
        reference
        for requirement in rows_of
        for reference in map(parse_element_reference, requirement.derived_from)
        if reference is not None and reference[1]
    }

    linkable: tuple[tuple[str, list[Any]], ...] = (
        ("swc", view.swcs),
        ("interfaces", view.interfaces),
        ("compositions", view.compositions),
        ("tasks", view.tasks),
        ("hardware", view.hardware),
    )
    candidates = []
    for layer, elements in linkable:
        for element, storage in zip(elements, _storage_names(view, layer, (each.name for each in elements))):
            candidates.append((storage, layer, element, _holders(layer, element)))
    candidates.sort(key=lambda candidate: candidate[0])

    kept: list[TraceElement] = []
    held: dict[tuple[str, str], int] = {}
    sites: list[TraceSite] = []
    for storage, layer, element, holders in candidates:
        reference = (layer, element.name)
        if not holders and (reference not in named or reference in held):
            continue
        index = len(kept)
        kept.append(TraceElement(layer, element_kind(layer, element), element.name, storage))
        held.setdefault(reference, index)
        for member, values in holders.items():
            sites.extend(_holder_sites(index, member, values, known))

    by_requirement: dict[str, list[TraceSite]] = {}
    for site in sites:
        by_requirement.setdefault(site.requirement, []).append(site)
    storages = _storage_names(view, "requirements", (requirement.id for requirement in requirements))
    rows = [
        TraceRow(
            requirement.id,
            requirement.title,
            requirement.description,
            requirement.document,
            requirement.version,
            requirement.source,
            requirement.asil,
            storage,
            _state(by_requirement.get(requirement.id, ())),
            _parents(requirement.derived_from, known, held),
        )
        for requirement, storage in zip(requirements, storages)
        if not requirement.stub
    ]
    rows.sort(key=lambda row: (*id_order_key(row.id), row.storage))
    return TraceData(tuple(rows), tuple(kept), tuple(sites))


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

#: The ``id`` of the JSON block holding the page's data, which its script reads.
DATA_SCRIPT_ID = "swcraft-trace"

#: The link that opens the last written page in the SWCraft VS Code extension's tab: the editor's product scheme,
#: the extension's id (``<publisher>.<name>`` of ``vscode_extension/package.json``) and its URI handler's route.
TRACE_LINK = "vscode://swcraft-local.swcraft-vscode/trace"

#: The page's fixed markup between ``<body>`` and the data block; the script fills the empty elements.
_BODY = """\
<body>
<div class="wrap">
<header id="head"></header>
<h2>Where the requirements go</h2>
<div class="above"><p class="dim">Documents on the left, components on the right. A wider band means more links. \
<span id="groups"></span>Click a band or a name to see its requirements below.</p>\
<button type="button" id="clear-picture" hidden>Clear filter</button></div>
<div id="flow" class="flow"><svg id="picture"></svg></div>
<h2 id="req">Requirements</h2>
<div class="tools"><div class="seg" role="group" aria-label="Order">\
<button type="button" data-by="r">By requirement</button><button type="button" data-by="e">By component</button></div>\
<select id="doc" aria-label="Document"></select><select id="el" aria-label="Component"></select>\
<input id="q" type="search" placeholder="Search text or number" aria-label="Search">\
<button type="button" id="clear" hidden>Clear filter</button></div>
<div id="list"></div>
<section id="notheld" hidden>
<h2>Links to requirements the model does not hold</h2>
<p class="dim">These links name a stub, whose text was not delivered with the requirements, or an id no \
requirement declares.</p>
<div id="notheld-list"></div>
</section>
</div>
<div id="tip" hidden></div>
<div id="say" role="status"></div>
"""


@functools.cache
def page_script() -> str:
    """Return the page's script, the package's ``trace_page.js``, as every page inlines it."""
    return resources.files(__package__).joinpath("trace_page.js").read_text(encoding="utf-8")


@functools.cache
def page_style() -> str:
    """Return the page's style sheet, the package's ``trace_page.css``."""
    return resources.files(__package__).joinpath("trace_page.css").read_text(encoding="utf-8")


def page_script_sha256() -> str:
    """Return the SHA-256 of :func:`page_script`, base64, as a CSP ``'sha256-…'`` source spells it."""
    return base64.b64encode(hashlib.sha256(page_script().encode("utf-8")).digest()).decode("ascii")


def _data_block(document: dict[str, Any]) -> str:
    """Return *document* as the data block's text: sorted keys, no ``<``, ``>`` or ``&`` that could end the block."""
    text = json.dumps(document, sort_keys=True, ensure_ascii=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_trace_page(model_root: ModelInput, project_name: str) -> str:
    """Return the trace page of the model under *model_root* (a root or a view) for the project *project_name*.

    Raises:
        ValueError: if a file of a layer it reads is malformed (propagated from the reader).
    """
    document = {"project": project_name, **build_trace_data(model_root).to_json()}
    return "".join(
        (
            '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n',
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
            f"<title>Traceability \u2014 {html.escape(project_name)}</title>\n",
            f"<style>\n{page_style()}</style>\n</head>\n",
            _BODY,
            f'<script type="application/json" id="{DATA_SCRIPT_ID}">{_data_block(document)}</script>\n',
            f"<script>{page_script()}</script>\n</body>\n</html>\n",
        )
    )


def write_trace_page(text: str, output_file: str) -> str:
    """Write *text* to *output_file* whole through a temporary sibling, as ``needs.json`` is written.

    UTF-8 with ``\\n`` line ends, into an exclusively created ``<name>.<random>.tmp`` beside the output, then put over
    it with ``os.replace``: a failure leaves a previous file byte for byte, removes the temporary file and propagates
    the ``OSError``. What this does not reach: a process killed between the create and the replace leaves its ``.tmp``
    file.

    Returns:
        The output file, as given.
    """
    out = Path(output_file)
    replace_with_text(out, text)
    return str(out)


def generate_trace_page(model_root: ModelInput, output_file: str, project_name: str) -> str:
    """Build the trace page in memory and write it to *output_file* (:func:`write_trace_page`).

    An error while building removes a previous *output_file*, so no old page is left to be read as the model; a
    failing removal is suppressed so the build's own error stays the one raised.

    Returns:
        The output file, as given.
    """
    try:
        text = render_trace_page(model_root, project_name)
    except Exception:
        with contextlib.suppress(OSError):
            Path(output_file).unlink(missing_ok=True)
        raise
    return write_trace_page(text, output_file)
