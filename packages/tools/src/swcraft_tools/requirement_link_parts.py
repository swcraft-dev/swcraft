"""The AI's proposals for one document, part by part: the queue, the part and the hand-in.

:func:`propose_links` answers one call of the MCP tool of that name. Without a hand-in it answers the document's
open part, or issues the next one: up to :data:`PART_SIZE` requirements spread evenly over what is left to propose
(:func:`even_spread`). With a hand-in it checks it, saves it in one write of the proposals file under that file's own
lock and answers the next part. With ``elements_after`` it answers a page of the elements a hand-in may name. It
writes no model file, no link and no approval.

It imports none of ``writer``, ``editing``, ``allocation``, ``scipy`` and ``trace_apply``; the response budget is the
caller's (:class:`PartBound`).

**What it does not reach:** a part is answered with the texts of the moment, so a text grown since its part was
issued can take the part again answered over the budget; one requirement over the budget alone is a part of one, and
one element over it a page of one, each answered whole over the budget; nothing here judges whether an answer is
right, which only the person who approves it does; and a topic the groups so far leave out is joined only when the
agent chooses the same words.
"""

from __future__ import annotations

import difflib
import re
import secrets
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, Final, TypeVar

from swcraft_tools.link_identity import PROPOSED_KINDS, canonical_digest, requirement_link_sites
from swcraft_tools.project import RequirementsImportAnswers, SwcraftProject
from swcraft_tools.requirement_links import (
    MODEL_STATEMENT_LENGTH,
    NO_ELEMENT_LABEL,
    PROPOSALS_SUFFIX,
    TOPIC_LENGTH,
    TOPIC_PATTERN,
    Address,
    Approval,
    Candidate,
    Group,
    HandedPart,
    IssuedRequirement,
    LinkModel,
    OpenPart,
    Proposal,
    ProposalsFile,
    StoreFileError,
    StoreWriteRefusal,
    by_requirement,
    context_fingerprint,
    element_details,
    element_label,
    empty_proposals,
    is_topic,
    link_fingerprint,
    proposal_targets,
    proposals_bytes,
    read_approvals,
    read_link_model,
    stored_proposals,
    update_store_file,
)
from swcraft_tools.requirements_answers import context_fields
from swcraft_tools.trace_address import TargetAddress, TraceExperimentError, id_order_key
from swcraft_tools.wire_unit import STRING_QUOTES, measure

#: The requirements of one part.
PART_SIZE: Final = 100
#: The groups so far list at most this many elements, with this many texts each, cut at this many characters.
GROUPS_SO_FAR_LIMIT: Final = 60
GROUP_TEXTS: Final = 2
GROUP_TEXT_LENGTH: Final = 200
#: The groups so far take at most the budget divided by this, in wire bytes (:func:`_fitted`).
GROUPS_SO_FAR_SHARE: Final = 2
#: Each element of the groups so far lists at most this many of its topics, and the answer this many in all.
TOPICS_PER_ELEMENT: Final = 12
TOPICS_SO_FAR_LIMIT: Final = 240
#: The longest reason of a hand-in, in characters.
REASON_LENGTH: Final = 300
#: The nearest labels a refusal names for an element the list does not hold.
NEAREST_LABELS: Final = 3
#: A refusal lists at most this many faults and counts the rest.
FAULT_LIMIT: Final = 50

_HAND_IN_KEYS = ("token", "model", "groups", "unclear")
_GROUP_KEYS = ("element", "requirements", "reason", "topic")
_UNCLEAR_KEYS = ("requirement", "candidates")
_CANDIDATE_KEYS = ("element", "reason")
#: The Unicode categories no text of a hand-in holds: the format characters (a bidi control, a zero-width one) and
#: the lone surrogates, which no UTF-8 file can hold.
_HIDDEN = frozenset({"Cf", "Cs"})
#: The two format characters a text may hold: the zero-width non-joiner and joiner, which Persian and Indic words
#: need and which cannot reorder what is shown.
_JOINERS = frozenset({"\u200c", "\u200d"})
#: The folded name the tab gives the requirements without a topic: a topic of that name joins them.
_OTHER = "other"

#: How to answer a part, said in every part's ``next``: the element obliged and what an element is, several
#: components, none, unclear, and the groups so far.
PART_RULES: Final = (
    "Name for every requirement of this part the element that is obliged to fulfil it: the one that must do what the "
    "requirement asks, not the one that receives the result.",
    "An element is a software component, or a port or a runnable of one. A link to a port or a runnable is a link to "
    "its component too, so name the port or the runnable when the requirement is about that one, and the component "
    "otherwise.",
    "When a requirement obliges several components, put it in a group of each of them. Put it in a group of none "
    "when no element of the list is obliged.",
    "A group names one element by its label (or none), the ids of its requirements and a reason.",
    "When you are not sure which element is right, answer the requirement once under unclear instead, with two or "
    "three candidate elements, each with a reason: a wrong group is worse than an honest unclear.",
    "groups_so_far shows how the earlier parts of this document were grouped, as an AI proposed them; when a "
    "requirement belongs with one of them, name the same label, so that the groups join.",
)
_PART_NEXT = " ".join(
    (
        *PART_RULES,
        "Then call propose_links with this document and the hand-in {token, model, groups, unclear}, model being the "
        f"model you run on. Give each group a topic, one line of up to {TOPIC_LENGTH} characters saying what its "
        "requirements are about, one group per element and topic, and reuse a topic of groups_so_far when one fits. "
        'Read the elements with elements_after "" first, and again when elements_digest moves. A person approves '
        "every link.",
    )
)
#: What a hand-in may name, said when it names another element of the model.
_KINDS_NAMED = "a hand-in names a software component, or a port or a runnable of one"
_DONE_NEXT = "Every requirement of this document left to propose has a proposal; a person approves each one."
_PAGE_NEXT = (
    "Ask for the next page with elements_after set to elements_next; the list ends where elements_next is null."
)
_HANDED_IN = "this part was handed in; ask for the next one"
_CHANGED = "this part changed since it was handed out; ask for it again, with no hand-in"
#: The hex digits of a token that name its part: a part handed out again after a change keeps them and draws the
#: rest anew (:func:`_refreshed`), so a hand-in on the token it replaced is told the part changed.
_PART_IDENTITY: Final = 16

_T = TypeVar("_T")


class ProposeLinksRefusal(TraceExperimentError):
    """A call refused, each fault one sentence; nothing was written, so a refused hand-in leaves its part open.

    The first :data:`FAULT_LIMIT` faults are listed and one more sentence counts the rest; a lone surrogate a fault
    quotes is written as its escape, so the text can be sent.
    """

    def __init__(self, faults: Sequence[str]) -> None:
        listed = [fault.encode("utf-8", "backslashreplace").decode("utf-8") for fault in faults[:FAULT_LIMIT]]
        if len(faults) > FAULT_LIMIT:
            listed.append(f"and {len(faults) - FAULT_LIMIT} more faults, named once these are corrected")
        self.faults = tuple(listed)
        super().__init__("; ".join(self.faults))


@dataclass(frozen=True)
class PartBound:
    """The bound of one answer: the response budget in wire bytes and the part size."""

    budget: int
    size: int = PART_SIZE


@dataclass(frozen=True)
class LinkAsk:
    """One call: the document by its value or stem, a hand-in or an element page's cursor, and the client's name."""

    document: str
    hand_in: Any = None
    elements_after: str | None = None
    client: str | None = None


def even_spread(items: Sequence[_T], size: int) -> list[_T]:
    """Return *size* of *items* spread evenly over them: the ``i``-th at ``floor((2i + 1) · r / (2 · size))``.

    ``r`` is ``len(items)``; all of them when ``r <= size``, none when *size* is below 1.
    """
    count = len(items)
    if size < 1:
        return []
    if count <= size:
        return list(items)
    return [items[(2 * index + 1) * count // (2 * size)] for index in range(size)]


# ---------------------------------------------------------------------------
# The document
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Document:
    """One document as the model and its approvals hold it, and the elements a hand-in may name, by their digest."""

    value: str | None
    stem: str
    requirements: dict[str, Any]
    fingerprints: dict[str, str]
    #: Each requirement's :func:`~swcraft_tools.requirement_links.context_fingerprint` under :attr:`answers`.
    contexts: dict[str, str]
    links: Mapping[str, frozenset[TargetAddress]]
    #: The elements a hand-in may name (:data:`~swcraft_tools.link_identity.PROPOSED_KINDS`), by label.
    labels: dict[str, TargetAddress]
    #: Every other element that can carry ``satisfies``, by label: one a hand-in names is refused by its kind.
    other_labels: dict[str, TargetAddress]
    stub_labels: frozenset[str]
    answers: RequirementsImportAnswers
    elements_digest: str
    #: Every element of the whole model a hand-in may name: what :meth:`current` asks.
    held: frozenset[TargetAddress]
    #: Each requirement's approvals, one per link decided.
    approvals: Mapping[str, Sequence[Approval]] = field(default_factory=dict)

    def current(self, proposals: Sequence[Proposal]) -> bool:
        """Return whether one requirement's *proposals* stand: it is unchanged since its part, every element held.

        One entry naming an element no longer in the list (removed, renamed, now a stub, or of a kind the AI does not
        propose) makes the requirement's proposals not current, so the whole requirement is proposed again.
        """
        return all(
            proposal.fingerprint == self.fingerprints.get(proposal.requirement)
            and all(address is None or address.target() in self.held for address in proposal_targets(proposal))
            for proposal in proposals
        )

    def stands(self, proposals: Sequence[Proposal]) -> bool:
        """Return whether one requirement's *proposals* are not to be proposed again: current, for the fields of now.

        A requirement approved or linked in the model is never proposed again, so for it :meth:`current` decides
        alone; a proposal without a context fingerprint was made for none.
        """
        identifier = proposals[0].requirement
        settled = identifier in self.approvals or identifier in self.links
        context = self.contexts.get(identifier)
        return self.current(proposals) and (settled or all(proposal.context == context for proposal in proposals))


def _named_document(model: LinkModel, name: str) -> str | None:
    """Return the document *name* names, by its value or else its stem."""
    if name in model.stems:
        return name
    by_stem = {stem: document for document, stem in model.stems.items()}
    if name in by_stem:
        return by_stem[name]
    names = [document if document is not None else stem for document, stem in model.stems.items()]
    nearest = difflib.get_close_matches(name, names, n=NEAREST_LABELS)
    hint = f"; the nearest: {', '.join(nearest)}" if nearest else ""
    raise ProposeLinksRefusal([f"'{name}' is no document of the model: name it as swcraft links view lists it{hint}"])


def _document(model: LinkModel, document: str | None, answers: RequirementsImportAnswers, digest: str) -> _Document:
    """Return *document* as the model holds it, its approvals not yet read.

    *answers* are the import's stored ones, *digest* the digest of the elements a hand-in may name.
    """
    requirements = model.by_document[document]
    sites = requirement_link_sites(model.state.layers)
    return _Document(
        value=document,
        stem=model.stems[document],
        requirements=requirements,
        fingerprints={identifier: link_fingerprint(requirement) for identifier, requirement in requirements.items()},
        contexts={
            identifier: context_fingerprint(requirement, answers) for identifier, requirement in requirements.items()
        },
        links={
            identifier: frozenset(address for address, _ in sites[identifier])
            for identifier in requirements
            if identifier in sites
        },
        labels={element_label(address): address for address in model.proposable},
        other_labels={element_label(address): address for address in model.held - model.proposable},
        stub_labels=frozenset(element_label(address) for address in model.stubs),
        answers=answers,
        elements_digest=digest,
        held=model.proposable,
    )


def _with_approvals(project: SwcraftProject, document: _Document) -> _Document:
    """Return *document* with its approvals as the file holds them; an unreadable file is a refusal."""
    try:
        stored = read_approvals(project, document.stem)
    except StoreFileError as exc:
        raise _store_refusal(document, "approvals", exc) from None
    if stored is None:
        return document
    return replace(document, approvals=by_requirement(stored.content.approvals))


def _named(document: _Document) -> str:
    """Return *document* as a call names it: by its value, else by its stem."""
    return f"document '{document.stem if document.value is None else document.value}'"


def _store_refusal(document: _Document, what: str, exc: StoreFileError) -> ProposeLinksRefusal:
    """Return the refusal of *exc*, read in *document*'s *what*: it names the document, never a file of the store."""
    return ProposeLinksRefusal([f"the {what} of {_named(document)}: {exc.pointer or '(top level)'}: {exc.sentence}"])


def _address(target: TargetAddress) -> Address:
    return Address.model_validate(target.to_json())


def _target(address: Address | None) -> TargetAddress | None:
    return None if address is None else address.target()


# ---------------------------------------------------------------------------
# The queue and the groups so far
# ---------------------------------------------------------------------------


def _open_ids(content: ProposalsFile) -> set[str]:
    opened = content.openPart
    return set() if opened is None else {entry.requirement for entry in opened.requirements}


def _queue(document: _Document, content: ProposalsFile) -> list[Any]:
    """Return the requirements left to propose, in the id order.

    Those with no approval, no link in the model, no part open and no proposal, or proposals that do not stand
    (:meth:`_Document.stands`): the link fingerprint differs from the requirement's now, one names an element no
    longer in the model, or they were made for other team fields.
    """
    proposals = by_requirement(content.proposals)
    issued = _open_ids(content)
    queue = []
    for identifier, requirement in document.requirements.items():
        if identifier in document.links or identifier in document.approvals or identifier in issued:
            continue
        entries = proposals.get(identifier)
        if not entries or not document.stands(entries):
            queue.append(requirement)
    return queue


def _main_text(requirement: Any) -> str:
    return str(requirement.description or requirement.title)


def _groups_so_far(document: _Document, content: ProposalsFile, room: int) -> tuple[list[dict[str, Any]], int]:
    """Return the groups the AI's current proposals form, and how many were left out.

    Per element its label, its count and its first texts in the id order, cut; the most grouped first, ties in the
    label order; a requirement in several groups counts under each of their elements. An element whose proposals
    carry a topic lists its topics too (:func:`_topics_so_far`). The list takes at most *room* wire bytes
    (:func:`_fitted`).
    """
    grouped: dict[str, list[Any]] = {}
    topics: dict[str, Counter[str]] = {}
    proposed = by_requirement(content.proposals)
    for identifier in sorted(proposed, key=id_order_key):
        entries = proposed[identifier]
        if not document.current(entries):
            continue
        for group in (entry.group for entry in entries if entry.group is not None):
            label = element_label(_target(group.target))
            grouped.setdefault(label, []).append(document.requirements[identifier])
            if group.topic is not None:
                topics.setdefault(label, Counter())[group.topic] += 1
    ordered = sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0]))
    shown = [
        {
            "element": label,
            "count": len(members),
            "texts": [_main_text(member)[:GROUP_TEXT_LENGTH] for member in members[:GROUP_TEXTS]],
        }
        for label, members in ordered[:GROUPS_SO_FAR_LIMIT]
    ]
    _topics_so_far(shown, topics)
    return _fitted(shown, room, len(ordered) - len(shown))


def _fitted(shown: list[dict[str, Any]], room: int, left_out: int) -> tuple[list[dict[str, Any]], int]:
    """Return *shown* within *room* wire bytes, and how many elements are left out with the *left_out* before.

    Past the room the texts go first, then the topics (counted in ``topics_more``), each from the last element shown
    up, and then the last elements themselves; a long text, which non-ASCII text is, makes the list shorter, never
    the part.
    """
    # The wire unit is additive over a list's members, so a member's change moves the list's size by its own.
    total = measure(shown)
    for strip in (_without_texts, _without_topics):
        for index in reversed(range(len(shown))):
            if total <= room:
                return shown, left_out
            stripped = strip(shown[index])
            total += measure(stripped) - measure(shown[index])
            shown[index] = stripped
    while shown and total > room:
        dropped = shown.pop()
        comma = 1 if shown else 0
        total -= measure(dropped) - STRING_QUOTES + comma
        left_out += 1
    return shown, left_out


def _without_texts(entry: dict[str, Any]) -> dict[str, Any]:
    return {**entry, "texts": []}


def _without_topics(entry: dict[str, Any]) -> dict[str, Any]:
    if "topics" not in entry:
        return entry
    return {**entry, "topics": [], "topics_more": entry["topics_more"] + len(entry["topics"])}


def _topics_so_far(shown: list[dict[str, Any]], topics: Mapping[str, Counter[str]]) -> None:
    """Give each shown element with a topic its ``topics`` and ``topics_more``, in the order shown.

    An element lists at most :data:`TOPICS_PER_ELEMENT` of its topics, the most proposed first, ties in the text
    order, and the answer at most :data:`TOPICS_SO_FAR_LIMIT` in all; ``topics_more`` counts the element's others.
    """
    room = TOPICS_SO_FAR_LIMIT
    for entry in shown:
        counted = topics.get(entry["element"])
        if not counted:
            continue
        ranked = sorted(counted.items(), key=lambda item: (-item[1], item[0]))
        listed = ranked[: min(TOPICS_PER_ELEMENT, room)]
        room -= len(listed)
        entry["topics"] = [{"topic": topic, "count": count} for topic, count in listed]
        entry["topics_more"] = len(ranked) - len(listed)


def _presented(document: _Document, opened: OpenPart) -> list[IssuedRequirement]:
    """Return the open part's requirements that are still the document's: a hand-in answers exactly these."""
    return [entry for entry in opened.requirements if entry.requirement in document.requirements]


def _progress(document: _Document, content: ProposalsFile) -> dict[str, int]:
    """Return ``proposed``, the requirements whose proposals stand, and ``total``: those, the queue and the part."""
    proposed = sum(1 for entries in by_requirement(content.proposals).values() if document.stands(entries))
    opened = content.openPart
    issued = [] if opened is None else _presented(document, opened)
    return {"proposed": proposed, "total": proposed + len(_queue(document, content)) + len(issued)}


# ---------------------------------------------------------------------------
# The answers
# ---------------------------------------------------------------------------


def _requirement_entry(requirement: Any, answers: RequirementsImportAnswers) -> dict[str, Any]:
    """Return what a part shows of *requirement*: SWCraft's fields, then ``team_fields`` when the import kept any.

    ``team_fields`` is :func:`~swcraft_tools.requirements_answers.context_fields` under the team's names, each value
    whole: a long one makes the part smaller (:func:`_next_part`), never shorter. The context fingerprint digests it.
    """
    entry: dict[str, Any] = {"id": requirement.id, "title": requirement.title, "description": requirement.description}
    if requirement.asil is not None:
        entry["asil"] = requirement.asil
    team = context_fields(requirement, answers)
    if team:
        entry["team_fields"] = team
    return entry


def _part_answer(
    document: _Document,
    content: ProposalsFile,
    progress: dict[str, int],
    so_far: tuple[list[dict[str, Any]], int],
    handed: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the answer naming *content*'s open part beside *progress* and the groups *so_far*, else ``done``.

    *progress* is :func:`_progress` of *content*. A hand-in saved in this call is the answer's last key, ``handed_in``.
    """
    opened = content.openPart
    answer: dict[str, Any]
    if opened is None:
        answer = {"document": document.value, "done": True, "progress": progress, "next": _DONE_NEXT}
        return answer if handed is None else {**answer, "handed_in": handed}
    groups, more = so_far
    answer = {
        "document": document.value,
        "progress": progress,
        "part": {
            "token": opened.token,
            "requirements": [
                _requirement_entry(document.requirements[entry.requirement], document.answers)
                for entry in _presented(document, opened)
            ],
        },
        "groups_so_far": groups,
        "groups_more": more,
        "elements_digest": document.elements_digest,
        "next": _PART_NEXT,
    }
    return answer if handed is None else {**answer, "handed_in": handed}


def _with_open(content: ProposalsFile, opened: OpenPart | None) -> ProposalsFile:
    return content.model_copy(update={"openPart": opened})


def _issued(document: _Document, identifiers: Iterable[str]) -> OpenPart:
    entries = []
    for identifier in sorted(identifiers, key=id_order_key):
        version = document.requirements[identifier].version
        fingerprint, context = document.fingerprints[identifier], document.contexts[identifier]
        entries.append(
            IssuedRequirement(requirement=identifier, version=version, fingerprint=fingerprint, context=context)
        )
    return OpenPart(token=secrets.token_hex(16), requirements=entries)


def _next_part(
    document: _Document, content: ProposalsFile, bound: PartBound, handed: dict[str, Any] | None
) -> tuple[ProposalsFile, dict[str, Any]]:
    """Return *content* with its next part open, ``openPart`` null when nothing is left to propose, and its answer.

    The answer carries *handed*, the hand-in saved in this call, as ``handed_in``. The part is made smaller, never
    cut, until its answer, ``handed_in`` included, fits the budget; at one requirement the groups so far shrink
    (:func:`_lone_answer`), and one requirement alone is answered whatever its size. *content* has no part open.
    """
    so_far = _groups_so_far(document, content, bound.budget // GROUPS_SO_FAR_SHARE)
    # A part moves requirements from the queue into the part, so every size has this progress.
    progress = _progress(document, content)
    queue = _queue(document, content)
    if not queue:
        closed = _with_open(content, None)
        return closed, _part_answer(document, closed, progress, so_far, handed)
    size = bound.size
    while True:
        taken = [requirement.id for requirement in even_spread(queue, size)]
        issued = _with_open(content, _issued(document, taken))
        answer = _part_answer(document, issued, progress, so_far, handed)
        wire = measure(answer)
        if wire <= bound.budget:
            return issued, answer
        if len(taken) <= 1:
            answer_with = partial(_part_answer, document, issued, progress, handed=handed)
            return issued, _lone_answer(answer_with, so_far, bound.budget)
        size = max(1, min(len(taken) - 1, len(taken) * bound.budget // wire))


def _lone_answer(
    answer_with: Callable[[tuple[list[dict[str, Any]], int]], dict[str, Any]],
    so_far: tuple[list[dict[str, Any]], int],
    budget: int,
) -> dict[str, Any]:
    """Return the open part's answer beside the groups *so_far*, shrunk until it fits *budget* or they are empty.

    *answer_with* gives the part's answer beside the groups it is given. The groups so far shrink in :func:`_fitted`'s
    order, the texts, then the topics, then the last elements; only then is the part, one requirement once issued,
    answered over the budget, whole. An open part answered again is fitted here too, without the ``handed_in`` its
    issuing answer counted, so a part of one over the budget may keep more of the groups so far than it first did.
    """
    groups, more = list(so_far[0]), so_far[1]
    answer = answer_with((groups, more))
    wire = measure(answer)
    # Each round shrinks the list by the answer's overflow; ``groups_more`` growing a digit takes one more round.
    while wire > budget and groups:
        groups, more = _fitted(groups, measure(groups) - (wire - budget), more)
        answer = answer_with((groups, more))
        wire = measure(answer)
    return answer


def _element_entries(model: LinkModel) -> list[dict[str, Any]]:
    """Return every element a hand-in may name: its label, kind and description, a component's ports and runnables.

    Those are the components, their ports and their runnables (:data:`~swcraft_tools.link_identity.PROPOSED_KINDS`).
    """
    return [
        {"label": element_label(target.address), "kind": target.address.kind, **element_details(target.element)}
        for target in model.targets
        if target.address.kind in PROPOSED_KINDS
    ]


def _element_page(
    value: str | None, entries: list[dict[str, Any]], digest: str, after: str, bound: PartBound
) -> dict[str, Any]:
    """Return the page of *entries*, whose digest is *digest*, after the label *after* (``""``: the first page).

    The page is made smaller, in proportion to how far over the budget it is, until it fits; one element is the
    floor, so the cursor always moves, and an element over the budget alone is a page of one, answered whole.
    """
    labels = [entry["label"] for entry in entries]
    if after and after not in labels:
        raise ProposeLinksRefusal(
            [f"elements_after '{after}' names no element of the list: ask for the first page with elements_after \"\""]
        )
    start = labels.index(after) + 1 if after else 0

    def page(count: int) -> dict[str, Any]:
        end = start + count
        return {
            "document": value,
            "elements": entries[start:end],
            "elements_digest": digest,
            "elements_next": labels[end - 1] if end < len(entries) and count else None,
            "next": _PAGE_NEXT,
        }

    count = len(entries) - start
    while count > 1:
        wire = measure(page(count))
        if wire <= bound.budget:
            break
        count = max(1, min(count - 1, count * bound.budget // wire))
    return page(count)


# ---------------------------------------------------------------------------
# The hand-in's checks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Answer:
    """One requirement's answer: a group's element and reason, or an unclear one's candidates."""

    group: tuple[TargetAddress | None, str] | None = None
    candidates: tuple[tuple[TargetAddress, str], ...] = ()
    topic: str | None = None


@dataclass(frozen=True)
class _Place:
    """Where a hand-in names a requirement, and the group's element as handed in (``None``: under unclear)."""

    at: str
    element: str | None


@dataclass
class _Checked:
    """What the checks read of a hand-in, and every fault found: each requirement's answers, one per place."""

    faults: list[str]
    answers: dict[str, list[_Answer]]
    places: dict[str, list[_Place]]
    model: str = ""

    def place(self, identifier: Any, where: _Place, answer: _Answer | None) -> None:
        if not isinstance(identifier, str) or not identifier:
            self.faults.append(f"{where.at}: a requirement is named by its id, a non-empty text")
            return
        self.places.setdefault(identifier, []).append(where)
        if answer is not None:
            self.answers.setdefault(identifier, []).append(answer)


def _unknown_keys(value: Mapping[str, Any], keys: Sequence[str], at: str, faults: list[str]) -> None:
    for key in value:
        if key not in keys:
            faults.append(f"{at}{key}: no key of this object; its keys are {', '.join(keys)}")


def _hidden(value: str) -> str | None:
    """Return the first format character but a joiner (:data:`_JOINERS`) or lone surrogate of *value*, else ``None``."""
    return next((char for char in value if unicodedata.category(char) in _HIDDEN and char not in _JOINERS), None)


def _text(value: Any, at: str, length: int, faults: list[str], what: str) -> str:
    """Return *value* when it is a text of 1 to *length* characters, not white space alone, with nothing hidden."""
    if not isinstance(value, str) or not 1 <= len(value) <= length:
        faults.append(f"{at}: give {what}, 1 to {length} characters")
    elif not value.strip():
        faults.append(f"{at}: give {what}, not white space alone")
    elif (char := _hidden(value)) is not None:
        faults.append(f"{at}: U+{ord(char):04X} is a format character or a lone surrogate; give {what} without one")
    else:
        return value
    return ""


def _topic(value: Any, at: str, faults: list[str], members: Any) -> str | None:
    """Return a group's topic with its white space folded to single spaces, ``None`` when it gives none.

    A topic is one line the proposals file can hold (:func:`~swcraft_tools.requirement_links.is_topic`) once folded,
    with no format character or lone surrogate; a fault names the group by its first requirement.
    """
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(TOPIC_PATTERN, value) and _hidden(value) is None:
        topic = " ".join(value.split())
        if is_topic(topic):
            return topic
    ids = [member for member in members if isinstance(member, str)] if isinstance(members, list) else []
    named = "this group" if not ids else f"'{ids[0]}'" + (f" and {len(ids) - 1} more" if len(ids) > 1 else "")
    faults.append(
        f"{at}: give one line of 1 to {TOPIC_LENGTH} characters, with no control or format character, as the topic "
        f"of {named}"
    )
    return None


def _element(document: _Document, label: Any, at: str, faults: list[str]) -> tuple[bool, TargetAddress | None]:
    """Return whether *label* names an element or *no element*, and the element's address."""
    if isinstance(label, str) and label == NO_ELEMENT_LABEL:
        return True, None
    if isinstance(label, str) and label in document.labels:
        return True, document.labels[label]
    if isinstance(label, str) and label in document.stub_labels:
        faults.append(f"{at}: {label} is an external stub, which is never linked")
        return False, None
    if isinstance(label, str) and label in document.other_labels:
        faults.append(f"{at}: {label} is no element of the list: {_KINDS_NAMED}")
        return False, None
    # Past the faults a refusal lists, the nearest labels are not looked for: a garbled hand-in costs no search.
    nearest = (
        difflib.get_close_matches(str(label), list(document.labels), n=NEAREST_LABELS)
        if len(faults) < FAULT_LIMIT
        else []
    )
    hint = f"; the nearest: {', '.join(nearest)}" if nearest else '; read the elements with elements_after ""'
    faults.append(f"{at}: {label!r} is no element of the list{hint}")
    return False, None


def _objects(value: Any, at: str, faults: list[str], shape: str) -> list[Mapping[str, Any]]:
    """Return *value*'s members when it is a list of objects (absent: none), naming each other one."""
    if value is None:
        return []
    if not isinstance(value, list):
        faults.append(f"{at}: a list of {shape}")
        return []
    members: list[Mapping[str, Any]] = []
    for index, member in enumerate(value):
        if isinstance(member, dict):
            members.append(member)
        else:
            faults.append(f"{at}/{index}: an object {shape}")
            members.append({})
    return members


def _check_groups(document: _Document, groups: Any, checked: _Checked) -> None:
    faults = checked.faults
    for index, group in enumerate(_objects(groups, "groups", faults, "{element, requirements, reason}")):
        at = f"groups/{index}"
        _unknown_keys(group, _GROUP_KEYS, f"{at}/", faults)
        label = group.get("element")
        known, target = _element(document, label, f"{at}/element", faults)
        named = label if isinstance(label, str) else repr(label)
        reason = _text(group.get("reason"), f"{at}/reason", REASON_LENGTH, faults, "a reason")
        members = group.get("requirements")
        topic = _topic(group.get("topic"), f"{at}/topic", faults, members)
        # No element is no element the tab splits by topic, so its topic is checked and not kept.
        kept = topic if target is not None else None
        answer = _Answer(group=(target, reason), topic=kept) if known and reason else None
        if not isinstance(members, list) or not members:
            faults.append(f"{at}/requirements: list the ids of the group's requirements, one at least")
            continue
        for number, identifier in enumerate(members):
            checked.place(identifier, _Place(f"{at}/requirements/{number}", named), answer)


def _check_candidates(document: _Document, entry: Mapping[str, Any], at: str, faults: list[str]) -> _Answer | None:
    candidates = _objects(entry.get("candidates"), f"{at}/candidates", faults, "{element, reason}")
    named: list[tuple[TargetAddress, str]] = []
    whole = True
    for number, candidate in enumerate(candidates):
        place = f"{at}/candidates/{number}"
        _unknown_keys(candidate, _CANDIDATE_KEYS, f"{place}/", faults)
        reason = _text(candidate.get("reason"), f"{place}/reason", REASON_LENGTH, faults, "a reason")
        if candidate.get("element") == NO_ELEMENT_LABEL:
            faults.append(f"{place}/element: none is no candidate; answer no element in a group of element none")
            whole = False
            continue
        known, target = _element(document, candidate.get("element"), f"{place}/element", faults)
        whole = whole and known and bool(reason)
        if known and target is not None:
            named.append((target, reason))
    if not 2 <= len(candidates) <= 3 or len({target for target, _ in named}) != len(named):
        faults.append(f"{at}/candidates: name two or three distinct elements")
        whole = False
    return _Answer(candidates=tuple(named)) if whole else None


def _check_unclear(document: _Document, unclear: Any, checked: _Checked) -> None:
    faults = checked.faults
    for index, entry in enumerate(_objects(unclear, "unclear", faults, "{requirement, candidates}")):
        at = f"unclear/{index}"
        _unknown_keys(entry, _UNCLEAR_KEYS, f"{at}/", faults)
        answer = _check_candidates(document, entry, at, faults)
        checked.place(entry.get("requirement"), _Place(f"{at}/requirement", None), answer)


def _check_ids(checked: _Checked, part: Sequence[str]) -> None:
    """Add a fault for each id of *part* not answered, for each answered id not in *part* and each mixed answer."""
    ids = set(part)
    missing = [identifier for identifier in part if identifier not in checked.places]
    if missing:
        checked.faults.append(f"these requirements of the part are not answered: {', '.join(missing)}")
    for identifier, places in checked.places.items():
        if identifier not in ids:
            checked.faults.append(f"{places[0].at}: '{identifier}' is no requirement of this part")
        else:
            checked.faults.extend(_mixed_answers(identifier, places))


def _mixed_answers(identifier: str, places: Sequence[_Place]) -> list[str]:
    """Return a fault for each way the *places* of one requirement do not answer it unambiguously.

    A requirement stands in one group for each element it is answered with; an element named twice, *no element*
    beside an element, and unclear beside a group or twice are refused, each naming its places.
    """
    by_element: dict[str, list[str]] = {}
    for place in places:
        if place.element is not None:
            by_element.setdefault(place.element, []).append(place.at)
    unclear = [place.at for place in places if place.element is None]
    faults = [
        f"'{identifier}' stands {_times(len(ats))} in groups of {element} ({', '.join(ats)}): "
        "name an element once for a requirement"
        for element, ats in by_element.items()
        if len(ats) > 1
    ]
    others = [element for element in by_element if element != NO_ELEMENT_LABEL]
    if NO_ELEMENT_LABEL in by_element and others:
        grouped = ", ".join(place.at for place in places if place.element is not None)
        faults.append(
            f"'{identifier}' stands in a group of {NO_ELEMENT_LABEL} and in a group of {' and '.join(others)} "
            f"({grouped}): no element is an answer of its own"
        )
    if unclear and (by_element or len(unclear) > 1):
        where = ", ".join(place.at for place in places)
        what = "is unclear and in a group" if by_element else f"is unclear {_times(len(unclear))}"
        faults.append(f"'{identifier}' {what} ({where}): unclear is an answer of its own")
    return faults


def _times(count: int) -> str:
    return "twice" if count == 2 else f"{count} times"


def _check_hand_in(document: _Document, hand_in: Any, opened: OpenPart) -> _Checked:
    """Check *hand_in* against the open part *opened* and the model: every fault found, never the first only."""
    checked = _Checked(faults=[], answers={}, places={})
    if not isinstance(hand_in, dict):
        checked.faults.append("the hand-in is no object: hand in {token, model, groups, unclear}")
        return checked
    _unknown_keys(hand_in, _HAND_IN_KEYS, "", checked.faults)
    if hand_in.get("token") != opened.token:
        checked.faults.append("token: it names no open part of this document; ask for the part again, with no hand-in")
    statement = "the model you run on (unknown if you cannot tell)"
    checked.model = _text(hand_in.get("model"), "model", MODEL_STATEMENT_LENGTH, checked.faults, statement)
    _check_groups(document, hand_in.get("groups"), checked)
    _check_unclear(document, hand_in.get("unclear"), checked)
    _check_ids(checked, [entry.requirement for entry in _presented(document, opened)])
    return checked


# ---------------------------------------------------------------------------
# The save
# ---------------------------------------------------------------------------


def _folded(topic: str) -> str:
    """Return the text two topics of one element are joined by: case folded (a hand-in's white space is folded)."""
    return topic.casefold()


def _spellings(content: ProposalsFile) -> dict[tuple[TargetAddress | None, str], str]:
    """Return the topic each element's proposals hold, by its folded text: the spelling the store holds first."""
    spellings: dict[tuple[TargetAddress | None, str], str] = {}
    for proposal in content.proposals:
        group = proposal.group
        if group is not None and group.target is not None and group.topic is not None:
            spellings.setdefault((group.target.target(), _folded(group.topic)), group.topic)
    return spellings


def _proposal(
    issued: IssuedRequirement, answer: _Answer, spellings: dict[tuple[TargetAddress | None, str], str]
) -> Proposal:
    """Return the proposal *answer* gives; its topic is the spelling of *spellings* it folds to, else its own.

    A topic folding to *other* is saved as none, so its requirements stand under the tab's *Other*, not beside it.
    """
    entry: dict[str, Any] = {**issued.model_dump(exclude_none=True), "by": "ai"}
    if answer.group is not None:
        target, reason = answer.group
        group: dict[str, Any] = {"target": None if target is None else _address(target), "reason": reason}
        # A group of no element keeps no topic (:func:`_check_groups`), so a topic here has its element.
        if answer.topic is not None and _folded(answer.topic) != _OTHER:
            group["topic"] = spellings.setdefault((target, _folded(answer.topic)), answer.topic)
        entry["group"] = Group.model_validate(group)
    else:
        entry["unclear"] = [Candidate(target=_address(target), reason=reason) for target, reason in answer.candidates]
    return Proposal.model_validate(entry)


def _saved(
    document: _Document, content: ProposalsFile, opened: OpenPart, checked: _Checked, client: str | None
) -> ProposalsFile:
    """Return *content* with the hand-in of its part *opened*, by *client*, saved and the part closed, none open yet.

    A requirement is saved as one entry per answer, so one in several groups as one per element, and its earlier
    entries go; one the person approved meanwhile is dropped. A topic equal to one its element holds already, case
    folded, is saved as the one held; one equal to *other* is saved as none.
    """
    spellings = _spellings(content)
    presented = _presented(document, opened)
    proposals = [
        _proposal(issued, answer, spellings)
        for issued in presented
        if issued.requirement not in document.approvals
        for answer in checked.answers[issued.requirement]
    ]
    replaced = {proposal.requirement for proposal in proposals}
    handed = HandedPart(
        token=opened.token,
        requirements=[issued.requirement for issued in presented],
        client=client,
        model=checked.model,
    )
    return content.model_copy(
        update={
            "proposals": [proposal for proposal in content.proposals if proposal.requirement not in replaced]
            + proposals,
            "parts": [*content.parts, handed],
            "openPart": None,
        }
    )


# ---------------------------------------------------------------------------
# The call
# ---------------------------------------------------------------------------


def _content(document: _Document, data: bytes | None) -> ProposalsFile:
    """Return the proposals file *data* holds, an empty one when absent; raise a refusal on an unreadable one."""
    if data is None:
        return empty_proposals(document.value)
    try:
        return stored_proposals(document.stem, data)
    except StoreFileError as exc:
        raise _store_refusal(document, "proposals", exc) from None


def _same_part(token: str, current: str) -> bool:
    """Return whether *token* names the part *current* names: one handed out before the part changed."""
    return len(token) == len(current) and token[:_PART_IDENTITY] == current[:_PART_IDENTITY]


def _refreshed(document: _Document, opened: OpenPart) -> OpenPart:
    """Return *opened* with each requirement still the document's at the version and fingerprints it has now.

    A part answered again shows today's texts and team fields, so a hand-in answers those and is saved with their
    fingerprints. When a version or fingerprint moved, the part takes a new token keeping its first
    :data:`_PART_IDENTITY` digits, so a hand-in on the old one, made from what the part read before, is refused
    (:data:`_CHANGED`); an unchanged part keeps its token.
    """
    entries = [
        entry
        if entry.requirement not in document.requirements
        else entry.model_copy(
            update={
                "version": document.requirements[entry.requirement].version,
                "fingerprint": document.fingerprints[entry.requirement],
                "context": document.contexts[entry.requirement],
            }
        )
        for entry in opened.requirements
    ]
    if entries == opened.requirements:
        return opened
    token = opened.token[:_PART_IDENTITY] + secrets.token_hex((len(opened.token) - _PART_IDENTITY) // 2)
    return opened.model_copy(update={"token": token, "requirements": entries})


def _change(
    project: SwcraftProject, document: _Document, ask: LinkAsk, bound: PartBound
) -> Callable[[bytes | None], tuple[bytes | None, dict[str, Any]]]:
    """Return the change :func:`~swcraft_tools.requirement_links.update_store_file` makes.

    It writes when it saves a hand-in, issues a part, refreshes an open part's texts or drops a void one, and
    nothing otherwise, so a plain re-ask and ``done`` take no lock.
    """

    def change(data: bytes | None) -> tuple[bytes | None, dict[str, Any]]:
        now = _with_approvals(project, document)
        stored = _content(now, data)
        content, opened = stored, stored.openPart
        if opened is not None and not _presented(now, opened):
            opened = None  # every requirement of the part left the document: the part is void
            content = _with_open(content, None)
        handed = None
        if ask.hand_in is not None:
            token = ask.hand_in.get("token") if isinstance(ask.hand_in, dict) else None
            if any(part.token == token for part in content.parts):
                raise ProposeLinksRefusal([_HANDED_IN])
            if opened is None:
                raise ProposeLinksRefusal(["no part of this document is open: ask for one, with no hand-in"])
            if isinstance(token, str) and token != opened.token and _same_part(token, opened.token):
                raise ProposeLinksRefusal([_CHANGED])
            checked = _check_hand_in(now, ask.hand_in, opened)
            if checked.faults:
                raise ProposeLinksRefusal(checked.faults)
            handed = {"token": opened.token, "requirements": len(checked.answers)}
            content = _saved(now, content, opened, checked, ask.client or None)
        elif opened is not None:
            content = _with_open(content, _refreshed(now, opened))
            so_far = _groups_so_far(now, content, bound.budget // GROUPS_SO_FAR_SHARE)
            answer_with = partial(_part_answer, now, content, _progress(now, content))
            answer = _lone_answer(answer_with, so_far, bound.budget)
            return (None if content == stored else proposals_bytes(content)), answer
        changed, answer = _next_part(now, content, bound, handed)
        return (None if changed == stored else proposals_bytes(changed)), answer

    return change


def propose_links(project: SwcraftProject, ask: LinkAsk, bound: PartBound) -> dict[str, Any]:
    """Answer one ``propose_links`` call for *ask*'s document, reading the model once; it writes no model file.

    Without a hand-in: the open part, else the next part issued, else ``done``. With ``hand_in``: the hand-in
    checked, saved with its part closed, and the next part or ``done`` answered beside ``handed_in``. With
    ``elements_after``: the page of the elements after that label (``""``: the first page).

    Raises:
        ProposeLinksRefusal: every fault of the call; the store is unchanged.
        AmbiguousIdentityError, LabelCollisionError, StemCollisionError: the model holds no unambiguous labels.
    """
    if ask.hand_in is not None and ask.elements_after is not None:
        raise ProposeLinksRefusal(["ask for elements or hand in a part, one at a time"])
    model = read_link_model(project, refused="propose_links")
    value = _named_document(model, ask.document)
    entries = _element_entries(model)
    digest = canonical_digest(entries)
    if ask.elements_after is not None:
        return _element_page(value, entries, digest, ask.elements_after, bound)
    document = _document(model, value, project.requirements_import, digest)
    change = _change(project, document, ask, bound)
    try:
        return update_store_file(project, document.stem, PROPOSALS_SUFFIX, change)
    except StoreFileError as exc:
        raise _store_refusal(document, "proposals", exc) from None
    except StoreWriteRefusal:
        raise ProposeLinksRefusal([f"another write of the proposals of {_named(document)} is under way"]) from None
