"""Apply's report in two forms.

``trace_apply.render_report`` (stdout, a ``--report`` PATH not ending in ``.md``) and
``trace_apply.render_report_markdown`` (a PATH ending in ``.md``: the report document with tables) are
spelled from one list of facts, ``_report_parts``. These tests hold that from the outside: every section
the text form prints has its table in the Markdown, one row per printed entry, naming the same
requirement; the counts of the Markdown's *Result* table are the ``Summary:`` line's. The text form keeps
its bytes. The command line's ``--report`` is ``test_requirement_links_apply.py``'s and ``test_cli_links.py``'s.

What it does not reach: a Markdown renderer (the tests read the escaped text back; the
extension's tab renders the file with VS Code's own renderer), and the panel, whose parsers read
stdout, never this file.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from link_store_support import OUTSIDE, PLANT, approval, imported_project, write_store
from swcraft_tools import trace_apply
from swcraft_tools.project import SwcraftProject
from swcraft_tools.trace_apply import render_report, render_report_markdown, run_links_apply, run_time_text
from test_import_report_markdown import _literal
from trace_models import CTL, OUT, STEP, TOP, ApplyProject, apply_model

#: The run's time in these tests: a fixed local time one hour east of UTC.
NOW = datetime(2026, 11, 9, 13, 6, 41, tzinfo=timezone(timedelta(hours=1)))
WHEN = "2026-11-09 13:06 (UTC+01:00)"

#: The text form's section title and the Markdown form's, for a dry run and for an applied run.
SECTIONS = {
    "Links to write": ("Links to write", "Links written"),
    "Links to confirm": ("Links to confirm", "Links confirmed"),
    "Already done": ("Already done", "Already done"),
    "Stale": ("Stale (skipped)", "Stale (skipped)"),
    "Allocated levels raised": ("Allocated levels raised", "Allocated levels raised"),
    "Links not written (edit by hand)": ("Not written (edit by hand)", "Not written (edit by hand)"),
}


class _FixedClock(datetime):
    """``datetime.now()`` answering *NOW*: what the default clock converts, in :class:`TestTheRunsClock`."""

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return NOW


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run's clock, fixed at the seam.

    The CLI's run reads it, and the tests compare its file with a run's own. The seam returns *NOW* as it is, so no case
    depends on the host's time zone."""
    monkeypatch.setattr(trace_apply, "_clock", lambda: NOW)


@pytest.fixture
def project(tmp_path: Path) -> ApplyProject:
    """A project whose approvals write one port link and confirm one."""
    project = ApplyProject(tmp_path, apply_model())
    project.write(project.approve({"SR-1": CTL, "SR-2": OUT}))
    return project


def _stale(project: ApplyProject) -> ApplyProject:
    project.write(project.approve({"SR-2": TOP}))
    (project.root / "requirements" / "SR-2.yaml").unlink()
    return project


def _done(project: ApplyProject) -> ApplyProject:
    project.run()
    return project


def _rich(tmp_path: Path) -> ApplyProject:
    """Every section an approval reaches at once.

    A write, a confirm, one already done, one stale, a raised level, one not written."""
    model = apply_model()
    model.get("requirements/SR-2.yaml")["asil"] = "C"
    model.requirement("SR-4", "Step", "The step shall run")
    model.requirement("SR-5", "Lamp log", "The lamp state shall be kept")
    project = ApplyProject(tmp_path, model)
    project.edit("swc/app/Ctl.yaml", lambda d: d["runnables"][0].update(satisfies=["SR-4@1"]))
    project.write(project.approve({"SR-1": CTL, "SR-2": OUT, "SR-3": TOP, "SR-4": STEP, "SR-5": OUT}))
    # After the approvals: SR-5 changes (stale), and Top's list becomes a flow list over several lines, a form
    # Apply does not edit (SR-3 on Top not written).
    project.edit("requirements/SR-5.yaml", lambda d: d.update(description="The lamp state shall be logged"))
    (project.root / "hardware" / "Top.yaml").write_text(
        "kind: processor\nname: Top\ndescription: the top processor\nsatisfies: [\n  SR-9@1]\n",
        encoding="utf-8",
        newline="\n",
    )
    return project


#: The Markdown *Result* table's labels, dry run and applied, by the count the ``Summary:`` line names.
RESULT_COUNTS = {
    "Links to write": "written",
    "Links written": "written",
    "Links to confirm": "confirmed",
    "Links confirmed": "confirmed",
    "Already done": "already done",
    "Stale (skipped)": "stale",
    "Not written (edit by hand)": "not written",
    "Files to change": "files",
    "Files changed": "files",
}


def _text_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.endswith(":") and not line.startswith(" ") and line[:-1] in SECTIONS:
            current = sections.setdefault(line[:-1], [])
        elif line.startswith("  ") and current is not None:
            current.append(line[2:])
        elif line == "":
            current = None
    return sections


def _cells(line: str) -> list[str]:
    return [_literal(cell.strip()) for cell in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def _markdown_tables(markdown: str) -> dict[str, list[list[str]]]:
    """Each ``##`` section's table: its header row first, then its rows, every cell made literal again."""
    tables: dict[str, list[list[str]]] = {}
    current: list[list[str]] | None = None
    for line in markdown.splitlines():
        if line.startswith("## "):
            current = tables.setdefault(line[3:], [])
        elif line.startswith("| ") and current is not None and not line.startswith("| ---"):
            current.append(_cells(line))
    return tables


# ---------------------------------------------------------------------------
# The two forms
# ---------------------------------------------------------------------------


class TestTheTwoFormsCarryTheSameFacts:
    @pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "applied"])
    @pytest.mark.parametrize("shape", ["every-kind", "stale", "nothing-to-do", "rich"])
    def test_every_printed_entry_has_its_row(
        self, project: ApplyProject, tmp_path: Path, shape: str, dry_run: bool
    ) -> None:
        if shape == "stale":
            _stale(project)
        elif shape == "nothing-to-do":
            _done(project)
        elif shape == "rich":
            project = _rich(tmp_path / "rich")
        plan = project.plan()
        text_sections = _text_sections(render_report(plan, dry_run=dry_run))
        tables = _markdown_tables(render_report_markdown(plan, dry_run=dry_run, now=NOW))
        shown = {SECTIONS[title][0 if dry_run else 1] for title in text_sections}
        assert set(tables) == {"Result"} | shown
        for title, entries in text_sections.items():
            rows = tables[SECTIONS[title][0 if dry_run else 1]][1:]
            assert len(rows) == len(entries), title
            for entry, row in zip(entries, rows, strict=True):
                # the requirement (or, for a raised level, the component) the printed entry names
                assert row[1 if title != "Allocated levels raised" else 0] in entry, (title, entry, row)

    @pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "applied"])
    def test_the_result_table_holds_the_summary_lines_counts(self, tmp_path: Path, dry_run: bool) -> None:
        """Every row is the Summary: line's count; a count the table leaves out is zero."""
        plan = _rich(tmp_path).plan()
        summary = re.search(r"^Summary: (.*)$", render_report(plan, dry_run=dry_run), re.M)
        assert summary is not None
        counts = {name: int(count) for count, name in re.findall(r"(\d+) ([a-z ]+?)(?:,|;|$)", summary.group(1))}
        result = _markdown_tables(render_report_markdown(plan, dry_run=dry_run, now=NOW))["Result"]
        shown = {RESULT_COUNTS[label]: int(count) for label, count in result[1:]}
        assert shown == {name: count for name, count in counts.items() if name in shown}
        assert all(count == 0 for name, count in counts.items() if name not in shown)
        assert len(shown) >= 5

    def test_the_run_hands_back_both_forms_of_one_plan(self, project: ApplyProject) -> None:
        run = project.run(dry_run=True, markdown=True)
        assert run.report == render_report(run.plan, dry_run=True)
        assert run.markdown == render_report_markdown(run.plan, dry_run=True, now=NOW)

    def test_the_run_reads_its_own_clock_unless_given_a_time(self, project: ApplyProject) -> None:
        later = NOW + timedelta(days=1)
        run = project.run(dry_run=True, now=later, markdown=True)
        assert run.markdown is not None
        assert "Preview made 2026-11-10 13:06 (UTC+01:00) — nothing was written." in run.markdown

    def test_without_the_markdown_form_neither_the_clock_nor_the_renderer_is_reached(
        self, project: ApplyProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("reached without the Markdown form asked for")

        monkeypatch.setattr(trace_apply, "_clock", refuse)
        monkeypatch.setattr(trace_apply, "render_report_markdown", refuse)
        run = project.run()
        assert run.markdown is None
        assert run.written


class TestTheRunsClock:
    """The default clock, the one thing the autouse seam replaces: the local time with its offset."""

    def test_the_default_clock_converts_to_the_local_offset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.undo()  # the real `_clock`, over a `datetime.now()` fixed at NOW
        monkeypatch.setattr(trace_apply, "datetime", _FixedClock)
        local = trace_apply._clock()
        assert local == NOW  # the same instant
        assert local.utcoffset() == NOW.astimezone().utcoffset()  # in the host's zone, whatever it is
        assert run_time_text(local) == run_time_text(NOW.astimezone())


class TestTheMarkdownForm:
    def test_the_preview(self, project: ApplyProject) -> None:
        plan = project.plan()
        markdown = render_report_markdown(plan, dry_run=True, now=NOW)
        lines = markdown.splitlines()
        assert lines[:3] == ["# Write links to the model", "", f"Preview made {WHEN} — nothing was written."]
        assert [line for line in lines if line.startswith("## ")] == [
            "## Result",
            "## Links to write",
            "## Links to confirm",
        ]
        tables = _markdown_tables(markdown)
        assert tables["Result"] == [
            ["Result", "Count"],
            ["Links to write", "1"],
            ["Links to confirm", "1"],
            ["Files to change", "1"],
        ]
        assert tables["Links to write"] == [
            ["Element (kind)", "Requirement", "Version"],
            ["pOut (port of SWC Ctl)", "SR-2", "1"],
        ]
        assert tables["Links to confirm"][1][:2] == ["Ctl (SWC)", "SR-1"]
        assert tables["Links to confirm"][1][2].startswith("1 → 2")
        assert lines[-1] == f"<small>Plan digest, for --expect-plan: {plan.digest}</small>"
        assert "Summary:" not in markdown and "No change." not in markdown
        assert markdown.endswith("\n") and not markdown.endswith("\n\n")

    def test_the_applied_run_in_its_own_words(self, project: ApplyProject) -> None:
        markdown = render_report_markdown(project.plan(), dry_run=False, now=NOW)
        assert f"\nApplied {WHEN}.\n" in markdown and "Preview" not in markdown
        assert [line for line in markdown.splitlines() if line.startswith("## ")] == [
            "## Result",
            "## Links written",
            "## Links confirmed",
        ]
        labels = [row[0] for row in _markdown_tables(markdown)["Result"][1:]]
        assert labels == ["Links written", "Links confirmed", "Files changed"]

    def test_each_reasoned_section_and_the_raised_levels(self, tmp_path: Path) -> None:
        tables = _markdown_tables(render_report_markdown(_rich(tmp_path).plan(), dry_run=True, now=NOW))
        assert tables["Stale (skipped)"] == [
            ["Element (kind)", "Requirement", "Reason"],
            [
                "pOut (port of SWC Ctl)",
                "SR-5",
                "SR-5 changed since you approved it (same version); approve it again",
            ],
        ]
        assert tables["Not written (edit by hand)"] == [
            ["Element (kind)", "Requirement", "Reason"],
            [
                "Top (Processor)",
                "SR-3",
                "its satisfies list is a flow list over several lines, a form Apply does not edit; add SR-3@1 by hand",
            ],
        ]
        assert tables["Allocated levels raised"] == [
            ["Component", "Allocated level before", "After", "Declared"],
            ["Ctl", "QM", "C", "—"],
        ]

    def test_already_done_and_no_change(self, project: ApplyProject) -> None:
        markdown = render_report_markdown(_done(project).plan(), dry_run=False, now=NOW)
        assert "\nNo change.\n" in markdown
        assert [line for line in markdown.splitlines() if line.startswith("## ")] == ["## Result", "## Already done"]
        assert _markdown_tables(markdown)["Already done"][0] == ["Element (kind)", "Requirement", "Reason"]

    def test_a_declared_level_is_named(self, tmp_path: Path) -> None:
        model = apply_model()
        model.get("requirements/SR-1.yaml")["asil"] = "B"
        model.get("requirements/SR-2.yaml")["asil"] = "D"
        model.get("swc/app/Ctl.yaml")["asil"] = "C"
        project = ApplyProject(tmp_path, model)
        plan = project.plan(project.approve({"SR-2": OUT}))
        rows = _markdown_tables(render_report_markdown(plan, dry_run=True, now=NOW))["Allocated levels raised"]
        assert rows[1:] == [["Ctl", "B", "D", "C"]]

    def test_a_value_is_literal_markdown(self, tmp_path: Path) -> None:
        """A value taken from the model is literal Markdown, a table's ``|`` included.

        The odd identifier is put on the plan, not in the project: Windows refuses ``*`` and ``|`` in a file
        name, and a requirement's storage name is its identifier.
        """
        model = apply_model()
        model.requirement("R-ODD", "Odd", "An odd identifier")
        project = ApplyProject(tmp_path, model)
        plan = project.plan(project.approve({"R-ODD": TOP}))
        replace = trace_apply.dataclasses.replace
        plan = replace(plan, items=tuple(replace(item, requirement="*R|1*") for item in plan.items))
        markdown = render_report_markdown(plan, dry_run=True, now=NOW)
        assert "| Top (Processor) | \\*R\\|1\\* | 1 |" in markdown
        assert _markdown_tables(markdown)["Links to write"][1] == ["Top (Processor)", "*R|1*", "1"]

    @pytest.mark.parametrize(
        ("now", "text"),
        [
            (NOW, WHEN),
            (datetime(2026, 1, 2, 3, 4, tzinfo=UTC), "2026-01-02 03:04 (UTC+00:00)"),
            (
                datetime(2026, 1, 2, 3, 4, tzinfo=timezone(-timedelta(hours=5, minutes=30))),
                "2026-01-02 03:04 (UTC-05:30)",
            ),
        ],
        ids=["east", "utc", "west"],
    )
    def test_the_time_is_local_with_its_offset(self, now: datetime, text: str) -> None:
        assert run_time_text(now) == text

    @pytest.mark.parametrize(
        ("member", "text"),
        [("REQ@2", "2"), ("REQ", "none"), ("REQ@x", "x"), (None, "none")],
        ids=["versioned", "bare", "malformed", "absent"],
    )
    def test_a_confirms_version_cell_names_the_suffix_never_the_identifier(self, member: str | None, text: str):
        # A confirm can replace a bare or a malformed member the element still holds; the text form prints it as
        # it stands, and the Version cell must not print the identifier as a version.
        assert trace_apply._version_text(member) == text

    def test_a_time_without_an_offset_is_refused(self) -> None:
        with pytest.raises(ValueError, match="UTC offset"):
            run_time_text(datetime(2026, 1, 2, 3, 4))  # noqa: DTZ001 - the naive time is the point

    def test_the_text_form_keeps_its_bytes(self, project: ApplyProject) -> None:
        # The text form, spelled out: the shared facts structure moves no byte of it.
        plan = project.plan()
        text = render_report(plan, dry_run=True)
        assert text.splitlines()[:4] == [
            "Write links to the model",
            "Dry run: nothing was written.",
            "Summary: 1 written, 1 confirmed, 0 rejected, 0 already done, 0 stale, 0 not written, 0 undecided; 1 files",
            f"Plan: {plan.digest}",
        ]
        assert "\n\nLinks to write:\n  " in text


class TestTheLinksWords:
    """``swcraft links apply``'s report: the facts in the words of writing approved links."""

    @pytest.fixture
    def linked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> SwcraftProject:
        project = imported_project(tmp_path / "links", monkeypatch, capsys)
        valve = {"kind": "swc", "owner": None, "name": "Valve"}
        write_store(project, PLANT, [approval(project, "PL-3", valve), approval(project, "PL-4", OUTSIDE)], [])
        return project

    def test_the_text_form(self, linked: SwcraftProject) -> None:
        run = run_links_apply(linked, dry_run=True)
        lines = run.report.splitlines()
        assert lines[:4] == [
            "Write links to the model",
            "Dry run: nothing was written.",
            "Summary: 1 written, 0 confirmed, 0 rejected, 0 already done, 1 stale, 0 not written, 0 undecided; 1 files",
            f"Plan: {run.plan.digest}",
        ]
        assert "  PL-4 on SWC 'Outside': an external stub is never linked; approve it again" in lines
        assert "search" not in run.report

    @pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "applied"])
    def test_the_markdown_form(self, linked: SwcraftProject, dry_run: bool) -> None:
        markdown = render_report_markdown(run_links_apply(linked, dry_run=True).plan, dry_run=dry_run, now=NOW)
        assert markdown.splitlines()[:3] == [
            "# Write links to the model",
            "",
            f"Preview made {WHEN} — nothing was written." if dry_run else f"Applied {WHEN}.",
        ]
        assert _markdown_tables(markdown)["Stale (skipped)"][1] == [
            "Outside (SWC)",
            "PL-4",
            "an external stub is never linked; approve it again",
        ]
        assert "search" not in markdown.lower()

    @pytest.mark.parametrize(
        ("dry_run", "labels"),
        [
            (True, [["Links to write", "1"], ["Stale (skipped)", "1"], ["Files to change", "1"]]),
            (False, [["Links written", "1"], ["Stale (skipped)", "1"], ["Files changed", "1"]]),
        ],
        ids=["dry-run", "applied"],
    )
    def test_the_result_table_lists_only_what_happens(
        self, linked: SwcraftProject, dry_run: bool, labels: list[list[str]]
    ) -> None:
        """Each form from its own run: the applied one from the run that wrote the link."""
        markdown = run_links_apply(linked, dry_run=dry_run, now=NOW, markdown=True).markdown
        assert markdown is not None
        assert _markdown_tables(markdown)["Result"] == [["Result", "Count"], *labels]

    def test_an_empty_plan_still_names_the_links_and_the_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = imported_project(tmp_path / "empty", monkeypatch, capsys)
        run = run_links_apply(project, dry_run=True)
        result = _markdown_tables(render_report_markdown(run.plan, dry_run=True, now=NOW))["Result"]
        assert result == [["Result", "Count"], ["Links to write", "0"], ["Files to change", "0"]]
        assert run.report.splitlines()[2] == (
            "Summary: 0 written, 0 confirmed, 0 rejected, 0 already done, 0 stale, 0 not written, 0 undecided; 0 files"
        )

    def test_the_json_form_is_its_own_kind(self, linked: SwcraftProject) -> None:
        document = run_links_apply(linked, dry_run=True).document
        assert (document["kind"], document["schemaVersion"]) == ("link-apply", 1)
        assert [entry["reason"] for entry in document["stale"]] == ["an external stub is never linked"]
