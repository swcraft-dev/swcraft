"""Dotted citations: ``module.name`` in a code span, resolved against the product packages by AST.

Test support, never product, stdlib only: the dotted form beside :mod:`symbol_citations`'
``module.py::qualname``, the package roots taken from this file as that module does.

**When a token is a citation.** A code span holding exactly one dotted token (``dir/`` segments, a
Sphinx role, ``~`` and ``()`` allowed) outside a fenced Markdown block, with a module prefix of
:data:`PRODUCT_PACKAGES`: package-qualified, package-relative, a trailing part or in path form, a
leading ``src/`` or ``packages/<name>/src/`` before a root's name dropped. A standard-library first
segment is prose unless a product module bears its name and the standard-library one, as this
interpreter imports it, does not bind the next name; so are a file's path under a package root, a path
below a directory there that is no package, a file-suffix last segment, a dunder segment and a
one-character or metavariable first name after the module.

**When it is refused.** Only a *marked* token: path form, package-qualified, a
CapWords, UPPER_CASE or ``_private`` first name after the module, or such a name
further on after a package prefix. :func:`dotted_failure` states what resolves.

**What it does not reach.** An unmarked lowercase name resolving to nothing (a
contract field path cannot be told from a stale one); a bare name; a bare stem of a
deleted module, and a spelling that begins at a deleted package (``sub/leaf.X``,
``sub.leaf.X`` once ``sub/`` is gone); a stale name in a prose shape above
(``project.OutputPaths.arxml``, ``guarantee.T``, ``trace.Trace``); what follows a
name imported from outside the product packages; which candidate of an ambiguous
prefix holds the name; a span broken across a line break, whose closing backticks
pair with the next run of their length; a standard-library name a Python version adds or
drops (``CapsuleType`` after ``types``: read on 3.11, prose from 3.13). A citation
proves a name exists, never the behaviour its sentence claims.
"""

from __future__ import annotations

import ast
import functools
import importlib
import re
import sys
from collections.abc import Collection, Iterator, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from symbol_citations import parse_file

_PACKAGES_DIR = Path(__file__).resolve().parents[3]

#: The roots of the four product packages; each root's name is its import name.
PRODUCT_PACKAGES = (
    _PACKAGES_DIR / "tools" / "src" / "swcraft_tools",
    _PACKAGES_DIR / "mcp" / "src" / "swcraft_mcp",
    _PACKAGES_DIR / "agent" / "src" / "swcraft_agent",
    _PACKAGES_DIR / "specimens" / "src" / "swcraft_specimens",
)

_BACKTICKS = re.compile(r"`+")
#: A fence's opening line: its indentation and list markers, a run of three or more backticks or tildes, an info
#: string. A list item's fence may open on the marker's line (``- ```sh``), its closer at the item's content column.
_FENCE_OPENER = re.compile(r"(?P<indent>[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*)(?P<run>`{3,}|~{3,})(?P<info>.*)")
_TOKEN = re.compile(r"(?::[\w:]+:)?~?((?:[A-Za-z_]\w*/)*[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)(?:\(\))?")
#: The file extensions a document writes after a file's stem: source, data, document, image and archive formats.
#: A list, not :mod:`mimetypes`' table, which differs between Python versions and holds names a citation's last
#: segment can carry (``a``, ``o``, ``src``, ``bin``).
_FILE_SUFFIXES = frozenset(
    "py pyi md json yaml yml toml txt ts js mjs cjs css arxml xsd xml html htm jsonl svg png jpg jpeg gif webp ico "
    "csv tsv cff zip gz tgz bz2 xz tar whl vsix exe msi dmg lock sh bash cmd bat ps1 ini cfg log rst pdf doc docx "
    "xls xlsx ppt pptx odt ods odp rtf drawio puml mmd ipynb".split()
)
#: The upper-case placeholders a document writes for "some name" (``diagnostics.KEY``), read as prose.
_METAVARIABLES = frozenset({"NAME", "KEY", "PATH"})
_STDLIB = frozenset(sys.stdlib_module_names)
#: A repository path in front of a package root (``packages/tools/src/``, ``src/``), dropped before the lookup
#: when a root's name follows it.
_SOURCE_DIR = re.compile(r"^(?:packages/\w+/)?src/")
#: Deeper than any real re-export chain; it only stops an import cycle.
_MAX_DEPTH = 8

Dotted = tuple[str, ...]


def _blank(line: str) -> str:
    return re.sub(r"[^\n]", " ", line)


def _column(prefix: str) -> int:
    """Return the column *prefix* ends at, a tab advancing to the next multiple of four."""
    column = 0
    for char in prefix:
        column += 4 - column % 4 if char == "\t" else 1
    return column


def _block_end(lines: Sequence[str], start: int, opener: re.Match[str]) -> int | None:
    """Return the index of the line closing the fence *opener* opens on line *start*, or ``None``.

    The opener's content column is the column its run starts at. A closer is a run of the opener's character at
    least as long as its run, then only whitespace, indented zero to three columns past that content column. Past
    column zero the opener is taken to sit in a list item, which a non-blank line indented less than the content
    column ends, and the fence with it: the search stops there with no closer.
    """
    run, content = opener["run"], _column(opener["indent"])
    for index in range(start + 1, len(lines)):
        line = lines[index].rstrip("\r\n")
        indent = _column(line[: len(line) - len(line.lstrip(" \t"))])
        if line.strip() and indent < content:
            return None
        if re.fullmatch(rf"[ \t]*{re.escape(run[0])}{{{len(run)},}}[ \t]*", line) and indent <= content + 3:
            return index
    return None


def without_fences(text: str) -> str:
    """Return Markdown *text* with every fenced block blanked, line breaks and offsets kept.

    A block runs from a line of three or more backticks or tildes (a backtick fence's info string holding no
    backtick), after any indentation and list markers, to the next line that closes it (:func:`_block_end`); tabs
    count to the next multiple of four columns. An opener with no closer is read as text, and so is one past
    column zero whose list item ends first, an indented opener with no list marker too; its closer can then open
    a block that blanks the prose up to the next bare closing fence. Blockquote fences and indented code: text.
    """
    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    start = 0
    while start < len(lines):
        opener = _FENCE_OPENER.fullmatch(lines[start].rstrip("\r\n"))
        if opener and not (opener["run"][0] == "`" and "`" in opener["info"]):
            end = _block_end(lines, start, opener)
            if end is not None:
                kept.extend(map(_blank, lines[start : end + 1]))
                start = end + 1
                continue
        kept.append(lines[start])
        start += 1
    return "".join(kept)


def _escaped(line: str, start: int) -> int:
    """Return 1 if the backtick at *start* of *line* follows an odd run of backslashes, else 0."""
    return (len(line[:start]) - len(line[:start].rstrip("\\"))) % 2


def code_spans(text: str) -> Iterator[tuple[int, str]]:
    """Yield ``(offset, content)`` for each code span of *text*, content stripped, offset at its opening run.

    A span opens with a run of backticks and closes with the next run of the same length on the same line;
    runs of other lengths are content, and a run with no closer is text. A backslash-escaped backtick opens
    nothing, the rest of its run still may; inside a span a backslash is literal. A Markdown text is passed through
    :func:`without_fences` first, or a span in a fenced block is yielded.
    """
    offset = 0
    for line in text.splitlines(keepends=True):
        runs = list(_BACKTICKS.finditer(line))
        index = 0
        while index < len(runs):
            opener = runs[index]
            width = len(opener[0]) - _escaped(line, opener.start())
            close = next((later for later in range(index + 1, len(runs)) if len(runs[later][0]) == width), None)
            if close is None:
                index += 1
                continue
            yield offset + opener.end() - width, line[opener.end() : runs[close].start()].strip()
            index = close + 1
        offset += len(line)


def dotted_tokens(text: str) -> Iterator[tuple[int, str]]:
    """Yield ``(offset, token)`` for each code span of *text* that is exactly one dotted token.

    The token is returned with its Sphinx role, ``~`` and trailing ``()`` removed.
    A span holding ``::`` belongs to :mod:`symbol_citations` and is skipped.
    """
    for offset, span in code_spans(text):
        match = _TOKEN.fullmatch(span)
        if match and "::" not in span:
            yield offset, match.group(1)


class _Index(NamedTuple):
    """The product modules: each file's dotted path, and every trailing part of one to its files."""

    dotted_of: Mapping[Path, Dotted]
    file_of: Mapping[Dotted, Path]
    by_part: Mapping[Dotted, frozenset[Path]]
    #: Every trailing part of every package's dotted path, the root's name included.
    package_dirs: frozenset[Dotted]
    #: The import names of the package roots.
    packages: frozenset[str]
    #: Every trailing part of every file's path under a root, its suffix kept (``swcraft_tools/py.typed``).
    file_paths: frozenset[Dotted]
    #: Every trailing part of every directory's path under a root, a package or not.
    directories: frozenset[Dotted]


def _trailing_parts(parts: Dotted) -> Iterator[Dotted]:
    """Yield *parts* and each shorter run that ends where it ends."""
    for start in range(len(parts)):
        yield parts[start:]


def _longest_leading_run(parts: Sequence[str], members: Collection[Dotted], longest: int) -> int:
    """Return the size of the longest leading run of *parts*, at most *longest* and at least 1, in *members*; else 0."""
    return next((size for size in range(longest, 0, -1) if tuple(parts[:size]) in members), 0)


def _build_index(roots: tuple[Path, ...]) -> _Index:
    dotted_of: dict[Path, Dotted] = {}
    by_part: dict[Dotted, set[Path]] = {}
    package_dirs: set[Dotted] = set()
    file_paths: set[Dotted] = set()
    directories: set[Dotted] = set()
    for root in roots:
        for path in root.rglob("*"):
            if "__pycache__" not in path.parts:
                spelled = (root.name, *path.relative_to(root).parts)
                (file_paths if path.is_file() else directories).update(_trailing_parts(spelled))
        for path in sorted(root.rglob("*.py"), key=lambda found: found.as_posix()):
            relative = path.relative_to(root).with_suffix("")
            inner = relative.parts[:-1] if relative.name == "__init__" else relative.parts
            full = (root.name, *inner)
            dotted_of[path] = full
            for part in _trailing_parts(full):
                by_part.setdefault(part, set()).add(path)
            if relative.name == "__init__":
                package_dirs.update(_trailing_parts(full))
    return _Index(
        dotted_of,
        {full: path for path, full in dotted_of.items()},
        {part: frozenset(paths) for part, paths in by_part.items()},
        frozenset(package_dirs),
        frozenset(root.name for root in roots),
        frozenset(file_paths),
        frozenset(directories),
    )


@functools.cache
def _product_index() -> _Index:
    return _build_index(PRODUCT_PACKAGES)


def _index(roots: tuple[Path, ...]) -> _Index:
    """Return the index of *roots*: cached for the product packages, built afresh for any other roots."""
    return _product_index() if roots == PRODUCT_PACKAGES else _build_index(roots)


def _import_bindings(path: Path, index: _Index) -> dict[str, Dotted | None]:
    """Map each top-level import binding of *path* to its dotted target, ``None`` outside the product packages."""
    full = index.dotted_of[path]
    package = full if path.name == "__init__.py" else full[:-1]
    bindings: dict[str, Dotted | None] = {}
    for node in parse_file(path).tree.body:
        if isinstance(node, ast.ImportFrom):
            base = tuple(node.module.split(".")) if node.module else ()
            if node.level:
                base = package[: len(package) - node.level + 1] + base
            for alias in node.names:
                inside = bool(base) and base[0] in index.packages
                bindings[alias.asname or alias.name] = (*base, alias.name) if inside else None
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = tuple(alias.name.split("."))
                target = parts if alias.asname else parts[:1]
                bindings[alias.asname or parts[0]] = target if parts[0] in index.packages else None
    return bindings


def _resolves(path: Path, rest: Dotted, index: _Index, depth: int = 0) -> bool:
    """Return whether *rest* names something *path* defines, re-exports or holds as a submodule."""
    if depth > _MAX_DEPTH:
        return False
    if ".".join(rest) in parse_file(path).table:
        return True
    if path.name == "__init__.py":
        submodule = index.file_of.get((*index.dotted_of[path], rest[0]))
        if submodule is not None:
            return len(rest) == 1 or _resolves(submodule, rest[1:], index, depth + 1)
    bindings = _import_bindings(path, index)
    if rest[0] not in bindings:
        return False
    target = bindings[rest[0]]
    if target is None:
        return True
    if target in index.file_of:
        return len(rest) == 1 or _resolves(index.file_of[target], rest[1:], index, depth + 1)
    source = index.file_of.get(target[:-1])
    return source is not None and _resolves(source, (target[-1], *rest[1:]), index, depth + 1)


class _Reading(NamedTuple):
    """A token read as a citation: the files its module prefix names, the rest after it, and its verdict's inputs.

    A *marked* reading is refused when its rest resolves nowhere; an unmarked one is then prose. A *refusal*
    is set when the token is refused before any lookup, its directories naming no module or package.
    """

    files: frozenset[Path] = frozenset()
    rest: Dotted = ()
    marked: bool = False
    refusal: str = ""


class _Verdict(NamedTuple):
    """Whether a token is read as a citation, and its refusal, ``""`` when it resolves or is prose."""

    cited: bool
    refusal: str


@functools.cache
def _stdlib_binds(module: str, name: str) -> bool:
    """Return whether the standard-library *module* binds *name*; one this interpreter cannot import binds nothing."""
    try:
        return hasattr(importlib.import_module(module), name)
    except ImportError:
        return False


def _is_marked(name: str) -> bool:
    return name[0].isupper() or name.startswith("_")


def _source_dir_dropped(token: str, index: _Index) -> str:
    """Return *token* with :data:`_SOURCE_DIR` dropped when a root's name follows it, else *token* unchanged."""
    match = _SOURCE_DIR.match(token)
    if match and token[match.end() :].split("/", 1)[0] in index.packages:
        return token[match.end() :]
    return token


def _path_form_refusal(token: str, dirs: list[str], stem: str, index: _Index) -> str:
    """Return the refusal of a path-form *token* whose ``dirs/stem`` names no module, ``""`` when it is prose."""
    if tuple(dirs) in index.package_dirs:
        return f"`{token}`: {'/'.join(dirs)}/ holds no module `{stem}`"
    held = _longest_leading_run(dirs, index.package_dirs, len(dirs) - 1)
    if held and tuple(dirs[: held + 1]) not in index.directories:
        return f"`{token}`: {'/'.join(dirs[:held])}/ holds no package `{dirs[held]}`"
    return ""


def _read(token: str, index: _Index) -> _Reading | None:
    """Read *token* as a citation; return ``None`` when it is prose."""
    path, slash, last = _source_dir_dropped(token, index).rpartition("/")
    dirs = path.split("/") if slash else []
    segments = last.split(".")
    if (*dirs, last) in index.file_paths:
        return None
    if segments[-1] in _FILE_SUFFIXES or any(segment.startswith("__") for segment in segments):
        return None
    full = (*dirs, *segments)
    if dirs:
        files = index.by_part.get((*dirs, segments[0]))
        if not files:
            refusal = _path_form_refusal(token, dirs, segments[0], index)
            return _Reading(refusal=refusal) if refusal else None
        prefix = len(dirs) + 1
    else:
        if segments[0] in _STDLIB and ((segments[0],) not in index.by_part or _stdlib_binds(*segments[:2])):
            return None
        if full in index.by_part:
            return _Reading(index.by_part[full])
        prefix = _longest_leading_run(full, index.by_part, len(full) - 1)
        if not prefix:
            return None
        files = index.by_part[full[:prefix]]
    rest = full[prefix:]
    if rest[0] in _METAVARIABLES or len(rest[0]) == 1:
        return None
    in_package = any(file.name == "__init__.py" for file in files)
    marked = (
        bool(dirs) or full[0] in index.packages or _is_marked(rest[0]) or in_package and any(map(_is_marked, rest[1:]))
    )
    return _Reading(files, rest, marked)


def _verdict(token: str, roots: tuple[Path, ...]) -> _Verdict:
    """Return *token*'s verdict against *roots*."""
    index = _index(roots)
    reading = _read(token, index)
    if reading is None:
        return _Verdict(cited=False, refusal="")
    if reading.refusal:
        return _Verdict(cited=True, refusal=reading.refusal)
    if not reading.rest or any(_resolves(path, reading.rest, index) for path in reading.files):
        return _Verdict(cited=True, refusal="")
    if not reading.marked:
        return _Verdict(cited=False, refusal="")
    tried = ", ".join(sorted(".".join(index.dotted_of[path]) for path in reading.files))
    qualname = ".".join(reading.rest)
    owners = [path for path in index.dotted_of if qualname in parse_file(path).table]
    hint = f"; `{'.'.join(index.dotted_of[owners[0]])}` defines it" if len(owners) == 1 else ""
    return _Verdict(cited=True, refusal=f"`{token}`: no `{qualname}` in {tried}{hint}")


def is_dotted_citation(token: str, *, roots: tuple[Path, ...] = PRODUCT_PACKAGES) -> bool:
    """Return whether *token* (from :func:`dotted_tokens`) is read as a citation rather than prose.

    A gate counts these for its non-vacuity floor; a refused citation counts too.
    """
    return _verdict(token, roots).cited


def dotted_failure(token: str, *, roots: tuple[Path, ...] = PRODUCT_PACKAGES) -> str:
    """Return ``""`` when *token* is prose or resolves, else the refusal as a sentence.

    The module prefix is the longest leading run of segments naming a module or package of *roots*; an
    ambiguous prefix passes when one candidate resolves the rest. The rest resolves when one of these holds:

    * the whole rest is a qualname of the module: a ``def`` or ``class`` at any nesting, or a plain-name
      assignment at module or class level, bound once or more; a leading part alone is not enough, and an
      instance attribute (``self.x``) is no construct;
    * its first name is bound by a top-level import of the module and the rest resolves at the import's
      target, by these same rules; an import from outside *roots* ends the check there;
    * its first name is a submodule of a package prefix, read the same way.

    A package prefix binds only what its ``__init__.py`` binds. The refusal names the token, the modules
    tried and, when exactly one module defines the rest, that module; a path-form token whose directories
    name no module or package is refused with the directory that lacks it. Which tokens are read, which
    are refused and what is not reached: the module docstring.
    """
    return _verdict(token, roots).refusal


def dotted_failures(text: str, *, skip: Collection[str] = (), roots: tuple[Path, ...] = PRODUCT_PACKAGES) -> list[str]:
    """Return the refusal of each dotted citation in *text* (:func:`dotted_tokens`), a token in *skip* left alone."""
    return [
        problem
        for _offset, token in dotted_tokens(text)
        if token not in skip and (problem := dotted_failure(token, roots=roots))
    ]
