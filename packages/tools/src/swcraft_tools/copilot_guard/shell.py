"""Codex's patch and shell judgment: the patch reader, the shell judge and its word readers."""

from __future__ import annotations

import bisect
import errno
import fnmatch
import functools
import os
import re
import shlex
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from swcraft_tools.copilot_guard.shared import (
    BRACE_SCAN_UNIT,
    MAX_BRACE_GROUPS,
    MAX_GLOB_LENGTH,
    Decision,
    GuardedProject,
    brace_expansions,
    brace_group_count,
    can_climb,
    handoff_reason,
    holds_handoff,
    home_reason,
    judgeable_here,
    literal_prefix,
    model_path_decision,
    model_subject,
    msys_drive_path,
    payload_directory,
    resolve,
    two_leading_separators,
    unreadable_manifest_reason,
)
from swcraft_tools.project import (
    LINKS_STORE_DIRECTORY,
    MANIFEST_FILENAME,
    SwcraftProject,
    path_contains,
    paths_overlap,
    project_relative_name,
    resolved_path,
)

#: The tools judged as a patch under ``--host codex``: ``apply_patch`` and Codex's two matcher aliases. Matched
#: casefolded.
CODEX_PATCH_TOOLS = frozenset({"apply_patch", "Edit", "Write"})

CODEX_SHELL_TOOLS = frozenset({"Bash"})

_CODEX_PATCH_FOLDED = frozenset(tool.casefold() for tool in CODEX_PATCH_TOOLS)
_CODEX_SHELL_FOLDED = frozenset(tool.casefold() for tool in CODEX_SHELL_TOOLS)

_PATCH_PATH_HEADERS = ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")

#: What Rust's ``str::trim`` strips, which Codex's patch parser trims each line with: Unicode's
#: ``White_Space``. Python's ``str.strip()`` strips four more (``U+001C`` to ``U+001F``), which a path keeps.
_PATCH_WHITESPACE = (
    "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)

#: A header line; a line ends at ``\n`` alone (``re.MULTILINE``'s ``^`` follows ``\n`` only), as Codex splits.
_PATCH_HEADER = re.compile(
    "^["
    + re.escape(_PATCH_WHITESPACE.replace("\n", ""))
    + "]*(?:"
    + "|".join(re.escape(header.rstrip()) for header in _PATCH_PATH_HEADERS)
    + ")([^\n]*)",
    re.MULTILINE,
)

#: The characters that make a shell word a glob (with a brace group): bash's default wildcards. A backslash,
#: ``!``, ``(`` or ``+`` is not one, so a regular expression handed to ``grep`` is judged as a plain word.
_SHELL_GLOB = frozenset("*?[")

#: How many times a word holding whitespace, a quote or an operator character is tokenised again; past it the
#: word is denied unjudged.
_MAX_SHELL_DEPTH = 4

_MAX_SHELL_TEXT = 65536

#: The most path readings one shell command is judged by -- every word part
#: counts one; every brace scan one per :data:`BRACE_SCAN_UNIT` characters it
#: reads, one at least; every brace expansion, and every ``sed`` write file, one
#: per path component; and every glob component one per reading it is matched
#: in; past it the command is denied with the budget's reason, so the hook
#: answers inside Codex's timeout (a tool runs when the hook times out).
_MAX_SHELL_READINGS = 8192

#: The most directory entries one glob's real matches are read from (:meth:`_ShellJudge._matches`); past it
#: the command is denied with the budget's reason.
_MAX_GLOB_ENTRIES = 1024

#: The most entries of each guard-input folder (:data:`_GUARD_INPUT_FOLDERS`) read for the links whose targets are
#: guard inputs (:func:`guard_inputs`); past it every patch, edit and shell command is denied.
_MAX_GUARD_FOLDER_ENTRIES = 1024

#: The guard's own inputs beside ``swcraft.yaml``, one set for every write-judging dialect, as names in the project
#: directory: each client's hook and server files and Copilot's hook folder, so one client cannot disarm another's
#: guard.
_SHARED_GUARD_INPUT_FILES = (Path(".mcp.json"),)

#: The guard-input folders whose direct entries that are links have their targets taken as guard inputs too: a
#: client reads what a link there points at. Kiro's three hold its hook, its server file and its custom agents; not
#: ``.kiro/steering`` (instructions) and not ``.kiro/specs`` (Kiro's spec mode writes there in ordinary work).
_GUARD_INPUT_FOLDERS = (
    Path(".codex"),
    Path(".claude"),
    Path(".github") / "hooks",
    Path(".kiro") / "hooks",
    Path(".kiro") / "settings",
    Path(".kiro") / "agents",
)

_SHARED_GUARD_INPUTS = (*_GUARD_INPUT_FOLDERS, *_SHARED_GUARD_INPUT_FILES)

#: The most header lines one patch is judged by; past it the patch is denied with the budget's reason.
_MAX_PATCH_HEADERS = 1024

#: The wall-clock bound of one Codex judgement, a shell command's or a patch's (:class:`_Deadline`), in seconds;
#: past it the call is denied with the budget's reason. The template hook's timeout is 10 s, after which Codex runs
#: the tool, and start-up and an operation already begun take part of it, so this keeps well under a third. It
#: bounds what no counter sees: a resolution following a link chain stats every component of every target.
_JUDGE_SECONDS = 3.0

#: The error a status read gives for a name past the kernel's link limit: ``ELOOP`` on POSIX, and on Windows
#: ``ERROR_CANT_RESOLVE_FILENAME`` (1921) for too many reparse points.
_TOO_MANY_LINKS_WINERROR = 1921

#: What a word is split at into parts, each judged as a word too (:func:`_word_parts`); a ``:`` splits as well.
_WORD_PART_SEPARATORS = re.compile(r"[=,`]")

#: Either path separator, which a command word's last component follows (:func:`_command_name`).
_PATH_SEPARATOR = re.compile(r"[/\\]")

#: What splits a nested word that cannot be tokenised: no character here is part of a path the shell judge reads.
_NOT_A_PATH = re.compile(r"[\s'\"`;&|()<>=,:]+")

#: Whether a backslash in a shell text is also read as a path separator: on
#: Windows, where Codex's commands are not bash and ``model\\x`` names a path.
_BACKSLASH_SEPARATES = os.name == "nt"

#: Whether a shell word opening with two separators may be a UNC or device path (``//host/share``), which
#: can alias any directory, so it is denied unjudged: on Windows. On POSIX the kernel reads a leading
#: ``//`` (or more) as ``/`` -- Linux and macOS resolve them the same -- so the word is judged as that path.
_DOUBLE_SEPARATOR_IS_UNC = os.name == "nt"

#: Whether a shell word may carry a drive (``C:/x``, the drive-relative ``C:x``): on Windows, where one no
#: resolution can judge is denied unjudged. On POSIX bash knows no drives: ``C:x`` is a relative name.
SHELL_WORDS_HAVE_DRIVES = os.name == "nt"

#: The commands that run nothing and write nothing -- the only ones a command may
#: name the guard's own inputs with (``cat swcraft.yaml``), beside ``swcraft``
#: with a subcommand of :data:`_SWCRAFT_READS`; :func:`_reads_only` makes the
#: exceptions (``less``/``more`` with an option, ``file -C``). Matched by the bare
#: command word.
_READER_COMMANDS = frozenset({"cat", "file", "grep", "head", "less", "ls", "more", "stat", "tail", "wc"})

#: What opens a command or process substitution inside a word; a command holding one is no reader.
_SUBSTITUTIONS = ("`", "$(", "<(", ">(")

#: The ``swcraft`` subcommands taken to read only, with no ``-o`` / ``--o...`` option word
#: (:data:`_REPORT_WRITING_PREFIXES` adds the report commands' own). ``validate`` and ``generate`` write the build
#: outputs the manifest names, and a valid manifest can name ``.codex/hooks.json`` as one; a build of the guarded
#: manifest is judged by those outputs (:data:`_SWCRAFT_BUILDS`).
_SWCRAFT_READS = frozenset({"check-model", "diff", "impact", "list", "metrics", "query", "resource-report"})

#: The one ``swcraft`` subcommand that reads only with one action: ``links view``, its action right after the
#: subcommand; ``links apply`` writes the model and the approvals files.
_SWCRAFT_LINKS_VIEW = ("links", "view")

#: The word prefixes of the output options, which make every ``swcraft`` reader write.
_OUTPUT_OPTION_PREFIXES = ("-o", "--o")

#: The readers where more than the output options make a write: the report commands, whose ``--report`` writes
#: under ``dist_root``.
_SWCRAFT_REPORT_COMMANDS = frozenset({"metrics", "resource-report"})

#: The word prefixes that make a report command (:data:`_SWCRAFT_REPORT_COMMANDS`) write: ``--report`` and every
#: abbreviation argparse expands down to ``--r``. Only these commands: ``query --request`` starts alike and reads
#: a file. A word the prefix catches and that is no such option makes no reader either, which fails closed.
_REPORT_WRITING_PREFIXES = (*_OUTPUT_OPTION_PREFIXES, "--r")

#: The ``swcraft`` subcommands that build from a manifest, each with its positional choices (``None``: it
#: takes none), its options that take no value and those that take one -- the whole of what a build of the
#: guarded manifest may carry and still write only the outputs that manifest names. ``--output``,
#: ``--output-dir``, ``--all-components``, any abbreviation argparse would expand, and every other option are
#: not listed, so a build carrying one is no build of the manifest's outputs.
_SWCRAFT_BUILDS: dict[str, tuple[frozenset[str] | None, frozenset[str], frozenset[str]]] = {
    "validate": (None, frozenset({"--warnings-as-errors"}), frozenset({"--project"})),
    "generate": (
        frozenset({"arxml", "diagrams", "needs", "trace"}),
        frozenset(),
        frozenset({"--project", "--component", "--arxml-version"}),
    ),
}

#: A ``--component`` value a build may name: a component name, which the default output path
#: ``<dist_root>/components/<name>.arxml`` joins below ``dist_root`` -- never a path.
_COMPONENT_NAME = re.compile(r"[A-Za-z0-9_]+")

#: An ``--arxml-version`` value a build may name: a release number, which argparse then checks.
_RELEASE_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)*")

#: The variable a build may be preceded by, set to the guarded manifest; any other assignment makes none.
_MANIFEST_VARIABLE = "SWCRAFT_MANIFEST"

_SHELL_KEYWORDS = frozenset({"!", "{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "time"})

#: The builtins that change what a command name runs, or run text the guard reads only as words: a text
#: running one, or defining a function, makes no command a reader (:func:`_renames_commands`).
_RENAMING_BUILTINS = frozenset({".", "alias", "enable", "eval", "hash", "source", "unalias"})

#: How many guard inputs one path is compared with per path reading charged: a ``.codex`` folder of links
#: makes the list long.
_INPUTS_PER_READING = 16

_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)

#: The shell operators: one token of these characters is an operator, never a word.
_SHELL_PUNCTUATION = "();<>|&\n"

#: The shell judge's verdicts; :data:`_BUILD_OUTPUT` is a build of the guarded manifest whose outputs reach a
#: guard input or the model.
_MODEL, _GUARD_INPUT, _UNJUDGED, _OVER_BUDGET, _BUILD_OUTPUT = "model", "guard", "unjudged", "budget", "build"
#: The verdict on a word naming a folder strictly between the project directory and the model root outside a
#: read: removing or moving it removes or moves the model.
_MODEL_FOLDER = "model-folder"

#: The shell judge's verdict on a word reaching the review hand-off directory (the Claude Code dialect alone).
_HANDOFF = "handoff"
#: The shell judge's verdict on a word outside a read naming the links store or a path in it.
_STORE = "store"
#: The shell judge's verdict on a word outside a read reaching the SWCraft home, or naming a folder above it (the
#: Claude Code and Kiro dialects).
_HOME = "home"


def is_codex_judged(tool: str) -> bool:
    """Whether *tool* is one of the Codex dialect's patch or shell tools, compared casefolded."""
    folded = tool.casefold()
    return folded in _CODEX_PATCH_FOLDED or folded in _CODEX_SHELL_FOLDED


def decide_codex_call(
    tool: str,
    arguments: Mapping[str, object] | None,
    payload: Mapping[str, object],
    working_directory: Path,
    guarded: GuardedProject,
) -> Decision:
    """The Codex answer to one patch or shell call (``docs/guide/model-guard.md``, *Under Codex*)."""
    if not guarded.present:
        return Decision(allow=True)
    directory = payload_directory(payload, working_directory)
    is_patch = tool.casefold() in _CODEX_PATCH_FOLDED
    given = arguments or {}
    command, workdir = given.get("command"), given.get("workdir")
    if guarded.project is None:
        return Decision(allow=False, reason=unreadable_manifest_reason(guarded))
    project = guarded.project
    if arguments is None:
        return Decision(allow=False, reason=unjudged_reason(project, is_patch))
    protected = guard_inputs(guarded.manifest)
    if protected is None:
        return Decision(allow=False, reason=guard_folder_reason())
    if is_patch:
        return _decide_patch(command, workdir, directory, project, protected)
    return decide_shell(command, workdir, directory, project, protected)


def guard_inputs(manifest: Path | None) -> tuple[str, ...] | None:
    """The guard's own inputs: ``swcraft.yaml`` and :data:`_SHARED_GUARD_INPUTS`, resolved and as named.

    Each is the project's ``swcraft.yaml`` or one of :data:`_SHARED_GUARD_INPUTS`, both resolved and as named
    (:func:`lexical`) in the resolved project directory.

    A whole folder is one (removing it, or a ``config.toml`` in it, disarms the hook), kept as named too, because a
    symbolic link inside it resolves out of it. A path is a hit when either of its forms reaches either form. The
    resolved target of every entry directly inside a folder of :data:`_GUARD_INPUT_FOLDERS` that is a symbolic link
    is one too: the client runs what it points at. Past :data:`_MAX_GUARD_FOLDER_ENTRIES` entries, or when a link
    or the folder cannot be read, the answer is ``None``, which denies the call. A link deeper inside a folder
    (``.codex/sub/x``) is not read.
    """
    if manifest is None:
        return ()
    shared = tuple(str(name) for name in _SHARED_GUARD_INPUTS)
    names = (manifest.name, *shared)
    directory = resolve(manifest.parent, ".")
    inputs = [resolve(manifest.parent, name) for name in names]
    if directory is not None:
        inputs.extend(lexical(directory, name) for name in names)
    for folder in _GUARD_INPUT_FOLDERS:
        try:
            with os.scandir(manifest.parent / folder) as iterator:
                for count, entry in enumerate(iterator, start=1):
                    if count > _MAX_GUARD_FOLDER_ENTRIES:
                        return None
                    if entry.is_symlink():
                        try:
                            inputs.append(resolved_path(Path(entry.path)))
                        except (OSError, ValueError, RuntimeError):
                            return None
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return None
    return tuple(dict.fromkeys(path for path in inputs if path is not None))


def lexical(base: str, written: str) -> str:
    """*written* joined to the resolved *base* with ``.`` and ``..`` collapsed by name, no symbolic link followed."""
    return os.path.normpath(os.path.join(base, written))


def guard_input_ancestors(protected: tuple[str, ...], project_root: str | None) -> frozenset[str]:
    """The folders strictly between the resolved *project_root* and a guard input of *protected*, casefolded.

    ``.github`` for ``.github/hooks``, ``.kiro`` for Kiro's three, derived from the inputs' paths, never listed. A write
    path, a patch path or a non-reader shell word naming one exactly is judged a guard input's. The project directory
    itself, every folder above it and every folder outside the project are not among them."""
    if project_root is None:
        return frozenset()
    root = project_root.casefold()
    found: set[str] = set()
    for target in protected:
        folded = target.casefold()
        if folded == root or not path_contains(root, folded):
            continue
        parent = os.path.dirname(folded)
        while parent != root and path_contains(root, parent) and os.path.dirname(parent) != parent:
            found.add(parent)
            parent = os.path.dirname(parent)
    return frozenset(found)


def links_store_paths(project: SwcraftProject) -> tuple[str, ...]:
    """Return the links store's directory in *project*, resolved and as named (:func:`lexical`), casefolded.

    A path lies in the store when either of its forms lies in either of these. The store's entries are never read,
    so its size bounds nothing."""
    root = project.resolved_project_root
    forms = (resolve(Path(root), LINKS_STORE_DIRECTORY), lexical(root, LINKS_STORE_DIRECTORY))
    return tuple(dict.fromkeys(form.casefold() for form in forms if form is not None))


def in_links_store(store: tuple[str, ...], forms: tuple[str, ...]) -> bool:
    """Whether one of the casefolded *forms* is the links store or lies in it (:func:`links_store_paths`)."""
    return any(path_contains(folder, form) for folder in store for form in forms)


def model_ancestors(project: SwcraftProject) -> frozenset[str]:
    """The folders strictly between the resolved project directory and the model root, casefolded.

    Derived from the model root resolved and as named: ``arch`` for ``model_root: arch/model``. A write path, a patch
    path or a non-reader shell word naming one exactly is denied. Empty for a model root outside the project."""
    root = project.resolved_project_root
    named = lexical(root, project.model_root)
    return guard_input_ancestors((project.resolved_model_root, named), root)


def _decide_patch(
    command: object, workdir: object, directory: Path, project: SwcraftProject, protected: tuple[str, ...]
) -> Decision:
    """Deny a patch any of whose paths reaches the model, a guard input or a folder holding either.

    Denied when any path resolves to the model root or inside it, to one of the guard's own inputs or a folder strictly
    between the project directory and either (:func:`guard_input_ancestors`, :func:`model_ancestors`), cannot be
    judged, or holds the model folder's path. Header paths resolve against the call's base (:func:`_shell_base`). Past
    :data:`_MAX_PATCH_HEADERS` headers, :data:`_MAX_SHELL_READINGS` path components or the deadline, the patch is denied
    with the budget's reason."""
    deadline = _Deadline()
    try:
        paths = _patch_paths(command)
    except _OverBudget:
        return Decision(allow=False, reason=_codex_budget_reason(project, True))
    base = _shell_base(workdir, directory)
    if paths is None or base is None:
        return Decision(allow=False, reason=unjudged_reason(project, True))
    model_root = project.resolved_model_root.casefold()
    ancestors = guard_input_ancestors(protected, project.resolved_project_root)
    model_folders = model_ancestors(project)
    store = links_store_paths(project)
    readings = 0
    for path in paths:
        readings += _component_count(path)
        if readings > _MAX_SHELL_READINGS:
            return Decision(allow=False, reason=_codex_budget_reason(project, True))
        try:
            resolved = _codex_resolve(Path(base), path, deadline) if path else None
        except _OverBudget:
            return Decision(allow=False, reason=_codex_budget_reason(project, True))
        if resolved is None:
            return Decision(allow=False, reason=unjudged_reason(project, True))
        if path_contains(model_root, resolved.casefold()):
            name = project_relative_name(project, resolved) or "the model directory"
            return Decision(
                allow=False,
                reason=(
                    f"SWCraft: in this project {model_subject(project)} is changed through the SWCraft tools, whose "
                    f"changes the panel reviews; this patch edits `{name}` there. Use the SWCraft MCP tool "
                    "`change_set` instead."
                ),
            )
        forms = (resolved.casefold(), lexical(base, path).casefold())
        if any(path_contains(guarded.casefold(), form) for guarded in protected for form in forms) or any(
            form in ancestors for form in forms
        ):
            return Decision(allow=False, reason=guard_input_reason("patch"))
        if any(form in model_folders for form in forms):
            return Decision(allow=False, reason=model_folder_reason(project, "patch"))
        if in_links_store(store, forms):
            return Decision(allow=False, reason=links_store_reason("patch"))
    return model_path_decision(project, directory, paths, end=deadline.end)


def _patch_paths(command: object) -> list[str] | None:
    """Every path a patch's headers name, in order; ``None`` when *command* is no patch naming one.

    A patch is a string whose first non-blank line is ``*** Begin Patch``; a
    header line is read after its leading whitespace, which only judges more.
    Lines are split as Codex's parser splits them -- at ``\\n`` alone -- and
    stripped of what Rust's ``trim`` strips (:data:`_PATCH_WHITESPACE`), never at
    the other separators ``splitlines`` knows, which a valid path may hold.

    Raises:
        _OverBudget: past :data:`_MAX_PATCH_HEADERS` headers.
    """
    if not isinstance(command, str):
        return None
    position = 0
    while position <= len(command):
        end = command.find("\n", position)
        end = len(command) if end == -1 else end
        first = command[position:end].strip(_PATCH_WHITESPACE)
        if first:
            break
        position = end + 1
    else:
        return None
    if first != "*** Begin Patch":
        return None
    paths: list[str] = []
    for match in _PATCH_HEADER.finditer(command):
        if len(paths) == _MAX_PATCH_HEADERS:
            raise _OverBudget
        rest = match.group(1).rstrip(_PATCH_WHITESPACE)
        if rest and not rest.startswith(" "):
            continue  # ``*** Add File:x`` is no header Codex reads
        paths.append(rest.strip(_PATCH_WHITESPACE))  # a header with nothing after it names an empty path
    return paths or None


def _shell_base(workdir: object, directory: Path) -> str | None:
    """The base a shell command's words resolve against: ``workdir`` against *directory*, else *directory*.

    ``None`` when a ``workdir`` arrives that is not a non-empty string or cannot be resolved."""
    if workdir is None:
        return resolve(directory, ".")
    return resolve(directory, workdir) if isinstance(workdir, str) and workdir else None


def decide_shell(
    command: object,
    workdir: object,
    directory: Path,
    project: SwcraftProject,
    protected: tuple[str, ...],
    handoff: str | None = None,
    msys: bool = False,
    home: str | None = None,
) -> Decision:
    """Deny a shell command that reaches the model or a guard input, cannot be parsed or is past the budget.

    Denied when any word resolves to the model root or inside it, names one of the guard's own inputs outside a read,
    cannot be parsed, or is past the budget. *handoff*, *home* and *msys* are the Claude Code and Kiro dialects'
    additions (:class:`_ShellJudge`); a base inside *handoff* is denied too."""
    if isinstance(command, list) and all(isinstance(part, str) for part in command):
        command = " ".join(command)
    if not isinstance(command, str):
        return Decision(allow=False, reason=unjudged_reason(project, False))
    model_root = project.resolved_model_root
    base = _shell_base(workdir, directory)
    if base is None:
        return Decision(allow=False, reason=unjudged_reason(project, False))
    if path_contains(model_root.casefold(), base.casefold()):
        return Decision(allow=False, reason=_codex_shell_reason(project))
    if handoff is not None and path_contains(handoff.casefold(), base.casefold()):
        return Decision(allow=False, reason=handoff_reason())
    texts = [command, command.replace("\\", "/")] if _BACKSLASH_SEPARATES and "\\" in command else [command]
    judge = _ShellJudge(
        Path(base), model_root, protected, project.resolved_project_root, project, handoff, msys, home=home
    )
    verdict = None
    for text in texts:
        verdict = judge.command(text)
        if verdict is not None:
            break
    if verdict == _MODEL:
        return Decision(allow=False, reason=_codex_shell_reason(project))
    if verdict == _HANDOFF:
        return Decision(allow=False, reason=handoff_reason())
    if verdict == _HOME:
        return Decision(allow=False, reason=home_reason())
    if verdict == _STORE:
        return Decision(allow=False, reason=links_store_reason("command"))
    if verdict == _GUARD_INPUT:
        return Decision(allow=False, reason=guard_input_reason("command"))
    if verdict == _MODEL_FOLDER:
        return Decision(allow=False, reason=model_folder_reason(project, "command"))
    if verdict == _OVER_BUDGET:
        return Decision(allow=False, reason=_codex_budget_reason(project))
    if verdict == _BUILD_OUTPUT:
        return Decision(allow=False, reason=_build_output_reason(judge.build_problem or "outputs"))
    if verdict is not None:
        return Decision(allow=False, reason=unjudged_reason(project, False))
    return Decision(allow=True)


class _Deadline:
    """The wall-clock bound of one Codex judgement (:data:`_JUDGE_SECONDS`), on a monotonic clock.

    :meth:`check` raises :class:`_OverBudget` past it."""

    def __init__(self) -> None:
        self.end = time.monotonic() + _JUDGE_SECONDS

    def check(self) -> None:
        if time.monotonic() > self.end:
            raise _OverBudget


def _past_the_link_limit(path: Path) -> bool:
    """Whether opening *path* fails for following more symbolic links than the kernel follows.

    ``ELOOP``; on Windows too many reparse points: one status read. No command can open such a name, and resolving it
    would follow every link uncharged, so the Codex judges deny it unjudged."""
    try:
        os.stat(path)
    except OSError as error:
        return error.errno == errno.ELOOP or getattr(error, "winerror", None) == _TOO_MANY_LINKS_WINERROR
    except ValueError:  # a name no system call takes; the resolution that follows refuses it
        return False
    return False


def _codex_resolve(base: Path, written: str, deadline: _Deadline) -> str | None:
    """:func:`resolve` for the Codex judges.

    The deadline is read first (:class:`_OverBudget` past it), and ``None`` -- unjudged -- is the answer for a name past
    the kernel's link limit."""
    deadline.check()
    if judgeable_here(written) and _past_the_link_limit(base / written):
        return None
    return resolve(base, written)


def _component_count(path: str) -> int:
    """How many components *path* has at most, a backslash counted as a separator.

    That is the status reads resolving it costs."""
    return path.count("/") + path.count("\\") + 1


class _OverBudget(Exception):
    """The shell judge passed :data:`_MAX_SHELL_READINGS`."""


class _ShellJudge:
    """One shell command's judgement (``docs/guide/model-guard.md``, *Under Codex*): which verdict, or none.

    It counts every path reading against :data:`_MAX_SHELL_READINGS`, across
    every text judged for the command, and reads one deadline (:class:`_Deadline`)
    with every charge and before every resolution and directory scan.
    *project* is the guarded project, whose builds (:data:`_SWCRAFT_BUILDS`) are
    judged by the outputs its manifest names; without one no build is. *handoff*
    is the resolved review hand-off directory, judged as the model root is -- no
    reader exception -- with the verdict :data:`_HANDOFF`, a literal word naming
    a folder above it (not a filesystem root) included; ``None`` judges none.
    *home* is the resolved SWCraft home, judged as a guard input is -- a reader
    may name what is below it -- with the verdict :data:`_HOME`, a literal word
    outside a read naming a folder above it (no filesystem root) included;
    ``None`` judges none. *project*'s links store (:func:`links_store_paths`) is
    judged as a guard input is, with the verdict :data:`_STORE`; its entries are
    never listed. With *msys* (Git Bash on Windows) every expansion and
    literal path of the form ``/x/...`` is judged a second time as the drive path
    ``X:/...``.
    """

    def __init__(
        self,
        base: Path,
        model_root: str,
        protected: tuple[str, ...],
        project_root: str | None = None,
        project: SwcraftProject | None = None,
        handoff: str | None = None,
        msys: bool = False,
        *,
        home: str | None = None,
    ) -> None:
        self.base = base
        self.handoff = handoff
        self.home = home
        self.msys = msys
        self.project = project
        #: Why the last build of the guarded manifest judged is refused.
        self.build_problem: str | None = None
        self.deadline = _Deadline()
        self.model_root = model_root
        self.protected = protected
        self.ancestors = guard_input_ancestors(protected, project_root)
        self.model_folders = model_ancestors(project) if project is not None else frozenset()
        self.store = links_store_paths(project) if project is not None else ()
        #: The resolved project directory, below which a glob's real matches are read.
        self.project_root = project_root
        self.readings = 0
        #: Whether a text judged so far defines a function or changes what a command name runs: from then on no
        #: command of the judgement is a reader.
        self.no_readers = False
        self.input_charge = len(protected) // _INPUTS_PER_READING

    def command(self, text: str) -> str | None:
        """The verdict on one whole command text.

        ``None`` when it names nothing judged; an unparseable text, or one holding a word the guard cannot read, is
        :data:`_UNJUDGED`, and one past the budget :data:`_OVER_BUDGET`."""
        if len(text) > _MAX_SHELL_TEXT:
            return _OVER_BUDGET
        try:
            return self._text(text, 0)
        except _OverBudget:
            return _OVER_BUDGET

    def _spend(self, count: int) -> None:
        """Charge *count* path readings.

        Past :data:`_MAX_SHELL_READINGS`, or past the deadline, the judgement stops (:class:`_OverBudget`)."""
        self.readings += count
        if self.readings > _MAX_SHELL_READINGS:
            raise _OverBudget
        self.deadline.check()

    def _text(self, text: str, depth: int) -> str | None:
        """The verdict on *text*, and first on its extglob reading when it holds a group (:func:`_extglob_read`)."""
        variant = _extglob_read(text)
        if variant is not None and (verdict := self._written_text(variant, depth)) is not None:
            return verdict
        return self._written_text(text, depth)

    def _written_text(self, text: str, depth: int) -> str | None:
        """The verdict on *text* as written.

        Each backtick substitution's body is judged first as a command of its own (``shlex`` never splits at a
        backtick), read quote-blind, then its simple commands. A text that defines a function or changes what a command
        name runs (:func:`_renames_commands`), or that holds ``xargs`` (:func:`_runs_xargs`), turns the reader exemption
        off for the rest of the judgement, its nested texts included, before any of its words is judged."""
        tokens = _shell_words(text)
        if (tokens is not None and _renames_commands(tokens)) or _runs_xargs(text, tokens):
            self.no_readers = True
        pieces = text.split("`") if "`" in text else []
        for body in pieces[1:-1:2]:
            if depth >= _MAX_SHELL_DEPTH:
                return _UNJUDGED
            if (verdict := self._text(body, depth + 1)) is not None:
                return verdict
        if tokens is None:
            if depth == 0:
                return _UNJUDGED
            # A nested word that is no shell text (``-m "don't"``): every part of it is judged as a word.
            parts = [part for part in _NOT_A_PATH.split(text) if part]
            return self._words([(part, None) for part in parts], reader=False, depth=depth)
        tokens = _rejoined(tokens, _quoted_tokens(text, len(tokens)))
        if tokens is None:
            return _UNJUDGED
        for simple in _simple_commands(tokens):
            words = [word for word, _ in simple]
            targets, inert = _sed_reading(words)
            build = None if self.no_readers else self._build_verdict(simple)
            if build is False:
                return _BUILD_OUTPUT
            reader = not self.no_readers and (build is True or _reads_only(words))
            verdict = self._words(simple, reader=reader, depth=depth, inert=inert)
            for target in targets:
                if verdict is not None:
                    break
                verdict = self._literal(target)
            if verdict is not None:
                return verdict
        return None

    def _drive_readings(self, written: str) -> list[str]:
        """*written*, and under *msys* its drive-path reading too (:func:`msys_drive_path`), each judged."""
        translated = msys_drive_path(written) if self.msys else None
        return [written] if translated is None else [written, translated]

    def _above_handoff(self, resolved: str) -> bool:
        """Whether *resolved* is a folder strictly above the hand-off directory and no filesystem root.

        A word naming it reaches the records below it. A root (``/``, ``C:/``) is left out: ``tr / _`` names one."""
        if self.handoff is None:
            return False
        folded, handoff = resolved.casefold(), self.handoff.casefold()
        return folded != handoff and path_contains(folded, handoff) and Path(resolved).parent != Path(resolved)

    def _above_home(self, resolved: str) -> bool:
        """Whether *resolved* is a folder strictly above the SWCraft home and no filesystem root.

        Removing or moving it removes the ``swcraft`` the hook runs."""
        return self.home is not None and holds_handoff(resolved.casefold(), self.home)

    def _in_home(self, forms: tuple[str, ...]) -> bool:
        """Whether one of the casefolded *forms* lies in the SWCraft home, or is it."""
        return self.home is not None and any(path_contains(self.home.casefold(), form) for form in forms)

    def _literal(self, written: str, may_name_inputs: bool = False) -> str | None:
        """The verdict on *written* read as one literal path.

        No brace expansion, no glob, no parts -- a ``sed`` script's ``w`` file, and a glob or brace word's own spelling.
        The guard's own inputs are judged unless *may_name_inputs*. Under *msys* its drive-path reading is judged too.
        """
        for reading in self._drive_readings(written):
            if (verdict := self._one_literal(reading, may_name_inputs)) is not None:
                return verdict
        return None

    def _one_literal(self, written: str, may_name_inputs: bool) -> str | None:
        """:meth:`_literal` for one reading of the path."""
        self._spend(_component_count(written) + self.input_charge)
        if _DOUBLE_SEPARATOR_IS_UNC and _opens_with_two_separators(written):
            return _UNJUDGED
        resolved = self._resolved(written)
        if resolved is None:
            return _UNJUDGED
        folded = resolved.casefold()
        if path_contains(self.model_root.casefold(), folded):
            return _MODEL
        forms = (folded, self._named(written).casefold())
        if self.handoff is not None and any(path_contains(self.handoff.casefold(), form) for form in forms):
            return _HANDOFF
        if self._above_handoff(resolved):
            return _HANDOFF
        if may_name_inputs:
            return None
        if self._in_home(forms) or self._above_home(resolved):
            return _HOME
        if in_links_store(self.store, forms):
            return _STORE
        if any(path_contains(target.casefold(), form) for target in self.protected for form in forms):
            return _GUARD_INPUT
        if any(form in self.ancestors for form in forms):
            return _GUARD_INPUT
        if any(form in self.model_folders for form in forms):
            return _MODEL_FOLDER
        return None

    def _named(self, written: str) -> str:
        """*written* against the base as named (:func:`lexical`).

        Its leading separators are read as :meth:`_resolved` reads them."""
        separators = "/\\" if SHELL_WORDS_HAVE_DRIVES else "/"
        if two_leading_separators(written, separators):
            written = "/" + written.lstrip(separators)
        return lexical(str(self.base), written)

    def _resolved(self, written: str) -> str | None:
        """*written* resolved against the base as this host's shell opens it, else ``None`` (denied unjudged).

        A word holding a NUL is ``None``. A run of leading separators is read as one (the callers have already
        denied a word that can be a UNC path). Where shell words have drives the word is read by both platforms'
        rules, so a drive-relative ``C:x`` is ``None``; elsewhere it is resolved natively. The deadline is read
        first, and a word past the kernel's link limit is ``None`` too.
        """
        if "\0" in written:
            return None
        separators = "/\\" if SHELL_WORDS_HAVE_DRIVES else "/"
        if two_leading_separators(written, separators):
            written = "/" + written.lstrip(separators)
        if SHELL_WORDS_HAVE_DRIVES:
            return _codex_resolve(self.base, written, self.deadline)
        self.deadline.check()
        if _past_the_link_limit(self.base / written):
            return None
        try:
            return resolved_path(self.base / written)
        except (OSError, ValueError, RuntimeError):
            return None

    def _words(
        self, simple: list[tuple[str, str | None]], reader: bool, depth: int, inert: frozenset[str] = frozenset()
    ) -> str | None:
        """The verdict on one simple command's words.

        A word holding whitespace, a quote or a shell operator character is tokenised again as shell text --
        unless it is in *inert* (a ``sed`` word no shell reads) and holds no command or process substitution.
        """
        for word, kind in simple:
            retokenise = word not in inert or any(marker in word for marker in _SUBSTITUTIONS)
            if retokenise and any(
                character.isspace() or character in "'\"" or character in _SHELL_PUNCTUATION for character in word
            ):
                if depth >= _MAX_SHELL_DEPTH:
                    return _UNJUDGED
                if (verdict := self._text(word, depth + 1)) is not None:
                    return verdict
            may_name_inputs = reader and kind != "write"
            for part in _word_parts(word, self._spend):
                if (verdict := self._part(part, may_name_inputs)) is not None:
                    return verdict
        return None

    def _part(self, part: str, may_name_inputs: bool) -> str | None:
        """The verdict on one word part.

        Each of its brace expansions is read as bash may expand it (:meth:`_readings`), and the part is denied when a
        reading could reach the model root, or one of the guard's own inputs unless *may_name_inputs*. A part past a
        glob limit or :data:`MAX_BRACE_GROUPS` is over the budget."""
        self._spend(1)
        if not part:
            return None
        expansions = (
            brace_expansions(part, sequences=True, spend=self._spend)
            if len(part) <= MAX_GLOB_LENGTH and brace_group_count(part) <= MAX_BRACE_GROUPS
            else None
        )
        if expansions is None:
            return _OVER_BUDGET
        self._spend(sum(_component_count(expansion) for expansion in expansions))
        if "[" in part:  # the bracket translation reads the part once more
            self._spend(len(part) // BRACE_SCAN_UNIT)
        if (
            (expansions != [part] or _SHELL_GLOB & set(part))
            and not _judged_by_its_words(part)
            and (verdict := self._literal(part, may_name_inputs)) is not None
        ):
            # A glob or brace word is also the name it spells: quoted, or a glob matching nothing, bash passes
            # it on as written.
            return verdict
        for expansion in (reading for written in expansions for reading in self._drive_readings(written)):
            # A word holding whitespace is judged by its retokenised words. Under *msys* the drive-path reading
            # follows each expansion: bash expands the braces before Git Bash reads ``/c/``.
            if (verdict := self._expansion_verdict(expansion, may_name_inputs)) is not None:
                return verdict
        return None

    def _expansion_verdict(self, expansion: str, may_name_inputs: bool) -> str | None:
        """The verdict on one reading of a word part, ``None`` when it reaches nothing judged."""
        if _DOUBLE_SEPARATOR_IS_UNC and _opens_with_two_separators(expansion) and not _judged_by_its_words(expansion):
            return _UNJUDGED
        readings = self._readings(expansion)
        if readings is None:
            return _UNJUDGED
        if any(self._reaches(start, pattern, self.model_root) for start, pattern in readings):
            return _MODEL
        if self.handoff is not None and any(
            self._reaches(start, pattern, self.handoff) or (not pattern and self._above_handoff(str(start)))
            for start, pattern in readings
        ):
            return _HANDOFF
        if not may_name_inputs and (verdict := self._input_verdict(expansion, readings)) is not None:
            return verdict
        if _SHELL_GLOB & set(expansion) and (verdict := self._matches(expansion, may_name_inputs)) is not None:
            return verdict
        return None

    def _input_verdict(self, expansion: str, readings: list[tuple[Path, list[str]]]) -> str | None:
        """The verdict on one reading of a part that may not name the guard's inputs, ``None`` when it names none."""
        # The guard's inputs are judged by the word as named too, no link followed.
        named = self._readings(expansion, named=True) or []
        for start, pattern in readings if named == readings else readings + named:
            if self.home is not None and (
                self._reaches(start, pattern, self.home) or (not pattern and self._above_home(str(start)))
            ):
                return _HOME
            if any(self._reaches(start, pattern, folder) for folder in self.store):
                return _STORE
            self._spend(self.input_charge)
            if any(self._reaches(start, pattern, target) for target in self.protected):
                return _GUARD_INPUT
            if self._names_one_of(start, pattern, self.ancestors):
                return _GUARD_INPUT
            if self._names_one_of(start, pattern, self.model_folders):
                return _MODEL_FOLDER
        return None

    def _names_one_of(self, start: Path, pattern: list[str], folders: frozenset[str]) -> bool:
        """Whether a reading names one of the casefolded *folders* itself (:meth:`_names_folder`).

        Every folder is matched and charged, the first one named ending nothing: *folders* is a set, whose order is the
        process's string-hash order (``PYTHONHASHSEED``), so stopping at the first named would charge a command one
        count in one process and another in the next. Matching every folder charges the most any order could."""
        named = [self._names_folder(start, pattern, folder) for folder in folders]
        return any(named)

    def _build_verdict(self, simple: list[tuple[str, str | None]]) -> bool | None:
        """Whether one simple command is a build of the guarded manifest whose outputs are clean.

        ``None`` when it is no such build (:func:`_builds_from`), ``True`` when every output the manifest names keeps
        off the guard's inputs and the model, ``False`` otherwise, with :attr:`build_problem` naming the output. The
        words a redirection writes or reads, and a bare file-descriptor number (``2>&1``), are not the build's
        arguments."""
        if (project := self.project) is None:
            return None
        arguments = [word for word, kind in simple if kind is None and not word.isdigit()]
        manifest = os.path.join(project.resolved_project_root, MANIFEST_FILENAME)
        targets: list[str | None] = []  # resolved once, and only for a word the parser asks about

        def names_the_manifest(written: str) -> bool:
            if not targets:
                targets.append(self._resolved(manifest))
                targets.append(self._resolved(project.resolved_project_root))
            resolved = self._resolved(written)
            # Exact resolved equality, never a casefolded one: folding would widen an allowance.
            if resolved is None or targets[0] is None or resolved != targets[0]:
                return False
            # The loader bases every output on the folder the word names the manifest in, link not followed, so
            # a link to the manifest from another folder would write the outputs there.
            base = self._resolved(os.path.dirname(written) or ".")
            return base is not None and targets[1] is not None and base == targets[1]

        if not _builds_from(arguments, names_the_manifest):
            return None
        self.build_problem = self._build_problem(project)
        return self.build_problem is None

    def _build_problem(self, project: SwcraftProject) -> str | None:
        """Which output of *project*'s manifest a build would write onto a guard input or into the model.

        The answer is the reason's clause; ``None`` when none would. The outputs are ``outputs.arxml`` and the previous
        ARXML beside it (``<stem>_old<suffix>``), ``outputs.needs``, ``dist_root`` and ``views_root``, each resolved and
        as written. A path that overlaps a guard input or the model root in either direction is a hit: a root holding
        ``.codex`` would be cleaned with it."""
        root = project.resolved_project_root
        rows = [
            ("`outputs.arxml`", project.resolved_arxml_path, project.outputs.arxml),
            ("`outputs.needs`", project.resolved_needs_path, project.outputs.needs),
            ("`dist_root`", project.resolved_dist_root, project.dist_root),
            ("`views_root`", project.resolved_views_root, project.views_root),
        ]
        forms: list[tuple[str, list[str | None]]] = [
            (label, [resolved, lexical(root, written)]) for label, resolved, written in rows
        ]
        previous = [
            _previous_arxml(project.resolved_arxml_path),
            _previous_arxml(lexical(root, project.outputs.arxml)),
        ]
        previous.append(self._resolved(previous[1]) if previous[1] is not None else None)
        forms.insert(1, ("`outputs.arxml`'s previous file (`<stem>_old<suffix>`, kept beside it)", previous))
        model_root = project.resolved_model_root
        for label, paths in forms:
            for path in paths:
                self._spend(1 + self.input_charge)
                if path is None:
                    return f"{label} cannot be resolved"
                if paths_overlap(model_root, path):
                    return f"{label} points into the model directory"
                if any(paths_overlap(folder, path) for folder in self.store):
                    return f"{label} points into the links store"
                if any(paths_overlap(target, path) for target in self.protected):
                    return f"{label} points at one of them"
        return None

    def _matches(self, expansion: str, may_name_inputs: bool) -> str | None:
        """The verdict on a glob's real matches, each resolved.

        So a link a wildcard matches is judged as what it resolves to.

        Read only below an existing directory inside the project, component by component; ``**`` matches every
        name below, no linked directory entered. Every candidate, the directories on the way included, is judged
        against the model root and, unless *may_name_inputs*, the guard's own inputs; one that cannot be resolved
        is denied unjudged. Past :data:`_MAX_GLOB_ENTRIES` entries for one glob the command is over the budget. A
        candidate outside the project is judged but never read below.
        """
        if self.project_root is None:
            return None
        path = Path(expansion)
        literal = literal_prefix(path, _SHELL_GLOB)
        written = str(Path(*literal)) if literal else "."
        start = self._resolved(written)
        if start is None or not self._inside_project(start):
            return None
        components = path.parts[len(literal) :]
        candidates = [(start, self._named(written))]
        entries = [0]
        for position, component in enumerate(components):
            found: list[tuple[str, str]] = []
            for directory, named in candidates:
                if not _SHELL_GLOB & set(component):
                    found.append((os.path.join(directory, component), os.path.join(named, component)))
                    continue
                for name in self._entries(directory, component, entries):
                    found.append((os.path.join(directory, name), os.path.join(named, name) if name else named))
            last = position + 1 == len(components)
            for candidate, named in found:
                if (verdict := self._match_verdict(candidate, named, may_name_inputs, last)) is not None:
                    return verdict
            if last:
                break
            candidates = [
                (candidate, named)
                for candidate, named in found
                if os.path.isdir(candidate)
                and (resolved := self._resolved(candidate))
                and self._inside_project(resolved)
            ]
            if not candidates:
                break
        return None

    def _reaches(self, start: Path, pattern: list[str], target: str) -> bool:
        """Whether a reading can name *target*, its matching charged to the budget.

        The charge is the pattern's components times the target's components below *start*. With no pattern the answer
        is containment alone."""
        folded_target, folded_start = target.casefold(), str(start).casefold()
        if path_contains(folded_target, folded_start):
            return True
        if not pattern or not path_contains(folded_start, folded_target):
            return False
        self._spend(len(pattern) * max(1, _component_count(folded_target) - _component_count(folded_start)))
        return _could_reach(pattern, list(Path(folded_target).relative_to(Path(folded_start)).parts))

    def _names_folder(self, start: Path, pattern: list[str], folder: str) -> bool:
        """Whether a reading names the casefolded *folder* itself, never a path inside it.

        Charged as :meth:`_reaches` is."""
        folded_start = str(start).casefold()
        if not pattern:
            return folded_start == folder
        if folded_start == folder or not path_contains(folded_start, folder):
            return False
        self._spend(len(pattern) * max(1, _component_count(folder) - _component_count(folded_start)))
        return _could_reach(pattern, list(Path(folder).relative_to(Path(folded_start)).parts), exact=True)

    def _inside_project(self, resolved: str) -> bool:
        return self.project_root is not None and path_contains(self.project_root.casefold(), resolved.casefold())

    def _entries(self, directory: str, component: str, entries: list[int]) -> list[str]:
        """The names below *directory* that glob *component* matches.

        ``""`` stands for *directory* itself when ``**`` matches no component; a component that could match ``..`` also
        gives ``.`` and ``..``. Each entry read is charged, *entries* counting this glob's."""
        names: list[str] = []
        if component.startswith(".") and can_climb(component):
            names.extend((".", ".."))
        if component == "**":
            names.append("")
            pending = [""]
            while pending:
                below = pending.pop()
                for entry in self._listed(os.path.join(directory, below) if below else directory, entries):
                    if entry.name.startswith("."):
                        continue
                    name = os.path.join(below, entry.name) if below else entry.name
                    names.append(name)
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(name)
                    except OSError:
                        continue
            return names
        names.extend(
            entry.name for entry in self._listed(directory, entries) if _matches_component(entry.name, component)
        )
        return names

    def _listed(self, directory: str, entries: list[int]) -> list[os.DirEntry[str]]:
        """*directory*'s entries, each charged; none when it cannot be read.

        Bash matches nothing in a directory that cannot be read. The deadline is read before the scan."""
        listed: list[os.DirEntry[str]] = []
        self.deadline.check()
        try:
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    entries[0] += 1
                    self._spend(1)
                    if entries[0] > _MAX_GLOB_ENTRIES:
                        raise _OverBudget
                    listed.append(entry)
        except OSError:
            return listed
        return listed

    def _match_verdict(self, candidate: str, named: str, may_name_inputs: bool, last: bool = True) -> str | None:
        """The verdict on one real candidate of a glob, resolved and as named.

        One past the kernel's link limit is unjudged. A folder holding a guard input or the model counts only as the
        *last* component's match, never as a directory on the way (``.gi*/w*`` names ``.github/workflows``)."""
        self._spend(1)
        if _past_the_link_limit(Path(candidate)):
            return _UNJUDGED
        try:
            resolved = resolved_path(Path(candidate))
        except (OSError, ValueError, RuntimeError):
            return _UNJUDGED
        folded = resolved.casefold()
        if path_contains(self.model_root.casefold(), folded):
            return _MODEL
        if self.handoff is not None and path_contains(self.handoff.casefold(), folded):
            return _HANDOFF
        if may_name_inputs:
            return None
        self._spend(self.input_charge)
        forms = (folded, os.path.normpath(named).casefold())
        if self._in_home(forms):
            return _HOME
        if in_links_store(self.store, forms):
            return _STORE
        if any(path_contains(target.casefold(), form) for target in self.protected for form in forms):
            return _GUARD_INPUT
        if last and any(form in self.ancestors for form in forms):
            return _GUARD_INPUT
        if last and any(form in self.model_folders for form in forms):
            return _MODEL_FOLDER
        return None

    def _readings(self, expansion: str, named: bool = False) -> list[tuple[Path, list[str]]] | None:
        """Every place one brace expansion can name: a start directory and the glob components below it.

        ``None`` when its literal part cannot be resolved.

        A ``..`` after the literal leading directories collapses with the component before it; a component that
        opens with a literal ``.`` -- the only kind bash lets match ``.`` or ``..`` -- and can match ``..`` is read
        as ``..``, as ``.`` and as the pattern it is. With *named*, the literal part is taken as named, no link
        followed.
        """
        if not expansion:
            return []
        if not (_SHELL_GLOB & set(expansion)):
            resolved = self._resolved(expansion)
            if resolved is not None and named:
                resolved = self._named(expansion)
            return None if resolved is None else [(Path(resolved), [])]
        path = Path(expansion)
        parts = path.parts
        literal = literal_prefix(path, _SHELL_GLOB)
        written = str(Path(*literal)) if literal else "."
        resolved = self._resolved(written)
        if resolved is None:
            return None
        if named:
            resolved = self._named(written)
        readings: list[tuple[Path, list[str]]] = [(Path(resolved), [])]
        for part in parts[len(literal) :]:
            if part == "..":
                readings = [_climbed(reading) for reading in readings]
            elif _SHELL_GLOB & set(part) and part.startswith(".") and can_climb(part):
                readings = [
                    alternative
                    for reading in readings
                    for alternative in (_climbed(reading), reading, (reading[0], [*reading[1], part]))
                ]
            else:
                readings = [(start, [*pattern, part]) for start, pattern in readings]
            self._spend(len(readings))
        return readings


def _command_name(word: str) -> str:
    """A command word's last path component, the name a command is matched by (``/usr/bin/sed`` is ``sed``)."""
    return _PATH_SEPARATOR.split(word)[-1]


#: The command wrappers :func:`_unwrapped` reads: each runs the command its arguments name.
_WRAPPERS = frozenset({"builtin", "command", "env", "exec", "nice", "nohup", "stdbuf", "timeout"})

#: Per wrapper: its short options that take no value, those that take one (glued or the next word), and its
#: long options likewise. ``env -S`` / ``--split-string`` is on neither list, so it refuses the unwrapping.
_WRAPPER_OPTIONS: dict[str, tuple[str, str, frozenset[str], frozenset[str]]] = {
    "command": ("pvV", "", frozenset(), frozenset()),
    "exec": ("cl", "a", frozenset(), frozenset()),
    "env": (
        "i0v",
        "uCPa",
        frozenset({"ignore-environment", "null", "debug", "list-signal-handling"}),
        frozenset({"unset", "chdir", "argv0"}),
    ),
    "nice": ("", "n", frozenset(), frozenset({"adjustment"})),
    "nohup": ("", "", frozenset(), frozenset()),
    "stdbuf": ("", "ioe", frozenset(), frozenset({"input", "output", "error"})),
    "timeout": (
        "vfp",
        "sk",
        frozenset({"preserve-status", "foreground", "verbose"}),
        frozenset({"signal", "kill-after"}),
    ),
}

#: ``env``'s long options whose value may only be glued with ``=``.
_ENV_OPTIONAL_VALUES = frozenset({"block-signal", "default-signal", "ignore-signal"})

#: An old-style ``nice`` adjustment (``nice -5 cmd``, ``nice --5 cmd``).
_NICE_ADJUSTMENT = re.compile(r"--?[+-]?[0-9]+")


def _unwrapped(words: list[str], bare: bool = False) -> tuple[list[str], bool] | None:
    """*words* -- a simple command from its name on -- unwrapped to the command that runs.

    Also whether a wrapper set a variable (``env X=1``); ``None`` when a wrapper's arguments cannot be parsed.

    The wrappers are :data:`_WRAPPERS`, matched by the command word's last path component and unwrapped
    repeatedly (``env command nice sed``), each with the options :data:`_WRAPPER_OPTIONS` lists; ``--`` ends a
    wrapper's options. Any other option -- an unknown one, an abbreviated long one, ``env -S`` -- refuses the
    unwrapping (``None``). What follows a wrapper with no command is the empty list. ``xargs``, ``find -exec``,
    ``sudo`` and every other wrapper are not unwrapped. With *bare* a wrapper is only its bare name: a word
    holding a path separator (``notes/env``) may be any program, so it is never unwrapped.
    """
    assigned = False
    while words and _command_name(words[0]) in _WRAPPERS and not (bare and _PATH_SEPARATOR.search(words[0])):
        name = _command_name(words[0])
        if name == "builtin":
            words = words[1:]
            continue
        scanned = _wrapper_command_index(words, name)
        if scanned is None:
            return None
        index, wrapper_assigned = scanned
        assigned = assigned or wrapper_assigned
        words = words[index:]
    return words, assigned


def _wrapper_command_index(words: list[str], name: str) -> tuple[int, bool] | None:
    """Where the command wrapper *name* at ``words[0]`` hands on, and whether it set a variable (``env X=1``).

    ``None`` when its arguments cannot be parsed (:func:`_unwrapped`).
    """
    assigned = False
    flags, valued, long_flags, long_valued = _WRAPPER_OPTIONS[name]
    index = 1
    while index < len(words):
        word = words[index]
        if word == "--":
            index += 1
            break
        if name == "env" and _ASSIGNMENT.fullmatch(word):
            assigned = True
            index += 1
            continue
        if name == "env" and word == "-":
            index += 1
            continue
        if not word.startswith("-") or word == "-":
            break
        if name == "nice" and _NICE_ADJUSTMENT.fullmatch(word):
            index += 1
            continue
        if word.startswith("--"):
            option, equals, _ = word[2:].partition("=")
            if option in long_flags and not equals:
                index += 1
            elif option in long_valued:
                index += 1 if equals else 2
            elif name == "env" and option in _ENV_OPTIONAL_VALUES:
                index += 1
            else:
                return None
            continue
        for position, character in enumerate(word[1:], start=1):
            if character in flags:
                continue
            if character in valued:
                index += 1 if position + 1 < len(word) else 2
                break
            return None
        else:
            index += 1
    if index > len(words):
        return None
    if name == "timeout":
        if index >= len(words):
            return None
        index += 1
    return index, assigned


def _sed_reading(words: list[str]) -> tuple[list[str], frozenset[str]]:
    """For a command naming ``sed``: every file its scripts can write, and the words no shell reads.

    Every file its scripts can write (``w``, ``W``, ``s///w``) is one literal path.

    The scan opens at the first word whose last path component is ``sed``, wherever it stands, and reads every
    word after it, each later ``sed`` word starting its options afresh; a ``sed`` that is only an argument
    (``grep sed notes``) makes the words after it read as scripts too, which can only deny more. Every word is
    read as a script (:func:`_sed_script`) -- a word after ``--``, one not opening with ``-``, the value of a
    long option's ``=``, and what follows ``e`` in a short option cluster (``-ne'wx'``, up to an ``f``, ``i``
    or ``l``). When no word can hold an ``e`` command or an ``s///e`` flag and the command that runs is that
    ``sed``, its words are inert: never tokenised again as shell text. A word after the command's name shaped
    as an assignment is an argument (``sed -n 's=a=b=wswcraft.yaml'``).
    """
    start = 0
    while start < len(words) and (words[start] in _SHELL_KEYWORDS or _ASSIGNMENT.fullmatch(words[start])):
        start += 1
    names = words[start:]
    first = next((index for index, word in enumerate(names) if _command_name(word) == "sed"), None)
    if first is None:
        return [], frozenset()
    unwrapped = _unwrapped(names)
    runs_sed = unwrapped is not None and bool(unwrapped[0]) and _command_name(unwrapped[0][0]) == "sed"
    scripts: list[str] = []
    options = True
    for word in names[first + 1 :]:
        if _command_name(word) == "sed":
            # Another ``sed``: its own options follow; the word is read as a script too, in case it is one.
            options = True
            scripts.append(word)
        elif options and word == "--":
            options = False
        elif not options or not word.startswith("-"):
            scripts.append(word)
        elif word.startswith("--"):
            scripts.extend(word.partition("=")[2:] if "=" in word else [])
        else:
            for index, character in enumerate(word[1:], start=1):
                if character == "e":
                    scripts.append(word[index + 1 :])
                    break
                if character in "fil":
                    break
    targets: list[str] = []
    runs = False
    for script in scripts:
        for brackets in (False, True):
            written, executes = _sed_script(script, brackets)
            targets.extend(written)
            runs = runs or executes
    inert = frozenset(unwrapped[0][1:]) if runs_sed and unwrapped is not None and not runs else frozenset()
    return list(dict.fromkeys(targets)), inert


#: The ``s`` command's flags other than ``w``; a ``w`` among them takes the rest of the line as its file.
_SED_S_FLAGS = frozenset("gpiImMe0123456789")


def _sed_script(script: str, brackets: bool) -> tuple[list[str], bool]:
    """The files *script* writes, and whether it can run a command, in one pass.

    The file names are those *script*'s ``w`` and ``W`` commands and ``s`` commands' ``w`` flags write; it can run a
    command through an ``e`` command or an ``s///e`` flag.

    A command position is the script's start, after an address, after ``;``, a
    newline, ``{`` or ``}``, and after any command that takes no argument (a
    character sed does not know is read as one, so more positions are read than
    sed accepts). An address's ``/re/`` or ``\\cREc`` and an ``s`` or ``y``
    command's parts are skipped to their unescaped delimiter -- with *brackets*,
    a ``[...]`` bracket expression holds the delimiter literally, as BSD sed
    reads it; without, as GNU sed does. A label ends at ``;``, ``}`` or a
    newline; ``a``, ``i``, ``c``, ``r``, ``R`` and ``e`` take the rest of the
    line. A write's file is the rest of the line after leading blanks. Every
    character is read a bounded number of times.
    """
    targets: list[str] = []
    runs = False
    length = len(script)
    index = 0
    # Linear: the next newline is searched for again only once it is passed, and a line in which a ``[`` found
    # no ``]`` is never searched for one again.
    newline = -1
    unclosed_line = -1

    def line_end(position: int) -> int:
        nonlocal newline
        if newline < position:
            found = script.find("\n", position)
            newline = length if found == -1 else found
        return newline

    def delimited(position: int, delimiter: str, in_regex: bool) -> int:
        """The index just past the delimiter that closes a part opening at *position* (``length`` if none)."""
        nonlocal unclosed_line
        while position < length:
            character = script[position]
            if character == "\\":
                position += 2
                continue
            if character == delimiter:
                return position + 1
            if in_regex and brackets and character == "[" and line_end(position) != unclosed_line:
                end = line_end(position)
                close = script.find("]", position + 2 if script.startswith("[]", position) else position + 1, end)
                if close != -1:
                    position = close + 1
                    continue
                unclosed_line = end
            if character == "\n":
                return position
            position += 1
        return length

    while index < length:
        character = script[index]
        if character in " \t;\n{}!,0123456789$~+IM":
            index += 1
        elif character == "/":
            index = delimited(index + 1, "/", True)
        elif character == "\\" and index + 1 < length:
            index = delimited(index + 2, script[index + 1], True)
        elif character == "#" or character in "aicrRe":
            runs = runs or character == "e"
            index = line_end(index + 1)
        elif character in ":btT":
            index += 1
            while index < length and script[index] not in ";}\n":
                index += 1
        elif character in "wW":
            end = line_end(index + 1)
            targets.append(script[index + 1 : end].lstrip(" \t"))
            index = end
        elif character in "sy" and index + 1 < length and script[index + 1] not in "\n\\":
            delimiter = script[index + 1]
            index = delimited(index + 2, delimiter, True)
            index = delimited(index, delimiter, False)
            if character == "y":
                continue
            while index < length and script[index] in _SED_S_FLAGS:
                runs = runs or script[index] == "e"
                index += 1
            if index < length and script[index] == "w":
                end = line_end(index + 1)
                targets.append(script[index + 1 : end].lstrip(" \t"))
                index = end
        else:
            index += 1
    return [target for target in targets if target], runs


def _climbed(reading: tuple[Path, list[str]]) -> tuple[Path, list[str]]:
    """*reading* after a ``..``: the last glob component dropped, else the start's parent."""
    start, pattern = reading
    return (start, pattern[:-1]) if pattern else (start.parent, [])


def _reading_reaches(start: Path, pattern: list[str], target: str) -> bool:
    """Whether the paths *start* followed by glob components *pattern* can name *target* or a path inside it."""
    folded_target, folded_start = target.casefold(), str(start).casefold()
    if path_contains(folded_target, folded_start):
        return True
    if not path_contains(folded_start, folded_target):
        return False
    return _could_reach(pattern, list(Path(folded_target).relative_to(Path(folded_start)).parts))


def _judged_by_its_words(word: str) -> bool:
    """Whether *word*, opening with two separators where they can open a UNC path, holds whitespace.

    It is then text (``// TODO``), judged by its retokenised words, not denied as one path."""
    return (
        _DOUBLE_SEPARATOR_IS_UNC and _opens_with_two_separators(word) and any(character.isspace() for character in word)
    )


def _opens_with_two_separators(word: str) -> bool:
    """Whether *word* opens with two separators and names something after them (``//host/x``, ``//<abs>``).

    ``//`` alone names nothing more and is judged as a word.
    """
    return two_leading_separators(word) and bool(word.strip("/\\"))


#: The one-character special parameters a ``${...}`` may name (``${?:-x}``, ``${@-x}``).
_SPECIAL_PARAMETERS = frozenset("@*#?$!")

#: The operators after which a parameter expansion holds a word bash may put in its place.
_PARAMETER_OPERATORS = frozenset("-=+?")


def _parameter_head_end(word: str, start: int) -> int | None:
    """Where the word of a ``${name<op>word}`` opening at *start* (just past ``${``) begins, else ``None``.

    The head is an optional ``!`` or ``#``, one name -- a run of ``[A-Za-z0-9_]`` or
    one :data:`_SPECIAL_PARAMETERS` character, never both -- an optional subscript
    ``[...]`` holding no brace, an optional ``:`` and one of
    :data:`_PARAMETER_OPERATORS`. A subscript scan stops at the next brace, so the
    caller's walk stays linear in the word's length.
    """
    index = start
    if index < len(word) and word[index] in "!#":
        index += 1
    name = index
    while index < len(word) and (word[index].isascii() and (word[index].isalnum() or word[index] == "_")):
        index += 1
    if index == name:
        if index < len(word) and word[index] in _SPECIAL_PARAMETERS:
            index += 1
        elif index == start:
            return None
        # Otherwise the ``#`` or ``!`` read as a prefix is the name itself (``${#-x}``, ``${!-x}``).
    if index < len(word) and word[index] == "[":
        index += 1
        while index < len(word) and word[index] not in "]{}":
            index += 1
        if index == len(word) or word[index] != "]":
            return None
        index += 1
    if index < len(word) and word[index] == ":":
        index += 1
    if index < len(word) and word[index] in _PARAMETER_OPERATORS:
        return index + 1
    return None


def _parameter_words(word: str) -> str:
    """*word* with every ``${name<op>word}`` read as its word, nested ones included, in one linear pass.

    A ``${name<op>word}`` (``${x:-model}``, ``${x=model}``, ``${x+y}``) can be
    replaced by its word, so its head and its closing brace are dropped. A ``${``
    with no such head (``${x#p}``, ``${x}``), a plain ``{`` and an unclosed ``${``
    are kept as written.
    """
    if "${" not in word:
        return word
    dropped: list[tuple[int, int]] = []
    openers: list[tuple[int, int] | None] = []
    index = 0
    while index < len(word):
        character = word[index]
        if character == "$" and word.startswith("{", index + 1):
            head = _parameter_head_end(word, index + 2)
            openers.append((index, head) if head is not None else None)
            index = head if head is not None else index + 2
            continue
        if character == "{":
            openers.append(None)
        elif character == "}" and openers:
            opener = openers.pop()
            if opener is not None:
                dropped.extend((opener, (index, index + 1)))
        index += 1
    if not dropped:
        return word
    pieces: list[str] = []
    kept = 0
    for start, end in sorted(dropped):
        pieces.append(word[kept:start])
        kept = end
    pieces.append(word[kept:])
    return "".join(pieces)


def _word_parts(word: str, spend: Callable[[int], None] | None = None) -> list[str]:
    """*word* and every part of it judged as a word too, each once.

    The parts are those around ``=``, ``,``, ``:`` and a backtick, each one's every suffix after its first two
    characters when it opens with a single ``-`` (a short-option cluster can end in a glued value: ``sort -uomodel/x``,
    ``cp -rt.codex``), the value after a leading ``@``, and the same parts of *word* with each ``${name<op>word}`` read
    as its word. With *spend* each suffix is charged before it is made, by the characters it copies.

    A part after a ``:`` has its leading separators read as one (``http://host/x`` gives ``/host/x``): a URL's
    ``//`` is no UNC path.
    """
    parts = [word]
    for variant in dict.fromkeys((word, _parameter_words(word))):
        parts.append(variant)
        for piece in _WORD_PART_SEPARATORS.split(variant):
            first, *after = piece.split(":")
            parts.append(first)
            parts.extend(re.sub(r"^[/\\]+", "/", part) for part in after)
    for part in list(parts):
        if part.startswith("-") and not part.startswith("--"):
            for index in range(2, len(part)):
                if spend is not None:
                    spend(1 + (len(part) - index) // BRACE_SCAN_UNIT)
                parts.append(part[index:])
        if part.startswith("@"):
            parts.append(part[1:])
    return list(dict.fromkeys(parts))


#: The characters that open a bash extglob group when a ``(`` follows: ``!(...)``, ``@(...)``, ``+(...)``,
#: ``*(...)`` and ``?(...)``.
_EXTGLOB_OPENERS = frozenset("!@+*?")


def _extglob_read(text: str) -> str | None:
    """*text* with every bash extglob group read as a component that can match any name.

    ``None`` when it holds none.

    ``shlex`` splits a word at ``(``, but with ``extglob`` on bash reads ``!(notmodel)`` as a pattern that
    matches the model directory. Each group -- an opener of :data:`_EXTGLOB_OPENERS` and a ``(``, up to the
    ``)`` that closes it, nested parentheses counted -- is replaced by ``*``, or by ``{.*,*}`` when the group
    holds a ``.`` anywhere, so it can match a hidden name too. The scan is quote-blind, which only denies more.
    An unclosed group is left as written. The cost is linear.
    """
    if "(" not in text or not any(opener + "(" in text for opener in _EXTGLOB_OPENERS):
        return None
    out: list[str] = []
    opened: list[tuple[bool, int]] = []  # each open parenthesis: whether it opens a group, and its index in out
    dotted: list[bool] = []  # beside each: whether it holds a ``.``
    index, length = 0, len(text)
    while index < length:
        character = text[index]
        if character in _EXTGLOB_OPENERS and index + 1 < length and text[index + 1] == "(":
            opened.append((True, len(out)))
            dotted.append(False)
            out.append(text[index : index + 2])
            index += 2
            continue
        if character == "(":
            opened.append((False, len(out)))
            dotted.append(False)
        elif character == ")" and opened:
            group, marker = opened.pop()
            holds_dot = dotted.pop()
            if holds_dot and dotted:
                dotted[-1] = True
            if group:
                del out[marker:]
                out.append("{.*,*}" if holds_dot else "*")
                index += 1
                continue
        elif character == "." and dotted:
            dotted[-1] = True
        out.append(character)
        index += 1
    read = "".join(out)
    return None if read == text else read


def _shell_words(text: str) -> list[str] | None:
    """*text*'s tokens, the operators among them, or ``None`` when it cannot be tokenised.

    ``shlex`` in POSIX mode with :data:`_SHELL_PUNCTUATION` as tokens of their own, no comment character, and bash's
    ``$'...'`` and ``$"..."`` quoting read first; ``None`` when it cannot be tokenised (an unbalanced quote, a trailing
    escape)."""
    lexer = shlex.shlex(_bash_quotes(text), posix=True, punctuation_chars=_SHELL_PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""  # a ``#`` inside a word must not cut off the rest of the command
    try:
        return list(lexer)
    except ValueError:
        return None


def _rejoined(tokens: list[str], quoted: list[bool] | None = None) -> list[str] | None:
    """*tokens* with every run that a ``${`` holds open joined again.

    ``None`` when one is still open at the end, or when a run of more than one token holds a quote by *quoted*
    (:func:`_quoted_tokens`).

    ``shlex`` splits a ``${...}`` at a blank, newline or operator character (``${x:-model x}``). A run of tokens
    from one that leaves a ``${`` open up to the one that closes it is joined with blanks and read with every
    name unset: its :func:`_parameter_words` reading split into fields, a field of operator characters alone
    dropped. A run holding a command or process substitution keeps its operator fields, so the substituted
    command is judged as a command of its own, and its first field is the marker ``$(``, so the command holding
    it is no reader. A ``${`` open to the end of the text (``grep '${' src`` included) and a split run holding a
    quote anywhere in its tokens (``cat ${x:-a "b c"}``) give ``None``: their fields cannot be rebuilt. The cost
    is linear in the text.
    """
    if not any("${" in token for token in tokens):
        return tokens
    result: list[str] = []
    run: list[str] = []
    stack: list[bool] = []
    unclosed = 0  # how many ``${`` the stack holds open
    for position, token in enumerate(tokens):
        unclosed = _parameter_braces(token, stack, unclosed)
        if not run and not unclosed:
            result.append(token)
            stack.clear()  # a plain ``{`` left open outside a run binds nothing in the next token
            continue
        run.append(token)
        if not unclosed and len(run) > 1 and quoted is not None and any(quoted[position + 1 - len(run) : position + 1]):
            return None
        if not unclosed:
            fields = _parameter_words(" ".join(run)).split()
            if any(_holds_a_substitution(field) for field in run):
                result.append("$(")
                result.extend(fields)
            else:
                result.extend(field for field in fields if not set(field) <= set(_SHELL_PUNCTUATION))
            run = []
            stack.clear()
    return None if run else result


#: The character :func:`_quoted_tokens` marks an opening quote with: a private-use one, no path's.
_QUOTE_MARK = ""


def _quoted_tokens(text: str, count: int) -> list[bool] | None:
    """Beside each of *text*'s *count* tokens (:func:`_shell_words`), whether it held a quote.

    ``None`` when no ``${`` run can need it (no ``${`` or no quote in *text*).

    Each opening quote is marked with :data:`_QUOTE_MARK` inside its own quoting and the text tokenised again.
    A text that holds the mark itself, or whose second tokenisation does not give *count* tokens, is read as
    quoting every token, which only denies more.
    """
    if "${" not in text or not ("'" in text or '"' in text):
        return None
    if _QUOTE_MARK in text:
        return [True] * count
    unquoted = _bash_quotes(text)
    out: list[str] = []
    index, quote = 0, ""
    while index < len(unquoted):
        character = unquoted[index]
        if quote != "'" and character == "\\":
            out.append(unquoted[index : index + 2])
            index += 2
            continue
        if character in "'\"" and quote in ("", character):
            out.append(character + ("" if quote else _QUOTE_MARK))
            quote = "" if quote else character
            index += 1
            continue
        out.append(character)
        index += 1
    lexer = shlex.shlex("".join(out), posix=True, punctuation_chars=_SHELL_PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        marked = list(lexer)
    except ValueError:
        return [True] * count
    return [_QUOTE_MARK in token for token in marked] if len(marked) == count else [True] * count


def _renames_commands(tokens: list[str]) -> bool:
    """Whether *tokens* define a function or run a builtin of :data:`_RENAMING_BUILTINS`.

    Then a command name in the text may not run the command it names (``alias cat=rm``). A definition is a word followed
    by ``()`` or by ``(`` and ``)``, or a simple command named ``function``; a builtin is a simple command's name,
    unwrapped or not. Quote-blind, which only takes a reader's exemption away."""
    for index in range(1, len(tokens)):
        previous = tokens[index - 1]
        if previous and not set(previous) <= set(_SHELL_PUNCTUATION):
            if tokens[index] == "()" or (tokens[index] == "(" and tokens[index + 1 : index + 2] == [")"]):
                return True
    for simple in _simple_commands(tokens):
        words = [word for word, _ in simple]
        index = 0
        while index < len(words) and (words[index] in _SHELL_KEYWORDS or _ASSIGNMENT.fullmatch(words[index])):
            index += 1
        if index == len(words):
            continue
        if words[index] == "function" or _command_name(words[index]) in _RENAMING_BUILTINS:
            return True
        unwrapped = _unwrapped(words[index:])
        if unwrapped is not None and unwrapped[0] and _command_name(unwrapped[0][0]) in _RENAMING_BUILTINS:
            return True
    return False


def _runs_xargs(text: str, tokens: list[str] | None) -> bool:
    """Whether *text* holds ``xargs``, anywhere.

    Quote-blind, or as a token's command name after its quoting is read (``$'x\\x61rgs'``): ``xargs`` hands what a
    reader prints on as names to another command (``ls swcraft.yaml | xargs rm``)."""
    return "xargs" in text or any(_command_name(token) == "xargs" for token in tokens or ())


def _builds_from(words: list[str], names_the_manifest: Callable[[str], bool]) -> bool:
    """Whether a simple command's *words* are a build of the guarded manifest and nothing more.

    That is ``swcraft``, the bare name, with a subcommand of :data:`_SWCRAFT_BUILDS` and only the options listed for it,
    at least one ``--project`` and every one naming the manifest, as *names_the_manifest* judges, one positional of
    ``generate``'s choices, a ``--component`` value that is a component name and an ``--arxml-version`` value a release
    number. Keywords, bare wrappers setting no variable, and ``SWCRAFT_MANIFEST`` set to the manifest may come first;
    any other assignment, a command or process substitution in any word, or any other word makes no build."""
    command = _build_command(words, names_the_manifest)
    if command is None:
        return False
    choices, flags, valued = _SWCRAFT_BUILDS[command[1]]
    return _build_arguments_hold(command[2:], choices, flags, valued, names_the_manifest)


def _build_command(words: list[str], names_the_manifest: Callable[[str], bool]) -> list[str] | None:
    """The ``swcraft`` build *words* run, from its name on; ``None`` when they run none (:func:`_builds_from`)."""
    if any(marker in word for word in words for marker in _SUBSTITUTIONS):
        return None
    index = 0
    while index < len(words) and words[index] in _SHELL_KEYWORDS:
        index += 1
    while index < len(words) and _ASSIGNMENT.fullmatch(words[index]):
        name, _, value = words[index].partition("=")
        if name != _MANIFEST_VARIABLE or not names_the_manifest(value):
            return None
        index += 1
    unwrapped = _unwrapped(words[index:], bare=True)
    if unwrapped is None or unwrapped[1] or len(unwrapped[0]) < 2:
        return None
    command = unwrapped[0]
    if command[0] != "swcraft" or command[1] not in _SWCRAFT_BUILDS:
        return None
    return command


def _build_arguments_hold(
    rest: list[str],
    choices: frozenset[str] | None,
    flags: frozenset[str],
    valued: frozenset[str],
    names_the_manifest: Callable[[str], bool],
) -> bool:
    """Whether a build's arguments *rest* are its subcommand's options and choices only (:func:`_builds_from`)."""
    projects, positional = 0, False
    position = 0
    while position < len(rest):
        word = rest[position]
        position += 1
        if not word.startswith("-"):
            if choices is None or positional or word not in choices:
                return False
            positional = True
            continue
        option, equals, value = word.partition("=")
        if option in flags and not equals:
            continue
        if option not in valued:
            return False
        if not equals:
            if position == len(rest):
                return False
            value = rest[position]
            position += 1
        if option == "--project":
            if not names_the_manifest(value):
                return False
            projects += 1
        elif option == "--component" and not _COMPONENT_NAME.fullmatch(value):
            return False
        elif option == "--arxml-version" and not _RELEASE_NUMBER.fullmatch(value):
            return False
    return projects > 0 and (choices is None or positional)


def _previous_arxml(path: str) -> str | None:
    """Where a build moves the previous ARXML at *path* aside: ``<stem>_old<suffix>`` beside it.

    Spelled here so the hook imports no writer; ``None`` for a path with no name."""
    candidate = Path(path)
    try:
        return str(candidate.with_name(f"{candidate.stem}_old{candidate.suffix}"))
    except ValueError:
        return None


def _holds_a_substitution(token: str) -> bool:
    """Whether a ``shlex`` token opens or carries a command or process substitution.

    It holds a marker of :data:`_SUBSTITUTIONS`, or it is an operator token holding a ``(`` (``shlex`` splits ``$(``
    into ``$`` and ``(``)."""
    if any(marker in token for marker in _SUBSTITUTIONS):
        return True
    return "(" in token and set(token) <= set(_SHELL_PUNCTUATION)


def _parameter_braces(text: str, stack: list[bool], unclosed: int) -> int:
    """Advance *stack* over *text* and answer how many ``${`` it then holds open.

    ``${`` pushes ``True``, a plain ``{`` ``False``, a ``}`` pops one; *unclosed* is the count before."""
    if "{" not in text and "}" not in text:
        return unclosed
    index = 0
    while index < len(text):
        character = text[index]
        if character == "$" and text.startswith("{", index + 1):
            stack.append(True)
            unclosed += 1
            index += 2
            continue
        if character == "{":
            stack.append(False)
        elif character == "}" and stack:
            unclosed -= stack.pop()
        index += 1
    return unclosed


def _simple_commands(tokens: list[str]) -> list[list[tuple[str, str | None]]]:
    """*tokens* as simple commands, each word marked by the redirection it follows.

    Each is its words, a word after a redirection marked ``"write"`` (``>``, ``>>``, ``&>``, ``<>``) or ``"read"``
    (``<``, ``<<``), the rest ``None``. A token holding ``;``, ``|``, ``(``, ``)`` or a newline, or ``&``/``&&``, ends a
    command."""
    commands: list[list[tuple[str, str | None]]] = [[]]
    kind: str | None = None
    for token in tokens:
        if token and set(token) <= set(_SHELL_PUNCTUATION):
            if set(token) & set("();|\n") or not token.strip("&"):
                commands.append([])
                kind = None
            else:
                kind = "write" if ">" in token else "read"
            continue
        commands[-1].append((token, kind))
        kind = None
    return [command for command in commands if command]


def _reads_only(words: list[str]) -> bool:
    """Whether a simple command runs nothing and writes nothing the agent names.

    The readers are :data:`_READER_COMMANDS` and ``swcraft`` as :func:`_swcraft_reads` reads it.

    A command of keywords alone writes nothing. A leading variable assignment makes it no reader
    (``GIT_EXTERNAL_DIFF=rm git diff``). A wrapper is unwrapped to the command it runs; one the guard cannot
    parse, one that sets a variable and one naming no command make no reader. ``less`` and ``more`` read with
    no word opening with ``-`` or ``+`` (``-o`` writes a log file, ``+`` runs a command); ``file`` without
    ``-C`` / ``--compile``, which writes a compiled magic file. A command any word of which holds a command or
    process substitution is none. The name is the bare word, a wrapper's too: a command word holding a path
    separator (``notes/cat``) may be any program.
    """
    if any(marker in word for word in words for marker in _SUBSTITUTIONS):
        return False
    index = 0
    while index < len(words) and words[index] in _SHELL_KEYWORDS:
        index += 1
    if index == len(words):
        return True
    if _ASSIGNMENT.fullmatch(words[index]):
        return False
    unwrapped = _unwrapped(words[index:], bare=True)
    if unwrapped is None or unwrapped[1] or not unwrapped[0]:
        return False
    command = unwrapped[0]
    if _PATH_SEPARATOR.search(command[0]):
        return False
    name = command[0]
    rest = command[1:]
    if name == "swcraft":
        return _swcraft_reads(rest)
    if name not in _READER_COMMANDS:
        return False
    if name in ("less", "more"):
        return not any(word.startswith(("-", "+")) for word in rest)
    if name == "file":
        return not any(
            word.startswith("--c") or (word.startswith("-") and not word.startswith("--") and "C" in word)
            for word in rest
        )
    return True


def _swcraft_reads(rest: list[str]) -> bool:
    """Whether ``swcraft`` with the words *rest* after it runs nothing and writes nothing the agent names.

    A subcommand of :data:`_SWCRAFT_READS` with no word opening with ``-o`` or ``--o``, nor ``resource-report`` or
    ``metrics`` with one opening with ``--r``; or ``links view`` (:data:`_SWCRAFT_LINKS_VIEW`) with neither."""
    writing: tuple[str, ...]
    if tuple(rest[:2]) == _SWCRAFT_LINKS_VIEW:
        writing = _REPORT_WRITING_PREFIXES
    elif rest and rest[0] in _SWCRAFT_READS:
        writing = _REPORT_WRITING_PREFIXES if rest[0] in _SWCRAFT_REPORT_COMMANDS else _OUTPUT_OPTION_PREFIXES
    else:
        return False
    return not any(word.startswith(writing) for word in rest)


def _bash_quotes(text: str) -> str:
    """*text* with bash's ``$'...'`` and ``$"..."`` quoting read and its line continuations removed.

    Bash's ANSI-C ``$'...'`` is decoded and re-quoted, locale ``$"..."`` read as ``"..."``, and every backslash-newline
    outside single quotes removed, as bash removes a line continuation.

    ``shlex`` knows neither and would read ``$'model'`` as ``$model``. A ``$'``
    inside single or double quotes stays literal; an unterminated ``$'`` is left
    as written, for ``shlex`` to refuse.
    """
    out: list[str] = []
    index, quote = 0, ""
    while index < len(text):
        character = text[index]
        pair = text[index : index + 2]
        if quote != "'" and character == "\\":
            if pair != "\\\n":  # a line continuation: bash removes both
                out.append(pair)
            index += 2
            continue
        if not quote and pair == "$'":
            decoded = _ansi_c(text, index + 2)
            if decoded is None:
                out.append(text[index:])
                break
            value, index = decoded
            out.append("'" + value.replace("'", "'\"'\"'") + "'")
            continue
        if not quote and pair == '$"':
            index += 1
            continue
        if character in "'\"" and quote in ("", character):
            quote = "" if quote else character
        out.append(character)
        index += 1
    return "".join(out)


#: ANSI-C quoting's one-character escapes.
_ANSI_C_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}

#: ANSI-C quoting's numeric escapes: octal, hexadecimal, Unicode, and a control character.
_ANSI_C_NUMERIC = re.compile(
    r"([0-7]{1,3})|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|c(.)", re.DOTALL
)


def _ansi_c(text: str, start: int) -> tuple[str, int] | None:
    """The body of a ``$'...'`` opening before *start*, decoded, and the index after its closing quote.

    As bash, the body is decoded to **bytes**: an octal escape ``\\nnn`` is one byte, its value's low eight
    bits (``\\555`` is ``m``), a hexadecimal ``\\xHH`` one byte, a Unicode ``\\uHHHH`` / ``\\UHHHHHHHH`` its
    character's UTF-8 bytes and every other character its own; the bytes are then decoded as UTF-8. A body
    whose bytes do not decode (``$'\\xff'``) is a NUL, denied unjudged. An escape that decodes to NUL ends the
    value: ``$'model\\0junk'/x`` is ``model/x``. A NUL written as itself is kept.
    """
    value = bytearray()
    ended = False
    index = start
    while index < len(text):
        character = text[index]
        if character == "'":
            try:
                return value.decode("utf-8"), index + 1
            except UnicodeDecodeError:
                return "\0", index + 1
        if character != "\\" or index + 1 == len(text):
            if not ended:
                value += character.encode("utf-8", "surrogatepass")
            index += 1
            continue
        following = text[index + 1]
        numeric = None if following in _ANSI_C_ESCAPES else _ANSI_C_NUMERIC.match(text, index + 1)
        if following in _ANSI_C_ESCAPES:
            decoded = _ANSI_C_ESCAPES[following].encode("utf-8")
            index += 2
        elif numeric is not None:
            octal, hexadecimal, short, long, control = numeric.groups()
            if control is not None:
                decoded = bytes([ord(control) & 0x1F])
            elif octal or hexadecimal:
                decoded = bytes([int(octal, 8) & 0xFF if octal else int(hexadecimal, 16)])
            else:
                code = int(short or long, 16)
                # A code past Unicode's range is no character: its bytes are left undecodable.
                decoded = chr(code).encode("utf-8", "surrogatepass") if code <= 0x10FFFF else b"\xff"
            index = numeric.end()
        else:
            decoded = text[index : index + 2].encode("utf-8", "surrogatepass")
            index += 2
        ended = ended or decoded == b"\0"
        if not ended:
            value += decoded
    return None


def _could_reach(pattern: list[str], below: list[str], exact: bool = False) -> bool:
    """Whether glob components *pattern* can match the components *below* or a path that continues them.

    With *exact*, whether they match the components *below* and nothing more.

    Each component is matched as bash matches it without ``dotglob``
    (:func:`_matches_component`); ``**`` matches any number of components, none
    of them a name that opens with ``.``. The cost is the two lengths' product.
    """
    size = len(pattern)

    def closed(reached: list[bool]) -> list[bool]:
        # A ``**`` may match no component at all: the position after it is reached too.
        for position in range(size):
            if reached[position] and pattern[position] == "**":
                reached[position + 1] = True
        return reached

    reached = closed([True] + [False] * size)
    for name in below:
        following = [False] * (size + 1)
        for position in range(size):  # the pattern's end is never carried: it names an ancestor of the target
            if not reached[position]:
                continue
            component = pattern[position]
            if component == "**":
                if not name.startswith("."):
                    following[position] = True
            elif _matches_component(name, component):
                following[position + 1] = True
        reached = closed(following)
        if not any(reached):
            return False
    return reached[size] if exact else any(reached)


def _matches_component(name: str, component: str) -> bool:
    """Whether glob *component* matches the path component *name* as bash does without ``dotglob``.

    ``fnmatch``, casefolded, and a *name* opening with ``.`` only by a *component* that opens with a literal ``.`` --
    never by ``*``, ``?`` or a bracket expression (``[.]codex`` matches no ``.codex``)."""
    if name.startswith(".") and not component.startswith("."):
        return False
    return fnmatch.fnmatchcase(name.casefold(), _bash_brackets(component).casefold())


#: Where a bracket expression's scan in :func:`_bash_brackets` stops: its closing ``]``, or the opening of a
#: character class, collating symbol or equivalence class (the ``[`` of ``[:``, ``[.``, ``[=``).
_BRACKET_STOP = re.compile(r"\]|\[(?=[:.=])")


@functools.lru_cache(maxsize=4096)
def _bash_brackets(component: str) -> str:
    """*component* with its bracket expressions spelled as ``fnmatch`` reads what bash means by them.

    A leading ``^`` negates as ``!`` does (``[^x]`` is ``[!x]``). A bracket expression holding a character
    class, a collating symbol or an equivalence class (``[:alpha:]``, ``[.e.]``, ``[=e=]``) is read as
    ``?``, matching any one character -- more than bash matches, the fail-closed direction. A ``[`` with no
    closing ``]`` is a literal ``[``. The cost is linear up to a logarithm: each stop's outcome is remembered,
    so each is scanned from once.
    """
    if "[" not in component:
        return component
    stops = [found.start() for found in _BRACKET_STOP.finditer(component)]
    closings = {
        delimiter: [found.start() for found in re.finditer(re.escape(delimiter) + r"\]", component)]
        for delimiter in ":.="
    }
    # Per stop passed: the ``]`` the scan reaching it ends at (-1 for none), and whether a class lies between.
    outcomes: dict[int, tuple[int, bool]] = {}

    def scan(position: int) -> tuple[int, bool]:
        passed: list[tuple[int, bool]] = []
        outcome = (-1, False)
        while (at := bisect.bisect_left(stops, position)) < len(stops):
            stop = stops[at]
            if stop in outcomes:
                outcome = outcomes[stop]
                break
            if component[stop] == "]":
                outcome = (stop, False)
                outcomes[stop] = outcome
                break
            closing = closings[component[stop + 1]]
            after = bisect.bisect_left(closing, stop + 2)
            if after == len(closing):  # no closing ``:]``/``.]``/``=]``: the ``[`` is an ordinary character
                passed.append((stop, False))
                position = stop + 1
            else:
                passed.append((stop, True))
                position = closing[after] + 2
        end, special = outcome
        for stop, is_class in reversed(passed):
            special = special or is_class
            outcomes[stop] = (end, special)
        return end, special

    out: list[str] = []
    index, length = 0, len(component)
    while index < length:
        opening = component.find("[", index)
        if opening == -1:
            out.append(component[index:])
            break
        out.append(component[index:opening])
        position = opening + 1
        negated = position < length and component[position] in "!^"
        if negated:
            position += 1
        body_start = position
        if position < length and component[position] == "]":
            position += 1  # a ``]`` first in the expression is a literal one
        end, special = scan(position)
        if end == -1:
            if not special:  # no ``]`` anywhere further on: every ``[`` left is literal
                out.append(component[opening:].replace("[", "[[]"))
                break
            out.append("[[]")  # an unclosed ``[`` matches itself
            index = opening + 1
            continue
        out.append("?" if special else "[" + ("!" if negated else "") + component[body_start:end] + "]")
        index = end + 1
    return "".join(out)


def _codex_shell_reason(project: SwcraftProject) -> str:
    """The denial of a shell command that names the model directory, or runs in it."""
    return (
        f"SWCraft: in this project {model_subject(project)} is read and changed through the SWCraft tools "
        "(`find`, `read`, `change_set`), whose changes the panel reviews; this command names it."
    )


def _listed(names: tuple[Path, ...], conjunction: str) -> str:
    """*names* in POSIX spelling as prose: ``a``, ``a and b``, ``a, b and c`` (*conjunction* the last joint)."""
    spelled = [name.as_posix() for name in names]
    return spelled[0] if len(spelled) == 1 else f"{', '.join(spelled[:-1])} {conjunction} {spelled[-1]}"


#: The guard's own inputs as every reason names them.
_GUARD_INPUTS_NAMED = (
    f"swcraft.yaml, {_listed(_SHARED_GUARD_INPUT_FILES, 'and')} and its {_listed(_GUARD_INPUT_FOLDERS, 'and')} "
    "directories"
)


def guard_input_reason(kind: str) -> str:
    """The denial of a patch, edit or command that writes the guard's own inputs."""
    return (
        f"SWCraft: this project's {_GUARD_INPUTS_NAMED} are the model guard's own inputs; they are edited by the "
        f"user outside the agent, so this {kind}, which writes or names one of them, or a folder holding one, outside "
        "a read, is refused."
    )


def model_folder_reason(project: SwcraftProject, kind: str) -> str:
    """The denial of a patch, edit or command naming a folder between the project directory and the model root."""
    return (
        f"SWCraft: in this project {model_subject(project)} is changed through the SWCraft tools, whose changes the "
        f"panel reviews; this {kind} names a folder that holds it, and removing or moving that folder removes or "
        "moves the model, so it is refused. Use the SWCraft MCP tool `change_set` for a model change."
    )


def links_store_reason(kind: str) -> str:
    """The denial of a patch, edit or command that writes or names the links store outside a read."""
    return (
        "SWCraft: approvals are made in the Link Requirements tab, never by an assistant; this "
        f"{kind} writes or names this project's links store, `{LINKS_STORE_DIRECTORY}/`, outside a read, so it is "
        "refused. A reading command may read it, and `swcraft links view` shows it."
    )


def _build_output_reason(problem: str) -> str:
    """The denial of a build of the guarded manifest whose output reaches a guard input or the model.

    *problem* is the output's clause."""
    return (
        f"SWCraft: this project's {_GUARD_INPUTS_NAMED} are the model guard's own inputs, and this command builds "
        f"from swcraft.yaml, whose {problem}; it is refused until the user changes that output in swcraft.yaml "
        "outside the agent."
    )


def _codex_budget_reason(project: SwcraftProject, is_patch: bool = False) -> str:
    """The denial of a shell command or a patch past the guard's work budget, whatever it names."""
    if is_patch:
        return (
            f"SWCraft: in this project {model_subject(project)} is changed through the SWCraft tools, whose "
            "changes the panel reviews; this patch is too long, or names too many paths, for the guard to judge "
            "in time, so it is refused. Split it into smaller patches."
        )
    return (
        f"SWCraft: in this project {model_subject(project)} is read and changed through the SWCraft tools "
        "(`find`, `read`, `change_set`); this command is too long, or names too many paths, for the guard to "
        "judge in time, so it is refused. Split it into shorter commands."
    )


def guard_folder_reason() -> str:
    """The denial of every patch, edit and shell command when a guard-input folder cannot be read whole."""
    return (
        f"SWCraft: this project's {_listed(_GUARD_INPUT_FOLDERS, 'or')} directory holds more entries than the model "
        "guard reads, or a link there that cannot be resolved, so what the hooks depend on cannot be judged; every "
        "edit and shell command is refused until the user tidies that directory outside the agent."
    )


def unjudged_reason(project: SwcraftProject, is_patch: bool) -> str:
    """The denial of a patch or command the guard cannot read, so cannot judge (fail closed)."""
    if is_patch:
        return (
            f"SWCraft: in this project {model_subject(project)} is changed through the SWCraft tools, whose "
            "changes the panel reviews; this patch cannot be read as one that names its files, so what it touches "
            "cannot be judged. Use the SWCraft MCP tool `change_set` for a model change."
        )
    return (
        f"SWCraft: in this project {model_subject(project)} is read and changed through the SWCraft tools "
        "(`find`, `read`, `change_set`), whose changes the panel reviews; this command's text or working "
        "directory cannot be read, so it cannot be judged. Rephrase it (balanced quotes, no heredoc holding a "
        "quote), or use the SWCraft tools."
    )
