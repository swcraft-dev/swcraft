"""Apply: approved links become ``satisfies`` members of the model, in one staged write.

``swcraft links apply`` takes every approvals file of the links store as one plan (:func:`plan_links_apply`). The
source re-checks its items against a fresh read of the model (:func:`read_context`) and hands them to :func:`settle`,
which builds every planned file's text and reads it back.
The plan carries the digest and every file it read; the staged write (:func:`apply_plan`) is a separate step, and a
dry run stops before it.

**The approvals' re-check**, for each approval naming an element and neither ``applied`` nor ``stale``, the first
that holds deciding: the requirement is declared by no file or by two, is a stub, or has moved to another
document; its link fingerprint differs (*changed since you approved it*); the element is a composition, which
is never linked (:data:`~swcraft_tools.link_identity.NEVER_LINKED_KINDS`); it resolves to none or to two; it is an
external stub; the link is already there at the requirement's version (*already done*), or at another (a
confirm: the member moves to the current version, the link stays); the model links the requirement to an element that
is not its own (:func:`~swcraft_tools.requirement_links.requirement_slots`, over the document's approvals and
proposals files), so a second link the store owns is written beside the first. An ``applied`` approval whose link the
model does not hold is re-checked the same way. An approval of *no element* is no item. Apply marks each approval it
decided ``applied`` or ``stale``, but leaves a stale one unmarked whose cause may pass (a requirement or an element
absent or declared twice, a link that is not the requirement's own), and writes no decisions record.

It imports neither ``editing``, ``allocation`` nor ``scipy``.

**What it does not reach.** An element edited since its approval is linked anyway: its fingerprint is not compared.
A ``satisfies`` list in a form :func:`~swcraft_tools.trace_satisfies_text.edit_satisfies` does not edit is not
written: its approvals stay approved and the report lists them under *not written*. A target file edited between
the two model reads is checked against the first and written from the second. A proposal saved between the plan and
the renames is not seen: the proposals file is read once and not compared. A run killed between two renames
leaves the renames done so far and the store's locks, which refuse the next write of their documents until they
are ten minutes old and are then taken over; the next Apply marks the links already written.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

import yaml
from pydantic import TypeAdapter, ValidationError

from swcraft_tools import requirement_links
from swcraft_tools.link_identity import (
    NEVER_LINKED,
    NEVER_LINKED_KINDS,
    PROPOSED_KINDS,
    canonical_digest,
    document_of,
    linkable_targets,
    requirement_link_sites,
)
from swcraft_tools.markdown_cells import heading_text, inline_literal, table
from swcraft_tools.model_registry import ModelRegistry, current_registry
from swcraft_tools.model_state import ModelState, load_model_state, stored_element_files
from swcraft_tools.project import LINKS_STORE_DIRECTORY, SwcraftProject
from swcraft_tools.requirements_import import create_staging, visible
from swcraft_tools.safety import asil_rank, max_asil
from swcraft_tools.schema import ExternalInterface, Requirement, SWComponent
from swcraft_tools.strict_json import pointer
from swcraft_tools.trace import (
    LINKABLE_LABELS,
    LinkSite,
    component_requirement_ids,
    is_element_form,
    link_site_where,
    parse_link,
)
from swcraft_tools.trace_address import (
    ACCEPT,
    CONFIRM,
    LAYER_OF_KIND,
    TargetAddress,
    TraceExperimentError,
    address_order_key,
    exact_decimal,
    id_order_key,
)
from swcraft_tools.trace_satisfies_text import HolderChange, edit_satisfies
from swcraft_tools.yaml_load import load_yaml_document

__all__ = [
    "ACCEPT",
    "ALREADY_DONE",
    "APPLIED_EARLIER",
    "APPLY_SCHEMA_VERSION",
    "CONFIRM",
    "NOT_WRITTEN",
    "PLANNED",
    "STALE",
    "VERSION_MOVED",
    "ApplyPlan",
    "ApplyRun",
    "Item",
    "TraceApplyError",
    "apply_plan",
    "plan_links_apply",
    "render_report",
    "render_report_markdown",
    "report_document",
    "run_links_apply",
    "run_time_text",
]

#: The JSON report's own version.
APPLY_SCHEMA_VERSION = 1
#: The JSON report's ``kind``.
_REPORT_KIND = "link-apply"
#: The text and the Markdown reports' title.
_REPORT_TITLE = "Write links to the model"
#: What to do about a stale approval, after its reason.
_STALE_HINT = "approve it again"

#: The kind of the top-level element each linkable layer but ``hardware`` declares (a hardware element names its own).
_KIND_OF_LAYER: Mapping[str, str] = {
    "swc": "swc",
    "interfaces": "interface",
    "compositions": "composition",
    "tasks": "task",
}

#: The outcome of one decided item.
PLANNED = "planned"
ALREADY_DONE = "already done"
STALE = "stale"
#: A planned link whose holder's ``satisfies`` is in a form Apply does not edit: reported, neither written nor
#: marked, so it stays decided and pending until the file is edited by hand.
NOT_WRITTEN = "not written"

#: The reason an item marked ``applied`` by an earlier Apply is counted *already done*.
APPLIED_EARLIER = "applied by an earlier Apply"


class TraceApplyError(TraceExperimentError):
    """Apply refused, nothing written.

    A file outside the project, a planned text that does not read back, a plan that differs from
    ``--expect-plan``, or a file changed while Apply ran.
    """


# ---------------------------------------------------------------------------
# The plan's values
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Item:
    """One decided item of a source and what the re-check made of it.

    ``pointer`` is the item's RFC 6901 pointer in its source file, and ``file`` that file's project-relative name
    for an approval.
    ``member`` is the member an accept writes or a confirm writes in place of ``replaced``; ``reason`` is why an
    item is stale or already done, or what a confirm means; ``form`` is the ``satisfies`` form Apply does not
    edit, on a not-written item only. ``unmarked`` is a stale item whose cause may pass: reported, never marked.
    """

    requirement: str
    version: int
    target: TargetAddress
    pointer: str
    decision: str
    outcome: str
    member: str | None = None
    replaced: str | None = None
    reason: str | None = None
    form: str | None = None
    file: str | None = None
    unmarked: bool = False

    @property
    def marked(self) -> bool:
        """Whether this run marks the item in its source file: not one an earlier Apply marked, nor unmarked."""
        return self.reason != APPLIED_EARLIER and self.outcome != NOT_WRITTEN and not self.unmarked

    @property
    def mark(self) -> dict[str, Any]:
        """The mark the item writes into its source when :attr:`marked`: ``stale: <reason>`` or ``applied: true``."""
        return {"stale": self.reason} if self.outcome == STALE else {"applied": True}


@dataclass(frozen=True)
class PlannedText:
    """One file the apply writes: its project-relative target, the bytes the plan read (``None``: absent), its text."""

    target: str
    path: Path
    prior: bytes | None
    text: str


@dataclass(frozen=True)
class RaisedLevel:
    """A component whose maximum allocated level the plan raises; ``declared`` is its own ``asil``."""

    component: str
    before: str
    after: str
    declared: str | None


@dataclass(frozen=True)
class ApplyPlan:
    """Everything one Apply would do, decided; nothing written.

    ``model_files`` are in the address order of the element each declares; ``store_files`` are the source's own
    files written after them. ``consulted`` is every model file the re-check read and ``watched`` every file of the
    source it read, ``(project-relative name, path, bytes)`` (``None``: absent), which the staged write compares
    even when it rewrites none of them. ``locks`` are the store documents whose lock the write holds, ``(stem,
    file)``.
    """

    project_root: Path
    consulted: tuple[tuple[str, Path, bytes], ...]
    watched: tuple[tuple[str, Path, bytes | None], ...]
    items: tuple[Item, ...]
    model_files: tuple[PlannedText, ...]
    store_files: tuple[PlannedText, ...]
    raised_levels: tuple[RaisedLevel, ...]
    digest: str
    locks: tuple[tuple[str, str], ...]

    def _of(self, decision: str | None, outcome: str) -> list[Item]:
        return [
            item for item in self.items if item.outcome == outcome and (decision is None or item.decision == decision)
        ]

    @property
    def writes(self) -> list[Item]:
        """The planned accepts."""
        return self._of(ACCEPT, PLANNED)

    @property
    def confirms(self) -> list[Item]:
        return self._of(CONFIRM, PLANNED)

    @property
    def already_done(self) -> list[Item]:
        return self._of(None, ALREADY_DONE)

    @property
    def stale(self) -> list[Item]:
        return self._of(None, STALE)

    @property
    def not_written(self) -> list[Item]:
        """The planned links whose file form Apply does not edit."""
        return self._of(None, NOT_WRITTEN)

    @property
    def marks(self) -> int:
        """The marks this run writes into its source: every item planned, found done or found stale now."""
        return sum(1 for item in self.items if item.marked)

    @property
    def changes_nothing(self) -> bool:
        """Whether the plan writes no file: no model file and no file of its source."""
        return not self.model_files and not self.store_files

    def files(self) -> tuple[PlannedText, ...]:
        """Every file the apply writes, in the rename order: the model files, then the source's files."""
        return (*self.model_files, *self.store_files)


# ---------------------------------------------------------------------------
# Reading the model's files: a target found by its declaration
# ---------------------------------------------------------------------------


@dataclass
class _Declared:
    """One file declaring a top-level element: its location, the bytes read and the element parsed from them."""

    path: Path
    prior: bytes
    layer: str
    element: Any


@dataclass
class Match:
    """A target found in one file: the file and the element holding ``satisfies`` (the top-level one or a member)."""

    declared: _Declared
    holder: Any


class ModelFiles:
    """The linkable layers' files, listed once per layer and each read and parsed at most once.

    A file is the one :func:`~swcraft_tools.model_state.stored_element_files` says declares the identity --
    whatever its basename or ``~N`` suffix -- parsed from the bytes read here, which the staged write compares
    before it renames.
    """

    def __init__(self, model_root: Path, registry: ModelRegistry) -> None:
        self.model_root = model_root
        self.registry = registry
        self._stored: dict[str, dict[str, list[Any]]] = {}
        self._read: dict[Path, _Declared] = {}
        self._links: dict[str, list[TargetAddress]] | None = None

    def _listing(self, layer: str) -> dict[str, list[Any]]:
        stored = self._stored.get(layer)
        if stored is None:
            stored = self._stored[layer] = stored_element_files(self.model_root, layer, registry=self.registry)
        return stored

    def _declared(self, layer: str, path: Path) -> _Declared:
        found = self._read.get(path)
        if found is None:
            data = path.read_bytes()
            adapter = TypeAdapter(self.registry.layer(layer).element_annotation)
            element = adapter.validate_python(load_yaml_document(data.decode("utf-8")))
            found = self._read[path] = _Declared(path, data, layer, element)
        return found

    def consulted(self) -> list[_Declared]:
        """Every file read so far, in the order read."""
        return list(self._read.values())

    def matches(self, address: TargetAddress) -> list[Match]:
        """Every element *address* names, stubs included, one per declaring file."""
        layer = LAYER_OF_KIND[address.kind]
        identity = address.owner if address.owner is not None else address.name
        found: list[Match] = []
        for entry in self._listing(layer).get(identity, ()):
            declared = self._declared(layer, entry.path)
            element = declared.element
            if layer == "hardware" and element.kind != address.kind:
                continue
            if address.owner is None:
                found.append(Match(declared, element))
                continue
            found.extend(Match(declared, member) for member in _members(element, address))
        return found

    def linked_elements(self, identifier: str) -> list[TargetAddress]:
        """Every element whose ``satisfies`` names the requirement *identifier*, in the address order.

        The elements ``swcraft links view`` lists as the requirement's links: a member at any version, one held by
        an external stub too, an element-form member naming none. The first call reads every file of every linkable
        layer, so the staged write compares each of them before it renames.
        """
        if self._links is None:
            layers = {
                layer: [
                    self._declared(layer, entry.path).element
                    for entries in self._listing(layer).values()
                    for entry in entries
                ]
                for layer in LINKABLE_LABELS
            }
            self._links = {
                identifier: sorted({address for address, _version in sites}, key=address_order_key)
                for identifier, sites in requirement_link_sites(layers).items()
            }
        return self._links.get(identifier, [])


def _members(element: Any, address: TargetAddress) -> list[Any]:
    """The ports or the runnables of the component *element* that the port's or the runnable's *address* names."""
    members = element.ports if address.kind == "port" else element.runnables
    return [member for member in members if member.name == address.name]


def is_stub(match: Match) -> bool:
    """Whether the target is an external stub: a stub component (its ports and runnables too) or an interface stub."""
    element = match.declared.element
    return isinstance(element, ExternalInterface) or (isinstance(element, SWComponent) and element.external)


def held_link(match: Match, identifier: str) -> str | None:
    """The first ``satisfies`` member of the target that names the requirement *identifier*, at any version."""
    for value in match.holder.satisfies:
        if not is_element_form(value) and parse_link(value).id == identifier:
            return str(value)
    return None


@dataclass
class ApplyContext:
    """One fresh read of the model: its state, its linkable files, its requirements by id and its linkable elements.

    ``held`` is every element the AI may propose, stubs excepted: what a proposal may name and still hold.
    """

    state: ModelState
    files: ModelFiles
    requirements: dict[str, list[Requirement]]
    held: frozenset[TargetAddress]


def read_context(model_root: Path, registry: ModelRegistry) -> ApplyContext:
    """Read the model under *model_root* for one Apply's re-check."""
    state = load_model_state(model_root, registry=registry)
    requirements: dict[str, list[Requirement]] = {}
    for requirement in state["requirements"]:
        requirements.setdefault(requirement.id, []).append(requirement)
    held = frozenset(target.address for target in linkable_targets(state) if target.address.kind in PROPOSED_KINDS)
    return ApplyContext(state, ModelFiles(model_root, registry), requirements, held)


def held_requirement(context: ApplyContext, identifier: str) -> Requirement | str:
    """The one requirement *identifier* names in the model, or the stale reason: declared by no file or by two."""
    held = context.requirements.get(identifier, [])
    if not held:
        return f"{identifier} is no longer in the model"
    if len(held) > 1:
        return f"{identifier} is declared twice"
    return held[0]


def current_version(context: ApplyContext, identifier: str, recorded: int) -> int:
    """The version of the one requirement *identifier* names, or *recorded* when there is not exactly one."""
    held = context.requirements.get(identifier, [])
    return held[0].version if len(held) == 1 else recorded


def changed_since(requirement: Requirement, recorded: int, clause: str) -> str:
    """The stale reason of a changed *requirement*: its id, *clause*, then ``same version`` or ``now version N``."""
    when = "same version" if requirement.version == recorded else f"now version {exact_decimal(requirement.version)}"
    return f"{requirement.id} {clause} ({when})"


def resolved_match(context: ApplyContext, address: TargetAddress) -> Match | str:
    """The one element *address* names, stubs included, or the stale reason: found in no file or in two."""
    found = context.files.matches(address)
    if not found:
        return f"{element_words(address)} is no longer in the model"
    if len(found) > 1:
        return f"{element_words(address)} is declared twice"
    return found[0]


# ---------------------------------------------------------------------------
# The words the report prints
# ---------------------------------------------------------------------------


def _kind_label(address: TargetAddress) -> str:
    """``Interface``, ``SWC``, ``Core``: a top-level target's kind as the report names it."""
    layer = LAYER_OF_KIND[address.kind]
    return address.kind.capitalize() if layer == "hardware" else LINKABLE_LABELS[layer]


def element_words(address: TargetAddress) -> str:
    """``port 'pBrakeTemp' of SWC 'BrakeController'``, ``Interface 'IBrake'``, ``Core 'Core0'``: a target named."""
    if address.owner is not None:
        return f"{address.kind} '{address.name}' of SWC '{address.owner}'"
    return f"{_kind_label(address)} '{address.name}'"


def _element_cell(address: TargetAddress) -> str:
    """The Markdown form's *Element (kind)* cell: ``pBrake (port of SWC Brake)``, ``IBrake (Interface)``."""
    if address.owner is not None:
        return f"{address.name} ({address.kind} of SWC {address.owner})"
    return f"{address.name} ({_kind_label(address)})"


def _site_words(address: TargetAddress) -> str:
    """The link site as :func:`~swcraft_tools.trace.link_site_where` names it."""
    layer = LAYER_OF_KIND[address.kind]
    if address.owner is not None:
        site = LinkSite((), "", (address.kind, address.name))
        return link_site_where(LINKABLE_LABELS[layer], address.owner, site)
    return link_site_where(LINKABLE_LABELS[layer], address.name, LinkSite((), ""))


def _top_address(declared: _Declared) -> TargetAddress:
    """The address of the top-level element a file declares."""
    element = declared.element
    kind = element.kind if declared.layer == "hardware" else _KIND_OF_LAYER[declared.layer]
    return TargetAddress(kind, None, element.name)


def member_text(identifier: str, version: int) -> str:
    """The ``satisfies`` member naming *identifier* at *version*: ``REQ@2``."""
    return f"{identifier}@{exact_decimal(version)}"


# ---------------------------------------------------------------------------
# The planned texts
# ---------------------------------------------------------------------------


def _holder_in(element: Any, address: TargetAddress) -> Any:
    """The element of *address* inside the top-level *element* (itself, or its port or runnable)."""
    if address.owner is None:
        return element
    return _members(element, address)[0]


def _member_of(address: TargetAddress) -> tuple[str, str] | None:
    """The holder's place in its file for :mod:`~swcraft_tools.trace_satisfies_text`: ``None`` for the top level."""
    if address.owner is None:
        return None
    return ("ports" if address.kind == "port" else "runnables", address.name)


def _planned_texts(
    context: ApplyContext, items: Sequence[Item], registry: ModelRegistry
) -> tuple[list[tuple[_Declared, str, Any]], dict[int, str]]:
    """``[(file, planned text, planned element)]`` in the address order, and the items whose holder is refused.

    Each file's text is edited in place -- only its ``satisfies`` lines change. An item whose holder's list is in a
    form :func:`~swcraft_tools.trace_satisfies_text.edit_satisfies` does not edit is returned in the second value
    (its index in *items*, the reason) and left out of the file and of the planned element. The edited text is
    then **read back** and compared with the planned element -- the element the file held with exactly the planned
    members added -- and any difference refuses the whole run.
    """
    planned_items = [
        (number, item)
        for number, item in enumerate(items)
        if item.outcome == PLANNED and item.decision in (ACCEPT, CONFIRM)
    ]
    by_file: dict[Path, tuple[_Declared, dict[TargetAddress, list[tuple[int, Item]]]]] = {}
    for number, item in planned_items:
        declared = context.files.matches(item.target)[0].declared
        holders = by_file.setdefault(declared.path, (declared, {}))[1]
        holders.setdefault(item.target, []).append((number, item))

    refused: dict[int, str] = {}
    planned: list[tuple[_Declared, str, Any]] = []
    for declared, holders in sorted(by_file.values(), key=lambda pair: address_order_key(_top_address(pair[0]))):
        addresses = sorted(holders, key=address_order_key)
        changes = []
        for address in addresses:
            change = HolderChange(_member_of(address))
            for _number, item in holders[address]:
                if item.decision == CONFIRM:
                    assert item.replaced is not None and item.member is not None
                    change.confirms.append((item.replaced, item.member))
            for _number, item in sorted(
                (pair for pair in holders[address] if pair[1].decision == ACCEPT),
                key=lambda pair: id_order_key(pair[1].requirement),
            ):
                assert item.member is not None
                change.appends.append(item.member)
            changes.append(change)
        text, refused_holders = edit_satisfies(declared.prior.decode("utf-8"), changes)
        for position, reason in refused_holders.items():
            for number, _item in holders[addresses[position]]:
                refused[number] = reason
        kept = [address for position, address in enumerate(addresses) if position not in refused_holders]
        if not kept:
            continue
        element = declared.element.model_copy(deep=True)
        for address in kept:
            satisfies: list[str] = _holder_in(element, address).satisfies
            for change_old, change_new in changes[addresses.index(address)].confirms:
                # the old member goes; the current one takes its place unless present (the module refuses two copies)
                position = satisfies.index(change_old)
                del satisfies[position]
                if change_new not in satisfies:
                    satisfies.insert(position, change_new)
            satisfies.extend(changes[addresses.index(address)].appends)
        adapter = TypeAdapter(registry.layer(declared.layer).element_annotation)
        where = element_words(_top_address(declared))
        try:
            read_back = adapter.validate_python(load_yaml_document(text))
        except (ValidationError, yaml.YAMLError) as exc:
            raise TraceApplyError(f"{where} would not read back as planned: {type(exc).__name__}") from None
        if read_back.model_dump() != element.model_dump():
            raise TraceApplyError(f"{where}: its planned file would not read back as the element it was built from")
        planned.append((declared, text, read_back))
    return planned, refused


def _raised_levels(context: ApplyContext, planned: Sequence[tuple[_Declared, str, Any]]) -> list[RaisedLevel]:
    """Each component whose maximum allocated level rises under the plan (``trace.component_requirement_ids``)."""
    levels = {identifier: held[0].asil for identifier, held in context.requirements.items() if held and held[0].asil}

    def allocated(component: SWComponent) -> str:
        return max_asil(
            levels[identifier] for identifier in component_requirement_ids(component) if identifier in levels
        )

    raised: list[RaisedLevel] = []
    for declared, _, element in planned:
        if not isinstance(element, SWComponent):
            continue
        before, after = allocated(declared.element), allocated(element)
        if asil_rank(after) > asil_rank(before):
            raised.append(RaisedLevel(element.name, before, after, element.asil))
    return raised


class Settled(NamedTuple):
    """A source's items once their texts are planned: the items, the model files, the files read, the levels."""

    items: tuple[Item, ...]
    model_files: tuple[PlannedText, ...]
    consulted: tuple[tuple[str, Path, bytes], ...]
    raised_levels: tuple[RaisedLevel, ...]


def settle(context: ApplyContext, items: Sequence[Item], project_root: Path) -> Settled:
    """Plan every model file *items* write and read it back; a planned item whose holder is refused is not written.

    Raises:
        TraceApplyError: a planned text does not read back.
    """
    planned, refused = _planned_texts(context, items, context.files.registry)
    settled = list(items)
    for number, form in refused.items():
        unwritten = settled[number]
        settled[number] = dataclasses.replace(
            unwritten,
            outcome=NOT_WRITTEN,
            form=form,
            reason=_not_written_sentence(unwritten, form, element_words(unwritten.target)),
        )
    model_files = tuple(
        PlannedText(declared.path.relative_to(project_root).as_posix(), declared.path, declared.prior, text)
        for declared, text, _ in planned
    )
    consulted = tuple(
        sorted(
            (
                (declared.path.relative_to(project_root).as_posix(), declared.path, declared.prior)
                for declared in context.files.consulted()
            ),
            key=lambda read: read[0],
        )
    )
    return Settled(tuple(settled), model_files, consulted, tuple(_raised_levels(context, planned)))


# ---------------------------------------------------------------------------
# The digest
# ---------------------------------------------------------------------------


def file_operations(model_files: Sequence[PlannedText]) -> list[dict[str, str]]:
    """The digest's entry of each planned model file: its target and the SHA-256 of its text."""
    return [
        {"target": planned.target, "sha256": hashlib.sha256(planned.text.encode("utf-8")).hexdigest()}
        for planned in model_files
    ]


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def summary_line(plan: ApplyPlan) -> str:
    """The fixed line the panel parses: the seven counts and the file count, always present, in this order, ASCII.

    No approval is rejected or left undecided, so those two counts are always 0; the line keeps them for its parsers.
    """
    return (
        f"Summary: {len(plan.writes)} written, {len(plan.confirms)} confirmed, 0 rejected, "
        f"{len(plan.already_done)} already done, {len(plan.stale)} stale, {len(plan.not_written)} not written, "
        "0 undecided; "
        f"{len(plan.model_files)} files"
    )


def _level_text(raised: RaisedLevel) -> str:
    text = f"SWC '{raised.component}': allocated level {raised.before} → {raised.after}"
    return text if raised.declared is None else f"{text} (it declares {raised.declared})"


class _Section(NamedTuple):
    """One section of the report, one item per entry: its titles, the text's entries, the table's rows.

    A section has as many table rows as printed lines; neither is escaped yet. The section's row count is its line
    of the Markdown form's *Result* table unless ``counted`` is false, and that line is shown at zero only when
    ``always_counted`` is true.
    """

    title: str
    columns: tuple[str, ...]
    printed: list[str]
    rows: list[tuple[str, ...]]
    #: The Markdown form's title for a dry run (``None``: the text form's) and for an applied run (``None``: the
    #: dry run's).
    preview_title: str | None = None
    applied_title: str | None = None
    counted: bool = True
    always_counted: bool = False

    def heading(self, *, dry_run: bool) -> str:
        """The Markdown form's title of this section, and its *Result* table label."""
        preview = self.title if self.preview_title is None else self.preview_title
        if dry_run or self.applied_title is None:
            return preview
        return self.applied_title


class _ReportParts(NamedTuple):
    """The report's facts in order beyond what the plan itself names: the one list both spellings take."""

    #: The text form's header lines below its title: the dry-run line, the summary line, "No change." and the plan
    #: line.
    header: list[str]
    #: The rows of the Markdown form's *Result* table, each with its two labels (dry run, applied), in order.
    counts: list[tuple[str, str, int]]
    #: Each section that counts, in the report's order.
    sections: list[_Section]


def _by_hand(item: Item, quote: str) -> str:
    """What to do by hand for a not-written *item*: add its member, or replace the member it confirms.

    Each member stands between *quote*s.
    """
    if item.decision == ACCEPT:
        return f"add {quote}{item.member}{quote} by hand"
    return f"replace {quote}{item.replaced}{quote} with {quote}{item.member}{quote} by hand"


def _not_written_sentence(item: Item, form: str, element: str) -> str:
    """Why *item* is not written, naming *element*: the sentence the text form and the JSON document carry."""
    todo = _by_hand(item, "'")
    return f"the satisfies list of {element} is in a form Apply does not edit ({form}); {todo}"


def _not_written_cell(item: Item, form: str) -> str:
    """Why *item* is not written, as the Markdown form's cell, whose row names the element already."""
    return f"its satisfies list is {form}, a form Apply does not edit; {_by_hand(item, '')}"


def _short_reason(item: Item) -> str:
    """A not-written item's reason without the element its row names: the form, then what to do by hand."""
    if item.form is None:
        return item.reason or ""
    return _not_written_cell(item, item.form)


def _version_text(member: str | None) -> str:
    """The version a ``satisfies`` member names, as written: ``REQ@2`` -> ``2``.

    ``none`` for a member that names none (a bare ``REQ``), so a malformed suffix (``REQ@x``) prints as it stands
    and never as the identifier.
    """
    if member is None:
        return "none"
    suffix = parse_link(member).suffix
    return "none" if suffix is None else suffix


def _clause(reason: str | None) -> str:
    """A confirm's meaning after its members: ``: <reason>``, or nothing for a confirm that carries none."""
    return "" if reason is None else f": {reason}"


def _hint(item: Item) -> str:
    """What to do about a stale *item*: approve it again, or, for one left unmarked, that it stays approved."""
    return "left as it is, checked again by the next Apply" if item.unmarked else _STALE_HINT


def _report_parts(plan: ApplyPlan, *, dry_run: bool) -> _ReportParts:
    """The facts :func:`render_report` and :func:`render_report_markdown` both print, in the report's order.

    No storage name and no path is among them. The ``Summary:`` and ``Plan:`` lines are the text form's and keep
    their exact text, because the panel parses stdout; the Markdown form states the same counts in its *Result*
    table.
    """
    header: list[str] = []
    if dry_run:
        header.append("Dry run: nothing was written.")
    header.append(summary_line(plan))
    if plan.changes_nothing:
        header.append("No change.")
    header.append(f"Plan: {plan.digest}")
    linked = ("Element (kind)", "Requirement", "Version")
    reasoned = ("Element (kind)", "Requirement", "Reason")
    sections = [
        _Section(
            "Links to write",
            linked,
            [f"{_site_words(item.target)} satisfies '{item.member}'" for item in plan.writes],
            [(_element_cell(item.target), item.requirement, exact_decimal(item.version)) for item in plan.writes],
            applied_title="Links written",
            always_counted=True,
        ),
        _Section(
            "Links to confirm",
            linked,
            [
                f"{_site_words(item.target)} satisfies '{item.replaced}' → '{item.member}'{_clause(item.reason)}"
                for item in plan.confirms
            ],
            [
                (
                    _element_cell(item.target),
                    item.requirement,
                    f"{_version_text(item.replaced)} → {_version_text(item.member)}{_clause(item.reason)}",
                )
                for item in plan.confirms
            ],
            applied_title="Links confirmed",
        ),
        _Section(
            "Already done",
            reasoned,
            [f"{item.requirement} on {_site_words(item.target)}: {item.reason}" for item in plan.already_done],
            [(_element_cell(item.target), item.requirement, item.reason or "") for item in plan.already_done],
        ),
        _Section(
            "Stale",
            reasoned,
            [f"{item.requirement} on {_site_words(item.target)}: {item.reason}; {_hint(item)}" for item in plan.stale],
            [(_element_cell(item.target), item.requirement, f"{item.reason}; {_hint(item)}") for item in plan.stale],
            preview_title="Stale (skipped)",
        ),
        _Section(
            "Allocated levels raised",
            ("Component", "Allocated level before", "After", "Declared"),
            [_level_text(raised) for raised in plan.raised_levels],
            [(raised.component, raised.before, raised.after, raised.declared or "—") for raised in plan.raised_levels],
            counted=False,
        ),
        _Section(
            "Links not written (edit by hand)",
            reasoned,
            [f"{item.requirement} on {_site_words(item.target)}: {item.reason}" for item in plan.not_written],
            [(_element_cell(item.target), item.requirement, _short_reason(item)) for item in plan.not_written],
            preview_title="Not written (edit by hand)",
        ),
    ]
    rows = [
        (section.heading(dry_run=True), section.heading(dry_run=False), len(section.rows), section.always_counted)
        for section in sections
        if section.counted
    ]
    rows.append(("Files to change", "Files changed", len(plan.model_files), True))
    counts = [(preview, applied, count) for preview, applied, count, always in rows if always or count > 0]
    return _ReportParts(header=header, counts=counts, sections=[section for section in sections if section.printed])


def render_report(plan: ApplyPlan, *, dry_run: bool) -> str:
    """The report: the header ending in the summary and plan lines, then each section that counts, in order.

    Every value taken from a source file or the model is printed through the requirements import's visible-escape
    rule, so only the report's own lines start a line; no storage name and no path is printed.
    """
    parts = _report_parts(plan, dry_run=dry_run)
    lines = [visible(_REPORT_TITLE), *parts.header]
    for section in parts.sections:
        lines.extend(["", f"{section.title}:"])
        lines.extend(f"  {visible(entry)}" for entry in section.printed)
    return "\n".join(lines) + "\n"


def run_time_text(now: datetime) -> str:
    """*now* as the Markdown report's time line names it: ``2026-11-09 13:06 (UTC+01:00)``, local time and offset."""
    offset = now.strftime("%z")
    if not offset:
        raise ValueError("the run's time carries its UTC offset")
    return f"{now.strftime('%Y-%m-%d %H:%M')} (UTC{offset[:3]}:{offset[3:5]})"


def _cell(value: str) -> str:
    return inline_literal(visible(value))


def render_report_markdown(plan: ApplyPlan, *, dry_run: bool, now: datetime) -> str:
    """The report document (``--report PATH.md``), from the same facts.

    The report's title; the time line -- *Applied <time>.* or *Preview made <time> — nothing was written.*, *now* being
    the run's own clock (:func:`run_time_text`), the one fact the text form does not print; *No change.* when nothing
    would be written; the *Result* table of the summary's counts, in the future tense for a dry run and the past for an
    applied run; then a table per section that counts, one row per entry the text form prints; the plan digest last,
    small, for ``--expect-plan``. Every value taken from a source file or the model is :func:`visible`, then literal
    Markdown. The text form's ``Summary:`` and ``Plan:`` lines, which the panel reads from stdout, are not repeated
    here. Newline-terminated.
    """
    parts = _report_parts(plan, dry_run=dry_run)
    when = run_time_text(now)
    lines = [f"# {heading_text(visible(_REPORT_TITLE))}", ""]
    lines.append(f"Preview made {when} — nothing was written." if dry_run else f"Applied {when}.")
    if plan.changes_nothing:
        lines += ["", "No change."]
    counts = [(preview if dry_run else applied, str(count)) for preview, applied, count in parts.counts]
    lines += ["", "## Result", "", *table(("Result", "Count"), counts)]
    for section in parts.sections:
        rows = [tuple(_cell(value) for value in row) for row in section.rows]
        lines += ["", f"## {section.heading(dry_run=dry_run)}", "", *table(section.columns, rows)]
    lines += ["", f"<small>Plan digest, for --expect-plan: {plan.digest}</small>"]
    return "\n".join(lines) + "\n"


def _item_document(item: Item) -> dict[str, Any]:
    document: dict[str, Any] = {
        "requirement": item.requirement,
        "version": item.version,
        "target": item.target.to_json(),
    }
    if item.replaced is not None:
        document["from"] = item.replaced
    if item.member is not None:
        document["member"] = item.member
    if item.reason is not None:
        document["reason"] = item.reason
    return document


def report_document(plan: ApplyPlan, *, dry_run: bool) -> dict[str, Any]:
    """The ``--format json`` document: the summary's counts and every section's items; no path."""
    return {
        "schemaVersion": APPLY_SCHEMA_VERSION,
        "kind": _REPORT_KIND,
        "dryRun": dry_run,
        "plan": plan.digest,
        "summary": {
            "written": len(plan.writes),
            "confirmed": len(plan.confirms),
            "rejected": 0,
            "alreadyDone": len(plan.already_done),
            "stale": len(plan.stale),
            "notWritten": len(plan.not_written),
            "undecided": 0,
            "files": len(plan.model_files),
            "noChange": plan.changes_nothing,
        },
        "write": [_item_document(item) for item in plan.writes],
        "confirm": [_item_document(item) for item in plan.confirms],
        "reject": [],
        "alreadyDone": [_item_document(item) for item in plan.already_done],
        "stale": [_item_document(item) for item in plan.stale],
        "raisedLevels": [
            {"component": raised.component, "before": raised.before, "after": raised.after, "declared": raised.declared}
            for raised in plan.raised_levels
        ],
        "notWritten": [_item_document(item) for item in plan.not_written],
    }


# ---------------------------------------------------------------------------
# The staged write and the run
# ---------------------------------------------------------------------------


def _stage_compare_rename(plan: ApplyPlan, files: Sequence[PlannedText]) -> None:
    """Stage every file of *files*, compare every file *plan* read, rename each staged file; roll back on failure."""
    root = plan.project_root
    read: list[tuple[str, Path, bytes | None]] = [*plan.consulted, *plan.watched]
    prior = {planned.path: planned.prior for planned in files}
    staged: list[tuple[Path, Path]] = []
    done: list[Path] = []
    try:
        for planned in files:
            tmp_path = create_staging(planned.path)
            # recorded before the write, so a partial file a failing write leaves is removed too
            staged.append((tmp_path, planned.path))
            tmp_path.write_text(planned.text, encoding="utf-8", newline="\n")
        for target, path, expected in read:
            try:
                current: bytes | None = path.read_bytes()
            except FileNotFoundError:
                current = None
            if current != expected:
                raise TraceApplyError(f"the file {target} changed while Apply ran; run it again")
        for tmp_path, path in staged:
            os.replace(tmp_path, path)
            done.append(path)
    except BaseException as exc:
        unrestored: list[str] = []
        for path in done:
            bytes_before = prior[path]
            try:
                if bytes_before is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(bytes_before)
            except OSError:  # one failed restore never stops the others
                unrestored.append(path.relative_to(root).as_posix())
        for tmp_path, _ in staged:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                unrestored.append(tmp_path.relative_to(root).as_posix())
        if unrestored:
            exc.add_note(f"the rollback could not restore: {', '.join(unrestored)}")
        raise


def apply_plan(plan: ApplyPlan) -> list[str]:
    """Write every file of *plan*, all or nothing; audit nothing.

    The lock of every store document the plan read is taken first (a dead one taken over), and held until the write
    and any rollback are over. Every text is written to a ``.tmp`` sibling created exclusively; then the current
    bytes of every file the plan read -- each model file the re-check read and each file of its source, or its
    absence -- are compared with the bytes the plan was computed from, and a difference refuses the run (*the file X
    changed while Apply ran; run it again*); then each staging file is renamed onto its target in
    :meth:`ApplyPlan.files`' order. On any failure every replaced path gets its recorded bytes back (a created one is
    removed), every ``.tmp`` is removed, and the original error is re-raised with a note naming each
    project-relative path the rollback could not restore.

    **What it does not reach.** A writer that ignores the store's locks, and every writer of a model file, can write
    between the comparison and the renames, and is overwritten; the requirement files the plan read are not
    compared, since it rewrites none of them; a target found in no file is stale, and a new file declaring it, or
    linking an approval's requirement to another element, saved after the re-check is not seen; and the rollback
    runs inside this process, so a run killed between two renames leaves the renames done so far, a ``.tmp`` or two,
    which git shows, and the store's locks, taken over once dead.

    Raises:
        StoreWriteRefusal: a store document's lock is held, nothing written.
        TraceApplyError: a file changed while Apply ran.

    Returns:
        The project-relative targets written, in the rename order.
    """
    files = plan.files()
    if not files:
        return []
    store = plan.project_root / LINKS_STORE_DIRECTORY
    if plan.locks:
        requirement_links.ensure_ignored(store)  # every store writer puts the folder's .gitignore back
    with requirement_links.held_locks(store, plan.locks):
        _stage_compare_rename(plan, files)
    return [planned.target for planned in files]


@dataclass(frozen=True)
class ApplyRun:
    """One Apply: its plan, its report in three forms, and the targets written.

    The report is rendered before the write, with its JSON form; its Markdown form is rendered before the write
    too when the run was asked for it (``--report PATH.md``), else ``None``.
    """

    plan: ApplyPlan
    dry_run: bool
    report: str
    document: dict[str, Any]
    written: tuple[str, ...]
    markdown: str | None


def _clock() -> datetime:
    """The run's own clock: local time with its UTC offset."""
    return datetime.now().astimezone()


# ---------------------------------------------------------------------------
# The links store's approvals as Apply's source
# ---------------------------------------------------------------------------


#: What a planned confirm of an approval means: the member moves to the requirement's current version.
VERSION_MOVED = "the requirement's version moved, the link stays"


class _Outcome(NamedTuple):
    """One approval's re-check: its outcome, why, the held member a confirm replaces, and whether it is marked."""

    outcome: str
    reason: str | None = None
    replaced: str | None = None
    unmarked: bool = False


class _Source(NamedTuple):
    """One approvals file as read, and its document's store entries by requirement id, its proposals file's too.

    A proposals file that is absent or cannot be read names no proposal.
    """

    stored: requirement_links.Stored[requirement_links.ApprovalsFile]
    entries: dict[str, requirement_links.StoredRequirement]


def _source(
    project: SwcraftProject, stem: str, stored: requirement_links.Stored[requirement_links.ApprovalsFile]
) -> _Source:
    """The source *stored*, the document *stem*'s approvals file, makes beside its proposals file.

    The proposals file is read strictly without its lock, a rename puts it in place whole, and it is not among the
    files the staged write compares: an agent at work never refuses a Write.
    """
    try:
        proposals = requirement_links.read_proposals(project, stem)
    except requirement_links.StoreFileError:
        proposals = None
    content = None if proposals is None else proposals.content
    return _Source(stored, requirement_links.stored_requirements(content, stored.content))


def linked_elsewhere(identifier: str, elements: Sequence[TargetAddress]) -> str:
    """The stale reason of an approval whose requirement the model links to *elements*, none its own.

    ``PL-3 is linked in the model to SWC 'Pump'``, the elements joined by commas and a last ``and``.
    """
    words = [element_words(element) for element in elements]
    named = words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"
    return f"{identifier} is linked in the model to {named}"


def _blocking(context: ApplyContext, source: _Source, requirement: Requirement) -> tuple[TargetAddress, ...]:
    """The model links of *requirement* that are not its own (:func:`~requirement_links.requirement_slots`)."""
    identifier = requirement.id
    entries = source.entries.get(identifier, requirement_links.StoredRequirement())
    fingerprint = requirement_links.link_fingerprint(requirement)
    linked = context.files.linked_elements(identifier)
    return requirement_links.requirement_slots(entries, fingerprint, context.held, linked).blocking


def _approval_outcome(
    context: ApplyContext, approval: requirement_links.Approval, source: _Source, address: TargetAddress
) -> _Outcome:
    """The re-check of one approval of *source*, in its order.

    A stale cause that may pass -- a requirement or an element absent or declared twice, or a model link of the
    requirement that is not its own -- is left unmarked, so a later Apply checks the approval again; a stub
    requirement, a moved document, a changed requirement, a composition and an external stub are marked.
    """
    identifier = approval.requirement
    document = source.stored.content.document
    requirement = held_requirement(context, identifier)
    if isinstance(requirement, str):
        return _Outcome(STALE, requirement, unmarked=True)
    if requirement.stub:
        return _Outcome(STALE, f"{identifier} is a stub requirement, which is never linked")
    if document_of(requirement) != document:
        return _Outcome(STALE, f"{identifier} moved to another document since you approved it")
    if requirement_links.link_fingerprint(requirement) != approval.fingerprint:
        return _Outcome(STALE, changed_since(requirement, approval.version, "changed since you approved it"))
    if address.kind in NEVER_LINKED_KINDS:
        return _Outcome(STALE, NEVER_LINKED)
    match = resolved_match(context, address)
    if isinstance(match, str):
        return _Outcome(STALE, match, unmarked=True)
    if is_stub(match):
        return _Outcome(STALE, "an external stub is never linked")
    linked = held_link(match, identifier)
    if linked is None:
        blocking = _blocking(context, source, requirement)
        if blocking:
            # Writing it would add a link beside one the store does not own (one that came through git, say, or one
            # a person moved away); the approval waits unmarked until that link goes.
            return _Outcome(STALE, linked_elsewhere(identifier, blocking), unmarked=True)
        return _Outcome(PLANNED)
    if linked == member_text(identifier, requirement.version):
        return _Outcome(ALREADY_DONE, f"already linked as {linked}")
    # The person approved the requirement as it reads now; the link names another version of it.
    return _Outcome(PLANNED, VERSION_MOVED, replaced=linked)


def _approval_item(context: ApplyContext, source: _Source, index: int) -> Item | None:
    """The item the approval *index* of *source* makes, or ``None`` for an approval of *no element* or one stale."""
    stored = source.stored
    approval = stored.content.approvals[index]
    if approval.target is None or approval.stale is not None:
        return None
    identifier = approval.requirement
    address = approval.target.target()
    base: dict[str, Any] = {
        "requirement": identifier,
        "target": address,
        "pointer": pointer("approvals", index),
        "file": stored.file,
    }
    if approval.applied is not None:
        found = context.files.matches(address)
        if len(found) == 1 and held_link(found[0], identifier) is not None:
            return Item(version=approval.version, decision=ACCEPT, outcome=ALREADY_DONE, reason=APPLIED_EARLIER, **base)
    checked = _approval_outcome(context, approval, source, address)
    current = current_version(context, identifier, approval.version)
    return Item(
        version=current,
        decision=ACCEPT if checked.replaced is None else CONFIRM,
        outcome=checked.outcome,
        reason=checked.reason,
        member=member_text(identifier, current) if checked.outcome == PLANNED else None,
        replaced=checked.replaced,
        unmarked=checked.unmarked,
        **base,
    )


def _marked(approval: requirement_links.Approval, item: Item | None) -> requirement_links.Approval:
    """*approval* with the mark *item* gives it: ``stale: <reason>`` or ``applied: true``; unchanged without one."""
    if item is None or not item.marked:
        return approval
    return approval.model_copy(update={"applied": None, "stale": None, **item.mark})


def _marked_file(
    project_root: Path, stored: requirement_links.Stored[requirement_links.ApprovalsFile], items: Sequence[Item]
) -> PlannedText | None:
    """The approvals file *stored* with this run's marks, or ``None`` when no mark moves an approval.

    A file whose approvals the marks leave as they were is not rewritten, whatever its bytes' form.
    """
    by_pointer = {item.pointer: item for item in items if item.file == stored.file}
    approvals = [
        _marked(approval, by_pointer.get(pointer("approvals", index)))
        for index, approval in enumerate(stored.content.approvals)
    ]
    if approvals == stored.content.approvals:
        return None
    data = requirement_links.approvals_bytes(stored.content.model_copy(update={"approvals": approvals}))
    return PlannedText(stored.file, project_root / stored.file, stored.data, data.decode("utf-8"))


def plan_links_apply(project: SwcraftProject) -> ApplyPlan:
    """Decide everything one ``swcraft links apply`` would write; write nothing.

    Every ``*.approvals.json`` of the store, in the stem order, is one source of one plan: the model is read, two
    documents with one stem are refused, each approvals file is read strictly and each approval re-checked, every
    planned text is built and read back, and the digest is computed over the model files and the marks. An absent
    store, or one without an approvals file, plans nothing.

    Raises:
        StemCollisionError: two documents of the model have one stem.
        StoreFileError: an approvals file is malformed or cannot be read, naming it.
        TraceApplyError: a planned text does not read back.
    """
    project_root = Path(project.resolved_project_root)
    context = read_context(Path(project.resolved_model_root), current_registry())
    requirement_links.model_stems(context.state)  # raises StemCollisionError: the store could not tell them apart
    read_files = {
        stem: requirement_links.read_approvals(project, stem)
        for stem in requirement_links.store_stems(project, requirement_links.APPROVALS_SUFFIX)
    }
    stored = {stem: read for stem, read in read_files.items() if read is not None}
    items: list[Item] = []
    for stem, read in stored.items():
        source = _source(project, stem, read)
        for index in range(len(read.content.approvals)):
            item = _approval_item(context, source, index)
            if item is not None:
                items.append(item)
    settled = settle(context, items, project_root)
    marks = [{"file": item.file, "pointer": item.pointer, **item.mark} for item in settled.items if item.marked]
    store_files = tuple(
        planned for planned in (_marked_file(project_root, read, settled.items) for read in stored.values()) if planned
    )
    return ApplyPlan(
        project_root=project_root,
        consulted=settled.consulted,
        watched=tuple((read.file, project_root / read.file, read.data) for read in stored.values()),
        items=settled.items,
        model_files=settled.model_files,
        store_files=store_files,
        raised_levels=settled.raised_levels,
        digest=canonical_digest({"files": file_operations(settled.model_files), "marks": marks}),
        locks=tuple((stem, read.file) for stem, read in stored.items()),
    )


def run_links_apply(
    project: SwcraftProject,
    *,
    dry_run: bool,
    expect_plan: str | None = None,
    now: datetime | None = None,
    markdown: bool = False,
) -> ApplyRun:
    """``swcraft links apply``: :func:`plan_links_apply`, render, check ``--expect-plan``, and write unless *dry_run*.

    The report is rendered **before** the write and handed back for the caller to print **after** it, so a
    rolled-back run prints no report of a change that did not happen. *markdown* asks for the Markdown form as well
    (``--report PATH.md``), rendered before the write too; without it :attr:`ApplyRun.markdown` is ``None``. *now*
    is the time the Markdown form names, read only with *markdown*; ``None`` reads the run's own clock once, as the
    run starts.

    Raises:
        StemCollisionError: two documents of the model have one stem.
        StoreFileError: an approvals file is malformed or cannot be read.
        StoreWriteRefusal: a store document's lock is held.
        TraceApplyError: a planned text that does not read back, a moved plan, or a file changed while Apply ran.
        OSError: a failed write, rolled back (its note names what was not restored).
    """
    when = (now if now is not None else _clock()) if markdown else None
    plan = plan_links_apply(project)
    report = render_report(plan, dry_run=dry_run)
    markdown_text = None if when is None else render_report_markdown(plan, dry_run=dry_run, now=when)
    document = report_document(plan, dry_run=dry_run)
    if expect_plan is not None and expect_plan != plan.digest:
        raise TraceApplyError("the plan changed since the dry run; run the dry run again")
    written: list[str] = [] if dry_run else apply_plan(plan)
    return ApplyRun(plan, dry_run, report, document, tuple(written), markdown_text)
