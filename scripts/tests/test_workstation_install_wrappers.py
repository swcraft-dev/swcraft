"""The workstation archive's two wrappers, the ``PATH`` value and the broadcast of ``scripts/workstation/install.py``.

Each class states its own reach.
"""

from __future__ import annotations

import ctypes
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from repo_paths import REPO_ROOT
from workstation_install_support import (
    INSTALL,
    NOT_PREPARED,
    PREPARED,
    SCRIPT_PATH,
)

_CMD_WRAPPER = REPO_ROOT / "scripts" / "workstation" / "swcraft_install.cmd"
_SH_WRAPPER = REPO_ROOT / "scripts" / "workstation" / "swcraft_install.sh"


# ---------------------------------------------------------------------------
# The two wrappers
# ---------------------------------------------------------------------------


class TestWrappers:
    """Four acts each: check the carried Python, unpack it, run ``install.py`` on it, pass everything through.

    ``swcraft_install.cmd`` is run by the Windows CI runner's fast gate for its refusals and its pause decision,
    and by the ``artifact`` stage for its success path and a failing installer code passed through.
    ``swcraft_install.sh`` is run against a small archive on POSIX hosts. Not reached: the open
    ``preparing the installer ... `` line rendered live in an interactive console, a real double-click from Explorer,
    and that the ``.cmd`` holds no label and no ``goto``: the repository copy is LF-only and runs only up to a
    refusal, the shipped copy is CRLF, so no run reaches the failure a label in an LF-only ``.cmd`` would cause.
    """

    @staticmethod
    def _archive_for_the_shell_wrapper(root: Path, *, listed: bool = True, damaged: bool = False) -> Path:
        """An unpacked archive holding the real wrapper and a Python that echoes what it was asked to run."""
        root.mkdir(parents=True)
        shutil.copyfile(_SH_WRAPPER, root / "swcraft_install.sh")
        (root / "install.py").write_text("print('never run by this stand-in interpreter')\n", encoding="utf-8")
        interpreter = b'#!/bin/sh\nprintf "%s\\n" "$@"\n'
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
            for name in ("python", "python/bin"):
                directory = tarfile.TarInfo(name)
                directory.type, directory.mode = tarfile.DIRTYPE, 0o755
                bundle.addfile(directory)
            member = tarfile.TarInfo("python/bin/python3")
            member.size, member.mode = len(interpreter), 0o755
            bundle.addfile(member, io.BytesIO(interpreter))
        payload = buffer.getvalue()
        (root / "runtime").mkdir()
        (root / "runtime" / "python.tar.gz").write_bytes(payload)
        digest = hashlib.sha256(b"not the payload" if damaged else payload).hexdigest()
        lines = [f"{digest}  runtime/python.tar.gz\n"] if listed else []
        lines.append(f"{hashlib.sha256(b'x').hexdigest()}  install.py\n")
        (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8", newline="\n")
        return root

    @staticmethod
    def _run_the_shell_wrapper(root: Path, *arguments: str) -> subprocess.CompletedProcess:
        if os.name == "nt" or shutil.which("tar") is None or not Path("/bin/sh").is_file():
            pytest.skip("the shell wrapper runs on a POSIX host with /bin/sh and tar")
        return subprocess.run(
            ["/bin/sh", str(root / "swcraft_install.sh"), *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_the_sh_wrapper_verifies_unpacks_and_runs_install_py_on_the_carried_python(self, tmp_path: Path) -> None:
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")

        result = self._run_the_shell_wrapper(root, "--no-vsix", "--home", "/a home/with spaces")

        assert result.returncode == 0, result.stderr
        printed = [line for line in result.stdout.splitlines() if line != PREPARED]
        assert Path(printed[0]).resolve() == (root / "install.py").resolve()
        assert printed[1:] == ["--no-vsix", "--home", "/a home/with spaces"], "every argument, unsplit"
        assert (root / ".bootstrap" / "python" / "bin" / "python3").is_file()
        assert not (root / ".bootstrap" / "python" / "python").exists(), "the vendor's leading directory is stripped"

    @pytest.mark.parametrize("shape", ["damaged", "unlisted"])
    def test_the_sh_wrapper_refuses_a_python_it_cannot_verify_in_one_sentence(self, tmp_path: Path, shape: str) -> None:
        root = self._archive_for_the_shell_wrapper(
            tmp_path / "archive", damaged=shape == "damaged", listed=shape != "unlisted"
        )

        result = self._run_the_shell_wrapper(root)

        assert result.returncode == 1
        assert result.stderr.strip().count("\n") == 0, "one sentence"
        assert "does not match its line in SHA256SUMS" in result.stderr
        assert result.stdout == NOT_PREPARED + "\n" and not (root / ".bootstrap").exists(), "nothing is unpacked or run"

    def test_the_sh_wrapper_prints_its_own_line_before_install_py_runs(self, tmp_path: Path) -> None:
        """The wrapper's line is closed with ``done`` before the stand-in interpreter prints."""
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")

        result = self._run_the_shell_wrapper(root, "--no-vsix")

        assert result.returncode == 0, result.stderr
        printed = result.stdout.splitlines()
        assert printed[0] == PREPARED
        assert Path(printed[1]).resolve() == (root / "install.py").resolve()
        assert result.stdout.count("preparing the installer") == 1

    def test_the_sh_wrapper_closes_its_line_before_the_refusal_which_stays_last(self, tmp_path: Path) -> None:
        """``failed`` on stdout, then the one sentence on stderr -- read as one stream, in order."""
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive", damaged=True)
        if os.name == "nt" or shutil.which("tar") is None or not Path("/bin/sh").is_file():
            pytest.skip("the shell wrapper runs on a POSIX host with /bin/sh and tar")

        result = subprocess.run(
            ["/bin/sh", str(root / "swcraft_install.sh")],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )

        assert result.returncode == 1
        lines = result.stdout.splitlines()
        assert len(lines) == 2, lines
        assert lines[0] == NOT_PREPARED
        assert "does not match its line in SHA256SUMS" in lines[-1], "the refusal is the last line"

    # -- the shell wrapper's other paths --------------------------------------

    @staticmethod
    def _path_holding(directory: Path, *tools: str) -> str:
        """A ``PATH`` of one directory linking exactly *tools*, so a case decides which programs exist."""
        directory.mkdir()
        for tool in tools:
            found = shutil.which(tool)
            if found is None:
                pytest.skip(f"this host has no {tool} to put on the restricted PATH")
            os.symlink(found, directory / tool)
        return str(directory)

    # `gzip` is on the list because GNU tar runs it as a child for `-z`; macOS's bsdtar decompresses in-process.
    _BASE_TOOLS = ("awk", "dirname", "rm", "mkdir", "tar", "gzip")

    def _run_with_path(self, root: Path, path: str, *arguments: str) -> subprocess.CompletedProcess:
        if os.name == "nt" or not Path("/bin/sh").is_file():
            pytest.skip("the shell wrapper runs on a POSIX host with /bin/sh")
        return subprocess.run(
            ["/bin/sh", str(root / "swcraft_install.sh"), *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={"PATH": path},
        )

    def test_the_sh_wrapper_falls_back_to_sha256sum(self, tmp_path: Path) -> None:
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")
        path = self._path_holding(tmp_path / "bin", *self._BASE_TOOLS, "sha256sum")
        result = self._run_with_path(root, path, "--no-vsix")
        assert result.returncode == 0, result.stderr
        assert [line for line in result.stdout.splitlines() if line != PREPARED][1:] == ["--no-vsix"]

    def test_the_sh_wrapper_with_no_hashing_tool_says_so_rather_than_blaming_the_download(self, tmp_path: Path) -> None:
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")
        path = self._path_holding(tmp_path / "bin", *self._BASE_TOOLS)
        result = self._run_with_path(root, path)
        assert result.returncode == 1
        assert result.stderr.strip().count("\n") == 0, "one sentence"
        assert "neither shasum nor sha256sum" in result.stderr
        assert "download the archive again" not in result.stderr
        assert result.stdout == NOT_PREPARED + "\n" and not (root / ".bootstrap").exists()

    @staticmethod
    def _quarantine_stub(directory: Path, marked: str | None) -> None:
        """An ``xattr`` that answers ``-p com.apple.quarantine`` for the file named *marked* alone."""
        script = directory / "xattr"
        names = "" if marked is None else marked
        script.write_text(
            "#!/bin/sh\n"
            '[ "$1" = -p ] && [ "$2" = com.apple.quarantine ] || exit 2\n'
            f'case "$3" in */{names}) [ -n "{names}" ] && {{ echo 0081; exit 0; }} ;; esac\n'
            "exit 1\n",
            encoding="utf-8",
            newline="\n",
        )
        script.chmod(0o755)

    @pytest.mark.parametrize("marked", ["swcraft_install.sh", "python.tar.gz"])
    def test_the_sh_wrapper_refuses_a_quarantined_folder_naming_the_command(self, tmp_path: Path, marked: str) -> None:
        """macOS kills the unsigned Python of a quarantined download silently (exit 137): refuse first, by name."""
        root = self._archive_for_the_shell_wrapper(tmp_path / "a folder")
        path = self._path_holding(tmp_path / "bin", *self._BASE_TOOLS, "shasum")
        self._quarantine_stub(tmp_path / "bin", marked)
        result = self._run_with_path(root, path)
        assert result.returncode == 1
        assert result.stderr.strip().count("\n") == 0, "one sentence"
        assert "download quarantine" in result.stderr
        assert f'xattr -dr com.apple.quarantine "{root}"' in result.stderr
        assert result.stdout == NOT_PREPARED + "\n" and not (root / ".bootstrap").exists(), "nothing is run"

    def test_the_sh_wrapper_runs_when_xattr_finds_no_quarantine(self, tmp_path: Path) -> None:
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")
        path = self._path_holding(tmp_path / "bin", *self._BASE_TOOLS, "shasum")
        self._quarantine_stub(tmp_path / "bin", None)
        result = self._run_with_path(root, path, "--no-vsix")
        assert result.returncode == 0, result.stderr
        assert [line for line in result.stdout.splitlines() if line != PREPARED][1:] == ["--no-vsix"]

    def test_the_sh_wrapper_refuses_a_real_quarantine_flag(self, tmp_path: Path) -> None:
        """Where the host's own ``xattr`` can set the flag (macOS), the real attribute is refused too."""
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")
        xattr = shutil.which("xattr")
        if xattr is None:
            pytest.skip("this host has no xattr command")
        flagged = subprocess.run(
            [xattr, "-w", "com.apple.quarantine", "0081;00000000;Browser;", str(root / "runtime" / "python.tar.gz")],
            capture_output=True,
            check=False,
        )
        if flagged.returncode != 0:
            pytest.skip("this host's xattr cannot set com.apple.quarantine")
        result = self._run_the_shell_wrapper(root)
        assert result.returncode == 1
        assert "xattr -dr com.apple.quarantine" in result.stderr

    def test_the_sh_wrapper_refuses_a_verified_python_it_cannot_unpack(self, tmp_path: Path) -> None:
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")
        payload = b"matches its line and is not a tar"
        (root / "runtime" / "python.tar.gz").write_bytes(payload)
        (root / "SHA256SUMS").write_text(
            f"{hashlib.sha256(payload).hexdigest()}  runtime/python.tar.gz\n", encoding="utf-8", newline="\n"
        )
        result = self._run_the_shell_wrapper(root)
        assert result.returncode == 1
        assert "could not be unpacked into .bootstrap/python" in result.stderr
        assert result.stdout == NOT_PREPARED + "\n", "install.py is never run"

    def test_the_sh_wrapper_closes_its_line_when_bootstrap_cannot_be_made(self, tmp_path: Path) -> None:
        """A ``.bootstrap`` that is a file: ``mkdir -p`` fails under ``set -e``, and the line still closes."""
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")
        (root / ".bootstrap").write_text("a file, not a directory\n", encoding="utf-8", newline="\n")
        result = self._run_the_shell_wrapper(root)
        assert result.returncode == 1
        assert result.stdout == NOT_PREPARED + "\n", "install.py is never run"
        assert result.stderr.strip().splitlines()[-1].startswith(".bootstrap/python could not be made")

    def test_the_sh_wrapper_refuses_an_archive_with_no_sums_file(self, tmp_path: Path) -> None:
        root = self._archive_for_the_shell_wrapper(tmp_path / "archive")
        (root / "SHA256SUMS").unlink()
        result = self._run_the_shell_wrapper(root)
        assert result.returncode == 1
        assert "does not match its line in SHA256SUMS" in result.stderr
        assert result.stdout == NOT_PREPARED + "\n" and not (root / ".bootstrap").exists()

    # -- the batch wrapper's refusals, run where cmd.exe is ------------------

    @staticmethod
    def _refusal_archive(root: Path, shape: str) -> Path:
        """An unpacked archive whose carried Python the ``.cmd`` wrapper refuses, in the given *shape*."""
        (root / "runtime").mkdir(parents=True)
        shutil.copyfile(_CMD_WRAPPER, root / "swcraft_install.cmd")
        (root / "install.py").write_text("print('never run')\n", encoding="utf-8", newline="\n")
        payload = b"not a tar at all"
        (root / "runtime" / "python.tar.gz").write_bytes(payload)
        digest = hashlib.sha256(payload if shape == "not-a-tar" else b"another file").hexdigest()
        lines = [] if shape == "unlisted" else [f"{digest}  runtime/python.tar.gz\n"]
        lines.append(f"{hashlib.sha256(b'x').hexdigest()}  install.py\n")
        (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8", newline="\n")
        return root

    @pytest.mark.skipif(os.name != "nt", reason="the batch wrapper runs under cmd.exe, on Windows only")
    @pytest.mark.parametrize("shape", ["damaged", "unlisted", "not-a-tar"])
    def test_the_cmd_wrapper_refuses_in_one_sentence(self, tmp_path: Path, shape: str) -> None:
        """Nothing here needs an interpreter: every refusal comes before one would be started.

        The digest refusals also assert that no ``.bootstrap`` is left beside the wrapper (the digest file it writes is
        removed as soon as it is read).
        """
        root = self._refusal_archive(tmp_path / "archive", shape)
        result = subprocess.run(
            ["cmd.exe", "/c", str(root / "swcraft_install.cmd"), "--no-vsix"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=dict(os.environ, SWCRAFT_NO_PAUSE="1"),
        )
        assert result.returncode == 1, result.stdout + result.stderr
        if shape == "not-a-tar":
            assert "could not be unpacked into .bootstrap" in result.stderr
        else:
            assert "does not match its line in SHA256SUMS" in result.stderr
            assert not (root / ".bootstrap").exists()
        assert "never run" not in result.stdout
        assert result.stdout.strip() == NOT_PREPARED, "the wrapper's own line, closed before the refusal"

    @pytest.mark.skipif(os.name != "nt", reason="the batch wrapper runs under cmd.exe, on Windows only")
    @pytest.mark.parametrize(
        ("launch", "pauses"),
        [
            ("double-click", True),
            ("an-argument", False),
            ("no-pause-set", False),
            ("from-another-batch-file", False),
        ],
    )
    def test_the_cmd_wrapper_pauses_only_where_no_caller_would_answer(
        self, tmp_path: Path, launch: str, pauses: bool
    ) -> None:
        """``pause`` runs only when the command line names the wrapper, no argument came and the opt-out is unset.

        Each launch but the first makes exactly one of the three conditions false, so a decider missing any one of them
        pauses in that launch. The prompt is Windows' own localised text, so the bytes after the closed line are
        compared, never a phrase; ``pause`` reading ``NUL`` returns at once. Not reached: a temporary directory whose
        path is not ASCII, which the driver batch file (written as UTF-8, read by ``cmd.exe`` in the OEM code page)
        would misname -- a failed run, never a false pass.
        """
        root = self._refusal_archive(tmp_path / "archive", "damaged")
        wrapper = root / "swcraft_install.cmd"
        environment = {key: value for key, value in os.environ.items() if key.upper() != "SWCRAFT_NO_PAUSE"}
        command = ["cmd.exe", "/c", str(wrapper)]
        if launch == "an-argument":
            command.append("--no-vsix")
        elif launch == "no-pause-set":
            environment["SWCRAFT_NO_PAUSE"] = "1"
        elif launch == "from-another-batch-file":
            driver = tmp_path / "driver" / "run.cmd"
            driver.parent.mkdir()
            # `@` keeps cmd.exe from echoing the line itself onto stdout; the wrapper's own `@echo off` comes later.
            driver.write_text(f'@call "{wrapper}"\r\n', encoding="utf-8", newline="")
            command = ["cmd.exe", "/c", str(driver)]
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, env=environment)
        assert result.returncode == 1, result.stdout + result.stderr
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        assert lines[:1] == [NOT_PREPARED.encode("ascii")], result.stdout
        assert len(lines) == 1 + pauses, result.stdout

    def test_both_wrappers_are_committed_beside_the_installer(self) -> None:
        assert SCRIPT_PATH.is_file() and _CMD_WRAPPER.is_file() and _SH_WRAPPER.is_file()


# ---------------------------------------------------------------------------
# The two values the executing layer computes, and nothing else
# ---------------------------------------------------------------------------


class TestPathValue:
    """``PATH`` is appended to, never rebuilt.

    The durable Windows value routinely holds ``%SystemRoot%`` and friends; the installer neither expands them nor
    reorders what is there: it adds one separator and one entry and hands the string back with the registry type it
    came with. These two pure functions are the whole of that arithmetic.
    """

    def test_the_entry_is_appended_to_the_value_as_read(self) -> None:
        value = r"%SystemRoot%\system32;C:\tools"
        entry = r"C:\Users\dev\AppData\Local\SWCraft\current\Scripts"
        assert INSTALL.appended_path(value, entry, "nt") == value + ";" + entry

    def test_an_entry_already_present_appends_nothing(self) -> None:
        entry = r"C:\Users\dev\AppData\Local\SWCraft\current\Scripts"
        assert INSTALL.appended_path(r"C:\tools;" + entry, entry, "nt") is None

    def test_the_windows_comparison_ignores_case_and_separator(self) -> None:
        entry = r"C:\SWCraft\current\Scripts"
        assert INSTALL.appended_path("C:/swcraft/CURRENT/scripts", entry, "nt") is None

    def test_an_empty_value_becomes_the_entry_alone(self) -> None:
        assert INSTALL.appended_path("", r"C:\SWCraft\current\Scripts", "nt") == r"C:\SWCraft\current\Scripts"

    def test_removal_keeps_every_other_part_verbatim(self) -> None:
        entry = r"C:\SWCraft\current\Scripts"
        value = r"%SystemRoot%\system32;" + entry + r";C:\tools"
        assert INSTALL.removed_path(value, entry, "nt") == r"%SystemRoot%\system32;C:\tools"

    def test_removing_an_absent_entry_changes_nothing(self) -> None:
        assert INSTALL.removed_path(r"C:\tools", r"C:\SWCraft\current\Scripts", "nt") is None

    def test_the_posix_separator_is_the_colon(self) -> None:
        assert INSTALL.appended_path("/usr/bin", "/home/dev/.swcraft/current/bin", "posix") == (
            "/usr/bin:/home/dev/.swcraft/current/bin"
        )


#: The broadcast the installer sends, as the sender receives it.
_BROADCAST_ARGUMENTS = (
    INSTALL.HWND_BROADCAST,
    INSTALL.WM_SETTINGCHANGE,
    0,
    INSTALL.ENVIRONMENT_SUBKEY,
    INSTALL.SMTO_ABORTIFHUNG,
    INSTALL.BROADCAST_TIMEOUT_MS,
)


def _record_windll(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple]]:
    """Install a ``ctypes.windll`` whose ``user32`` records each call; return the record."""
    calls: list[tuple[str, tuple]] = []

    class User32:
        def __getattr__(self, name: str):
            return lambda *arguments: calls.append((name, arguments))

    class WinDLL:
        user32 = User32()

    monkeypatch.setattr(ctypes, "windll", WinDLL(), raising=False)
    return calls


class TestBroadcast:
    """``WM_SETTINGCHANGE``, with a timeout and ``SMTO_ABORTIFHUNG``.

    A plain ``SendMessage`` blocks while any top-level window on the desktop is hung, so the installer sends with a
    timeout and the abort flag; the send is a seam, so the argument list is assertable without ``user32``. Not
    reached: whether Windows delivers the message, whether Explorer re-reads the environment, and whether an
    already-open terminal picks it up (it does not -- hence the advice to open a new terminal).
    """

    def test_the_send_receives_the_documented_arguments(self) -> None:
        sent: list[tuple] = []
        INSTALL.broadcast_environment_change(lambda *arguments: sent.append(arguments))
        assert sent == [_BROADCAST_ARGUMENTS]

    def test_the_constants_are_the_documented_values(self) -> None:
        assert (INSTALL.HWND_BROADCAST, INSTALL.WM_SETTINGCHANGE, INSTALL.SMTO_ABORTIFHUNG) == (
            0xFFFF,
            0x001A,
            0x0002,
        )
        assert INSTALL.ENVIRONMENT_SUBKEY == "Environment", "the subkey a settings change names for the environment"
        assert 0 < INSTALL.BROADCAST_TIMEOUT_MS <= 10_000, "a broadcast that can hang the installer is the bug"

    def test_the_sender_calls_send_message_timeout_w_with_what_it_is_given(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The real sender calls the Unicode timeout form, the message as a wide string, the reply by reference."""
        monkeypatch.setattr(ctypes, "byref", lambda value: ("byref", value))
        calls = _record_windll(monkeypatch)
        monkeypatch.setattr(sys, "platform", "win32")
        INSTALL.send_message_timeout(*_BROADCAST_ARGUMENTS)

        assert [name for name, _ in calls] == ["SendMessageTimeoutW"]
        (hwnd, message, wparam, lparam, flags, timeout_ms, reply) = calls[0][1]
        assert (hwnd, message, wparam, lparam.value, flags, timeout_ms) == _BROADCAST_ARGUMENTS
        assert isinstance(lparam, ctypes.c_wchar_p), "the message travels as a wide string"
        assert reply[0] == "byref" and isinstance(reply[1], ctypes.c_size_t), "the reply is a result the call fills"

    def test_the_sender_refuses_off_windows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Off Windows the sender refuses and calls nothing, even where a ``windll`` is there to call."""
        calls = _record_windll(monkeypatch)
        monkeypatch.setattr(sys, "platform", "linux")
        with pytest.raises(INSTALL.InstallError):
            INSTALL.send_message_timeout(*_BROADCAST_ARGUMENTS)
        assert calls == []
