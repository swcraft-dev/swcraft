"""``swcraft experiment``: its parser and the allocation experiment."""

from __future__ import annotations

import argparse
import sys

from swcraft_tools.cli.messages import error_text
from swcraft_tools.cli.project_args import guard_project_flag, resolve_project
from swcraft_tools.cli.report_files import print_generated_report


def add_experiment_parser(subparsers: argparse._SubParsersAction) -> None:
    """The ``swcraft experiment`` parser: the kind, its configuration, the project and the format."""
    experiment_parser = subparsers.add_parser(
        "experiment",
        help="Run an experiment of one kind: 'allocation' (where can a component move, and what does it buy); it "
        "writes a report and nothing into the model",
    )
    experiment_parser.add_argument("kind", choices=["allocation"], metavar="KIND", help="'allocation' (CARMA)")
    experiment_parser.add_argument(
        "--config",
        default=None,
        metavar="FILE",
        help="Path to the experiment's configuration file (YAML); without it the kind runs with its defaults",
    )
    experiment_parser.add_argument(
        "--project",
        default=None,
        metavar="PATH",
        help="Path to swcraft.yaml manifest (required)",
    )
    experiment_parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: 'text' (default, the summary and the files written) or 'json' (the result document "
        "the run writes, on stdout)",
    )


def cmd_experiment(args: argparse.Namespace) -> None:
    """``swcraft experiment KIND [--config FILE]``: answer an experiment of one kind and write its report.

    The command writes, so a pin mismatch refuses. ``allocation`` refuses a model ``check-model``
    refuses (errors counted), an unreadable or refused configuration (``--config`` as given, relative
    to the current directory), an unknown name, a refused ``output``, and a solver failure, each one
    ``Error:`` line, exit 1, nothing written. Reports go under ``<dist_root>/experiments/<name>/`` or
    ``output``, never into the model.

    Exit 0 on a run, "no improvement" and "no free component" included. Argparse's usage errors exit 2,
    an unknown kind among them.
    """
    guard_project_flag(args, "experiment")
    project = resolve_project(args)
    from swcraft_tools import allocation  # noqa: PLC0415 -- start-up: allocation and the frame stay off the ARXML path

    try:
        run = allocation.run_allocation(project, args.config)
    except allocation.ConfigFileUnreadableError as exc:
        print(f"Error: {exc} ({args.config})", file=sys.stderr)
        sys.exit(1)
    except allocation.AllocationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 -- entry: a project that cannot be read is an Error: line and exit 1
        print(f"Error: {error_text(exc)}", file=sys.stderr)
        sys.exit(1)
    if args.format == "json":
        print(allocation.result_json(run.document), end="")
        return
    print(run.summary)
    print_generated_report(run.report_path)
    print(f"Generated result: {run.result_path}")
