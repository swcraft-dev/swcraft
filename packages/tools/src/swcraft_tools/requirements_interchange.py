"""The requirements interchange file: a Sphinx-Needs ``needs.json``, read as the build wrote it, through stored answers.

:func:`parse_needs_text` reads the text of one such file (:func:`read_needs_text`) into the selected version's
baseline and entries, in file order, through the answers of the source it belongs to
(:mod:`swcraft_tools.requirements_answers`), or raises one :class:`InterchangeError` naming the refused JSON key path
(RFC 6901) and why, with the key table (:class:`KeyRow`) once the needs are reached. It decides nothing about the model.

- **The envelope**: ``current_version`` and ``versions`` (required), ``created``, ``project``, ``format_version``
  (``1``); a version holds ``needs`` (required), ``created``, ``creator``, ``needs_amount``, ``filters``,
  ``filters_amount``, ``needs_schema`` and ``needs_defaults_removed`` (``false`` only). Any other key is refused.
  ``current_version`` names a key of ``versions``; an empty or blank name selects a version with no baseline. Only
  the selected version is validated; any other must be an object whose ``needs`` is an object.
- **The answers** in effect are the source's stored ones, with an unanswered field question settled by a key of
  its exact name (:data:`SETTLING_KEYS`). An open question (:class:`OpenQuestion`) refuses the file
  (:class:`QuestionsOpen`) before any need is read.
- **A need** is read from ``id``, ``type``, ``title`` and ``content`` with no setting, and from the answered fields:
  each value a string or ``null`` (for a parent field a list of strings too), translated by the answers or by the
  exact spelling of a level; the filled fields of one answer must agree (:class:`AnswersClash`). A type answered
  *not imported* yields a :class:`SkippedNeed` (its ``id`` alone read), a status answered *removes* a
  :class:`RemovedNeed`, any other need a :class:`Need` whose ``delivered`` keeps the team's type and, raw, the
  fields the status and ``context`` answers name (:data:`KEY_FATES`); an object or a nested list there is refused.
  A field no answer names is not kept, and only listed.
- **Parents** of a field the version's ``needs_schema`` labels ``field_type: "links"`` follow Sphinx-Needs 9.2.0's
  link grammar (the ``[condition]`` and the ``.part`` dropped), except that a value without ``.`` naming a need of the
  file is taken whole; one naming a need of the file whose id holds ``.`` is refused. Other parents are taken whole.

Refused besides: a need's ``id`` other than its key, a ``needs_amount`` other than the count of needs, a JSON object
repeating a key, and a lone surrogate in an id, a kept field or ``current_version``. Not reached: a lone surrogate
in a title, a description or a document, which only the planner's read-back refuses; any id against the model.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterator, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError, field_validator

from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import (
    BLOCK_KEY,
    DRAFT_ANSWERS,
    FIELD_QUESTIONS,
    NOT_IMPORTED,
    NOT_SET,
    REMOVES,
    AnswersRefused,
    check_answers,
    merge,
    source_problems,
)
from swcraft_tools.requirements_sources import Placing, RecognisedBy, Recognition, SourceReason, recognise
from swcraft_tools.safety import ASIL_VALUES
from swcraft_tools.schema import FieldValue, requirement_id_problem
from swcraft_tools.sphinx_needs_format import SPHINX_NEEDS

#: The schema's package-data file name, beside this module.
SCHEMA_RESOURCE = "requirements_interchange.schema.json"

_ID = SPHINX_NEEDS.identity_keys.id
_TYPE = SPHINX_NEEDS.identity_keys.type
_TITLE = SPHINX_NEEDS.written_keys.title
_BODY = SPHINX_NEEDS.body_key
_ENVELOPE = SPHINX_NEEDS.envelope
_LINKS = SPHINX_NEEDS.link_grammar
_LABEL = SPHINX_NEEDS.link_field_label
_NOT_KEPT = frozenset(SPHINX_NEEDS.not_kept_keys)

#: The key that fills SWCraft's ``revision`` by its exact spelling, with no question.
REVISION_KEY = "revision"

#: Per field question, the need key that settles it by its exact spelling, case included.
SETTLING_KEYS = {question: "derived_from" if question == "parent" else question for question in FIELD_QUESTIONS}

#: The field questions whose answer is a list of fields; the others map each field to what its values mean.
_LISTED = ("parent", "document")


class InterchangeError(ValueError):
    """One refusal of the interchange file: the JSON key path (``None`` for the file itself) and why.

    ``keys`` is the selected version's key table (:class:`KeyRow`) when the refusal came once the answers were in
    effect, ``None`` when it came before.
    """

    def __init__(self, pointer: str | None, sentence: str) -> None:
        self.pointer = pointer
        self.sentence = sentence
        self.keys: tuple[KeyRow, ...] | None = None
        super().__init__(sentence if pointer is None else f"{pointer or '(top level)'}: {sentence}")


#: Why a question is open.
QuestionReason = Literal["first import", "new type", "new value", "field in no need"] | SourceReason


@dataclass(frozen=True)
class OpenQuestion:
    """One question the stored answers leave open: its topic (``types``, a field question, ``source``) and why.

    ``field`` is the answered field a value question is about, or the file's project a source question is about;
    ``values`` the values it is about, each with how many read needs hold it, in file order.
    """

    topic: str
    reason: QuestionReason
    field: str | None = None
    values: tuple[tuple[str, int], ...] = ()


class QuestionsOpen(InterchangeError):
    """The answers in effect leave *questions* open, so no need is read; the sentence names the first."""

    def __init__(self, source: str | None, questions: tuple[OpenQuestion, ...]) -> None:
        self.source = source
        self.questions = questions
        super().__init__(None, f"questions open, so nothing was imported: {_question_sentence(source, questions[0])}")


class AnswersClash(InterchangeError):
    """Two filled fields of one answer disagree on one need once translated."""


#: What becomes of a need key: identity, the title, the description, read into a SWCraft field, kept as delivered
#: (the ``context`` answer names it), a team's field no answer names and so not kept, written by Sphinx-Needs and
#: not kept, or the mirror of a link, not kept.
KeyFate = Literal["identity", "title", "description", "field", "kept", "not kept", "built", "mirror"]

#: The order the key table lists the fates in; within a fate, keys in the order the file first holds them.
KEY_FATES: tuple[KeyFate, ...] = ("identity", "title", "description", "field", "kept", "not kept", "built", "mirror")


@dataclass(frozen=True)
class KeyRow:
    """One key the read needs hold, what becomes of it, and how many of them hold it.

    ``needs`` counts the read needs that hold the key, ``read_needs`` every read need the table covers, ``filled``
    the read needs whose value of it is not :func:`is_empty`. ``fields`` names what a ``"field"`` key fills (a field
    question, or ``revision``), ``link`` the link a ``"mirror"`` key mirrors.
    """

    key: str
    fate: KeyFate
    needs: int
    read_needs: int
    filled: int
    fields: tuple[str, ...] = ()
    link: str | None = None


@dataclass(frozen=True)
class Need:
    """One need to import: what the planner compares with the model, and the fields the team filled in."""

    id: str
    title: str
    description: str
    #: The team's own type, which ``delivered`` holds too.
    type: str
    #: One of :data:`~swcraft_tools.safety.ASIL_VALUES`, translated by the answers.
    asil: str | None = None
    document: str | None = None
    # The source tool's own revision as written, never parsed as a number.
    revision: str | None = None
    # The parent ids, each once: the answer's fields in order, each field's ids in file order.
    derived_from: tuple[str, ...] = ()
    #: Every kept field under the team's own name, in the need's order.
    delivered: Mapping[str, FieldValue] = field(default_factory=dict)


@dataclass(frozen=True)
class RemovedNeed:
    """A need whose status is answered *removes*: its id and that status as delivered."""

    id: str
    status: str


@dataclass(frozen=True)
class SkippedNeed:
    """A need of a type answered *not imported*: its id and that type; nothing else is read."""

    id: str
    type: str


@dataclass(frozen=True)
class SelectedNeeds:
    """The selected version of a read file: its baseline, its entries in file order, the source and its answers.

    ``baseline`` is ``None`` when the selected version's name is empty or blank. ``source`` is the key of the source
    in the ``requirements_import`` block, ``recognised_by`` how the file was placed in it, ``answers`` the answers in
    effect, ``settled`` the field questions a key of their exact name answered, ``known_sources`` the keys the block
    holds before the run.
    """

    baseline: str | None
    in_file_order: tuple[Need | RemovedNeed | SkippedNeed, ...]
    source: str
    project: str | None
    answers: SourceAnswers
    settled: tuple[str, ...] = ()
    #: One row per key the read needs hold (every need but one of a type not imported), each with its fate.
    keys: tuple[KeyRow, ...] = ()
    #: The SHA-256 of the file's text, which the import's plan digest covers.
    text_digest: str = ""
    recognised_by: RecognisedBy | None = None
    known_sources: frozenset[str] = frozenset()

    @property
    def needs(self) -> tuple[Need, ...]:
        """The needs to import, in file order."""
        return tuple(entry for entry in self.in_file_order if isinstance(entry, Need))

    @property
    def removed(self) -> tuple[RemovedNeed, ...]:
        """The needs removed by their status, in file order."""
        return tuple(entry for entry in self.in_file_order if isinstance(entry, RemovedNeed))

    @property
    def skipped(self) -> tuple[SkippedNeed, ...]:
        """The needs of a type not imported, in file order."""
        return tuple(entry for entry in self.in_file_order if isinstance(entry, SkippedNeed))


# ---------------------------------------------------------------------------
# Field rules
# ---------------------------------------------------------------------------


def _requirement_id(value: str) -> str:
    """Return *value* when the requirement id rule accepts it; raise its problem otherwise."""
    problem = requirement_id_problem(value)
    if problem is not None:
        raise ValueError(problem)
    return value


def no_lone_surrogate(value: str) -> str:
    """Refuse a text no UTF-8 encoder can write: one the report prints (an id, a parent, the baseline)."""
    for character in value:
        if 0xD800 <= ord(character) <= 0xDFFF:
            raise ValueError(f"holds a lone surrogate (U+{ord(character):04X}), which no UTF-8 text can carry")
    return value


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _blank_is_empty(value: str) -> str:
    """Read a blank description as the empty one: Sphinx-Needs writes a directive with no body as ``""``."""
    return value if value.strip() else ""


def _count(value: object) -> int:
    """Return a JSON count: an integer, or an integral number such as ``1.0`` (JSON Schema's ``integer``)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("must be an integer")
    if isinstance(value, float):
        if not (math.isfinite(value) and value.is_integer()):
            raise ValueError("must be an integer")
        value = int(value)
    if value < 0:
        raise ValueError("must be >= 0")
    return value


def _refuse_null(value: object) -> object:
    if value is None:
        raise ValueError("must not be null: omit the key instead")
    return value


def _string_or_null(value: object) -> object:
    if value is not None and not isinstance(value, str):
        raise ValueError("must be a string or null")
    return value


def _empty_is_absent(value: object) -> object:
    """Read ``""`` as ``null``: Sphinx-Needs writes an unset field as either, depending on the release."""
    return None if value == "" else value


def is_empty(value: object) -> bool:
    """Whether *value* states nothing: ``""``, ``null`` or ``[]``, which Sphinx-Needs writes for an unset field."""
    return value is None or value == "" or value == []


_NeedId = Annotated[str, AfterValidator(_requirement_id), AfterValidator(no_lone_surrogate)]
_Text = Annotated[str, AfterValidator(_not_blank)]
_Description = Annotated[str, AfterValidator(_blank_is_empty)]


class _ReadValues(BaseModel):
    """The values a need is read from with no setting, each validated as the model's field is."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    id: _NeedId
    title: _Text
    content: _Description
    revision: str | None = None

    _revision_is_text = field_validator("revision", mode="before")(_string_or_null)
    _empty_revision_is_absent = field_validator("revision", mode="after")(_empty_is_absent)


class NeedsVersion(BaseModel):
    """One version object; only the selected one is validated and read."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    needs: dict[str, Any]
    created: str | None = None
    creator: dict[str, Any] | None = None
    needs_amount: int | None = None
    filters: dict[str, Any] | None = None
    filters_amount: int | None = None
    needs_schema: dict[str, Any] | None = None
    needs_defaults_removed: bool | None = None

    _optional_keys_are_not_null = field_validator(
        "created",
        "creator",
        "needs_amount",
        "filters",
        "filters_amount",
        "needs_schema",
        "needs_defaults_removed",
        mode="before",
    )(_refuse_null)

    @field_validator("needs_amount", "filters_amount", mode="before")
    @classmethod
    def counts_are_integral(cls, value: object) -> int:
        # Pydantic runs the last-declared before-validator first, so this one meets a null
        # ahead of `_optional_keys_are_not_null` and refuses it in that rule's words.
        return _count(_refuse_null(value))

    @field_validator("needs_defaults_removed")
    @classmethod
    def defaults_are_kept(cls, value: bool | None) -> bool | None:
        if value:
            raise ValueError(
                "must be false: a file written with its defaults removed cannot tell an omitted key from an absent one"
            )
        return value


class NeedsDocument(BaseModel):
    """The top level: ``current_version`` selects one of ``versions``."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    current_version: Annotated[str, AfterValidator(no_lone_surrogate)]
    versions: dict[str, Any]
    created: str | None = None
    project: str | None = None
    format_version: int | None = None

    _optional_keys_are_not_null = field_validator("created", "project", mode="before")(_refuse_null)

    @field_validator("format_version", mode="before")
    @classmethod
    def format_is_one(cls, value: object) -> int:
        known = _ENVELOPE.format_version
        if _count(_refuse_null(value)) != known:
            raise ValueError(f"must be {known}: format {known} is the one needs.json format this reader knows")
        return known


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


def _pointer(*segments: object) -> str:
    """Return an RFC 6901 JSON pointer to ``segments`` (``~`` and ``/`` escaped)."""
    return "".join("/" + str(segment).replace("~", "~0").replace("/", "~1") for segment in segments)


#: The level an unknown envelope key is refused at, named with the keys it holds, as the declared table lists them.
_LEVELS = {
    NeedsDocument: ("the top level", _ENVELOPE.document_keys),
    NeedsVersion: ("a version object", _ENVELOPE.version_keys),
}

#: Pydantic's type errors in JSON's words (its own name a model class or a Python type).
_JSON_TYPE_SENTENCES = {
    "model_type": "must be a JSON object",
    "dict_type": "must be a JSON object",
    "list_type": "must be a JSON array",
    "string_type": "must be a string",
    "bool_type": "must be true or false",
    "missing": "is required",
}


def _sentence(error: Any) -> str:
    """Return one Pydantic error's sentence: a field rule's own, or a type error in JSON's words."""
    if error["type"] == "value_error":
        return str(error["ctx"]["error"])
    return _JSON_TYPE_SENTENCES.get(error["type"], error["msg"])


_Envelope = TypeVar("_Envelope", NeedsDocument, NeedsVersion)


def _validated(model: type[_Envelope], data: object, *prefix: object) -> _Envelope:
    """Return *data* as *model*, or raise its first refusal at its key path as the file spells it.

    An unknown key is refused here, in file order, because Pydantic cannot name
    an extra key holding a lone surrogate.
    """
    if isinstance(data, dict):
        level, keys = _LEVELS[model]
        for key in data:
            if key not in keys:
                raise InterchangeError(_pointer(*prefix, key), f"unknown key: {level} holds only {', '.join(keys)}")
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        error = exc.errors(include_url=False)[0]
        raise InterchangeError(_pointer(*prefix, *error["loc"]), _sentence(error)) from None


# ---------------------------------------------------------------------------
# What becomes of a key, and the questions left open
# ---------------------------------------------------------------------------


def mirrored_link(name: str) -> str | None:
    """Return the link the need key *name* mirrors (``<link>_back``), or ``None`` when it mirrors none."""
    link = name.removesuffix(SPHINX_NEEDS.backlink_suffix)
    return link if link not in (name, "") else None


@dataclass(frozen=True)
class _Fate:
    fate: KeyFate
    fields: tuple[str, ...] = ()
    link: str | None = None


class KeyJudge:
    """What becomes of a need key under one source's answers: the one rule the reader and the key table share."""

    def __init__(self, answers: SourceAnswers) -> None:
        self.answers = answers
        fields_of: dict[str, list[str]] = {}
        for question in FIELD_QUESTIONS:
            for name in getattr(answers, question) or ():
                fields_of.setdefault(name, []).append(question)
        fields_of.setdefault(REVISION_KEY, []).append(REVISION_KEY)
        #: Per key read into a SWCraft field, what it fills: the field questions it answers, or ``revision``.
        self.fields_of = {key: tuple(fields) for key, fields in fields_of.items()}
        self.context = frozenset(answers.context)
        #: The keys ``delivered`` keeps: the team's type, the status answer's fields and the ``context`` fields.
        self.kept = frozenset({_TYPE, *(answers.status or ()), *answers.context})

    def fate(self, name: str) -> _Fate:
        """Return what becomes of the need key *name*."""
        if name in (_ID, _TYPE):
            return _Fate("identity")
        if name == _TITLE:
            return _Fate("title")
        if name == _BODY:
            return _Fate("description")
        if name in self.fields_of:
            return _Fate("field", fields=self.fields_of[name])
        if name in self.context:
            return _Fate("kept")
        link = mirrored_link(name)
        if link is not None:
            return _Fate("mirror", link=link)
        return _Fate("built") if name in _NOT_KEPT else _Fate("not kept")

    def keeps(self, name: str) -> bool:
        """Whether ``delivered`` keeps the need key *name*: the team's type, a status field, a ``context`` field."""
        return name in self.kept

    def skips(self, raw: dict[str, Any]) -> bool:
        """Return whether *raw* is a need of a type answered *not imported*, whose keys are not read."""
        need_type = raw.get(_TYPE)
        return isinstance(need_type, str) and self.answers.types.get(need_type) == NOT_IMPORTED

    def read_needs(self, needs: Mapping[str, object]) -> list[dict[str, Any]]:
        """Return the needs of *needs* whose keys are read, in file order: every JSON object not skipped."""
        return [raw for raw in needs.values() if isinstance(raw, dict) and not self.skips(raw)]


def _key_table(judge: KeyJudge, read: list[dict[str, Any]]) -> tuple[KeyRow, ...]:
    """Return one row per key the *read* needs hold, by :data:`KEY_FATES`, then first occurrence."""
    counts: dict[str, int] = {}
    filled: dict[str, int] = {}
    for raw in read:
        for name, value in raw.items():
            counts[name] = counts.get(name, 0) + 1
            filled[name] = filled.get(name, 0) + (0 if is_empty(value) else 1)
    rows = []
    for name, count in counts.items():
        fate = judge.fate(name)
        rows.append(KeyRow(name, fate.fate, count, len(read), filled[name], fields=fate.fields, link=fate.link))
    return tuple(sorted(rows, key=lambda row: KEY_FATES.index(row.fate)))


def _settled(stored: SourceAnswers, filled: AbstractSet[str]) -> tuple[SourceAnswers, tuple[str, ...]]:
    """Return *stored* with each unanswered field question a filled key of its exact name answers, and those questions.

    *filled* names the keys at least one read need fills (:func:`is_empty` is false): a key empty on every need
    settles nothing, so a declared ``asil`` or ``derived_from`` left empty never hides the team's own field from the
    question. A key another answer already names settles nothing either.
    """
    named = {name for question in FIELD_QUESTIONS for name in getattr(stored, question) or ()}
    update: dict[str, object] = {}
    for question, key in SETTLING_KEYS.items():
        if getattr(stored, question) is None and key in filled and key not in named:
            update[question] = [key] if question in _LISTED else {key: {}}
    return stored.model_copy(update=update, deep=True), tuple(update)


def _value_counts(read: list[dict[str, Any]], key: str) -> dict[str, int]:
    """Each filled string value of *key* in the *read* needs, with how many hold it, in file order."""
    counts: dict[str, int] = {}
    for raw in read:
        value = raw.get(key)
        if isinstance(value, str) and value:
            counts[value] = counts.get(value, 0) + 1
    return counts


def open_questions(answers: SourceAnswers, needs: Mapping[str, object], *, first: bool) -> tuple[OpenQuestion, ...]:
    """Return every question *answers* leave open over *needs*, types first, then each field question in turn.

    *first* says the source has no stored answers yet. Open: a type with no answer, a field question not answered,
    an answered field no read need holds, an ASIL value neither answered nor spelled as a level, a status value not
    answered. ``context`` is never a question.
    """
    judge = KeyJudge(answers)
    read = judge.read_needs(needs)
    questions: list[OpenQuestion] = []
    types: dict[str, int] = {}
    for raw in needs.values():
        need_type = raw.get(_TYPE) if isinstance(raw, dict) else None
        if isinstance(need_type, str) and need_type not in answers.types:
            types[need_type] = types.get(need_type, 0) + 1
    if types:
        questions.append(OpenQuestion("types", "first import" if first else "new type", values=tuple(types.items())))
    held = {name for raw in read for name in raw}
    for question in FIELD_QUESTIONS:
        answer = getattr(answers, question)
        if answer is None:
            questions.append(OpenQuestion(question, "first import"))
            continue
        for name in answer:
            if name not in held:
                questions.append(OpenQuestion(question, "field in no need", field=name))
            elif question not in _LISTED:
                meanings = answer[name]
                unanswered = {
                    value: count
                    for value, count in _value_counts(read, name).items()
                    if value not in meanings and not (question == "asil" and value in ASIL_VALUES)
                }
                if unanswered:
                    questions.append(OpenQuestion(question, "new value", field=name, values=tuple(unanswered.items())))
    return tuple(questions)


def _question_sentence(source: str | None, question: OpenQuestion) -> str:
    """One open question in a sentence, naming where in ``swcraft.yaml`` its answer goes."""
    place = f"{BLOCK_KEY}.sources.{source}" if source is not None else f"{BLOCK_KEY}.sources"
    values = ", ".join(f"'{value}' ({count})" for value, count in question.values)
    if question.topic == "source":
        return _source_sentence(place, question)
    if question.topic == "types":
        return f"the types {values} have no answer: answer each 'requirement' or '{NOT_IMPORTED}' under {place}.types"
    if question.reason == "first import":
        return f"no field is named for {question.topic}: name the fields under {place}.{question.topic}, or none"
    if question.reason == "field in no need":
        return f"'{question.field}', named for {question.topic} under {place}, is held by no need of the file"
    return f"the values {values} of '{question.field}' have no answer under {place}.{question.topic}.{question.field}"


# ---------------------------------------------------------------------------
# A need, through the answers
# ---------------------------------------------------------------------------


#: What the source question asks, after the reason it is open.
_WHICH_SOURCE = "it is either another file with other requirements or a new version of a known source"


def _source_sentence(place: str, question: OpenQuestion) -> str:
    """The source question in a sentence: why the file was placed in no source, and what is to be said."""
    named = f"names the project '{question.field}'" if question.field is not None else "names no project"
    if question.reason == "unusable project":
        return f"the file {named}, which cannot name a source: it is a new source, under a name of its own"
    if question.reason == "several sources":
        return f"the file shares ids with several sources under {place}: {_WHICH_SOURCE}"
    if question.reason == "no shared id":
        return f"the file {named}, and no source under {place} that records it holds any of its ids: {_WHICH_SOURCE}"
    return f"the file {named}, which no source under {place} records: {_WHICH_SOURCE}"


def is_answered(answers: SourceAnswers, question: str, name: str, value: str) -> bool:
    """Whether the answers give *value* of the field *name* a meaning for *question*: a document always has one."""
    if question == "document":
        return True
    return value in getattr(answers, question)[name] or (question == "asil" and value in ASIL_VALUES)


def meaning_of(answers: SourceAnswers, question: str, name: str, value: str) -> str | None:
    """What *value* of the field *name* means for *question*; ``None`` when it states no level or has no answer."""
    if question == "document":
        return value
    meanings = getattr(answers, question)[name]
    if value in meanings:
        return None if meanings[value] == NOT_SET else meanings[value]
    return value if question == "asil" and value in ASIL_VALUES else None


def disagreement(
    answers: SourceAnswers, raw: Mapping[str, Any], question: str
) -> tuple[tuple[str, str], tuple[str, str]] | None:
    """Return the first two filled fields answered for *question* whose values on *raw* mean different things.

    Each is ``(field, value)``; ``None`` when they agree. A value that is no string, or that means nothing, is
    passed over.
    """
    first: tuple[str, str, str] | None = None
    for name in getattr(answers, question) or ():
        value = raw.get(name)
        meaning = meaning_of(answers, question, name, value) if isinstance(value, str) and value else None
        if meaning is None or value is None:
            continue
        if first is None:
            first = (name, value, meaning)
        elif first[2] != meaning:
            return (first[0], first[1]), (name, value)
    return None


def _link_target(value: str, need_ids: AbstractSet[str]) -> str:
    """Return the need id a link field's value names, by Sphinx-Needs 9.2.0's own grammar.

    ``NeedLink.from_string_with_warnings`` drops the condition, then
    ``NeedLink.parse_address`` splits the address at its first ``.``. A value
    holding no ``.`` that is one of *need_ids*, the selected version's need ids,
    is that need's id whole.
    """
    if _LINKS.part_separator not in value and value in need_ids:
        return value
    return _link_address(value).split(_LINKS.part_separator, maxsplit=1)[0]


def _link_address(value: str) -> str:
    """Return a link field's value without its condition, by ``NeedLink.from_string_with_warnings``' bracket rule."""
    start = value.find(_LINKS.condition_open)
    if start > 0:
        rest = value[start:]
        depth = len(rest) - len(rest.lstrip(_LINKS.condition_open))
        if rest[depth:].find(_LINKS.condition_close * depth) >= 0:
            return value[:start]
    return value


def _unlinkable_need(value: str, need_ids: AbstractSet[str]) -> str | None:
    """Return the need of *need_ids* a link field's *value* names with a ``.`` in its id, which no link can reach.

    Sphinx-Needs 9.2.0 splits the address at its first ``.`` under every
    configuration (``NeedLink.parse_address``), so a link to such a need names
    another need or none. The value is judged whole first, then its address
    without a condition. ``None`` when neither holds a ``.`` and is a need of
    the file: that value keeps the grammar's reading.
    """
    for candidate in (value, _link_address(value)):
        if _LINKS.part_separator in candidate and candidate in need_ids:
            return candidate
    return None


def is_link_field(needs_schema: Mapping[str, Any] | None, key: str) -> bool:
    """Return whether the version's ``needs_schema`` labels the need key *key* ``field_type: "links"``."""
    properties = needs_schema.get(_LABEL.properties) if needs_schema is not None else None
    labelled = properties.get(key) if isinstance(properties, dict) else None
    return isinstance(labelled, dict) and labelled.get(_LABEL.field_type) == _LABEL.links


def _scalar(value: object) -> bool:
    return isinstance(value, str | int | float)


@dataclass(frozen=True)
class _NeedReader:
    """The reader of the needs of one selected version through one source's answers."""

    judge: KeyJudge
    version: str
    needs_schema: Mapping[str, Any] | None
    #: The selected version's need keys: a link-field parent equal to one is read whole (:func:`_link_target`).
    need_ids: frozenset[str] = frozenset()

    def pointer(self, key: str, *segments: object) -> str:
        return _pointer(_ENVELOPE.versions, self.version, _ENVELOPE.needs, key, *segments)

    def read(self, key: str, raw: object) -> Need | RemovedNeed | SkippedNeed:
        if not isinstance(raw, dict):
            raise InterchangeError(self.pointer(key), "must be a JSON object")
        need_type = self.type_of(key, raw)
        if self.judge.answers.types[need_type] == NOT_IMPORTED:
            return SkippedNeed(self.skipped_id(key, raw), need_type)
        values = self.values(key, raw)
        asil = self.agreed(key, raw, "asil")
        document = self.agreed(key, raw, "document")
        status = self.agreed(key, raw, "status")
        # Judged before the status: a removed need is validated whole, its parents and kept fields included. The
        # answered fields come first, so a refusal names what the field is read for.
        parents = self.parents(key, raw)
        delivered = self.delivered(key, raw)
        if status is not None and status[1] == REMOVES:
            return RemovedNeed(values.id, status[0])
        return Need(
            id=values.id,
            title=values.title,
            description=values.content,
            type=need_type,
            asil=asil[1] if asil is not None else None,
            document=document[1] if document is not None else None,
            revision=values.revision,
            derived_from=parents,
            delivered=delivered,
        )

    def type_of(self, key: str, raw: dict[str, Any]) -> str:
        """Return the need's type, a string the answers name (the open questions were asked before)."""
        if _TYPE not in raw:
            raise InterchangeError(self.pointer(key, _TYPE), "is required")
        need_type = raw[_TYPE]
        if not isinstance(need_type, str):
            raise InterchangeError(self.pointer(key, _TYPE), "must be a string")
        return need_type

    def skipped_id(self, key: str, raw: dict[str, Any]) -> str:
        """Return a skipped need's id: read only so that the planner can name it."""
        if _ID not in raw:
            raise InterchangeError(self.pointer(key, _ID), "is required")
        need_id = raw[_ID]
        if not isinstance(need_id, str):
            raise InterchangeError(self.pointer(key, _ID), "must be a string")
        self.refuse_misfiled(key, need_id)
        try:
            return no_lone_surrogate(need_id)
        except ValueError as exc:
            raise InterchangeError(self.pointer(key, _ID), str(exc)) from None

    def refuse_misfiled(self, key: str, need_id: str) -> None:
        if need_id != key:
            raise InterchangeError(
                self.pointer(key, _ID),
                f"'{need_id}' is filed under the key '{key}': a need's id is the key it is filed under",
            )

    def values(self, key: str, raw: dict[str, Any]) -> _ReadValues:
        """Return the values read with no setting, or raise a refusal placed on the key it read."""
        data = {name: raw[name] for name in (_ID, _TITLE, _BODY, REVISION_KEY) if name in raw}
        try:
            values = _ReadValues.model_validate(data)
        except ValidationError as exc:
            error = exc.errors(include_url=False)[0]
            raise InterchangeError(self.pointer(key, *error["loc"]), _sentence(error)) from None
        self.refuse_misfiled(key, values.id)
        return values

    def delivered(self, key: str, raw: dict[str, Any]) -> dict[str, FieldValue]:
        """Return every kept field the need fills, in its order, or refuse a kept one no field of the model can hold.

        A field no answer keeps is not read, whatever its value.
        """
        delivered: dict[str, FieldValue] = {}
        for name, value in raw.items():
            if not self.judge.keeps(name) or is_empty(value):
                continue
            items = value if isinstance(value, list) else [value]
            if not all(_scalar(item) for item in items):
                raise InterchangeError(
                    self.pointer(key, name),
                    "must be a string, a number, true or false, or a list of them: an answer keeps this field, "
                    "and an object or a list inside a list is no such field",
                )
            for text in (name, *(item for item in items if isinstance(item, str))):
                try:
                    no_lone_surrogate(text)
                except ValueError as exc:
                    raise InterchangeError(self.pointer(key, name), str(exc)) from None
            delivered[name] = value
        return delivered

    def agreed(self, key: str, raw: dict[str, Any], question: str) -> tuple[str, str] | None:
        """Return ``(value, meaning)`` of the filled fields answered for *question*, or ``None`` when none is filled.

        Each value is a string or ``null``; an ASIL value answered *not set* fills nothing. Two filled fields whose
        meanings differ are refused (:class:`AnswersClash`).
        """
        found: tuple[str, str, str] | None = None
        for name in getattr(self.judge.answers, question) or ():
            value = raw.get(name)
            if value is not None and not isinstance(value, str):
                raise InterchangeError(self.pointer(key, name), f"must be a string or null: it is read for {question}")
            if not value:
                continue
            meaning = self.meaning(question, name, value)
            if meaning is None:
                continue
            if found is not None and found[2] != meaning:
                raise AnswersClash(
                    self.pointer(key, name),
                    f"'{found[0]}' and '{name}', both named for {question}, disagree: '{found[1]}' means "
                    f"'{found[2]}' and '{value}' means '{meaning}'",
                )
            found = found or (name, value, meaning)
        return None if found is None else (found[1], found[2])

    def meaning(self, question: str, name: str, value: str) -> str | None:
        """What *value* of the field *name* means for *question*; ``None`` for an ASIL value that states no level."""
        if not is_answered(self.judge.answers, question, name, value):
            raise InterchangeError(None, f"'{value}' of '{name}' has no answer for {question}")
        return meaning_of(self.judge.answers, question, name, value)

    def parents(self, key: str, raw: dict[str, Any]) -> tuple[str, ...]:
        """Return the parent ids of every answered parent field, each judged by the id rule, each kept once."""
        parents: list[str] = []
        for name in self.judge.answers.parent or ():
            value = raw.get(name)
            if is_empty(value):
                continue
            if isinstance(value, str):
                parents.append(self.parent(key, name, value, (), links=False))
                continue
            if not isinstance(value, list):
                raise InterchangeError(self.pointer(key, name), "must be a list of strings, a string or null")
            links = is_link_field(self.needs_schema, name)
            for index, item in enumerate(value):
                if not isinstance(item, str):
                    raise InterchangeError(self.pointer(key, name, index), "must be a string")
                parents.append(self.parent(key, name, item, (index,), links=links))
        return tuple(dict.fromkeys(parents))

    def parent(self, key: str, name: str, value: str, at: tuple[int, ...], *, links: bool) -> str:
        """Return the parent id *value* names, through the link grammar when *links*, or refuse it."""
        unlinkable = _unlinkable_need(value, self.need_ids) if links else None
        if unlinkable is not None:
            raise InterchangeError(
                self.pointer(key, name, *at),
                f"'{value}' names the need '{unlinkable}', whose id holds '{_LINKS.part_separator}': "
                f"Sphinx-Needs {SPHINX_NEEDS.release} reads a link to it as the need "
                f"'{unlinkable.split(_LINKS.part_separator, maxsplit=1)[0]}' and a part, "
                "under every configuration, so it cannot link such an id and SWCraft does not support it as a parent",
            )
        parent = _link_target(value, self.need_ids) if links else value
        problem = requirement_id_problem(parent)
        if problem is None:
            try:
                return no_lone_surrogate(parent)
            except ValueError as exc:
                problem = str(exc)
        elif links:
            problem = f"'{value}' names the need '{parent}': {problem}"
        else:
            problem = f"a parent is a bare requirement id: {problem}"
        raise InterchangeError(self.pointer(key, name, *at), problem)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


class _Object(dict[str, Any]):
    """A parsed JSON object that remembers the first key it saw twice (``json`` keeps the last silently)."""

    duplicate: str | None = None


def _object_pairs(pairs: list[tuple[str, Any]]) -> _Object:
    built = _Object()
    for key, value in pairs:
        if key in built and built.duplicate is None:
            built.duplicate = key
        built[key] = value
    return built


def _refuse_duplicates(value: object, *segments: object) -> None:
    """Raise at the first object, depth first in file order, that repeats a key."""
    if isinstance(value, _Object):
        if value.duplicate is not None:
            raise InterchangeError(_pointer(*segments, value.duplicate), "the key appears twice in one object")
        children: Any = value.items()
    elif isinstance(value, list):
        children = enumerate(value)
    else:
        return
    for key, child in children:
        _refuse_duplicates(child, *segments, key)


def _refuse_constant(name: str) -> float:
    raise ValueError(f"{name} is not a JSON value")


def _finite(literal: str) -> float:
    """The number *literal* spells, refused when no float holds it (``1e400``), as ``Infinity`` is."""
    value = float(literal)
    if not math.isfinite(value):
        raise ValueError(f"the number {literal} is too large for a float")
    return value


def _refuse_unread_version(name: str, version: object) -> None:
    """Refuse a version the file does not select unless it is an object whose ``needs`` is one; check no more."""
    if not isinstance(version, dict):
        raise InterchangeError(_pointer(_ENVELOPE.versions, name), "must be a JSON object")
    if _ENVELOPE.needs not in version:
        raise InterchangeError(_pointer(_ENVELOPE.versions, name, _ENVELOPE.needs), "is required")
    if not isinstance(version[_ENVELOPE.needs], dict):
        raise InterchangeError(_pointer(_ENVELOPE.versions, name, _ENVELOPE.needs), "must be a JSON object")


def _envelope(text: str) -> tuple[NeedsDocument, NeedsVersion]:
    """Return the document and its selected version, or raise the first refusal of the envelope."""
    try:
        data = json.loads(text, object_pairs_hook=_object_pairs, parse_constant=_refuse_constant, parse_float=_finite)
    except json.JSONDecodeError as exc:
        raise InterchangeError(
            None, f"not a JSON document ({exc.msg} at line {exc.lineno}, column {exc.colno})"
        ) from exc
    except (ValueError, RecursionError) as exc:  # a NaN/Infinity constant or number, a long integer, deep nesting
        raise InterchangeError(None, f"not a JSON document ({exc})") from exc
    _refuse_duplicates(data)
    document = _validated(NeedsDocument, data)
    # The empty name is a name: the Sphinx-Needs builder writes "" for a project with no version.
    if document.current_version not in document.versions:
        raise InterchangeError(
            _pointer(_ENVELOPE.current_version), f"'{document.current_version}' names no key of 'versions'"
        )
    name = document.current_version
    for other, unread in document.versions.items():
        if other != name:
            _refuse_unread_version(other, unread)
    return document, _validated(NeedsVersion, document.versions[name], _ENVELOPE.versions, name)


@dataclass(frozen=True)
class AnswersInEffect:
    """A needs file read as far as its answers: its envelope, the source it belongs to, and the answers in effect.

    ``recognition`` places the file (:func:`~swcraft_tools.requirements_sources.recognise`); ``stored`` is ``None``
    when the block holds no answers for its source yet. ``answers`` are the stored ones with the draft's merged over
    them (``drafted`` names those), then each unanswered field question a key of its exact name settles
    (``settled``).
    """

    document: NeedsDocument
    version: NeedsVersion
    recognition: Recognition
    stored: SourceAnswers | None
    answers: SourceAnswers
    drafted: tuple[str, ...] = ()
    settled: tuple[str, ...] = ()

    @property
    def source(self) -> str | None:
        """The key of the file's source, ``None`` while the source question is open."""
        return self.recognition.key

    @property
    def source_questions(self) -> tuple[OpenQuestion, ...]:
        """The question of the file's source: open when the file is placed in no source of the block."""
        reason = self.recognition.reason
        if reason is None:
            return ()
        return (OpenQuestion("source", reason, field=self.document.project),)


def answers_in_effect(
    text: str,
    answers: RequirementsImportAnswers,
    *,
    file_name: str,
    draft: SourceAnswers | None = None,
    placing: Placing | None = None,
) -> AnswersInEffect:
    """Return the envelope of the interchange *text*, its source and the answers in effect for it.

    *file_name* names a new source when nothing better does; *placing* gives each source key the ids its requirements
    hold in the model (none when absent), by which the file is recognised, and the answer to the source question.
    *draft* is merged over the stored answers of the source the file is placed in
    (:func:`~swcraft_tools.requirements_answers.merge`) and the result judged as the block would be.

    Raises:
        AnswersRefused: the meaning checks refuse *answers*, or the draft merged over them.
        InterchangeError: the first refusal of the envelope.
        SourceAnswerRefused: the source answer cannot place the file.
    """
    check_answers(answers)
    document, version = _envelope(text)
    recognition = recognise(
        document.project, frozenset(version.needs), answers, placing or Placing(), file_name=file_name
    )
    key = recognition.key
    stored = answers.sources.get(key) if key is not None else None
    merged = stored or SourceAnswers(project=document.project)
    drafted: tuple[str, ...] = ()
    if draft is not None:
        merged = merge(merged, draft)
        drafted = tuple(name for name in DRAFT_ANSWERS if name in draft.model_fields_set)
        name = key if key is not None else recognition.proposed
        problems = list(source_problems((BLOCK_KEY, "sources", name), name, merged))
        if problems:
            raise AnswersRefused(problems)
    filled = {
        name for raw in KeyJudge(merged).read_needs(version.needs) for name, value in raw.items() if not is_empty(value)
    }
    in_effect, settled = _settled(merged, filled)
    return AnswersInEffect(document, version, recognition, stored, in_effect, drafted, settled)


def _entries(reader: _NeedReader, needs: Mapping[str, object]) -> Iterator[Need | RemovedNeed | SkippedNeed]:
    for key, raw in needs.items():
        yield reader.read(key, raw)


def parse_needs_text(
    text: str,
    answers: RequirementsImportAnswers,
    *,
    file_name: str,
    draft: SourceAnswers | None = None,
    placing: Placing | None = None,
) -> SelectedNeeds:
    """Return the selected entries of one interchange document's text, read through the answers of its source.

    *file_name*, *draft* and *placing* are :func:`answers_in_effect`'s.

    Raises:
        AnswersRefused: the block's meaning checks refuse *answers*.
        InterchangeError: the first refusal of the file; :class:`QuestionsOpen` when the answers in effect leave a
            question open, :class:`AnswersClash` when two answered fields disagree.
        SourceAnswerRefused: the source answer cannot place the file.
    """
    effect = answers_in_effect(text, answers, file_name=file_name, draft=draft, placing=placing)
    if effect.source is None:
        raise QuestionsOpen(None, effect.source_questions)
    source, in_effect, version, first = effect.source, effect.answers, effect.version, effect.stored is None
    name = effect.document.current_version
    judge = KeyJudge(in_effect)
    keys = _key_table(judge, judge.read_needs(version.needs))
    reader = _NeedReader(judge, name, version.needs_schema, need_ids=frozenset(version.needs))
    try:
        questions = open_questions(in_effect, version.needs, first=first)
        if questions:
            raise QuestionsOpen(source, questions)
        entries = tuple(_entries(reader, version.needs))
        if version.needs_amount is not None and version.needs_amount != len(version.needs):
            raise InterchangeError(
                _pointer(_ENVELOPE.versions, name, _ENVELOPE.needs_amount),
                f"states {version.needs_amount} needs and the version holds {len(version.needs)}",
            )
    except InterchangeError as exc:
        exc.keys = keys
        raise
    return SelectedNeeds(
        baseline=name if name.strip() else None,
        in_file_order=entries,
        source=source,
        project=effect.document.project,
        answers=in_effect,
        settled=effect.settled,
        keys=keys,
        text_digest=hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest(),
        recognised_by=effect.recognition.by,
        known_sources=frozenset(answers.sources),
    )


def read_needs_text(path: Path) -> str:
    """Return the text of one interchange file: UTF-8, a leading byte order mark skipped.

    Raises:
        InterchangeError: the file cannot be read or is not UTF-8; it carries no pointer.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise InterchangeError(None, f"cannot read the file ({exc.strerror or exc})") from exc
    try:
        # RFC 8259 § 8.1 lets a parser ignore a leading byte order mark.
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InterchangeError(None, f"not UTF-8 text ({exc.reason} at byte {exc.start})") from exc
