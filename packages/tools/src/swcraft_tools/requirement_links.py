"""The links store: the requirement-link proposals and approvals of each document, outside the model.

The store is ``requirement-links/`` beside ``swcraft.yaml``, local working state that git ignores through the
folder's own ``.gitignore`` of ``*``, which every write puts back when it is missing. Each document has a
:func:`document_stem` and at most two files: ``<stem>.proposals.json`` (SWCraft's) and ``<stem>.approvals.json``
(the tab's, marked by Apply). Both are read strictly (:mod:`swcraft_tools.strict_json`, then the closed models
here and the reader-only rules), written canonically, and written only under the file's own lock
(:func:`lock_name`), after the bytes on disk proved equal to the bytes the writer read.
:func:`link_fingerprint` is what a person read of a requirement, :func:`context_fingerprint` what a part hands the AI
of it beside that.
:func:`link_view` is ``swcraft links view``'s answer: the model's documents, requirements and elements beside what
the store holds of them, and the store's problems.

It imports neither ``writer``, ``editing``, ``allocation`` nor ``scipy``.

**What it does not reach:** whether an approval can still be written into the model (Apply's re-check), a writer
that ignores the lock, and a writer that holds a lock longer than :data:`DEAD_LOCK_SECONDS` (a run suspended that
long, a laptop's sleep included): its lock is taken over as dead, and both write.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Final, Generic, Literal, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from swcraft_tools.exclusive_create import open_new
from swcraft_tools.link_identity import (
    NEVER_LINKED,
    NEVER_LINKED_KINDS,
    PROPOSED_KINDS,
    LinkableTarget,
    canonical_digest,
    document_of,
    dump_json,
    linkable_targets,
    refuse_ambiguous_identities,
    requirement_link_sites,
)
from swcraft_tools.model_state import ModelState, load_model_state
from swcraft_tools.project import LINKS_STORE_DIRECTORY, RequirementsImportAnswers, SwcraftProject
from swcraft_tools.requirements_answers import context_fields, kept_fields
from swcraft_tools.schema import ExternalInterface, Requirement, SWComponent
from swcraft_tools.strict_json import StrictJsonError, load_object, pointer, validation_refusal
from swcraft_tools.trace import is_element_form, parse_link
from swcraft_tools.trace_address import (
    LAYER_OF_KIND,
    TargetAddress,
    TraceExperimentError,
    address_order_key,
    id_order_key,
)
from swcraft_tools.validator import check_cross_layer_consistency

#: The folder's own ignore file and its one line: it ignores the folder's files and itself.
GITIGNORE_FILE: Final = ".gitignore"
GITIGNORE_BYTES: Final = b"*\n"
PROPOSALS_SUFFIX: Final = ".proposals.json"
APPROVALS_SUFFIX: Final = ".approvals.json"
#: The stem of the requirements that have no document.
NO_DOCUMENT_STEM: Final = "no-document"
#: A lock or a takeover marker older than this, in seconds, was left by a run that died and is taken over.
DEAD_LOCK_SECONDS: Final = 600
#: A lock's takeover marker is the lock's name with this suffix; a marker is a lock, taken over by the same rule.
TAKEOVER_SUFFIX: Final = ".takeover"
#: ``swcraft links view``'s document.
LINK_VIEW_KIND: Final = "link-view"
LINK_VIEW_SCHEMA_VERSION: Final = 1
#: The label of *no element*.
NO_ELEMENT_LABEL: Final = "none"

#: The longest statement of the model an agent runs on, in characters.
MODEL_STATEMENT_LENGTH: Final = 100
#: The longest topic of a group, in characters.
TOPIC_LENGTH: Final = 60

_STEM_TEXT_LENGTH = 48
_STEM_HASH_DIGITS = 8

#: The kinds a component owns: an address of one names its component in ``owner``.
_OWNED_KINDS = frozenset(kind for kind, layer in LAYER_OF_KIND.items() if layer == "swc" and kind != "swc")


class StoreFileError(StrictJsonError):
    """One refusal of a store file: its project-relative name, the RFC 6901 pointer, and why."""


class StoreWriteRefusal(TraceExperimentError):
    """A write of a store file refused: the file by its project-relative name, and why; the file is unchanged."""

    def __init__(self, file: str, sentence: str) -> None:
        self.file = file
        self.sentence = sentence
        super().__init__(f"{file}: {sentence}")


class StemCollisionError(TraceExperimentError):
    """Two documents whose stems are one: the store could not tell their files apart."""

    def __init__(self, stem: str, first: str | None, second: str | None) -> None:
        self.stem = stem
        self.documents = (first, second)
        super().__init__(
            f"the documents {_document_words(first)} and {_document_words(second)} have one file stem '{stem}' in "
            f"{LINKS_STORE_DIRECTORY}/: rename one of them in the requirements' 'document'"
        )


class LabelCollisionError(TraceExperimentError):
    """Two elements of one label: a ``.`` in a component's, a port's or a runnable's name joins two names into one."""

    def __init__(self, label: str, first: TargetAddress, second: TargetAddress, *, refused: str) -> None:
        self.label = label
        self.addresses = (first, second)
        super().__init__(
            f"{refused} is refused: {_address_words(first)} and {_address_words(second)} have one label "
            f"'{label}': rename one of them (a name holding '.' is no AUTOSAR identifier; swcraft check-model "
            "reports it)"
        )


def _address_words(address: TargetAddress) -> str:
    owner = "" if address.owner is None else f" of component '{address.owner}'"
    return f"{address.kind} '{address.name}'{owner}"


def _document_words(document: str | None) -> str:
    return "(no document)" if document is None else f"'{document}'"


# ---------------------------------------------------------------------------
# The stem and the link fingerprint
# ---------------------------------------------------------------------------


def document_stem(document: str | None) -> str:
    """Return the file stem of *document*, a value as ``link_identity.document_of`` normalised it.

    The value lower-cased, every run outside ``[a-z0-9]`` a ``-``, trimmed of ``-`` and cut to 48 characters, then
    ``-`` and the first 8 hex digits of the value's SHA-256; ``no-document`` for ``None``, and ``document`` before the
    digits when nothing of the value is left.
    """
    if document is None:
        return NO_DOCUMENT_STEM
    text = re.sub(r"[^a-z0-9]+", "-", document.lower()).strip("-")
    # Trimmed again after the cut, so a cut on a run never leaves `--` before the digits.
    text = text[:_STEM_TEXT_LENGTH].rstrip("-") or "document"
    digits = hashlib.sha256(document.encode("utf-8")).hexdigest()[:_STEM_HASH_DIGITS]
    return f"{text}-{digits}"


def stems_by_document(documents: Iterable[str | None]) -> dict[str | None, str]:
    """Return each distinct document's stem, or raise :class:`StemCollisionError` for two documents with one."""
    stems: dict[str | None, str] = {}
    owners: dict[str, str | None] = {}
    for document in documents:
        if document in stems:
            continue
        stem = document_stem(document)
        if stem in owners:
            raise StemCollisionError(stem, owners[stem], document)
        stems[document] = stem
        owners[stem] = document
    return stems


def model_stems(state: ModelState) -> dict[str | None, str]:
    """Return the stem of each document of *state*'s requirements, stubs excepted, in the document order.

    Raises:
        StemCollisionError: two documents have one stem.
    """
    documents = {document_of(requirement) for requirement in state["requirements"] if not requirement.stub}
    return stems_by_document(sorted(documents, key=_document_order_key))


def _document_order_key(document: str | None) -> tuple[bool, str, str]:
    return (document is None, (document or "").casefold(), document or "")


def link_fingerprint(requirement: Requirement) -> str:
    """Return what a person read of *requirement*: the canonical digest of its text, level, type and parents.

    The envelope is ``{id, version, title, description, asil, req_type, derived_from}``; ``baseline``, ``revision``,
    ``document``, ``source`` and ``stub`` are left out, so a re-import that moves only the baseline moves nothing.
    ``derived_from`` is the parent set as the requirements import compares it: sorted, a requirement member by its
    id alone, an element-form member as written; so a parent's version or the order alone moves nothing.
    """
    # The import raises a child's version when its set of parents changes, never when a parent's version moves.
    parents = {value if is_element_form(value) else parse_link(value).id for value in requirement.derived_from}
    return canonical_digest(
        {
            "id": requirement.id,
            "version": requirement.version,
            "title": requirement.title,
            "description": requirement.description,
            "asil": requirement.asil,
            "req_type": requirement.req_type,
            "derived_from": sorted(parents),
        }
    )


def context_fingerprint(requirement: Requirement, answers: RequirementsImportAnswers) -> str:
    """Return the digest of what a part hands the AI of *requirement* beside its link fingerprint's fields.

    That is its ``team_fields``, :func:`~swcraft_tools.requirements_answers.context_fields` under the import's
    *answers*, as ``[name, value]`` pairs in the order a part lists them; the title, description and ``asil`` a part
    hands are the link fingerprint's. A proposal made for other team fields is proposed again unless approved.
    """
    return canonical_digest([[name, value] for name, value in context_fields(requirement, answers).items()])


# ---------------------------------------------------------------------------
# The two files' models
# ---------------------------------------------------------------------------

_STRICT = ConfigDict(strict=True, extra="forbid", frozen=True)


def _exactly(expected: object) -> BeforeValidator:
    """A constant that refuses an equal value of another JSON type (Pydantic's ``Literal`` takes ``true`` for ``1``)."""

    def check(value: object) -> object:
        if type(value) is not type(expected) or value != expected:
            raise ValueError(f"must be {json.dumps(expected)}")
        return value

    return BeforeValidator(check)


_One = Annotated[Literal[1], _exactly(1)]
_True = Annotated[Literal[True], _exactly(True)]
_Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
_Text = Annotated[str, Field(min_length=1)]
_Version = Annotated[int, Field(ge=1)]
_Token = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


#: A topic's characters: one line, no control character and no line or paragraph separator.
TOPIC_PATTERN: Final = r"^[^\x00-\x1f\x7f-\x9f\u2028\u2029]+$"
_Topic = Annotated[str, Field(min_length=1, max_length=TOPIC_LENGTH, pattern=TOPIC_PATTERN)]
_Kind = Literal[
    "swc", "port", "runnable", "interface", "composition", "task", "processor", "core", "memory", "partition"
]


class Address(BaseModel):
    """An element's address: ``{kind, owner, name}``, ``owner`` naming the component of a port or a runnable."""

    model_config = _STRICT

    kind: _Kind
    owner: str | None
    name: _Text

    @model_validator(mode="after")
    def _owner_matches_kind(self) -> Address:
        kind = self.kind
        if kind in _OWNED_KINDS and not self.owner:
            raise ValueError(f"a {kind} names its component in 'owner'")
        if kind not in _OWNED_KINDS and self.owner is not None:
            raise ValueError(f"a {kind} has no owner: 'owner' is null")
        return self

    def target(self) -> TargetAddress:
        """Return the address as the kept leaves spell it."""
        return TargetAddress(self.kind, self.owner, self.name)


#: The optional slots of the store's objects: present with a value or absent.
_OPTIONAL_SLOTS: Final = (
    "group",
    "unclear",
    "instead",
    "applied",
    "stale",
    "topic",
    "context",
)


class _NeverNull(BaseModel):
    """An object whose optional slots are present with a value or absent, never ``null``."""

    model_config = _STRICT

    @model_validator(mode="before")
    @classmethod
    def _optional_slots_are_not_null(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in _OPTIONAL_SLOTS:
                if key in data and data[key] is None:
                    raise ValueError(f"'{key}' is never null: omit the key instead")
        return data


class Group(_NeverNull):
    """A proposal's group: its element (``None`` for *no element*), why, and the topic it was handed in under."""

    target: Address | None
    reason: _Text
    topic: _Topic | None = None


_TOPIC = TypeAdapter(_Topic)


def is_topic(text: str) -> bool:
    """Return whether *text* is a topic as the proposals file holds one: one line of 1 to TOPIC_LENGTH characters."""
    try:
        _TOPIC.validate_python(text)
    except ValidationError:
        return False
    return True


class Candidate(BaseModel):
    """One element an unclear proposal names, and why."""

    model_config = _STRICT

    target: Address
    reason: _Text


class Proposal(_NeverNull):
    """The AI's proposal for one requirement, at the version, link and context fingerprints its part was issued with.

    ``context`` is :func:`context_fingerprint`; a proposal without it was made for no known team fields.
    """

    requirement: _Text
    version: _Version
    fingerprint: _Digest
    by: Literal["ai"]
    context: _Digest | None = None
    group: Group | None = None
    unclear: Annotated[list[Candidate], Field(min_length=2, max_length=3)] | None = None

    @model_validator(mode="after")
    def _group_or_unclear(self) -> Proposal:
        if (self.group is None) == (self.unclear is None):
            raise ValueError("a proposal holds either 'group' or 'unclear'")
        return self


class IssuedRequirement(_NeverNull):
    """A requirement of the open part, at the version, link and context fingerprints the part was issued with."""

    requirement: _Text
    version: _Version
    fingerprint: _Digest
    context: _Digest | None = None


class OpenPart(BaseModel):
    """The part handed out and not yet handed in: its token and its requirements."""

    model_config = _STRICT

    token: _Token
    requirements: Annotated[list[IssuedRequirement], Field(min_length=1)]


class HandedPart(BaseModel):
    """A part handed in: its token, its requirements, the client and the model it says it runs."""

    model_config = _STRICT

    token: _Token
    requirements: Annotated[list[_Text], Field(min_length=1)]
    client: _Text | None
    model: Annotated[str, Field(min_length=1, max_length=MODEL_STATEMENT_LENGTH)]


class ProposalsFile(BaseModel):
    """``<stem>.proposals.json``, ``formatVersion 1``."""

    model_config = _STRICT

    kind: Literal["requirement-link-proposals"]
    formatVersion: _One  # noqa: N815 -- the file's own key
    document: _Text | None
    proposals: list[Proposal]
    parts: list[HandedPart]
    openPart: OpenPart | None  # noqa: N815


def empty_proposals(document: str | None) -> ProposalsFile:
    """Return the proposals file of *document* holding nothing: no proposal, part or open part."""
    return ProposalsFile(
        kind="requirement-link-proposals",
        formatVersion=1,
        document=document,
        proposals=[],
        parts=[],
        openPart=None,
    )


class Approval(_NeverNull):
    """A person's approval of one link of a requirement: its element (``None`` for *no element*), with Apply's marks.

    ``instead`` names the AI's element the approval decides against: with a ``target`` it moves that link there, with
    ``target`` ``None`` it takes only that link away.
    """

    requirement: _Text
    version: _Version
    fingerprint: _Digest
    target: Address | None
    proposedBy: Literal["ai", "person"]  # noqa: N815
    instead: Address | None = None
    applied: _True | None = None
    stale: _Text | None = None

    @model_validator(mode="after")
    def _marks(self) -> Approval:
        if self.applied is not None and self.stale is not None:
            raise ValueError("an approval is either applied or stale, never both")
        if self.target is None and (self.applied is not None or self.stale is not None):
            raise ValueError("an approval of no element writes nothing, so it carries neither 'applied' nor 'stale'")
        return self


class ApprovalsFile(_NeverNull):
    """``<stem>.approvals.json``, ``formatVersion 1``."""

    kind: Literal["requirement-link-approvals"]
    formatVersion: _One  # noqa: N815
    document: _Text | None
    approvals: list[Approval]


def approval_slot(approval: Approval) -> Address | None:
    """Return the link *approval* decides: its ``instead`` when given, else its ``target``."""
    return approval.instead if approval.instead is not None else approval.target


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

#: The slots every proposal of one requirement shares: they come from one part.
_PART_SLOTS: Final = ("version", "fingerprint", "context")


def _refuse_mixed_proposals(file: str, proposals: ProposalsFile) -> None:
    """Refuse a requirement's proposals unless each is a group of another element, all from one part."""
    first: dict[str, int] = {}
    named: dict[tuple[str, TargetAddress], int] = {}
    entries = proposals.proposals
    for number, proposal in enumerate(entries):
        requirement = proposal.requirement
        group = proposal.group
        if requirement in first:
            earlier = first[requirement]
            other = entries[earlier]
            elsewhere = f"'{requirement}' is proposed at {pointer('proposals', earlier)} too"
            if group is None or other.group is None:
                at = pointer("proposals", number, "group" if group is not None else "unclear")
                raise StoreFileError(file, at, f"{elsewhere}: an unclear proposal stands alone")
            if group.target is None or other.group.target is None:
                at = pointer("proposals", number, "group", "target")
                raise StoreFileError(file, at, f"{elsewhere}: a proposal of no element stands alone")
            mine = (proposal.version, proposal.fingerprint, proposal.context)
            theirs = (other.version, other.fingerprint, other.context)
            for slot, value, held in zip(_PART_SLOTS, mine, theirs, strict=True):
                if value != held:
                    raise StoreFileError(
                        file,
                        pointer("proposals", number, slot),
                        f"{elsewhere}, with another {slot}: a requirement's proposals come from one part",
                    )
        else:
            first[requirement] = number
        if group is not None and group.target is not None:
            key = (requirement, group.target.target())
            if key in named:
                raise StoreFileError(
                    file,
                    pointer("proposals", number, "group", "target"),
                    f"this element is {pointer('proposals', named[key], 'group', 'target')} already: "
                    "a requirement's proposals name an element once",
                )
            named[key] = number


def _refuse_mixed_approvals(file: str, approvals: ApprovalsFile) -> None:
    """Refuse two approvals of one link or one element of a requirement, and a lone *no element* beside another."""
    first: dict[str, int] = {}
    whole: dict[str, int] = {}
    slots: dict[tuple[str, TargetAddress | None], int] = {}
    targets: dict[tuple[str, TargetAddress], int] = {}
    for number, approval in enumerate(approvals.approvals):
        requirement = approval.requirement
        instead = approval.instead
        if instead is not None and instead == approval.target:
            raise StoreFileError(
                file, pointer("approvals", number, "instead"), "it names the target: 'instead' names another element"
            )
        slot = approval_slot(approval)
        if requirement in whole or (slot is None and requirement in first):
            earlier = whole.get(requirement, first[requirement])
            raise StoreFileError(
                file,
                pointer("approvals", number, "target" if slot is None else "requirement"),
                f"'{requirement}' is approved at {pointer('approvals', earlier)} too: "
                "an approval of no element without 'instead' stands alone",
            )
        first.setdefault(requirement, number)
        if slot is None:
            whole[requirement] = number
            continue
        slot_key = (requirement, slot.target())
        if slot_key in slots:
            raise StoreFileError(
                file,
                pointer("approvals", number, "instead" if instead is not None else "target"),
                f"this link is decided at {pointer('approvals', slots[slot_key])} already: "
                "one approval per link of a requirement",
            )
        slots[slot_key] = number
        if approval.target is not None:
            target_key = (requirement, approval.target.target())
            if target_key in targets:
                raise StoreFileError(
                    file,
                    pointer("approvals", number, "target"),
                    f"this element is approved at {pointer('approvals', targets[target_key])} already: "
                    "a requirement's approvals name an element once",
                )
            targets[target_key] = number


def _refuse_repeated_candidates(file: str, proposals: ProposalsFile) -> None:
    for number, proposal in enumerate(proposals.proposals):
        named: dict[TargetAddress, int] = {}
        for index, candidate in enumerate(proposal.unclear or ()):
            address = candidate.target.target()
            if address in named:
                raise StoreFileError(
                    file,
                    pointer("proposals", number, "unclear", index, "target"),
                    f"this element is unclear/{named[address]} already: an unclear proposal names distinct elements",
                )
            named[address] = index


def _refuse_repeated(file: str, named: Iterable[tuple[str, str]], sentence: str) -> None:
    """Refuse the second of two entries naming one value: *named* holds ``(pointer, value)`` pairs, in file order."""
    seen: dict[str, str] = {}
    for at, value in named:
        if value in seen:
            raise StoreFileError(file, at, f"'{value}' is at {seen[value]} already: {sentence}")
        seen[value] = at


def _refuse_inconsistent_parts(file: str, proposals: ProposalsFile) -> None:
    """The rules of the parts the schema cannot state: one token per part, and an open part's ids each once."""
    tokens = [(pointer("parts", number, "token"), part.token) for number, part in enumerate(proposals.parts)]
    opened = proposals.openPart
    if opened is not None:
        tokens.append((pointer("openPart", "token"), opened.token))
    _refuse_repeated(file, tokens, "a token names one part")
    if opened is None:
        return
    issued = [
        (pointer("openPart", "requirements", number, "requirement"), entry.requirement)
        for number, entry in enumerate(opened.requirements)
    ]
    _refuse_repeated(file, issued, "a part holds a requirement once")


def parse_proposals(data: bytes, file: str) -> ProposalsFile:
    """Return the proposals file *data* holds, or raise the :class:`StoreFileError` refusing it, naming *file*."""
    document = load_object(data, file, StoreFileError)
    try:
        proposals = ProposalsFile.model_validate(document)
    except ValidationError as exc:
        raise validation_refusal(file, exc, document, StoreFileError) from None
    _refuse_mixed_proposals(file, proposals)
    _refuse_repeated_candidates(file, proposals)
    _refuse_inconsistent_parts(file, proposals)
    return proposals


def parse_approvals(data: bytes, file: str) -> ApprovalsFile:
    """Return the approvals file *data* holds, or raise the :class:`StoreFileError` refusing it, naming *file*."""
    document = load_object(data, file, StoreFileError)
    try:
        approvals = ApprovalsFile.model_validate(document)
    except ValidationError as exc:
        raise validation_refusal(file, exc, document, StoreFileError) from None
    _refuse_mixed_approvals(file, approvals)
    return approvals


_Content = TypeVar("_Content", ProposalsFile, ApprovalsFile)


@dataclass(frozen=True)
class Stored(Generic[_Content]):
    """A store file as read: its project-relative name, its bytes and its content."""

    file: str
    data: bytes
    content: _Content


def store_directory(project: SwcraftProject) -> Path:
    """Return the store's directory: ``requirement-links/`` in the project directory."""
    return Path(project.resolved_project_root) / LINKS_STORE_DIRECTORY


def store_file_name(stem: str, suffix: str) -> str:
    """Return a store file's project-relative name."""
    return f"{LINKS_STORE_DIRECTORY}/{stem}{suffix}"


def _read_bytes(project: SwcraftProject, stem: str, suffix: str) -> tuple[str, bytes | None]:
    file = store_file_name(stem, suffix)
    try:
        return file, (store_directory(project) / f"{stem}{suffix}").read_bytes()
    except FileNotFoundError:
        return file, None
    except OSError as exc:
        raise StoreFileError(file, "", f"cannot be read ({exc.strerror or type(exc).__name__})") from None


def _refuse_foreign_document(file: str, stem: str, document: str | None) -> None:
    if document_stem(document) != stem:
        raise StoreFileError(
            file, "/document", f"{_document_words(document)} has the stem '{document_stem(document)}', not '{stem}'"
        )


def stored_proposals(stem: str, data: bytes) -> ProposalsFile:
    """Return the proposals file *data*, the document *stem*'s file's bytes, holds.

    Raises:
        StoreFileError: *data* is no proposals file, or the document it names has another stem.
    """
    file = store_file_name(stem, PROPOSALS_SUFFIX)
    content = parse_proposals(data, file)
    _refuse_foreign_document(file, stem, content.document)
    return content


def read_proposals(project: SwcraftProject, stem: str) -> Stored[ProposalsFile] | None:
    """Read the document *stem*'s proposals file; ``None`` when it is absent."""
    file, data = _read_bytes(project, stem, PROPOSALS_SUFFIX)
    if data is None:
        return None
    return Stored(file, data, stored_proposals(stem, data))


def read_approvals(project: SwcraftProject, stem: str) -> Stored[ApprovalsFile] | None:
    """Read the document *stem*'s approvals file; ``None`` when it is absent."""
    file, data = _read_bytes(project, stem, APPROVALS_SUFFIX)
    if data is None:
        return None
    content = parse_approvals(data, file)
    _refuse_foreign_document(file, stem, content.document)
    return Stored(file, data, content)


# ---------------------------------------------------------------------------
# One requirement's links
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredRequirement:
    """What a document's store holds of one requirement: its proposal entries and its approvals."""

    proposals: tuple[Proposal, ...] = ()
    approvals: tuple[Approval, ...] = ()


_Entry = TypeVar("_Entry", Proposal, Approval)


def by_requirement(entries: Iterable[_Entry]) -> dict[str, list[_Entry]]:
    """Return *entries* by requirement id, each requirement's in the order given."""
    grouped: dict[str, list[_Entry]] = {}
    for entry in entries:
        grouped.setdefault(entry.requirement, []).append(entry)
    return grouped


def stored_requirements(
    proposals: ProposalsFile | None, approvals: ApprovalsFile | None
) -> dict[str, StoredRequirement]:
    """Return a document's store entries by requirement id, each requirement's in file order.

    *proposals* and *approvals* are the document's files as read, ``None`` when absent or unread. A requirement
    neither file names is not listed: it is ``StoredRequirement()``.
    """
    proposed = by_requirement(proposals.proposals if proposals is not None else ())
    approved = by_requirement(approvals.approvals if approvals is not None else ())
    return {
        identifier: StoredRequirement(tuple(proposed.get(identifier, ())), tuple(approved.get(identifier, ())))
        for identifier in sorted(proposed.keys() | approved.keys(), key=id_order_key)
    }


@dataclass(frozen=True)
class RequirementSlots:
    """One requirement's links as :func:`requirement_slots` decides them; every address list in the address order.

    ``ai`` holds the elements of its group proposals that hold, *no element* excepted. A ``whole`` requirement is
    one row decided as a whole, and its ``slots`` are empty; any other has a slot per link: each of ``ai``, each
    approval's (:func:`approval_slot_in`) and each ``own`` model link, but an element a link was moved to. ``own``
    holds the model links that are the requirement's own, ``blocking`` the others, which keep every approval of it
    from being written.
    """

    ai: tuple[TargetAddress, ...]
    whole: bool
    slots: tuple[TargetAddress, ...]
    own: tuple[TargetAddress, ...]
    blocking: tuple[TargetAddress, ...]


def approval_slot_in(approval: Approval, ai: Collection[TargetAddress]) -> TargetAddress | None:
    """Return the link *approval* decides among *ai*: its ``instead`` when that names one, else its target.

    An ``instead`` of an element no longer in *ai* counts as none, so one link is never two slots; ``None`` is
    *no element*.
    """
    instead = approval.instead
    if instead is not None and instead.target() in ai:
        return instead.target()
    return None if approval.target is None else approval.target.target()


def proposal_targets(proposal: Proposal) -> list[Address | None]:
    """Return the elements *proposal* names: its group's, or each candidate's; ``None`` is *no element*."""
    if proposal.group is not None:
        return [proposal.group.target]
    return [candidate.target for candidate in proposal.unclear or ()]


def _proposal_holds(proposal: Proposal, fingerprint: str, held: Collection[TargetAddress]) -> bool:
    """Return whether *proposal* reads its requirement at *fingerprint* and names only elements of *held*."""
    return proposal.fingerprint == fingerprint and all(
        target is None or target.target() in held for target in proposal_targets(proposal)
    )


def requirement_slots(
    stored: StoredRequirement, fingerprint: str, held: Collection[TargetAddress], linked: Iterable[TargetAddress]
) -> RequirementSlots:
    """Return what one requirement's links are: whole or a slot per link, and which model links are its own.

    *stored* is the requirement as its document's store holds it, *fingerprint* its link fingerprint now, *held*
    every element of the model the AI may propose (stubs excepted) and *linked* every element whose ``satisfies``
    names it. A proposal holds at *fingerprint* when every element it names is in *held*.

    The requirement is whole when its one approval, without an ``instead`` that names an element of ``ai``, is of an
    element not in ``ai`` (*no element* included), or when a model link is not its own.
    A model link of element E is its own when no approval names E as ``instead`` and either an approval's target is
    E, or E is in ``ai`` while ``ai`` holds two elements or more and the requirement is not whole by its one approval.
    The element an approval moves a link of ``ai`` to is that link's, never a slot of its own.
    """
    entries = stored.proposals
    ai = tuple(
        sorted(
            {
                entry.group.target.target()
                for entry in entries
                if entry.group is not None
                and entry.group.target is not None
                and _proposal_holds(entry, fingerprint, held)
            },
            key=address_order_key,
        )
    )
    links = sorted(set(linked), key=address_order_key)
    approvals = stored.approvals
    decided = [approval_slot_in(approval, ai) for approval in approvals]
    by_one = len(approvals) == 1 and decided[0] not in ai
    moved_away = {approval.instead.target() for approval in approvals if approval.instead is not None}
    targets = {approval.target.target() for approval in approvals if approval.target is not None}
    own = tuple(
        link
        for link in links
        if link not in moved_away and (link in targets or (link in ai and len(ai) > 1 and not by_one))
    )
    blocking = tuple(link for link in links if link not in own)
    if by_one or blocking:
        return RequirementSlots(ai, True, (), own, blocking)
    moved_to = {
        approval.target.target()
        for approval, slot in zip(approvals, decided, strict=True)
        if approval.target is not None and slot != approval.target.target()
    }
    every = {*ai, *(slot for slot in decided if slot is not None), *own} - moved_to
    return RequirementSlots(ai, False, tuple(sorted(every, key=address_order_key)), own, blocking)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


_EntryOrder = tuple[tuple[str, str], bool, tuple[int, str, str, int, str, str] | tuple[()]]


def _entry_order_key(requirement: str, address: Address | None) -> _EntryOrder:
    """The entries' order: the requirement id order, then the address order of *address*, none first."""
    if address is None:
        return (id_order_key(requirement), False, ())
    return (id_order_key(requirement), True, address_order_key(address.target()))


def _canonical_bytes(file: ProposalsFile | ApprovalsFile) -> bytes:
    """*file*'s canonical bytes: sorted keys, an unset optional slot absent, two-space indented, UTF-8 as written."""
    document = file.model_dump(mode="json", exclude_defaults=True)
    return (dump_json(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def proposals_bytes(proposals: ProposalsFile) -> bytes:
    """Return the canonical bytes of *proposals*: sorted keys, the proposals in the requirement id order.

    A requirement's several proposals follow the address order of their elements.
    """
    ordered = sorted(
        proposals.proposals,
        key=lambda entry: _entry_order_key(entry.requirement, entry.group.target if entry.group else None),
    )
    return _canonical_bytes(proposals.model_copy(update={"proposals": ordered}))


def approvals_bytes(approvals: ApprovalsFile) -> bytes:
    """Return the canonical bytes of *approvals*: sorted keys, the approvals in the requirement id order.

    A requirement's several approvals follow the address order of the link each decides (:func:`approval_slot`), an
    approval of no element without ``instead`` first.
    """
    ordered = sorted(approvals.approvals, key=lambda entry: _entry_order_key(entry.requirement, approval_slot(entry)))
    return _canonical_bytes(approvals.model_copy(update={"approvals": ordered}))


def ensure_ignored(directory: Path) -> None:
    """Write the store *directory*'s ``.gitignore`` of ``*`` if it is missing."""
    try:
        with open_new(directory / GITIGNORE_FILE, binary=True) as ignore:
            ignore.write(GITIGNORE_BYTES)
    except FileExistsError:
        pass


def ensure_store(project: SwcraftProject) -> Path:
    """Create the store's directory if needed, and its ``.gitignore`` of ``*`` if missing; return the directory."""
    directory = store_directory(project)
    directory.mkdir(exist_ok=True)
    ensure_ignored(directory)
    return directory


def lock_name(stem: str, suffix: str = APPROVALS_SUFFIX) -> str:
    """Return the file name of the lock of the document *stem*'s file of *suffix* in the store.

    The approvals file's is ``.<stem>.lock``, the one the tab and ``swcraft links apply`` take; the proposals file's
    is ``.<stem>.proposals.lock``, so a hand-in and a person's approval never wait on each other. A stem holds no
    ``.``, so no two names meet.

    Raises:
        ValueError: *suffix* is neither file's.
    """
    if suffix == APPROVALS_SUFFIX:
        return f".{stem}.lock"
    if suffix == PROPOSALS_SUFFIX:
        return f".{stem}.proposals.lock"
    raise ValueError(f"no file of the links store ends in {suffix!r}")


def _age(path: Path) -> float | None:
    """Return the seconds since *path* was modified, ``None`` when it cannot be read (gone, or busy on Windows)."""
    try:
        return time.time() - path.lstat().st_mtime
    except OSError:
        return None


def _create_lock(path: Path) -> str | None:
    """Create *path* exclusively holding a fresh random token and return it; ``None`` when any entry is at the name."""
    token = secrets.token_hex(16)
    try:
        new = open_new(path)
    except FileExistsError:
        return None
    except PermissionError:
        # Windows refuses a create over a file deleted while still open (delete pending), whose name is still
        # listed: that is a lock being freed, so held; with no entry at the name the error is a real one.
        if path.name in os.listdir(path.parent):
            return None
        raise
    # Outside the handler: a failing write or close is this run's own error, never another holder's lock.
    with new as stream:
        stream.write(token)
    return token


def _release(path: Path, token: str) -> None:
    """Remove the lock *path* while it still holds *token*; an unreadable or other content leaves it to go dead.

    The token is compared, never the file's identity, because a system may give a removed file's inode to the next
    file created. Reading and removing are two steps: a lock taken over in between, which only a holder past
    :data:`DEAD_LOCK_SECONDS` allows, is still removed.
    """
    expected = token.encode("ascii")
    with contextlib.suppress(OSError):
        with path.open("rb") as stream:
            held = stream.read(len(expected) + 1)
        if held == expected:
            path.unlink()


def _take(path: Path) -> str | None:
    """Take the lock *path* and return its token; ``None`` when it is held.

    A lock older than :data:`DEAD_LOCK_SECONDS` is taken over under its takeover marker (*path* with
    :data:`TAKEOVER_SUFFIX`, itself taken by this rule): only the marker's holder removes a lock it did not create,
    and only after it has found the lock dead again under the marker, so a lock created since is never removed by
    the taker, unless the dead lock's holder is still alive past :data:`DEAD_LOCK_SECONDS` (the stated limit): it may
    free its lock between the second look and the removal, and a third writer create the one removed.
    """
    created = _create_lock(path)
    if created is not None:
        return created
    age = _age(path)
    if age is None or age <= DEAD_LOCK_SECONDS:
        return None
    marker = path.with_name(path.name + TAKEOVER_SUFFIX)
    holding = _take(marker)
    if holding is None:
        return None
    try:
        again = _age(path)
        if again is not None:
            if again <= DEAD_LOCK_SECONDS:
                return None  # taken over, or freed and taken, since the first look
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                return None  # busy (Windows): refused, nothing removed
        return _create_lock(path)
    finally:
        _release(marker, holding)


@contextmanager
def held_locks(directory: Path, files: Sequence[tuple[str, str]], suffix: str = APPROVALS_SUFFIX) -> Iterator[None]:
    """Hold the lock of each file of *suffix* of *files*, ``(stem, project-relative file name)``, in order; free them.

    A lock is taken by :func:`_take`, a dead one taken over; each is freed only while it is still this holder's.

    Raises:
        StoreWriteRefusal: a lock is held already, naming that document's file; every lock taken so far is freed.
    """
    taken: list[tuple[Path, str]] = []
    try:
        for stem, file in files:
            held = lock_name(stem, suffix)
            created = _take(directory / held)
            if created is None:
                raise StoreWriteRefusal(
                    file, f"another write of this document is under way ({LINKS_STORE_DIRECTORY}/{held} exists)"
                )
            taken.append((directory / held, created))
        yield
    finally:
        for lock, created in taken:
            _release(lock, created)


_Result = TypeVar("_Result")


def update_store_file(
    project: SwcraftProject,
    stem: str,
    suffix: str,
    change: Callable[[bytes | None], tuple[bytes | None, _Result]],
) -> _Result:
    """Hand the document *stem*'s file's bytes to *change*; write what it returns under the file's lock.

    *change* gets the bytes on disk (``None``: absent) and returns the bytes to write (``None``: none) and the
    result. It runs first without the lock, which a change writing nothing never takes; one that writes takes the
    lock (:func:`lock_name`) and reads the file again, and when its bytes moved meanwhile *change* runs again on them
    under the lock. An exception it raises leaves the file unchanged and frees the lock. Return *change*'s result.

    Raises:
        StoreWriteRefusal: the lock is held; the file is unchanged.
    """
    file = store_file_name(stem, suffix)
    _, read = _read_bytes(project, stem, suffix)
    data, result = change(read)
    if data is None:
        return result
    directory = ensure_store(project)
    sibling = directory / f".{stem}{suffix}.{os.urandom(8).hex()}.tmp"
    with held_locks(directory, [(stem, file)], suffix):
        try:
            _, current = _read_bytes(project, stem, suffix)
            if current != read:
                data, result = change(current)
            if data is not None:
                with open_new(sibling, binary=True) as written:
                    written.write(data)
                os.replace(sibling, directory / f"{stem}{suffix}")
        finally:
            sibling.unlink(missing_ok=True)
    return result


def store_stems(project: SwcraftProject, suffix: str) -> list[str]:
    """Return the stem of every store file ending in *suffix*, in the stem order; none when there is no store.

    A name starting with a dot is left out: no document's stem starts with one, and every writer's sibling ends in
    ``.tmp``.
    """
    directory = store_directory(project)
    if not directory.is_dir():
        return []
    names = (entry.name for entry in directory.iterdir())
    return sorted(name[: -len(suffix)] for name in names if not name.startswith(".") and name.endswith(suffix))


# ---------------------------------------------------------------------------
# The link view
# ---------------------------------------------------------------------------


def full_name(address: TargetAddress) -> str:
    """Return an element's full name: ``Owner.name`` for a port or a runnable, its name otherwise."""
    owner, name = address.owner, address.name
    return name if owner is None else f"{owner}.{name}"


def element_label(address: TargetAddress | None) -> str:
    """Return the label a person reads: ``kind:Name`` or ``kind:Owner.name``, and ``none`` for *no element*.

    It names one element of the model because the link view refuses a model with an ambiguous identity and two
    elements of one label (:func:`_refuse_colliding_labels`).
    """
    if address is None:
        return NO_ELEMENT_LABEL
    kind = address.kind
    return f"{kind}:{full_name(address)}"


def element_details(element: Any) -> dict[str, Any]:
    """Return *element*'s description and, for a component, the names of its ports and runnables."""
    details: dict[str, Any] = {"description": element.description}
    if isinstance(element, SWComponent):
        details["ports"] = [port.name for port in element.ports]
        details["runnables"] = [runnable.name for runnable in element.runnables]
    return details


def _element_entry(address: TargetAddress, element: Any) -> dict[str, Any]:
    return {
        "address": address.to_json(),
        "kind": address.kind,
        "label": element_label(address),
        "fullName": full_name(address),
        **element_details(element),
    }


def _requirement_entry(
    requirement: Requirement, links: list[dict[str, Any]], answers: RequirementsImportAnswers
) -> dict[str, Any]:
    """One requirement: what the tab shows of it, its link and context fingerprints and its links in the model.

    The filled fields ``asil``, ``derived_from``, ``document``, ``revision`` and ``delivered`` are absent when empty.
    ``delivered`` is a list of ``{name, value}`` in :func:`~swcraft_tools.requirements_answers.kept_fields`' order
    under the *answers* of the requirement's ``import_source``: a list, because not every JSON reader keeps an
    object's key order.
    """
    entry: dict[str, Any] = {
        "id": requirement.id,
        "title": requirement.title,
        "description": requirement.description,
        "version": requirement.version,
        "fingerprint": link_fingerprint(requirement),
        "context": context_fingerprint(requirement, answers),
        "links": links,
    }
    document = document_of(requirement)
    if document is not None:
        entry["document"] = document
    if requirement.asil is not None:
        entry["asil"] = requirement.asil
    if requirement.derived_from:
        entry["derived_from"] = list(requirement.derived_from)
    if requirement.revision:
        entry["revision"] = requirement.revision
    source = requirement.import_source
    kept = kept_fields(requirement.delivered, answers.sources.get(source) if source is not None else None)
    if kept:
        entry["delivered"] = [{"name": name, "value": value} for name, value in kept.items()]
    return entry


#: Each requirement id a ``satisfies`` member names, with the members' targets and versions.
_Sites = Mapping[str, set[tuple[TargetAddress, int | None]]]


def _model_links(sites: _Sites, identifiers: frozenset[str]) -> dict[str, list[dict[str, Any]]]:
    """Map each requirement of *identifiers* to the ``satisfies`` members naming it, in the address order.

    *sites* is :func:`~swcraft_tools.link_identity.requirement_link_sites`' -- a member at any version counts, and
    so does one held by an external stub; an element-form member names no requirement.
    """
    return {
        identifier: [
            {"element": element_label(address), "version": version}
            for address, version in sorted(
                links, key=lambda link: (address_order_key(link[0]), link[1] is None, link[1] or 0)
            )
        ]
        for identifier, links in sites.items()
        if identifier in identifiers
    }


def _stub_addresses(state: ModelState) -> Iterator[TargetAddress]:
    """Yield every external stub's address: a stub component with its ports and runnables, an external interface."""
    for component in state["swc"]:
        if component.external:
            yield TargetAddress("swc", None, component.name)
            yield from (TargetAddress("port", component.name, port.name) for port in component.ports)
            yield from (TargetAddress("runnable", component.name, runnable.name) for runnable in component.runnables)
    for interface in state["interfaces"]:
        if isinstance(interface, ExternalInterface):
            yield TargetAddress("interface", None, interface.name)


def _refuse_colliding_labels(addresses: Iterable[TargetAddress], refused: str) -> None:
    """Raise :class:`LabelCollisionError` for the first two of *addresses*, in the address order, of one label.

    *addresses* are the model's elements and stubs; a store entry naming an element the model no longer holds is
    not compared, so its problem sentence may spell the label of an element the model holds.
    """
    seen: dict[str, TargetAddress] = {}
    for address in sorted(set(addresses), key=address_order_key):
        first = seen.setdefault(element_label(address), address)
        if first != address:
            raise LabelCollisionError(element_label(address), first, address, refused=refused)


@dataclass(frozen=True)
class _DocumentModel:
    """What the model holds of one document: its requirements by id, every element a link may name, and the stubs.

    ``declared`` is every requirement id of the model, stubs excepted, whatever its document; ``held`` every element
    that can carry ``satisfies`` and ``proposable`` those of them the AI may propose (:data:`PROPOSED_KINDS`);
    ``linked`` each requirement id a ``satisfies`` member names, with the elements naming it; ``older`` those of the
    elements with a member naming an older version of it than it has now.
    """

    requirements: dict[str, Requirement]
    declared: frozenset[str]
    held: frozenset[TargetAddress]
    proposable: frozenset[TargetAddress]
    stubs: frozenset[TargetAddress]
    linked: Mapping[str, frozenset[TargetAddress]]
    older: Mapping[str, frozenset[TargetAddress]]

    def problem(
        self, file: str, entry: Proposal | Approval, targets: Iterable[Address | None], changed: str | None
    ) -> str:
        """Return the sentence refusing *entry* of *file*, or ``""`` when it still holds against the model.

        *changed* is the clause for a requirement whose link fingerprint differs from *entry*'s; ``None`` is for an
        applied approval, whose link is the model's: its requirement is not compared and may be in another document.
        A proposal of an element the AI may not propose no longer holds, nor does an approval of one of
        :data:`NEVER_LINKED_KINDS`, an applied one once the model no longer links it, as Apply re-checks it.
        """
        identifier = entry.requirement
        requirement = self.requirements.get(identifier)
        if requirement is None and (changed is not None or identifier not in self.declared):
            return f"{file}: '{identifier}' is not a requirement of this document any more"
        if requirement is not None and changed is not None and entry.fingerprint != link_fingerprint(requirement):
            return f"{file}: '{identifier}' {changed}"
        for target in targets:
            address = None if target is None else target.target()
            if address is not None and isinstance(entry, Approval) and self._never_linked(changed, identifier, address):
                return f"{file}: '{identifier}' names {element_label(address)}: {NEVER_LINKED}"
            if address in self.stubs:
                return f"{file}: '{identifier}' names {element_label(address)}, an external stub, which is never linked"
            if address is not None and address not in self.held:
                return f"{file}: '{identifier}' names {element_label(address)}, which the model no longer holds"
            if isinstance(entry, Proposal) and address is not None and address not in self.proposable:
                return f"{file}: '{identifier}' names {element_label(address)}, which the AI does not propose"
        return ""

    def _never_linked(self, changed: str | None, identifier: str, address: TargetAddress) -> bool:
        """Return whether an approval of *identifier* names a kind never linked, held or not, and is not the model's.

        An applied approval (*changed* ``None``) whose link the model holds is the model's, which stays.
        """
        if address.kind not in NEVER_LINKED_KINDS:
            return False
        return changed is not None or address not in self.linked.get(identifier, frozenset())


_APPROVED = "changed since you approved it"
_PROPOSED = "changed since it was proposed"


def _read_or_problem(
    reader: Callable[[SwcraftProject, str], Stored[_Content] | None],
    project: SwcraftProject,
    stem: str,
    problems: list[str],
) -> _Content | None:
    try:
        stored = reader(project, stem)
    except StoreFileError as exc:
        problems.append(str(exc))
        return None
    return None if stored is None else stored.content


#: How the link view counts a requirement: by the first of these that holds, or not at all.
_Count = Literal["approved", "proposed", "unclear"]


def _count(
    slots: RequirementSlots, holding: Sequence[Approval], standing: Sequence[Proposal], older: Collection[TargetAddress]
) -> _Count | None:
    """Return how a requirement counts: *holding* its approvals that hold, *standing* its proposals that do.

    A requirement of two slots or more is approved when each slot is the slot of an approval that holds or an own
    model link of no member older than the requirement (*older*: the elements with such a member), as the tab
    decides each of its rows. Any other is approved when an approval holds and either each element of ``ai`` is the
    slot of one that holds, or it is whole by that one approval, of an element not in ``ai``. Otherwise it is
    proposed or unclear by its standing proposals.
    """
    decided = {approval_slot_in(approval, slots.ai) for approval in holding}
    if len(slots.slots) > 1:
        decided |= {link for link in slots.own if link not in older}
        if all(slot in decided for slot in slots.slots):
            return "approved"
    elif holding and (
        all(element in decided for element in slots.ai)
        or (slots.whole and len(holding) == 1 and decided.isdisjoint(slots.ai))
    ):
        return "approved"
    if standing:
        return "proposed" if standing[0].group is not None else "unclear"
    return None


def _requirement_states(
    project: SwcraftProject, stem: str, model: _DocumentModel
) -> tuple[dict[str, _Count | None], list[str]]:
    """Read one document's store against the model: how each requirement counts, by id, and what no longer holds.

    The problems are the approvals file's, then the proposals file's, in entry order. An approval holds when it is
    no problem and not marked stale; an ``applied`` one is not compared with its requirement, which may have moved
    to another document: the link it wrote is the model's now.
    """
    problems: list[str] = []
    approvals = _read_or_problem(read_approvals, project, stem, problems)
    holding: dict[str, list[Approval]] = {}
    for approval in approvals.approvals if approvals is not None else ():
        changed = None if approval.applied else _APPROVED
        problem = model.problem(store_file_name(stem, APPROVALS_SUFFIX), approval, (approval.target,), changed)
        if problem:
            problems.append(problem)
        elif approval.stale is None:
            holding.setdefault(approval.requirement, []).append(approval)
    proposals = _read_or_problem(read_proposals, project, stem, problems)
    standing: dict[str, list[Proposal]] = {}
    for proposal in proposals.proposals if proposals is not None else ():
        problem = model.problem(
            store_file_name(stem, PROPOSALS_SUFFIX), proposal, proposal_targets(proposal), _PROPOSED
        )
        if problem:
            problems.append(problem)
        else:
            standing.setdefault(proposal.requirement, []).append(proposal)
    stored = stored_requirements(proposals, approvals)
    counts: dict[str, _Count | None] = {}
    for identifier, requirement in model.requirements.items():
        entries = stored.get(identifier, StoredRequirement())
        linked = model.linked.get(identifier, frozenset())
        slots = requirement_slots(entries, link_fingerprint(requirement), model.proposable, linked)
        older = model.older.get(identifier, frozenset())
        counts[identifier] = _count(slots, holding.get(identifier, []), standing.get(identifier, []), older)
    return counts, problems


def _store_side(project: SwcraftProject, stem: str, model: _DocumentModel) -> tuple[dict[str, int], list[str]]:
    """Count what the store holds of one document that still holds against the model, and name what does not.

    ``requirements`` counts the document's requirements; ``approved``, ``proposed`` and ``unclear`` each requirement
    by its state (:func:`_requirement_states`), once whatever its links. The problems are its.
    """
    states, problems = _requirement_states(project, stem, model)
    counts = {"requirements": len(model.requirements), "approved": 0, "proposed": 0, "unclear": 0}
    for count in states.values():
        if count is not None:
            counts[count] += 1
    return counts, problems


def _orphan_problems(project: SwcraftProject, stems: set[str]) -> list[str]:
    """Name each proposals or approvals file of the store whose stem is no document's of the model."""
    orphans = [
        store_file_name(stem, suffix)
        for suffix in (PROPOSALS_SUFFIX, APPROVALS_SUFFIX)
        for stem in store_stems(project, suffix)
        if stem not in stems
    ]
    return [f"{file}: the model holds no requirement of this file's document" for file in sorted(orphans)]


@dataclass(frozen=True)
class LinkModel:
    """What a reader of links takes from the model: its requirements, documents, elements and stubs.

    ``requirements`` holds the requirements but the stubs, in the id order, and ``by_document`` the same by their
    document, in the document order; ``targets`` every element that can carry ``satisfies``, in the address order;
    ``held`` their addresses, ``proposable`` those the AI may propose (:data:`PROPOSED_KINDS`) and ``stubs`` the
    external stubs' addresses.
    """

    state: ModelState
    requirements: list[Requirement]
    stems: dict[str | None, str]
    by_document: dict[str | None, dict[str, Requirement]]
    targets: list[LinkableTarget]
    held: frozenset[TargetAddress]
    proposable: frozenset[TargetAddress]
    stubs: frozenset[TargetAddress]


def read_link_model(project: SwcraftProject, *, refused: str) -> LinkModel:
    """Read *project*'s model once for its links; *refused* names the reader in a refusal.

    Raises:
        AmbiguousIdentityError: the model declares a name an address or a requirement id is built from twice.
        LabelCollisionError: two elements of the model, stubs included, have one label.
        StemCollisionError: two documents have one stem.
    """
    model_root = project.resolved_model_root
    state = load_model_state(model_root)
    consistency = check_cross_layer_consistency(str(model_root), project.resolved_arxml_version)
    refuse_ambiguous_identities(consistency, refused=refused, naming="an element label")
    requirements = sorted(
        (requirement for requirement in state["requirements"] if not requirement.stub),
        key=lambda requirement: id_order_key(requirement.id),
    )
    stems = model_stems(state)
    by_document: dict[str | None, dict[str, Requirement]] = {document: {} for document in stems}
    for requirement in requirements:
        by_document[document_of(requirement)][requirement.id] = requirement
    targets = linkable_targets(state)
    held = frozenset(target.address for target in targets)
    stubs = frozenset(_stub_addresses(state))
    _refuse_colliding_labels(held | stubs, refused)
    proposable = frozenset(address for address in held if address.kind in PROPOSED_KINDS)
    return LinkModel(state, requirements, stems, by_document, targets, held, proposable, stubs)


def _document_models(model: LinkModel, sites: _Sites) -> dict[str | None, _DocumentModel]:
    """Return what *model* holds of each document, in the document order; *sites* its ``satisfies`` members."""
    declared = frozenset(requirement.id for requirement in model.requirements)
    linked = {identifier: frozenset(address for address, _version in links) for identifier, links in sites.items()}
    versions = {requirement.id: requirement.version for requirement in model.requirements}
    older = {
        identifier: frozenset(
            address for address, version in links if version is not None and version < versions.get(identifier, 0)
        )
        for identifier, links in sites.items()
    }
    return {
        document: _DocumentModel(members, declared, model.held, model.proposable, model.stubs, linked, older)
        for document, members in model.by_document.items()
    }


def link_view(project: SwcraftProject) -> dict[str, Any]:
    """Return ``swcraft links view``'s document, ``kind: "link-view"``, reading the model once and writing nothing.

    ``documents`` holds each document of the model's requirements (stubs excepted) in the document order, with its
    stem, its value and its counts; ``requirements`` each requirement in the id order (:func:`_requirement_entry`);
    ``elements`` each element a person may link, in the address order, with its label (:func:`element_label`): every
    element that can carry ``satisfies`` but those of :data:`NEVER_LINKED_KINDS`; and ``problems`` one sentence per
    store file that cannot be read, per entry that no longer holds against the model (its requirement gone or
    changed, an element gone, a proposal of an element the AI does not propose, an approval of a kind never linked),
    and per store file of no document.

    Raises:
        AmbiguousIdentityError: the model declares a name an address or a requirement id is built from twice.
        LabelCollisionError: two elements of the model, stubs included, have one label.
        StemCollisionError: two documents have one stem.
    """
    model = read_link_model(project, refused="the link view")
    requirements, stems = model.requirements, model.stems
    sites = requirement_link_sites(model.state.layers)
    links = _model_links(sites, frozenset(requirement.id for requirement in requirements))
    documents: list[dict[str, Any]] = []
    problems: list[str] = []
    for document, side in _document_models(model, sites).items():
        counts, found = _store_side(project, stems[document], side)
        counts["linked"] = sum(1 for identifier in side.requirements if identifier in links)
        documents.append({"stem": stems[document], "document": document, "counts": counts})
        problems += found
    problems += _orphan_problems(project, set(stems.values()))
    return {
        "kind": LINK_VIEW_KIND,
        "schemaVersion": LINK_VIEW_SCHEMA_VERSION,
        "documents": documents,
        "requirements": [
            _requirement_entry(requirement, links.get(requirement.id, []), project.requirements_import)
            for requirement in requirements
        ],
        "elements": [
            _element_entry(target.address, target.element)
            for target in model.targets
            if target.address.kind not in NEVER_LINKED_KINDS
        ],
        "problems": problems,
    }
