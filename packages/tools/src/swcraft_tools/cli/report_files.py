"""Report files and the generated-report steps of the build and read commands."""

from __future__ import annotations

import argparse
import contextlib
import os
import stat
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from swcraft_tools import project as project_module
from swcraft_tools.arxml_validation import ValidationOutcome
from swcraft_tools.cli.messages import CONTROL_CHARACTERS, path_free_reason
from swcraft_tools.exclusive_create import create_unique_sibling
from swcraft_tools.project import SwcraftProject
from swcraft_tools.requirements_import import visible
from swcraft_tools.resource_report import MARKDOWN_FILE, REPORT_DIRECTORY, FitQuestion, ResourceReport, report_markdown
from swcraft_tools.toolchain_pin import toolchain_pin_problem as toolchain_pin_problem
from swcraft_tools.validator import ConsistencyResult


def is_markdown_report(path: str) -> bool:
    """Whether a ``--report PATH`` asks for the report's Markdown form: it ends in ``.md``, any case.

    Any other PATH gets what the run printed. ``import model`` always writes its text form.
    """
    return path.lower().endswith(".md")


def refuse_missing_report_directory(args: argparse.Namespace) -> None:
    """The refusal, exit 1, of an import or an Apply whose ``--report`` file's directory does not exist.

    Checked before anything is written, so an applied run never ends in exit 1 over its report.
    """
    if args.report and not Path(args.report).parent.is_dir():
        print(
            f"Error: --report {args.report}: the directory {Path(args.report).parent} does not exist.", file=sys.stderr
        )
        sys.exit(1)


def refuse_report_onto_input(
    args: argparse.Namespace,
    project: SwcraftProject,
    command: str,
    *,
    stores: Sequence[tuple[str, Path, str]] = (),
    inputs: Sequence[tuple[str, str | None]] = (),
) -> None:
    """The refusal, ``Error:`` and exit 1 before anything is written, of a ``--report`` onto a file *command* reads.

    The run reads the manifest (``args.project``), the model root, each of *stores* (its name in the sentence, its
    directory, its spelling: ``("the links store", path, "requirement-links")``) and each of *inputs* (a flag and
    its file, ``None`` when not given). The report, written after the run (a dry run too), would overwrite one of
    them. Judged on the resolved paths, case-folded as the manifest's overlap rule judges them; an input is also
    matched by :func:`os.path.samefile` when PATH exists, so a second name of it is refused. A hard link at PATH to
    the manifest or a model file passes: written with ``replace=True`` (:func:`write_report_file`) the report
    replaces PATH's name and never writes through it. A PATH that cannot be resolved (a symlink loop) passes, and
    the write reports it. Not reached: a link created between this check and the write.
    """
    if not args.report:
        return
    where = _report_overlap(Path(args.report), args.project, project, stores, inputs)
    if where is None:
        return
    given = [flag for flag, value in inputs if value]
    also = "".join(f" and {name}" for name, _, _ in stores)
    other = f", and not the {' or '.join(given)} file" if given else ""
    print(
        f"Error: --report {visible(args.report)} {where}, which '{command}' reads: name a file outside the model "
        f"root{also}{other}.",
        file=sys.stderr,
    )
    sys.exit(1)


def _report_overlap(
    report: Path,
    manifest: str,
    project: SwcraftProject,
    stores: Sequence[tuple[str, Path, str]],
    inputs: Sequence[tuple[str, str | None]],
) -> str | None:
    """How *report* meets a file the run reads (:func:`refuse_report_onto_input`'s ``where``), or ``None``.

    ``None`` too when *report* cannot be resolved: the write then reports it in its own sentence.
    """
    folded = _folded(report)
    if folded is None:
        return None
    if folded == _folded(Path(manifest)):
        return "is the manifest"
    for flag, value in inputs:
        if value and (folded == _folded(Path(value)) or _same_file(report, Path(value))):
            return f"is the {flag} file"
    if folded.is_relative_to(str(project.resolved_model_root).casefold()):
        return "lies in the model root"
    for name, directory, spelled in stores:
        store = _folded(directory)
        if store is not None and folded.is_relative_to(store):
            return f"lies in {name} ({spelled}/)"
    return None


def _folded(path: Path) -> Path | None:
    """*path* resolved and case-folded; ``None`` when it cannot be resolved (a symlink loop, an unreadable link)."""
    try:
        return Path(str(path.resolve()).casefold())
    except (OSError, RuntimeError):  # Python before 3.13 raises RuntimeError for a symlink loop
        return None


def _same_file(first: Path, second: Path) -> bool:
    """Whether two existing paths name one file (a hard link or a symlink); ``False`` when either is missing."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def wants_markdown_report(args: argparse.Namespace) -> bool:
    """Whether the run's ``--report`` PATH is given and asks for the Markdown form (:func:`is_markdown_report`)."""
    return bool(args.report) and is_markdown_report(args.report)


def wanted_markdown_report(args: argparse.Namespace, render: Callable[[], str]) -> str | None:
    """The Markdown form of a run's report, rendered by *render*, when :func:`wants_markdown_report`."""
    return render() if wants_markdown_report(args) else None


def write_report_file(
    args: argparse.Namespace, text: str, markdown: str | None, done: str, *, replace: bool = False
) -> None:
    """A run's report written to its ``--report`` file, after the run and its printed report.

    *markdown* when the PATH asked for it, else *text*. A failed write exits 1 with a sentence saying
    the run itself completed (*done*). With *replace* the report is written to a new sibling and renamed
    onto PATH, so a file already there is never opened: a hard link to a file the run read is replaced,
    not written through, a symbolic link at PATH is replaced by a regular file, and a failed write leaves
    PATH as it was. A regular file at PATH keeps its permission bits (:func:`_keep_mode`), not its owner.
    """
    if not args.report:
        return
    path = Path(args.report)
    target = path
    try:
        if replace:
            target = create_unique_sibling(path.parent, path.name, ".partial")
        if markdown is not None:
            # A Markdown document, so `\n` on every platform.
            target.write_text(markdown, encoding="utf-8", newline="\n")
        else:
            # A transcript of what was printed, so the platform's line ending.
            target.write_text(text, encoding="utf-8", newline=None)
        if replace:
            _keep_mode(path, target)
            os.replace(target, path)
    except OSError as exc:
        print(
            f"Error: {done} and its report printed, but --report {args.report} could not be "
            f"written ({exc.strerror or exc}).",
            file=sys.stderr,
        )
        sys.exit(1)
    finally:
        if target != path:
            with contextlib.suppress(OSError):  # cleanup: never masks the error that caused it
                target.unlink(missing_ok=True)


def _keep_mode(path: Path, sibling: Path) -> None:
    """Give *sibling* the permission bits of the regular file at *path*; nothing when no regular file is there."""
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISREG(status.st_mode):
        os.chmod(sibling, stat.S_IMODE(status.st_mode))


def print_generated_report(path: Path | str, stream: TextIO | None = None) -> None:
    """The ``Generated report: <path>`` line the extension previews, or a warning for a control character.

    The extension opens the path on the last such line; *stream* defaults to stdout. A path holding a
    control character (configured roots are free text) could forge a second line, so it is not
    printed: one path-free ``Warning:`` instead, the exit code unchanged.
    """
    text = str(path)
    if not CONTROL_CHARACTERS.isdisjoint(text):
        print(
            "Warning: the report was written, but its path holds a control character, so it is not printed",
            file=sys.stderr,
        )
        return
    print(f"Generated report: {text}", file=stream)


def build_report_step(
    args: argparse.Namespace,
    project: SwcraftProject,
    result: ConsistencyResult,
    outcome: ValidationOutcome,
) -> None:
    """``validate --report``'s one step: write the build report, print where, and never move the exit code.

    Called right after ``check_arxml`` returns, so the report is written whatever the outcome, and its
    line precedes the run's final line. Any failure is one path-free ``Warning:`` line.
    """
    if not args.report:
        return
    try:
        from swcraft_tools.build_report import compute_build_report, write_build_report  # noqa: PLC0415 -- start-up: the build report loads for `validate --report` alone

        path = write_build_report(project, compute_build_report(project, result, outcome))
    except Exception as exc:  # noqa: BLE001 -- secondary: an unwritten build report is a warning, never the build's failure
        print(f"Warning: the build report was not written: {path_free_reason(exc)}", file=sys.stderr)
        return
    print_generated_report(path)


def resource_report_step(
    args: argparse.Namespace, project: SwcraftProject, report: ResourceReport, fit: FitQuestion | None
) -> None:
    """``resource-report --report``'s one step: :func:`report_file_step` with this command's file."""
    if not args.report:
        return

    report_file_step(
        args,
        project,
        "the resource report",
        REPORT_DIRECTORY,
        MARKDOWN_FILE,
        lambda: report_markdown(report, project.name, fit),
    )


def report_file_step(
    args: argparse.Namespace,
    project: SwcraftProject,
    subject: str,
    relative: str,
    file_name: str,
    markdown: Callable[[], str],
) -> None:
    """A read-only command's ``--report`` step: write ``<dist_root>/<relative>/<file_name>``, print where.

    Runs after stdout is written, never moves the exit code and reads nothing of the model. The
    ``Generated report:`` line goes to stderr under ``--format json``.

    Every failure is one ``Warning: <subject> was not written: <reason>`` line naming no absolute path
    (a directory refusal is escaped with ``visible``: a line break must not forge a report line). A
    pin mismatch writes nothing, since every writing command refuses under one. The resolved
    directory must stay below the resolved ``dist_root`` (a symlink could take it elsewhere). Not
    reached: a symlink created between the check and the write.
    """

    not_written = f"Warning: {subject} was not written:"
    if toolchain_pin_problem(project) is not None:
        print(f"{not_written} this project is pinned to another SWCraft release", file=sys.stderr)
        return
    try:
        from swcraft_tools.experiment_frame import write_report_files  # noqa: PLC0415 -- start-up: the report writer stays off the ARXML path

        try:
            directory = project_module.experiment_default_directory(project, relative)
            if not directory.is_relative_to(project.resolved_dist_root):
                raise ValueError(f"the report directory '<dist_root>/{relative}' resolves outside 'dist_root'")
        except ValueError as exc:
            print(f"{not_written} {visible(str(exc))}", file=sys.stderr)
            return
        path = directory / file_name
        write_report_files(directory, [(path, markdown())])
    except Exception as exc:  # noqa: BLE001 -- secondary: an unwritten report file is a warning, never the command's failure
        print(f"{not_written} {path_free_reason(exc)}", file=sys.stderr)
        return
    print_generated_report(path, sys.stderr if args.format == "json" else None)
