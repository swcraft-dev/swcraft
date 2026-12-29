"""What every host's judgment shares: the host names, the payload, the projects and the path readings.

The Copilot tool tables and the Copilot call's judgment, :class:`Decision`, :class:`GuardedProject`,
project discovery for every host, and the glob, brace, tilde, MSYS, handoff and home readings.
"""

from __future__ import annotations

import functools
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from swcraft_tools import guard_model_paths, kiro_paths, tilde_paths
from swcraft_tools.project import (
    MANIFEST_FILENAME,
    SwcraftProject,
    path_contains,
    paths_overlap,
    project_relative_name,
    require_project,
    resolved_path,
)
from swcraft_tools.rendering import path_free
from swcraft_tools.swcraft_home import reviews_location

#: The agent hosts whose hook dialect the guard speaks, the default first: ``swcraft guard --host <host>``.
HOSTS = ("copilot", "codex", "claude", "kiro")

COPILOT, CODEX, CLAUDE, KIRO = HOSTS

#: The tools that read one file or list one directory. ``Read``, ``NotebookRead`` and ``LS`` are the hook-side
#: names; ``view`` is the SDK name a host may send; ``read`` is the custom-agent alias of ``Read`` and
#: ``NotebookRead``, judged although no hook payload naming it was observed; ``read_file`` is the read tool a
#: Copilot CLI custom agent's profile may list. A name matches casefolded (every alias is case-insensitive), so
#: ``READ`` or ``ls`` is one.
READ_TOOLS = frozenset({"Read", "read", "view", "NotebookRead", "LS", "read_file"})

#: The tools that search a tree, under both name sets, ``rg``, and ``search`` -- the custom-agent alias for
#: ``Grep`` and ``Glob``, judged on the same terms as ``read`` -- and the search tools a Copilot CLI custom agent's
#: profile may list, ``grep_search``, ``file_search`` and ``semantic_search``, which name no root: each is rooted
#: at the payload's ``cwd``. Matched casefolded.
SEARCH_TOOLS = frozenset(
    {"Grep", "Glob", "grep", "glob", "rg", "search", "grep_search", "file_search", "semantic_search"}
)

READ_FOLDED = frozenset(tool.casefold() for tool in READ_TOOLS)
_SEARCH_FOLDED = frozenset(tool.casefold() for tool in SEARCH_TOOLS)

#: Where a read tool's path arrives; every key present is judged. ``filePath`` is ``read_file``'s.
READ_PATH_KEYS = ("path", "file_path", "notebook_path", "filePath")

#: Where a search tool's root arrives, every key present judged: ``path`` a string, ``paths`` the list a
#: ``Grep`` carries. Without a root the root is the payload's ``cwd``.
SEARCH_PATH_KEYS = ("path", "paths")

#: Where a search tool's glob arrives, per tool: a ``Glob``'s ``pattern`` is a
#: glob, a ``Grep``'s is a regular expression and never a path, and each takes a
#: ``glob`` filter. A glob's literal leading directories are judged as a root is,
#: per brace expansion; a ``..`` after its first wildcard makes it unjudgeable.
GLOB_PATH_KEYS = {
    "Glob": ("pattern", "glob"),
    "glob": ("pattern", "glob"),
    "Grep": ("glob",),
    "grep": ("glob",),
    "rg": ("glob",),
    "search": ("pattern", "glob"),
}

#: :data:`GLOB_PATH_KEYS` under casefolded tool names. ``search`` may be either
#: tool, so its ``pattern`` is judged as a glob: a regular expression read as one
#: only judges more, the fail-closed direction.
GLOB_KEYS_FOLDED = {tool.casefold(): keys for tool, keys in GLOB_PATH_KEYS.items()}

#: A saved Copilot answer's file name: ``<epoch-ms>-copilot-tool-output-<hex>.txt``. A host format, not a
#: contract.
SAVED_ANSWER_NAME = re.compile(r"[^/\\]*-copilot-tool-output-[0-9A-Fa-f]+\.txt")

#: The components no engine matches to ``..``: POSIX ``glob``, bash (even with
#: ``dotglob``), minimatch (even with ``dot``), Python's ``glob`` and globset all
#: require a leading ``.`` to be written, and never match ``.`` or ``..`` by a
#: wildcard.
_NEVER_CLIMBS = frozenset({"*", "**"})

#: The one drive spelling judged: a letter and a colon (:func:`judgeable_here`).
_DRIVE_LETTER = re.compile(r"[A-Za-z]:")

#: The longest glob judged; a longer one is denied unjudged, which bounds the brace scan.
MAX_GLOB_LENGTH = 4096

#: The most brace expansions one glob is judged by; past it the glob is unresolvable.
_MAX_EXPANSIONS = 256


@dataclass(frozen=True)
class Decision:
    """One hook answer: allow, or deny with the sentence the agent is shown."""

    allow: bool
    reason: str | None = None


@dataclass(frozen=True)
class GuardedProject:
    """What the guard knows of the project at a directory.

    ``present`` is whether ``swcraft.yaml`` is there at all; ``project`` is the
    loaded manifest, or ``None`` with ``problem`` naming why it could not be
    loaded, path-free. ``manifest`` is the manifest's path when it is present;
    it takes no part in a comparison.
    """

    present: bool
    project: SwcraftProject | None = None
    problem: str | None = None
    manifest: Path | None = field(default=None, compare=False)


@dataclass(frozen=True, kw_only=True)
class ReadRule:
    """How one read or search call is judged: its kind, where its paths and globs are, and its search policy.

    ``narrow`` roots a search naming no root at its globs' literal leading directories (:func:`search_roots`);
    ``search_remedy`` ends a search's denial.
    """

    is_read: bool
    path_keys: tuple[str, ...]
    glob_keys: tuple[str, ...]
    narrow: bool = False
    search_remedy: str = "Narrow the search to a directory outside the model, or ask the SWCraft tools."


def parse_payload(data: bytes) -> Mapping[str, object] | None:
    """The hook payload decoded as UTF-8 JSON, or ``None`` when it is not a JSON object.

    JSON the interpreter cannot parse (``RecursionError``, the digit limit's
    ``ValueError``) raises, and :func:`run_hook` answers it as unexpected, which fails closed in a project.
    """
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def payload_directory(payload: Mapping[str, object], working_directory: Path) -> Path:
    """The payload's ``cwd`` when it carries a non-empty string, else *working_directory*."""
    cwd = payload.get("cwd")
    return Path(cwd) if isinstance(cwd, str) and cwd else working_directory


def manifest_present(directory: Path) -> bool:
    """Whether anything is at ``<directory>/swcraft.yaml``: the one presence rule of the guard.

    Only a path that is genuinely not there -- no entry, or a parent that is no
    directory -- is absent. A directory, a broken symbolic link, or an entry whose
    status cannot be read is present, so the guard fails closed on it.
    """
    return _entry_present(directory / MANIFEST_FILENAME)


def read_project(directory: Path) -> GuardedProject:
    """``<directory>/swcraft.yaml`` through :func:`~swcraft_tools.project.require_project`, never a walk."""
    manifest = directory / MANIFEST_FILENAME
    if not manifest_present(directory):
        return GuardedProject(present=False)
    try:
        return GuardedProject(present=True, project=require_project(str(manifest)), manifest=manifest)
    except Exception as exc:  # noqa: BLE001 -- hook: every refusal of the loader, and a read that fails
        problem = " ".join(path_free(exc, _resolved_directory(directory)).split())
        return GuardedProject(present=True, problem=problem, manifest=manifest)


def guarded_project(directory: Path, host: str = COPILOT) -> GuardedProject:
    """The first project *host*'s hook guards for a call made in *directory*, or no project.

    The first of :func:`guarded_projects`."""
    return guarded_projects(directory, host)[0]


def guarded_projects(directory: Path, host: str = COPILOT) -> list[GuardedProject]:
    """Every project *host*'s hook guards for a call made in *directory*.

    Each is read by :func:`read_project`; ``[GuardedProject(present=False)]`` when there is none.

    Copilot: *directory* itself, never a walk. Codex: :func:`codex_project_directory`. Claude Code:
    :func:`claude_project_directory`'s walk from *directory* **and** :func:`claude_session_project`, the same
    directory once. Kiro: :func:`kiro_project_directory`'s walk from *directory* **and** from the process's
    working directory, which Kiro sets to the project root. The second anchor keeps the session's project guarded
    when the payload's ``cwd`` follows a ``cd`` out of it or into a nested one.
    """
    found = project_directories(host, directory)
    return [read_project(each) for each in found] or [GuardedProject(present=False)]


def project_directories(host: str, directory: Path) -> list[Path]:
    """The project directories *host*'s dialect finds for *directory*; an empty list is no project."""
    if host == CODEX:
        found = codex_project_directory(directory)
        return [] if found is None else [found]
    if host == CLAUDE:
        candidates = [claude_project_directory(directory), claude_session_project()]
        return distinct_directories([candidate for candidate in candidates if candidate is not None])
    if host == KIRO:
        candidates = [kiro_project_directory(directory), kiro_project_directory(Path.cwd())]
        return distinct_directories([candidate for candidate in candidates if candidate is not None])
    return [directory] if manifest_present(directory) else []


def directory_identity(directory: Path) -> tuple[object, ...]:
    """What makes *directory* one folder on disk.

    Its ``(st_dev, st_ino)``, or -- when it cannot be stat'ed or the filesystem reports no file id -- its exact resolved
    spelling. Never a casefolded text: two folders whose names differ only by case are two projects on a case-sensitive
    filesystem."""
    try:
        status = directory.stat()
    except OSError:
        return ("path", str(directory))
    if not status.st_ino:  # a filesystem that reports no file id (FAT on Windows) identifies nothing by it
        return ("path", str(directory))
    return ("inode", status.st_dev, status.st_ino)


def distinct_directories(
    candidates: list[Path], identity: Callable[[Path], tuple[object, ...]] = directory_identity
) -> list[Path]:
    """*candidates* in order, each folder on disk once.

    A directory is dropped only when *identity* says an earlier one is the same folder on disk; a pair it cannot tell
    apart is judged twice, which is harmless (every deny wins)."""
    unique: dict[tuple[object, ...], Path] = {}
    for candidate in candidates:
        unique.setdefault(identity(candidate), candidate)
    return list(unique.values())


def codex_project_directory(directory: Path) -> Path | None:
    """The nearest directory holding both ``swcraft.yaml`` and :data:`CODEX_HOOK_FILE`, or ``None``.

    Walked from *directory* up to the filesystem root; ``None`` when there is none.

    Both entries are judged by the presence rule of :func:`manifest_present`.
    """
    return _project_directory(directory, (CODEX_HOOK_FILE,))


def claude_project_directory(directory: Path) -> Path | None:
    """The nearest directory holding both ``swcraft.yaml`` and one of :data:`CLAUDE_SETTINGS_FILES`, or ``None``.

    Walked from *directory* up to the filesystem root; ``None`` when there is none. Either settings file may declare the
    hook."""
    return _project_directory(directory, CLAUDE_SETTINGS_FILES)


def claude_session_project() -> Path | None:
    """The directory ``CLAUDE_PROJECT_DIR`` names when it holds a Claude Code project itself, or ``None``.

    It must hold ``swcraft.yaml`` and one of :data:`CLAUDE_SETTINGS_FILES` itself (no walk); ``None`` when the variable
    is unset or empty, or the directory holds no such project."""
    named = os.environ.get("CLAUDE_PROJECT_DIR")
    if not named:
        return None
    directory = _resolved_directory(Path(named))
    if manifest_present(directory) and any(_entry_present(directory / marker) for marker in CLAUDE_SETTINGS_FILES):
        return directory
    return None


def kiro_project_directory(directory: Path) -> Path | None:
    """The nearest directory holding both ``swcraft.yaml`` and an entry at :data:`KIRO_HOOKS_FOLDER`, or ``None``.

    Walked from *directory* up to the filesystem root; ``None`` when there is none. The folder, not a file in it, marks
    the project: a user may rename the hook file."""
    return _project_directory(directory, (KIRO_HOOKS_FOLDER,))


def _project_directory(directory: Path, markers: tuple[Path, ...]) -> Path | None:
    """The nearest directory, from *directory* upwards, holding ``swcraft.yaml`` and any of *markers*.

    Each entry is judged by the presence rule of :func:`manifest_present`."""
    start = _resolved_directory(directory)
    for candidate in (start, *start.parents):
        if manifest_present(candidate) and any(_entry_present(candidate / marker) for marker in markers):
            return candidate
    return None


def _entry_present(path: Path) -> bool:
    """:func:`manifest_present`'s rule for any path: only a genuinely missing entry is absent."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True
    return True


def _resolved_directory(directory: Path) -> Path:
    """*directory* resolved as the manifest's roots are, for naming a file relative to it."""
    try:
        return Path(resolved_path(directory))
    except (OSError, ValueError):
        return directory


def is_saved_answer(resolved: str) -> bool:
    """Whether *resolved* is a saved Copilot answer: directly in the temporary directory, named as one."""
    candidate = Path(resolved)
    return bool(SAVED_ANSWER_NAME.fullmatch(candidate.name)) and str(candidate.parent) == resolved_path(
        Path(tempfile.gettempdir())
    )


def decide_call(
    tool: object,
    arguments: Mapping[str, object] | None,
    payload: Mapping[str, object],
    working_directory: Path,
    guarded: GuardedProject,
) -> Decision:
    """The answer to one ``(tool name, arguments)`` reading under the Copilot tables; every other tool allowed."""
    if not isinstance(tool, str) or not is_judged(tool):
        return Decision(allow=True)
    return decide_read_or_search(read_rule(tool), arguments, payload, working_directory, guarded)


def read_rule(tool: str) -> ReadRule:
    """The Copilot rule for the judged read or search *tool*: its kind and its path and glob keys, by folded name."""
    folded = tool.casefold()
    is_read = folded in READ_FOLDED
    return ReadRule(
        is_read=is_read,
        path_keys=READ_PATH_KEYS if is_read else SEARCH_PATH_KEYS,
        glob_keys=GLOB_KEYS_FOLDED.get(folded, ()),
    )


def decide_read_or_search(
    rule: ReadRule,
    arguments: Mapping[str, object] | None,
    payload: Mapping[str, object],
    working_directory: Path,
    guarded: GuardedProject,
) -> Decision:
    """The read or search rule for a call of that kind, then :func:`model_path_decision`.

    The rule is ``docs/guide/model-guard.md``, *Under Copilot*; the call's paths are under ``rule.path_keys`` and its
    globs under ``rule.glob_keys``.

    With ``rule.narrow`` (Kiro's search tools, which carry no root key) a search naming no root is rooted at its globs'
    literal leading directories (:func:`search_roots`). ``rule.search_remedy`` ends a search's denial."""
    if not guarded.present:
        return Decision(allow=True)
    directory = payload_directory(payload, working_directory)

    written = written_paths(arguments or {}, rule.path_keys)
    # An unjudgeable entry never reaches ``resolve``: ``judgeable_here`` takes the length of a string.
    targets = [None if path is None else resolve(directory, path) for path in written]
    if rule.is_read and targets and all(target is not None and is_saved_answer(target) for target in targets):
        return Decision(allow=True)

    if guarded.project is None:
        return Decision(
            allow=False,
            reason=(
                f"SWCraft: this project's swcraft.yaml cannot be read ({guarded.problem}), so its model directory "
                "is not known and every file read and search is refused until the manifest is fixed; a saved "
                "SWCraft answer may be viewed."
            ),
        )

    project = guarded.project
    model_root = project.resolved_model_root
    if arguments is None:
        return Decision(
            allow=False,
            reason=(
                f"{_model_reason(project)} This call's arguments could not be decoded, so its path cannot be judged."
            ),
        )
    if rule.is_read:
        if any(target is None or path_contains(model_root.casefold(), target.casefold()) for target in targets):
            return Decision(allow=False, reason=_model_reason(project))
    elif any(
        root is None or paths_overlap(model_root, root)
        for root in search_roots(targets, rule.glob_keys, arguments, directory, rule.narrow)
    ):
        return Decision(allow=False, reason=f"{_model_reason(project)} {rule.search_remedy}")
    return model_path_decision(project, directory, written, [arguments.get(key) for key in rule.glob_keys])


def model_path_decision(
    project: SwcraftProject,
    directory: Path,
    paths: Sequence[object],
    globs: Sequence[object] = (),
    *,
    end: float | None = None,
) -> Decision:
    """An allow, or the denial of a path or glob expansion that names the model folder or a model entry.

    A string of *paths*, or an expansion of a string of *globs*, is denied when it holds the model folder's path or ends
    like a model entry (``docs/guide/model-guard.md``, *The model's own names*); the work stops at the run's bound,
    lowered to the monotonic *end*, and refuses past it."""
    expanded = [expansion for glob in globs if isinstance(glob, str) for expansion in brace_expansions(glob) or ()]
    if not expanded and not any(isinstance(path, str) for path in paths):
        return Decision(allow=True)
    roots = guard_model_paths.model_roots(
        lambda: project.resolved_project_root, lambda: project.resolved_model_root, end
    )
    if roots is None:
        return Decision(allow=False, reason=guard_model_paths.unreadable_tree_reason())
    root, model_root, name = roots
    runs, subject = guard_model_paths.model_runs(root, project.model_root, name), guard_model_paths.model_subject(name)
    prefixes = guard_model_paths.project_prefixes(root, directory, functools.partial(resolve, directory), end)
    if guard_model_paths.names_model_folder(paths, expanded, runs, prefixes):
        return Decision(allow=False, reason=guard_model_paths.model_path_reason(subject))
    reason = guard_model_paths.model_tail_reason(paths, expanded, model_root, subject, end)
    return Decision(allow=reason is None, reason=reason)


def search_roots(
    targets: list[str | None],
    glob_keys: tuple[str, ...],
    arguments: Mapping[str, object],
    directory: Path,
    narrow: bool,
) -> list[str | None]:
    """A search's roots, and each glob's literal leading directories resolved against each.

    The roots are *targets* (its root keys' paths resolved), else the payload directory. With *narrow* a search naming
    no root but a glob is rooted at its globs alone -- ``notes/**`` searches ``notes``, ``**/*.md`` the whole directory.
    """
    roots = targets or [resolve(directory, ".")]
    globs = [
        glob
        for root in list(roots)
        if root is not None
        for glob in _glob_roots(glob_keys, arguments, Path(root), bare_root=narrow)
    ]
    if narrow and not targets and globs:
        return globs
    return roots + globs


#: The reason a Codex or Claude Code deny carries when its decision names none: Codex treats a deny without one
#: as a failed hook and runs the tool.
FALLBACK_REASON = "SWCraft: the model guard refused this call; use the SWCraft tools."


#: The line breaks a Kiro reason line may not hold: every separator ``str.splitlines`` knows, ``\\r`` and ``\\n``
#: among them. Each becomes a space, so the deny is exactly one stderr line.
_LINE_BREAKS = re.compile("[\r\n\v\f\x1c\x1d\x1e\x85  ]")


def kiro_reason_line(reason: str | None, folded: list[str] | None = None) -> str:
    """Kiro's deny: one stderr line, never empty.

    *reason* (:data:`FALLBACK_REASON` when it has none) with each of *folded* (the unexpected failure's and the pin's
    notes) appended after a semicolon, every line break a space."""
    line = (reason or "").strip() or FALLBACK_REASON
    for note in folded or []:
        line = f"{line.rstrip('.')}; {note.rstrip('.')}."
    return _LINE_BREAKS.sub(" ", line).strip() or FALLBACK_REASON


def is_judged(tool: str) -> bool:
    """Whether *tool* names a read or search tool: in either table, compared casefolded."""
    folded = tool.casefold()
    return folded in READ_FOLDED or folded in _SEARCH_FOLDED


def tool_names(payload: Mapping[str, object]) -> list[object]:
    """Every non-null tool name under ``tool_name`` and ``toolName``, ``[None]`` when neither carries one."""
    return _present(payload, "tool_name", "toolName")


def _present(payload: Mapping[str, object], *keys: str) -> list[object]:
    """The distinct non-null values under *keys*, in their order; ``[None]`` when there is none.

    A null under one key never hides the other key's value.
    """
    values: list[object] = []
    for key in keys:
        value = payload.get(key)
        if value is not None and value not in values:
            values.append(value)
    return values or [None]


def tool_calls(payload: Mapping[str, object]) -> list[tuple[object, Mapping[str, object] | None]]:
    """Every ``(tool name, arguments)`` the payload can be read as, from both key shapes.

    A null under one shape never hides the other. When both carry a value and they
    differ, the payload is read as every pairing of a name with an argument set, each
    judged: which shape the host acts on is not known. ``toolArgs`` may be an object or a
    JSON string. No arguments at all are ``{}``; arguments that arrive but are not a JSON
    object are ``None``, which :func:`decide` denies for a read or search tool in a guarded
    project, so an undecodable payload is no way past the guard.
    """
    argument_sets = [_decoded(arguments) for arguments in _present(payload, "tool_input", "toolArgs")]
    return [(tool, arguments) for tool in tool_names(payload) for arguments in argument_sets]


#: Kiro's denial of a call whose argument envelope is not a JSON object (:func:`kiro_envelope_malformed`).
KIRO_ENVELOPE_REASON = (
    "SWCraft: this call's arguments are not a JSON object, so what it reaches cannot be judged and it is refused "
    "in this project; use the SWCraft tools."
)


def kiro_envelope_malformed(payload: Mapping[str, object]) -> bool:
    """Whether a Kiro payload carries ``tool_input`` or ``toolArgs`` as anything but a JSON object.

    A string (never decoded under Kiro), a list, a number, a boolean or an explicit null is malformed; an absent key is
    no arguments."""
    return any(key in payload and not isinstance(payload[key], dict) for key in ("tool_input", "toolArgs"))


def _decoded(arguments: object) -> Mapping[str, object] | None:
    """One argument value as a mapping: ``{}`` for none, ``None`` when it is not a JSON object."""
    if arguments is None:
        return {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (ValueError, RecursionError):  # not JSON, or JSON the interpreter cannot parse
            return None
    return arguments if isinstance(arguments, dict) else None


def written_paths(arguments: Mapping[str, object], keys: tuple[str, ...]) -> list[str | None]:
    """Every path written under *keys*, in their order: each is judged, never only the first.

    A string is one path, the empty string none; a list is its non-empty string
    members; ``None`` or an absent key is none. Any other value, and a list member
    that is not a string, is one ``None``: a path that cannot be judged.
    """
    written: list[str | None] = []
    for key in keys:
        value = arguments.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            if value:
                written.append(value)
        elif isinstance(value, list):
            written.extend(member if isinstance(member, str) else None for member in value if member != "")
        else:
            written.append(None)
    return written


def _glob_roots(
    keys: tuple[str, ...], arguments: Mapping[str, object], root: Path, bare_root: bool = False
) -> list[str | None]:
    """Each glob's literal leading directories resolved against *root*, ``None`` where that fails.

    A glob that is not a string, holds a backslash or is longer than
    :data:`MAX_GLOB_LENGTH` is ``None``. Each brace expansion's literal leading
    directories are those before the first component holding a
    :data:`kiro_paths.GLOB_MAGIC` character; an expansion with none adds nothing
    (it searches below *root*), and one with a later component that can climb is
    ``None``.

    With *bare_root* (the Kiro dialect) an expansion with no literal leading
    component adds *root* itself, and an expansion is read as ripgrep's ``--glob``
    reads it: one with no slash, or only a trailing one, matches at any depth, so
    it adds *root* itself; one with a leading slash is read both as written and
    with the slash removed.
    """
    resolved: list[str | None] = []
    for key in keys:
        value = arguments.get(key)
        if value in (None, "", []):
            continue
        unjudgeable = not isinstance(value, str) or "\\" in value or len(value) > MAX_GLOB_LENGTH
        expansions = None if unjudgeable else brace_expansions(str(value))
        if expansions is None:
            resolved.append(None)
            continue
        for expansion in expansions:
            if not judgeable_here(expansion):
                resolved.append(None)
                continue
            if bare_root and "/" not in expansion.rstrip("/"):
                # ripgrep's ``--glob`` (gitignore): no slash but a trailing one matches at any depth.
                resolved.append(resolve(root, "."))
                continue
            readings = [expansion]
            if bare_root and expansion.startswith("/"):
                # ripgrep anchors a leading slash at the search root; the absolute reading is kept as well.
                readings.append(expansion.lstrip("/"))
            for reading in readings:
                resolved.extend(_glob_root(Path(reading), root, bare_root))
    return resolved


def _glob_root(path: Path, root: Path, bare_root: bool) -> list[str | None]:
    """One glob expansion's root for :func:`_glob_roots`.

    Its literal leading directories resolved against *root*, ``None`` where a later component can climb, *root* itself
    with *bare_root* when nothing is literal; else none."""
    literal = literal_prefix(path, kiro_paths.GLOB_MAGIC)
    if any(can_climb(part) for part in path.parts[len(literal) :]):
        return [None]
    if literal:
        return [resolve(root, str(Path(*literal)))]
    return [resolve(root, ".")] if bare_root else []


def literal_prefix(path: Path, magic: frozenset[str]) -> list[str]:
    """*path*'s literal leading components.

    Its anchor, never a glob component (Windows spells it with a backslash, ``C:\\``, ``\\``), and every component
    before the first holding a *magic* character."""
    parts = path.parts
    literal: list[str] = list(parts[:1]) if path.anchor else []
    for part in parts[len(literal) :]:
        if magic & set(part):
            break
        literal.append(part)
    return literal


def brace_expansions(
    glob: str, sequences: bool = False, spend: Callable[[int], None] | None = None
) -> list[str] | None:
    """*glob* with every brace group expanded, nested ones included; ``None`` past :data:`_MAX_EXPANSIONS`.

    Every balanced ``{...}`` is expanded, a one-alternative group included:
    expanding more than a host does only judges more. An unbalanced brace stays
    as written. With *sequences* (the shell judge alone) a sequence expression is
    expanded to its terms (:func:`_brace_sequence`). With *spend* every rescan is
    charged by the characters it reads (:data:`BRACE_SCAN_UNIT` per reading, one
    at least).
    """
    pending = [glob]
    done: list[str] = []
    while pending:
        current = pending.pop()
        if spend is not None:
            spend(1 + len(current) // BRACE_SCAN_UNIT)
        group = _first_brace_group(current, sequences)
        if group is None:
            done.append(current)
        else:
            start, end, alternatives = group
            pending.extend(current[:start] + alternative + current[end + 1 :] for alternative in alternatives)
        if len(done) + len(pending) > _MAX_EXPANSIONS:
            return None
    return done


def _first_brace_group(glob: str, sequences: bool = False) -> tuple[int, int, list[str]] | None:
    """The balanced ``{...}`` that opens first: its start, its end and its top-level alternatives.

    The cost is linear in the glob's length. With *sequences*, a group that is a
    sequence expression gives its terms as the alternatives.
    """
    openers: list[int] = []
    group: tuple[int, int] | None = None
    for index, character in enumerate(glob):
        if character == "{":
            openers.append(index)
        elif character == "}" and openers:
            start = openers.pop()
            if group is None or start < group[0]:
                group = (start, index)
    if group is None:
        return None
    start, end = group
    alternatives: list[str] = []
    depth = 0
    piece = start + 1
    for index in range(start + 1, end):
        if glob[index] == "{":
            depth += 1
        elif glob[index] == "}":
            depth -= 1
        elif glob[index] == "," and depth == 0:
            alternatives.append(glob[piece:index])
            piece = index + 1
    alternatives.append(glob[piece:end])
    if sequences and len(alternatives) == 1 and (sequence := _brace_sequence(alternatives[0])) is not None:
        alternatives = sequence
    return start, end, alternatives


def can_climb(component: str) -> bool:
    """Whether one glob component could match ``..``, judged conservatively by its structure.

    ``..`` itself can; :data:`_NEVER_CLIMBS` cannot; a component without a
    :data:`kiro_paths.GLOB_MAGIC` character is literal and is only itself. Otherwise it can
    unless a literal character other than ``.`` stands outside its classes and
    groups -- everything from its first ``[`` or ``(`` to its last ``]`` or ``)``
    is taken as a class or group, the widest reading -- because every engine
    makes such a character appear in the match, and ``..`` holds none.
    """
    if component == "..":
        return True
    if component in _NEVER_CLIMBS or not (kiro_paths.GLOB_MAGIC & set(component)):
        return False
    return not (set(_literal_characters(component)) - {"."})


def _literal_characters(component: str) -> str:
    """The characters of *component* outside its classes and groups that are not glob syntax."""
    openers = [index for index in (component.find("["), component.find("(")) if index != -1]
    if openers:
        start = min(openers)
        end = max(component.rfind("]"), component.rfind(")"))
        component = component[:start] + (component[end + 1 :] if end > start else "")
    return "".join(character for character in component if character not in kiro_paths.GLOB_MAGIC)


def two_leading_separators(text: str, separators: str = "/\\") -> bool:
    """Whether *text* opens with two characters of *separators* (``//x``, ``\\\\x``, ``/\\x``)."""
    return len(text) >= 2 and text[0] in separators and text[1] in separators


def judgeable_here(written: str) -> bool:
    """Whether *written* names one place this host's resolution can judge, read by both platforms' rules.

    A path that opens with two separators (UNC ``//server/share``, a device path ``//?/C:`` or ``//./C:``, POSIX's
    ``//``) can alias any directory and is never judgeable; a drive is judgeable only as one letter with a colon
    followed by a root (``C:/x``, ``c:\\x``), never drive-relative (``C:x``), and only where the native path reads the
    same drive. Anything else has no drive and resolves natively.
    """
    if two_leading_separators(written):
        return False
    drive = PureWindowsPath(written).drive
    if not drive:
        return True
    return (
        _DRIVE_LETTER.fullmatch(drive) is not None
        and bool(PureWindowsPath(written).root)
        and Path(written).drive.casefold() == drive.casefold()
    )


def resolve(directory: Path, written: str) -> str | None:
    """*written* resolved against *directory* as the manifest's roots are, or ``None`` when it cannot be.

    ``None`` too when it is not :func:`judgeable_here`, which every caller denies in a guarded project.
    """
    if not judgeable_here(written):
        return None
    try:
        return resolved_path(directory / written)
    except (OSError, ValueError, RuntimeError):
        return None


#: The readings of one written path (:func:`tilde_paths.tilde_forms`, Kiro's own readings): given the key it arrived
#: under -- ``None`` for a context file's ``path`` -- and the value, its readings, the literal one first, or ``None``
#: when it cannot be judged.
PathForms = Callable[[str | None, str], tuple[str, ...] | None]


def tilde_readings(
    arguments: Mapping[str, object],
    keys: tuple[str, ...],
    context_file_keys: tuple[str, ...] = (),
    forms: PathForms | None = None,
    glob_keys: tuple[str, ...] = (),
) -> list[Mapping[str, object]] | None:
    """*arguments* under each reading of their paths, or ``None`` when a value cannot be read.

    By default each leading ``~`` is read (:func:`tilde_paths.tilde_forms`), else *forms*: ``[arguments]`` unchanged
    when no value under *keys* or a context file's ``path`` has a second reading; else argument sets, the literal one
    first, each to be judged, a denial from any winning. Each reading of the *glob_keys* values is paired with each
    reading of the others; every other value takes its *i*-th reading in the *i*-th set. ``None`` when a value cannot be
    read (a ``~name`` form, an unknown home)."""
    if globs := tuple(key for key in keys if key in glob_keys):
        paths = tilde_readings(arguments, tuple(key for key in keys if key not in globs), context_file_keys, forms)
        patterns = tilde_readings(arguments, globs, (), forms)
        if paths is None or patterns is None:
            return None
        return [
            {**path, **{key: pattern[key] for key in globs if key in pattern}} for path in paths for pattern in patterns
        ]
    reader: PathForms = forms if forms is not None else (lambda _key, value: tilde_paths.tilde_forms(value))
    strings: list[tuple[str | None, str]] = [
        (key, value) for key in keys for value in tilde_paths.tilde_strings(arguments, (key,), ())
    ]
    strings += [(None, value) for value in tilde_paths.tilde_strings(arguments, (), context_file_keys)]
    width = 1
    for key, string in strings:
        string_readings = reader(key, string)
        if string_readings is None:
            return None
        width = max(width, len(string_readings))
    if width == 1:
        return [arguments]

    def pick(value: object, index: int, key: str | None) -> object:
        if not isinstance(value, str):
            return value
        readings = reader(key, value) or (value,)
        return readings[min(index, len(readings) - 1)]

    readings: list[Mapping[str, object]] = []
    for index in range(width):
        reading = dict(arguments)
        for key in keys:
            value = arguments.get(key)
            if isinstance(value, list):
                reading[key] = [pick(member, index, key) for member in value]
            elif isinstance(value, str):
                reading[key] = pick(value, index, key)
        for key in context_file_keys:
            value = arguments.get(key)
            if isinstance(value, list):
                reading[key] = [
                    {**member, "path": pick(member.get("path"), index, None)} if isinstance(member, dict) else member
                    for member in value
                ]
        readings.append(reading)
    return readings


def first_denial(decisions: Iterable[Decision]) -> Decision:
    """The first denial of *decisions*, judged in order and no further; an allow when none denies."""
    for decision in decisions:
        if not decision.allow:
            return decision
    return Decision(allow=True)


def _model_reason(project: SwcraftProject) -> str:
    """The denial sentence, naming the model root relative to the project directory and never in full."""
    name = _model_name(project)
    subject = f"the model under `{name}`" if name is not None else "the model directory"
    return (
        f"SWCraft: {subject} is read through the SWCraft tools, never by file tools; a saved SWCraft answer may "
        "be viewed."
    )


# ---------------------------------------------------------------------------
# The Codex hook file, the brace budget and the model's subject
# ---------------------------------------------------------------------------

#: The file Codex reads a repository layer's hooks from; with ``swcraft.yaml``
#: beside its directory it marks the project a Codex hook guards.
CODEX_HOOK_FILE = Path(".codex") / "hooks.json"


#: The most brace groups one shell word part is expanded with; past it the part is denied by the budget.
#: Each group costs one rescan of the part per expansion that holds it.
MAX_BRACE_GROUPS = 64

#: The characters of a brace scan the shell judge charges as one path reading (:func:`brace_expansions`).
BRACE_SCAN_UNIT = 256


def brace_group_count(text: str) -> int:
    """How many balanced ``{...}`` groups *text* holds, matched as :func:`_first_brace_group` matches them."""
    if "{" not in text or "}" not in text:
        return 0
    count = opened = 0
    for character in text:
        if character == "{":
            opened += 1
        elif character == "}" and opened:
            opened -= 1
            count += 1
    return count


#: A brace group that is a sequence expression: two integers, or two letters as bash requires, and an optional
#: integer increment (``{1..3}``, ``{01..10}``, ``{a..z..2}``).
_BRACE_SEQUENCE = re.compile(r"(?:([-+]?[0-9]+)\.\.([-+]?[0-9]+)|([A-Za-z])\.\.([A-Za-z]))(?:\.\.([-+]?[0-9]+))?")


#: An integer end of a sequence expression that asks for zero-padding, as bash reads one (``01``, ``-01``).
_ZERO_LED = re.compile(r"-?0[0-9]")


def _brace_sequence(body: str) -> list[str] | None:
    """The terms of a sequence expression *body* (``1..3``, ``a..e..2``) as bash makes them, else ``None``.

    As bash: the increment's sign is ignored and ``0`` reads as ``1``, the
    direction comes from the ends, and when either integer end opens with ``0``
    (``01``, ``-01``) every term is zero-padded to the longest such end's width.
    At most ``_MAX_EXPANSIONS + 1`` terms are made, which the caller's bound then
    refuses.
    """
    match = _BRACE_SEQUENCE.fullmatch(body)
    if match is None:
        return None
    first, last, first_character, last_character, increment = match.groups()
    step = max(abs(int(increment)), 1) if increment is not None else 1
    if first is not None:
        low, high = int(first), int(last)
        terms = range(low, high + 1, step) if low <= high else range(low, high - 1, -step)
        width = max((len(end) for end in (first, last) if _ZERO_LED.match(end)), default=0)
        return [f"{term:0{width}d}" for term in terms[: _MAX_EXPANSIONS + 1]]
    low, high = ord(first_character), ord(last_character)
    codes = range(low, high + 1, step) if low <= high else range(low, high - 1, -step)
    return [chr(code) for code in codes[: _MAX_EXPANSIONS + 1]]


def _model_name(project: SwcraftProject) -> str | None:
    """The model root relative to the project directory, POSIX-spelled, or ``None``.

    ``None`` when it has no such name (outside the project, or the project directory itself)."""
    name = project_relative_name(project, project.resolved_model_root)
    return None if name in (None, ".") else name


def model_subject(project: SwcraftProject) -> str:
    """``the model directory (`<model>`)``, the model root relative to the project, or without a name."""
    return guard_model_paths.model_subject(_model_name(project))


# ---------------------------------------------------------------------------
# The Claude settings files, Git Bash drive paths, the hand-off and home folders
# ---------------------------------------------------------------------------

#: Claude Code's two project settings files: either, with ``swcraft.yaml`` beside its folder, marks the project
#: the Claude dialect guards.
CLAUDE_SETTINGS_FILES = (Path(".claude") / "settings.json", Path(".claude") / "settings.local.json")

#: A word that Git Bash reads as a drive path: ``/c``, ``/c/`` or ``/c/rest`` (:func:`msys_drive_path`).
_MSYS_DRIVE = re.compile(r"/([A-Za-z])(?:/(.*))?", re.DOTALL)


def msys_drive_path(word: str) -> str | None:
    """*word* as the drive path Git Bash (MSYS) reads it, or ``None``.

    ``/c/x`` is ``C:/x`` and ``/c`` is ``C:/``; ``None`` for a word that names no drive that way (``/usr``, ``/tmp``,
    ``//c/x``, ``/cd/x``). The same on every host."""
    match = _MSYS_DRIVE.fullmatch(word)
    if match is None:
        return None
    return f"{match.group(1).upper()}:/{match.group(2) or ''}"


def _msys_readings(part: str) -> list[str]:
    """The drive-path readings (:func:`msys_drive_path`) of every brace expansion of the word part *part*."""
    expansions = brace_expansions(part, sequences=True) or [part]
    return [reading for expansion in expansions if (reading := msys_drive_path(expansion)) is not None]


def handoff_directory() -> str | None:
    """The review hand-off directory, ``<SWCraft home>/reviews``, resolved, or ``None``.

    From :mod:`swcraft_tools.swcraft_home`, resolved as the manifest's roots are, whether it exists or not; ``None``
    when the home cannot be determined."""
    try:
        return resolved_path(reviews_location())
    except (OSError, ValueError, RuntimeError):
        return None


def home_directory() -> str | None:
    """The user's SWCraft home, resolved, or ``None`` when it cannot be determined.

    The home is the folder holding the hand-off directory and the ``swcraft`` the hook runs."""
    try:
        return resolved_path(reviews_location().parent)
    except (OSError, ValueError, RuntimeError):
        return None


def holds_handoff(folded: str, handoff: str) -> bool:
    """Whether *folded* (a casefolded path) is a folder strictly above *handoff* and no filesystem root.

    A root holds the project and is refused on that ground."""
    folded_handoff = handoff.casefold()
    return folded != folded_handoff and path_contains(folded, folded_handoff) and Path(folded).parent != Path(folded)


def handoff_reason() -> str:
    """The denial of a call reaching the review hand-off directory; it names no location."""
    return (
        "SWCraft: the SWCraft review hand-off directory (`<SWCraft home>/reviews`) belongs to the review tab; no "
        "agent tool reads or writes it, so this call is refused. A model change is reviewed through the SWCraft MCP "
        "tool `change_set`."
    )


def home_reason() -> str:
    """The denial of a write, removal or command reaching the SWCraft home; it names no location."""
    return (
        "SWCraft: the SWCraft installation folder (`<SWCraft home>`) belongs to SWCraft; no agent tool writes or "
        "removes it, so this call is refused. The user updates or reinstalls SWCraft."
    )


def handoff_unknown_reason() -> str:
    """The denial of a judged call when the user's SWCraft home cannot be determined (fail closed)."""
    return (
        "SWCraft: the user's SWCraft home cannot be determined, so whether this call reaches the SWCraft "
        "installation folder or its review hand-off directory cannot be judged; it is refused."
    )


#: What the Codex and Claude Code dialects tell an agent to do about an unreadable ``swcraft.yaml``: the user fixes it
#: by hand, never the agent.
FIX_THE_MANIFEST_BY_HAND = "ask the user to fix swcraft.yaml by hand in the editor"


def unreadable_manifest_reason(guarded: GuardedProject) -> str:
    """The denial of every judged Codex and Claude Code call while ``swcraft.yaml`` cannot be read.

    It denies every Codex patch or shell command and every Claude Code edit or command: no repair is allowed, the
    manifest's own included."""
    return (
        f"SWCraft: this project's swcraft.yaml cannot be read ({guarded.problem}), so its model directory "
        "is not known and every edit and shell command is refused, swcraft.yaml's own included, until the manifest "
        f"is fixed; {FIX_THE_MANIFEST_BY_HAND}."
    )


# ---------------------------------------------------------------------------
# The Kiro hooks folder
# ---------------------------------------------------------------------------

#: The folder Kiro reads a workspace's hooks from; with ``swcraft.yaml`` beside it, it marks the project the Kiro
#: dialect guards.
KIRO_HOOKS_FOLDER = Path(".kiro") / "hooks"
