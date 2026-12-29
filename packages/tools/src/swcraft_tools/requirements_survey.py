"""The survey of a requirements interchange file: what the import asks about it, as data for any client.

:func:`survey` reads a needs file's envelope and needs through the answers in effect (the source's stored answers, a
draft merged over them, the field questions a key of their exact name settles) and returns one JSON object: the
file's source (its project, the source it is recognised as, every known source, the name a new one is offered),
types, keys and field list, the levels, the answers in effect with where each came from, the optional ``context``
question, the open questions with every value they are about, the clashes between the fields of one answer, and the
consequence of each answer *none*. Its shape is the package-data schema :data:`SCHEMA_RESOURCE`. It writes nothing
and reads no model: the ids each source holds in it are handed in.

Its size is bounded by the file's key set and :data:`VALUE_CAP` values a key, never by the number of needs; the open
questions grow only with the values no answer gives. What it does not reach: the length of a value, which no cap
bounds; a need that is no JSON object, or whose type is no string, which it counts nowhere (the import refuses it);
and any check of a need's own values, which the import makes.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import DRAFT_ANSWERS, FIELD_QUESTIONS, IDENTITY_KEYS, LEVEL_ANSWERS
from swcraft_tools.requirements_interchange import (
    AnswersInEffect,
    KeyJudge,
    OpenQuestion,
    answers_in_effect,
    disagreement,
    is_empty,
    is_link_field,
    mirrored_link,
    open_questions,
)
from swcraft_tools.requirements_sources import Placing, source_object
from swcraft_tools.sphinx_needs_format import SPHINX_NEEDS

#: The schema's package-data file name, beside this module.
SCHEMA_RESOURCE = "requirements_questions.schema.json"

#: The survey document's ``kind`` and ``schemaVersion``.
SURVEY_KIND = "requirements-questions"
SURVEY_SCHEMA_VERSION = 1

#: The most values of a key the survey lists for display; an open question lists every value it is about.
VALUE_CAP = 50

#: The most need ids a clash names.
CLASH_IDS = 5

#: Where an answer in effect came from.
STORED = "stored"
SETTLED_BY_NAME = "settled by name"
DRAFT = "draft"

_TYPE = SPHINX_NEEDS.identity_keys.type
_TITLE = SPHINX_NEEDS.written_keys.title
_TYPE_NAME = SPHINX_NEEDS.type_name_key
_NOT_OFFERED = frozenset(SPHINX_NEEDS.not_kept_keys) - frozenset(SPHINX_NEEDS.offered_as_document)

#: The answers whose fields must agree on a need; the parents' fields are joined instead.
_AGREEING = tuple(question for question in FIELD_QUESTIONS if question != "parent")


class Consequence(NamedTuple):
    """What an answer *none* means, and the constructs that sentence rests on (rule ids or ``module.py::qualname``)."""

    sentence: str
    rests_on: tuple[str, ...]


#: The consequence of each field question answered *none*, in :data:`FIELD_QUESTIONS`' order.
CONSEQUENCES: dict[str, Consequence] = dict(
    zip(
        FIELD_QUESTIONS,
        (
            Consequence(
                "No ASIL: the requirements take no part in the safety checks",
                ("rule:safety.component-below-requirements", "rule:trace.decomposition-context-mismatch"),
            ),
            Consequence(
                "No parent: there is no chain to the requirements they derive from",
                ("rule:trace.derived-from-unknown-target", "rule:trace.derived-from-cycle"),
            ),
            Consequence(
                "No document: every requirement is in one group, without a document",
                ("requirement_links.py::_document_order_key",),
            ),
            Consequence(
                "No status: no requirement is left out because of its status",
                ("requirements_import.py::_complete_set",),
            ),
        ),
        strict=True,
    )
)


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _counted(pairs: Iterable[tuple[object, int]]) -> list[dict[str, Any]]:
    return [{"value": value, "count": count} for value, count in pairs]


class _Values:
    """The distinct values of one key, each with how many times the read needs hold it, in first occurrence."""

    def __init__(self) -> None:
        self.found: dict[str, tuple[object, int]] = {}

    def add(self, value: object) -> None:
        for item in value if isinstance(value, list) else (value,):
            text = _canonical(item)
            first, count = self.found.get(text, (item, 0))
            self.found[text] = (first, count + 1)

    def listed(self) -> list[dict[str, Any]]:
        """The first :data:`VALUE_CAP` values, the most frequent first, then in first occurrence."""
        ranked = sorted(self.found.values(), key=lambda pair: -pair[1])
        return _counted(ranked[:VALUE_CAP])


def _types(needs: Mapping[str, object]) -> list[dict[str, Any]]:
    """Every type the file holds, the largest count first, then in first occurrence."""
    found: dict[str, dict[str, Any]] = {}
    for raw in needs.values():
        need_type = raw.get(_TYPE) if isinstance(raw, dict) else None
        if not isinstance(raw, dict) or not isinstance(need_type, str):
            continue
        if need_type not in found:
            title = raw.get(_TITLE)
            found[need_type] = {"name": need_type, "count": 0, "example": title if isinstance(title, str) else None}
            found[need_type]["typeNames"] = []
        entry = found[need_type]
        entry["count"] += 1
        type_name = raw.get(_TYPE_NAME)
        if isinstance(type_name, str) and type_name and type_name not in entry["typeNames"]:
            entry["typeNames"].append(type_name)
    return sorted(found.values(), key=lambda entry: -entry["count"])


def _keys(effect: AnswersInEffect, read: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every key the read needs hold, in first occurrence, with its counts, an example, its class and its values."""
    judge = KeyJudge(effect.answers)
    held: dict[str, list[int]] = {}
    examples: dict[str, object] = {}
    values: dict[str, _Values] = {}
    for raw in read:
        for name, value in raw.items():
            counts = held.setdefault(name, [0, 0])
            counts[0] += 1
            if is_empty(value):
                continue
            counts[1] += 1
            examples.setdefault(name, value)
            values.setdefault(name, _Values()).add(value)
    return [
        {
            "key": name,
            "held": counts[0],
            "filled": counts[1],
            "example": examples.get(name),
            "linkField": is_link_field(effect.version.needs_schema, name),
            "fate": judge.fate(name).fate,
            "distinctValues": len(values[name].found) if name in values else 0,
            "values": values[name].listed() if name in values else [],
        }
        for name, counts in held.items()
    ]


def _offered(entry: Mapping[str, Any]) -> bool:
    """Whether a key is a field the questions offer: filled by a need, no identity key, no mirror, no build's key.

    The one key of the build offered is the declared table's document (``docname``).
    """
    name = entry["key"]
    if not entry["filled"] or name in IDENTITY_KEYS or name in _NOT_OFFERED:
        return False
    return mirrored_link(name) is None


def _answers(effect: AnswersInEffect) -> dict[str, dict[str, Any]]:
    """Each answer in effect, with where it came from: ``None`` for an answer not given."""
    answers: dict[str, dict[str, Any]] = {}
    for question in DRAFT_ANSWERS:
        value = getattr(effect.answers, question)
        origin: str | None = None
        if question in effect.drafted:
            origin = DRAFT
        elif question in effect.settled:
            origin = SETTLED_BY_NAME
        elif effect.stored is not None and getattr(effect.stored, question) is not None:
            origin = STORED
        answers[question] = {"answer": value, "origin": origin}
    return answers


def _choices(fields: list[str], answers: SourceAnswers) -> list[str]:
    """The ``context`` question's choices: the field list, then any field an answer in effect names beyond it."""
    named = [name for question in (*FIELD_QUESTIONS, "context") for name in getattr(answers, question) or ()]
    return list(dict.fromkeys([*fields, *named]))


def _question(question: OpenQuestion) -> dict[str, Any]:
    return {
        "topic": question.topic,
        "reason": question.reason,
        "field": question.field,
        "values": _counted(question.values),
    }


def _clashes(answers: SourceAnswers, needs: Mapping[str, object]) -> list[dict[str, Any]]:
    """For each answer of several fields whose filled fields disagree on a read need: the count and the first ids."""
    judge = KeyJudge(answers)
    clashes: list[dict[str, Any]] = []
    for question in _AGREEING:
        if len(getattr(answers, question) or ()) < 2:
            continue
        found = [
            (key, pair)
            for key, raw in needs.items()
            if isinstance(raw, dict)
            and not judge.skips(raw)
            and (pair := disagreement(answers, raw, question)) is not None
        ]
        if found:
            first_id, pair = found[0]
            clashes.append(
                {
                    "answer": question,
                    "count": len(found),
                    "firstIds": [key for key, _ in found[:CLASH_IDS]],
                    "first": {"need": first_id, "fields": [{"field": f, "value": v} for f, v in pair]},
                }
            )
    return clashes


def survey(
    text: str,
    stored: RequirementsImportAnswers,
    draft: SourceAnswers | None = None,
    *,
    file_name: str,
    placing: Placing | None = None,
) -> dict[str, Any]:
    """Return the survey of the interchange *text* under the *stored* answers with *draft* merged over its source's.

    *file_name* and *placing* are :func:`~swcraft_tools.requirements_interchange.answers_in_effect`'s, so the survey
    answers for the source the file is placed in, by the model or by the source answer. The document is
    JSON-ready and matches :data:`SCHEMA_RESOURCE`; its ``source`` has the ``key`` ``None`` when the file is placed
    in no source of the block, which is then its first open question.

    Raises:
        AnswersRefused: the meaning checks refuse the stored answers, or the draft merged over them.
        InterchangeError: the envelope's first refusal.
        SourceAnswerRefused: the source answer cannot place the file.
    """
    placing = placing or Placing()
    effect = answers_in_effect(text, stored, file_name=file_name, draft=draft, placing=placing)
    needs = effect.version.needs
    source = source_object(effect.recognition, effect.document.project, frozenset(needs), stored, placing.held)
    read = KeyJudge(effect.answers).read_needs(needs)
    keys = _keys(effect, read)
    fields = [entry for entry in keys if _offered(entry)]
    questions = (*effect.source_questions, *open_questions(effect.answers, needs, first=effect.stored is None))
    return {
        "kind": SURVEY_KIND,
        "schemaVersion": SURVEY_SCHEMA_VERSION,
        "source": source,
        "currentVersion": effect.document.current_version,
        "needCount": len(needs),
        "readNeeds": len(read),
        "types": _types(needs),
        "keys": keys,
        "fields": [{"key": entry["key"], "filled": entry["filled"], "example": entry["example"]} for entry in fields],
        "levels": list(LEVEL_ANSWERS),
        "answers": _answers(effect),
        "contextQuestion": {"optional": True, "choices": _choices([entry["key"] for entry in fields], effect.answers)},
        "openQuestions": [_question(question) for question in questions],
        "clashes": _clashes(effect.answers, needs),
        "consequences": [
            {"answer": question, "sentence": consequence.sentence} for question, consequence in CONSEQUENCES.items()
        ],
    }


def document_json(document: Mapping[str, Any]) -> str:
    """Return the survey or the summary *document* as the command prints it: indented JSON, a lone surrogate escaped."""
    text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    # Outside a string JSON holds no surrogate, and inside one "\\udcXX" is the JSON escape of it.
    return text.encode("utf-8", "backslashreplace").decode("utf-8")
