"""``swcraft links``: its parser, its two actions and the refusal of a flag its action does not take."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from swcraft_tools.cli.messages import error_text
from swcraft_tools.cli.project_args import guard_project_flag, resolve_project
from swcraft_tools.cli.report_files import (
    refuse_missing_report_directory,
    refuse_report_onto_input,
    wants_markdown_report,
    write_report_file,
)
from swcraft_tools.project import LINKS_STORE_DIRECTORY, SwcraftProject
from swcraft_tools.requirements_import import visible


def add_links_parser(subparsers: argparse._SubParsersAction) -> None:
    """The ``swcraft links`` parser: the action, the project, the format and the flags of ``apply``."""
    links_parser = subparsers.add_parser(
        "links",
        help="Work with the links between requirements and the architecture: 'view' prints the model's documents, "
        "requirements and elements beside the proposals and approvals kept in requirement-links/, and writes "
        "nothing; 'apply' writes the approved links into the model",
    )
    links_parser.add_argument(
        "action",
        choices=["view", "apply"],
        metavar="ACTION",
        help="'view' (the link view, writing nothing) or 'apply' (the approved links into the model)",
    )
    links_parser.add_argument(
        "--project",
        default=None,
        metavar="PATH",
        help="Path to swcraft.yaml manifest (required)",
    )
    links_parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: 'text' (default, one line per document and the problems) or 'json' (the link view's "
        "document on stdout)",
    )
    links_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="'apply' only: print what would be written into the model, and the plan's digest, and write nothing",
    )
    links_parser.add_argument(
        "--expect-plan",
        default=None,
        metavar="DIGEST",
        help="'apply' only: refuse, writing nothing, when the plan differs from the one a dry run printed",
    )
    links_parser.add_argument(
        "--report",
        default=None,
        metavar="PATH",
        help="'apply' only: also write the report to PATH after the run -- its Markdown form when PATH ends in .md, "
        "else what was printed",
    )


def cmd_links(args: argparse.Namespace) -> None:
    """``swcraft links ACTION``: the link view, or the approved links into the model.

    A flag of ``apply`` given to ``view``, and a ``--report`` whose directory is missing, are refused before the pin;
    the command writes, so a pin mismatch refuses both actions. ``apply`` refuses a ``--report`` onto a file it reads
    (:func:`~swcraft_tools.cli.report_files.refuse_report_onto_input`). ``view`` refuses an unreadable project, an
    ambiguous identity, two elements of one label and two documents of one store file stem, each an ``Error:`` line
    and exit 1; the store's problems are part of its answer, exit 0. A value of the model or the store is printed
    through :func:`visible`. ``view`` is :func:`_run_links_view` and ``apply`` :func:`_run_links_apply`.
    """
    guard_project_flag(args, "links")
    _refuse_links_usage(args)
    refuse_missing_report_directory(args)
    project = resolve_project(args)
    if args.action == "apply":
        store = Path(project.resolved_project_root, LINKS_STORE_DIRECTORY)
        stores = (("the links store", store, LINKS_STORE_DIRECTORY),)
        refuse_report_onto_input(args, project, "links apply", stores=stores)
        _run_links_apply(args, project)
    else:
        _run_links_view(args, project)


def _run_links_view(args: argparse.Namespace, project: SwcraftProject) -> None:
    """``swcraft links view``: :func:`~swcraft_tools.requirement_links.link_view` in the asked format.

    Exit 0 with the store's problems in the answer; 1 on every refusal.
    """
    from swcraft_tools import requirement_links  # noqa: PLC0415 -- start-up: the store and the validator load for this command alone
    from swcraft_tools.link_identity import dump_json  # noqa: PLC0415 -- start-up, as above
    from swcraft_tools.trace_address import TraceError  # noqa: PLC0415 -- start-up, as above

    try:
        view = requirement_links.link_view(project)
    except Exception as exc:  # noqa: BLE001 -- entry: a project that cannot be read is an Error: line and exit 1
        text = visible(str(exc)) if isinstance(exc, TraceError) else error_text(exc)
        print(f"Error: {text}", file=sys.stderr)
        sys.exit(1)
    if args.format == "json":
        print(dump_json(view, indent=2, ensure_ascii=False, sort_keys=True))
        return
    print(view_text(view), end="")


def _run_links_apply(args: argparse.Namespace, project: SwcraftProject) -> None:
    """``swcraft links apply``: :func:`~swcraft_tools.trace_apply.run_links_apply` and its output.

    The report is rendered before the write and printed after it, so a rolled-back run prints none. Exit 0 on a dry
    run, an applied run, nothing to do, or every approval stale; 1 on every refusal and a failed write, whose notes
    (files a rollback could not restore) follow the ``Error:`` line. ``--report`` follows
    :func:`~swcraft_tools.cli.report_files.write_report_file`'s rule, replacing PATH: a hard link there to a file the
    run read is never written through.
    """
    from swcraft_tools import trace_apply  # noqa: PLC0415 -- start-up: Apply and the store load for this action alone
    from swcraft_tools.link_identity import dump_json  # noqa: PLC0415 -- start-up, as above
    from swcraft_tools.trace_address import TraceError  # noqa: PLC0415 -- start-up, as above

    try:
        run = trace_apply.run_links_apply(
            project, dry_run=args.dry_run, expect_plan=args.expect_plan, markdown=wants_markdown_report(args)
        )
    except Exception as exc:  # noqa: BLE001 -- entry: a failed apply is an Error: line, its notes and exit 1
        text = visible(str(exc)) if isinstance(exc, TraceError) else error_text(exc)
        print(f"Error: {text}", file=sys.stderr)
        for note in getattr(exc, "__notes__", ()):
            print(note, file=sys.stderr)
        sys.exit(1)
    printed = (
        dump_json(run.document, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        if args.format == "json"
        else run.report
    )
    print(printed, end="")
    done = "the dry run completed" if args.dry_run else "the approved links were written"
    write_report_file(args, printed, run.markdown, done, replace=True)


def view_text(view: Mapping[str, Any]) -> str:
    """Return the link view's text form: one line per document, then the store's problems."""
    lines = []
    for row in view["documents"]:
        counts = row["counts"]
        title = "(no document)" if row["document"] is None else visible(row["document"])
        requirements = counts["requirements"]
        lines.append(
            f"{title} ({visible(row['stem'])}): {requirements} requirement{'' if requirements == 1 else 's'}, "
            f"{counts['linked']} linked in the model; {counts['approved']} approved, {counts['proposed']} proposed, "
            f"{counts['unclear']} unclear"
        )
    if not view["documents"]:
        lines.append("No requirements in the model.")
    problems = view["problems"]
    lines.append(f"Problems: {len(problems)}" if problems else "Problems: none")
    lines.extend(f"- {visible(problem)}" for problem in problems)
    return "\n".join(lines) + "\n"


def _refuse_links_usage(args: argparse.Namespace) -> None:
    """``links``' usage refusal, before the pin: an ``apply`` flag given to ``view`` is ``Error:`` and exit 1."""
    if args.action == "apply":
        return
    given = {
        "--dry-run": args.dry_run,
        "--expect-plan": args.expect_plan is not None,
        "--report": args.report is not None,
    }
    flag = next((flag for flag, present in given.items() if present), None)
    if flag is not None:
        print(f"Error: {flag} applies only to 'links apply'.", file=sys.stderr)
        sys.exit(1)
