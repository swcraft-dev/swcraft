"""The `swcraft` CLI as a whole: its output streams, the toolchain pin, load refusals, the parse cache, the guard."""

from __future__ import annotations

import ast
import codecs
import inspect
import io
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import swcraft_tools.env as env_module
import yaml
from cli_projects import GATE_SUCCESS_LINES, assert_the_pin_refusal, write_application_swc, write_pinned_project
from fixed_uuids import minted
from guide_fixtures import help_links_constant
from model_files import write_project_manifest
from parser_support import parser_subcommand_options
from repo_paths import REPO_ROOT
from swcraft_tools import cli
from swcraft_tools._version import __version__
from swcraft_tools.cli import handover, main, project_args
from swcraft_tools.cli.dispatch import build_parser
from swcraft_tools.guide_reference import cli as guide_reference_cli
from swcraft_tools.project import require_project

# The CLI's own output on a redirected stream


#: The environment that makes a child's *undeclared* stdout and stderr resolve a
#: non-UTF-8 codec -- the state a redirected run is in on a Windows host, where only
#: a real console gets the console API's UTF-8.
#:
#: The environment, not a monkeypatch: a child's `sys.stdout` is built in C before
#: any of our code runs. Each variable is load-bearing:
#:
#: - `LC_ALL=C` makes the preferred encoding `ANSI_X3.4-1968`.
#: - `PYTHONCOERCECLOCALE=0` stops PEP 538's C-locale coercion to `C.UTF-8`.
#: - `PYTHONUTF8=0` stops PEP 540's UTF-8 Mode, on by default under the C locale.
#:
#: `PYTHONIOENCODING` is deliberately absent: the product would then only have to beat
#: an explicit request rather than a locale fallback, which is not the defect.
#:
#: **What this does not reach.** It is a locale simulation, not Windows: nothing about
#: the console API, code page 437, or which bytes that platform writes. On a Windows
#: host the same runs are in that state with no environment at all.
_NON_UTF8_STREAM_ENV = {
    "LC_ALL": "C",
    "PYTHONCOERCECLOCALE": "0",
    "PYTHONUTF8": "0",
}


#: The validator's advice, verbatim, em dash included: the identifier rule's
#: sentence, `validator/events.py::_identifier_issue`'s `Rename '…' — for example
#: to …`. The witness is an error because no warning sentence carries a non-ASCII
#: character.
_EM_DASH_ADVICE = (
    "SWC 'Bad-Swc' in the swc layer is not a legal AUTOSAR Identifier: must be an AUTOSAR Identifier matching "
    "[a-zA-Z][a-zA-Z0-9_]* (a letter first, then letters, digits or underscores only). Rename 'Bad-Swc' — for "
    "example to 'Bad_Swc' ('swcraft impact \"Bad-Swc\"' lists what references it)."
)


#: The one warning `_unallocated_requirement_project` carries, verbatim.
_UNALLOCATED_WARNING = (
    "Requirement 'REQ_ALONE' is satisfied by no element: add `satisfies: [REQ_ALONE@1]` on the component, "
    "port, runnable, composition, interface, task or hardware element that realizes it."
)


#: What an ASCII stream does to that em dash: `stderr`'s `errors="backslashreplace"`
#: falsifies the message into a literal escape. Named so the failure says which went wrong.
_BACKSLASH_ESCAPED_EM_DASH = "\\u2014"


def _run_cli_with_pipes(argv: list[str], *, env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
    """Run the `swcraft` CLI as a child with both streams on pipes, in bytes.

    Not `text=True`: it would decode with this parent's codec and hide the thing under test.
    """
    return subprocess.run(
        [sys.executable, "-m", "swcraft_tools.cli", *argv],
        capture_output=True,
        env={**os.environ, **env},
        cwd=str(REPO_ROOT),
    )


class TestCliStreamEncoding:
    """`swcraft` output survives a redirected non-UTF-8 stream.

    Invisible from a console: `swcraft check-model > log` wrote cp1252 bytes for a message
    the toolchain reads as UTF-8, and `swcraft --help > usage.txt` exited 1 with
    `UnicodeEncodeError`. An oracle on Linux too; none is `skipif`ed to Windows, since the
    mechanism can be created outright.
    """

    @staticmethod
    def _one_swc_project(tmp_path: Path, swc: str, *, placed: bool = True, requirement: bool = False) -> Path:
        """A project of one SWC *swc* that satisfies no requirement, a processor and a root composition.

        Seeded so that nothing but what a case names is a finding. *placed* puts the SWC in
        the root (an unplaced `Bad-Swc` is one identifier error, a placed one two: the member
        name is judged too); *requirement* adds `REQ_ALONE`, which nothing satisfies --
        `trace.requirement-unallocated`'s one warning.
        """
        manifest = write_project_manifest(tmp_path)
        model = tmp_path / "model"
        members = [minted({"name": swc, "type": swc})] if placed else []
        documents: list[tuple[str, dict[str, Any]]] = [
            (
                f"swc/{swc}.yaml",
                minted({"name": swc, "type": "application", "handle_termination_and_restart": "no_support"}),
            ),
            ("hardware/CPU.yaml", {"name": "CPU", "kind": "processor"}),
            (
                "compositions/Root.yaml",
                minted({"name": "Root", "title": "Root composition", "root": True, "members": members}),
            ),
        ]
        if requirement:
            documents.append(
                (
                    "requirements/REQ_ALONE.yaml",
                    {
                        "id": "REQ_ALONE",
                        "title": "Alone",
                        "description": "Nothing satisfies this requirement.",
                        "version": 1,
                        "source": "architecture",
                    },
                )
            )
        for relative, document in documents:
            path = model / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")
        return manifest

    def test_the_forced_locale_actually_reaches_the_child(self) -> None:
        """The environment changes the child's streams, so the assertions below are not blind.

        Asserts the mechanism, not a codec name: on Windows the variables do nothing and the
        stream is already cp1252.
        """
        probe = "import sys; print(sys.flags.utf8_mode, sys.stdout.encoding)"
        completed = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            env={**os.environ, **_NON_UTF8_STREAM_ENV},
        )
        utf8_mode, _, encoding = completed.stdout.decode("ascii").strip().partition(" ")
        assert utf8_mode == "0", "PYTHONUTF8=0 did not take; UTF-8 Mode would mask everything below"
        codec = codecs.lookup(encoding.strip()).name
        assert codec != "utf-8", f"the child's redirected stdout is {codec}; the harness proves nothing"
        # Not "the codec cannot represent it": cp1252 has the em dash at 0x97, and one
        # wrong byte in a UTF-8 file is the worse failure.
        assert "—".encode(codec, errors="backslashreplace") != b"\xe2\x80\x94"

    def test_check_model_advice_reaches_a_redirected_stderr_as_utf8(self, tmp_path: Path) -> None:
        """`check-model > log 2>&1`: an identifier refusal exits 1, stdout empty, its advice UTF-8 on stderr."""
        manifest = self._one_swc_project(tmp_path, "Bad-Swc", placed=False)

        completed = _run_cli_with_pipes(["check-model", "--project", str(manifest)], env=_NON_UTF8_STREAM_ENV)

        stderr = completed.stderr.decode("utf-8")
        assert completed.returncode == 1, stderr
        assert stderr.splitlines() == [f"  ERROR: {_EM_DASH_ADVICE}", "1 error(s), 0 warning(s)."], stderr
        assert _BACKSLASH_ESCAPED_EM_DASH not in stderr, stderr
        # A refused run prints nothing on stdout; stdout's non-ASCII witness is
        # `test_help_text_reaches_a_redirected_stdout_as_utf8` below.
        assert completed.stdout == b""

    @pytest.mark.parametrize("command", ["check-model", "validate"])
    def test_the_flag_refuses_the_real_warning_through_the_pipes(self, command: str, tmp_path: Path) -> None:
        """`--warnings-as-errors` over a warning the real composer emitted, through the pipes: exit 1, stdout empty.

        `validate` generates nothing: no `dist/`, so no `model_old.arxml`. The component
        beside the requirement satisfies nothing too, and the one warning is the requirement's.
        """
        manifest = self._one_swc_project(tmp_path, "OrphanSwc", requirement=True)

        completed = _run_cli_with_pipes(
            [command, "--project", str(manifest), "--warnings-as-errors"], env=_NON_UTF8_STREAM_ENV
        )

        stderr = completed.stderr.decode("utf-8")
        assert completed.returncode == 1, stderr
        assert stderr.splitlines() == [
            f"  WARNING: {_UNALLOCATED_WARNING}",
            "0 error(s), 1 warning(s).",
            "Error: 1 warning(s) treated as errors (--warnings-as-errors).",
        ]
        assert "OrphanSwc" not in stderr
        assert completed.stdout == b""
        assert not (tmp_path / "dist").exists()

    @pytest.mark.parametrize("command", ["check-model", "validate"])
    def test_a_warnings_only_run_without_the_flag_passes_through_the_pipes(self, command: str, tmp_path: Path) -> None:
        """The same model without `--warnings-as-errors`: the warning is listed, the success line printed, exit 0."""
        manifest = self._one_swc_project(tmp_path, "OrphanSwc", requirement=True)

        completed = _run_cli_with_pipes([command, "--project", str(manifest)], env=_NON_UTF8_STREAM_ENV)

        stderr = completed.stderr.decode("utf-8")
        assert completed.returncode == 0, stderr
        assert stderr.splitlines() == [f"  WARNING: {_UNALLOCATED_WARNING}", "0 error(s), 1 warning(s)."]
        assert completed.stdout.decode("utf-8").splitlines()[-1] == GATE_SUCCESS_LINES[command]

    @pytest.mark.parametrize("command", ["check-model", "validate"])
    def test_the_flag_accepts_a_component_that_satisfies_no_requirement(self, command: str, tmp_path: Path) -> None:
        """An unlinked component is no finding: under the flag exit 0, stderr empty, and `validate` writes the ARXML."""
        manifest = self._one_swc_project(tmp_path, "OrphanSwc")

        completed = _run_cli_with_pipes(
            [command, "--project", str(manifest), "--warnings-as-errors"], env=_NON_UTF8_STREAM_ENV
        )

        stderr = completed.stderr.decode("utf-8")
        assert completed.returncode == 0, stderr
        assert stderr == ""
        stdout = completed.stdout.decode("utf-8").splitlines()
        assert stdout[-1] == GATE_SUCCESS_LINES[command]
        assert (tmp_path / "dist" / "model.arxml").is_file() is (command == "validate")

    def test_help_text_reaches_a_redirected_stdout_as_utf8(self) -> None:
        """`swcraft --help > usage.txt`: the parser's em dash reaches stdout as UTF-8.

        It writes from inside `parse_args()`, which is why `force_utf8_streams()` is the first
        statement of `main()`.
        """
        in_process = build_parser().format_help()
        assert "—" in in_process, "the parser's help text lost its non-ASCII; this test now proves nothing"

        completed = _run_cli_with_pipes(["--help"], env=_NON_UTF8_STREAM_ENV)

        assert completed.returncode == 0
        stdout = completed.stdout.decode("utf-8")
        assert "—" in stdout, stdout
        assert _BACKSLASH_ESCAPED_EM_DASH not in stdout, stdout

    @pytest.mark.parametrize(
        "entry_point",
        [
            REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools" / "entry.py",
            REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools" / "cli" / "dispatch.py",
            REPO_ROOT / "packages" / "agent" / "src" / "swcraft_agent" / "cli.py",
        ],
        ids=["swcraft", "swcraft-module-form", "swcraft-agent"],
    )
    def test_both_entry_points_reconfigure_before_anything_can_print(self, entry_point: Path) -> None:
        """All three entry points' `main()` call `force_utf8_streams()` first.

        Pinned on the source because the agent host has no end-to-end oracle here (it needs an
        LLM and an MCP server); anything that prints or exits before the call would be unfixed.
        """
        tree = ast.parse(entry_point.read_text(encoding="utf-8"))
        mains = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main"]
        assert len(mains) == 1, f"{entry_point} has {len(mains)} module-level `main` definitions"

        body = mains[0].body
        if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            body = body[1:]  # the docstring
        first = body[0]
        assert (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Call)
            and isinstance(first.value.func, ast.Name)
            and first.value.func.id == "force_utf8_streams"
        ), f"{entry_point}: `main()` must call force_utf8_streams() first; it starts with {ast.dump(first)[:120]}"


class TestForceUtf8StreamsDegrades:
    """What happens when a stream cannot be reconfigured.

    A CLI that raises while printing an error message is worse than one that prints an
    approximation that still names the element to fix.
    """

    def test_a_stream_without_reconfigure_is_left_alone(self, monkeypatch) -> None:
        """An `io.StringIO` is what a test substitutes, and it has no `reconfigure`."""
        substitute = io.StringIO()
        monkeypatch.setattr(sys, "stdout", substitute)

        env_module.force_utf8_streams()  # must not raise

        substitute.write("—")
        assert substitute.getvalue() == "—"

    def test_a_stream_whose_reconfigure_raises_does_not_break_main(self, monkeypatch) -> None:
        """`reconfigure` raising on a detached buffer does not stop the `print()` after it."""

        class _Hostile(io.StringIO):
            def reconfigure(self, **kwargs: Any) -> None:
                raise ValueError("underlying buffer has been detached")

        substitute = _Hostile()
        monkeypatch.setattr(sys, "stderr", substitute)

        env_module.force_utf8_streams()  # must not raise

        print("  ERROR: still printed", file=sys.stderr)
        assert substitute.getvalue() == "  ERROR: still printed\n"


# The toolchain pin


#: The read-only six, each with the argv that makes it produce an answer.
_READ_ONLY_INVOCATIONS = {
    "list": ["list"],
    "diff": ["diff"],
    "impact": ["impact", "ISpeed"],
    "metrics": ["metrics"],
    "resource-report": ["resource-report"],
    "query": ["query", "swc"],
}


#: The commands that write, gate or hand the project to another process, each with the
#: argv that reaches the check. Keyed by invocation: `import component` and `import model`
#: reach the pin down different paths (:func:`cli.project_args.resolve_project` and
#: :func:`cli.project_args.check_toolchain_pin_of`).
#:
#: The `import` forms name a source file that does not exist, so the run must fail on the
#: pin, which is checked first. `mcp-serve` is here because the refusal must precede the exec.
_WRITING_INVOCATIONS = {
    "generate": ["generate", "arxml"],
    "validate": ["validate"],
    "check-model": ["check-model"],
    "clean-outputs": ["clean-outputs"],
    "import component": ["import", "component", "--source", "no-such-export.arxml"],
    "import model": ["import", "model", "--source", "no-such-export.arxml"],
    "import requirements": ["import", "requirements", "--source", "no-such-needs.json"],
    "mcp-serve": ["mcp-serve"],
    # The `import` forms' reason: the configuration file does not exist, and the run
    # must fail on the pin, which is checked before the file is read.
    "experiment": ["experiment", "allocation", "--config", "no-such-config.yaml"],
    # It writes its report and can gate a pipeline with `--fail-on`, so a mismatch refuses.
    "change-report": ["change-report", "--no-diagrams"],
    # It writes the passport, which should describe the release the manifest pins.
    "passport": ["passport"],
    # It writes `uuid` values into the model through the editing engine.
    "uuid": ["uuid", "assign"],
    # Its apply action writes the model, so a mismatch refuses the view too.
    "links": ["links", "view"],
}


class TestToolchainPin:
    """`toolchain_version` against the running toolchain.

    A command that **writes or gates** refuses a project pinned to another release before it
    writes anything. The **read-only six** report the same sentence on stderr and answer
    anyway: their guide sentence promises success whenever the project could be read, and a
    pin mismatch is not a failure to read.

    Not here: whether the pin is newer or older. The check is equality, and the sentence
    names both versions.
    """

    def test_a_matching_pin_is_silent_and_the_command_writes(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_pinned_project(tmp_path, __version__)
        monkeypatch.setattr("sys.argv", ["swcraft", "generate", "arxml", "--project", str(manifest)])

        main()

        assert "toolchain_version" not in capsys.readouterr().err
        assert (tmp_path / "dist" / "model.arxml").is_file()

    def test_a_project_without_the_field_is_unchanged(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Every manifest authored before the field existed pins nothing."""
        manifest = write_pinned_project(tmp_path, None)
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])

        main()

        captured = capsys.readouterr()
        assert "toolchain_version" not in captured.err
        assert "SpeedSwc" in captured.out

    @pytest.mark.parametrize("command", sorted(_WRITING_INVOCATIONS))
    def test_a_mismatched_pin_stops_a_writing_command(self, tmp_path: Path, monkeypatch, capsys, command: str) -> None:
        manifest = write_pinned_project(tmp_path, "9.9.9")
        monkeypatch.setattr("sys.argv", ["swcraft", *_WRITING_INVOCATIONS[command], "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert_the_pin_refusal(capsys.readouterr().err, command)

    def test_the_refusal_line_opens_with_the_extensions_pin_prefix(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The refusal line opens with the extension's ``PIN_REFUSAL_PREFIX``, read from ``helpLinks.ts``.

        A reworded refusal fails here rather than silently dropping the *Learn more* button.
        Does not reach ``passport``'s withheld sentence, which the extension never runs; the
        ``Warning:`` form must not match.
        """
        literal = help_links_constant("PIN_REFUSAL_PREFIX")
        found = re.fullmatch(r'"([^"]+)"', literal)
        assert found is not None, f"helpLinks.ts declares PIN_REFUSAL_PREFIX as one string literal: {literal}"
        prefix = found.group(1)
        manifest = write_pinned_project(tmp_path, "9.9.9")
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        with pytest.raises(SystemExit):
            main()

        error = capsys.readouterr().err
        assert error.startswith(prefix), error

        # The read-only form on the same project: its `Warning:` line must not
        # match, or a read-only command's notification would offer the button.
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])
        main()
        warning = capsys.readouterr().err
        assert warning.startswith("Warning:") and "9.9.9" in warning, warning
        assert not any(line.startswith(prefix) for line in warning.splitlines()), warning

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["import", "model", "--source", "no-such-export.arxml", "--update"], "--update applies only"),
            (["import", "model"], "--source is required"),
            (["import", "component"], "--source is required"),
            (["import", "requirements"], "--source is required"),
            (["import", "requirements", "--source", "x.json", "--force"], "--force applies only to 'import model'"),
            (["import", "component", "--packages", "P", "--source", "x.arxml"], "--packages/--force apply only"),
            (
                ["import", "model", "--source", "x.arxml", "--replace-access-lists"],
                "--replace-access-lists applies only to 'import component'",
            ),
            (
                ["import", "component", "--source", "x.arxml", "--replace-access-lists"],
                "--replace-access-lists applies only with --update",
            ),
            # The positive control: `cmd_query` already refused before resolving the project.
            # Only the shapes `_refuse_unanswerable_argv` knows are decided that early.
            (["query", "swc", "--dependents", "ISpeed"], "either a LAYER to slice"),
        ],
    )
    def test_an_unanswerable_argv_is_refused_before_the_pin_is_read(
        self, tmp_path: Path, monkeypatch, capsys, argv: list[str], expected: str
    ) -> None:
        """One ordering for every command: argv first, then the project.

        Guards a defect: the rhapsody branch of `cmd_import` checked the pin above its usage
        refusals, so the message depended on a field the user did not write.

        Does not reach the exit code (1 either way) or a well-formed command line, where the
        pin is the only refusal left.
        """
        manifest = write_pinned_project(tmp_path, "9.9.9")
        monkeypatch.setattr("sys.argv", ["swcraft", *argv, "--project", str(manifest)])

        with pytest.raises(SystemExit):
            main()

        error = capsys.readouterr().err
        assert expected in error, error
        assert "9.9.9" not in error, (
            f"`swcraft {' '.join(argv)}` reported the toolchain pin for a command line it cannot "
            f"answer at all; the argv refusal comes first, whatever project it was pointed at:\n{error}"
        )

    def test_the_writing_command_is_stopped_before_it_writes(self, tmp_path: Path, monkeypatch) -> None:
        """The half a message cannot state: before any output and before any write."""
        manifest = write_pinned_project(tmp_path, "9.9.9")
        (tmp_path / "dist").mkdir(exist_ok=True)
        (tmp_path / "dist" / "keep.txt").write_text("still here", encoding="utf-8")
        for argv in (["generate", "arxml"], ["clean-outputs"]):
            monkeypatch.setattr("sys.argv", ["swcraft", *argv, "--project", str(manifest)])
            with pytest.raises(SystemExit):
                main()

        assert (tmp_path / "dist" / "keep.txt").is_file(), "clean-outputs deleted despite the refusal"
        assert not (tmp_path / "dist" / "model.arxml").exists(), "generate wrote despite the refusal"

    @pytest.mark.parametrize("command", sorted(_READ_ONLY_INVOCATIONS))
    def test_a_mismatched_pin_still_answers_a_read_only_command(
        self, tmp_path: Path, monkeypatch, capsys, command: str
    ) -> None:
        manifest = write_pinned_project(tmp_path, "9.9.9")
        monkeypatch.setattr("sys.argv", ["swcraft", *_READ_ONLY_INVOCATIONS[command], "--project", str(manifest)])

        main()  # must not raise SystemExit

        captured = capsys.readouterr()
        assert "9.9.9" in captured.err and __version__ in captured.err
        assert captured.out.strip(), f"`swcraft {command}` reported the pin and then answered nothing"

    def test_both_sides_report_one_sentence(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The refusal and the warning differ in what follows, never in what they say."""
        manifest = write_pinned_project(tmp_path, "9.9.9")

        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])
        main()
        advisory = capsys.readouterr().err

        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])
        with pytest.raises(SystemExit):
            main()
        refusal = capsys.readouterr().err

        sentence = cli.toolchain_pin_problem(require_project(str(manifest)))
        assert sentence is not None
        assert sentence in advisory and sentence in refusal
        assert advisory.replace("Warning: ", "") == refusal.replace("Error: ", "")

    def test_mcp_serve_checks_before_its_exec(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_pinned_project(tmp_path, "9.9.9")
        monkeypatch.setattr("sys.argv", ["swcraft", "mcp-serve", "--project", str(manifest)])

        with patch("os.execvp") as execvp:
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        execvp.assert_not_called()
        assert "9.9.9" in capsys.readouterr().err

    def test_agent_checks_the_project_in_its_own_remainder(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The remainder is another program's command line, and `--project` in it is still this project."""
        manifest = write_pinned_project(tmp_path, "9.9.9")
        monkeypatch.setattr("sys.argv", ["swcraft", "agent", "chat", "--project", str(manifest), "--scoped"])

        with patch("os.execvp") as execvp:
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        execvp.assert_not_called()
        assert "9.9.9" in capsys.readouterr().err

    def test_agent_checks_the_project_spelled_with_an_equals_sign(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """``--project=P`` is found too: losing that branch would silently skip the pin check."""
        manifest = write_pinned_project(tmp_path, "9.9.9")
        monkeypatch.setattr("sys.argv", ["swcraft", "agent", "chat", f"--project={manifest}", "--scoped"])

        with patch("os.execvp") as execvp:
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        execvp.assert_not_called()
        assert "9.9.9" in capsys.readouterr().err

    def test_agent_does_not_read_a_project_past_the_passthrough_separator(self, tmp_path: Path, monkeypatch) -> None:
        """Past a bare ``--`` a ``--project`` is the assistant's passthrough: not read, and the exec happens."""
        manifest = write_pinned_project(tmp_path, "9.9.9")
        monkeypatch.setattr("sys.argv", ["swcraft", "agent", "chat", "--", "--project", str(manifest)])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: True)

        with patch("os.execvp") as execvp:
            main()

        execvp.assert_called_once()

    def test_agent_with_no_project_in_its_remainder_still_execs(self, monkeypatch) -> None:
        """Nothing to check: an empty or `--project`-less remainder is the assistant's own answer."""
        monkeypatch.setattr("sys.argv", ["swcraft", "agent", "chat"])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: True)

        with patch("os.execvp") as execvp:
            main()

        execvp.assert_called_once()

    def test_a_matching_pin_lets_the_exec_happen(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_pinned_project(tmp_path, __version__)
        monkeypatch.setattr("sys.argv", ["swcraft", "mcp-serve", "--project", str(manifest)])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: True)

        with patch("os.execvp") as execvp:
            main()

        execvp.assert_called_once()

    def test_a_manifest_the_exec_commands_cannot_read_is_left_to_the_program_they_hand_it_to(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """An unreadable manifest is left to the server or assistant it is handed to, by decision.

        A refusal here would move that report into the wrong process, so the check answers only
        when the manifest parses.
        """
        monkeypatch.setattr("sys.argv", ["swcraft", "mcp-serve", "--project", str(tmp_path / "nope.yaml")])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: True)

        with patch("os.execvp") as execvp:
            main()

        execvp.assert_called_once()

    def test_the_advisory_commands_are_the_generated_pages_read_only_ones(self) -> None:
        """The advisory commands equal the generated page's read-only set.

        The `cli` package cannot import `guide_reference.cli`, so the set is written twice and
        this stops the copies drifting.
        """
        assert project_args._PIN_ADVISORY_COMMANDS == set(guide_reference_cli.ALWAYS_EXITS_ZERO) | set(
            guide_reference_cli.REFUSES_AN_UNANSWERABLE_REQUEST
        )

    def test_the_pin_is_the_swcraft_cli_s_and_neither_server_reads_it(self) -> None:
        """The pin is the `swcraft` CLI's, and neither server reads it -- a limit, not an omission.

        `swcraft mcp-serve` and `swcraft agent` check the pin, then exec the *module*
        (:func:`handover._hand_over`). The `swcraft-mcp` / `swcraft-agent` console scripts and
        `python -m swcraft_mcp.server` never pass through the check. Asserted as an absence
        *and* a presence (`swcraft_tools` reads the field), since an absence alone goes green
        on a rename. The release note's § *What the pin does not reach* names this limit; both
        change together.
        """
        readers = sorted(
            path.relative_to(REPO_ROOT).as_posix()
            for root in ("packages/mcp/src", "packages/agent/src", "packages/tools/src")
            for path in (REPO_ROOT / root).rglob("*.py")
            if "toolchain_version" in path.read_text(encoding="utf-8")
        )

        assert readers, "nothing reads toolchain_version at all -- the pin has gone, not moved"
        assert [name for name in readers if not name.startswith("packages/tools/src/")] == [], (
            f"{readers} read toolchain_version outside the swcraft CLI. That is a deliberate boundary: "
            "widening it means updating docs/release-notes/0.7.0.md § 'What the pin does not reach' too"
        )

    def test_every_subcommand_that_takes_a_project_is_in_one_of_the_two_tables(self) -> None:
        """Every subcommand that takes `--project` is in one of the two tables, derived from the parser.

        The tables are hand-written; a subcommand added later that called ``require_project``
        directly would otherwise ignore the pin with every gate green.

        Does **not** reach `swcraft agent`, whose ``argparse.REMAINDER`` declares no
        ``--project``; its two cases above are written by hand.
        """
        declared = {
            name for name, options in parser_subcommand_options(build_parser()).items() if "--project" in options
        }
        covered = {argv[0] for argv in (*_READ_ONLY_INVOCATIONS.values(), *_WRITING_INVOCATIONS.values())}

        assert declared - covered == set(), (
            f"{sorted(declared - covered)} declare --project and are in neither invocation table, so the "
            "toolchain pin is unasserted for them"
        )
        assert covered - declared == set(), (
            f"{sorted(covered - declared)} are in an invocation table and declare no --project; the table "
            "is describing a command line the parser no longer accepts"
        )


@pytest.mark.parametrize("argv", [["impact", "SwcOne"], ["query", "swc"], ["check-model"], ["list"]])
def test_an_unparseable_file_is_named_by_its_full_path_on_the_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    """An unparseable file is named by its full path on the terminal, the user's own.

    MCP clients and host logs get the storage name; ``full_path`` is the CLI's choice of
    ``ElementParseError.render``.
    """
    manifest = write_project_manifest(tmp_path)
    model_root = tmp_path / "model"
    write_application_swc(model_root, "SwcOne")
    broken = model_root / "swc" / "SwcOne.yaml"
    broken.write_text("name: [unclosed\n", encoding="utf-8", newline="\n")
    monkeypatch.setattr("sys.argv", ["swcraft", *argv, "--project", str(manifest)])

    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code != 0
    err = capsys.readouterr().err
    assert f"Error: Invalid SWC YAML in {broken.resolve()}: " in err, err


class TestALoadRefusalIsOneLinePerField:
    """``check-model``'s refusal of a malformed file: one ``Error:`` line per field."""

    @staticmethod
    def _refuse(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        text: str,
        manifest_data: dict | None = None,
    ) -> tuple[Path, list[str]]:
        manifest = write_project_manifest(tmp_path, manifest_data)
        broken = tmp_path / "model" / "tasks" / "Task_bad.yaml"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_text(text, encoding="utf-8", newline="\n")
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])
        with pytest.raises(SystemExit) as exc_info:
            cli.main()
        assert exc_info.value.code == 1
        return broken.resolve(), capsys.readouterr().err.splitlines()

    def test_every_stderr_line_is_error_the_file_the_field_and_the_message(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        broken, lines = self._refuse(
            tmp_path, monkeypatch, capsys, "name: Task_bad\nperiod: .nan\npriority: x\npartition: P\n"
        )
        assert lines == [
            f"Error: Invalid task YAML in {broken}: period: Input should be a finite number",
            f"Error: Invalid task YAML in {broken}: priority: Input should be a valid integer, unable to parse string "
            "as an integer",
        ]

    def test_a_yaml_syntax_error_is_one_line_placed_by_line_and_column(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        broken, lines = self._refuse(tmp_path, monkeypatch, capsys, "name: Task_bad\n  period: [1\n")
        assert lines == [
            f"Error: Invalid task YAML in {broken}: line 2, column 9: mapping values are not allowed in this context"
        ]

    def test_an_undeclared_manifest_key_adds_no_line_to_a_load_refusal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # `manifest.unknown-key` is a finding of a model that loaded: a load refusal stops
        # before it, so the terminal shows the file's fields alone, each under `Error: `.
        manifest = {
            "name": "test-project",
            "schema_version": "1.0",
            "model_root": "model",
            "dist_root": "dist",
            "views_root": "views",
            "outputs": {"arxml": "dist/model.arxml", "needs": "dist/needs.json"},
            "modle_root": "model",
        }
        broken, lines = self._refuse(
            tmp_path, monkeypatch, capsys, "name: Task_bad\nperiod: .nan\npriority: 1\npartition: P\n", manifest
        )
        assert lines == [f"Error: Invalid task YAML in {broken}: period: Input should be a finite number"]


class TestEveryExceptionThatRendersItselfTakesTheFullPathKeyword:
    """Every ``swcraft_tools`` exception with a ``render`` takes the ``full_path`` keyword.

    ``cli.messages.error_text`` calls ``render(full_path=True)`` on any exception with the
    attribute, so one without the keyword would turn a refusal into a ``TypeError``.
    Does not reach a class outside ``swcraft_tools`` or a module not importable on this host.
    """

    def test_every_rendering_exception_class_accepts_full_path(self) -> None:
        import importlib
        import pkgutil

        import swcraft_tools

        rendering: list[str] = []
        refused: list[str] = []
        for module_info in pkgutil.walk_packages(swcraft_tools.__path__, "swcraft_tools."):
            module = importlib.import_module(module_info.name)
            for name, value in vars(module).items():
                if not (isinstance(value, type) and issubclass(value, BaseException)):
                    continue
                if value.__module__ != module.__name__ or not callable(getattr(value, "render", None)):
                    continue
                rendering.append(f"{module.__name__}.{name}")
                if "full_path" not in inspect.signature(value.render).parameters:
                    refused.append(f"{module.__name__}.{name}")

        assert refused == []
        assert len(rendering) >= 8, rendering


class TestEveryCommandStartsFromAnEmptyParseCache:
    """``main`` clears the YAML parse cache once the arguments are parsed, before the command runs.

    The clear keeps one command's working set to the files it reads. A text read before
    ``main`` is parsed again (the clear happened), and the manifest is still held (it came
    first). Does not reach ``--help`` and a usage error, which exit inside ``parse_args()``.
    """

    def test_main_clears_the_parse_cache_before_the_command_runs(self, tmp_path: Path, monkeypatch) -> None:
        from swcraft_tools.yaml_load import load_yaml_document, parse_cache_info

        manifest = write_project_manifest(tmp_path)
        write_application_swc(tmp_path / "model", "SwcOne")
        held_over = "name: HeldOverFromAnEarlierCommand\n"
        load_yaml_document(held_over)
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])

        main()  # must not raise SystemExit

        misses = parse_cache_info().misses
        load_yaml_document(held_over)
        assert parse_cache_info().misses == misses + 1
        hits = parse_cache_info().hits
        load_yaml_document(manifest.read_text(encoding="utf-8"))
        assert parse_cache_info().hits == hits + 1


class TestGuardParser:
    """``swcraft guard``'s one option: ``--host``, Copilot by default, the two hosts the guard speaks."""

    def test_the_host_defaults_to_copilot(self) -> None:
        assert build_parser().parse_args(["guard"]).host == "copilot"

    @pytest.mark.parametrize("host", ["copilot", "codex"])
    def test_each_host_is_accepted_in_both_spellings(self, host: str) -> None:
        parser = build_parser()
        assert parser.parse_args(["guard", "--host", host]).host == host
        assert parser.parse_args(["guard", f"--host={host}"]).host == host

    def test_another_host_is_a_usage_error(self, capsys) -> None:
        with pytest.raises(SystemExit) as raised:
            build_parser().parse_args(["guard", "--host", "other"])
        assert raised.value.code == 2
        assert "invalid choice: 'other'" in capsys.readouterr().err
