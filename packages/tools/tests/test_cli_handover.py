"""The `swcraft mcp-serve` and `swcraft agent` hand-overs to another process (`cli/handover.py`)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from model_files import write_project_manifest
from swcraft_tools.cli import handover, main


class TestCliMcpServe:
    def test_cli_mcp_serve_requires_project(self, monkeypatch) -> None:
        """swcraft mcp-serve with no --project → SystemExit(1)."""
        monkeypatch.setattr("sys.argv", ["swcraft", "mcp-serve"])

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_cli_mcp_serve_checks_swcraft_mcp_importable(self, tmp_path: Path, monkeypatch) -> None:
        """When swcraft_mcp not importable → SystemExit(1) with install hint."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "mcp-serve", "--project", str(manifest)])

        with patch("importlib.util.find_spec", return_value=None):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 1


class TestTheHandoverIsAProcessOnWindows:
    """What ``exec`` means on the two platforms.

    ``swcraft_tools`` may not import ``swcraft_mcp`` or ``swcraft_agent``, so both
    subcommands hand over to ``python -m <module>``. On POSIX ``os.execvp`` keeps the
    process (pipes, PID, lifetime), which a stdio MCP server needs. Windows' ``_execv``
    creates a new process and terminates the caller, so VS Code would see its server die;
    there the handover is a child that is **waited for**, and this process exits with its code.

    Does not reach Windows itself: the branch is driven through
    :func:`handover._exec_replaces_this_process`, so the predicate is asserted separately
    against this host.
    """

    def test_the_predicate_answers_this_host(self) -> None:
        """The one fact the cases below stand on, read from the interpreter itself."""
        assert handover._exec_replaces_this_process() is (os.name != "nt")

    def test_windows_waits_for_the_child_instead_of_replacing_itself(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "mcp-serve", "--project", str(manifest)])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: False)

        with patch("os.execvp") as execvp, patch("subprocess.Popen") as popen:
            popen.return_value.wait.return_value = 3
            with pytest.raises(SystemExit) as exc_info:
                main()

        execvp.assert_not_called()
        assert popen.call_args.args == ([sys.executable, "-m", "swcraft_mcp.server"],)
        assert exc_info.value.code == 3, "the child's exit code is this command's exit code"
        popen.return_value.kill.assert_not_called()

    def test_posix_still_replaces_the_image(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "mcp-serve", "--project", str(manifest)])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: True)

        with patch("os.execvp") as execvp, patch("subprocess.Popen") as popen:
            main()

        popen.assert_not_called()
        assert execvp.call_args.args == (
            sys.executable,
            [sys.executable, "-m", "swcraft_mcp.server"],
        )

    def test_the_manifest_reaches_the_child_through_the_environment(self, tmp_path: Path, monkeypatch) -> None:
        """The waited child inherits ``os.environ``, where ``SWCRAFT_MANIFEST`` is set before the spawn."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "mcp-serve", "--project", str(manifest)])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: False)
        monkeypatch.delenv("SWCRAFT_MANIFEST", raising=False)
        seen = {}

        def record(command, **spawn):
            seen["manifest"] = os.environ.get("SWCRAFT_MANIFEST")
            seen["stdin"] = spawn.get("stdin", "not declared")
            child = MagicMock()
            child.wait.return_value = 0
            return child

        with patch("subprocess.Popen", side_effect=record):
            with pytest.raises(SystemExit):
                main()

        assert seen["manifest"] == str(manifest)
        assert seen["stdin"] is None, "the child inherits the pipe VS Code writes into, and says so"

    def test_the_agent_handover_takes_the_same_branch(self, tmp_path: Path, monkeypatch) -> None:
        """``swcraft agent`` execs for the same reason, and breaks the same way."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "agent", "chat", "--project", str(manifest)])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: False)

        with patch("os.execvp") as execvp, patch("subprocess.Popen") as popen:
            popen.return_value.wait.return_value = 0
            with pytest.raises(SystemExit) as exc_info:
                main()

        execvp.assert_not_called()
        assert popen.call_args.args == (
            [sys.executable, "-m", "swcraft_agent.cli", "chat", "--project", str(manifest)],
        )
        assert exc_info.value.code == 0

    def test_an_interrupt_at_the_console_does_not_kill_the_waited_child(self, tmp_path: Path, monkeypatch) -> None:
        """An interrupt at the console does not kill the waited child: it owns its shutdown.

        A Windows console delivers ``CTRL_C_EVENT`` to every attached process; guards a defect
        where ``subprocess.call``'s handler killed the child, lost its exit code and ended in a
        traceback. Driven with a real child that ignores the interrupt and exits 7.

        Does not reach: Windows, and a child that never exits (waited for forever, as an
        ``exec`` would be).
        """
        marker = tmp_path / "child-cleaned-up"
        program = (
            "import signal, sys, time\n"
            "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
            "time.sleep(0.5)\n"
            f"open({str(marker)!r}, 'w', encoding='utf-8').close()\n"
            "sys.exit(7)\n"
        )
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: False)
        real_wait = subprocess.Popen.wait
        interrupted: list[bool] = []

        def wait_once_interrupted(self, timeout=None):
            if not interrupted:
                interrupted.append(True)
                raise KeyboardInterrupt
            return real_wait(self, timeout=timeout)

        monkeypatch.setattr(subprocess.Popen, "wait", wait_once_interrupted)

        with pytest.raises(SystemExit) as exc_info:
            handover._hand_over([sys.executable, "-c", program])

        assert interrupted == [True], "the case is vacuous unless the interrupt was actually delivered"
        assert exc_info.value.code == 7, "the interrupted parent still answers the child's own exit code"
        assert marker.exists(), "the child ran its own shutdown instead of being killed"

    def test_a_windows_status_code_is_normalised_before_it_is_re_exited(self, monkeypatch) -> None:
        """A Windows status code is folded to its signed value before it is re-exited.

        ``Popen.wait()`` returns an unsigned DWORD (``STATUS_CONTROL_C_EXIT`` is
        ``3221225786``), and ``sys.exit`` overflows a 32-bit ``long`` above ``0x7FFFFFFF`` and
        exits ``-1``. Does not reach Windows itself: only the normalisation is driven here.
        """
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: False)
        child = MagicMock()
        child.wait.return_value = 0xC000013A

        with patch("subprocess.Popen", return_value=child):
            with pytest.raises(SystemExit) as exc_info:
                handover._hand_over([sys.executable, "-c", "pass"])

        assert exc_info.value.code == -1073741510, (
            "the caller must read the child's own status, not the unsigned DWORD it arrives as"
        )

    def test_the_ordinary_and_the_posix_signalled_status_pass_through_unchanged(self) -> None:
        """A POSIX signalled status and an ordinary exit pass through: only the unsigned half is folded."""
        assert handover._exit_status_of(0) == 0
        assert handover._exit_status_of(7) == 7
        assert handover._exit_status_of(-2) == -2, "a POSIX signalled status is already signed"
        assert handover._exit_status_of(0x7FFF_FFFF) == 0x7FFF_FFFF, "the largest positive status is not folded"
        assert handover._exit_status_of(0x8000_0000) == -0x8000_0000, "the first status that is"
        assert handover._exit_status_of(0xFFFF_FFFF) == -1


class TestCliAgent:
    """`swcraft agent` — the third exec'd subcommand.

    `swcraft_tools` may not import `swcraft_agent`, so the handover is a process replacement.
    The argv is the whole contract: everything after `agent` is the assistant's command line.
    """

    def test_agent_execs_the_agent_module_with_the_remainder_unchanged(self, tmp_path: Path, monkeypatch) -> None:
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "agent", "chat", "--project", str(manifest), "--scoped"])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: True)

        with patch("os.execvp") as execvp:
            main()

        assert execvp.call_args.args == (
            sys.executable,
            [sys.executable, "-m", "swcraft_agent.cli", "chat", "--project", str(manifest), "--scoped"],
        )

    def test_the_remainder_is_handed_over_byte_for_byte(self, monkeypatch) -> None:
        """Tokens `swcraft` declares for its own commands and `--` reach the assistant unparsed, unreordered.

        `--project` is not among them: :func:`cli.project_args.remainder_project` reads it to
        check the pin before the exec (:class:`TestToolchainPin`).
        """
        passed = [
            "chat",
            "--script",
            "packages/agent/agent_tests/fixtures/scenarios/01-add-swc.yaml",
            "--format",
            "json",
            "--",
            "-x",
        ]
        monkeypatch.setattr("sys.argv", ["swcraft", "agent", *passed])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: True)

        with patch("os.execvp") as execvp:
            main()

        assert execvp.call_args.args[1] == [sys.executable, "-m", "swcraft_agent.cli", *passed]

    def test_agent_with_nothing_after_it_lets_the_assistant_answer(self, monkeypatch) -> None:
        """An empty remainder lets the assistant print its own usage."""
        monkeypatch.setattr("sys.argv", ["swcraft", "agent"])
        monkeypatch.setattr(handover, "_exec_replaces_this_process", lambda: True)

        with patch("os.execvp") as execvp:
            main()

        assert execvp.call_args.args[1] == [sys.executable, "-m", "swcraft_agent.cli"]

    def test_agent_without_the_package_exits_one_naming_it(self, monkeypatch, capsys) -> None:
        monkeypatch.setattr("sys.argv", ["swcraft", "agent", "chat"])

        with patch("importlib.util.find_spec", return_value=None), patch("os.execvp") as execvp:
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        assert "swcraft-agent" in capsys.readouterr().err
        execvp.assert_not_called()
