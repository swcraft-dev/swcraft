"""``swcraft import``: its parser and the ARXML, component and requirements import handlers."""

from __future__ import annotations

import argparse
import dataclasses
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

from swcraft_tools.arxml_import import run_import
from swcraft_tools.cli.messages import error_text
from swcraft_tools.cli.project_args import (
    as_given_or_in_project,
    check_toolchain_pin_of,
    guard_project_flag,
    resolve_project,
)
from swcraft_tools.cli.report_files import (
    refuse_missing_report_directory,
    refuse_report_onto_input,
    wanted_markdown_report,
    write_report_file,
)
from swcraft_tools.component_exchange import ComponentImportConflictError, import_component
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers, require_project
from swcraft_tools.requirements_answers import BLOCK_KEY, AnswersRefused, check_answers, check_source_key, parse_draft
from swcraft_tools.requirements_import import (
    NO_DELIVERY_VERSION,
    NO_VERSION,
    DeliveryVersion,
    ImportPlan,
    apply_requirements_import,
    delivery_version,
    manifest_write,
    plan_requirements_import,
    raw_needs,
    render_questions,
    render_questions_markdown,
    render_refusal,
    render_refusal_markdown,
    render_report,
    render_report_markdown,
    summary,
    summary_example,
)
from swcraft_tools.requirements_interchange import (
    AnswersClash,
    InterchangeError,
    QuestionsOpen,
    SelectedNeeds,
    no_lone_surrogate,
    parse_needs_text,
    read_needs_text,
)
from swcraft_tools.requirements_sources import (
    AS_SOURCE,
    NEW_SOURCE,
    Placing,
    RequirementsLayer,
    SourceAnswer,
    SourceAnswerRefused,
    read_requirements_layer,
)
from swcraft_tools.requirements_survey import document_json, survey
from swcraft_tools.yaml_text_edit import FormRefused


def cmd_import(args: argparse.Namespace) -> None:
    """Import an external architecture export into a SWCraft project.

    ``model``: bulk import into a fresh project. Exits non-zero when nothing was imported (skips alone
    are expected and reported, not a failure) or on any import error. A ``--report`` whose directory is missing
    is refused before the pin, one onto a file the run reads after it (:func:`refuse_report_onto_input`), both
    before the import. ``component`` and
    ``requirements`` are dispatched to their own handlers.
    """
    if args.format == "component":
        cmd_import_component(args)
        return
    if args.format == "requirements":
        cmd_import_requirements(args)
        return

    guard_project_flag(args, "import model")
    _refuse_requirements_flags(args)
    if args.update:
        print(
            "Error: --update applies only to 'import component'.",
            file=sys.stderr,
        )
        sys.exit(1)
    if args.replace_access_lists:
        print(
            "Error: --replace-access-lists applies only to 'import component'.",
            file=sys.stderr,
        )
        sys.exit(1)
    if not args.source:
        print(
            "Error: --source is required.  Run: swcraft import model --source FILE --project PATH",
            file=sys.stderr,
        )
        sys.exit(1)
    refuse_missing_report_directory(args)
    # After the usage refusals, so those are decided whatever the project.
    check_toolchain_pin_of(args.project, args.command)
    _refuse_model_report_onto_input(args)

    packages: list[str] | None = None
    if args.packages:
        packages = [p.strip() for p in args.packages.split(",") if p.strip()]

    try:
        report = run_import(
            source=args.source,
            project_manifest=args.project,
            packages=packages,
            dry_run=args.dry_run,
            force=args.force,
        )
    except Exception as exc:  # noqa: BLE001 -- entry: a failed import is an Error: line and exit 1
        print(f"Error: {error_text(exc)}", file=sys.stderr)
        sys.exit(1)

    report.source = as_given_or_in_project(require_project(args.project), args.source)
    text = report.render(verbose=args.verbose)
    print(text)
    write_report_file(args, text, None, _import_done(args), replace=True)

    if report.total_imported == 0:
        sys.exit(1)


#: The exit status of the one refusal ``--update`` resolves: the component's own divergence is the only
#: conflict. Every other refusal exits 1. The extension's copy is held equal by a test.
UPDATE_RESOLVES_EXIT = 3

#: The exit status of ``import requirements`` refused by a question its answers leave open, a clash of two answered
#: fields included, so a client offers the questions without reading the refusal's text.
QUESTIONS_OPEN_EXIT = 3

#: The exit status of ``import requirements`` refused because its plan moved since the dry run ``--expect-plan``
#: names.
PLAN_MOVED_EXIT = 4

#: The refusal of an applied run whose plan differs from the one ``--expect-plan`` names.
PLAN_MOVED = "the file, the answers or the model changed since the dry run; run it again"

#: The opening of every refusal of the draft ``--answers-on-stdin`` carries.
DRAFT_REFUSED = "the answers on stdin cannot be used"


def _import_done(args: argparse.Namespace) -> str:
    """Return what an import run that got as far as its report did: the opening of its report's ``Error:`` lines."""
    return "the dry run completed" if args.dry_run else "the import was applied"


def cmd_import_component(args: argparse.Namespace) -> None:
    """Import one component-scoped ARXML export into an existing project (``swcraft import component``).

    Exit 1 on any import error: a malformed input, a lossy skip touching the component, an ambiguous
    target, or a conflict (a divergent shared definition always aborts; a divergent SWC unless
    ``--update``). Exit :data:`UPDATE_RESOLVES_EXIT` when the divergent SWC is the only conflict, so a
    caller can offer the update without parsing stderr. A no-op re-import exits 0; argparse's usage
    error is 2.

    The ``--report`` directory is checked first, and after the pin a ``--report`` onto a file the run reads
    (:func:`refuse_report_onto_input`). A rendering or report write that fails after the
    import exits 1 with an ``Error:`` line saying the import was applied, never a traceback.
    """
    guard_project_flag(args, "import component")
    _refuse_requirements_flags(args)
    if not args.source:
        print(
            "Error: --source is required.  Run: swcraft import component --source FILE --project PATH",
            file=sys.stderr,
        )
        sys.exit(1)
    if args.packages or args.force:
        print(
            "Error: --packages/--force apply only to 'import model'.",
            file=sys.stderr,
        )
        sys.exit(1)
    if args.verbose:
        print(
            "Error: --verbose applies only to 'import model'.",
            file=sys.stderr,
        )
        sys.exit(1)
    # Without `--update` it would be silently ignored; refused before the project is read.
    if args.replace_access_lists and not args.update:
        print(
            "Error: --replace-access-lists applies only with --update.",
            file=sys.stderr,
        )
        sys.exit(1)

    refuse_missing_report_directory(args)

    project = resolve_project(args)
    refuse_report_onto_input(args, project, "import component", inputs=(("--source", args.source),))
    try:
        report = import_component(
            source=args.source,
            model_root=project.resolved_model_root,
            update=args.update,
            dry_run=args.dry_run,
            replace_access_lists=args.replace_access_lists,
            arxml_version=project.resolved_arxml_version,
        )
    except Exception as exc:  # noqa: BLE001 -- entry: a failed import is an Error: line and its exit status
        print(f"Error: {error_text(exc)}", file=sys.stderr)
        resolves = isinstance(exc, ComponentImportConflictError) and exc.update_resolves
        sys.exit(UPDATE_RESOLVES_EXIT if resolves else 1)

    # The import has committed: nothing below may turn the exit into 1 without saying so.
    report.source = as_given_or_in_project(project, args.source)
    try:
        text = report.render()
        markdown = wanted_markdown_report(args, report.render_markdown)
    except Exception as exc:  # noqa: BLE001 -- entry: a report that cannot be rendered after the import is an Error: line and exit 1
        print(f"Error: {_import_done(args)}, but its report could not be rendered ({exc}).", file=sys.stderr)
        sys.exit(1)
    print(text)
    write_report_file(args, text, markdown, _import_done(args), replace=True)


def _refuse_model_report_onto_input(args: argparse.Namespace) -> None:
    """``import model``'s :func:`refuse_report_onto_input`, silent on a manifest it cannot read.

    The import's own read then reports that manifest in its own words.
    """
    if not args.report:
        return
    try:
        project = require_project(args.project)
    except Exception:  # noqa: BLE001 -- deferred: run_import reports a project it cannot load
        return
    refuse_report_onto_input(args, project, "import model", inputs=(("--source", args.source),))


#: The `import` flags only `requirements` reads, refused by name by `model` and `component`.
_ONLY_FOR_IMPORT_REQUIREMENTS = (
    ("baseline", "--baseline"),
    ("questions", "--questions"),
    ("answers_on_stdin", "--answers-on-stdin"),
    ("summary", "--summary"),
    ("expect_plan", "--expect-plan"),
    ("as_source", AS_SOURCE),
    ("new_source", NEW_SOURCE),
)

#: The refusal of the retired `--mapping`, in every form of `import`: still declared, so it is refused by name.
MAPPING_GONE = (
    f"--mapping is gone: SWCraft asks once and keeps the answers in swcraft.yaml under {BLOCK_KEY}; run without it."
)


def _refuse_mapping(args: argparse.Namespace) -> None:
    """Refuse the retired ``--mapping`` by name, above the pin; a blank value is still the flag."""
    if args.mapping is not None:
        print(f"Error: {MAPPING_GONE}", file=sys.stderr)
        sys.exit(1)


def _refuse_requirements_flags(args: argparse.Namespace) -> None:
    """Refuse ``--mapping`` and the flags only ``import requirements`` reads, above the pin.

    Tested against ``None`` and ``False``: a blank value is still the wrong form's flag.
    """
    _refuse_mapping(args)
    for attribute, flag in _ONLY_FOR_IMPORT_REQUIREMENTS:
        if getattr(args, attribute) not in (None, False):
            print(f"Error: {flag} applies only to 'import requirements'.", file=sys.stderr)
            sys.exit(1)


#: The `import` flags `requirements` refuses by name, each with the form it belongs to.
_NOT_FOR_IMPORT_REQUIREMENTS = (
    ("packages", "--packages", "import model"),
    ("force", "--force", "import model"),
    ("verbose", "--verbose", "import model"),
    ("update", "--update", "import component"),
    ("replace_access_lists", "--replace-access-lists", "import component"),
)


#: The flags a survey (``--questions``) refuses by name: it writes nothing and records no delivery.
_NOT_WITH_QUESTIONS = (
    ("dry_run", "--dry-run"),
    ("report", "--report"),
    ("baseline", "--baseline"),
    ("summary", "--summary"),
    ("expect_plan", "--expect-plan"),
)


def cmd_import_requirements(args: argparse.Namespace) -> None:
    """Import one requirements interchange file into an existing project (``swcraft import requirements``).

    Usage refusals come before the pin (missing ``--source``, the retired ``--mapping``, a sibling's flag, a flag
    ``--questions`` refuses, ``--summary`` without ``--dry-run`` or beside ``--report``, ``--expect-plan`` beside
    ``--dry-run``, a blank or lone-surrogate ``--baseline``, both source answers or one the name check refuses, a
    missing ``--report`` directory). A pin mismatch refuses, ``--dry-run`` and ``--questions`` included. Then, in order:
    a ``--report`` onto a file the run reads is refused, the stored answers (``swcraft.yaml``'s ``requirements_import``)
    are judged, a draft on stdin is read (``--answers-on-stdin``), the file is read, and, when the block holds a source,
    the model's requirements layer, once: which ids each source holds in it place the file, with ``--as-source`` or
    ``--new-source`` (an answer that cannot place it refuses), and the plan is computed from the same read;
    ``--questions`` prints the survey and stops. Otherwise the source is read through the answers in effect (an open
    question or a clash prints the questions report, a refusal once the answers are in effect the refusal and the key
    table, each before its ``Error:`` line and written to ``--report`` after it), the delivery version is decided
    (``--baseline``, else the file's ``current_version``, else refused, but by ``--summary``), the plan is computed with
    the manifest the answers are stored in when they change; ``--summary`` prints the summary and stops; an
    ``--expect-plan`` other than the plan's digest refuses; the report is rendered, the plan (the manifest included)
    applied unless ``--dry-run``, and only then is the report printed: never ahead of a rolled-back apply, never
    rendered after a committed one.

    Exit 0 on an applied, a dry, a summary or a survey run, :data:`QUESTIONS_OPEN_EXIT` on an open question or a
    clash, :data:`PLAN_MOVED_EXIT` on a moved plan, 1 on any other refusal. Runs no ``check-model`` and writes no
    audit record.
    """
    _refuse_requirements_usage(args)
    project = resolve_project(args)
    refuse_report_onto_input(args, project, "import requirements", inputs=(("--source", args.source),))
    answers = project.requirements_import
    try:
        check_answers(answers)
    except AnswersRefused as exc:
        _refuse_answers(f"{Path(args.project).name}: the stored answers cannot be used", exc)
    draft = _read_draft() if args.answers_on_stdin else None
    try:
        text = read_needs_text(Path(args.source))
    except InterchangeError as exc:
        _refuse_the_needs(args, exc)
    layer = _requirements_layer(project.resolved_model_root, answers)
    placing = Placing({} if layer is None else layer.by_source(), _source_answer(args))
    if args.questions:
        del layer  # The survey needs the ids alone: the requirements are not held while the file is surveyed.
        _print_survey(args, text, answers, draft, placing)
        return
    selected = _read_the_needs(args, text, answers, draft, placing)
    baseline = delivery_version(selected, args.baseline)
    if baseline is None and not args.summary:
        print(f"Error: {args.source}: {NO_DELIVERY_VERSION}.", file=sys.stderr)
        sys.exit(1)
    raw = raw_needs(text) if args.summary else {}
    example = summary_example(raw, selected) if args.summary else None
    model = project.resolved_model_root if layer is None else layer
    plan = _plan(args, model, selected, baseline or NO_VERSION, example)
    plan = _with_the_answers(args, plan, answers, selected)
    if args.summary:
        document = summary(raw, plan, selected, stored=answers, file_name=Path(args.source).name)
        print(document_json(document), end="")
        return
    if args.expect_plan is not None and args.expect_plan != plan.digest:
        print(f"Error: {PLAN_MOVED}.", file=sys.stderr)
        sys.exit(PLAN_MOVED_EXIT)
    # Rendered before the apply, printed after: a render failure then refuses with nothing written.
    try:
        text = render_report(plan, dry_run=args.dry_run)
        markdown = wanted_markdown_report(args, lambda: render_report_markdown(plan, dry_run=args.dry_run))
    except Exception as exc:  # noqa: BLE001 -- entry: a report that cannot be rendered refuses before anything is written
        print(f"Error: the import's report cannot be rendered, so nothing was written ({exc}).", file=sys.stderr)
        sys.exit(1)
    if not args.dry_run:
        try:
            apply_requirements_import(plan)
        except Exception as exc:  # noqa: BLE001 -- entry: a failed apply is an Error: line, its rollback notes and exit 1
            print(f"Error: {error_text(exc)}", file=sys.stderr)
            # A path the rollback could not restore is only in a note; the user must be told.
            for note in getattr(exc, "__notes__", ()):
                print(note, file=sys.stderr)
            sys.exit(1)

    # The apply has committed: nothing below computes, the streams are UTF-8, and the write's
    # `OSError` is answered.

    print(text, end="")
    write_report_file(args, text, markdown, _import_done(args), replace=True)


def _plan(
    args: argparse.Namespace,
    model: str | RequirementsLayer,
    selected: SelectedNeeds,
    baseline: DeliveryVersion,
    example: str | None,
) -> ImportPlan:
    """The import's plan from the model root or its requirements layer already read, or the run refused, exit 1."""
    try:
        return plan_requirements_import(model, selected, baseline=baseline, example=example)
    except Exception as exc:  # noqa: BLE001 -- entry: an import that cannot be planned is an Error: line and exit 1
        print(f"Error: {error_text(exc)}", file=sys.stderr)
        sys.exit(1)


def _with_the_answers(
    args: argparse.Namespace, plan: ImportPlan, stored: RequirementsImportAnswers, selected: SelectedNeeds
) -> ImportPlan:
    """*plan* with the manifest the apply rewrites when the answers it stores change, or the run refused, exit 1."""
    manifest = Path(args.project)
    try:
        write = manifest_write(manifest, stored, selected, file_name=Path(args.source).name)
    except (FormRefused, OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror or exc if isinstance(exc, OSError) else exc
        print(f"Error: {manifest.name} cannot take the answers, so nothing was written ({reason}).", file=sys.stderr)
        sys.exit(1)
    return dataclasses.replace(plan, manifest=write)


def _refuse_requirements_usage(args: argparse.Namespace) -> None:
    """Refuse, above the pin, what ``import requirements`` cannot run with; exits 1."""
    guard_project_flag(args, "import requirements")
    if not args.source:
        print(
            "Error: --source is required.  Run: swcraft import requirements --source FILE --project PATH",
            file=sys.stderr,
        )
        sys.exit(1)
    _refuse_mapping(args)
    for attribute, flag, form in _NOT_FOR_IMPORT_REQUIREMENTS:
        if getattr(args, attribute):
            print(f"Error: {flag} applies only to '{form}'.", file=sys.stderr)
            sys.exit(1)
    if args.questions:
        for attribute, flag in _NOT_WITH_QUESTIONS:
            if getattr(args, attribute) not in (None, False):
                print(f"Error: {flag} cannot be combined with --questions, which writes nothing.", file=sys.stderr)
                sys.exit(1)
    _refuse_summary_usage(args)
    _refuse_source_answer_usage(args)
    if args.baseline is not None:
        if not args.baseline.strip():
            print("Error: --baseline must not be blank.", file=sys.stderr)
            sys.exit(1)
        # POSIX argv decodes an undecodable byte as a lone surrogate, which no output can carry.
        try:
            no_lone_surrogate(args.baseline)
        except ValueError as exc:
            print(f"Error: --baseline {exc}.", file=sys.stderr)
            sys.exit(1)
    refuse_missing_report_directory(args)


def _refuse_summary_usage(args: argparse.Namespace) -> None:
    """Refuse ``--summary`` without ``--dry-run`` or beside ``--report``, and ``--expect-plan`` beside ``--dry-run``."""
    if args.summary and not args.dry_run:
        print("Error: --summary applies only with --dry-run.", file=sys.stderr)
        sys.exit(1)
    if args.summary and args.report is not None:
        print("Error: --report cannot be combined with --summary, which prints one JSON object.", file=sys.stderr)
        sys.exit(1)
    if args.expect_plan is not None and args.dry_run:
        print("Error: --expect-plan cannot be combined with --dry-run, which writes nothing.", file=sys.stderr)
        sys.exit(1)


def _refuse_source_answer_usage(args: argparse.Namespace) -> None:
    """Refuse both source answers in one run, and a name the source key's check refuses."""
    if args.as_source is not None and args.new_source is not None:
        print(
            f"Error: {AS_SOURCE} cannot be combined with {NEW_SOURCE}; the file is one or the other.", file=sys.stderr
        )
        sys.exit(1)
    for flag, name in ((AS_SOURCE, args.as_source), (NEW_SOURCE, args.new_source)):
        problem = None if name is None else check_source_key(name)
        if problem is not None:
            print(f"Error: {flag}: {problem}.", file=sys.stderr)
            sys.exit(1)


def _source_answer(args: argparse.Namespace) -> SourceAnswer | None:
    """The run's answer to the source question, ``None`` when it was given none."""
    if args.as_source is not None:
        return SourceAnswer("new version", args.as_source)
    if args.new_source is not None:
        return SourceAnswer("new source", args.new_source)
    return None


def _refuse_source_answer(refusal: SourceAnswerRefused) -> NoReturn:
    print(f"Error: {refusal}.", file=sys.stderr)
    sys.exit(1)


def _refuse_answers(what: str, refusal: AnswersRefused) -> NoReturn:
    problems = "; ".join(str(problem) for problem in refusal.problems)
    print(f"Error: {what}: {problems}", file=sys.stderr)
    sys.exit(1)


def _read_draft() -> SourceAnswers:
    """The draft answers on stdin, read as bytes so a locale's encoding never decodes them; refused naming its path."""
    try:
        return parse_draft(sys.stdin.buffer.read())
    except AnswersRefused as exc:
        _refuse_answers(DRAFT_REFUSED, exc)


def _requirements_layer(model_root: str, answers: RequirementsImportAnswers) -> RequirementsLayer | None:
    """The model's requirements layer, read once for the placing and the plan; ``None`` for a block with no source.

    A block with no source places the file by no held id, so the layer is read by the plan alone, as before. A
    model that cannot be read is an ``Error:`` line and exit 1.
    """
    if not answers.sources:
        return None
    try:
        return read_requirements_layer(model_root)
    except Exception as exc:  # noqa: BLE001 -- entry: a model that cannot be read is an Error: line and exit 1
        print(f"Error: {error_text(exc)}", file=sys.stderr)
        sys.exit(1)


def _print_survey(
    args: argparse.Namespace,
    text: str,
    answers: RequirementsImportAnswers,
    draft: SourceAnswers | None,
    placing: Placing,
) -> None:
    """Print the survey of the file (``--questions``): one JSON object on stdout, or a refusal on stderr alone."""
    try:
        document = survey(text, answers, draft, file_name=Path(args.source).name, placing=placing)
    except AnswersRefused as exc:
        _refuse_answers(DRAFT_REFUSED, exc)
    except SourceAnswerRefused as exc:
        _refuse_source_answer(exc)
    except InterchangeError as exc:
        _refuse_the_needs(args, exc)
    print(document_json(document), end="")


def _read_the_needs(
    args: argparse.Namespace,
    text: str,
    answers: RequirementsImportAnswers,
    draft: SourceAnswers | None,
    placing: Placing,
) -> SelectedNeeds:
    """The needs of the file read through the answers in effect, or the run refused by its report and ``Error:``."""
    file_name = Path(args.source).name
    try:
        return parse_needs_text(text, answers, file_name=file_name, draft=draft, placing=placing)
    except AnswersRefused as exc:
        _refuse_answers(DRAFT_REFUSED, exc)
    except SourceAnswerRefused as exc:
        _refuse_source_answer(exc)
    except (QuestionsOpen, AnswersClash) as exc:
        refusal = exc
        document = survey(text, answers, draft, file_name=file_name, placing=placing)
        _refuse_with_report(
            args,
            refusal,
            lambda: render_questions(document, refusal),
            lambda: render_questions_markdown(document, refusal),
            QUESTIONS_OPEN_EXIT,
        )
    except InterchangeError as exc:
        _refuse_the_needs(args, exc)


def _refuse_the_needs(args: argparse.Namespace, refusal: InterchangeError) -> NoReturn:
    """Refuse the source: its ``Error:`` line, after the report when the refusal came once the answers were in effect.

    That report carries the refusal and every key of the needs with its fate. Exits 1.
    """
    # Keys are set only once the answers were in effect: a refusal of the envelope has no table.
    if refusal.keys is None:
        _refuse_with_report(args, refusal, None, None, 1)
    _refuse_with_report(args, refusal, lambda: render_refusal(refusal), lambda: render_refusal_markdown(refusal), 1)


def _refuse_with_report(
    args: argparse.Namespace,
    refusal: InterchangeError,
    render: Callable[[], str] | None,
    render_markdown: Callable[[], str] | None,
    status: int,
) -> NoReturn:
    """Print the refusal's report, then its ``Error:`` line, then write the report to ``--report``; exit *status*.

    A failed write still leaves the refusal's reason on stderr. A report that cannot be rendered is dropped: the
    ``Error:`` line is printed, then a ``Warning:`` line saying why no report was.
    """
    text: str | None = None
    markdown: str | None = None
    unrendered: Exception | None = None
    if render is not None and render_markdown is not None:
        try:
            text = render()
            markdown = wanted_markdown_report(args, render_markdown)
        except Exception as exc:  # noqa: BLE001 -- entry: the refusal is the Error: line below, with or without its report
            text = markdown = None
            unrendered = exc
    if text is not None:
        # Flushed, so the report precedes the Error: line on a shared console.
        print(text, end="", flush=True)
    print(f"Error: {args.source}: {refusal}", file=sys.stderr, flush=True)
    if unrendered is not None:
        print(
            f"Warning: the refusal's report cannot be rendered, so none was printed or written ({unrendered}).",
            file=sys.stderr,
        )
    if text is not None:
        write_report_file(args, text, markdown, "the import was refused", replace=True)
    sys.exit(status)


def add_import_parser(subparsers: argparse._SubParsersAction) -> None:
    """Declare ``swcraft import``: the source format, the source file, the project and each format's options."""
    import_parser = subparsers.add_parser(
        "import",
        help="Import an external architecture export into a SWCraft project "
        "(model: bulk into a fresh project; component: safe merge into an existing one; "
        "requirements: one requirements interchange file into an existing one)",
    )
    import_parser.add_argument(
        "format",
        choices=["model", "component", "requirements"],
        metavar="FORMAT",
        help="Source format: 'model' (whole-export bulk import, fresh project only), "
        "'component' (one component-scoped ARXML export, existing project) "
        "or 'requirements' (one requirements interchange file, existing project)",
    )
    import_parser.add_argument(
        "--source",
        default=None,
        metavar="FILE",
        help="Path to the ARXML export file, or for 'requirements' the requirements interchange file (required)",
    )
    import_parser.add_argument(
        "--project",
        default=None,
        metavar="PATH",
        help="Path to swcraft.yaml manifest of the target project (required; "
        "must be fresh for 'model', may be non-empty for 'component' and 'requirements')",
    )
    import_parser.add_argument(
        "--packages",
        default=None,
        metavar="P1,P2,...",
        help="model only: comma-separated package selection (dependency closure "
        "applied automatically); default imports the whole export",
    )
    import_parser.add_argument(
        "--report",
        default=None,
        metavar="PATH",
        help="Also write the human-readable import report to this file (model, component and requirements alike); "
        "for component and requirements a PATH ending in .md gets the report as Markdown, any other PATH the text "
        "printed; model always writes the text",
    )
    import_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute and print the report without writing any files (model, component and requirements alike)",
    )
    import_parser.add_argument(
        "--force",
        action="store_true",
        help="model only: allow importing into a non-empty project model (no merge protection)",
    )
    import_parser.add_argument(
        "--verbose",
        action="store_true",
        help="model only: list every skipped element under its reason; by default the report "
        "prints one line per reason with its count",
    )
    import_parser.add_argument(
        "--update",
        action="store_true",
        help="component only: explicitly replace the target's own divergent definition of "
        "the imported SWC (only that one file; a semantic diff preview is included in the "
        "report). Never affects a divergent shared interface/data type — that always aborts. "
        "Without it, an import whose only conflict is that divergent component exits with status 3 "
        "instead of 1, so a script can tell the refusal this option resolves from every other.",
    )
    import_parser.add_argument(
        "--replace-access-lists",
        action="store_true",
        help="component only, with --update: also take the source export's runnable read/write/call "
        "lists, even though the export does not say whether it can express them. Without this the "
        "component's existing lists are kept and the report says so.",
    )
    # Retired: declared without help so it is refused by name, never by argparse's usage error.
    import_parser.add_argument("--mapping", default=None, help=argparse.SUPPRESS)
    import_parser.add_argument(
        "--questions",
        action="store_true",
        help="requirements only: print what the import asks about the file, as one JSON object -- its types, "
        "fields and values, the answers swcraft.yaml holds and the questions they leave open; writes nothing",
    )
    # A form's channel: a draft of one source's answers as JSON, merged over the stored ones for this run.
    import_parser.add_argument("--answers-on-stdin", action="store_true", help=argparse.SUPPRESS)
    # A form's channel: with --dry-run, the summary the form shows before the import, as one JSON object.
    import_parser.add_argument("--summary", action="store_true", help=argparse.SUPPRESS)
    import_parser.add_argument(
        "--expect-plan",
        default=None,
        metavar="DIGEST",
        help="requirements only: refuse, writing nothing and exiting with status 4, when the plan differs from the "
        "one a dry run printed on its Plan: line (the file, the answers or the model changed since)",
    )
    import_parser.add_argument(
        AS_SOURCE,
        default=None,
        metavar="NAME",
        help="requirements only: the file is a new version of the known source NAME (a key under "
        "requirements_import.sources in swcraft.yaml): what it no longer holds is removed from that source. Answers "
        "the question an import asks when it cannot tell which source a file is; refused when no source is named NAME",
    )
    import_parser.add_argument(
        NEW_SOURCE,
        default=None,
        metavar="NAME",
        help="requirements only: the file is another file with other requirements, imported as the new source NAME, "
        "whose questions are then asked as for a first import; refused when NAME is taken",
    )
    import_parser.add_argument(
        "--baseline",
        default=None,
        metavar="TEXT",
        help="requirements only: the version of this requirements delivery (the team's baseline or "
        "commit), recorded on every requirement it holds; it wins over the file's own version. "
        "Without it, the file's version is used, and a file with none is refused",
    )
