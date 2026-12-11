"""The workstation installer's console: step labels, progress lines, the log, ``main`` and the real archive.

One ``artifact``-marked class installs the real archive into a ``tmp_path`` home
(:class:`TestTheRealArchiveInstalls`); it is evidence about the platform the suite runs on alone.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from build_artifacts_support import ARTIFACTS, RUNTIME
from repo_paths import REPO_ROOT
from toolchain_install import install_workstation_archive, installed_executable, require_wheelhouse
from workstation_install_support import (
    COMPANION_MEMBERS,
    FULL_LINUX_MEMBERS,
    FULL_WINDOWS_MEMBERS,
    INSTALL,
    LINUX_MEMBERS,
    MEMBERS_WITH_COMPANIONS,
    POSIX_ARCHIVE,
    POSIX_CODE,
    POSIX_HOME,
    POSIX_PYTHON,
    PREPARED,
    PYTHON_MEMBER,
    SCRIPT_PATH,
    VERSION,
    WIN_ARCHIVE,
    WIN_CODE,
    WIN_HOME,
    Journal,
    posix_home,
    posix_plan,
    small_archive,
    which_of,
    windows_plan,
)

#: The ``pip`` step's progress label: what it installs by name.
_PIP_LABEL = f"installing {INSTALL.REQUIREMENT}, {INSTALL.GENERATOR_REQUIREMENT} and their dependencies"


# ---------------------------------------------------------------------------
# The progress lines: `Progress` and `step_label`
# ---------------------------------------------------------------------------


class Console:
    """The reporter's ``console`` seam as one string, so a line is asserted exactly as a reader sees it."""

    def __init__(self) -> None:
        self.parts: list[str] = []

    def __call__(self, text: str, end: str = "\n") -> None:
        self.parts.append(text + end)

    @property
    def text(self) -> str:
        return "".join(self.parts)

    @property
    def lines(self) -> list[str]:
        return self.text.splitlines()


def _clock(*readings: float):
    """A ``clock`` seam answering *readings* in order -- a step reads it once at its start and once at its end."""
    values = iter(readings)
    return lambda: next(values)


def _stepwise_clock(count: int):
    """Step *i* (1-based) starts at ``100 * i`` and takes exactly *i* seconds."""
    return _clock(*[reading for i in range(1, count + 1) for reading in (100.0 * i, 100.0 * i + i)])


#: A whole install plan per platform -- every kind an install emits: the carried Python, Node.js,
#: two companions, an older version removed and the bootstrap copy removed last.
_EVERY_INSTALL_KIND = {
    "check-platform",
    "runtime",
    "venv",
    "pip",
    "node",
    "link",
    "path",
    "vsix-companion",
    "vsix",
    "remove",
    "bootstrap-remove",
}


def _full_posix_plan(**rest):
    return posix_plan(installed=("0.6.0",), members=FULL_LINUX_MEMBERS + COMPANION_MEMBERS, **rest)


def _full_windows_plan(**rest):
    return windows_plan(installed=("0.6.0",), members=FULL_WINDOWS_MEMBERS + COMPANION_MEMBERS, **rest)


class TestTheStepLabels:
    """:func:`install.step_label` -- one fixed phrase per kind, plus the object it names."""

    def test_every_kind_an_install_emits_is_labelled(self) -> None:
        for plan, platform in ((_full_posix_plan, "posix"), (_full_windows_plan, "nt")):
            steps = plan()
            assert {step.kind for step in steps} == _EVERY_INSTALL_KIND, "the fixture reaches every install kind"
            labels = [INSTALL.step_label(step, platform) for step in steps]
            home = (PurePosixPath if platform == "posix" else PureWindowsPath)(
                POSIX_HOME if platform == "posix" else WIN_HOME
            )
            assert labels == [
                "checking the wheels against this machine",
                "unpacking Python",
                "creating the Python environment",
                _PIP_LABEL,
                "unpacking Node.js",
                "placing node",
                f"pointing current at {VERSION}",
                "PATH entry" if platform == "posix" else "adding bin to PATH",
                "installing the editor extension redhat.vscode-xml",
                "installing the editor extension redhat.vscode-yaml",
                "installing the SWCraft editor extension",
                f"removing {home / 'versions' / '0.6.0'}",
                "removing the installer's temporary Python",
            ], platform

    def test_every_kind_the_uninstall_emits_is_labelled(self) -> None:
        for plan, platform, home in ((posix_plan, "posix", POSIX_HOME), (windows_plan, "nt", WIN_HOME)):
            labels = [INSTALL.step_label(step, platform) for step in plan("--uninstall")]
            assert labels == [
                f"removing {home}",
                "removing bin from PATH",
                "removing the SWCraft editor extension",
                "removing the installer's temporary Python",
            ], platform

    def test_the_runtime_label_is_decided_by_the_payload_member(self) -> None:
        archive = PurePosixPath(POSIX_ARCHIVE)
        python = INSTALL.Step("runtime", path=str(archive / INSTALL.PYTHON_PAYLOAD_MEMBER), target="/x/python")
        assert INSTALL.step_label(python, "posix") == "unpacking Python"
        for member in INSTALL.NODE_PAYLOAD_MEMBERS:
            for platform, root in (("posix", archive), ("nt", PureWindowsPath(WIN_ARCHIVE))):
                node = INSTALL.Step("runtime", path=str(root.joinpath(*member.split("/"))), target="node")
                assert INSTALL.step_label(node, platform) == "unpacking Node.js", (member, platform)

    def test_the_pip_label_names_what_is_installed_by_name(self) -> None:
        pip = next(step for step in posix_plan() if step.kind == "pip")
        assert pip.argv[-2:] == tuple(f"{name}=={VERSION}" for name in INSTALL.REQUIREMENTS), (
            "the label's objects are what pip is given"
        )
        assert INSTALL.step_label(pip, "posix") == "installing swcraft-agent, swcraft-specimens and their dependencies"

    def test_the_label_templates_are_ascii(self) -> None:
        """The label templates are ASCII, because the extension decodes a piped Windows console as UTF-8.

        Asserted on ASCII fixtures, so what is pinned is the fixed text: a label embedding a path or an id carries
        whatever that data holds.
        """
        for plan, platform in ((_full_posix_plan, "posix"), (_full_windows_plan, "nt")):
            steps = list(plan()) + list((posix_plan if platform == "posix" else windows_plan)("--uninstall"))
            console = Console()
            progress = INSTALL.Progress(len(steps), console=console, clock=lambda: 0.0)
            for index, step in enumerate(steps, 1):
                progress.start(index, INSTALL.step_label(step, platform))
                progress.finish(failed=index % 2 == 0, forward=lambda sentence: None)
            assert console.text.isascii(), platform
            assert "\u2026" not in console.text, "three ASCII dots, never an ellipsis"


class TestTheProgressLines:
    """:class:`install.Progress` inside :func:`install.execute_plan` -- one numbered line per step."""

    def test_a_full_plan_prints_one_line_per_step_with_exact_seconds(self) -> None:
        steps = _full_posix_plan()
        console = Console()
        progress = INSTALL.Progress(len(steps), console=console, clock=_stepwise_clock(len(steps)))
        journal = Journal()
        journal.execute(steps, "posix", progress=progress)
        total = len(steps)
        numbered = [line for line in console.lines if re.match(r"^\d+/\d+ ", line)]
        assert numbered == [
            f"{i}/{total} {INSTALL.step_label(step, 'posix')} ... done, {i} s" for i, step in enumerate(steps, 1)
        ]
        assert console.lines == numbered, "the console seam carries the progress lines and nothing else"

    def test_an_instant_step_prints_zero_seconds_and_seconds_are_whole(self) -> None:
        console = Console()
        progress = INSTALL.Progress(2, console=console, clock=_clock(5.0, 5.2, 10.0, 47.6))
        progress.start(1, "pointing current at 0.7.0")
        progress.finish(failed=False, forward=lambda sentence: None)
        progress.start(2, "installing swcraft-agent and its dependencies")
        progress.finish(failed=False, forward=lambda sentence: None)
        assert console.lines == [
            "1/2 pointing current at 0.7.0 ... done, 0 s",
            "2/2 installing swcraft-agent and its dependencies ... done, 38 s",
        ]

    def test_the_line_is_opened_before_the_step_runs(self) -> None:
        """A reader watching a long pip step sees which step it is: the start is printed, unterminated."""
        console = Console()
        seen: list[str] = []
        journal = Journal(codes=lambda argv: seen.append(console.text) or 0)
        steps = posix_plan("--no-path", found_code=None)
        journal.execute(steps, "posix", progress=INSTALL.Progress(len(steps), console=console, clock=lambda: 0.0))
        pip = [index for index, step in enumerate(steps, 1) if step.kind == "pip"][0]
        assert seen[-1].endswith(f"{pip}/{len(steps)} {_PIP_LABEL} ... ")

    def test_a_step_that_raises_closes_its_line_failed_and_the_exception_propagates(self) -> None:
        steps = posix_plan()
        console = Console()
        journal = Journal(codes=lambda argv: 1 if "pip" in argv else 0)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            journal.execute(
                steps, "posix", progress=INSTALL.Progress(len(steps), console=console, clock=_clock(0, 0, 1, 1, 3, 14))
            )
        pip = next(step for step in steps if step.kind == "pip")
        assert str(excinfo.value).startswith(f"`{' '.join(pip.argv)}` failed with exit code 1"), "unchanged"
        assert console.lines[-1] == f"3/{len(steps)} {_PIP_LABEL} ... failed, 11 s"
        assert len(console.lines) == 3, "no line is opened after the failing one"

    def test_a_sentence_prints_after_its_line_never_inside_it(self) -> None:
        """The sentence the step echoes is held until the line is closed, then handed to ``echo`` in order."""
        steps = posix_plan()
        order: list[str] = []
        journal = Journal()
        journal.echo = lambda line: order.append("echo:" + line)
        progress = INSTALL.Progress(
            len(steps), console=lambda text, end="\n": order.append("console:" + text + end), clock=lambda: 0.0
        )
        journal.execute(steps, "posix", progress=progress)
        path = [index for index, step in enumerate(steps) if step.kind == "path"][0]
        opened = order.index(f"console:{path + 1}/{len(steps)} PATH entry ... ")
        assert order[opened + 1] == "console:done, 0 s\n", "the line is closed first"
        assert order[opened + 2].startswith("echo:Add this to your shell profile"), "and the sentence follows it"

    def test_the_progress_echo_is_read_once_before_the_first_step(self) -> None:
        """A progress that rebinds ``echo`` in ``start`` still gets every sentence through the ``echo`` read first."""
        steps = posix_plan()
        rerouted: list[str] = []

        class _Rebinding(INSTALL.Progress):
            def start(self, index: int, label: str, spawns: bool = False) -> None:
                super().start(index, label, spawns=spawns)
                self.echo = rerouted.append

        journal = Journal()
        journal.execute(steps, "posix", progress=_Rebinding(len(steps), console=Console(), clock=lambda: 0.0))
        assert rerouted == [], "no sentence goes through an echo bound after the first start"
        assert any(line.startswith("Add this to your shell profile") for line in journal.echoed), journal.echoed

    def test_the_default_echo_prints_the_posix_path_sentence_once_after_the_closed_line(self, capsys) -> None:
        steps = posix_plan()
        journal = Journal()
        INSTALL.execute_plan(
            steps,
            "posix",
            seams=journal.seams(registry=None, echo=None, unpack=None, place=None),
        )
        lines = capsys.readouterr().out.splitlines()
        sentences = [index for index, line in enumerate(lines) if "Add this to your shell profile" in line]
        assert len(sentences) == 1, lines
        assert lines[sentences[0]].startswith("Add this to your shell profile"), "never inside a progress line"
        assert re.fullmatch(rf"\d+/{len(steps)} PATH entry \.\.\. done, \d+ s", lines[sentences[0] - 1]), lines

    def test_the_non_fatal_outcomes_end_done_with_their_unchanged_sentence(self) -> None:
        """No ``code``, a companion not installed and a ``remove`` left behind are ``done`` plus a sentence."""
        cases = (
            (Journal(), dict(found_code=None), "installing the SWCraft editor extension", "VS Code's `code` command"),
            (
                Journal(codes=lambda argv: 1 if "redhat.vscode-xml.vsix" in " ".join(argv) else 0),
                dict(members=MEMBERS_WITH_COMPANIONS),
                "installing the editor extension redhat.vscode-xml",
                "`redhat.vscode-xml` was not installed (`code` exited with code 1)",
            ),
            (
                Journal(locked="0.6.0"),
                dict(installed=("0.6.0",)),
                "removing /home/dev/.swcraft/versions/0.6.0",
                "/home/dev/.swcraft/versions/0.6.0 could not be removed",
            ),
        )
        for journal, plan_args, label, sentence in cases:
            steps = posix_plan("--no-path", **plan_args)
            console = Console()
            journal.execute(steps, "posix", progress=INSTALL.Progress(len(steps), console=console, clock=lambda: 0.0))
            index = [i for i, step in enumerate(steps, 1) if INSTALL.step_label(step, "posix") == label][0]
            assert f"{index}/{len(steps)} {label} ... done, 0 s" in console.lines, label
            assert [line for line in journal.echoed if line.startswith(sentence)], (label, journal.echoed)

    def test_a_console_inheriting_run_prints_the_start_whole_and_closes_with_its_own_line(self) -> None:
        """Under ``--verbose`` and ``--uninstall`` a subprocess writes to the console, so no line stays open."""
        steps = posix_plan("--uninstall")
        console = Console()
        journal = Journal()
        progress = INSTALL.Progress(
            len(steps), console=console, clock=_stepwise_clock(len(steps)), inherits_console=True
        )
        journal.execute(steps, "posix", progress=progress)
        assert all(part.endswith("\n") for part in console.parts), "every console write ends its line"
        assert console.lines == [
            "1/4 removing /home/dev/.swcraft ...",
            "1/4 done, 1 s",
            "2/4 removing bin from PATH ...",
            "2/4 done, 2 s",
            "3/4 removing the SWCraft editor extension ...",
            "3/4 done, 3 s",
            "4/4 removing the installer's temporary Python ...",
            "4/4 done, 4 s",
        ]

    def test_a_console_inheriting_failure_closes_with_failed(self) -> None:
        console = Console()
        progress = INSTALL.Progress(3, console=console, clock=_clock(0, 2), inherits_console=True)
        progress.start(2, "installing swcraft-agent and its dependencies", spawns=True)
        progress.finish(failed=True, forward=lambda sentence: None)
        assert console.lines == ["2/3 installing swcraft-agent and its dependencies ...", "2/3 failed, 2 s"]

    def test_a_floor_refusal_closes_the_first_companions_line_failed(self) -> None:
        """SWCraft's own floor is asked inside the first ``vsix-companion`` step."""
        steps = posix_plan(members=MEMBERS_WITH_COMPANIONS)
        journal = Journal()
        journal.floor = lambda step: "VS Code 1.108.0 is older than ^1.110.0 ..."
        console = Console()
        with pytest.raises(INSTALL.InstallError, match="1.108.0"):
            journal.execute(steps, "posix", progress=INSTALL.Progress(len(steps), console=console, clock=lambda: 0.0))
        first = [i for i, step in enumerate(steps, 1) if step.kind == "vsix-companion"][0]
        assert console.lines[-1] == (
            f"{first}/{len(steps)} installing the editor extension redhat.vscode-xml ... failed, 0 s"
        )

    def test_the_default_progress_counts_the_plan(self, capsys) -> None:
        """With no ``progress`` passed, ``N`` is the plan's length and the journal still sees every sentence."""
        steps = posix_plan()
        journal = Journal()
        journal.execute(steps, "posix")
        out = capsys.readouterr().out
        assert re.findall(r"^(\d+)/(\d+) ", out, flags=re.MULTILINE) == [
            (str(i), str(len(steps))) for i in range(1, len(steps) + 1)
        ]
        assert journal.kinds == ["stamp", "run", "run", "link", "echo", "run"], "the journal's order is unchanged"


# ---------------------------------------------------------------------------
# main(): the exit codes, and what --uninstall is allowed to touch
# ---------------------------------------------------------------------------


class _FlushFails(io.BytesIO):
    """A log handle whose ``flush`` raises ``OSError`` -- a full disk, a log removed mid-run."""

    def flush(self) -> None:
        raise OSError(28, "No space left on device")


#: The number of lines :func:`install._write_log_header` writes; a test double counts on it.
_HEADER_LINES = 5


class _WritesFailAfterHeader(io.BytesIO):
    """A log handle that takes the header and then raises on every write -- a disk that filled mid-run."""

    def write(self, data) -> int:
        if self.getvalue().count(b"\n") >= _HEADER_LINES:
            raise OSError(28, "No space left on device")
        return super().write(data)


class _LinkRaisesOSError(Journal):
    """A journal whose ``link`` raises a raw ``OSError`` -- a reason no seam turned into a sentence."""

    def link(self, path, target):
        raise OSError(30, "Read-only file system")


#: A credential the log must never hold, inside an index URL pip is handed.
_SECRET_INDEX = "https://u:secret@h/simple"

#: A progress line at the start of a console line (``i/N label ...``). A bare substring such as
#: ``"1/"`` is not one: a tmp path in the announcement can hold it.
_PROGRESS_LINE = re.compile(r"(?m)^\d+/\d+ ")


class TestTheLog:
    """``install.log``, ``--verbose`` and the failure tail.

    Every case drives :func:`install.main` with a ``run`` fake of its own -- one that declares ``log=None``, which is
    how a fake asks for the handle (the :class:`Journal` never is bound) -- and the journal's other seams, and hands
    over :func:`install.open_install_log` so the log is a real file under ``tmp_path``.
    """

    @staticmethod
    def _main(tmp_path: Path, *extra: str, run, journal=None, archive_root=None, which=None, **rest) -> int:
        journal = Journal() if journal is None else journal
        rest.setdefault("open_log", INSTALL.open_install_log)
        return INSTALL.main(
            ["--home", posix_home(tmp_path / "SWCraft"), *extra],
            archive_root=archive_root if archive_root is not None else posix_home(tmp_path / "archive"),
            host=INSTALL.Host(
                env={"PATH": "/usr/bin"}, platform="posix", which=which_of({}) if which is None else which
            ),
            seams=journal.seams(run=run, clock=lambda: 0.0, **rest),
        )

    @staticmethod
    def _index_install(*extra: str) -> tuple[str, ...]:
        return ("--version", VERSION, "--index-url", _SECRET_INDEX, "--no-path", "--no-vsix", *extra)

    @staticmethod
    def _log_path(tmp_path: Path) -> str:
        return os.path.join(posix_home(tmp_path / "SWCraft"), INSTALL.LOG_FILENAME)

    @staticmethod
    def _pip_fails(argv, log=None) -> int:
        if "pip" not in argv:
            return 0
        if log is not None:
            log.write(b"ERROR: no matching distribution\n")
        return 1

    # -- the redaction --------------------------------------------------------
    @pytest.mark.parametrize(
        ("text", "masked"),
        [
            ("--index-url https://u:secret@h/simple x", "--index-url https://***@h/simple x"),
            # pip splits the netloc at the LAST `@`: neither half of `p@ss` may survive.
            ("https://u:p@ss@host/simple", "https://***@host/simple"),
            # A raw `/` in the token: the match runs to the `@`, not to the first `/`.
            ("https://u:ab/cd@h/simple", "https://***@h/simple"),
        ],
    )
    def test_the_userinfo_of_a_url_is_masked(self, text: str, masked: str) -> None:
        assert INSTALL.redacted(text) == masked

    def test_a_query_string_token_is_not_masked_the_stated_limit(self) -> None:
        text = "https://h/simple?token=abc"
        assert INSTALL.redacted(text) == text

    def test_a_failed_pip_leaves_its_credential_on_the_console_and_nowhere_in_the_log(
        self, tmp_path: Path, capsys
    ) -> None:
        assert self._main(tmp_path, *self._index_install(), run=self._pip_fails) == 1
        captured = capsys.readouterr()
        logged = (tmp_path / "SWCraft" / INSTALL.LOG_FILENAME).read_bytes()
        assert b"secret" not in logged
        assert b"https://***@h/simple" in logged, "the header's argv, redacted"
        refusal = captured.err.strip()
        assert refusal.count("\n") == 0 and "failed with exit code 1" in refusal
        assert _SECRET_INDEX in refusal, "the console keeps today's sentence, unredacted"
        assert logged.decode("utf-8").splitlines()[-1] == INSTALL.redacted(refusal), "the refusal is the log's last"
        assert logged.decode("utf-8").splitlines()[-2] == "== failed, 0 s", "the step's outcome, just above it"

    # -- the default run seam -------------------------------------------------
    @pytest.mark.parametrize("verbose", [False, True], ids=["logged", "verbose"])
    def test_with_no_run_seam_each_step_runs_through_run_argv_bound_to_the_log_unless_verbose(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verbose: bool
    ) -> None:
        handed: list[object] = []
        opened: list[object] = []

        def recorded(argv, log=None) -> int:
            handed.append(log)
            return 0

        def open_log(path):
            opened.append(INSTALL.open_install_log(path))
            return opened[-1]

        monkeypatch.setattr(INSTALL, "run_argv", recorded)
        journal = Journal()
        code = INSTALL.main(
            ["--home", posix_home(tmp_path / "SWCraft"), *self._index_install(*(["--verbose"] if verbose else []))],
            archive_root=posix_home(tmp_path / "archive"),
            host=INSTALL.Host(env={"PATH": "/usr/bin"}, platform="posix", which=which_of({})),
            seams=journal.seams(run=None, open_log=open_log, clock=lambda: 0.0),
        )
        assert code == 0
        assert len(opened) == 1, "the log opens whether or not --verbose is given"
        assert len(handed) == 2, "the venv and pip steps"
        expected = None if verbose else opened[0]
        assert all(log is expected for log in handed), handed

    # -- run_argv with a handle -----------------------------------------------
    def test_with_a_log_the_child_gets_no_stdin_and_without_one_it_inherits_it(self, monkeypatch) -> None:
        seen = []

        def record(argv, **kwargs):
            seen.append(kwargs)
            return subprocess.CompletedProcess(argv, 0)

        monkeypatch.setattr(INSTALL.subprocess, "run", record)
        log = io.BytesIO()
        INSTALL.run_argv(["anything"], log=log)
        INSTALL.run_argv(["anything"])
        assert seen[0]["stdin"] is INSTALL.subprocess.DEVNULL
        assert seen[0]["stdout"] is log and seen[0]["stderr"] is INSTALL.subprocess.STDOUT
        assert seen[1] == {"stdin": None, "stdout": None, "stderr": None}, "today's call, unchanged"

    def test_a_child_reading_stdin_gets_eof_at_once(self, tmp_path: Path) -> None:
        path = tmp_path / "install.log"
        with open(path, "wb") as log:
            code = INSTALL.run_argv([sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"], log=log)
        assert code == 0
        assert path.read_bytes().splitlines()[-1] == b"''"

    def test_a_real_childs_two_streams_land_in_the_log_and_not_on_the_console(self, tmp_path: Path, capfd) -> None:
        """The Windows CI runner witnesses a file handle handed to ``subprocess.run`` here."""
        path = tmp_path / "install.log"
        program = "import sys; print('to-out', flush=True); print('to-err', file=sys.stderr, flush=True)"
        with open(path, "wb") as log:
            assert INSTALL.run_argv([sys.executable, "-c", program], log=log) == 0
        captured = capfd.readouterr()
        assert "to-out" not in captured.out + captured.err
        lines = path.read_bytes().decode("utf-8").splitlines()
        assert lines[0] == f"$ {sys.executable} -c {program}"
        assert sorted(line.strip() for line in lines[1:]) == ["to-err", "to-out"]

    def test_without_a_log_a_real_child_writes_to_the_console(self, capfd) -> None:
        assert INSTALL.run_argv([sys.executable, "-c", "print('to-out')"]) == 0
        assert "to-out" in capfd.readouterr().out

    def test_the_guard_still_refuses_before_anything_is_written(self) -> None:
        log = io.BytesIO()
        with pytest.raises(INSTALL.ProgramWillNotStart):
            INSTALL.run_argv(["cmd.exe", "/c", "call", r"C:\a&b\code.cmd"], log=log)
        assert log.getvalue() == b""

    def test_the_dollar_line_is_redacted(self, monkeypatch) -> None:
        monkeypatch.setattr(INSTALL.subprocess, "run", lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0))
        log = io.BytesIO()
        INSTALL.run_argv(["pip", "install", "--index-url", _SECRET_INDEX], log=log)
        assert log.getvalue() == b"$ pip install --index-url https://***@h/simple\n"

    # -- what the log holds ---------------------------------------------------
    def test_the_header_and_the_step_lines(self, tmp_path: Path) -> None:
        assert self._main(tmp_path, *self._index_install(), run=lambda argv, log=None: 0) == 0
        lines = (tmp_path / "SWCraft" / INSTALL.LOG_FILENAME).read_bytes().decode("utf-8").splitlines()
        assert lines[0] == f"SWCraft {VERSION} install"
        assert lines[1].startswith("date: ")
        assert datetime.datetime.fromisoformat(lines[1].removeprefix("date: ")).tzinfo is not None
        assert lines[2] == f"platform: posix ({sysconfig.get_platform()})"
        assert lines[3] == f"archive: {posix_home(tmp_path / 'archive')}"
        assert lines[4].startswith("argv: --home ") and "https://***@h/simple" in lines[4]
        assert lines[5:] == [
            "== 1/3 creating the Python environment",
            "== done, 0 s",
            f"== 2/3 {_PIP_LABEL}",
            "== done, 0 s",
            f"== 3/3 pointing current at {VERSION}",
            "== done, 0 s",
        ]

    def test_a_second_run_replaces_the_log(self, tmp_path: Path) -> None:
        def marking(argv, log=None):
            log.write(b"first-run-marker\n")
            return 0

        assert self._main(tmp_path, *self._index_install(), run=marking) == 0
        assert self._main(tmp_path, *self._index_install(), run=lambda argv, log=None: 0) == 0
        logged = (tmp_path / "SWCraft" / INSTALL.LOG_FILENAME).read_bytes()
        assert b"first-run-marker" not in logged
        assert logged.count(b" install\n") == 1

    def test_verbose_leaves_the_output_on_the_console_and_notes_it_per_spawning_step(
        self, tmp_path: Path, capfd
    ) -> None:
        def unbound(argv):  # no `log` parameter: binding it would be a TypeError
            return INSTALL.run_argv([sys.executable, "-c", "print('child-out')"])

        assert self._main(tmp_path, *self._index_install("--verbose"), run=unbound) == 0
        captured = capfd.readouterr()
        assert captured.out.count("child-out") == 2, "venv and pip each started the child on the console"
        # The child prints in its own text mode, so on Windows its line ends "\r\n"; that is the
        # child's, not the installer's, whose own lines are asserted exactly elsewhere.
        console = captured.out.replace("\r\n", "\n")
        assert "1/3 creating the Python environment ...\nchild-out\n1/3 done, 0 s" in console
        lines = (tmp_path / "SWCraft" / INSTALL.LOG_FILENAME).read_bytes().decode("utf-8").splitlines()
        note = "(output went to the console: --verbose)"
        assert [lines[index - 1] for index, line in enumerate(lines) if line == note] == [
            "== 1/3 creating the Python environment",
            f"== 2/3 {_PIP_LABEL}",
        ], "the link step spawns nothing and gets no note"
        assert "child-out" not in lines

    def test_a_progress_line_writes_its_sentences_after_its_outcome(self) -> None:
        log = io.BytesIO()
        progress = INSTALL.Progress(2, console=Console(), clock=_clock(1.0, 3.0), log=log)
        progress.start(1, "PATH entry")
        progress.echo("Add this to your shell profile")
        progress.finish(failed=False, forward=lambda sentence: None)
        assert log.getvalue() == b"== 1/2 PATH entry\n== done, 2 s\nAdd this to your shell profile\n"

    # -- no directory without a log -------------------------------------------
    def test_a_journal_driven_install_creates_no_directory(self, tmp_path: Path, monkeypatch) -> None:
        """The default opener runs only when no ``run`` seam was injected."""
        monkeypatch.chdir(tmp_path)
        assert TestMain()._install(tmp_path / "SWCraft", Journal()) == 0
        assert list(tmp_path.iterdir()) == []

    # -- the failure paths ----------------------------------------------------
    def test_a_failed_step_prints_the_tail_and_the_path_then_the_refusal_last(self, tmp_path: Path, capsys) -> None:
        assert self._main(tmp_path, *self._index_install(), run=self._pip_fails) == 1
        captured = capsys.readouterr()
        out = captured.out.splitlines()
        log_path = self._log_path(tmp_path)
        assert f"2/3 {_PIP_LABEL} ... failed, 0 s" in out
        heading = next(index for index, line in enumerate(out) if line.startswith("the last "))
        assert out[heading].endswith(f" lines of {log_path}:")
        assert "  ERROR: no matching distribution" in out[heading + 1 :]
        assert all(line.startswith("  ") for line in out[heading + 1 : -1])
        assert out[-1] == f"the full log is {log_path}"
        assert captured.err.count("\n") == 1 and "failed with exit code 1" in captured.err

    def test_a_step_that_spawns_nothing_still_prints_a_tail_of_headers(self, tmp_path: Path, capsys) -> None:
        archive = small_archive(tmp_path / "archive", LINUX_MEMBERS)
        code = self._main(
            tmp_path,
            "--no-path",
            "--no-vsix",
            run=lambda argv, log=None: 0,
            journal=Journal(unpack_fails="node.tar.xz"),
            archive_root=posix_home(archive),
        )
        assert code == 1
        captured = capsys.readouterr()
        assert "unpacking Node.js ... failed, 0 s" in captured.out
        out = captured.out.splitlines()
        heading = next(index for index, line in enumerate(out) if line.startswith("the last "))
        tail = out[heading + 1 : -1]
        assert any(line.startswith("  == ") and line.endswith(" unpacking Node.js") for line in tail), tail
        assert tail[-1] == "  == failed, 0 s"
        assert captured.out.splitlines()[-1] == f"the full log is {self._log_path(tmp_path)}"
        assert "could not be unpacked" in captured.err

    def test_a_refusal_before_the_run_creates_no_home_and_no_log(self, tmp_path: Path, capsys) -> None:
        # A damaged archive: no SHA256SUMS where the archive should be.
        assert self._main(tmp_path, "--no-path", "--no-vsix", run=lambda argv, log=None: 0) == 1
        assert not (tmp_path / "SWCraft").exists()
        assert "the last" not in capsys.readouterr().out

    def test_a_relative_home_creates_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        monkeypatch.chdir(tmp_path)
        code = INSTALL.main(
            ["--home", "relhome", *self._index_install()],
            archive_root=posix_home(tmp_path / "archive"),
            host=INSTALL.Host(env={"PATH": "/usr/bin"}, platform="posix", which=which_of({})),
            seams=INSTALL.Seams(open_log=INSTALL.open_install_log, run=lambda argv, log=None: 0),
        )
        assert code == 1
        assert list(tmp_path.iterdir()) == []
        captured = capsys.readouterr()
        assert "--home must be an absolute path" in captured.err
        assert "the last" not in captured.out

    def test_a_home_that_cannot_be_created_is_its_own_sentence(self, tmp_path: Path, capsys) -> None:
        (tmp_path / "SWCraft").write_text("a file, not a directory\n", encoding="utf-8", newline="\n")
        journal = Journal()
        assert self._main(tmp_path, *self._index_install(), run=journal.run, journal=journal) == 1
        captured = capsys.readouterr()
        assert "could not be created or written" in captured.err and "nothing was installed" in captured.err
        assert "may be incomplete" not in captured.err
        assert captured.err.count("\n") == 1
        # A progress line, not the substring "1/": the announcement names the tmp home, whose
        # path can hold ".../popen-gw1/...".
        assert journal.calls == [] and not _PROGRESS_LINE.search(captured.out)

    def test_an_opener_that_raises_is_the_same_sentence(self, tmp_path: Path, capsys) -> None:
        def refuse(path):
            raise PermissionError(13, "Permission denied", path)

        assert self._main(tmp_path, *self._index_install(), run=lambda argv, log=None: 0, open_log=refuse) == 1
        err = capsys.readouterr().err
        assert f"{self._log_path(tmp_path)} could not be created or written (Permission denied)" in err

    def test_a_header_that_cannot_be_written_is_the_same_sentence(self, tmp_path: Path, capsys) -> None:
        """A full disk at the header: nothing was installed, so never the backstop's sentence."""

        class _NoWrite(io.BytesIO):
            def write(self, data) -> int:
                raise OSError(28, "No space left on device")

        log = _NoWrite()
        journal = Journal()
        code = self._main(
            tmp_path, *self._index_install(), run=lambda argv, log=None: 0, journal=journal, open_log=lambda path: log
        )
        assert code == 1
        captured = capsys.readouterr()
        assert f"{self._log_path(tmp_path)} could not be created or written (No space left on device)" in captured.err
        assert "nothing was installed" in captured.err and "may be incomplete" not in captured.err
        assert captured.err.count("\n") == 1
        assert journal.calls == [] and not _PROGRESS_LINE.search(captured.out)
        assert "the full log is" not in captured.out
        assert log.closed, "the handle whose header failed is closed"

    def test_a_log_whose_flush_fails_still_ends_with_the_refusal_and_no_tail(self, tmp_path: Path, capsys) -> None:
        log = _FlushFails()
        code = self._main(tmp_path, *self._index_install(), run=self._pip_fails, open_log=lambda path: log)
        assert code == 1
        captured = capsys.readouterr()
        assert "the last" not in captured.out and "the full log is" not in captured.out
        assert "failed with exit code 1" in captured.err and captured.err.count("\n") == 1

    def test_a_tail_line_no_code_page_can_print_is_escaped(self, tmp_path: Path, monkeypatch) -> None:
        def mojibake(argv, log=None):
            if "pip" not in argv:
                return 0
            log.write("it\u2019s ".encode() + b"\xff broken\n")
            return 1

        console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        monkeypatch.setattr(sys, "stdout", console)
        assert self._main(tmp_path, *self._index_install(), run=mojibake) == 1
        console.flush()
        printed = console.buffer.getvalue().decode("cp1252")
        assert "  it\\u2019s \\ufffd broken" in printed

    # -- a log or a console that fails mid-run ----------------------------------
    def test_a_log_that_cannot_be_written_still_ends_with_the_steps_refusal(self, tmp_path: Path, capsys) -> None:
        """A full disk after the header: every later log write raises, and the pip refusal still wins."""
        log = _WritesFailAfterHeader()

        def pip_fails(argv, log=None) -> int:
            return 1 if "pip" in argv else 0

        code = self._main(tmp_path, *self._index_install(), run=pip_fails, open_log=lambda path: log)
        assert code == 1
        captured = capsys.readouterr()
        assert f"2/3 {_PIP_LABEL} ... failed, 0 s" in captured.out
        assert "failed with exit code 1" in captured.err and "may be incomplete" not in captured.err
        assert captured.err.count("\n") == 1

    def test_a_console_that_cannot_close_a_failed_line_keeps_the_steps_refusal(self) -> None:
        def console(text, end="\n"):
            if text.startswith("failed"):
                raise BrokenPipeError(32, "Broken pipe")

        progress = INSTALL.Progress(3, console=console, clock=lambda: 0.0)
        journal = Journal(codes=lambda argv: 1 if "pip" in argv else 0)
        with pytest.raises(INSTALL.InstallError, match="failed with exit code 1"):
            journal.execute(posix_plan("--no-path", "--no-vsix"), "posix", progress=progress)

    def test_a_broken_stdout_still_gets_the_refusal_onto_stderr(self, monkeypatch, capsys) -> None:
        """A console whose reader went away: the final flush raises, and the refusal is still written."""

        class _BrokenStdout(io.StringIO):
            def flush(self) -> None:
                raise BrokenPipeError(32, "Broken pipe")

        monkeypatch.setattr(sys, "stdout", _BrokenStdout())
        INSTALL._report_failure(None, None, "the step failed, so nothing further was changed")
        assert capsys.readouterr().err == "the step failed, so nothing further was changed\n"

    def test_an_operating_system_error_after_the_log_opened_prints_the_tail_then_the_backstop(
        self, tmp_path: Path, capsys
    ) -> None:
        journal = _LinkRaisesOSError()
        assert self._main(tmp_path, *self._index_install(), run=lambda argv, log=None: 0, journal=journal) == 1
        captured = capsys.readouterr()
        out = captured.out.splitlines()
        log_path = self._log_path(tmp_path)
        assert any(line.startswith("the last ") and line.endswith(f" lines of {log_path}:") for line in out)
        assert out[-1] == f"the full log is {log_path}"
        assert captured.err.count("\n") == 1 and "operating-system error" in captured.err
        logged = (tmp_path / "SWCraft" / INSTALL.LOG_FILENAME).read_bytes().decode("utf-8").splitlines()
        assert logged[-1] == captured.err.strip(), "the backstop's sentence is the log's last line"

    def test_the_tail_is_the_last_twenty_lines_and_its_heading_counts_them(self, tmp_path: Path, capsys) -> None:
        def chatty(argv, log=None) -> int:
            if "pip" not in argv:
                return 0
            log.write(b"".join(b"pip-line %02d\n" % number for number in range(1, 31)))
            return 1

        assert self._main(tmp_path, *self._index_install(), run=chatty) == 1
        out = capsys.readouterr().out.splitlines()
        heading = next(index for index, line in enumerate(out) if line.startswith("the last "))
        assert out[heading] == f"the last {INSTALL.LOG_TAIL_LINES} lines of {self._log_path(tmp_path)}:"
        tail = out[heading + 1 : -1]
        assert len(tail) == INSTALL.LOG_TAIL_LINES == 20
        assert tail[-1] == "  == failed, 0 s"
        assert tail[0] == "  pip-line 12" and tail[-2] == "  pip-line 30", "the LAST lines, in order"

    def test_a_short_log_announces_its_own_count(self, tmp_path: Path, capsys) -> None:
        assert self._main(tmp_path, *self._index_install(), run=self._pip_fails) == 1
        out = capsys.readouterr().out.splitlines()
        heading = next(index for index, line in enumerate(out) if line.startswith("the last "))
        shown = len(out) - heading - 2
        assert shown < INSTALL.LOG_TAIL_LINES
        assert out[heading] == f"the last {shown} lines of {self._log_path(tmp_path)}:"

    def test_on_real_pipes_the_path_is_directly_above_the_refusal(self, tmp_path: Path) -> None:
        """One merged pipe, as the extension reads it: block-buffered stdout must not land after stderr."""
        driver = tmp_path / "driver.py"
        driver.write_text(
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('install', sys.argv[1])\n"
            "install = sys.modules['install'] = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(install)\n"
            "def run(argv, log=None):\n"
            "    if 'pip' in argv:\n"
            "        log.write(b'ERROR: no matching distribution\\n')\n"
            "        return 1\n"
            "    return 0\n"
            "sys.exit(install.main(sys.argv[2:], host=install.Host(which=lambda name: None),\n"
            "    seams=install.Seams(run=run, open_log=install.open_install_log, link=lambda path, target: None)))\n",
            encoding="utf-8",
            newline="\n",
        )
        home = tmp_path / "SWCraft"
        result = subprocess.run(
            [sys.executable, str(driver), str(SCRIPT_PATH), "--home", str(home), *self._index_install()],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 1, result.stdout
        lines = result.stdout.splitlines()
        assert "failed with exit code 1" in lines[-1], result.stdout
        assert lines[-2] == f"the full log is {os.path.join(str(home), INSTALL.LOG_FILENAME)}", result.stdout

    def test_a_verbose_failure_prints_the_tail_of_headers_and_notes_then_the_refusal(
        self, tmp_path: Path, capsys
    ) -> None:
        def pip_fails(argv) -> int:  # unbound under --verbose
            return 1 if "pip" in argv else 0

        assert self._main(tmp_path, *self._index_install("--verbose"), run=pip_fails) == 1
        captured = capsys.readouterr()
        out = captured.out.splitlines()
        heading = next(index for index, line in enumerate(out) if line.startswith("the last "))
        tail = out[heading + 1 : -1]
        pip_header = f"  == 2/3 {_PIP_LABEL}"
        assert tail[tail.index(pip_header) + 1] == "  (output went to the console: --verbose)"
        assert tail[-1] == "  == failed, 0 s"
        assert out[-1] == f"the full log is {self._log_path(tmp_path)}"
        assert captured.err.count("\n") == 1 and "failed with exit code 1" in captured.err

    def test_an_interrupt_during_a_step_closes_its_line_failed_and_propagates(self, tmp_path: Path, capsys) -> None:
        handles = []

        def opener(path):
            handles.append(INSTALL.open_install_log(path))
            return handles[-1]

        def interrupted(argv, log=None) -> int:
            if "pip" in argv:
                raise KeyboardInterrupt
            return 0

        with pytest.raises(KeyboardInterrupt):
            self._main(tmp_path, *self._index_install(), run=interrupted, open_log=opener)
        out = capsys.readouterr().out.splitlines()
        assert out[-1].endswith(" ... failed, 0 s") and out[-1].startswith("2/3 ")
        assert handles and handles[0].closed, "main's finally closes the log"

    def test_a_companion_code_would_not_install_points_at_the_log_after_the_success(
        self, tmp_path: Path, capsys
    ) -> None:
        archive = small_archive(tmp_path / "archive", MEMBERS_WITH_COMPANIONS)

        def code_refuses_yaml(argv, log=None) -> int:
            if any("redhat.vscode-yaml" in str(part) for part in argv):
                log.write(b"Unable to install extension: engines.vscode\n")
                return 1
            return 0

        journal = Journal()
        code = self._main(
            tmp_path,
            "--no-path",
            run=code_refuses_yaml,
            journal=journal,
            archive_root=posix_home(archive),
            which=which_of({"code": POSIX_CODE}),
        )
        assert code == 0
        out = capsys.readouterr().out.splitlines()
        sentences = journal.echoed
        assert any("`redhat.vscode-yaml` was not installed (`code` exited with code 1)" in line for line in sentences)
        assert out[-2].startswith("SWCraft ") and out[-2].endswith(
            " is installed in " + posix_home(tmp_path / "SWCraft")
        )
        assert out[-1] == f"the full log is {self._log_path(tmp_path)}"

    def test_a_success_whose_sentences_came_from_no_program_prints_no_log_line(self, tmp_path: Path, capsys) -> None:
        archive = small_archive(tmp_path / "archive", MEMBERS_WITH_COMPANIONS)
        journal = Journal()
        assert (
            self._main(tmp_path, run=lambda argv, log=None: 0, journal=journal, archive_root=posix_home(archive)) == 0
        )
        sentences = "\n".join(journal.echoed)
        assert "Add this to your shell profile" in sentences and "was not installed" in sentences, "PATH, no `code`"
        assert "the full log is" not in capsys.readouterr().out

    def test_a_step_with_no_argv_gets_no_verbose_note(self) -> None:
        log = io.BytesIO()
        progress = INSTALL.Progress(1, console=Console(), clock=lambda: 0.0, inherits_console=True, log=log)
        steps = posix_plan("--no-path", members=MEMBERS_WITH_COMPANIONS, found_code=None)
        Journal().execute(steps, "posix", progress=progress)
        assert b"(output went to the console: --verbose)" in log.getvalue(), "venv and pip still spawn"
        notes = log.getvalue().decode("utf-8").splitlines()
        noted = [notes[index - 1] for index, line in enumerate(notes) if line.startswith("(output went")]
        assert not any("editor extension" in line for line in noted), noted

    @pytest.mark.skipif(os.name == "nt", reason="a POSIX mode; on Windows the file takes the home's access list")
    def test_the_log_is_readable_by_its_owner_only(self, tmp_path: Path) -> None:
        assert self._main(tmp_path, *self._index_install(), run=lambda argv, log=None: 0) == 0
        mode = (tmp_path / "SWCraft" / INSTALL.LOG_FILENAME).stat().st_mode
        assert stat.S_IMODE(mode) == 0o600

    def test_uninstall_writes_no_log_and_inherits_the_console(self, tmp_path: Path, capsys) -> None:
        home = tmp_path / "SWCraft"
        (home / "versions" / VERSION).mkdir(parents=True)
        opened = []
        code = self._main(
            tmp_path, "--uninstall", "--no-path", "--no-vsix", run=lambda argv, log=None: 0, open_log=opened.append
        )
        assert code == 0
        assert opened == []
        out = capsys.readouterr().out.splitlines()
        assert out[1].startswith("1/2 removing ") and out[1].endswith(" ...")
        assert out[2] == "1/2 done, 0 s"


class TestMain:
    """The entry point the wrapper calls, driven with every seam injected.

    ``main`` measures the two facts the plan needs -- which versions are installed and where ``code`` resolved -- and
    turns an :class:`InstallError` into one sentence on stderr and an exit code. Most cases pass ``--index-url``,
    which makes the archive unnecessary (an index resolves for the running interpreter by construction), so they
    unpack and hash nothing.
    """

    def _install(self, home: Path, journal: Journal, *extra: str, version_info=None, executable=None) -> int:
        return journal.main(
            [
                "--home",
                posix_home(home),
                "--version",
                VERSION,
                "--index-url",
                "https://example.invalid/simple",
                *extra,
            ],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({"code": POSIX_CODE, "python3.11": POSIX_PYTHON[0]}),
            archive_root=posix_home(home / "archive"),
            version_info=version_info if version_info is not None else sys.version_info,
            executable=executable,
        )

    def test_a_relative_home_is_refused_before_anything_is_planned(self, tmp_path: Path, capsys) -> None:
        """A relative ``--home`` is refused before anything is planned.

        The ``link`` step stores the home as its target, and a relative target resolves against the link's own
        directory: ``--home ./relhome`` built a venv, printed "is installed in relhome", exited 0 and left
        ``relhome/current`` dangling.

        Refused rather than absolutised: absolutising needs the running host's cwd, while ``home_directory`` spells
        paths the way the target platform does (how a Windows plan is built from macOS). The reading is
        :func:`home_is_absolute`'s, under the target platform's flavour only: a both-flavours reading, fine for a check
        that refuses, would here accept a path the plan then spells relative.
        """
        journal = Journal()
        code = journal.main(
            ["--home", "relhome", "--version", VERSION, "--index-url", "https://example.invalid/simple"],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({"code": POSIX_CODE, "python3.11": POSIX_PYTHON[0]}),
            archive_root=posix_home(tmp_path / "archive"),
        )
        assert code == 1
        captured = capsys.readouterr()
        assert "--home must be an absolute path" in captured.err and "relhome" in captured.err
        assert captured.err.strip().count("\n") == 0, "a refusal is one line"
        assert journal.kinds == [], "nothing is planned, so nothing is half-installed"
        assert "is installed in" not in captured.out, "and nothing reports success"

    def test_a_relative_home_is_refused_for_uninstall_too(self, tmp_path: Path, capsys) -> None:
        """The same refusal for ``--uninstall``: the flag means one thing, and this path deletes a directory."""
        journal = Journal()
        code = journal.main(
            ["--home", "relhome", "--uninstall", "--no-path", "--no-vsix"],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({}),
            archive_root=posix_home(tmp_path / "archive"),
        )
        assert code == 1
        message = capsys.readouterr().err
        # Named, not merely non-zero: `require_installation` refuses a directory that
        # is not there and its sentence also says `--home`, so a weaker assertion
        # here would pass on this path without the guard existing at all.
        assert "--home must be an absolute path" in message and "relhome" in message
        assert journal.kinds == []

    def test_the_host_facts_left_unset_are_read_at_the_call(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[str] = []

        def which(name: str) -> str | None:
            asked.append(name)
            return None

        monkeypatch.setattr(INSTALL.shutil, "which", which)
        monkeypatch.setattr(INSTALL.sys, "executable", "/patched/bin/python3")
        journal = Journal()
        code = journal.main(
            [
                "--home",
                posix_home(tmp_path / "SWCraft"),
                "--version",
                VERSION,
                "--index-url",
                "https://example.invalid/simple",
            ],
            env={"PATH": "/usr/bin"},
            platform="posix",
            archive_root=posix_home(tmp_path / "archive"),
        )
        assert code == 0
        assert asked == ["code"], "which() is the patched one, asked for code"
        runs = [call for call in journal.calls if call[0] == "run"]
        assert runs and runs[0][1] == "/patched/bin/python3", "the venv is built with the patched executable"

    def test_a_windows_drive_relative_home_is_refused_too(self, tmp_path: Path, capsys) -> None:
        """``C:dist`` and ``\\dist`` are refused too.

        Windows keeps a current directory per drive, so both are relative to something this file cannot see.
        """
        for spelling in (r"C:dist", "\\dist"):
            journal = Journal()
            code = journal.main(
                ["--home", spelling, "--version", VERSION, "--index-url", "https://example.invalid/s"],
                env={"PATH": r"C:\Windows"},
                platform="nt",
                which=which_of({"py": r"C:\Windows\py.exe"}),
                archive_root=WIN_ARCHIVE,
            )
            assert code == 1, spelling
            assert "--home must be an absolute path" in capsys.readouterr().err, spelling
            assert journal.kinds == []

    def test_a_windows_spelled_home_on_a_posix_target_is_refused_too(self, tmp_path: Path, capsys) -> None:
        """A Windows-spelled home on a POSIX target is refused.

        ``C:\\SWCraft`` and ``\\\\srv\\share\\swc`` are absolute to Windows; on a POSIX target ``PurePosixPath`` spells
        them relative, the ``current`` link resolves against its own directory, and the run would still report
        success.
        """
        for spelling in (r"C:\SWCraft", r"\\srv\share\swc"):
            journal = Journal()
            code = journal.main(
                ["--home", spelling, "--version", VERSION, "--index-url", "https://example.invalid/s"],
                env={"PATH": "/usr/bin"},
                platform="posix",
                which=which_of({"code": POSIX_CODE, "python3.11": POSIX_PYTHON[0]}),
                archive_root=posix_home(tmp_path / "archive"),
            )
            captured = capsys.readouterr()
            assert code == 1, spelling
            assert "--home must be an absolute path" in captured.err, spelling
            assert journal.kinds == [], spelling
            assert "is installed in" not in captured.out, spelling

    def test_a_posix_spelled_home_on_a_windows_target_is_refused_too(self, tmp_path: Path, capsys) -> None:
        """A POSIX-spelled home on a Windows target is refused.

        Windows resolves ``/dist`` against the current drive.
        """
        journal = Journal()
        code = journal.main(
            ["--home", "/dist", "--version", VERSION, "--index-url", "https://example.invalid/s"],
            env={"PATH": r"C:\Windows"},
            platform="nt",
            which=which_of({"py": r"C:\Windows\py.exe"}),
            archive_root=WIN_ARCHIVE,
        )
        assert code == 1
        assert "--home must be an absolute path" in capsys.readouterr().err
        assert journal.kinds == []

    def test_an_absolute_home_is_still_accepted_on_both_platforms(self, tmp_path: Path, monkeypatch) -> None:
        """An absolute home is still accepted on both platforms, and creates no directory.

        The ``run`` seam is injected, so no log is opened; otherwise the ``C:\\Users\\dev`` home would become a relative
        directory in the cwd on POSIX.
        """
        monkeypatch.chdir(tmp_path)
        journal = Journal()
        assert self._install(tmp_path / "SWCraft", journal) == 0
        windows = Journal()
        assert (
            windows.main(
                ["--home", WIN_HOME, "--version", VERSION, "--index-url", "https://example.invalid/s"],
                env={"PATH": r"C:\Windows"},
                platform="nt",
                which=which_of({"py": r"C:\Windows\py.exe"}),
                archive_root=WIN_ARCHIVE,
            )
            == 0
        )
        assert list(tmp_path.iterdir()) == [], "neither run created a home or a log"

    def test_a_clean_run_exits_zero(self, tmp_path: Path) -> None:
        journal = Journal()
        assert self._install(tmp_path / "SWCraft", journal) == 0
        assert journal.kinds == ["run", "run", "link", "echo", "run"]

    def test_the_members_the_archive_lists_reach_the_plan(self, tmp_path: Path) -> None:
        """The members ``SHA256SUMS`` lists reach the plan: the listed payloads are what ``runtime`` unpacks.

        The one case here that verifies an archive, so it builds and hashes a small one of its own.
        """
        archive = small_archive(
            tmp_path / "archive",
            (
                f"wheels/swcraft_agent-{VERSION}-py3-none-any.whl",
                "wheels/PLATFORM.json",
                "runtime/RUNTIME.json",
                "runtime/node.tar.xz",
            ),
        )
        journal = Journal()
        code = journal.main(
            ["--home", posix_home(tmp_path / "SWCraft"), "--no-vsix"],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({"python3.11": POSIX_PYTHON[0]}),
            archive_root=posix_home(archive),
            version_info=sys.version_info,
        )
        assert code == 0
        assert journal.kinds == ["stamp", "run", "run", "unpack", "place", "echo", "link", "echo"]
        root = PurePosixPath(posix_home(archive))
        assert [call[1] for call in journal.calls if call[0] == "unpack"] == [str(root / "runtime" / "node.tar.xz")]

    def test_without_python_and_without_a_payload_the_running_interpreter_builds_the_venv(self, tmp_path: Path) -> None:
        """No ``PATH`` lookup: the ``which`` here would answer ``python3.11`` and is not asked."""
        journal = Journal()
        self._install(tmp_path / "SWCraft", journal, executable="/opt/running/bin/python3")
        assert journal.calls[0][1] == "/opt/running/bin/python3"

    def test_a_python_below_the_floor_is_refused_in_the_floor_sentence(self, tmp_path: Path, capsys) -> None:
        """``python_refusal`` still refuses a 3.10 ``--python`` -- asked of that interpreter, index or not."""
        journal = Journal(current={"python_version": "3.10", "platform_tag": "linux-x86_64"})
        code = self._install(tmp_path / "SWCraft", journal, "--python", "/opt/py310/bin/python3.10")
        assert code == 1
        message = capsys.readouterr().err
        assert "SWCraft needs Python 3.11 and /opt/py310/bin/python3.10 is Python 3.10" in message
        assert "leave --python out" in message
        assert journal.calls == [], "refused before anything is planned"
        assert journal.asked_interpreters == [("/opt/py310/bin/python3.10",)]

    @pytest.mark.parametrize("version_info", [(3, 9, 6), (3, 13, 1)])
    def test_install_py_started_directly_on_another_python_is_sent_to_the_wrapper(
        self, tmp_path: Path, capsys, version_info
    ) -> None:
        """The refusal names the entry point, not the archive.

        With the payload and no ``--python`` the ``check-platform`` step asks the running interpreter, so
        ``python3.13 install.py`` was refused as "built for another environment", whose remedy would not help. Refused
        before anything is planned, above the floor as well as below it: the carried build is one exact version.
        """
        archive = small_archive(
            tmp_path / "archive",
            (f"wheels/swcraft_agent-{VERSION}-py3-none-any.whl", "wheels/PLATFORM.json", PYTHON_MEMBER),
        )
        journal = Journal()
        code = journal.main(
            ["--home", posix_home(tmp_path / "SWCraft"), "--no-vsix"],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({}),
            archive_root=posix_home(archive),
            version_info=version_info,
            executable="/usr/local/bin/python3",
        )
        assert code == 1
        message = capsys.readouterr().err
        assert message.count("\n") == 1, "one sentence"
        assert "swcraft_install.sh" in message and "--python PATH" in message
        assert "another environment" not in message
        assert journal.calls == [], "refused before anything is planned"

    def test_the_carried_python_builds_the_venv_and_the_running_interpreter_is_not_held_to_the_floor(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With the payload and no ``--python``, ``python_refusal`` is not consulted at all."""
        consulted: list[tuple] = []

        def python_refusal(*arguments, **keywords):
            consulted.append(arguments)
            return "a refusal nobody should have asked for"

        monkeypatch.setattr(INSTALL, "python_refusal", python_refusal)
        archive = small_archive(
            tmp_path / "archive",
            (f"wheels/swcraft_agent-{VERSION}-py3-none-any.whl", "wheels/PLATFORM.json", PYTHON_MEMBER),
        )
        journal = Journal()
        bootstrap = posix_home(archive) + "/.bootstrap/python/bin/python3"
        code = journal.main(
            ["--home", posix_home(tmp_path / "SWCraft"), "--no-vsix"],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({}),
            archive_root=posix_home(archive),
            version_info=(3, 11, 16),
            executable=bootstrap,
        )
        assert code == 0 and consulted == []
        assert journal.kinds == ["stamp", "unpack", "run", "run", "link", "echo", "remove"]
        root = PurePosixPath(posix_home(archive))
        target = PurePosixPath(posix_home(tmp_path / "SWCraft")) / "versions" / VERSION
        assert journal.calls[1] == (
            "unpack",
            str(root / "runtime" / "python.tar.gz"),
            str(target / "runtime" / "python"),
        )
        assert journal.calls[2][1] == str(target / "runtime" / "python" / "bin" / "python3")
        assert journal.asked_interpreters == [(bootstrap,)], "check-platform asks the bootstrap"
        assert journal.calls[-1] == ("remove", str(root / ".bootstrap"))

    def test_a_failing_step_is_one_sentence_on_stderr_and_exit_one(self, tmp_path: Path, capsys) -> None:
        journal = Journal(codes=lambda argv: 1 if "pip" in argv else 0)
        assert self._install(tmp_path / "SWCraft", journal) == 1
        captured = capsys.readouterr()
        assert "pip" in captured.err
        assert captured.err.strip().count("\n") == 0, "a refusal is one line"

    def test_a_locked_version_directory_still_exits_zero(self, tmp_path: Path) -> None:
        """The new version is already current when an old one cannot be removed, so the run succeeded."""
        home = tmp_path / "SWCraft"
        (home / "versions" / "0.6.0").mkdir(parents=True)
        journal = Journal(locked="0.6.0")
        assert self._install(home, journal) == 0
        assert [line for line in journal.echoed if "0.6.0" in line] != []

    def test_an_unresolved_code_still_exits_zero(self, tmp_path: Path) -> None:
        journal = Journal()
        code = journal.main(
            [
                "--home",
                posix_home(tmp_path / "SWCraft"),
                "--version",
                VERSION,
                "--index-url",
                "https://example.invalid/s",
            ],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({"python3.11": POSIX_PYTHON[0]}),
            archive_root=posix_home(tmp_path / "archive"),
        )
        assert code == 0
        assert [line for line in journal.echoed if ".vsix" in line] != []

    def test_a_failing_code_exits_non_zero(self, tmp_path: Path) -> None:
        journal = Journal(codes=lambda argv: 1 if argv[0] == POSIX_CODE else 0)
        assert self._install(tmp_path / "SWCraft", journal) == 1

    def test_an_old_interpreter_prints_the_refusal_and_exits_one(self, tmp_path: Path, capsys) -> None:
        journal = Journal()
        # `--source` with no SHA256SUMS: no Python payload, so the running interpreter builds the venv.
        code = INSTALL.main(
            ["--home", posix_home(tmp_path / "SWCraft"), "--version", VERSION, "--source", posix_home(tmp_path)],
            archive_root=posix_home(tmp_path / "archive"),
            host=INSTALL.Host(env={"PATH": "/usr/bin"}, platform="posix", which=which_of({}), version_info=(3, 9, 6)),
            seams=INSTALL.Seams(run=journal.run),
        )
        assert code == 1
        assert "3.11" in capsys.readouterr().err
        assert journal.calls == [], "nothing is attempted by an interpreter that cannot do it"

    def test_an_old_interpreter_that_names_one_with_python_is_not_refused(self, tmp_path: Path) -> None:
        """An old interpreter naming a 3.11 with ``--python`` is not refused.

        The venv is built with the named interpreter; the one running this file only has to run it, which it does far
        below the floor (``TestParseFloor``). The version gate is asked only when nothing else answers, and the named
        interpreter is checked where it matters: ``check-platform`` compares its platform with the wheelhouse
        (``TestExecutionSeams``).
        """
        journal = Journal()
        code = self._install(
            tmp_path / "SWCraft", journal, "--python", "/opt/py311/bin/python3.11", version_info=(3, 9, 6)
        )
        assert code == 0
        assert journal.calls[0][1] == "/opt/py311/bin/python3.11", (
            "the named interpreter is the one the venv is built with"
        )

    def test_an_old_interpreter_without_python_is_still_refused(self, tmp_path: Path, capsys) -> None:
        """The other direction of the same change: nothing else answers, so the gate does."""
        journal = Journal()
        assert self._install(tmp_path / "SWCraft", journal, version_info=(3, 9, 6)) == 1
        assert "3.11" in capsys.readouterr().err
        assert journal.calls == []

    def test_a_usage_error_on_an_old_interpreter_still_carries_the_version_sentence(
        self, tmp_path: Path, capsys
    ) -> None:
        """A usage error on an interpreter below the floor still prints the "needs Python 3.11" sentence.

        The version check runs after ``parse_args`` so that ``--python`` can answer it; without this, an argparse usage
        error exited 2 and the sentence this file parses down to 3.7 to print was never reached.
        """
        code = INSTALL.main(
            ["--home", posix_home(tmp_path / "SWCraft"), "--not-a-flag"],
            archive_root=posix_home(tmp_path / "archive"),
            host=INSTALL.Host(env={"PATH": "/usr/bin"}, platform="posix", which=which_of({}), version_info=(3, 9, 6)),
        )
        assert code == 1
        message = capsys.readouterr().err
        assert "SWCraft needs Python 3.11" in message
        assert "--not-a-flag" in message, "argparse's own diagnosis is still printed, above it"

    def test_a_usage_error_beside_python_does_not_reprint_the_remedy_that_was_used(self, tmp_path: Path) -> None:
        """With ``--python`` among the tokens, a usage error keeps argparse's own exit 2 and no version sentence.

        The handler fires on a non-zero ``SystemExit`` out of :func:`parse_args`, before argv is parsed, so it cannot
        ask ``args.python``; telling a caller who wrote ``--python`` to name one with ``--python PATH`` would be false,
        since with ``--python`` the running interpreter's version is no requirement. So it scans the tokens itself.
        """
        with pytest.raises(SystemExit) as excinfo:
            INSTALL.main(
                ["--home", posix_home(tmp_path / "SWCraft"), "--python", "/opt/py311/bin/python3.11", "--not-a-flag"],
                archive_root=posix_home(tmp_path / "archive"),
                host=INSTALL.Host(
                    env={"PATH": "/usr/bin"}, platform="posix", which=which_of({}), version_info=(3, 9, 6)
                ),
            )
        assert excinfo.value.code == 2, "argparse's own usage exit, unconverted"

    def test_the_python_scan_reads_both_spellings_and_only_the_flag(self, tmp_path: Path, capsys) -> None:
        """``--python X`` and ``--python=X``, and nothing that merely looks like them.

        The token scan's vocabulary is its whole contract: ``--python=/opt/py`` is one token, while ``--pythonpath`` is
        not the flag. Not reached: ``--python`` appearing as the value of another option (``--source --python``), and
        whether the named path exists -- asking that interpreter answers that, on a run past argparse.
        """
        for argv, expected in (
            (["--python=/opt/py311/bin/python3.11", "--not-a-flag"], 2),
            (["--python", "/opt/py311/bin/python3.11", "--not-a-flag"], 2),
            (["--pythonpath", "/opt/py", "--not-a-flag"], 1),
            (["--not-a-flag"], 1),
        ):
            if expected == 2:
                with pytest.raises(SystemExit) as excinfo:
                    INSTALL.main(
                        ["--home", posix_home(tmp_path / "SWCraft"), *argv],
                        archive_root=posix_home(tmp_path / "archive"),
                        host=INSTALL.Host(
                            env={"PATH": "/usr/bin"}, platform="posix", which=which_of({}), version_info=(3, 9, 6)
                        ),
                    )
                assert excinfo.value.code == 2, argv
                assert "SWCraft needs Python" not in capsys.readouterr().err, argv
            else:
                code = INSTALL.main(
                    ["--home", posix_home(tmp_path / "SWCraft"), *argv],
                    archive_root=posix_home(tmp_path / "archive"),
                    host=INSTALL.Host(
                        env={"PATH": "/usr/bin"}, platform="posix", which=which_of({}), version_info=(3, 9, 6)
                    ),
                )
                assert code == 1, argv
                assert "SWCraft needs Python 3.11" in capsys.readouterr().err, argv

    def test_a_usage_error_on_a_current_interpreter_is_argparse_s_own_exit(self, tmp_path: Path) -> None:
        """The opposite case: nothing is converted when the interpreter is fine.

        Without this, the handler above could swallow every usage error into exit 1
        on every host and no case would notice.
        """
        with pytest.raises(SystemExit) as excinfo:
            INSTALL.main(
                ["--home", posix_home(tmp_path / "SWCraft"), "--not-a-flag"],
                archive_root=posix_home(tmp_path / "archive"),
                host=INSTALL.Host(
                    env={"PATH": "/usr/bin"}, platform="posix", which=which_of({}), version_info=(3, 11, 13)
                ),
            )
        assert excinfo.value.code == 2

    def test_help_on_an_old_interpreter_is_still_help(self, tmp_path: Path, capsys) -> None:
        """A zero exit out of ``parse_args`` is ``--help``, and it is left alone."""
        with pytest.raises(SystemExit) as excinfo:
            INSTALL.main(
                ["--help"],
                archive_root=posix_home(tmp_path / "archive"),
                host=INSTALL.Host(
                    env={"PATH": "/usr/bin"}, platform="posix", which=which_of({}), version_info=(3, 9, 6)
                ),
            )
        assert excinfo.value.code == 0
        assert "SWCraft needs Python" not in capsys.readouterr().out

    def test_a_directory_that_is_not_an_unpacked_archive_is_refused_by_name(self, tmp_path: Path, capsys) -> None:
        journal = Journal()
        code = INSTALL.main(
            ["--home", posix_home(tmp_path / "SWCraft")],
            archive_root=posix_home(tmp_path / "not-an-archive"),
            host=INSTALL.Host(
                env={"PATH": "/usr/bin"}, platform="posix", which=which_of({"python3.11": POSIX_PYTHON[0]})
            ),
            seams=INSTALL.Seams(run=journal.run),
        )
        assert code == 1
        assert INSTALL.SHA256SUMS_FILENAME in capsys.readouterr().err
        assert journal.calls == []

    def test_uninstall_touches_neither_code_nor_the_registry(self, tmp_path: Path) -> None:
        """``--uninstall --no-path --no-vsix`` reaches only ``remove``: the home, then the wrapper's ``.bootstrap``.

        The ``artifact`` acceptance runs ``--uninstall`` against a real installation; without the flags it would remove
        the developer's own VS Code extension and edit their user ``PATH``.
        """
        home = tmp_path / "SWCraft"
        (home / "versions" / VERSION).mkdir(parents=True)
        journal = Journal()
        code = journal.main(
            ["--home", posix_home(home), "--uninstall", "--no-path", "--no-vsix"],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({"code": POSIX_CODE}),
            archive_root=posix_home(tmp_path / "archive"),
        )
        assert code == 0
        assert journal.calls == [
            ("remove", posix_home(home)),
            ("remove", str(PurePosixPath(posix_home(tmp_path / "archive")) / INSTALL.BOOTSTRAP_DIRNAME)),
        ]

    def test_uninstall_refuses_a_directory_that_is_not_an_installation(self, tmp_path: Path, capsys) -> None:
        """``--uninstall`` refuses a ``--home`` that holds no ``versions/`` directory.

        It planned a ``remove`` of whatever ``--home`` named, so a mistyped or shell-expanded value deleted a directory
        whole and exited 0. The guard is one reading, which makes the refusal cheap enough to be unconditional.
        """
        home = tmp_path / "work"
        (home / "important").mkdir(parents=True)
        (home / "important" / "model.yaml").write_text("name: keep\n", encoding="utf-8", newline="\n")
        journal = Journal()
        code = INSTALL.main(
            ["--home", posix_home(home), "--uninstall", "--no-path", "--no-vsix"],
            archive_root=posix_home(tmp_path / "archive"),
            host=INSTALL.Host(env={"PATH": "/usr/bin"}, platform="posix", which=which_of({})),
            seams=INSTALL.Seams(run=journal.run, remove=journal.remove, echo=journal.echo),
        )
        assert code == 1
        assert journal.calls == [], "a refusal removes nothing"
        assert (home / "important" / "model.yaml").is_file()
        assert INSTALL.VERSIONS_DIRNAME in capsys.readouterr().err

    def test_an_uninstall_that_could_not_remove_the_home_exits_non_zero(self, tmp_path: Path, capsys) -> None:
        """An uninstall that could not remove the home exits non-zero.

        Swallowing the ``OSError`` is right for an update, where the new version is already ``current``; for
        ``--uninstall`` the removal is the whole operation, and "is gone" at exit 0 contradicted the warning above it.
        """
        home = tmp_path / "SWCraft"
        (home / INSTALL.VERSIONS_DIRNAME / VERSION).mkdir(parents=True)
        journal = Journal(locked="SWCraft")
        code = INSTALL.main(
            ["--home", posix_home(home), "--uninstall", "--no-path", "--no-vsix"],
            archive_root=posix_home(tmp_path / "archive"),
            host=INSTALL.Host(env={"PATH": "/usr/bin"}, platform="posix", which=which_of({})),
            seams=INSTALL.Seams(run=journal.run, remove=journal.remove, echo=journal.echo),
        )
        assert code == 1
        captured = capsys.readouterr()
        assert "is gone" not in captured.out
        assert posix_home(home) in captured.err

    def test_a_full_uninstall_removes_the_path_entry_and_the_extension(self, tmp_path: Path) -> None:
        home = tmp_path / "SWCraft"
        (home / INSTALL.VERSIONS_DIRNAME / VERSION).mkdir(parents=True)
        # A directory this host can `stat` and a spelling the Windows plan calls absolute: `require_installation`
        # reads the real filesystem while `home_is_absolute` reads the target's rules. On POSIX the `//`-rooted
        # spelling satisfies both (Windows reads it as a UNC root; macOS and Linux resolve `//` to `/`).
        given = str(home) if os.name == "nt" else "//" + str(home).lstrip("/")
        # Spelled the way a Windows plan spells it -- the test lives on POSIX and the
        # plan does not: `str(PureWindowsPath("/a/b"))` is `\\a\\b`.
        entry = str(PureWindowsPath(given) / "current" / "Scripts")
        journal = Journal(value=(r"C:\tools;" + entry, Journal.REG_EXPAND_SZ))
        code = journal.main(
            ["--home", given, "--uninstall"],
            env={"PATH": "C:\\Windows"},
            platform="nt",
            which=which_of({"code": WIN_CODE}),
            archive_root=posix_home(tmp_path / "archive"),
        )
        assert code == 0
        assert journal.kinds == ["remove", "registry-read", "registry-write", "registry-broadcast", "run", "remove"]
        assert journal.calls[2] == ("registry-write", r"C:\tools", Journal.REG_EXPAND_SZ)
        assert journal.calls[4][1:5] == ("cmd.exe", "/c", "call", WIN_CODE)


# ---------------------------------------------------------------------------
# The real archive, really installed (deselected; `dev.py test-artifacts`)
# ---------------------------------------------------------------------------


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _generated_arxml_digest(swcraft: Path, work: Path, label: str, arxml_version: str) -> str:
    """The SHA-256 of ``examples/basic``'s ARXML, generated by *swcraft*.

    The example is copied into *work* first, so the checkout's model is never written, and each
    ``(installer, version)`` pair gets its own copy so no run can read another's output.
    """
    project = work / f"{label}-{arxml_version}"
    shutil.copytree(REPO_ROOT / "examples" / "basic", project)
    result = subprocess.run(
        [
            str(swcraft),
            "generate",
            "arxml",
            "--project",
            str(project / "swcraft.yaml"),
            "--arxml-version",
            arxml_version,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return _digest(project / "dist" / "model.arxml")


def _fixture_agent_wheel(directory: Path, version: str, requires: str) -> Path:
    """A metadata-only ``swcraft-agent`` wheel of *version* that requires *requires*.

    The newer version the upgrade case installs (no second release is available to a test): it pulls in the real
    ``swcraft-mcp`` of the wheelhouse beside it, so the installation is a working one.
    """
    return _fixture_wheel(directory, "swcraft-agent", version, {}, requires=requires)


def _fixture_generator_wheel(directory: Path, version: str) -> Path:
    """A ``swcraft-specimens`` wheel of *version* whose console script answers ``swcraft-specimens <version>``.

    The newer generator the upgrade case installs beside the newer ``swcraft-agent``: the
    installer names both at one version, and no second release of the real generator is
    available to a test. It carries only the ``--version`` answer, which is all the case asks.
    """
    files = {
        "swcraft_specimens/__init__.py": "",
        "swcraft_specimens/cli.py": f"def main():\n    print('swcraft-specimens {version}')\n    return 0\n",
    }
    return _fixture_wheel(
        directory,
        "swcraft-specimens",
        version,
        files,
        entry_points="[console_scripts]\nswcraft-specimens = swcraft_specimens.cli:main\n",
    )


def _fixture_wheel(
    directory: Path,
    distribution: str,
    version: str,
    payload: dict[str, str],
    *,
    requires: str | None = None,
    entry_points: str | None = None,
) -> Path:
    """A pure-Python wheel of *distribution* *version* holding *payload*, stdlib only, its ``RECORD`` exact."""
    escaped = distribution.replace("-", "_")
    info = f"{escaped}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {distribution}\nVersion: {version}\n"
    if requires is not None:
        metadata += f"Requires-Dist: {requires}\n"
    files = {
        **payload,
        f"{info}/METADATA": metadata,
        f"{info}/WHEEL": (
            "Wheel-Version: 1.0\nGenerator: test_workstation_install\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        ),
    }
    if entry_points is not None:
        files[f"{info}/entry_points.txt"] = entry_points
    record = []
    for name, text in files.items():
        data = text.encode("utf-8")
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
        record.append(f"{name},sha256={digest},{len(data)}\n")
    record.append(f"{info}/RECORD,,\n")
    wheel = directory / f"{escaped}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
        archive.writestr(f"{info}/RECORD", "".join(record))
    return wheel


def _install_the_archive(unpacked_archive: Path, home: Path) -> Path:
    """Run the archive's own ``install.py`` into *home* and return *home*.

    The argv and its flags' reasons are :func:`toolchain_install.install_workstation_archive`'s, shared with the
    standalone architecture harness.
    """
    install_workstation_archive(unpacked_archive, home)
    return home


@pytest.fixture
def disposable_archive_install(workstation_archive_unpacked: Path, tmp_path: Path) -> Path:
    """An installation of its own, for a case that destroys what it is given.

    Not the shared session-scoped ``archive_install``: a case that uninstalls the shared home would leave every later
    case with no installation, so the class would pass only while that case ran last.
    """
    return _install_the_archive(workstation_archive_unpacked, tmp_path / "SWCraft")


@pytest.fixture(scope="module")
def wheel_installed_reference(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A venv with the same version installed from the wheelhouse, not the archive.

    The independent oracle's other side: the same wheels, installed by ``build_artifacts.verify_clean_install``, the
    call ``test_clean_install.py``'s ``clean_install`` fixture makes. Built here because a pytest fixture cannot cross
    a test module; the cost is one extra venv per ``test-artifacts`` run.
    """
    require_wheelhouse()
    venv_dir = tmp_path_factory.mktemp("wheel-reference") / "venv"
    ARTIFACTS.verify_clean_install(REPO_ROOT, venv_dir=venv_dir)
    return venv_dir


@pytest.mark.artifact
class TestTheRealArchiveInstalls:
    """The archive built by the preceding ``workstation-archive`` stage, installed.

    Asks the installation what the oracle names, the floor the ``vsix`` step reads out of the archive's ``.vsix``,
    whether the unpacked ``node`` answers with the pinned version beside the wheel's elkjs, and whether
    ``swcraft-specimens`` answers with the release and is replaced by a newer install. This is evidence about the
    platform the suite runs on and no other: the junction, the registry edit and the ``code`` call are reached by no
    case here (``--no-path --no-vsix`` keeps the last two out); their seam-level assertions are in
    :class:`TestExecutionSeams` and :class:`TestMain`.

    No case depends on order: the one that uninstalls builds an installation of its own
    (:func:`disposable_archive_install`), so the shared session-scoped ``archive_install`` is only read or repaired.
    """

    def test_the_installer_in_the_archive_is_the_one_in_the_checkout(self, workstation_archive_unpacked: Path) -> None:
        assert _digest(workstation_archive_unpacked / "install.py") == _digest(SCRIPT_PATH)

    def test_the_floor_read_from_the_archive_is_the_manifests_own(self, workstation_archive_unpacked: Path) -> None:
        """The floor read from the shipped ``.vsix`` is ``vscode_extension/package.json``'s ``engines.vscode``.

        Every case above works on a zip this file wrote; this one reads the ``.vsix`` the stage shipped. If the two
        differ, the installer compares a host against a floor the extension is not installed under. Not reached:
        whether that floor is the right one -- nothing re-measures the pack members' floors.
        """
        vsix = [path for path in workstation_archive_unpacked.iterdir() if path.suffix == ".vsix"]
        assert len(vsix) == 1, vsix
        manifest = json.loads((REPO_ROOT / "vscode_extension" / "package.json").read_text(encoding="utf-8"))
        assert INSTALL.engine_floor(str(vsix[0])) == manifest["engines"]["vscode"]

    def test_the_installed_swcraft_reports_the_version(self, archive_install: Path) -> None:
        home = archive_install
        result = subprocess.run(
            [str(installed_executable(home, "swcraft")), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.strip().endswith(ARTIFACTS.read_version(REPO_ROOT))

    def test_every_swcraft_package_resolves_from_inside_the_version_directory(self, archive_install: Path) -> None:
        """Every SWCraft package of an installation resolves from inside its version directory.

        Paths are compared resolved: ``current`` is a link, so the interpreter may report either spelling.
        """
        home = archive_install
        version = ARTIFACTS.read_version(REPO_ROOT)
        report = ARTIFACTS.probe_environment(installed_executable(home, "python"))
        expected = (home / INSTALL.VERSIONS_DIRNAME / version).resolve()
        assert report["distributions"] == {
            "swcraft-tools": version,
            "swcraft-mcp": version,
            "swcraft-agent": version,
        }
        for name, location in report["modules"].items():
            assert not str(location).startswith("ERROR"), f"{name}: {location}"
            assert expected in Path(str(location)).resolve().parents, f"{name} resolved from {location}"
        assert report["editable_markers"] == []

    def test_the_arxml_is_byte_identical_to_the_wheel_installed_reference(
        self, archive_install: Path, wheel_installed_reference: Path, tmp_path: Path
    ) -> None:
        """The independent oracle for the packaging claim.

        Two installations of the same version -- from the archive and from the wheelhouse -- generate
        ``examples/basic`` at both ARXML versions, and the four files are compared by digest. It proves that composing
        the archive changed no exporter byte; it proves nothing about Windows.
        """
        home = archive_install
        installed = installed_executable(home, "swcraft")
        reference = ARTIFACTS.venv_interpreter(wheel_installed_reference).parent / installed.name
        digests = {}
        for arxml_version in ("4.2.2", "4.3.0"):
            digests[arxml_version] = (
                _generated_arxml_digest(installed, tmp_path, "archive", arxml_version),
                _generated_arxml_digest(reference, tmp_path, "wheel", arxml_version),
            )
        sys.stdout.write(f"\nARXML digests (archive, wheel): {digests}\n")
        for arxml_version, (from_archive, from_wheel) in digests.items():
            assert from_archive == from_wheel, arxml_version
        assert digests["4.2.2"][0] != digests["4.3.0"][0], "the two schema versions must not be the same bytes"

    def test_a_second_install_of_the_same_archive_is_a_repair(
        self, archive_install: Path, workstation_archive_unpacked: Path
    ) -> None:
        home = archive_install
        version = ARTIFACTS.read_version(REPO_ROOT)
        before = sorted(path.name for path in (home / INSTALL.VERSIONS_DIRNAME).iterdir())
        result = subprocess.run(
            [
                sys.executable,
                str(workstation_archive_unpacked / "install.py"),
                "--home",
                str(home),
                "--python",
                sys.executable,
                "--no-path",
                "--no-vsix",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert sorted(path.name for path in (home / INSTALL.VERSIONS_DIRNAME).iterdir()) == before == [version]
        assert (home / INSTALL.CURRENT_LINK_NAME).resolve() == (home / INSTALL.VERSIONS_DIRNAME / version).resolve()
        again = subprocess.run(
            [str(installed_executable(home, "swcraft")), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert again.returncode == 0 and again.stdout.strip().endswith(version)

    def test_the_installed_node_answers_with_its_pinned_version_beside_the_wheels_elkjs(
        self, archive_install: Path
    ) -> None:
        """The Node.js payload, unpacked from the real archive and run; and the elkjs payload, found.

        ``node`` is asked through the installation's own executable directory (the link, or on Windows the copy, the
        ``node`` step placed), and the expected version is read from the committed pins. Node runs only the diagram
        layout, over the elkjs files the installed ``swcraft-tools`` wheel carries, whose version is compared with the
        pin. Not reached: a layout run, and any platform but this one.
        """
        home = archive_install
        # The builder's constant is repository-relative (it resolves against
        # `dev.py`'s working directory), and this stage runs from `packages/tools/`.
        pins = json.loads((REPO_ROOT / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
        node = installed_executable(home, "node")
        answered = subprocess.run([str(node), "--version"], capture_output=True, text=True, encoding="utf-8")
        assert answered.returncode == 0, answered.stdout + answered.stderr
        assert answered.stdout.strip() == "v" + pins["node"]["version"]

        version_dir = home / INSTALL.VERSIONS_DIRNAME / ARTIFACTS.read_version(REPO_ROOT)
        if node.is_symlink():
            assert os.readlink(node) == "../runtime/node/bin/node"
            assert node.resolve() == (version_dir / "runtime" / "node" / "bin" / "node").resolve()
        assert sorted(path.name for path in (version_dir / "runtime").iterdir()) == ["node"], (
            "version-free directories, no likec4 tree, and no staging directory left behind"
        )
        manifests = list(version_dir.rglob("swcraft_tools/writer/diagrams/elkjs/package.json"))
        assert len(manifests) == 1, manifests
        assert json.loads(manifests[0].read_text(encoding="utf-8"))["version"] == pins["elkjs"]["version"]

    def test_the_installed_generator_reports_the_release_version(self, archive_install: Path) -> None:
        """The specimen generator's console script sits beside ``swcraft`` and answers with the release version.

        Not reached: whether the generator's output is what the specimens pin (``test_archive_specimen_generator.py``).
        """
        home = archive_install
        version = ARTIFACTS.read_version(REPO_ROOT)
        generator = installed_executable(home, "swcraft-specimens")
        result = subprocess.run([str(generator), "--version"], capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.split() == ["swcraft-specimens", version]
        version_dir = (home / INSTALL.VERSIONS_DIRNAME / version).resolve()
        assert version_dir in generator.resolve().parents, "installed into the version's own venv"

    def test_a_newer_install_replaces_the_generator_with_its_own(
        self, disposable_archive_install: Path, workstation_archive_unpacked: Path, tmp_path: Path
    ) -> None:
        """An install over an older one replaces ``swcraft-specimens`` by construction.

        A fixture newer ``swcraft-agent`` and a fixture newer ``swcraft-specimens`` are added
        to a copy of the wheelhouse (its ``PLATFORM.json`` travels with it) and installed with
        ``--source``. ``current`` switches to the new venv, the old version directory is
        removed, and ``current/bin/swcraft-specimens`` resolves inside ``versions/<new>/`` and
        answers the newer version: the old generator left with the old SWCraft. What it does
        not reach: an upgrade between two real releases, which no test has.
        """
        home = disposable_archive_install
        version = ARTIFACTS.read_version(REPO_ROOT)
        newer = "99.0.0"
        wheels = tmp_path / "wheels"
        shutil.copytree(workstation_archive_unpacked / INSTALL.WHEELS_DIRNAME, wheels)
        _fixture_agent_wheel(wheels, newer, f"swcraft-mcp=={version}")
        _fixture_generator_wheel(wheels, newer)
        result = subprocess.run(
            [
                sys.executable,
                str(workstation_archive_unpacked / "install.py"),
                "--home",
                str(home),
                "--python",
                sys.executable,
                "--source",
                str(wheels),
                "--version",
                newer,
                "--no-path",
                "--no-vsix",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 0, result.stdout + result.stderr
        new_dir = (home / INSTALL.VERSIONS_DIRNAME / newer).resolve()
        assert sorted(path.name for path in (home / INSTALL.VERSIONS_DIRNAME).iterdir()) == [newer]
        assert (home / INSTALL.CURRENT_LINK_NAME).resolve() == new_dir
        generator = installed_executable(home, "swcraft-specimens")
        assert new_dir in generator.resolve().parents, f"{generator} resolves to {generator.resolve()}"
        answered = subprocess.run([str(generator), "--version"], capture_output=True, text=True, encoding="utf-8")
        assert answered.returncode == 0, answered.stdout + answered.stderr
        assert answered.stdout.split() == ["swcraft-specimens", newer]

    def test_the_real_archive_installs_through_its_wrapper_with_no_python_named(
        self, workstation_archive_unpacked: Path, tmp_path: Path
    ) -> None:
        """The wrapper installs the real archive with no ``--python`` named; every other install passes one.

        The wrapper -- ``swcraft_install.sh``, or ``swcraft_install.cmd`` through ``cmd.exe`` on Windows -- checks the
        carried Python, unpacks its bootstrap copy and runs ``install.py`` on it; the venv is built on the
        installation's own unpacked copy, which ``pyvenv.cfg`` names. A copy of the archive is used, because the
        wrapper writes ``.bootstrap/`` into it.

        The console stays quiet: the wrapper's ``preparing the installer ... done``, then one numbered ``done`` line
        per step -- eight on the fresh install, seven on the repair, which builds no venv -- and none of pip's output,
        which is in ``install.log``.

        Not reached: any platform but this one, a machine with no Python at all, and the lines rendered live in an
        interactive console.
        """
        unpacked = tmp_path / "archive"
        shutil.copytree(workstation_archive_unpacked, unpacked)
        home = tmp_path / "SWCraft"
        wrapper = (
            ["cmd.exe", "/c", str(unpacked / "swcraft_install.cmd")]
            if os.name == "nt"
            else [
                "/bin/sh",
                str(unpacked / "swcraft_install.sh"),
            ]
        )
        result = subprocess.run(
            [*wrapper, "--home", str(home), "--no-path", "--no-vsix"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=dict(os.environ, SWCRAFT_NO_PAUSE="1"),
        )
        assert result.returncode == 0, result.stdout + result.stderr
        self._assert_the_quiet_console(result.stdout, total=8)
        # On Windows the locked `.bootstrap` is the wrapper's to remove; on POSIX the removal succeeds. Either way no
        # stdout line names it.
        assert [line for line in result.stdout.splitlines() if ".bootstrap" in line] == [], result.stdout

        version = ARTIFACTS.read_version(REPO_ROOT)
        answered = subprocess.run(
            [str(installed_executable(home, "swcraft")), "--version"], capture_output=True, text=True, encoding="utf-8"
        )
        assert answered.returncode == 0 and answered.stdout.strip().endswith(version), answered.stdout
        version_dir = home / INSTALL.VERSIONS_DIRNAME / version
        carried = INSTALL.installed_python(version_dir, os.name)
        assert Path(carried).is_file()
        config = {
            key.strip(): value.strip()
            for key, _, value in (
                line.partition("=") for line in (version_dir / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
            )
        }
        assert Path(config["home"]).resolve() == Path(carried).parent.resolve(), (
            "the venv is built on the installation's own copy of the carried Python"
        )
        pins = json.loads((REPO_ROOT / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
        reported = subprocess.run(
            [str(installed_executable(home, "python")), "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert reported.stdout.strip() == pins["python"]["version"], reported.stdout + reported.stderr
        # On Windows the interpreter running the installer lives inside `.bootstrap` until `install.py` exits, so the
        # `.cmd` wrapper removes it afterwards.
        assert not (unpacked / ".bootstrap").exists(), "the bootstrap copy is gone once the wrapper returns"

        # A repair on the carried Python: the same wrapper unpacks both runtime trees again beside the ones in place
        # -- renamed aside, never deleted first -- and the installation still answers.
        again = subprocess.run(
            [*wrapper, "--home", str(home), "--no-path", "--no-vsix"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=dict(os.environ, SWCRAFT_NO_PAUSE="1"),
        )
        assert again.returncode == 0, again.stdout + again.stderr
        self._assert_the_quiet_console(again.stdout, total=7)
        logged = (home / INSTALL.LOG_FILENAME).read_text(encoding="utf-8", errors="replace").splitlines()
        # The one pip call names `swcraft-agent` and, after it, the specimen generator, so the
        # line is found by the item, never by how it ends.
        pip_lines = [line for line in logged if line.startswith("$ ") and f"swcraft-agent=={version}" in line.split()]
        assert len(pip_lines) == 1 and "--force-reinstall" in pip_lines[0], logged
        assert f"swcraft-specimens=={version}" in pip_lines[0].split(), pip_lines[0]
        assert any(line.startswith("Successfully installed") for line in logged), "pip's own output is in the log"
        answered = subprocess.run(
            [str(installed_executable(home, "swcraft")), "--version"], capture_output=True, text=True, encoding="utf-8"
        )
        assert answered.returncode == 0 and answered.stdout.strip().endswith(version), answered.stdout
        runtime = sorted(path.name for path in (version_dir / "runtime").iterdir())
        if os.name == "nt":
            assert {"node", "python"} <= set(runtime), runtime
        else:
            assert runtime == ["node", "python"], "no staging or superseded tree left behind"

    @pytest.mark.skipif(os.name != "nt", reason="the batch wrapper runs under cmd.exe, on Windows only")
    def test_the_cmd_wrapper_returns_the_installers_own_failing_code(
        self, workstation_archive_unpacked: Path, tmp_path: Path
    ) -> None:
        """A failing installer's own exit code passes through the ``.cmd`` wrapper, and nothing pauses after it.

        argparse's usage error exits 2, which is neither of the wrapper's own codes. An unknown option is refused
        before anything is installed. The four files the wrapper reads are copied, because a run writes
        ``.bootstrap/`` beside the wrapper and the unpacked archive is shared.
        """
        unpacked = tmp_path / "archive"
        for member in ("swcraft_install.cmd", "install.py", "SHA256SUMS", "runtime/python.tar.gz"):
            (unpacked / member).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(workstation_archive_unpacked / member, unpacked / member)
        environment = {key: value for key, value in os.environ.items() if key.upper() != "SWCRAFT_NO_PAUSE"}
        result = subprocess.run(
            ["cmd.exe", "/c", str(unpacked / "swcraft_install.cmd"), "--no-such-option"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=environment,
        )
        assert result.returncode == 2, result.stdout + result.stderr
        assert result.stdout.splitlines() == [PREPARED], result.stdout
        assert "--no-such-option" in result.stderr, result.stderr
        assert not (unpacked / ".bootstrap").exists(), "the bootstrap copy is gone once the wrapper returns"

    @staticmethod
    def _assert_the_quiet_console(stdout: str, *, total: int) -> None:
        """The wrapper's line first, then ``1/N`` .. ``N/N`` each ``done``, and none of pip's output."""
        lines = stdout.splitlines()
        assert lines[0] == PREPARED, stdout
        numbered = [
            match
            for match in (re.fullmatch(r"(\d+)/(\d+) .+ \.\.\. (done|failed), \d+ s", line) for line in lines)
            if match
        ]
        assert [(int(match.group(1)), int(match.group(2)), match.group(3)) for match in numbered] == [
            (index, total, "done") for index in range(1, total + 1)
        ], stdout
        assert lines[1].startswith("Installing SWCraft ") and lines[2] == numbered[0].group(0), stdout
        assert not any(line.startswith(("Collecting", "Successfully installed")) for line in lines), stdout

    def test_uninstall_leaves_no_home_and_never_reaches_code(
        self, disposable_archive_install: Path, workstation_archive_unpacked: Path, tmp_path: Path
    ) -> None:
        """An uninstall of the real installation leaves no home and never runs ``code``.

        A fake ``code`` first on the subprocess' ``PATH`` writes a marker when run, so a ``--no-vsix`` that stopped
        applying to ``--uninstall`` would show. The registry half cannot be witnessed on this platform; it is
        :meth:`TestMain.test_uninstall_touches_neither_code_nor_the_registry`.
        """
        home = disposable_archive_install
        marker = tmp_path / "code-was-run"
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        fake_code = fake_bin / "code"
        fake_code.write_text(f'#!/bin/sh\necho "$@" >> "{marker}"\n', encoding="utf-8", newline="\n")
        fake_code.chmod(0o755)
        environment = dict(os.environ)
        environment["PATH"] = str(fake_bin) + os.pathsep + environment.get("PATH", "")
        result = subprocess.run(
            [
                sys.executable,
                str(workstation_archive_unpacked / "install.py"),
                "--home",
                str(home),
                "--uninstall",
                "--no-path",
                "--no-vsix",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=environment,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert not home.exists()
        assert not marker.exists(), "--no-vsix applies to --uninstall: code must not be run"
