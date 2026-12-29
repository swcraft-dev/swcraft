"""The requirements import: one interchange file compared by id with the model's external requirements.

:func:`plan_requirements_import` decides everything first (reads the model, compares, versions and validates every
requirement the run would write, allocates every new file) and returns an :class:`ImportPlan`, or raises one
:class:`RequirementsImportRefusal` before anything is written, naming every problem of the first stage that finds any
(an architecture id or an id two files declare first, then the storage and read-back problems). :func:`render_report`
turns the plan into the report, and :func:`apply_requirements_import` writes it, all or nothing, the changed answers
(:func:`manifest_write`) included. :func:`summary` is the dry run's JSON summary, :attr:`ImportPlan.digest` what
``--expect-plan`` compares, :func:`render_questions` the report of a run an open question or a clash refused.

- A need is compared **by id**; only ``source: external`` requirements are touched. Refused: an incoming or removed id
  an architecture requirement holds, one two files declare the run would change, an incoming one another source holds.
- A delivery is a **complete set of its source**, the ``import_source`` every requirement it writes holds: one of
  that source it does not import is removed by a status answered *removes* unless another source or none derives from
  it, else becomes a stub at ``+1`` while a surviving ``derived_from`` names it, and is removed otherwise. A stub is
  no source's, named in its description by every requirement naming it, and stays while a ``derived_from`` or
  ``satisfies`` names it, whatever its status. One of no source (or of a key the block lacks) is never removed, and
  is taken over by the source that delivers it.
- SWCraft numbers the versions: ``1`` for a new requirement, ``+1`` when ``title``, ``description``, ``asil``, the
  team's type (``delivered``'s ``type``) or the set of ``derived_from`` parents changes, not when a parent's version
  alone moves; ``document``, ``baseline``, ``revision``, ``import_source`` and every other ``delivered`` key are
  overwritten (an absent one clears) without a bump, and a field the answers do not keep changes nothing. A new id
  is written above the highest ``@N`` a link the run leaves names for it, but no ``@N`` an unchanged need's link names.
- A parent is written at its version after the import, which a link of another source or of none naming its version
  before follows, unbumped; one found nowhere becomes a stub at version 1; a link to a removed id is reported dangling.

Not reached: it runs no ``check-model``, writes no audit record, detects no hand edit and never reads an element-form
link (``hardware:Core0``) as a requirement. An architecture requirement's links and ``satisfies`` keep their ``@N``.
Of an id two files declare, the first file decides. The read-back proves only that a written text loads as built.
"""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
import os
import re
import shlex
import stat
import sys
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import yaml
from pydantic import ValidationError

from swcraft_tools.exclusive_create import create_unique_sibling
from swcraft_tools.markdown_cells import heading_text, paragraph_start
from swcraft_tools.model_registry import ModelRegistry, StorageRecord, current_registry, path_refusal
from swcraft_tools.model_state import (
    PlannedStorage,
    StorageNameRefusal,
    scan_layer,
)
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.reader import read_layer
from swcraft_tools.requirements_answers import (
    BLOCK_KEY,
    DRAFT_ANSWERS,
    FIELD_QUESTIONS,
    NOT_SET,
    REMOVES,
    STATUS_ANSWERS,
    TYPE_ANSWERS,
    block_replaced,
    flow_scalar,
    read_manifest_text,
)
from swcraft_tools.requirements_interchange import (
    KEY_FATES,
    InterchangeError,
    KeyJudge,
    KeyRow,
    Need,
    SelectedNeeds,
    SkippedNeed,
    is_empty,
    meaning_of,
)
from swcraft_tools.requirements_sources import (
    AS_SOURCE,
    NEW_SOURCE,
    PROJECT_KEY,
    RequirementFile,
    RequirementsLayer,
    read_requirements_layer,
)
from swcraft_tools.requirements_survey import CONSEQUENCES
from swcraft_tools.safety import ASIL_LEVELS, ASIL_VALUES
from swcraft_tools.schema import Requirement, SWComponent
from swcraft_tools.sphinx_needs_format import SPHINX_NEEDS
from swcraft_tools.trace import (
    LINKABLE_LABELS,
    LINKABLE_LAYERS,
    LinkedElement,
    element_link_sites,
    is_element_form,
    link_site_where,
    link_sites,
    parse_link,
)
from swcraft_tools.trace_terms import is_reported_term, numbers, words
from swcraft_tools.writer.elements import element_to_dict
from swcraft_tools.yaml_load import load_yaml_document
from swcraft_tools.yaml_text_edit import same_value

#: The layer every file this import writes or removes belongs to.
_LAYER = "requirements"

#: The team's type: the key of ``delivered`` whose change raises the version.
_TYPE_KEY = SPHINX_NEEDS.identity_keys.type

#: How a comparison names a ``delivered`` key, and the team's type among them.
_DELIVERED = "delivered.{key}"
_DELIVERED_TYPE = _DELIVERED.format(key=_TYPE_KEY)

#: The header's line when no status value is answered *removes*.
NO_REMOVAL_LINE = f"Removed by status: none, since no status value is answered '{REMOVES}'."

#: The title of the section listing every key of the needs file and what becomes of it.
KEYS_SECTION = "Keys of the needs file"

#: The start of the key table's one line for every key Sphinx-Needs writes that the import does not keep.
NOT_KEPT_LINE = "Written by Sphinx-Needs, not kept"

#: The start of the key table's one line for every field of the team's that no answer names and a read need fills.
NOT_NAMED_LINE = "Named by no answer, not kept"

#: The start of the key table's one line for every field of the team's that no answer names and no read need fills.
EMPTY_LINE = "Empty in every need, not kept"

#: The start of the key table's one line for every field the ``context`` answer keeps that no read need holds.
NOT_HELD_LINE = "Kept by the context answer, held by no need"

#: The title of the section stating what each field question answered *none* means.
NONE_SECTION = "Answered with no field"

#: The group of the fields of the team's that no answer names and no read need fills: one line beside the build's.
_EMPTY = "empty"

#: The groups the key table lists on one line each, with that line's start and the noun it counts.
_ONE_LINE_FATES = {
    "not kept": (NOT_NAMED_LINE, "field"),
    "built": (NOT_KEPT_LINE, "key"),
    _EMPTY: (EMPTY_LINE, "field"),
}

#: The order of the key table's groups: the fates, the empty fields right after the build's keys.
_LINE_ORDER = tuple(group for fate in KEY_FATES for group in ((fate, _EMPTY) if fate == "built" else (fate,)))

#: The start of the dry run's line naming the plan's digest, which ``--expect-plan`` takes.
PLAN_LINE = "Plan: "

#: The title of the report of an import refused while the needs were read.
REFUSED_TITLE = "Requirements import: refused"

#: The reasons a held external requirement leaves the model or becomes a stub, in the report's words.
ABSENT_REASON = "absent from this delivery"
STATUS_REASON = "status '{status}'"
SKIPPED_TYPE_REASON = "type '{type}' not imported"
STUB_NOT_NAMED_REASON = "stub no longer named"

#: The report's section of the ids the file removes by their status that stay stubs, because something names them.
KEPT_AS_STUB_SECTION = "Kept as a stub"

#: The report's section of the links of other sources and of none that follow their parent's new version.
LINKS_UPDATED_SECTION = "Links updated in other sources"

#: What the report says of a new id written above 1 because a link in the model still names it.
RETURNING_NOTE = "links from before its removal stay unconfirmed"

#: A stub's description, the parent's children sorted and joined by ", ".
STUB_DESCRIPTION = "Placeholder - named as a parent by {children}, not in the import."

#: The refusal of a run that has no delivery version to record: no ``--baseline`` and an empty
#: ``current_version``. Every delivery records its version, so a run without one writes nothing.
NO_DELIVERY_VERSION = (
    "the delivery records its version: pass --baseline (the requirements team's commit or baseline); "
    "the file's current_version is empty"
)


class RequirementsImportRefusal(ValueError):
    """The import refused whole: every problem found, each naming the id or the file it is about."""

    def __init__(self, problems: Iterable[str]) -> None:
        self.problems = tuple(problems)
        super().__init__(
            "the requirements import is refused and nothing was written:\n"
            + "\n".join(f"  {problem}" for problem in self.problems)
        )


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------


class DeliveryVersion(NamedTuple):
    """The delivery's version the run records in every requirement the delivery holds, and its origin.

    ``given`` is ``True`` for a value given with ``--baseline``, which wins over
    the file, and ``False`` for the file's own ``current_version``.
    """

    text: str
    given: bool


#: The delivery version of a plan made before its version is known (the summary of a file with none): each
#: requirement it rewrites keeps the baseline it holds, a new one gets none, and the plan has no digest.
NO_VERSION = DeliveryVersion("", given=False)


def delivery_version(selected: SelectedNeeds, given: str | None = None) -> DeliveryVersion | None:
    """The delivery's version: *given* (``--baseline``), else the file's version, else ``None``."""
    if given is not None:
        return DeliveryVersion(given, given=True)
    if selected.baseline is not None:
        return DeliveryVersion(selected.baseline, given=False)
    return None


class PlannedFile(NamedTuple):
    """One file the apply writes: its model-root-relative POSIX target and its whole text."""

    target: str
    text: str


class Changed(NamedTuple):
    """A requirement whose compared fields or parent set moved: ``old`` -> ``new``, the fields named.

    ``detail`` is what moved, one report line each (:func:`_change_detail`);
    a replaced stub has none.
    """

    id: str
    old: int
    new: int
    fields: tuple[str, ...]
    detail: tuple[str, ...] = ()


class Stub(NamedTuple):
    """A stub this run creates, its version, and the children naming it."""

    id: str
    version: int
    children: tuple[str, ...]


class Removed(NamedTuple):
    """A requirement this run removes: its id, its last version, and why, in the report's words."""

    id: str
    version: int
    reason: str


class ManifestWrite(NamedTuple):
    """The manifest the apply rewrites with the answers it stores: its path, its whole text, and whether a link.

    ``recognised_by`` is the project a known source is recognised by from now on, ``None`` when it records the same.
    Every message names it by its file name.
    """

    path: Path
    text: str
    link: bool
    recognised_by: str | None = None


class SourceCounts(NamedTuple):
    """What a run does with the model's requirements of other sources and of none."""

    #: Held requirements of no source the file delivers, now its source's.
    taken_over: int = 0
    #: Held requirements of no source the file does not deliver: they stay as they are.
    without_source: int = 0
    #: Needs of a type not imported or removed by their status whose id another source holds: left alone.
    left_out_shared: int = 0
    #: Each ``import_source`` key naming no source of the block, with how many requirements hold it, by key.
    orphans: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class ImportPlan:
    """Everything one import would do, decided; nothing written.

    ``writes`` and ``removals`` are what the apply touches, in plan order (every
    new file in the file's need order, then the stubs). The other fields are the
    report's sections, each in the order :func:`render_report` prints it.
    """

    model_root: Path
    #: ``None`` for a plan made with :data:`NO_VERSION`.
    baseline: DeliveryVersion | None
    #: The type of each need of a type answered *not imported*, in file order: the header's *Not imported*.
    skipped_types: tuple[str, ...]
    #: Whether a status value is answered *removes*; else the header says that none does.
    removes_by_status: bool
    writes: tuple[PlannedFile, ...]
    removals: tuple[str, ...]
    added: tuple[tuple[str, int], ...]
    stubs: tuple[Stub, ...]
    changed: tuple[Changed, ...]
    removed: tuple[Removed, ...]
    #: ``(id, status)`` of each need removed by its status that the model does not hold, in file order.
    removed_by_status_not_in_model: tuple[tuple[str, str], ...]
    source_updated: tuple[tuple[str, tuple[str, ...]], ...]
    parent_versions_updated: tuple[tuple[str, tuple[str, ...]], ...]
    links_needing_confirmation: tuple[str, ...]
    links_confirmed: tuple[str, ...]
    links_dangling: tuple[str, ...]
    #: Every key of the needs read, with what becomes of it: the report's last section.
    keys: tuple[KeyRow, ...] = ()
    #: The key of the delivery's source and the answers in effect for it.
    source: str = ""
    answers: SourceAnswers = dataclasses.field(default_factory=SourceAnswers)
    #: Each field the ``context`` answer keeps that no read need holds, in the answer's order.
    absent_context: tuple[str, ...] = ()
    #: How many requirements of the model, before the run, hold this source's key in ``import_source``.
    held_from_source: int = 0
    #: What the ``--expect-plan`` check compares; ``None`` for a plan with no delivery version.
    digest: str | None = None
    #: The text the run writes, or would write, for the need the caller asked to see.
    example_text: str | None = None
    #: The manifest the apply rewrites with the stored answers; ``None`` when they do not change.
    manifest: ManifestWrite | None = None
    #: ``(id, what names it)`` of each id the file removes by its status that stays a stub, in the plan's order.
    kept_as_stub: tuple[tuple[str, tuple[str, ...]], ...] = ()
    #: What the run does with the requirements of other sources and of none.
    sources: SourceCounts = SourceCounts()
    #: ``(id, ((before, after), ...))`` of each held requirement of another source or of none whose links follow
    #: their parents' versions: the members rewritten.
    links_updated: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()
    #: Each held stub the run keeps whose description it rewrites, named by every surviving requirement naming it.
    stubs_described: tuple[Stub, ...] = ()

    @property
    def changes_nothing(self) -> bool:
        """Whether the run writes and removes no file, the manifest included."""
        return not self.writes and not self.removals and self.manifest is None


def _held_by_id(layer: RequirementsLayer) -> dict[str, list[RequirementFile]]:
    """``id -> the files declaring it``, in file order, from the layer read once."""
    held: dict[str, list[RequirementFile]] = {}
    for entry in layer.files:
        held.setdefault(entry.requirement.id, []).append(entry)
    return held


def _parent_members(requirement: Requirement) -> set[str]:
    """The model's ``derived_from`` as a set of members.

    A requirement reference reduces to its id (``SG-1``, ``SG-1@3`` and ``SG-1@x`` are one parent);
    an element-form member stays as written.
    """
    return {value if is_element_form(value) else parse_link(value).id for value in requirement.derived_from}


def _serialize(requirement: Requirement) -> str:
    """The file text :func:`~swcraft_tools.writer.elements.write_element` writes for *requirement*."""
    return yaml.safe_dump(element_to_dict(requirement), default_flow_style=False, sort_keys=False)


def _read_back_problem(requirement: Requirement, text: str, *, need: bool) -> str | None:
    """Why *text* does not load back as *requirement*, naming the requirement and the field, or ``None``.

    Pydantic accepts a lone surrogate the dump escapes and the YAML reader
    refuses, so the import never writes a file the loader would refuse. The
    field is found by reading each key's dump on its own.
    """
    try:
        if Requirement.model_validate(load_yaml_document(text)) == requirement:
            return None
    except (yaml.YAMLError, ValidationError):
        pass
    what = f"need '{requirement.id}'" if need else f"stub '{requirement.id}'"
    for key, value in element_to_dict(requirement).items():
        try:
            if load_yaml_document(yaml.safe_dump({key: value}, default_flow_style=False)) == {key: value}:
                continue
        except yaml.YAMLError:
            pass
        # SWCraft's field, never a need key: the key it was read from may be one of the team's own.
        field = f"SWCraft's field '{key}'" if need else f"'{key}'"
        return f"{what}: {field} holds text the model's YAML reader cannot read back (a lone surrogate?)"
    return f"{what}: its file would not read back as the requirement it was built from"


def _requirement_from_need(
    need: Need, *, version: int, derived_from: list[str], baseline: str | None, source: str
) -> Requirement:
    """The requirement *need* becomes at *version*, its parents *derived_from* and its delivery *baseline*."""
    return Requirement.model_validate(
        {
            "id": need.id,
            "title": need.title,
            "description": need.description,
            "version": version,
            "source": "external",
            "derived_from": derived_from,
            "asil": need.asil,
            "document": need.document,
            "baseline": baseline,
            "revision": need.revision,
            "delivered": dict(need.delivered),
            "import_source": source,
        }
    )


def _compared(requirement: Requirement) -> dict[str, object]:
    """The compared fields by name, in ``model_fields`` order: a change of one is ``+1``."""
    return {
        "title": requirement.title,
        "description": requirement.description,
        _DELIVERED_TYPE: requirement.delivered.get(_TYPE_KEY),
        "asil": requirement.asil,
    }


def _provenance(requirement: Requirement) -> dict[str, object]:
    """The fields by name whose change is written without a bump, a ``delivered`` key as ``delivered.<key>``."""
    fields: dict[str, object] = {
        "document": requirement.document,
        "baseline": requirement.baseline,
        "revision": requirement.revision,
        "req_type": requirement.req_type,
        "import_source": requirement.import_source,
    }
    fields.update((_DELIVERED.format(key=key), value) for key, value in requirement.delivered.items())
    return fields


def _moved_compared(held: Requirement, candidate: Requirement) -> list[str]:
    """The compared fields that moved, the parent set among them: a non-empty list is ``+1``."""
    old, new = _compared(held), _compared(candidate)
    # A type first filled in, on a requirement of this source imported before the team's type was kept, is no
    # change; a requirement taken over from no source without one is compared like any other text it never held.
    first_type = old[_DELIVERED_TYPE] is None and held.import_source == candidate.import_source
    compared = [
        name for name in old if not same_value(old[name], new[name]) and not (name == _DELIVERED_TYPE and first_type)
    ]
    if "asil" in compared and candidate.asil is None:
        compared[compared.index("asil")] = "ASIL cleared"
    if _parent_members(held) != _parent_members(candidate):
        compared.append("derived_from")
    return compared


def _moved_provenance(held: Requirement, candidate: Requirement) -> list[str]:
    """The provenance fields that moved: written without a bump."""
    old, new = _provenance(held), _provenance(candidate)
    # Type-strict: a value delivered as ``1`` and then as ``true`` has moved, though Python holds them equal.
    moved = [name for name in dict.fromkeys([*old, *new]) if not same_value(old.get(name), new.get(name))]
    # The type's change is compared, so only its first filling-in is listed here.
    return [name for name in moved if name != _DELIVERED_TYPE or old.get(name) is None]


def _term_key(term: str) -> tuple[str, str]:
    """The order a report lists terms and parents in: case-folded, then exact."""
    return (term.casefold(), term)


def _numbers_moved(old: list[str], new: list[str]) -> list[str]:
    """The numbers of two texts compared as sequences, one piece per run that differs."""
    pieces: list[str] = []
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for operation, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        before, after = old[old_start:old_end], new[new_start:new_end]
        if operation == "replace" and len(before) == len(after):
            pieces.append(", ".join(f"{a} → {b}" for a, b in zip(before, after, strict=True)))
        elif operation == "replace":
            pieces.append(f"{', '.join(before)} → {', '.join(after)}")
        elif operation == "delete":
            pieces.append(f"removed {', '.join(before)}")
        elif operation == "insert":
            pieces.append(f"added {', '.join(after)}")
    return pieces


def _digit_words(found: list[str]) -> Counter[str]:
    """The digit words of the numbers *found*, counted: ``-40`` and ``1.5`` give ``40``, and ``1`` and ``5``."""
    return Counter(digits for number in found for digits in re.findall(r"\d+", number))


def _text_detail(held: Requirement, candidate: Requirement) -> str | None:
    """The ``text:`` line: the numbers and the words that moved between the two texts, title first."""
    old_text, new_text = f"{held.title}\n{held.description}", f"{candidate.title}\n{candidate.description}"
    if old_text == new_text:
        return None
    parts: list[str] = []
    old_numbers, new_numbers = numbers(old_text), numbers(new_text)
    moved = _numbers_moved(old_numbers, new_numbers)
    if moved:
        parts.append(f"numbers {'; '.join(moved)}")
    # A digit word inside a number the number rule read is dropped once per occurrence, so a number is
    # reported under *numbers* and not twice; any other (the ``600`` of ``SR600``) stays a word.
    old_words = Counter(words(old_text)) - _digit_words(old_numbers)
    new_words = Counter(words(new_text)) - _digit_words(new_numbers)
    if added := sorted(filter(is_reported_term, new_words - old_words), key=_term_key):
        parts.append(f"terms added: {', '.join(added)}")
    if removed := sorted(filter(is_reported_term, old_words - new_words), key=_term_key):
        parts.append(f"terms removed: {', '.join(removed)}")
    if not parts:
        return (
            "text: wording only (the same terms and numbers; order, case, spacing, punctuation or common words changed)"
        )
    return f"text: {'; '.join(parts)}"


def _change_detail(held: Requirement, candidate: Requirement) -> tuple[str, ...]:
    """What moved in a changed requirement, one report line each: text, type, level, parents, each if moved."""
    lines: list[str] = []
    if (text := _text_detail(held, candidate)) is not None:
        lines.append(text)
    old_type, new_type = held.delivered.get(_TYPE_KEY), candidate.delivered.get(_TYPE_KEY)
    if old_type is not None and old_type != new_type:
        lines.append(f"type: {old_type} → {new_type}")
    if held.asil != candidate.asil:
        if held.asil is None:
            lines.append(f"ASIL set: {candidate.asil}")
        elif candidate.asil is None:
            lines.append(f"ASIL cleared (was {held.asil})")
        else:
            lines.append(f"ASIL: {held.asil} → {candidate.asil}")
    old_parents, new_parents = _parent_members(held), _parent_members(candidate)
    parents: list[str] = []
    if added := sorted(new_parents - old_parents, key=_term_key):
        parents.append(f"added: {', '.join(added)}")
    if removed := sorted(old_parents - new_parents, key=_term_key):
        parents.append(f"removed: {', '.join(removed)}")
    if parents:
        lines.append(f"parents {'; '.join(parents)}")
    return tuple(lines)


class _CompleteSet(NamedTuple):
    """Step 4's outcome: what the run does to the held requirements of the file's source it leaves out, and stubs."""

    #: Each id the run removes -> its reason: the status removals in file order, then the model's order.
    removed: dict[str, str]
    #: Each non-stub id the run turns into a stub -> its reason and the surviving requirements naming it.
    stubbed: dict[str, tuple[str, tuple[str, ...]]]
    #: Each id the file removes by its status that stays a stub -> what names it: the report's *Kept as a stub*.
    kept_as_stub: dict[str, tuple[str, ...]]
    #: Each id a surviving requirement's ``derived_from`` names -> who names it: every stub's children.
    children: dict[str, set[str]]


def _owner(requirement: Requirement, delivery: _Delivery) -> str | None:
    """The key of the source a held requirement belongs to, or ``None``.

    ``None`` for a stub, an architecture requirement, one without a source, and one whose ``import_source`` names
    no source of the block before the run but the file's own.
    """
    key = requirement.import_source
    if requirement.source != "external" or requirement.stub or key is None:
        return None
    return key if key == delivery.source or key in delivery.known else None


def _referrers(
    held: dict[str, list[RequirementFile]], delivery: _Delivery
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Each id the surviving requirements' ``derived_from`` names -> who names it; then the part outside the file.

    The survivors are the delivery's needs, the architecture requirements and every held external requirement of
    another source or of none that the file does not deliver; the second map counts only the last two.
    """
    imported = {need.id for need in delivery.incoming}
    named_by: dict[str, set[str]] = {}
    outside: dict[str, set[str]] = {}
    for need in delivery.incoming:
        for parent in need.derived_from:
            named_by.setdefault(parent, set()).add(need.id)
    for requirement_id, files in held.items():
        for entry in files:
            requirement = entry.requirement
            external = requirement.source == "external"
            if requirement.stub or (
                external and (requirement_id in imported or _owner(requirement, delivery) == delivery.source)
            ):
                continue
            for parent in _parent_members(requirement):
                if not is_element_form(parent):
                    named_by.setdefault(parent, set()).add(requirement_id)
                    if external:
                        outside.setdefault(parent, set()).add(requirement_id)
    return named_by, outside


def _complete_set(
    held: dict[str, list[RequirementFile]], delivery: _Delivery, satisfied: dict[str, set[str]]
) -> _CompleteSet:
    """Step 4: the complete set's four cases, decided once against the requirements that survive the run.

    Cases 1 to 3 judge the held non-stub requirements of the file's source alone (:func:`_referrers` names the
    survivors); a status removal another source or a requirement without one names becomes a stub. Case 4 judges
    every held stub, against the survivors and every element (``satisfies``, in *satisfied*): a status alone no
    longer removes a stub something names. Only the first file of an id decides its case.
    """
    named_by, outside = _referrers(held, delivery)
    imported = {need.id for need in delivery.incoming}

    def candidate(requirement_id: str) -> Requirement | None:
        files = held.get(requirement_id)
        if requirement_id in imported or not files or _owner(files[0].requirement, delivery) != delivery.source:
            return None
        return files[0].requirement

    complete = _CompleteSet({}, {}, {}, named_by)
    for requirement_id, status in delivery.status_of.items():  # case 1, in file order
        if candidate(requirement_id) is None:
            continue
        if requirement_id in outside:
            complete.stubbed[requirement_id] = (
                STATUS_REASON.format(status=status),
                tuple(sorted(named_by[requirement_id])),
            )
            complete.kept_as_stub[requirement_id] = tuple(sorted(outside[requirement_id]))
        else:
            complete.removed[requirement_id] = STATUS_REASON.format(status=status)
    for requirement_id in held:  # cases 2 and 3
        requirement = candidate(requirement_id)
        if requirement is None or requirement_id in delivery.status_of:
            continue
        skipped = delivery.skipped_type.get(requirement_id)
        reason = ABSENT_REASON if skipped is None else SKIPPED_TYPE_REASON.format(type=skipped)
        if requirement_id in named_by:
            complete.stubbed[requirement_id] = (reason, tuple(sorted(named_by[requirement_id])))
        else:
            complete.removed[requirement_id] = reason
    referrers = {requirement_id: set(names) for requirement_id, names in named_by.items()}
    for requirement_id, names in satisfied.items():
        referrers.setdefault(requirement_id, set()).update(names)
    _judge_stubs(held, delivery, referrers, complete)
    return complete


def _judge_stubs(
    held: dict[str, list[RequirementFile]], delivery: _Delivery, referrers: dict[str, set[str]], complete: _CompleteSet
) -> None:
    """Case 4: a held stub the delivery does not fill stays while anything names it, else it is removed."""
    imported = {need.id for need in delivery.incoming}
    for requirement_id, files in held.items():
        stub = files[0].requirement
        if requirement_id in imported or stub.source != "external" or not stub.stub:
            continue
        status = delivery.status_of.get(requirement_id)
        if requirement_id in referrers:
            if status is not None:
                complete.kept_as_stub[requirement_id] = tuple(sorted(referrers[requirement_id]))
        else:
            complete.removed[requirement_id] = (
                STUB_NOT_NAMED_REASON if status is None else STATUS_REASON.format(status=status)
            )


def _stub_requirement(requirement_id: str, children: Iterable[str], *, version: int) -> Requirement:
    """A stub of *requirement_id* at *version*, its description naming *children*, sorted, each once."""
    return Requirement.model_validate(
        {
            "id": requirement_id,
            "title": requirement_id,
            "description": STUB_DESCRIPTION.format(children=", ".join(sorted(set(children)))),
            "version": version,
            "source": "external",
            "stub": True,
        }
    )


#: The most digits a version this import writes may have: CPython's smallest settable limit on an
#: integer's decimal digits, so the text reads back under any ``PYTHONINTMAXSTRDIGITS``. A new id
#: above a larger ``@N`` a link names is refused.
_VERSION_DIGITS = sys.int_info.str_digits_check_threshold


def _named_versions(sites: Iterable[tuple[str, str]]) -> dict[str, int]:
    """The highest ``@N`` each requirement id is named at by *sites*; an element-form or bare member names none."""
    named: dict[str, int] = {}
    for _, value in sites:
        if is_element_form(value):
            continue
        link = parse_link(value)
        if link.version is not None:
            named[link.id] = max(link.version, named.get(link.id, 0))
    return named


class _Versions(NamedTuple):
    """Step 6's outcome: every version the plan writes or compares, worked out once."""

    #: Each incoming need's own version, from its compared fields alone.
    own: dict[str, int]
    #: The compared fields that moved, per incoming need held as a non-stub requirement.
    moved: dict[str, list[str]]
    #: Each parent found neither in the file nor in the model -> the needs naming it.
    stub_children: dict[str, list[str]]
    #: Every held id at its version before the import.
    before: dict[str, int]
    #: Every id the model holds after the import, at its version then.
    after: dict[str, int]

    def parent_member(self, parent: str) -> str:
        """*parent* as a ``derived_from`` member, at the version it names.

        Its version after the import, else its last (a parent this run removes), else bare (removed
        by status and never held: no version to name).
        """
        version = self.after.get(parent, self.before.get(parent))
        return parent if version is None else f"{parent}@{version}"


@dataclass(frozen=True)
class _Delivery:
    """What steps 6 and 7 read of the delivery: its needs, its removals by status, the model's copies, its version."""

    incoming: list[Need]
    #: Each id the file removes by status -> that status, in file order.
    status_of: dict[str, str]
    #: Each id of a need of a type answered *not imported* -> that type.
    skipped_type: dict[str, str]
    #: Each held requirement id -> its first file.
    held_one: dict[str, RequirementFile]
    #: ``None`` when the plan has no delivery version: a held requirement keeps its own.
    baseline: str | None
    #: The key of the delivery's source, written into every requirement written from the file.
    source: str
    #: The keys of the block's sources before the run: an ``import_source`` naming none belongs to no source.
    known: frozenset[str] = frozenset()

    def baseline_of(self, need_id: str) -> str | None:
        """The baseline the requirement *need_id* is written with: the delivery's, else the one it holds."""
        if self.baseline is not None:
            return self.baseline
        entry = self.held_one.get(need_id)
        return entry.requirement.baseline if entry is not None else None


def _versions(delivery: _Delivery, complete: _CompleteSet, named: dict[str, int]) -> _Versions:
    """Step 6: each incoming need's own version, then each parent at its post-import version.

    A new id -- a need the model does not hold, or a new stub -- is written at the
    first version above the highest ``@N`` *named* holds for it (or from 1) that no
    link of an incoming need the run would otherwise leave unwritten names it at; a
    requirement the run turns into a stub is raised by one.
    """
    own: dict[str, int] = {}
    # The compared fields read no version, baseline or parent version, so step 7 reuses this list.
    moved: dict[str, list[str]] = {}
    # The versions each id is named at by a held incoming need with no compared or provenance change.
    # A new id written at one would leave that link unwritten and read as confirmed against a text it
    # was not made against; skipping these versions makes the member differ, so the need is rewritten.
    kept_at: dict[str, set[int]] = {}
    for need in delivery.incoming:
        entry = delivery.held_one.get(need.id)
        if entry is None:
            continue  # a new id: its version is chosen below, once every kept link is known
        if entry.requirement.stub:
            own[need.id] = entry.requirement.version + 1
            continue
        probe = _requirement_from_need(
            need,
            version=entry.requirement.version,
            derived_from=list(need.derived_from),
            baseline=delivery.baseline_of(need.id),
            source=delivery.source,
        )
        moved[need.id] = _moved_compared(entry.requirement, probe)
        own[need.id] = entry.requirement.version + (1 if moved[need.id] else 0)
        if not moved[need.id] and not _moved_provenance(entry.requirement, probe):
            for value in entry.requirement.derived_from:
                link = None if is_element_form(value) else parse_link(value)
                if link is not None and link.version is not None:
                    kept_at.setdefault(link.id, set()).add(link.version)

    def first_free(requirement_id: str) -> int:
        version = named.get(requirement_id, 0) + 1
        while version in kept_at.get(requirement_id, ()):
            version += 1
        return version

    for need in delivery.incoming:
        if need.id not in delivery.held_one:
            own[need.id] = first_free(need.id)

    stub_children: dict[str, list[str]] = {}
    for need in delivery.incoming:
        for parent in need.derived_from:
            if parent not in own and parent not in delivery.held_one and parent not in delivery.status_of:
                stub_children.setdefault(parent, []).append(need.id)

    before: dict[str, int] = {
        requirement_id: entry.requirement.version for requirement_id, entry in delivery.held_one.items()
    }
    after: dict[str, int] = dict(before)
    after.update(own)
    after.update({parent: first_free(parent) for parent in stub_children})
    after.update({requirement_id: before[requirement_id] + 1 for requirement_id in complete.stubbed})
    for requirement_id in complete.removed:
        del after[requirement_id]
    return _Versions(own, moved, stub_children, before, after)


class _ReadModel(NamedTuple):
    """What step 1 reads of the model."""

    #: The model's requirements by id, with the files declaring each.
    held: dict[str, list[RequirementFile]]
    swcs: list[SWComponent]
    #: Every element of the other linkable layers, with its layer.
    elements: list[tuple[str, LinkedElement]]


def _read_model(requirements: RequirementsLayer, registry: ModelRegistry) -> _ReadModel:
    """Step 1: the model's requirements with their files (read once), its components, and the other linkable layers'."""
    root = requirements.root
    held = _held_by_id(requirements)
    swcs: list[SWComponent] = read_layer(str(root), LINKABLE_LAYERS["swc"], registry=registry)
    elements: list[tuple[str, LinkedElement]] = [
        (layer, element)
        for layer in LINKABLE_LAYERS.values()
        if layer != LINKABLE_LAYERS["swc"]
        for element in read_layer(str(root), layer, registry=registry)
    ]
    return _ReadModel(held, swcs, elements)


def _declaration_conflicts(selected: SelectedNeeds, held: dict[str, list[RequirementFile]]) -> list[str]:
    """Step 3: an id two files declare, or an architecture requirement holds, that the file names."""
    problems: list[str] = []
    for need in (entry for entry in selected.in_file_order if not isinstance(entry, SkippedNeed)):
        files = held.get(need.id, [])
        if len(files) > 1:
            problems.append(
                f"'{need.id}' is declared by {len(files)} files of the model "
                f"({', '.join(entry.target for entry in files)}): the import would update one and leave the other"
            )
        elif files and files[0].requirement.source == "architecture":
            problems.append(
                f"'{need.id}' is the id of an architecture requirement: the import changes only external "
                "requirements, and that requirement is left untouched"
            )
    return problems


def _complete_set_conflicts(
    held: dict[str, list[RequirementFile]], complete: _CompleteSet, status_of: dict[str, str]
) -> list[str]:
    """Step 4's refusals: an id two files declare that the complete set would remove or turn into a stub."""
    problems: list[str] = []
    for requirement_id in [*complete.removed, *complete.stubbed]:
        files = held[requirement_id]
        if requirement_id not in status_of and len(files) > 1:
            what = "remove one" if requirement_id in complete.removed else "turn one into a stub"
            problems.append(
                f"'{requirement_id}' is declared by {len(files)} files of the model "
                f"({', '.join(entry.target for entry in files)}): the import would {what} and leave the other"
            )
    return problems


def _source_conflicts(delivery: _Delivery) -> list[str]:
    """Step 3's refusal by source: an id the file would write that another source holds as a requirement."""
    problems: list[str] = []
    for need in delivery.incoming:
        entry = delivery.held_one.get(need.id)
        owner = None if entry is None else _owner(entry.requirement, delivery)
        if entry is not None and owner is not None and owner != delivery.source:
            problems.append(
                f"'{need.id}' belongs to the source '{owner}' ({entry.target}), and this file, of the source "
                f"'{delivery.source}', delivers it too: an id belongs to one source"
            )
    return problems


class _Followed(NamedTuple):
    """A held requirement of another source or of none whose links follow their parents' new versions."""

    entry: RequirementFile
    #: Each member the run rewrites, as ``(before, after)``, in ``derived_from`` order.
    moved: tuple[tuple[str, str], ...]


class _Described(NamedTuple):
    """A held stub the run keeps, described again: its file, the stub after the run, and its children, sorted."""

    target: str
    stub: Requirement
    children: tuple[str, ...]


class _Rewrites(NamedTuple):
    """What the run rewrites outside the file's own needs: the links that follow, and the stubs' descriptions."""

    #: Each held requirement of another source or of none whose links follow -> how.
    followed: dict[str, _Followed]
    #: Each held stub the run keeps whose description names other children now -> how.
    described: dict[str, _Described]


def _followed_members(requirement: Requirement, versions: _Versions) -> tuple[tuple[str, str], ...]:
    """Each ``derived_from`` member of *requirement* naming a held id at its version before the run, that moves."""
    moved: list[tuple[str, str]] = []
    for value in requirement.derived_from:
        link = None if is_element_form(value) else parse_link(value)
        if link is None or link.version is None or link.version != versions.before.get(link.id):
            continue
        after = versions.after.get(link.id)
        if after is not None and after != link.version:
            moved.append((value, f"{link.id}@{after}"))
    return tuple(moved)


def _rewrites(
    held: dict[str, list[RequirementFile]], delivery: _Delivery, complete: _CompleteSet, versions: _Versions
) -> _Rewrites:
    """Step 6's rewrites outside the file: the links of other sources and of none, and the stubs kept.

    A held external requirement the run neither writes from the file nor removes nor turns into a stub has every
    member naming a held id at its version before the run moved to its version after; an architecture requirement
    and ``satisfies`` are not rewritten. A held stub the file does not fill is described by every surviving
    requirement naming it, its version kept; one only ``satisfies`` names keeps its description.
    """
    imported = {need.id for need in delivery.incoming}
    rewrites = _Rewrites({}, {})
    for requirement_id, files in held.items():
        first = files[0].requirement
        if requirement_id in imported or requirement_id in complete.removed or requirement_id in complete.stubbed:
            continue
        if first.source == "external" and first.stub:
            children = tuple(sorted(complete.children.get(requirement_id, ())))
            description = STUB_DESCRIPTION.format(children=", ".join(children))
            if children and description != first.description:
                stub = first.model_copy(update={"description": description})
                rewrites.described[requirement_id] = _Described(files[0].target, stub, children)
            continue
        if first.source == "external" and (moved := _followed_members(first, versions)):
            rewrites.followed[requirement_id] = _Followed(files[0], moved)
    return rewrites


def _rewrite_conflicts(held: dict[str, list[RequirementFile]], rewrites: _Rewrites) -> list[str]:
    """Step 6's refusals: an id two files declare whose links or stub description the run would rewrite."""
    return [
        f"'{requirement_id}' is declared by {len(held[requirement_id])} files of the model "
        f"({', '.join(entry.target for entry in held[requirement_id])}): the import would rewrite one and leave "
        "the other"
        for requirement_id in [*rewrites.followed, *rewrites.described]
        if len(held[requirement_id]) > 1
    ]


def _satisfied(model: _ReadModel) -> dict[str, set[str]]:
    """Each requirement id an element's ``satisfies`` names -> the elements naming it, as the report names them."""
    satisfied: dict[str, set[str]] = {}
    for site, value in _link_sites(model.swcs, model.elements, {}, set()):
        if not is_element_form(value):
            satisfied.setdefault(parse_link(value).id, set()).add(site.removesuffix(f" satisfies '{value}'"))
    return satisfied


def _source_counts(selected: SelectedNeeds, delivery: _Delivery) -> SourceCounts:
    """What the run does with the requirements of other sources and of none: :class:`SourceCounts`."""
    imported = {need.id for need in delivery.incoming}
    taken_over = without = 0
    orphans: Counter[str] = Counter()
    for requirement_id, entry in delivery.held_one.items():
        requirement = entry.requirement
        if requirement.source != "external" or requirement.stub or _owner(requirement, delivery) is not None:
            continue
        if requirement.import_source is not None:
            orphans[requirement.import_source] += 1
        if requirement_id in imported:
            taken_over += 1
        else:
            without += 1
    left_out = 0
    for left_out_id in [*(need.id for need in selected.removed), *(need.id for need in selected.skipped)]:
        held = delivery.held_one.get(left_out_id)
        if held is not None and _owner(held.requirement, delivery) not in (None, delivery.source):
            left_out += 1
    return SourceCounts(taken_over, without, left_out, tuple(sorted(orphans.items())))


def _version_digit_problems(versions: _Versions) -> list[str]:
    """Step 6's refusals: an id the plan would write at a version no requirement file can hold."""
    return [
        f"'{requirement_id}' would be written at a version of more than {_VERSION_DIGITS} digits, which no "
        "requirement file holds: correct the links in the model that name it at such a version"
        for requirement_id, after in versions.after.items()
        if after != versions.before.get(requirement_id) and after >= 10**_VERSION_DIGITS
    ]


@dataclass
class _Staging:
    """Step 7's accumulator: the files the plan writes and the report's lists, filled by the staging steps in order.

    ``problems`` collects the storage and read-back refusals.
    """

    problems: list[str]
    writes: list[PlannedFile]
    storage: PlannedStorage
    added: list[tuple[str, int]]
    changed: list[Changed]
    source_updated: list[tuple[str, tuple[str, ...]]]
    parent_versions: list[tuple[str, tuple[str, ...]]]
    dangling_children: list[tuple[str, str]]  # (the child, the site)
    rewritten: set[str]  # the held ids this run writes from the file or turns into a stub
    record: StorageRecord
    stubs: list[Stub]
    #: The id of the need whose text the plan keeps (:attr:`ImportPlan.example_text`), and that text.
    example: str | None = None
    example_text: str | None = None
    #: The held stubs described again, and the links of other sources and of none that follow, in plan order.
    described: list[Stub] = dataclasses.field(default_factory=list)
    followed: list[tuple[str, tuple[tuple[str, str], ...]]] = dataclasses.field(default_factory=list)

    def allocate(self, requirement_id: str) -> str | None:
        """The storage path for a new *requirement_id*, or ``None`` after recording why it has none."""
        refusal = path_refusal(self.record, requirement_id, layer=_LAYER)
        if refusal is not None:
            self.problems.append(f"'{requirement_id}' cannot be stored: {refusal}")
            return None
        try:
            return self.storage.allocate(_LAYER, requirement_id).path
        except StorageNameRefusal as exc:
            self.problems.append(str(exc))
            return None

    def stage(self, target: str | None, requirement: Requirement, *, need: bool) -> None:
        """Serialize *requirement*, read it back, and plan its write to *target* when both hold."""
        text = _serialize(requirement)
        problem = _read_back_problem(requirement, text, need=need)
        if problem is not None:
            self.problems.append(problem)
        elif target is not None:
            self.writes.append(PlannedFile(target, text))


def _begin_staging(root: Path, registry: ModelRegistry, example: str | None) -> _Staging:
    """An empty :class:`_Staging` over *root*'s requirements directory, keeping the text of the need *example*."""
    writes: list[PlannedFile] = []
    # One listing of the requirements directory, each planned file reserved in it, keeps allocation linear.
    storage = PlannedStorage(root, registry=registry)
    return _Staging([], writes, storage, [], [], [], [], [], set(), registry.storage(_LAYER), [], example)


def _stage_incoming(staged: _Staging, delivery: _Delivery, versions: _Versions) -> None:
    """Step 7, the file's needs: stage each new or changed one and record how it differs from the model."""
    for need in delivery.incoming:
        members = [versions.parent_member(parent) for parent in need.derived_from]
        for parent, member in zip(need.derived_from, members, strict=True):
            # A parent the file removes by its status dangles unless it survives the run: a stub kept, another
            # source's requirement or one of no source, which no file of this source removes.
            if parent in delivery.status_of and parent not in versions.after:
                staged.dangling_children.append((need.id, _derived_from_site(need.id, member)))
        candidate = _requirement_from_need(
            need,
            version=versions.own[need.id],
            derived_from=members,
            baseline=delivery.baseline_of(need.id),
            source=delivery.source,
        )
        if need.id == staged.example:
            staged.example_text = _serialize(candidate)
        entry = delivery.held_one.get(need.id)
        if entry is None:
            staged.stage(staged.allocate(need.id), candidate, need=True)
            staged.added.append((need.id, candidate.version))
            continue
        before = entry.requirement
        if before.stub:
            staged.changed.append(Changed(need.id, before.version, candidate.version, ("stub replaced",)))
        elif compared := versions.moved[need.id]:
            staged.changed.append(
                Changed(
                    need.id,
                    before.version,
                    candidate.version,
                    tuple(dict.fromkeys([*compared, *_moved_provenance(before, candidate)])),
                    _change_detail(before, candidate),
                )
            )
        elif provenance := _moved_provenance(before, candidate):
            staged.source_updated.append((need.id, tuple(provenance)))
        elif sorted(candidate.derived_from) != sorted(before.derived_from):
            # Same parents, a member's text moved (`SG-1@2` -> `SG-1@3`, `SG-1@x` -> `SG-1@2`, a parent
            # listed twice): compared as a multiset, so an order alone is no change.
            staged.parent_versions.append((need.id, tuple(members)))
        else:
            continue  # no write: its links are read from the model in step 9, like any other's
        staged.stage(entry.target, candidate, need=True)
        staged.rewritten.add(need.id)


def _stage_new_stubs(staged: _Staging, versions: _Versions, complete: _CompleteSet) -> None:
    """Step 7, the parents found neither in the file nor in the model: a stub each, named by every survivor."""
    for parent in versions.stub_children:
        children = complete.children[parent]
        stub = _stub_requirement(parent, children, version=versions.after[parent])
        staged.stage(staged.allocate(parent), stub, need=False)
        staged.stubs.append(Stub(parent, stub.version, tuple(sorted(children))))


def _stage_dropped_as_stubs(staged: _Staging, complete: _CompleteSet, delivery: _Delivery, versions: _Versions) -> None:
    """Step 7, the complete set's second case: a dropped held requirement a survivor still derives from."""
    for requirement_id, (reason, survivors) in complete.stubbed.items():
        entry = delivery.held_one[requirement_id]
        stub = _stub_requirement(requirement_id, survivors, version=versions.after[requirement_id])
        staged.stage(entry.target, stub, need=False)
        staged.changed.append(
            Changed(requirement_id, entry.requirement.version, stub.version, (f"replaced by a stub: {reason}",))
        )
        staged.rewritten.add(requirement_id)


def _stage_rewrites(staged: _Staging, rewrites: _Rewrites) -> None:
    """Step 7, outside the file: the links of other sources and of none that follow, and the stubs described."""
    for requirement_id, described in rewrites.described.items():
        staged.stage(described.target, described.stub, need=False)
        staged.described.append(Stub(requirement_id, described.stub.version, described.children))
    for requirement_id, followed in rewrites.followed.items():
        after = dict(followed.moved)
        members = [after.get(value, value) for value in followed.entry.requirement.derived_from]
        requirement = followed.entry.requirement.model_copy(update={"derived_from": members})
        staged.stage(followed.entry.target, requirement, need=True)
        staged.followed.append((requirement_id, followed.moved))


def plan_requirements_import(
    model: str | Path | RequirementsLayer,
    selected: SelectedNeeds,
    *,
    baseline: DeliveryVersion | None = None,
    registry: ModelRegistry | None = None,
    example: str | None = None,
) -> ImportPlan:
    """Decide everything importing *selected* into the model at *model* would do; write nothing.

    *model* is the model root, or its requirements layer the caller has already read
    (:func:`~swcraft_tools.requirements_sources.read_requirements_layer`, with the same registry), so that one
    command reads each requirement file once: the CLI places the file by the same read.

    *baseline* is the delivery's version the caller decided (the CLI: ``--baseline``,
    else the file's); without one, the file's version is taken, and a file with
    none is refused. It is written into every requirement the delivery holds;
    :data:`NO_VERSION` plans without one. The plan keeps the text of the need
    *example* (:attr:`ImportPlan.example_text`).

    Raises:
        RequirementsImportRefusal: every problem the plan found -- no delivery
            version (alone, before the model is read), an incoming or
            status-removed id an architecture requirement holds, an id two files
            declare that the run would rewrite, turn into a stub or remove, a
            version past :data:`_VERSION_DIGITS` digits (a new id a left link pins
            that high), an id the store cannot hold, a text that would not read back.
        ElementParseError, RetiredStorageError, ModelRootNotFoundError: the model
            cannot be read; each names the file or the directory it refuses.
    """
    registry = registry or current_registry()
    version = baseline or delivery_version(selected)
    if version is None:
        raise RequirementsImportRefusal([NO_DELIVERY_VERSION])
    known = None if version == NO_VERSION else version
    layer = model if isinstance(model, RequirementsLayer) else read_requirements_layer(model, registry=registry)
    root = layer.root

    # Step 1: the model -- the requirements with their files, and the linkable layers.
    read = _read_model(layer, registry)

    # Step 2: the file, partitioned.
    status_of: dict[str, str] = {entry.id: entry.status for entry in selected.removed}
    skipped_type: dict[str, str] = {entry.id: entry.type for entry in selected.skipped}
    incoming: list[Need] = list(selected.needs)

    held_one = {requirement_id: files[0] for requirement_id, files in read.held.items()}
    delivery = _Delivery(
        incoming=incoming,
        status_of=status_of,
        skipped_type=skipped_type,
        held_one=held_one,
        baseline=None if known is None else known.text,
        source=selected.source,
        known=selected.known_sources,
    )

    # Step 3: only external requirements are touched, only one file per id, and an id belongs to one source.
    problems = _declaration_conflicts(selected, read.held)
    problems.extend(_source_conflicts(delivery))

    # Step 4: the delivery is a complete set -- every held requirement of its source it does not import.
    complete = _complete_set(read.held, delivery, _satisfied(read))
    problems.extend(_complete_set_conflicts(read.held, complete, status_of))
    if problems:
        raise RequirementsImportRefusal(problems)

    # Step 5: the highest version each id is still named at, by every link the run leaves in the model:
    # none of a requirement it removes or turns into a stub, nor an incoming need's held parents,
    # which it rewrites from the delivery.
    leaving = {*complete.removed, *complete.stubbed, *(need.id for need in incoming)}
    named = _named_versions(_link_sites(read.swcs, read.elements, read.held, leaving))

    # Step 6: every version, worked out once, and none written past what YAML text can carry; then what moves
    # outside the file -- the links naming a parent whose version moves, and the stubs' descriptions.
    versions = _versions(delivery, complete, named)
    problems.extend(_version_digit_problems(versions))
    rewrites = _rewrites(read.held, delivery, complete, versions)
    problems.extend(_rewrite_conflicts(read.held, rewrites))
    if problems:
        raise RequirementsImportRefusal(problems)

    # Step 7: every candidate, validated, read back and classified.
    staged = _begin_staging(root, registry, example)
    _stage_incoming(staged, delivery, versions)
    _stage_new_stubs(staged, versions, complete)
    _stage_dropped_as_stubs(staged, complete, delivery, versions)
    _stage_rewrites(staged, rewrites)
    if staged.problems:
        raise RequirementsImportRefusal(staged.problems)

    removed = tuple(
        Removed(requirement_id, held_one[requirement_id].requirement.version, reason)
        for requirement_id, reason in complete.removed.items()
    )
    removals = tuple(held_one[entry.id].target for entry in removed)
    removed_by_status_not_in_model = tuple(
        (entry.id, entry.status) for entry in selected.removed if entry.id not in held_one
    )
    # Step 9: the link sections, over the model before and the plan after. Every requirement the
    # run neither rewrites nor removes is read from the model, an unwritten incoming need included;
    # of a rewritten one only its removed parents are reported, from step 7. A site naming any id
    # the run removes is listed as naming no requirement. A link that follows its parent is listed
    # under its own section alone; the child's other links are read as the model holds them.
    followed = {
        _derived_from_site(requirement_id, before)
        for requirement_id, rewrite in rewrites.followed.items()
        for before, _ in rewrite.moved
    }
    sites = _link_sites(read.swcs, read.elements, read.held, staged.rewritten | complete.removed.keys())
    unconfirmed, confirmed, dangling = _link_sections(
        (site for site in sites if site[0] not in followed), versions, complete.removed
    )
    dangling.extend(
        site for child, site in staged.dangling_children if child not in held_one or child in staged.rewritten
    )

    plan = ImportPlan(
        model_root=root,
        baseline=known,
        skipped_types=tuple(entry.type for entry in selected.skipped),
        removes_by_status=_removes_by_status(selected.answers),
        writes=tuple(staged.writes),
        removals=removals,
        added=tuple(staged.added),
        stubs=tuple(staged.stubs),
        changed=tuple(staged.changed),
        removed=removed,
        removed_by_status_not_in_model=removed_by_status_not_in_model,
        source_updated=tuple(staged.source_updated),
        parent_versions_updated=tuple(staged.parent_versions),
        links_needing_confirmation=tuple(unconfirmed),
        links_confirmed=tuple(confirmed),
        links_dangling=tuple(dangling),
        keys=selected.keys,
        source=selected.source,
        answers=selected.answers,
        absent_context=_absent_context(selected),
        held_from_source=_held_from(read.held, selected.source),
        example_text=staged.example_text,
        kept_as_stub=tuple(complete.kept_as_stub.items()),
        sources=_source_counts(selected, delivery),
        links_updated=tuple(staged.followed),
        stubs_described=tuple(staged.described),
    )
    if known is None:
        return plan
    digest = _plan_digest(plan, known, selected, _read_files(root, registry))
    return dataclasses.replace(plan, digest=digest)


def _removes_by_status(answers: SourceAnswers) -> bool:
    """Whether a status value is answered *removes*."""
    return any(meaning == REMOVES for meanings in (answers.status or {}).values() for meaning in meanings.values())


def _absent_context(selected: SelectedNeeds) -> tuple[str, ...]:
    """Each field the ``context`` answer keeps that no read need holds, in the answer's order."""
    held = {row.key for row in selected.keys}
    return tuple(name for name in selected.answers.context if name not in held)


def _held_from(held: dict[str, list[RequirementFile]], source: str) -> int:
    """How many requirements of the model hold *source* in ``import_source``, an id two files declare once."""
    return sum(1 for files in held.values() if files[0].requirement.import_source == source)


def _read_files(root: Path, registry: ModelRegistry) -> list[dict[str, str]]:
    """The digest's entry of each model file the planner reads: its target and the SHA-256 of its bytes."""
    layers = dict.fromkeys([_LAYER, *LINKABLE_LAYERS.values()])
    return [
        {
            "target": entry.path.relative_to(root).as_posix(),
            "sha256": hashlib.sha256(entry.path.read_bytes()).hexdigest(),
        }
        for layer in layers
        for entry in scan_layer(root, layer, registry=registry).files
    ]


def _plan_digest(
    plan: ImportPlan, version: DeliveryVersion, selected: SelectedNeeds, read: list[dict[str, str]]
) -> str:
    """The plan's digest: the file, the answers, the *version*, the source and how it was placed, the read, the writes.

    How the source was placed covers the run's source answer.

    ``sha256:`` over the canonical JSON (sorted keys, no spaces, UTF-8, a lone surrogate kept), the links store's
    form, computed here so that the ARXML path, which loads this module, loads none of the links store's.
    """
    recognised_by = selected.recognised_by
    document = json.dumps(
        {
            "file": selected.text_digest,
            "answers": {name: plan.answers.model_dump(mode="json")[name] for name in DRAFT_ANSWERS},
            "version": {"text": version.text, "given": version.given},
            "source": plan.source,
            "recognisedBy": recognised_by,
            "read": read,
            "writes": [
                {"target": planned.target, "sha256": hashlib.sha256(planned.text.encode("utf-8")).hexdigest()}
                for planned in plan.writes
            ],
            "removals": list(plan.removals),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return f"sha256:{hashlib.sha256(document.encode('utf-8', 'surrogatepass')).hexdigest()}"


def _link_sections(
    sites: Iterable[tuple[str, str]], versions: _Versions, removed: dict[str, str]
) -> tuple[list[str], list[str], list[str]]:
    """Step 9: the sites needing confirmation, confirmed by this import, and naming a removed id.

    A member without ``@N`` is neither confirmed nor unconfirmed, and an
    element-form member is not read as a requirement.
    """
    unconfirmed: list[str] = []
    confirmed: list[str] = []
    dangling: list[str] = []
    for site, value in sites:
        if is_element_form(value):
            continue
        link = parse_link(value)
        if link.id in removed:
            dangling.append(site)
            continue
        old, new = versions.before.get(link.id), versions.after.get(link.id)
        if link.version is None or new is None:
            continue
        # A link naming an id the model did not hold was made against no text this run writes: left behind by a
        # removal, or written ahead.
        if link.version != new and (old is None or link.version == old):
            unconfirmed.append(site)
        elif link.version != old and link.version == new:
            confirmed.append(site)
    return unconfirmed, confirmed, dangling


def _derived_from_site(requirement_id: str, value: str) -> str:
    """A ``derived_from`` member as the report names it, in the validator's words."""
    return f"Requirement '{requirement_id}' derives from '{value}'"


def _link_sites(
    swcs: list[SWComponent],
    elements: list[tuple[str, LinkedElement]],
    held: dict[str, list[RequirementFile]],
    rewritten: set[str],
) -> Iterator[tuple[str, str]]:
    """``(the site as the report names it, the member)`` for every link the import does not rewrite.

    ``satisfies`` on the five linkable layers -- a component's own, its ports'
    and its runnables' -- and ``derived_from`` on every requirement the run
    neither writes from the file nor removes. A site is named as the
    validator's trace findings name it (:func:`~swcraft_tools.trace.link_site_where`).
    """
    for swc in swcs:
        for site in link_sites(swc):
            where = link_site_where(LINKABLE_LABELS[LINKABLE_LAYERS["swc"]], swc.name, site)
            yield f"{where} satisfies '{site.value}'", site.value
    for layer, element in elements:
        for site in element_link_sites(element):
            yield f"{link_site_where(LINKABLE_LABELS[layer], element.name, site)} satisfies '{site.value}'", site.value
    for requirement_id, files in held.items():
        if requirement_id in rewritten:
            continue
        for entry in files:
            for value in entry.requirement.derived_from:
                yield _derived_from_site(requirement_id, value), value


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def summary_line(plan: ImportPlan) -> str:
    """The summary line, a fixed contract: the five counts, always present, in this order, ASCII only.

    It ends the header, but for the dry run's ``Plan:`` line and the ``No change.`` line.
    """
    return (
        f"Summary: {len(plan.added)} added, {len(plan.changed)} changed, {len(plan.removed)} removed, "
        f"{len(plan.stubs)} stubs created, {len(plan.source_updated)} source updates"
    )


#: The characters :func:`visible` escapes: the C0 controls, DEL, the C1 controls and the two
#: Unicode separators -- every character ``str.splitlines`` breaks a line at among them.
_CONTROL_CHARACTERS = frozenset([*map(chr, range(0x20)), *map(chr, range(0x7F, 0xA0)), "\u2028", "\u2029"])
_NAMED_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}


def visible(text: str) -> str:
    """*text* with every control character written as a visible escape (``\\n``, ``\\x1b``, ``\\u2028``).

    Escaped, a value from the file or the model never starts a line of its own,
    so it cannot print a second ``Summary:`` line. A backslash the value already
    holds is printed as written: the escape is for reading, not reversing.
    """
    if not _CONTROL_CHARACTERS.intersection(text):
        return text
    return "".join(
        _NAMED_ESCAPES.get(char) or (f"\\x{ord(char):02x}" if ord(char) < 0x100 else f"\\u{ord(char):04x}")
        if char in _CONTROL_CHARACTERS
        else char
        for char in text
    )


#: A report entry: its line and its detail lines.
_Entry = tuple[str, tuple[str, ...]]


def _plain(texts: Iterable[str]) -> list[_Entry]:
    """Report entries with no detail lines."""
    return [(text, ()) for text in texts]


def _first(version: int) -> str:
    """A new id's version as the report prints it: above 1 only when a link in the model still named the id."""
    return f"v{version}" if version == 1 else f"v{version}; {RETURNING_NOTE}"


def _spelled(text: str) -> str:
    """A text as the user or the file spelled it, for the report: :func:`visible`, a lone surrogate as ``\\udcXX``.

    POSIX argv decodes an undecodable byte as a lone surrogate, and a JSON key may
    hold one, which no UTF-8 text can carry; escaped, the ``--report`` file can
    still be written.
    """
    return visible(text).encode("utf-8", "backslashreplace").decode("utf-8")


def _key_fate(row: KeyRow) -> str:
    """What becomes of a key of the needs file, as the key table says it."""
    if row.fate == "field":
        return f"read into {', '.join(row.fields)}"
    if row.fate == "mirror":
        return f"not kept, the mirror of '{_spelled(row.link or '')}'"
    return row.fate


#: A report section: its title and its entries.
_Section = tuple[str, list[_Entry]]


def _counted(count: int, noun: str) -> str:
    """*count* and *noun* agreeing with it: ``1 need``, ``2 needs``."""
    return f"{count} {_plural(count, noun, f'{noun}s')}"


def _need_count(needs: int, read_needs: int) -> str:
    """*needs* of *read_needs*: ``1 of 2 needs``, the noun agreeing with the second."""
    return f"{needs} of {_counted(read_needs, 'need')}"


def _line_group(row: KeyRow) -> str:
    """The key table's group of *row*: its fate, or :data:`_EMPTY` for a field of the team's no read need fills."""
    return _EMPTY if row.fate == "not kept" and row.filled == 0 else row.fate


def _key_lines(keys: tuple[KeyRow, ...]) -> list[str]:
    """The key table's lines by :data:`_LINE_ORDER`: one per key, one for each group of :data:`_ONE_LINE_FATES`.

    Such a line counts and names its keys, and no needs: their values are not read.
    """
    rows = sorted(keys, key=lambda row: _LINE_ORDER.index(_line_group(row)))
    grouped = {group: [_spelled(row.key) for row in rows if _line_group(row) == group] for group in _ONE_LINE_FATES}
    lines: list[str] = []
    for row in rows:
        group = _line_group(row)
        if group not in _ONE_LINE_FATES:
            lines.append(f"{_spelled(row.key)}: {_key_fate(row)} ({_need_count(row.needs, row.read_needs)})")
        elif names := grouped[group]:
            start, noun = _ONE_LINE_FATES[group]
            lines.append(f"{start} ({_counted(len(names), noun)}): {', '.join(names)}")
            grouped[group] = []
    return lines


def _key_section(keys: tuple[KeyRow, ...], absent: tuple[str, ...] = ()) -> list[_Section]:
    """The key table as a report section, none when no need was read; the *absent* ``context`` fields on one line."""
    if not keys:
        return []
    lines = _key_lines(keys)
    if absent:
        names = ", ".join(_spelled(name) for name in absent)
        lines.append(f"{NOT_HELD_LINE} ({_counted(len(absent), 'field')}): {names}")
    return [(KEYS_SECTION, [(line, ()) for line in lines])]


def none_answers(answers: SourceAnswers) -> tuple[str, ...]:
    """The field questions *answers* answer *none* (``[]`` or ``{}``), in :data:`FIELD_QUESTIONS`' order."""
    return tuple(question for question in FIELD_QUESTIONS if getattr(answers, question) in ([], {}))


def _manifest_line(manifest: ManifestWrite, *, dry_run: bool) -> str:
    """The header's line saying the run stores its answers in the manifest, named by its file name."""
    name = _spelled(manifest.path.name)
    if dry_run:
        line = f"Answers: the import, applied, stores them in {name} under {BLOCK_KEY}."
        return line + (f" {name} is a symbolic link and becomes a regular file." if manifest.link else "")
    line = f"Answers: stored in {name} under {BLOCK_KEY}."
    return line + (f" {name} was a symbolic link and is a regular file now." if manifest.link else "")


def _recognised_line(source: str, project: str, *, dry_run: bool) -> str:
    """The header's line saying a known source is recognised by another project from now on."""
    if dry_run:
        return f"Source: the import, applied, recognises {_spelled(source)} by project '{_spelled(project)}'."
    return f"Source: {_spelled(source)} is now recognised by project '{_spelled(project)}'."


def _plural(count: int, one: str, many: str) -> str:
    """*one* for a count of one, else *many*."""
    return one if count == 1 else many


def _source_lines(plan: ImportPlan) -> list[str]:
    """The header's lines on the requirements of no source and of other sources, each only when it counts."""
    counts = plan.sources
    lines = [
        f"Source '{_spelled(key)}' is not in {BLOCK_KEY}: the {_counted(count, 'requirement')} "
        f"naming it in import_source {_plural(count, 'belongs', 'belong')} to no source."
        for key, count in counts.orphans
    ]
    if counts.taken_over:
        taken = _counted(counts.taken_over, "requirement")
        lines.append(f"{taken} of no source taken over by {_spelled(plan.source)}.")
    if counts.without_source:
        one = counts.without_source == 1
        lines.append(
            f"{counts.without_source} imported {'requirement belongs' if one else 'requirements belong'} to no source "
            f"and {'stays as it is' if one else 'stay as they are'}; import the file "
            f"{'it' if one else 'they'} came from, or delete {'it' if one else 'them'} by hand."
        )
    if counts.left_out_shared:
        one = counts.left_out_shared == 1
        lines.append(
            f"{counts.left_out_shared} left-out {'need shares' if one else 'needs share'} an id with another source "
            f"and {'was' if one else 'were'} not touched."
        )
    return lines


def _kept_as_stub(requirement_id: str, names: tuple[str, ...]) -> str:
    """A *Kept as a stub* entry: the id the file removes by its status, and what names it."""
    return (
        f"{requirement_id}: removed by its status in this file, kept as a stub because {', '.join(names)} "
        f"{_plural(len(names), 'names', 'name')} it"
    )


def _described_entries(plan: ImportPlan) -> list[_Entry]:
    """The *Stub descriptions updated* entries: each stub, its version, and every requirement naming it."""
    return _plain(f"{rid} (v{version}), named by {', '.join(names)}" for rid, version, names in plan.stubs_described)


def _followed_entries(plan: ImportPlan) -> list[_Entry]:
    """The links-updated entries: each requirement of another source or of none, and its members rewritten."""
    return _plain(
        f"{rid} ({', '.join(f'{before} → {after}' for before, after in moved)})" for rid, moved in plan.links_updated
    )


class _ReportParts(NamedTuple):
    """The report's facts in order, each value already :func:`visible`: the one list both spellings take."""

    title: str
    #: The header's lines below the title: the not-imported line when a type was not imported, the no-removal
    #: line when it holds, the dry-run line, the summary line, and "No change.", each with whether it is the
    #: summary line, so the Markdown form bolds it by its place.
    header: list[tuple[str, bool]]
    #: Each section that counts: its title and its entries, an entry its line and its detail lines.
    sections: list[_Section]


def _report_parts(plan: ImportPlan, *, dry_run: bool) -> _ReportParts:
    """The facts :func:`render_report` and :func:`render_report_markdown` both print, in their order.

    The header names the delivery's version -- followed by ``(from the file)`` when it is the file's
    ``current_version``, bare when it was given -- and, when any, how many needs were not imported and their
    types; then a line when no status removes; then ``Dry run``, then ``Summary:``, whose grammar is a fixed
    contract.
    """
    if plan.baseline is None:
        title = "Requirements import: no delivery version yet"
    else:
        origin = "" if plan.baseline.given else " (from the file)"
        title = f"Requirements import: baseline {visible(plan.baseline.text)}{origin}"
    header: list[tuple[str, bool]] = []
    if plan.skipped_types:
        types = ", ".join(visible(name) for name in sorted(set(plan.skipped_types)))
        count = len(plan.skipped_types)
        of_types = "of a type" if len(set(plan.skipped_types)) == 1 else "of types"
        needs = f"1 need {of_types}" if count == 1 else f"{count} needs {of_types}"
        header.append((f"Not imported: {needs} answered not imported ({types})", False))
    if not plan.removes_by_status:
        header.append((NO_REMOVAL_LINE, False))
    if plan.manifest is not None:
        header.append((_manifest_line(plan.manifest, dry_run=dry_run), False))
        if plan.manifest.recognised_by is not None:
            header.append((_recognised_line(plan.source, plan.manifest.recognised_by, dry_run=dry_run), False))
    header.extend((line, False) for line in _source_lines(plan))
    if dry_run:
        header.append(("Dry run: nothing was written.", False))
    header.append((summary_line(plan), True))
    if plan.changes_nothing:
        header.append(("No change.", False))
    if dry_run and plan.digest is not None:
        header.append((f"{PLAN_LINE}{plan.digest}", False))
    sections: list[_Section] = [
        ("Added", _plain(f"{requirement_id} ({_first(version)})" for requirement_id, version in plan.added)),
        (
            "Stubs created",
            _plain(f"{stub.id} ({_first(stub.version)}), named by {', '.join(stub.children)}" for stub in plan.stubs),
        ),
        ("Stub descriptions updated", _described_entries(plan)),
        ("Changed", [(f"{c.id} v{c.old} → v{c.new} ({', '.join(c.fields)})", c.detail) for c in plan.changed]),
        ("Removed", _plain(f"{entry.id} (was v{entry.version}; {entry.reason})" for entry in plan.removed)),
        (
            "Removed by status, not in the model",
            _plain(
                f"{rid} ({STATUS_REASON.format(status=status)})" for rid, status in plan.removed_by_status_not_in_model
            ),
        ),
        (KEPT_AS_STUB_SECTION, _plain(_kept_as_stub(rid, names) for rid, names in plan.kept_as_stub)),
        ("Source information updated", _plain(f"{rid} ({', '.join(fields)})" for rid, fields in plan.source_updated)),
        (
            "Parent versions updated",
            _plain(f"{rid} ({', '.join(members)})" for rid, members in plan.parent_versions_updated),
        ),
        (LINKS_UPDATED_SECTION, _followed_entries(plan)),
        ("Links now needing confirmation", _plain(plan.links_needing_confirmation)),
        ("Links confirmed by this import", _plain(plan.links_confirmed)),
        ("Links now naming no requirement", _plain(plan.links_dangling)),
        (NONE_SECTION, _plain(CONSEQUENCES[question].sentence + "." for question in none_answers(plan.answers))),
    ]
    shown = [
        (name, [(visible(text), tuple(visible(line) for line in detail)) for text, detail in entries])
        for name, entries in sections
        if entries
    ]
    return _ReportParts(title, header, shown + _key_section(plan.keys, plan.absent_context))


def _refusal_parts(error: InterchangeError) -> _ReportParts:
    """The facts of an import refused once the answers were in effect: the refusal and the key table."""
    header = [(f"Refused: {_spelled(str(error))}", False), ("Nothing was written.", False)]
    return _ReportParts(REFUSED_TITLE, header, _key_section(error.keys or ()))


def _text(parts: _ReportParts) -> str:
    """*parts* as the printed report."""
    lines = [parts.title, *(line for line, _ in parts.header)]
    for title, entries in parts.sections:
        lines.extend(["", f"{title}:"])
        for text, detail in entries:
            lines.append(f"  {text}")
            lines.extend(f"    {line}" for line in detail)
    return "\n".join(lines) + "\n"


def _markdown(parts: _ReportParts) -> str:
    """*parts* as the Markdown report."""
    lines = [f"# {heading_text(parts.title)}"]
    for line, is_summary in parts.header:
        text = paragraph_start(line)
        lines += ["", f"**{text}**" if is_summary else text]
    for title, entries in parts.sections:
        lines += ["", f"## {heading_text(title)}", ""]
        for text, detail in entries:
            lines.append(f"- {paragraph_start(text)}")
            lines.extend(f"  - {paragraph_start(line)}" for line in detail)
    return "\n".join(lines) + "\n"


def render_report(plan: ImportPlan, *, dry_run: bool) -> str:
    """The report: the header ending in the summary line, then each section that counts, in a fixed order.

    Ids and element names are printed as written, except that every control
    character of a value from the file or the model is printed as a visible
    escape (:func:`visible`); no storage name is printed. The `→` is kept
    because the CLI forces UTF-8 streams. The last section is the key table
    (:data:`KEYS_SECTION`).
    """
    return _text(_report_parts(plan, dry_run=dry_run))


def render_report_markdown(plan: ImportPlan, *, dry_run: bool) -> str:
    """The same report as Markdown (``import requirements --report PATH.md``), from the same facts.

    The title is the ``#`` heading; the header's lines (the needs not imported, the removal when it holds, the
    dry run), the summary line (in bold) and "No change." are paragraphs; each section that counts is a ``##``
    heading over a list, a *Changed* entry's detail lines a list nested under it. Every text is literal Markdown,
    after :func:`visible`, so an id renders as written. Nothing is added to the text form and nothing of it left
    out. Newline-terminated.
    """
    return _markdown(_report_parts(plan, dry_run=dry_run))


def render_refusal(error: InterchangeError) -> str:
    """The report of an import refused once the answers were in effect: the refusal and the key table it carries.

    *error* is a refusal whose ``keys`` is set. The title is :data:`REFUSED_TITLE`; then the refusal,
    *Nothing was written.* and the key table.
    """
    return _text(_refusal_parts(error))


def render_refusal_markdown(error: InterchangeError) -> str:
    """:func:`render_refusal`'s report as Markdown, from the same facts, as :func:`render_report_markdown` writes."""
    return _markdown(_refusal_parts(error))


#: The title of the report of an import refused because a question is open or two answered fields disagree.
QUESTIONS_TITLE = "Requirements import: questions open"

#: What the questions report asks the user to do with its lines.
QUESTIONS_GUIDE = (
    f"Answer in swcraft.yaml: add the lines below; when it has a {BLOCK_KEY} block, add only the source they hold, "
    "under its sources, beside the sources already there and in place of that source's own lines if it has them. "
    "Write each answer in place of its comment (an answer under a value shown as {} replaces that value); then run "
    "the import again. The lines decide nothing as they stand."
)

#: The choices a comment of the questions report offers for an ASIL value, a status value and a type.
_LEVEL_CHOICES = f"{' | '.join(ASIL_LEVELS)} | a decomposition such as B(D) | {NOT_SET}"
_CHOICES = {"asil": _LEVEL_CHOICES, "status": " | ".join(STATUS_ANSWERS), "types": " | ".join(TYPE_ANSWERS)}

#: What a field question asks, in a comment of the questions report.
_FIELD_ASKS = {
    "asil": "the fields that hold the ASIL, each with what each of its values means; {} for none",
    "parent": "[the fields that name the parent requirements]; [] for none",
    "document": "[the fields that name the document]; [] for none",
    "status": f"the fields that hold the status, each value {_CHOICES['status']}; {{}} for none",
}

_ANSWER_INDENT = 6

#: What the questions report asks the user to do with the source question's lines.
SOURCE_GUIDE = (
    f"Answer on the command line: run the import again with one of the lines below. {AS_SOURCE} says the file is a "
    "new version of that source, and what the file no longer holds is removed from it; "
    f"{NEW_SOURCE} says it is another file with other requirements, a new source under that name or any other "
    "free one."
)


def _example(value: object) -> str:
    return _spelled(json.dumps(value, ensure_ascii=False))


class _Asked(NamedTuple):
    """The open questions of a survey, by where their comments go in the block."""

    types: list[Mapping[str, Any]]
    unanswered: set[str]
    in_no_need: dict[str, list[str]]
    new_values: dict[tuple[str, str], list[Mapping[str, Any]]]


def _asked(document: Mapping[str, Any]) -> _Asked:
    asked = _Asked([], set(), {}, {})
    for question in document["openQuestions"]:
        topic, reason = question["topic"], question["reason"]
        if topic == "types":
            asked.types.extend(question["values"])
        elif reason == "first import":
            asked.unanswered.add(topic)
        elif reason == "field in no need":
            asked.in_no_need.setdefault(topic, []).append(question["field"])
        elif reason == "new value":
            asked.new_values[(topic, question["field"])] = question["values"]
    return asked


def _comment(indent: int, text: str) -> str:
    return f"{' ' * indent}# {text}"


def _type_lines(document: Mapping[str, Any], asked: _Asked) -> list[str]:
    stored: dict[str, str] = document["answers"]["types"]["answer"]
    titles = {entry["name"]: entry["example"] for entry in document["types"]}
    choices = [
        f"{_spelled(value['value'])}: {_CHOICES['types']}   ({_counted(value['count'], 'need')}"
        + (f", for example {_example(titles[value['value']])})" if titles.get(value["value"]) is not None else ")")
        for value in asked.types
    ]
    indent = _ANSWER_INDENT
    if not stored:
        return [_comment(indent, "types:"), *(_comment(indent, f"  {line}") for line in choices)] if choices else []
    lines = [f"{' ' * indent}types:"]
    lines += [f"{' ' * (indent + 2)}{flow_scalar(name)}: {flow_scalar(answer)}" for name, answer in stored.items()]
    return lines + [_comment(indent + 2, line) for line in choices]


def _map_answer_lines(question: str, answer: Mapping[str, Mapping[str, str]], asked: _Asked) -> list[str]:
    indent = _ANSWER_INDENT
    if not answer:
        return [f"{' ' * indent}{question}: {{}}"]
    lines = [f"{' ' * indent}{question}:"]
    for field, meanings in answer.items():
        lines.append(f"{' ' * (indent + 2)}{flow_scalar(field)}:" + ("" if meanings else " {}"))
        lines += [f"{' ' * (indent + 4)}{flow_scalar(value)}: {flow_scalar(m)}" for value, m in meanings.items()]
        lines += [
            _comment(
                indent + 4, f"{_spelled(value['value'])}: {_CHOICES[question]}   ({_counted(value['count'], 'need')})"
            )
            for value in asked.new_values.get((question, field), ())
        ]
    return lines


def _answer_lines(document: Mapping[str, Any], question: str, asked: _Asked) -> list[str]:
    answer = document["answers"][question]["answer"]
    indent = _ANSWER_INDENT
    if answer is None:
        return [_comment(indent, f"{question}: {_FIELD_ASKS[question]}")] if question in asked.unanswered else []
    if isinstance(answer, list):
        lines = [f"{' ' * indent}{question}: [{', '.join(flow_scalar(name) for name in answer)}]"]
    else:
        lines = _map_answer_lines(question, answer, asked)
    lines += [
        _comment(indent, f"{question}: '{_spelled(field)}' is held by no need of the file: name another, or none")
        for field in asked.in_no_need.get(question, ())
    ]
    for clash in document["clashes"]:
        if clash["answer"] == question:
            first = clash["first"]
            (one, two) = ((_spelled(item["field"]), _example(item["value"])) for item in first["fields"])
            lines.append(
                _comment(
                    indent,
                    f"{question}: '{one[0]}' and '{two[0]}' disagree on {_counted(clash['count'], 'need')}, "
                    f"for example {_spelled(first['need'])}: {one[1]} and {two[1]}; keep one of the fields",
                )
            )
    return lines


def questions_block(document: Mapping[str, Any]) -> list[str]:
    """The ``requirements_import`` lines the questions report prints for a survey *document*, then the file's fields.

    The answers in effect are plain lines, each open question and clash a comment where its answer goes; a copy
    of the lines loads and decides nothing. Empty when the file belongs to no source of the block.
    """
    source = document["source"]
    if source["key"] is None:
        return []
    asked = _asked(document)
    lines = [f"{BLOCK_KEY}:", "  sources:", f"    {flow_scalar(source['key'])}:"]
    lines.append(f"{' ' * _ANSWER_INDENT}project: {flow_scalar(source[PROJECT_KEY])}")
    lines += _type_lines(document, asked)
    for question in FIELD_QUESTIONS:
        lines += _answer_lines(document, question, asked)
    context = document["answers"]["context"]["answer"]
    if context:
        lines.append(f"{' ' * _ANSWER_INDENT}context: [{', '.join(flow_scalar(name) for name in context)}]")
    fields = document["fields"]
    lines.append(f"# The fields of the file ({len(fields)}), each with the needs that fill it and an example:")
    lines += [
        f"#   {_spelled(entry['key'])}: {_counted(entry['filled'], 'need')}, for example {_example(entry['example'])}"
        for entry in fields
    ]
    return lines


def known_sources(document: Mapping[str, Any]) -> list[str]:
    """The source question's lines on the sources a survey *document* knows: each with its counts; empty for none."""
    known = document["source"]["known"]
    if not known:
        return []
    lines = [f"The known sources ({len(known)}), each with its project, its last file and the requirements it holds:"]
    for entry in known:
        project = "no project" if entry[PROJECT_KEY] is None else f"project '{_spelled(entry[PROJECT_KEY])}'"
        file = "" if entry["file"] is None else f", file {_spelled(entry['file'])}"
        shared = f"{entry['sharedIds']} of them with an id of this file"
        held = _counted(entry["heldRequirements"], "requirement")
        lines.append(f"  {_spelled(entry['key'])}: {project}{file}, {held}, {shared}")
    return lines


def source_answers(document: Mapping[str, Any]) -> list[str]:
    """The source question's answers as lines to copy: one per known source, then the proposed new source."""
    source = document["source"]
    names = [*((AS_SOURCE, entry["key"]) for entry in source["known"]), (NEW_SOURCE, source["proposedName"])]
    return [f"{flag} {_spelled(shlex.quote(name))}" for flag, name in names]


def _source_question(document: Mapping[str, Any]) -> bool:
    return any(question["topic"] == "source" for question in document["openQuestions"])


def _questions_header(document: Mapping[str, Any], refusal: InterchangeError, block: list[str]) -> list[str]:
    header = [f"Refused: {_spelled(str(refusal))}", "Nothing was written."]
    if _source_question(document):
        return header + [SOURCE_GUIDE]
    return header + ([QUESTIONS_GUIDE] if block else [])


def render_questions(document: Mapping[str, Any], refusal: InterchangeError) -> str:
    """The report of an import refused by an open question or a clash: the refusal, then :func:`questions_block`.

    *document* is the survey of the refused run (:func:`~swcraft_tools.requirements_survey.survey`). An open source
    question prints :func:`known_sources` and :func:`source_answers` instead of the block.
    """
    block = questions_block(document)
    lines = [QUESTIONS_TITLE, *_questions_header(document, refusal, block)]
    if _source_question(document):
        known = known_sources(document)
        lines += [*([""] + known if known else []), "", *source_answers(document)]
    elif block:
        lines += ["", *block]
    return "\n".join(lines) + "\n"


def _fenced(lines: list[str], language: str) -> list[str]:
    fence = "`" * max([3, *(len(run) + 1 for run in re.findall(r"`+", "\n".join(lines)))])
    return [f"{fence}{language}", *lines, fence]


def render_questions_markdown(document: Mapping[str, Any], refusal: InterchangeError) -> str:
    """:func:`render_questions`' report as Markdown: the header's lines as paragraphs, the block fenced as YAML.

    The known sources of a source question are a list, its answers fenced as text.
    """
    block = questions_block(document)
    lines = [f"# {heading_text(QUESTIONS_TITLE)}"]
    for line in _questions_header(document, refusal, block):
        lines += ["", paragraph_start(line)]
    if _source_question(document):
        known = known_sources(document)
        if known:
            lines += ["", paragraph_start(known[0]), "", *(f"- {paragraph_start(line.strip())}" for line in known[1:])]
        lines += ["", *_fenced(source_answers(document), "text")]
    elif block:
        lines += ["", *_fenced(block, "yaml")]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# The summary before the import
# ---------------------------------------------------------------------------

#: The summary document's ``kind`` and ``schemaVersion``, and its schema's package-data file name.
SUMMARY_KIND = "requirements-summary"
SUMMARY_SCHEMA_VERSION = 1
SUMMARY_SCHEMA_RESOURCE = "requirements_summary.schema.json"

#: The key fates the summary's example leaves out of the need as delivered: what Sphinx-Needs writes itself.
_WRITTEN_BY_THE_BUILD = ("built", "mirror")


def raw_needs(text: str) -> dict[str, Any]:
    """Return the needs of the interchange *text*'s selected version as parsed, by key; read once the import read it."""
    envelope = SPHINX_NEEDS.envelope
    document = json.loads(text)
    needs: dict[str, Any] = document[envelope.versions][document[envelope.current_version]][envelope.needs]
    return needs


def _filled(raw: Mapping[str, Any], fields: Iterable[str]) -> bool:
    return any(not is_empty(raw.get(name)) for name in fields)


def summary_example(raw: Mapping[str, Any], selected: SelectedNeeds) -> str | None:
    """Return the need the summary shows: the first imported one whose answers all find a value, else the first.

    An answer finds a value when one of the fields it names is filled; each ``context`` field is judged alone.
    ``None`` when the file imports no need.
    """
    answers: SourceAnswers = selected.answers
    named = [list(getattr(answers, question) or ()) for question in FIELD_QUESTIONS]
    named += [[name] for name in answers.context]
    for need in selected.needs:
        if all(_filled(raw[need.id], fields) for fields in named if fields):
            return need.id
    return selected.needs[0].id if selected.needs else None


def _by_type(raw: Mapping[str, Any], entries: Iterable[Need | SkippedNeed]) -> list[dict[str, Any]]:
    """Each type of *entries* with every ``type_name`` its needs give and their count, the largest count first."""
    found: dict[str, dict[str, Any]] = {}
    for entry in entries:
        item = found.setdefault(entry.type, {"code": entry.type, "typeNames": [], "count": 0})
        item["count"] += 1
        type_name = raw[entry.id].get(SPHINX_NEEDS.type_name_key)
        if isinstance(type_name, str) and type_name and type_name not in item["typeNames"]:
            item["typeNames"].append(type_name)
    return sorted(found.values(), key=lambda item: -item["count"])


def _spellings(counted: Mapping[tuple[str, str], int]) -> list[dict[str, Any]]:
    return [{"field": name, "value": value, "count": count} for (name, value), count in counted.items()]


def _asil(raw: Mapping[str, Any], selected: SelectedNeeds) -> dict[str, Any]:
    """Each level the imported requirements get, with its count and the spellings that gave it; *not set* alike."""
    answers: SourceAnswers = selected.answers
    counts: Counter[str] = Counter()
    spellings: dict[str, Counter[tuple[str, str]]] = {}
    for need in selected.needs:
        held = [
            (name, value) for name in answers.asil or () if isinstance(value := raw[need.id].get(name), str) and value
        ]
        if need.asil is None and not held:
            continue
        level = NOT_SET if need.asil is None else need.asil
        counts[level] += 1
        bucket = spellings.setdefault(level, Counter())
        bucket.update(pair for pair in held if (meaning_of(answers, "asil", *pair) or NOT_SET) == level)
    return {
        "levels": [
            {"level": level, "count": counts[level], "spellings": _spellings(spellings[level])}
            for level in ASIL_VALUES
            if counts[level]
        ],
        "notSet": {"count": counts[NOT_SET], "spellings": _spellings(spellings.get(NOT_SET, Counter()))},
    }


def _empty_fields(raw: Mapping[str, Any], selected: SelectedNeeds) -> list[dict[str, Any]]:
    """Per field question that names fields and per imported type, how many requirements fill none of them."""
    rows: list[dict[str, Any]] = []
    for question in FIELD_QUESTIONS:
        fields = list(getattr(selected.answers, question) or ())
        if not fields:
            continue
        empty = Counter(need.type for need in selected.needs if not _filled(raw[need.id], fields))
        rows += [{"answer": question, "code": code, "count": count} for code, count in empty.items()]
    return rows


def _named_keys(keys: Iterable[KeyRow], group: str) -> dict[str, Any]:
    """The keys of the key table's *group* (:func:`_line_group`), in file order, with their count."""
    names = [row.key for row in keys if _line_group(row) == group]
    return {"names": names, "count": len(names)}


def _example_need(raw: Mapping[str, Any], plan: ImportPlan, selected: SelectedNeeds) -> dict[str, Any] | None:
    """The example need as delivered, the build's keys and the keys no read need fills left out and counted apart."""
    need_id = summary_example(raw, selected)
    if need_id is None:
        return None
    judge = KeyJudge(selected.answers)
    unfilled = {row.key for row in plan.keys if row.filled == 0}
    record = raw[need_id]
    built = {name for name in record if judge.fate(name).fate in _WRITTEN_BY_THE_BUILD}
    empty = {name for name in record if name in unfilled and name not in built}
    shown = {name: value for name, value in record.items() if name not in built and name not in empty}
    return {
        "need": need_id,
        "delivered": shown,
        "leftOut": len(built),
        "leftOutEmpty": len(empty),
        "stored": plan.example_text,
    }


def _project_moved(stored: RequirementsImportAnswers, selected: SelectedNeeds) -> tuple[str | None, str] | None:
    """The project a known source records before the run and the one it is recognised by after it, when they differ.

    ``None`` for a new source, for a file of the project the source records, and for a file without ``project``,
    which leaves the recorded one as it is (:func:`stored_answers`).
    """
    held = stored.sources.get(selected.source)
    if held is None or selected.project is None or held.project == selected.project:
        return None
    return held.project, selected.project


def _summary_source(
    plan: ImportPlan, selected: SelectedNeeds, stored: RequirementsImportAnswers, file_name: str
) -> dict[str, Any]:
    """The summary's ``source``: the file's source, how it was placed, a rename, and the other sources' counts."""
    held = stored.sources.get(selected.source)
    moved = _project_moved(stored, selected)
    counts = plan.sources
    return {
        "key": selected.source,
        "file": file_name,
        PROJECT_KEY: selected.project,
        "heldRequirements": plan.held_from_source,
        "recognisedBy": selected.recognised_by,
        "recordedFile": None if held is None else held.file,
        "rename": None if moved is None else {"from": moved[0], "to": moved[1]},
        "keptAsStub": len(plan.kept_as_stub),
        "leftOutShared": counts.left_out_shared,
        "takenOver": counts.taken_over,
        "withoutSource": counts.without_source,
        "orphanKeys": [{"key": key, "count": count} for key, count in counts.orphans],
    }


def summary(
    raw: Mapping[str, Any],
    plan: ImportPlan,
    selected: SelectedNeeds,
    *,
    stored: RequirementsImportAnswers,
    file_name: str,
) -> dict[str, Any]:
    """Return the summary the form shows before the import: what a run under the answers in effect would do.

    *raw* is :func:`raw_needs` of the file, *plan* the dry run's plan of *selected* made with
    ``example=summary_example(raw, selected)``, *stored* the block before the run, *file_name* the file's name. The
    document is JSON-ready and matches :data:`SUMMARY_SCHEMA_RESOURCE`.
    """
    answers: SourceAnswers = selected.answers
    version = plan.baseline
    return {
        "kind": SUMMARY_KIND,
        "schemaVersion": SUMMARY_SCHEMA_VERSION,
        "source": _summary_source(plan, selected, stored, file_name),
        "answersChange": answers_change(stored, selected),
        "delivery": {
            "version": None if version is None else version.text,
            "origin": None if version is None else "baseline" if version.given else "file",
        },
        "imported": _by_type(raw, selected.needs),
        "leftOut": {
            "types": _by_type(raw, selected.skipped),
            "statuses": [
                {"value": value, "count": count}
                for value, count in Counter(entry.status for entry in selected.removed).items()
            ],
        },
        "consequences": [
            {"answer": question, "sentence": CONSEQUENCES[question].sentence} for question in none_answers(answers)
        ],
        "asil": _asil(raw, selected),
        "emptyFields": _empty_fields(raw, selected),
        "answers": {name: value for name, value in answers.model_dump(mode="json").items() if name in DRAFT_ANSWERS},
        "kept": list(dict.fromkeys([_TYPE_KEY, *answers.context])),
        "notKept": _named_keys(plan.keys, "not kept"),
        "builtKeys": _named_keys(plan.keys, "built"),
        "emptyKeys": _named_keys(plan.keys, _EMPTY),
        "absentContext": list(plan.absent_context),
        "example": _example_need(raw, plan, selected),
        "plan": {
            "counts": {
                "added": len(plan.added),
                "changed": len(plan.changed),
                "removed": len(plan.removed),
                "stubsCreated": len(plan.stubs),
                "sourceUpdates": len(plan.source_updated),
            },
            "report": render_report_markdown(plan, dry_run=True),
            "digest": plan.digest,
            "changesNothing": plan.changes_nothing,
        },
    }


# ---------------------------------------------------------------------------
# The apply
# ---------------------------------------------------------------------------


def create_staging(target: Path) -> Path:
    """Create an empty ``<target name>.<random>.tmp`` beside *target* that no other caller holds, and return it.

    A sibling, because ``os.replace`` is atomic only within one filesystem;
    created exclusively, following no link, with mode ``0o666`` less the umask
    (never ``0o600``, which the rename would carry onto the model file). The
    ``FileExistsError`` of the last retry propagates.
    """
    return create_unique_sibling(target.parent, target.name, ".tmp")


def stored_answers(
    stored: RequirementsImportAnswers, selected: SelectedNeeds, *, file_name: str
) -> RequirementsImportAnswers:
    """Return the block *stored* with the source of *selected* holding its answers in effect, its project and file.

    The file's ``project`` is recorded, so a known source answered for a file of another project is recognised by
    that project from now on; a file without one leaves the project the source records.
    """
    source = selected.answers.model_copy(deep=True)
    held = stored.sources.get(selected.source)
    project = selected.project if selected.project is not None or held is None else held.project
    source.project, source.file = project, file_name
    return stored.model_copy(update={"sources": {**stored.sources, selected.source: source}}, deep=True)


def answers_change(stored: RequirementsImportAnswers, selected: SelectedNeeds) -> bool:
    """Whether the answers in effect differ from what *stored* holds for the source; the file's name is not one."""
    held: SourceAnswers | None = stored.sources.get(selected.source)
    return held is None or any(getattr(held, name) != getattr(selected.answers, name) for name in DRAFT_ANSWERS)


def manifest_write(
    manifest: Path, stored: RequirementsImportAnswers, selected: SelectedNeeds, *, file_name: str
) -> ManifestWrite | None:
    """Return the manifest the apply rewrites with :func:`stored_answers`, or ``None`` when they are *stored*.

    Raises:
        FormRefused: the manifest cannot be edited in place
            (:func:`~swcraft_tools.requirements_answers.block_replaced`).
        OSError: the manifest cannot be read.
    """
    answers = stored_answers(stored, selected, file_name=file_name)
    if answers == stored:
        return None
    moved = _project_moved(stored, selected)
    text = block_replaced(read_manifest_text(manifest), answers)
    return ManifestWrite(manifest, text, manifest.is_symlink(), None if moved is None else moved[1])


def _keep_mode(target: Path, staging: Path) -> None:
    """Give *staging* the permission bits of the file *target* names, a link's target's when it is one."""
    os.chmod(staging, stat.S_IMODE(target.stat().st_mode))


def apply_requirements_import(plan: ImportPlan) -> list[str]:
    """Write every planned file and remove every planned one, all or nothing; audit nothing.

    Every planned path's prior bytes are recorded; each file is written to a
    ``.tmp`` sibling of this call's own and ``os.replace``d onto its target; then
    each removal is unlinked. The manifest (:attr:`ImportPlan.manifest`) is
    renamed last of the writes, its permission bits kept; a link there becomes a
    regular file, and a rollback puts the link back. On any failure every
    replaced or removed path gets its bytes back, every created file, remaining
    ``.tmp`` and created directory is removed, and the original error is
    re-raised, with a note naming each path the rollback could not restore: a
    model file by its model-root-relative path, the manifest by its file name.
    Each model file is byte for byte what ``write_element`` writes for the same
    requirement.

    **What it does not reach.** The rollback runs inside this process: a run
    killed between two renames, or a machine that loses power, leaves the
    renames done so far and a ``.tmp`` sibling or two -- git shows both. A
    restored file gets its bytes back and not its timestamps or permissions,
    and the apply holds no lock: a file changed by another process between the
    plan and the apply is overwritten as planned, and two concurrent imports
    race on the targets, the last rename winning.

    Returns:
        The model-root-relative targets written and then removed, in plan order.
    """
    root = plan.model_root
    writes = [(root / planned.target, planned.text) for planned in plan.writes]
    labels = {path: planned.target for (path, _), planned in zip(writes, plan.writes, strict=True)}
    manifest = plan.manifest
    if manifest is not None:
        writes.append((manifest.path, manifest.text))
        labels[manifest.path] = manifest.path.name
    removals = [root / target for target in plan.removals]
    labels.update(zip(removals, plan.removals, strict=True))
    prior: dict[Path, bytes | None] = {
        path: path.read_bytes() if path.exists() else None for path in [*(path for path, _ in writes), *removals]
    }
    link = os.readlink(manifest.path) if manifest is not None and manifest.link else None

    created_dirs: list[Path] = []  # directories the staging created, outermost first
    staged: list[tuple[Path, Path]] = []  # (the .tmp sibling, the target)
    done: list[Path] = []  # targets replaced or removed so far
    try:
        for path, text in writes:
            missing: list[Path] = []
            ancestor = path.parent
            while not ancestor.exists():
                missing.append(ancestor)
                ancestor = ancestor.parent
            path.parent.mkdir(parents=True, exist_ok=True)
            created_dirs.extend(reversed(missing))
            tmp_path = create_staging(path)
            # recorded before the write, so a partial file a failing write leaves is removed too
            staged.append((tmp_path, path))
            tmp_path.write_text(text, encoding="utf-8", newline="\n")
            if manifest is not None and path == manifest.path:
                _keep_mode(path, tmp_path)
        for tmp_path, path in staged:
            os.replace(tmp_path, path)
            done.append(path)
        for path in removals:
            path.unlink()
            done.append(path)
    except BaseException as exc:
        unrestored: list[str] = []
        for path in done:
            try:
                _restore(path, prior[path], link if manifest is not None and path == manifest.path else None)
            except OSError:  # one failed restore never stops the others
                unrestored.append(labels[path])
        for tmp_path, path in staged:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                beside = manifest is not None and path == manifest.path
                unrestored.append(tmp_path.name if beside else tmp_path.relative_to(root).as_posix())
        for directory in reversed(created_dirs):  # no entry is an ancestor of an earlier one
            try:
                directory.rmdir()
            except OSError:
                pass  # not empty, or already gone: never break a rollback
        if unrestored:
            exc.add_note(f"the rollback could not restore: {', '.join(unrestored)}")
        raise
    return [*(planned.target for planned in plan.writes), *plan.removals]


def _restore(path: Path, bytes_before: bytes | None, link: str | None) -> None:
    """Give *path* back what it held: the symbolic link to *link*, the bytes *bytes_before*, or nothing."""
    if link is not None:
        path.unlink(missing_ok=True)
        os.symlink(link, path)
    elif bytes_before is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(bytes_before)
