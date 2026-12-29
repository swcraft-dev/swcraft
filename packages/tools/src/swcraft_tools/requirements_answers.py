"""The requirements import's stored answers: their meaning, a draft's merge, their text, its edit, the AI's fields.

The shape is :class:`~swcraft_tools.project.RequirementsImportAnswers`, which every command loads with the manifest.
What the answers mean is judged here and by the import alone (:func:`answer_problems`), so a block the import would
refuse stops no other command. :func:`block_replaced` composes the one new text of ``swcraft.yaml``: it replaces the
block's lines, keeps every other byte, a following key's leading comment included, and checks the result reads back;
the import's staged apply writes that text.

What it does not reach: a comment inside the block is lost on a rewrite (the block's header comment says so); the
edit refuses, rather than rewrites, a block holding a key no answer declares (loading dropped it) and a manifest
:mod:`~swcraft_tools.yaml_text_edit` cannot edit in place (a byte-order mark, a document marker past the first line,
mixed line ends, an explicit ``? key``, a key given twice, a merge key, and an anchor, alias or tag in or into the
block); and the meaning checks know no need file, so a field
or a type that no file holds is the survey's to find, never theirs.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import ValidationError

from swcraft_tools.project import ANY_KEY, ManifestShapeError, RequirementsImportAnswers, SourceAnswers, manifest_keys
from swcraft_tools.safety import ASIL_VALUES
from swcraft_tools.sphinx_needs_format import SPHINX_NEEDS
from swcraft_tools.undeclared_keys import undeclared_manifest_keys
from swcraft_tools.yaml_load import load_yaml_document
from swcraft_tools.yaml_text_edit import (
    FormRefused,
    composed_root,
    find_key,
    is_indirect,
    last_end,
    lf_text,
    line_end,
    line_start,
    refuse_characters,
    refuse_explicit_keys,
    refuse_mapping,
    same_value,
)

#: The manifest key of the block.
BLOCK_KEY = "requirements_import"

#: The comment under the block's key line, inside the block, so a rewrite replaces it rather than repeating it.
HEADER = "# Written by `swcraft import requirements`. Edit it by hand if you like; a comment inside it is not kept."

#: The two answers for a type of the file.
REQUIREMENT = "requirement"
NOT_IMPORTED = "not imported"
TYPE_ANSWERS = (REQUIREMENT, NOT_IMPORTED)

#: The answer for an ASIL value that states no level; the other answers are the levels.
NOT_SET = "not set"
LEVEL_ANSWERS = (*ASIL_VALUES, NOT_SET)

#: The two answers for a status value.
KEPT = "kept"
REMOVES = "removes"
STATUS_ANSWERS = (KEPT, REMOVES)

#: The answers that each name the fields of one of SWCraft's own questions; a field answers one of them at most.
FIELD_QUESTIONS = ("asil", "parent", "document", "status")

#: What only the import writes in a source's answers; a draft never holds them.
WRITTEN_BY_THE_IMPORT = ("project", "file")

#: The answers a draft may hold, each replacing the stored one whole.
DRAFT_ANSWERS = ("types", "asil", "parent", "document", "status", "context")

#: The keys SWCraft reads from every need without a question, so no answer names one.
IDENTITY_KEYS = (
    SPHINX_NEEDS.identity_keys.id,
    SPHINX_NEEDS.written_keys.title,
    SPHINX_NEEDS.identity_keys.type,
    SPHINX_NEEDS.body_key,
)

#: The longest source key, in characters.
SOURCE_KEY_LIMIT = 100

#: The categories of a character a source key refuses: a control character and a lone surrogate.
REFUSED_CATEGORIES = ("Cc", "Cs")

#: What YAML reads as a line break; a scalar holding one is double-quoted, where it is written as an escape.
_LINE_BREAKS = frozenset("\n\r\x85\u2028\u2029")

#: A scalar is written on one line, so nothing folds.
_ONE_LINE = 2**31 - 1


@dataclass(frozen=True)
class AnswerProblem:
    """One answer the import cannot use: *path* is the keys down to it from the manifest's top."""

    path: tuple[str, ...]
    problem: str

    def __str__(self) -> str:
        return f"{'.'.join(self.path)}: {self.problem}" if self.path else self.problem


class AnswersRefused(ValueError):
    """The answers hold *problems*, one line each; nothing was imported or written."""

    def __init__(self, problems: Sequence[AnswerProblem]) -> None:
        self.problems = tuple(problems)
        super().__init__("\n".join(str(problem) for problem in self.problems))


class ImportedRequirement(Protocol):
    """What :func:`context_fields` reads of a requirement."""

    @property
    def delivered(self) -> Mapping[str, object]: ...

    @property
    def import_source(self) -> str | None: ...


def check_source_key(key: str) -> str | None:
    """Return why *key* cannot name a source, or ``None`` when it can.

    A source key is non-empty, has no white space at either end, holds no control character or lone surrogate and
    is at most :data:`SOURCE_KEY_LIMIT` characters long.
    """
    if not key:
        return "the source key is empty"
    if key != key.strip():
        return "the source key starts or ends with white space"
    if any(unicodedata.category(character) in REFUSED_CATEGORIES for character in key):
        return "the source key holds a control character or a lone surrogate"
    if len(key) > SOURCE_KEY_LIMIT:
        return f"the source key has {len(key)} characters; at most {SOURCE_KEY_LIMIT} are allowed"
    return None


def answer_problems(answers: RequirementsImportAnswers) -> list[AnswerProblem]:
    """Return every meaning error of *answers*, source by source in key order, each naming its key path.

    Refused: a source key :func:`check_source_key` refuses, a type answered with a word outside
    :data:`TYPE_ANSWERS`, an ASIL meaning outside :data:`LEVEL_ANSWERS`, a status meaning outside
    :data:`STATUS_ANSWERS`, a field named twice in one answer, a field named by two of :data:`FIELD_QUESTIONS`, and
    an :data:`IDENTITY_KEYS` key named as a field. A field in ``context`` and in one of the others is valid.
    """
    problems: list[AnswerProblem] = []
    for key in sorted(answers.sources):
        problems.extend(source_problems((BLOCK_KEY, "sources", key), key, answers.sources[key]))
    return problems


def check_answers(answers: RequirementsImportAnswers) -> None:
    """Raise :class:`AnswersRefused` when :func:`answer_problems` finds any."""
    problems = answer_problems(answers)
    if problems:
        raise AnswersRefused(problems)


def source_problems(base: tuple[str, ...], key: str, source: SourceAnswers) -> Iterator[AnswerProblem]:
    """Yield every meaning error of one source's answers stored under *key*, each path starting with *base*."""
    refused = check_source_key(key)
    if refused is not None:
        yield AnswerProblem(base, refused)
    for type_name, answer in source.types.items():
        if answer not in TYPE_ANSWERS:
            yield AnswerProblem((*base, "types", type_name), _no_answer(answer, "a type", TYPE_ANSWERS))
    for name, choices in (("asil", LEVEL_ANSWERS), ("status", STATUS_ANSWERS)):
        for field, meanings in (getattr(source, name) or {}).items():
            for value, meaning in meanings.items():
                if meaning not in choices:
                    yield AnswerProblem((*base, name, field, value), _no_answer(meaning, f"a value of {name}", choices))
    named = _named_fields(source)
    for name, fields in named.items():
        for field in sorted({field for field in fields if fields.count(field) > 1}):
            yield AnswerProblem((*base, name), f"names the field '{field}' twice")
        for field in dict.fromkeys(field for field in fields if field in IDENTITY_KEYS):
            yield AnswerProblem(
                (*base, name),
                f"names '{field}', which SWCraft reads from every need itself and which no answer names",
            )
    owners: dict[str, list[str]] = {}
    for name in FIELD_QUESTIONS:
        for field in dict.fromkeys(named.get(name, [])):
            owners.setdefault(field, []).append(name)
    for field, questions in owners.items():
        if len(questions) > 1:
            yield AnswerProblem(
                base, f"the field '{field}' answers both {questions[0]} and {questions[1]}; a field answers one of them"
            )


def _named_fields(source: SourceAnswers) -> dict[str, list[str]]:
    """The fields each given answer names, in its order: the keys of a map, the items of a list."""
    named = {name: list(getattr(source, name) or ()) for name in FIELD_QUESTIONS}
    named["context"] = list(source.context)
    return {name: fields for name, fields in named.items() if fields}


def _no_answer(answer: str, what: str, choices: Sequence[str]) -> str:
    listed = ", ".join(f"'{choice}'" for choice in choices)
    return f"'{answer}' is no answer for {what}; the answers are {listed}"


def merge(stored: SourceAnswers | None, draft: SourceAnswers) -> SourceAnswers:
    """Return *stored* with each answer the *draft* holds replacing the stored one whole.

    An answer the draft does not hold keeps the stored one, so a client sends each answer it changes complete.
    ``project`` and ``file`` are the import's alone.

    Raises:
        AnswersRefused: when the draft holds ``project`` or ``file``, naming each.
    """
    written = [name for name in WRITTEN_BY_THE_IMPORT if name in draft.model_fields_set]
    if written:
        raise AnswersRefused(
            [AnswerProblem((name,), "is written by the import alone; a draft holds only answers") for name in written]
        )
    held = {name: getattr(draft, name) for name in DRAFT_ANSWERS if name in draft.model_fields_set}
    return (stored or SourceAnswers()).model_copy(update=held, deep=True)


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    built: dict[str, Any] = {}
    for key, value in pairs:
        if key in built:
            raise ValueError(f"the key '{key}' appears twice in one object")
        built[key] = value
    return built


def parse_draft(data: bytes) -> SourceAnswers:
    """Return the draft answers a client sends: one JSON object of one source's answers, the block's own shape.

    *data* is decoded as UTF-8 whatever the locale, a leading byte order mark skipped. The object holds the answers
    of :data:`DRAFT_ANSWERS` only; ``project`` and ``file`` are read so that :func:`merge` refuses them by name.

    Raises:
        AnswersRefused: the first problem, naming its key path in the object.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AnswersRefused([AnswerProblem((), f"not UTF-8 text ({exc.reason} at byte {exc.start})")]) from None
    try:
        value = json.loads(text, object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError) as exc:
        raise AnswersRefused([AnswerProblem((), f"not a JSON document ({exc})")]) from None
    if not isinstance(value, dict):
        raise AnswersRefused([AnswerProblem((), "must be a JSON object of one source's answers")])
    for key in value:
        if key not in (*DRAFT_ANSWERS, *WRITTEN_BY_THE_IMPORT):
            listed = ", ".join(DRAFT_ANSWERS)
            raise AnswersRefused([AnswerProblem((key,), f"is no answer; a draft holds only {listed}")])
    try:
        return SourceAnswers.model_validate(value, strict=True)
    except ValidationError as exc:
        error = exc.errors(include_url=False)[0]
        raise AnswersRefused([AnswerProblem(tuple(str(part) for part in error["loc"]), error["msg"])]) from None


def block_document(answers: RequirementsImportAnswers) -> dict[str, Any]:
    """Return the value the block's text reads back as: sources in key order, answers not given left out."""
    return {"sources": {key: _source_document(answers.sources[key]) for key in sorted(answers.sources)}}


def _source_document(source: SourceAnswers) -> dict[str, Any]:
    document: dict[str, Any] = {"project": source.project}
    if source.file is not None:
        document["file"] = source.file
    document["types"] = dict(source.types)
    for name in FIELD_QUESTIONS:
        value = getattr(source, name)
        if value is not None:
            document[name] = value
    document["context"] = list(source.context)
    return document


def render_block(answers: RequirementsImportAnswers) -> str:
    """Return the block's text: its key line, the header comment, then :func:`block_document` in block style.

    Lists are written as one-line flow lists and every scalar on one line, quoted where YAML would read it as
    something other than the string.
    """
    lines = [f"{BLOCK_KEY}:", f"  {HEADER}", *_mapping_lines(block_document(answers), 2)]
    return "".join(f"{line}\n" for line in lines)


def _mapping_lines(mapping: Mapping[str, Any], indent: int) -> Iterator[str]:
    for key, value in mapping.items():
        lead = f"{' ' * indent}{flow_scalar(key)}:"
        if isinstance(value, dict) and value:
            yield lead
            yield from _mapping_lines(value, indent + 2)
        elif isinstance(value, dict):
            yield f"{lead} {{}}"
        elif isinstance(value, list):
            yield f"{lead} [{', '.join(flow_scalar(item) for item in value)}]"
        else:
            yield f"{lead} {flow_scalar(value)}"


def flow_scalar(value: str | None) -> str:
    """Return *value* as one flow scalar: plain where it reads back as itself, else double-quoted over a line end."""
    text = yaml.safe_dump([value], default_flow_style=True, width=_ONE_LINE, allow_unicode=True)
    if any(character in _LINE_BREAKS for character in text[:-1]):
        text = yaml.safe_dump([value], default_flow_style=True, default_style='"', width=_ONE_LINE, allow_unicode=True)
    return text.strip()[1:-1]


def block_replaced(text: str, answers: RequirementsImportAnswers) -> str:
    """Return the manifest *text* with its block replaced by :func:`render_block`, or appended when it has none.

    The block's lines run from its key's line to the end of the line its value's text ends on; every other byte
    stays, line ends included. The result must read back as *text*'s document with the block's value replaced,
    or nothing is returned.

    Raises:
        FormRefused: a manifest this edit does not handle, or a result that does not read back.
    """
    refuse_characters(text)
    lf, crlf = lf_text(text)
    root = composed_root(lf)
    if not isinstance(root, yaml.MappingNode) or root.flow_style:
        raise FormRefused("the manifest is no block mapping")
    refuse_explicit_keys(lf, root)
    refuse_mapping(root)
    _refuse_undeclared_keys(lf)
    edited = _edited(lf, root, render_block(answers))
    _read_back(lf, edited, answers)
    return edited.replace("\n", "\r\n") if crlf else edited


def _refuse_undeclared_keys(text: str) -> None:
    """Refuse a key in the block no answer declares: loading dropped it, so the rewrite would lose it unsaid."""
    for item in undeclared_manifest_keys(text, load_yaml_document(text), manifest_keys(), any_key=ANY_KEY):
        if item.locator[:1] == (("field", BLOCK_KEY),):
            path = ".".join(str(name) for _, name in item.locator)
            raise FormRefused(
                f"'{path}' holds the key '{item.key}', which no answer declares and a rewrite would drop; rename "
                "or delete it (check-model names it)"
            )


def _edited(text: str, root: yaml.MappingNode, block: str) -> str:
    found = find_key(root, BLOCK_KEY)
    if found is None:
        return text + ("" if text.endswith("\n") else "\n") + block
    key, value = found
    start = line_start(text, key.start_mark.index)
    if is_indirect(text, key.end_mark.index, value):
        raise FormRefused("the block is an alias, anchored or tagged")
    closed = isinstance(value, yaml.CollectionNode) and not value.flow_style and value.value
    end = last_end(value) if closed else value.end_mark.index
    end = end if text[end - 1 : end] == "\n" else line_end(text, end)
    _refuse_indirect_nodes(text, root, value, start, end)
    return text[:start] + block + text[end:]


def _refuse_indirect_nodes(text: str, root: yaml.MappingNode, value: yaml.Node, start: int, end: int) -> None:
    """Refuse an anchor, an alias or a tag in the block's span, an alias out of it and one into it from elsewhere.

    The span's end is included: an empty value is marked where the next line starts.
    """
    inside = list(_nodes(value))
    for node in inside:
        at = node.start_mark.index
        if not start <= at <= end or text[at : at + 1] in ("&", "*", "!"):
            raise FormRefused("the block holds an anchor, an alias or a tag")
        if isinstance(node, yaml.MappingNode):
            refuse_mapping(node)
    held = {id(node) for node in inside}
    for key, other in root.value:
        if other is not value and any(id(node) in held for node in (*_nodes(key), *_nodes(other))):
            raise FormRefused("another key writes a value of the block through an alias")


def _nodes(root: yaml.Node) -> Iterator[yaml.Node]:
    """Every node under *root*, keys included, each once."""
    seen: set[int] = set()
    waiting = [root]
    while waiting:
        node = waiting.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        yield node
        if isinstance(node, yaml.MappingNode):
            waiting.extend(item for pair in node.value for item in pair)
        elif isinstance(node, yaml.SequenceNode):
            waiting.extend(node.value)


def _read_back(old: str, new: str, answers: RequirementsImportAnswers) -> None:
    before = load_yaml_document(old)
    after = load_yaml_document(new)
    expected = {key: item for key, item in before.items() if key != BLOCK_KEY} if isinstance(before, dict) else {}
    expected[BLOCK_KEY] = block_document(answers)
    if not same_value(after, expected):
        raise FormRefused("the rewritten manifest does not read back as the manifest with the new answers")
    if RequirementsImportAnswers.model_validate(after[BLOCK_KEY]) != answers:  # type: ignore[index]
        raise FormRefused("the rewritten block does not read back as the answers")


def read_manifest_text(manifest: Path) -> str:
    """Return the text of the manifest at *manifest* untranslated, so a CRLF file reads as CRLF.

    Raises:
        OSError: the file cannot be read.
        UnicodeDecodeError: it is not UTF-8.
    """
    return manifest.read_bytes().decode("utf-8")


def stored_answers(manifest: Path) -> RequirementsImportAnswers:
    """Return the answers *manifest* holds now, validating that block alone; a manifest without one holds none.

    Raises:
        OSError: the file cannot be read.
        ValueError: it is not UTF-8, is no mapping (:class:`~swcraft_tools.project.ManifestShapeError`), or its block
            is not answers (``ValidationError``).
        yaml.YAMLError: it is not YAML.
    """
    document = load_yaml_document(read_manifest_text(manifest))
    if not isinstance(document, dict):
        raise ManifestShapeError(type(document).__name__)
    return RequirementsImportAnswers.model_validate(document.get(BLOCK_KEY, {}))


def context_fields(requirement: ImportedRequirement, answers: RequirementsImportAnswers) -> dict[str, object]:
    """Return the kept fields handed to the AI with *requirement*'s text, under the team's names.

    The team's ``type`` comes first, then each ``context`` field of the requirement's source, in the answer's order,
    that its ``delivered`` holds; a requirement without a source, or whose source the answers do not hold, gets
    ``type`` alone. Only ``delivered`` is read.
    """
    source = requirement.import_source
    return _context(requirement.delivered, answers.sources.get(source) if source is not None else None)


def kept_fields(delivered: Mapping[str, object], source: SourceAnswers | None) -> dict[str, object]:
    """Return every field of a requirement's *delivered*, under the team's names, in the order a person reads them.

    *source* is the answers of the requirement's source, ``None`` when it has none the answers hold. The order is
    :func:`context_fields`' first, then each status field in the answer's order, then any other field (one the
    answers no longer name) in its stored order.
    """
    fields = _context(delivered, source)
    status = source.status if source is not None and source.status is not None else {}
    for name in (*status, *delivered):
        if name in delivered and name not in fields:
            fields[name] = delivered[name]
    return fields


def _context(delivered: Mapping[str, object], source: SourceAnswers | None) -> dict[str, object]:
    type_key = SPHINX_NEEDS.identity_keys.type
    fields: dict[str, object] = {type_key: delivered[type_key]} if type_key in delivered else {}
    for name in source.context if source is not None else ():
        if name in delivered and name not in fields:
            fields[name] = delivered[name]
    return fields
