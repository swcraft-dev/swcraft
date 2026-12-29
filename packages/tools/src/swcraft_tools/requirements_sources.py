"""The sources of a requirements import: which known source a needs file is, and the name a new one is offered.

:func:`recognise` decides a file's source by its Sphinx-Needs ``project`` and the ids it shares with what each
source holds in the model, never by its file name; a file it cannot place leaves the *source question* open, with
its :data:`SourceReason`, which a :class:`SourceAnswer` (``--as-source``, ``--new-source``) answers.
:func:`read_requirements_layer` reads the requirements layer once, for the file's placing
(:meth:`RequirementsLayer.by_source`: the ids each ``import_source`` key holds) and the import's plan alike, and
:func:`proposed_name` gives the key a new source is offered, which always passes
:func:`~swcraft_tools.requirements_answers.check_source_key`.

What it does not reach: a requirement whose ``import_source`` names no key of the block, which recognises nothing;
and whether the source an answer names may take the file's ids, which the import's plan decides.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path, PurePosixPath
from typing import Any, Literal, NamedTuple

from swcraft_tools.model_registry import ModelRegistry, current_registry
from swcraft_tools.model_state import (
    ModelRootNotFoundError,
    parse_element,
    parse_label,
    refuse_retired_storage,
    scan_layer,
)
from swcraft_tools.project import RequirementsImportAnswers
from swcraft_tools.requirements_answers import REFUSED_CATEGORIES, SOURCE_KEY_LIMIT, check_source_key
from swcraft_tools.schema import Requirement

#: The two answers to the source question: the file is a new version of a known source (``--as-source``), or
#: another file with other requirements, a source of its own (``--new-source``).
SourceAnswerKind = Literal["new version", "new source"]

#: How a file was placed: by the ids it shares with one source, as the one source of its project that holds no
#: requirement (a weak recognition, which either answer may overrule), as the first source of an empty block, or by
#: the source answer the run was given.
RecognisedBy = Literal["shared ids", "empty source", "first source"] | SourceAnswerKind

#: The command line's options for the two answers.
AS_SOURCE = "--as-source"
NEW_SOURCE = "--new-source"

#: Why the source question is open: no source records the file's project, the sources that record it hold none of
#: its ids, several of them hold some, or the project of a file into an empty block cannot name a source.
SourceReason = Literal["another project", "no shared id", "several sources", "unusable project"]

#: The key of a Sphinx-Needs ``project`` in the survey's ``source`` and the summary's.
PROJECT_KEY = "project"

#: The base of a proposed name when the file's name leaves nothing.
FALLBACK_NAME = "source"

_LAYER = "requirements"


@dataclass(frozen=True)
class Recognition:
    """The source a needs file is: ``key`` and how it was found, or ``None`` and why the question is open.

    ``proposed`` is the name a new source of the file is offered, given either way. A placed file carries ``key``
    and ``by`` and no ``reason``; an open one ``reason`` alone: any other mix raises ``ValueError``.
    """

    key: str | None
    by: RecognisedBy | None
    reason: SourceReason | None
    proposed: str

    def __post_init__(self) -> None:
        placed = self.key is not None
        if (self.by is not None) != placed or (self.reason is not None) == placed:
            raise ValueError(f"a recognition is placed (key and by) or open (a reason), not {self!r}")


@dataclass(frozen=True)
class SourceAnswer:
    """The answer to the source question a run is given: its *kind* and the source *name* it gives."""

    kind: SourceAnswerKind
    name: str

    @property
    def flag(self) -> str:
        """The command line's option for this answer."""
        return AS_SOURCE if self.kind == "new version" else NEW_SOURCE


@dataclass(frozen=True)
class Placing:
    """What places a needs file besides the file: the ids each source key holds in the model, and the run's answer."""

    held: Mapping[str, AbstractSet[str]] = field(default_factory=dict)
    answer: SourceAnswer | None = None


class SourceAnswerRefused(ValueError):
    """The source answer cannot place the file: it names no known source or a taken one, or the model contradicts it."""


def _suffixes() -> Iterator[str]:
    yield ""
    for number in count(2):
        yield f"-{number}"


def _checked(name: str) -> str:
    problem = check_source_key(name)
    if problem is not None:
        raise RuntimeError(f"the proposed source name {name!r} fails its own check: {problem}")
    return name


def proposed_name(project: str | None, file_name: str, taken: AbstractSet[str]) -> str:
    """Return the key a new source of the file is offered: never one of *taken*, always one the name check passes.

    The file's *project* when the check passes it and it is free; else *file_name* without its suffix, each control
    character or lone surrogate replaced by ``-`` and white space stripped from both ends, then ``-2``, ``-3`` and so
    on until it is free, cut so the suffix fits :data:`SOURCE_KEY_LIMIT`; when nothing is left, ``source-2``,
    ``source-3`` and so on.
    """
    if project is not None and check_source_key(project) is None and project not in taken:
        return project
    stem = PurePosixPath(file_name).stem
    base = "".join("-" if unicodedata.category(character) in REFUSED_CATEGORIES else character for character in stem)
    base = base.strip()
    if base:
        for suffix in _suffixes():
            name = base[: SOURCE_KEY_LIMIT - len(suffix)].rstrip() + suffix
            if name not in taken:
                return _checked(name)
    for number in count(2):
        name = f"{FALLBACK_NAME}-{number}"
        if name not in taken:
            return _checked(name)
    raise AssertionError("unreachable")  # pragma: no cover - count() never ends


def recognise(
    project: str | None,
    file_ids: AbstractSet[str],
    block: RequirementsImportAnswers,
    placing: Placing,
    *,
    file_name: str,
) -> Recognition:
    """Return the source of a needs file whose ``project`` is *project* and whose needs' ids are *file_ids*.

    *placing* gives each source key the ids of the model's requirements whose ``import_source`` it is. Among the
    sources of *block* recording *project* (``None`` for a file without one), the one holding at least one of
    *file_ids* is the file's; failing that, the one source of the project holding no requirement, while no source
    holds any of *file_ids*. An empty block takes the file as its first source under :func:`proposed_name`, unless
    the project cannot name one. Anything else leaves the question open, which the answer *placing* holds answers
    (:func:`answered`).

    Raises:
        SourceAnswerRefused: the answer cannot place the file.
    """
    found = _recognised(project, file_ids, block, placing.held, file_name=file_name)
    if placing.answer is None:
        return found
    return answered(found, placing.answer, file_ids, block, placing.held)


def _recognised(
    project: str | None,
    file_ids: AbstractSet[str],
    block: RequirementsImportAnswers,
    held: Mapping[str, AbstractSet[str]],
    *,
    file_name: str,
) -> Recognition:
    proposed = proposed_name(project, file_name, frozenset(block.sources))
    if not block.sources:
        if project is not None and check_source_key(project) is not None:
            return Recognition(None, None, "unusable project", proposed)
        return Recognition(proposed, "first source", None, proposed)
    shared = {key: len(held.get(key, frozenset()) & file_ids) for key in sorted(block.sources)}
    candidates = [key for key in shared if block.sources[key].project == project]
    matches = [key for key in candidates if shared[key]]
    if len(matches) == 1:
        return Recognition(matches[0], "shared ids", None, proposed)
    if matches:
        return Recognition(None, None, "several sources", proposed)
    if not candidates:
        return Recognition(None, None, "another project", proposed)
    if len(candidates) == 1 and not held.get(candidates[0]) and not any(shared.values()):
        return Recognition(candidates[0], "empty source", None, proposed)
    return Recognition(None, None, "no shared id", proposed)


def answered(
    found: Recognition,
    answer: SourceAnswer,
    file_ids: AbstractSet[str],
    block: RequirementsImportAnswers,
    held: Mapping[str, AbstractSet[str]],
) -> Recognition:
    """Return the file placed by *answer*, where :func:`recognise` alone *found* it.

    ``--as-source`` must name a known source, ``--new-source`` a free name the name check passes. A file recognised
    by the ids it shares with a source is a new version of that source and of no other; a weak recognition, the
    first source of an empty block and an open question are decided by the answer.

    Raises:
        SourceAnswerRefused: naming the answer and why, with the known sources or the recognised one.
    """
    name, flag = answer.name, answer.flag
    if answer.kind == "new version" and name not in block.sources:
        known = ", ".join(f"'{key}'" for key in sorted(block.sources))
        listed = f"the known sources are {known}" if known else f"none is known yet: answer {NEW_SOURCE}"
        raise SourceAnswerRefused(f"{flag} '{name}': no source of swcraft.yaml has that name; {listed}")
    if answer.kind == "new source":
        problem = check_source_key(name)
        if problem is not None:
            raise SourceAnswerRefused(f"{flag}: {problem}")
        if name in block.sources:
            raise SourceAnswerRefused(
                f"{flag} '{name}': a source of that name is known already; for a new version of it, "
                f"answer {AS_SOURCE} '{name}'"
            )
    recognised = found.key
    if found.by == "shared ids" and recognised is not None and recognised != name:
        shared = len(held.get(recognised, frozenset()) & file_ids)
        ids = f"{shared} id{'' if shared == 1 else 's'} with the source '{recognised}'"
        if answer.kind == "new version":
            why = f"so it is a new version of '{recognised}', not of '{name}'"
        else:
            why = "so it is a new version of it, whose ids no second source can hold"
            why += f": answer {AS_SOURCE} '{recognised}'"
        raise SourceAnswerRefused(f"{flag} '{name}': the file shares {ids}, {why}")
    return Recognition(name, answer.kind, None, found.proposed)


def source_object(
    recognition: Recognition,
    project: str | None,
    file_ids: AbstractSet[str],
    block: RequirementsImportAnswers,
    held: Mapping[str, AbstractSet[str]],
) -> dict[str, Any]:
    """Return the survey's ``source``: the file's project, its recognised key, every known source, the proposal.

    Each known source, in key order, carries its key, recorded ``project`` and ``file``, how many requirements it
    holds and how many of *file_ids* are among them.
    """
    return {
        PROJECT_KEY: project,
        "key": recognition.key,
        "recognisedBy": recognition.by,
        "known": [
            {
                "key": key,
                PROJECT_KEY: block.sources[key].project,
                "file": block.sources[key].file,
                "heldRequirements": len(held.get(key, frozenset())),
                "sharedIds": len(held.get(key, frozenset()) & file_ids),
            }
            for key in sorted(block.sources)
        ],
        "proposedName": recognition.proposed,
    }


class RequirementFile(NamedTuple):
    """One file of the model's requirements layer: its model-root-relative target and its element."""

    target: str
    requirement: Requirement


@dataclass(frozen=True)
class RequirementsLayer:
    """The model's requirements layer, read once (:func:`read_requirements_layer`): its root and its files.

    One command reads the layer once and hands it to both readers: the file's placing
    (:meth:`by_source`) and the import's plan, which takes it in place of the model root. ``files`` are in file
    order, an id two files declare once per file.
    """

    root: Path
    files: tuple[RequirementFile, ...]

    def by_source(self) -> dict[str, frozenset[str]]:
        """For each ``import_source`` key the layer's requirements hold, the ids of those requirements."""
        found: dict[str, set[str]] = {}
        for entry in self.files:
            if entry.requirement.import_source is not None:
                found.setdefault(entry.requirement.import_source, set()).add(entry.requirement.id)
        return {key: frozenset(ids) for key, ids in found.items()}


def read_requirements_layer(model_root: str | Path, *, registry: ModelRegistry | None = None) -> RequirementsLayer:
    """Read the requirements layer of the model at *model_root*: one scan, each file parsed and validated.

    Raises:
        ModelRootNotFoundError, RetiredStorageError, ElementParseError: the model cannot be read; each names the
            directory or the file it refuses.
    """
    registry = registry or current_registry()
    root = Path(model_root)
    if not root.exists():
        raise ModelRootNotFoundError(root)
    refuse_retired_storage(root, registry=registry)
    label = parse_label(registry.layer(_LAYER))
    files = tuple(
        RequirementFile(
            entry.path.relative_to(root).as_posix(),
            parse_element(entry.path, label, Requirement.model_validate, root),
        )
        for entry in scan_layer(root, _LAYER, registry=registry).files
    )
    return RequirementsLayer(root, files)
