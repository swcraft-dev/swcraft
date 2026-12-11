"""The executing layer of ``scripts/workstation/install.py``.

:func:`execute_plan` is driven through a :class:`Journal` that records every seam call in order; the runtime
payload's unpack, Node's placement, the link, the interpreter and venv probes, the ``cmd`` re-parse refusals, the
durable ``PATH`` and the ``.vsix`` step with its floor are each tested through those seams.

What these tests do not reach: the junction, the ``HKCU\\Environment`` edit and the ``code.cmd`` call are driven
through injected seams, not observed. ``winreg``, ``ctypes`` and ``_winapi`` are imported by no test in this file.
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath

import installer_sentences
import pytest
from build_artifacts_support import ARTIFACTS, BASE
from repo_paths import REPO_ROOT
from symlink_support import skip_without_symlink_support, symlink_or_skip
from workstation_install_support import (
    FULL_LINUX_MEMBERS,
    FULL_WINDOWS_MEMBERS,
    INSTALL,
    LINUX_MEMBERS,
    POSIX_ARCHIVE,
    POSIX_HOME,
    POSIX_PYTHON,
    SCRIPT_PATH,
    VERSION,
    WIN_ARCHIVE,
    WIN_CODE,
    WIN_HOME,
    WINDOWS_MEMBERS,
    Journal,
    posix_plan,
    windows_plan,
)


def _without_the_first_spelling(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``_winapi.CreateJunction`` unavailable, on every host.

    The fallback-chain cases assume the first spelling fails; on Windows it works and the chain would go
    unexercised. A ``None`` in ``sys.modules`` makes ``import _winapi`` raise ``ImportError``; ``subprocess`` keeps
    the reference it already holds.
    """
    monkeypatch.setitem(sys.modules, "_winapi", None)


def _unstartable(*args, **kwargs):
    """``subprocess.run`` for a program that is not there -- what macOS answers for ``cmd.exe``."""
    raise FileNotFoundError(2, "No such file or directory", "cmd.exe")


def _cannot_be_started(program: str):
    """A ``run`` seam that answers what :func:`run_argv` answers for a program that will not start.

    ``run_argv`` converts the ``OSError`` into an :class:`InstallError`, so the seam raises the same rather than
    answering a code. Every other argv exits 0.
    """

    def run(argv):
        if argv[0] == program:
            # `run_argv` itself over a path that is not there, so the class and the sentence are the production ones.
            return INSTALL.run_argv([os.path.join(os.sep, "nonexistent-swcraft-probe", program), *argv[1:]])
        return 0

    return run


class TestExecutionSeams:
    """One step kind, one call -- asserted as a list, not claimed as a property."""

    def test_the_posix_plan_calls_five_seams_in_order(self) -> None:
        journal = Journal()
        journal.execute(posix_plan(), "posix")
        assert journal.kinds == ["stamp", "run", "run", "link", "echo", "run"]
        home = PurePosixPath(POSIX_HOME)
        assert journal.calls[3] == ("link", str(home / "current"), str(home / "versions" / VERSION))
        assert str(home / "current" / "bin") in journal.echoed[0]
        assert "export PATH=" in journal.echoed[0] and "$PATH" in journal.echoed[0]
        assert "Add this to your shell profile" in journal.echoed[0], (
            "the VS Code extension reads this fragment out of the transcript to tell a reader "
            "whether the line was printed at all (vscode_extension/src/toolchainInstall.ts, "
            "PATH_LINE_PRINTED_MARKER). The `path` step is planned only when the entry is absent "
            "from the environment the installer was spawned with, so its absence is news too -- "
            "and a reword that reaches only one side turns that reading into a wrong answer "
            "rather than a missing one"
        )

    def test_the_windows_plan_puts_the_path_step_in_the_registry(self) -> None:
        journal = Journal()
        journal.execute(windows_plan(), "nt")
        assert journal.kinds == [
            "stamp",
            "run",
            "run",
            "link",
            "registry-read",
            "registry-write",
            "registry-broadcast",
            "run",
        ]
        assert journal.echoed == [], "the Windows PATH edit is silent: the value is the report"

    def test_the_registry_write_keeps_the_type_it_read_and_appends(self) -> None:
        journal = Journal(value=(r"%SystemRoot%\system32", Journal.REG_EXPAND_SZ))
        journal.execute(windows_plan(), "nt")
        written = [call for call in journal.calls if call[0] == "registry-write"]
        entry = str(PureWindowsPath(WIN_HOME) / "current" / "Scripts")
        assert written == [("registry-write", r"%SystemRoot%\system32;" + entry, Journal.REG_EXPAND_SZ)]

    def test_on_windows_without_a_registry_seam_the_user_path_is_the_registry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        journal = Journal()
        monkeypatch.setattr(INSTALL, "WindowsUserPath", lambda: journal)
        entry = str(PureWindowsPath(WIN_HOME) / "current" / "Scripts")
        INSTALL.execute_plan((INSTALL.Step("path", entry=entry),), "nt", seams=INSTALL.Seams(echo=journal.echo))
        assert journal.kinds == ["registry-read", "registry-write", "registry-broadcast"]
        written = [call for call in journal.calls if call[0] == "registry-write"]
        assert written == [("registry-write", r"%SystemRoot%\system32;C:\tools;" + entry, Journal.REG_EXPAND_SZ)]

    def test_a_plain_string_value_is_written_back_as_a_plain_string(self) -> None:
        """The type is *carried*, not chosen: an unexpanded value stays unexpanded."""
        journal = Journal(value=(r"C:\tools", Journal.REG_SZ))
        journal.execute(windows_plan(), "nt")
        assert [call[2] for call in journal.calls if call[0] == "registry-write"] == [Journal.REG_SZ]

    def test_an_entry_already_in_the_durable_value_is_not_appended_again(self) -> None:
        """The process ``PATH`` and ``HKCU\\Environment`` can disagree; the durable one decides."""
        entry = str(PureWindowsPath(WIN_HOME) / "current" / "Scripts")
        journal = Journal(value=(r"C:\tools;" + entry, Journal.REG_EXPAND_SZ))
        journal.execute(windows_plan(), "nt")
        assert "registry-write" not in journal.kinds
        assert "registry-broadcast" not in journal.kinds
        assert journal.kinds.count("registry-read") == 1

    def test_the_check_platform_step_reads_the_stamp_the_plan_names(self) -> None:
        journal = Journal()
        journal.execute(windows_plan(), "nt")
        assert journal.calls[0] == ("stamp", str(PureWindowsPath(WIN_ARCHIVE) / "wheels" / "PLATFORM.json"))

    def test_the_stamp_is_taken_from_the_interpreter_the_venv_is_built_with(self) -> None:
        """The stamp is asked of the interpreter the venv is built with, not the one running this file.

        Comparing against the running interpreter let ``python3.11 install.py --python <a 3.9>`` pass the check and
        fail inside pip with the resolution error the check exists to prevent.
        """
        journal = Journal()
        journal.execute(posix_plan(), "posix")
        assert journal.asked_interpreters == [POSIX_PYTHON]

    def test_a_foreign_stamp_stops_the_run_before_the_venv(self) -> None:
        journal = Journal(stamp={"python_version": "3.11", "platform_tag": "macosx-15.0-arm64"})
        with pytest.raises(INSTALL.InstallError) as excinfo:
            journal.execute(windows_plan(), "nt")
        assert "macosx-15.0-arm64" in str(excinfo.value)
        assert journal.kinds == ["stamp"]

    def test_a_failing_pip_stops_the_run_and_leaves_current_untouched(self) -> None:
        journal = Journal(codes=lambda argv: 1 if "pip" in argv else 0)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            journal.execute(windows_plan(), "nt")
        assert "pip" in str(excinfo.value)
        assert journal.kinds == ["stamp", "run", "run"], "the link step is where `current` moves"
        assert "link" not in journal.kinds

    def test_a_failing_venv_stops_before_pip(self) -> None:
        journal = Journal(codes=lambda argv: 1 if "venv" in argv else 0)
        with pytest.raises(INSTALL.InstallError):
            journal.execute(windows_plan(), "nt")
        assert journal.kinds == ["stamp", "run"]

    def test_the_removals_run_after_the_link_and_the_vsix(self) -> None:
        journal = Journal()
        journal.execute(windows_plan(installed=("0.6.0",)), "nt")
        assert journal.kinds.index("link") < journal.kinds.index("remove")
        assert journal.kinds.index("run") < journal.kinds.index("remove")
        assert journal.calls[-1] == ("remove", str(PureWindowsPath(WIN_HOME) / "versions" / "0.6.0"))

    def test_a_directory_that_cannot_be_removed_is_one_sentence_and_the_run_finishes(self) -> None:
        journal = Journal(locked="0.5.3")
        journal.execute(windows_plan(installed=("0.6.0", "0.5.3")), "nt")
        locked = [line for line in journal.echoed if "0.5.3" in line]
        assert len(locked) == 1, "the locked directory is reported once"
        assert "remove" in locked[0]
        home = PureWindowsPath(WIN_HOME)
        assert journal.calls[-1] == ("remove", str(home / "versions" / "0.6.0")), (
            "the run finished: the other version was still removed after the failure"
        )

    def test_the_runtime_seams_run_after_pip_and_before_the_link(self) -> None:
        journal = Journal()
        journal.execute(posix_plan(members=LINUX_MEMBERS), "posix")
        assert journal.kinds == ["stamp", "run", "run", "unpack", "place", "echo", "link", "echo", "run"]
        archive = PurePosixPath(POSIX_ARCHIVE)
        target = PurePosixPath(POSIX_HOME) / "versions" / VERSION
        assert journal.calls[3] == (
            "unpack",
            str(archive / "runtime" / "node.tar.xz"),
            str(target / "runtime" / "node"),
        )
        assert journal.calls[4] == ("place", str(target / "bin" / "node"), "../runtime/node/bin/node")
        assert journal.echoed[0] == (
            f"Node.js for the diagram generator is linked into {target / 'bin'}, beside swcraft"
        )
        assert "Add this to your shell profile" in journal.echoed[1], "the PATH line is still the path step's own"

    def test_the_windows_runtime_seams_report_a_copy(self) -> None:
        journal = Journal()
        journal.execute(windows_plan(members=WINDOWS_MEMBERS), "nt")
        assert journal.kinds == [
            "stamp",
            "run",
            "run",
            "unpack",
            "place",
            "echo",
            "link",
            "registry-read",
            "registry-write",
            "registry-broadcast",
            "run",
        ]
        scripts = PureWindowsPath(WIN_HOME) / "versions" / VERSION / "Scripts"
        assert journal.echoed == [f"Node.js for the diagram generator is copied into {scripts}, beside swcraft"]

    def test_a_payload_that_will_not_unpack_stops_the_run_before_the_link(self) -> None:
        journal = Journal(unpack_fails="node.tar.xz")
        with pytest.raises(INSTALL.InstallError):
            journal.execute(posix_plan(members=LINUX_MEMBERS), "posix")
        assert journal.kinds == ["stamp", "run", "run", "unpack"]
        assert "link" not in journal.kinds and "place" not in journal.kinds

    def test_a_node_that_cannot_be_placed_stops_the_run_before_the_link(self) -> None:
        journal = Journal(place_fails=True)
        with pytest.raises(INSTALL.InstallError):
            journal.execute(windows_plan(members=WINDOWS_MEMBERS), "nt")
        assert journal.kinds == ["stamp", "run", "run", "unpack", "place"]
        assert "link" not in journal.kinds

    def test_a_step_kind_the_installer_does_not_know_is_refused_by_name(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            Journal().execute([INSTALL.Step("unheard-of")], "posix")
        assert "unheard-of" in str(excinfo.value)

    def test_the_carried_python_is_unpacked_before_the_venv_and_the_bootstrap_removed_last(self) -> None:
        journal = Journal()
        journal.execute(posix_plan(members=FULL_LINUX_MEMBERS), "posix")
        assert journal.kinds == [
            "stamp",
            "unpack",
            "run",
            "run",
            "unpack",
            "place",
            "echo",
            "link",
            "echo",
            "run",
            "remove",
        ]
        archive = PurePosixPath(POSIX_ARCHIVE)
        target = PurePosixPath(POSIX_HOME) / "versions" / VERSION
        assert journal.calls[1] == (
            "unpack",
            str(archive / "runtime" / "python.tar.gz"),
            str(target / "runtime" / "python"),
        )
        assert journal.calls[2][1] == str(target / "runtime" / "python" / "bin" / "python3")
        assert journal.calls[-1] == ("remove", str(archive / ".bootstrap"))
        assert journal.asked_interpreters == [POSIX_PYTHON]

    def test_a_python_payload_that_will_not_unpack_stops_the_run_before_the_venv(self) -> None:
        journal = Journal(unpack_fails="python.tar.gz")
        with pytest.raises(INSTALL.InstallError):
            journal.execute(posix_plan(members=FULL_LINUX_MEMBERS), "posix")
        assert journal.kinds == ["stamp", "unpack"]

    def test_on_windows_a_bootstrap_that_cannot_be_removed_is_silent_and_the_run_finishes(self) -> None:
        """On Windows the interpreter running the installer lives inside it; the installation is done by then.

        The wrapper removes the directory after ``install.py`` exits, so no echoed line names it.
        """
        journal = Journal(locked=".bootstrap")
        assert journal.execute(windows_plan(members=FULL_WINDOWS_MEMBERS), "nt") == (), (
            "not an unremoved version: an uninstall would not report it"
        )
        assert journal.calls[-1][0] == "remove" and journal.calls[-1][1].endswith(".bootstrap"), (
            "the removal is still tried: run on a system Python it can succeed"
        )
        assert [line for line in journal.echoed if ".bootstrap" in line] == [], journal.echoed

    def test_on_posix_a_bootstrap_that_cannot_be_removed_is_still_the_readers_to_delete(self) -> None:
        """No wrapper step follows ``install.py`` on POSIX: ``swcraft_install.sh`` ends in ``exec``."""
        journal = Journal(locked=".bootstrap")
        journal.execute(posix_plan(members=FULL_LINUX_MEMBERS), "posix")
        lines = [line for line in journal.echoed if ".bootstrap" in line]
        assert len(lines) == 1 and "delete that directory yourself" in lines[0]


def test_the_committed_installer_sentences_are_the_installers_own() -> None:
    """The fixture the extension's classifier is tested on is what ``install.py`` prints today, byte for byte."""
    rendered = installer_sentences.render(installer_sentences.derive()).encode("utf-8")
    assert installer_sentences.FIXTURE.read_bytes() == rendered, (
        "regenerate it: .venv/bin/python packages/tools/tests/support/installer_sentences.py"
    )


@pytest.mark.parametrize(
    "tag", ["macosx-11.0-arm64", "macosx-26.0-arm64", "macosx-14.0-x86_64", "win-amd64", "linux-x86_64", "macosx", None]
)
def test_the_builder_and_the_installer_read_a_platform_tag_the_same_way(tag) -> None:
    """``build_artifacts.platform_compatibility`` restates the installer's; this holds the two to one answer."""
    assert ARTIFACTS.platform_compatibility(tag) == INSTALL.platform_compatibility(tag)


def test_the_builder_and_the_installer_ask_an_interpreter_the_same_question() -> None:
    """``artifact_base._INTERPRETER_STAMP_PROGRAM`` restates the installer's ``_STAMP_PROGRAM``.

    They differ on purpose in one field: the builder asks for ``major.minor.micro`` (it compares the carried
    interpreter with the pinned full version), the installer for ``major.minor``. Reaches only the interpreter running
    the suite.
    """

    def ask(program: str) -> dict:
        completed = subprocess.run(
            [sys.executable, "-I", "-c", program],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            encoding="utf-8",
            check=True,
        )
        return json.loads(completed.stdout)

    builder = ask(BASE._INTERPRETER_STAMP_PROGRAM)
    installer = ask(INSTALL._STAMP_PROGRAM)
    assert sorted(builder) == sorted(installer) == ["platform_tag", "python_version"]
    assert builder["python_version"].split(".")[:2] == installer["python_version"].split(".")
    assert builder["python_version"] == ".".join(str(part) for part in sys.version_info[:3])
    assert builder["platform_tag"] == installer["platform_tag"]


# ---------------------------------------------------------------------------
# The runtime payloads: unpacked and placed, on this host
# ---------------------------------------------------------------------------

_NODE_SCRIPT = b"#!/bin/sh\necho v0.0.0-test\n"


def _write_tar(path: Path, entries, compression: str = "xz") -> Path:
    """A tar payload from ``(kind, name, payload, mode)`` entries, written with :mod:`tarfile`."""
    with tarfile.open(path, "w:" + compression) as bundle:
        for kind, name, payload, mode in entries:
            info = tarfile.TarInfo(name)
            info.mode = mode
            data = None
            if kind == "dir":
                info.type = tarfile.DIRTYPE
            elif kind == "file":
                info.size = len(payload)
                data = io.BytesIO(payload)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = payload
            elif kind == "hardlink":
                info.type = tarfile.LNKTYPE
                info.linkname = payload
            elif kind == "fifo":
                info.type = tarfile.FIFOTYPE
            bundle.addfile(info, data)
    return path


def _node_shaped(leading: str = "node-v0.0.0-test-x64", link: bool = False) -> list[tuple]:
    """Node.js' own tarball in miniature: one leading directory, an executable, a library file."""
    entries = [
        ("dir", leading, b"", 0o755),
        ("dir", f"{leading}/bin", b"", 0o755),
        ("file", f"{leading}/bin/node", _NODE_SCRIPT, 0o755),
        ("dir", f"{leading}/lib", b"", 0o755),
        ("file", f"{leading}/lib/npm-cli.js", b"console.log('npm')\n", 0o644),
    ]
    if link:
        entries.append(("symlink", f"{leading}/bin/npm", "../lib/npm-cli.js", 0o777))
    return entries


def _write_zip(path: Path, entries) -> Path:
    """A zip payload from ``(name, payload, mode)`` entries; a ``None`` mode records none."""
    with zipfile.ZipFile(path, "w") as bundle:
        for name, payload, mode in entries:
            info = zipfile.ZipInfo(name)
            if mode is not None:
                info.external_attr = mode << 16
            bundle.writestr(info, payload)
    return path


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _tree_outside(root: Path, inside: Path) -> set[str]:
    """Every entry under *root* that is not *inside* or below it, links listed and never followed.

    A member that leaves ``<destination>.unpacking`` lands wherever its ``..`` or its links lead, which is rarely the
    one path a test thought to name.
    """
    found = set()
    for directory, subdirectories, files in os.walk(root):
        for name in subdirectories + files:
            path = Path(directory) / name
            if path != inside and inside not in path.parents:
                found.add(path.relative_to(root).as_posix())
    return found


class TestTheRuntimePayloadIsUnpacked:
    """:func:`install.unpack_payload` on real files: the leading directory goes, modes stay, nothing escapes.

    Every refusal is asserted with the **previous** tree still in place and no
    staging directory left behind, because the step runs before ``link`` and a
    half-unpacked tree under a version that may already be ``current`` (a repair)
    is the state the staging swap exists to prevent. Mode assertions are POSIX-only
    by the installer's own decision: it changes no mode on Windows.
    """

    @pytest.mark.parametrize("compression", ["xz", "gz"])
    def test_a_tar_payload_is_unpacked_with_its_leading_directory_stripped(self, tmp_path: Path, compression) -> None:
        archive = _write_tar(tmp_path / f"node.tar.{compression}", _node_shaped(), compression)
        destination = self._fresh_destination(tmp_path)
        INSTALL.unpack_payload(str(archive), str(destination))
        assert (destination / "bin" / "node").read_bytes() == _NODE_SCRIPT
        assert (destination / "lib" / "npm-cli.js").is_file()
        assert sorted(path.name for path in destination.iterdir()) == ["bin", "lib"], "no version-named directory"
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()
        if os.name != "nt":
            assert _mode(destination / "bin" / "node") == 0o755
            assert _mode(destination / "lib" / "npm-cli.js") == 0o644

    def test_a_zip_payload_is_unpacked_the_same_way(self, tmp_path: Path) -> None:
        archive = _write_zip(
            tmp_path / "node.zip",
            [
                ("node-v0.0.0-test-win-x64/", b"", 0o40755),
                ("node-v0.0.0-test-win-x64/node.exe", b"MZ-not-really", 0o100755),
                ("node-v0.0.0-test-win-x64/node_modules/npm/index.js", b"module.exports = 1\n", None),
            ],
        )
        destination = tmp_path / "runtime" / "node"
        INSTALL.unpack_payload(str(archive), str(destination))
        assert (destination / "node.exe").read_bytes() == b"MZ-not-really"
        assert (destination / "node_modules" / "npm" / "index.js").is_file()
        assert sorted(path.name for path in destination.iterdir()) == ["node.exe", "node_modules"]
        if os.name != "nt":
            assert _mode(destination / "node.exe") == 0o755

    def test_the_vendors_links_are_unpacked_as_links(self, tmp_path: Path) -> None:
        skip_without_symlink_support(tmp_path)
        archive = _write_tar(tmp_path / "node.tar.xz", _node_shaped(link=True))
        destination = tmp_path / "runtime" / "node"
        INSTALL.unpack_payload(str(archive), str(destination))
        link = destination / "bin" / "npm"
        assert link.is_symlink()
        assert os.readlink(link).replace("\\", "/") == "../lib/npm-cli.js"
        assert link.resolve() == (destination / "lib" / "npm-cli.js").resolve()

    def test_a_hard_link_is_unpacked_as_a_copy_of_its_target(self, tmp_path: Path) -> None:
        entries = _node_shaped() + [
            ("hardlink", "node-v0.0.0-test-x64/bin/node22", "node-v0.0.0-test-x64/bin/node", 0o755)
        ]
        destination = tmp_path / "runtime" / "node"
        INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", entries)), str(destination))
        assert (destination / "bin" / "node22").read_bytes() == _NODE_SCRIPT

    def test_an_existing_tree_is_replaced_whole(self, tmp_path: Path) -> None:
        destination = tmp_path / "runtime" / "node"
        (destination / "bin").mkdir(parents=True)
        (destination / "stale.txt").write_bytes(b"from the previous run")
        INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        assert not (destination / "stale.txt").exists()
        assert (destination / "bin" / "node").is_file()

    def test_a_staging_directory_an_interrupted_run_left_is_not_carried_in(self, tmp_path: Path) -> None:
        destination = tmp_path / "runtime" / "node"
        leftover = Path(str(destination) + INSTALL.UNPACKING_SUFFIX)
        leftover.mkdir(parents=True)
        (leftover / "half.bin").write_bytes(b"interrupted")
        INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        assert not (destination / "half.bin").exists()
        assert not leftover.exists()

    @pytest.mark.parametrize(
        "entries",
        [
            pytest.param([("file", "../escape.txt", b"x", 0o644)], id="dot-dot"),
            pytest.param(
                [("dir", "lead", b"", 0o755), ("file", "lead/../../escape.txt", b"x", 0o644)], id="dot-dot-inside"
            ),
            pytest.param([("file", "/tmp/swcraft-absolute-escape.txt", b"x", 0o644)], id="absolute"),
            pytest.param([("dir", "lead", b"", 0o755), ("file", "lead/a:b", b"x", 0o644)], id="colon"),
            pytest.param([("dir", "lead", b"", 0o755), ("file", "other/x", b"x", 0o644)], id="two-leading-directories"),
            pytest.param([("file", "loose.txt", b"x", 0o644)], id="a-file-at-the-root"),
            pytest.param([("dir", "lead", b"", 0o755), ("symlink", "lead/out", "../../escape", 0o777)], id="link-out"),
            pytest.param(
                [("dir", "lead", b"", 0o755), ("symlink", "lead/abs", "/etc/passwd", 0o777)], id="absolute-link"
            ),
            pytest.param([("dir", "lead", b"", 0o755), ("fifo", "lead/pipe", b"", 0o644)], id="fifo"),
            pytest.param(
                [("dir", "lead", b"", 0o755), ("symlink", "lead/bs", "\\etc\\passwd", 0o777)], id="backslash-link"
            ),
            pytest.param([("file", "lead\\..\\..\\escape.txt", b"x", 0o644)], id="backslash-dot-dot"),
            pytest.param([("dir", "lead", b"", 0o755)], id="only-the-leading-directory"),
            pytest.param([], id="no-member-at-all"),
            pytest.param(
                [("dir", "lead", b"", 0o755), ("hardlink", "lead/x", "other/y", 0o644)],
                id="hard-link-to-another-leading-directory",
            ),
            pytest.param(
                [("dir", "lead", b"", 0o755), ("hardlink", "lead/x", "lead/../../escape.txt", 0o644)],
                id="hard-link-dot-dot",
            ),
        ],
    )
    def test_a_member_the_rule_cannot_place_is_refused_and_the_previous_tree_stays(
        self, tmp_path: Path, entries
    ) -> None:
        destination = tmp_path / "home" / "runtime" / "node"
        destination.mkdir(parents=True)
        (destination / "keep.txt").write_bytes(b"the previous tree")
        archive = _write_tar(tmp_path / "node.tar.xz", entries)
        before = _tree_outside(tmp_path, destination)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(archive), str(destination))
        assert str(archive) in str(excinfo.value) and "download the archive again" in str(excinfo.value)
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()
        assert _tree_outside(tmp_path, destination) == before, "nothing appeared beside the destination"
        assert not Path("/tmp/swcraft-absolute-escape.txt").exists()

    @pytest.mark.parametrize(
        "entries",
        [
            pytest.param(
                [
                    ("dir", "lead", b"", 0o755),
                    ("dir", "lead/a", b"", 0o755),
                    ("dir", "lead/a/b", b"", 0o755),
                    ("symlink", "lead/a/b/up", "../..", 0o777),
                    ("symlink", "lead/a/b/up/esc", "../../..", 0o777),
                    ("file", "lead/a/b/up/esc/pwned.txt", b"written outside", 0o644),
                ],
                id="a-file-written-through-a-chain",
            ),
            pytest.param(
                [
                    ("dir", "lead", b"", 0o755),
                    ("dir", "lead/a", b"", 0o755),
                    ("dir", "lead/a/b", b"", 0o755),
                    ("symlink", "lead/a/b/up", "../..", 0o777),
                    ("symlink", "lead/a/b/up/esc", "../../..", 0o777),
                ],
                id="a-chain-left-pointing-out",
            ),
            pytest.param(
                [
                    ("dir", "lead", b"", 0o755),
                    ("dir", "lead/deep", b"", 0o755),
                    ("symlink", "lead/deep/up", "..", 0o777),
                    ("symlink", "lead/x", "deep/up/..", 0o777),
                    ("file", "lead/x/evil", b"written outside", 0o644),
                ],
                id="a-link-through-a-link",
            ),
            pytest.param(
                [
                    ("dir", "lead", b"", 0o755),
                    ("dir", "lead/a", b"", 0o755),
                    ("symlink", "lead/a/up", "..", 0o777),
                    ("symlink", "lead/a/up/esc", "../..", 0o777),
                    ("hardlink", "lead/stolen", "lead/a/up/esc/secret.txt", 0o644),
                ],
                id="a-hard-link-copied-through-a-chain",
            ),
        ],
    )
    def test_a_chain_of_links_that_each_stay_inside_on_paper_is_refused(self, tmp_path: Path, entries) -> None:
        """A chain of links that each stay inside on paper is refused, three levels above staging.

        Each link passes :func:`install.link_stays_inside`, which reads every earlier segment as a real directory; on
        disk an earlier link resolves first. The previous tree stays, nothing appears under ``tmp_path`` but the
        destination, and a file beside the installation is never copied in.
        """
        skip_without_symlink_support(tmp_path)
        destination = tmp_path / "deep" / "home" / "runtime" / "node"
        destination.mkdir(parents=True)
        (destination / "keep.txt").write_bytes(b"the previous tree")
        (tmp_path / "deep" / "home" / "secret.txt").write_bytes(b"not the payload's")
        archive = _write_tar(tmp_path / "node.tar.xz", entries)
        before = _tree_outside(tmp_path, destination)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(archive), str(destination))
        assert "through a link to outside" in str(excinfo.value)
        assert str(excinfo.value).count("\n") == 0, "one sentence"
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"
        assert not (destination / "stolen").exists()
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()
        assert _tree_outside(tmp_path, destination) == before, "nothing was written outside the destination"

    def test_a_relative_link_that_stays_inside_through_another_link_is_kept(self, tmp_path: Path) -> None:
        """The physical check refuses only what leaves: a link resolved through an in-tree link is Node's own shape."""
        skip_without_symlink_support(tmp_path)
        entries = _node_shaped(link=True) + [
            ("symlink", "node-v0.0.0-test-x64/lib/current", ".", 0o777),
            ("symlink", "node-v0.0.0-test-x64/bin/npm2", "../lib/current/npm-cli.js", 0o777),
            ("hardlink", "node-v0.0.0-test-x64/bin/npm3", "node-v0.0.0-test-x64/bin/npm", 0o755),
        ]
        destination = tmp_path / "runtime" / "node"
        INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", entries)), str(destination))
        assert (destination / "bin" / "npm2").read_bytes() == b"console.log('npm')\n"
        assert (destination / "bin" / "npm3").read_bytes() == b"console.log('npm')\n", "a hard link to a link copies"

    @pytest.mark.parametrize(
        "entries",
        [
            pytest.param(
                [
                    ("dir", "lead", b"", 0o755),
                    ("hardlink", "lead/early", "lead/late", 0o644),
                    ("file", "lead/late", b"x", 0o644),
                ],
                id="hard-link-to-a-later-member",
            ),
            pytest.param(
                [("dir", "lead", b"", 0o755), ("dir", "lead/d", b"", 0o755), ("hardlink", "lead/x", "lead/d", 0o644)],
                id="hard-link-to-a-directory",
            ),
        ],
    )
    def test_a_hard_link_with_nothing_to_copy_is_one_sentence(self, tmp_path: Path, entries) -> None:
        """The copy fails, and the failure is the damaged-payload sentence with the previous tree kept."""
        destination = tmp_path / "runtime" / "node"
        destination.mkdir(parents=True)
        (destination / "keep.txt").write_bytes(b"the previous tree")
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", entries)), str(destination))
        assert "could not be unpacked" in str(excinfo.value) and str(excinfo.value).count("\n") == 0
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()

    def test_a_read_only_directory_and_file_stay_removable_and_repairable(self, tmp_path: Path) -> None:
        """A ``0o555`` directory gets the owner's ``rwx``; a ``0o444`` file keeps its mode and still goes."""
        entries = [
            ("dir", "lead", b"", 0o755),
            ("dir", "lead/ro", b"", 0o555),
            ("file", "lead/ro/f.txt", b"read only", 0o444),
        ]
        archive = _write_tar(tmp_path / "payload.tar.xz", entries)
        destination = tmp_path / "runtime" / "payload"
        INSTALL.unpack_payload(str(archive), str(destination))
        if os.name != "nt":
            assert _mode(destination / "ro") == 0o755
            assert _mode(destination / "ro" / "f.txt") == 0o444
        INSTALL.unpack_payload(str(archive), str(destination))  # a repair, over the tree it left
        assert (destination / "ro" / "f.txt").read_bytes() == b"read only"
        assert sorted(path.name for path in destination.parent.iterdir()) == ["payload"], "nothing left beside it"
        INSTALL.remove_tree(str(destination))
        assert not destination.exists()

    def test_member_names_spelled_with_backslashes_are_unpacked_by_their_segments(self, tmp_path: Path) -> None:
        entries = [("dir", "lead", b"", 0o755), ("file", "lead\\bin\\node", _NODE_SCRIPT, 0o755)]
        destination = tmp_path / "runtime" / "node"
        INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", entries)), str(destination))
        assert (destination / "bin" / "node").read_bytes() == _NODE_SCRIPT

    # -- the swap ------------------------------------------------------------

    @staticmethod
    def _fresh_destination(tmp_path: Path) -> Path:
        """Where a version's Node.js tree goes; nothing is there yet (a first install)."""
        return tmp_path / "versions" / VERSION / "runtime" / "node"

    @classmethod
    def _previous_tree(cls, tmp_path: Path) -> Path:
        destination = cls._fresh_destination(tmp_path)
        (destination / "bin").mkdir(parents=True)
        (destination / "bin" / "node.exe").write_bytes(b"held open by a running viewer")
        (destination / "keep.txt").write_bytes(b"the previous tree")
        return destination

    @staticmethod
    def _pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
        """Record the retry's pauses instead of sleeping them: the one seam, the ``time.sleep`` it calls."""
        paused: list[float] = []
        monkeypatch.setattr(INSTALL.time, "sleep", paused.append)
        return paused

    @classmethod
    def _rename_failing(
        cls, monkeypatch: pytest.MonkeyPatch, *suffixes_or_paths: str
    ) -> tuple[dict[str, int], list[float]]:
        """Refuse every rename of the named sources; the attempts are counted per item, the pauses recorded."""
        real = os.rename
        attempts = dict.fromkeys(suffixes_or_paths, 0)

        def rename(source, target):
            spelled = os.fspath(source)
            for item in suffixes_or_paths:
                if spelled == item or spelled.endswith(item):
                    attempts[item] += 1
                    raise PermissionError(13, "The process cannot access the file", spelled)
            return real(source, target)

        monkeypatch.setattr(INSTALL.os, "rename", rename)
        return attempts, cls._pauses(monkeypatch)

    @staticmethod
    def _retried(source: object) -> str:
        """The last refusal's own text, unchanged, then the clause a retried refusal carries."""
        refused = PermissionError(13, "The process cannot access the file", os.fspath(source))
        return f"({refused}){INSTALL.RENAME_RETRY_CLAUSE},"

    def test_a_tree_in_use_is_never_half_deleted(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replacing a tree in use never half-deletes it: the live tree is renamed aside, never removed in place.

        Modelled as Windows behaves with a file in use: a rename of the directory fails whole.
        """
        destination = self._previous_tree(tmp_path)
        real_remove = INSTALL.remove_tree
        removed: list[str] = []

        def remove_tree(path):
            removed.append(path)
            return real_remove(path)

        monkeypatch.setattr(INSTALL, "remove_tree", remove_tree)
        attempts, paused = self._rename_failing(monkeypatch, str(destination))
        archive = _write_tar(tmp_path / "node.tar.xz", _node_shaped())
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(archive), str(destination))
        message = str(excinfo.value)
        assert "could not be replaced" in message and "unchanged" in message and "close anything running" in message
        assert str(destination) not in removed, "the live tree is never deleted, only renamed aside"
        assert attempts == {str(destination): len(INSTALL.RENAME_RETRY_PAUSES) + 1}, "moving aside is retried"
        assert paused == list(INSTALL.RENAME_RETRY_PAUSES), "and it waits"
        assert self._retried(destination) in message and message.count("\n") == 0
        assert "viewer" not in message, "no diagram viewer holds node.exe"
        assert (destination / "keep.txt").read_bytes() == b"the previous tree", "the live tree is whole"
        assert (destination / "bin" / "node.exe").is_file()
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()
        assert not Path(str(destination) + INSTALL.SUPERSEDED_SUFFIX).exists()

    def test_a_staged_tree_that_cannot_take_the_name_puts_the_previous_one_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        destination = self._previous_tree(tmp_path)
        attempts, paused = self._rename_failing(monkeypatch, INSTALL.UNPACKING_SUFFIX)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        message = str(excinfo.value)
        assert "unchanged" in message
        assert attempts == {INSTALL.UNPACKING_SUFFIX: len(INSTALL.RENAME_RETRY_PAUSES) + 1}
        assert paused == list(INSTALL.RENAME_RETRY_PAUSES)
        assert self._retried(str(destination) + INSTALL.UNPACKING_SUFFIX) in message and message.count("\n") == 0
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()
        assert not Path(str(destination) + INSTALL.SUPERSEDED_SUFFIX).exists()

    def test_a_previous_tree_that_cannot_be_put_back_is_named_where_it_is(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        destination = self._previous_tree(tmp_path)
        attempts, paused = self._rename_failing(monkeypatch, INSTALL.UNPACKING_SUFFIX, INSTALL.SUPERSEDED_SUFFIX)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        previous = Path(str(destination) + INSTALL.SUPERSEDED_SUFFIX)
        assert str(previous) in str(excinfo.value) and str(excinfo.value).count("\n") == 0
        assert (previous / "keep.txt").read_bytes() == b"the previous tree", "moved aside, never deleted"
        every = len(INSTALL.RENAME_RETRY_PAUSES) + 1
        assert attempts == {INSTALL.UNPACKING_SUFFIX: every, INSTALL.SUPERSEDED_SUFFIX: every}, "the rollback too"
        assert paused == list(INSTALL.RENAME_RETRY_PAUSES) * 2, "each rename waits its own pauses"
        assert self._retried(str(destination) + INSTALL.UNPACKING_SUFFIX) in str(excinfo.value)

    def test_a_previous_tree_that_cannot_be_cleared_claims_no_wait(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``remove_tree(previous)`` is not retried, so its refusal must not carry the clause."""
        destination = self._previous_tree(tmp_path)
        real_remove = INSTALL.remove_tree

        def remove_tree(path):
            if path.endswith(INSTALL.SUPERSEDED_SUFFIX):
                raise PermissionError(13, "The process cannot access the file", path)
            return real_remove(path)

        monkeypatch.setattr(INSTALL, "remove_tree", remove_tree)
        attempts, paused = self._rename_failing(monkeypatch, str(destination), INSTALL.UNPACKING_SUFFIX)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        message = str(excinfo.value)
        assert "could not be replaced" in message and "unchanged" in message
        assert " attempts over " not in message
        assert attempts == {str(destination): 0, INSTALL.UNPACKING_SUFFIX: 0} and paused == []
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()

    # -- an interrupt during a retry's pause (the window is seconds long) --

    @staticmethod
    def _interrupting(monkeypatch: pytest.MonkeyPatch, after: int) -> list[float]:
        """``time.sleep`` recording *after* pauses, then raising ``KeyboardInterrupt`` as Ctrl+C would."""
        paused: list[float] = []

        def sleep(delay):
            if len(paused) == after:
                raise KeyboardInterrupt
            paused.append(delay)

        monkeypatch.setattr(INSTALL.time, "sleep", sleep)
        return paused

    @staticmethod
    def _renames(
        monkeypatch: pytest.MonkeyPatch,
        refuse: Callable[[str, int], bool],
        error: Callable[[str], OSError] | None = None,
    ) -> list[str]:
        """``os.rename`` refusing whenever ``refuse(source, attempt)`` says so; the attempts are recorded.

        The refusal is ``PermissionError`` -- the scanner's -- unless *error* builds another from the source.
        """
        real = os.rename
        attempts: list[str] = []

        def rename(source, target):
            spelled = os.fspath(source)
            attempts.append(spelled)
            if refuse(spelled, attempts.count(spelled)):
                if error is not None:
                    raise error(spelled)
                raise PermissionError(13, "The process cannot access the file", spelled)
            return real(source, target)

        monkeypatch.setattr(INSTALL.os, "rename", rename)
        return attempts

    @pytest.mark.parametrize("with_previous", [False, True], ids=["first-install", "repair"])
    def test_an_interrupt_while_the_staged_in_rename_waits_puts_the_previous_tree_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_previous: bool
    ) -> None:
        if with_previous:
            destination = self._previous_tree(tmp_path)
        else:
            destination = self._fresh_destination(tmp_path)
        staging = str(destination) + INSTALL.UNPACKING_SUFFIX
        previous = str(destination) + INSTALL.SUPERSEDED_SUFFIX
        attempts = self._renames(monkeypatch, lambda source, _attempt: source == staging)
        paused = self._interrupting(monkeypatch, after=2)
        with pytest.raises(KeyboardInterrupt):
            INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        assert attempts.count(staging) == 3 and paused == list(INSTALL.RENAME_RETRY_PAUSES[:2])
        if with_previous:
            assert attempts.count(previous) == 1, "put back with one attempt, never a wait"
            assert (destination / "keep.txt").read_bytes() == b"the previous tree", "the live tree is back"
        else:
            assert previous not in attempts and not destination.exists()
        assert not Path(previous).exists()
        assert not Path(staging).exists(), "the staging tree is discarded"

    def test_an_interrupt_while_the_put_back_waits_still_tries_it_once_more(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        destination = self._previous_tree(tmp_path)
        staging = str(destination) + INSTALL.UNPACKING_SUFFIX
        previous = str(destination) + INSTALL.SUPERSEDED_SUFFIX
        attempts = self._renames(
            monkeypatch, lambda source, attempt: source == staging or (source == previous and attempt == 1)
        )
        every = len(INSTALL.RENAME_RETRY_PAUSES)
        paused = self._interrupting(monkeypatch, after=every)  # the put-back's first pause is interrupted
        with pytest.raises(KeyboardInterrupt):
            INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        assert attempts.count(staging) == every + 1 and paused == list(INSTALL.RENAME_RETRY_PAUSES)
        assert attempts.count(previous) == 2, "the retried put-back's first attempt, then the one last attempt"
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"
        assert not Path(previous).exists() and not Path(staging).exists()

    def test_an_interrupt_whose_put_back_is_refused_leaves_the_tree_aside_whole(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """What the guarantee does not reach: the interrupt propagates, and the tree is at ``.previous``."""
        destination = self._previous_tree(tmp_path)
        staging = str(destination) + INSTALL.UNPACKING_SUFFIX
        previous = Path(str(destination) + INSTALL.SUPERSEDED_SUFFIX)
        attempts = self._renames(monkeypatch, lambda source, _attempt: source in (staging, str(previous)))
        self._interrupting(monkeypatch, after=0)
        with pytest.raises(KeyboardInterrupt):
            INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        assert attempts.count(str(previous)) == 1
        assert (previous / "keep.txt").read_bytes() == b"the previous tree", "moved aside, never deleted"
        assert not destination.exists() and not Path(staging).exists()

    # -- the retried rename (an on-access scanner holding the files just written) --

    @pytest.mark.parametrize("with_previous", [False, True], ids=["first-install", "repair"])
    def test_a_staged_in_rename_refused_twice_then_allowed_completes_the_swap(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_previous: bool
    ) -> None:
        """An on-access scanner lets go after two refusals, and the swap completes through ``unpack_payload``."""
        if with_previous:
            destination = self._previous_tree(tmp_path)
        else:
            destination = self._fresh_destination(tmp_path)
        staging = str(destination) + INSTALL.UNPACKING_SUFFIX
        attempts = self._renames(monkeypatch, lambda source, attempt: source == staging and attempt <= 2)
        paused = self._pauses(monkeypatch)
        INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        assert (destination / "bin" / "node").read_bytes() == _NODE_SCRIPT
        assert not (destination / "keep.txt").exists(), "the previous tree is replaced"
        assert attempts.count(staging) == 3, "refused twice, then allowed"
        assert paused == list(INSTALL.RENAME_RETRY_PAUSES[:2])
        assert not Path(staging).exists()
        assert not Path(str(destination) + INSTALL.SUPERSEDED_SUFFIX).exists(), "the previous tree is discarded"

    @staticmethod
    def _refusing(monkeypatch: pytest.MonkeyPatch, errors: list[OSError]) -> list[str]:
        """``os.rename`` raising *errors* in order, then renaming for real; the attempts are recorded."""
        real = os.rename
        attempts: list[str] = []

        def rename(source, target):
            attempts.append(os.fspath(source))
            if len(attempts) <= len(errors):
                raise errors[len(attempts) - 1]
            return real(source, target)

        monkeypatch.setattr(INSTALL.os, "rename", rename)
        return attempts

    @pytest.mark.parametrize("refusals", [1, 2, len(INSTALL.RENAME_RETRY_PAUSES)])
    def test_a_rename_refused_then_allowed_is_a_success(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusals: int
    ) -> None:
        destination = self._fresh_destination(tmp_path)
        staging = str(destination) + INSTALL.UNPACKING_SUFFIX
        attempts = self._refusing(monkeypatch, [PermissionError(13, "Access is denied", staging)] * refusals)
        paused = self._pauses(monkeypatch)
        Path(staging).mkdir(parents=True)
        (Path(staging) / "python.exe").write_bytes(b"just written")
        INSTALL.rename_tree(staging, str(destination))
        assert (destination / "python.exe").read_bytes() == b"just written"
        assert not Path(staging).exists()
        assert attempts == [staging] * (refusals + 1)
        assert paused == list(INSTALL.RENAME_RETRY_PAUSES[:refusals])

    def test_a_rename_refused_every_time_raises_the_last_refusal_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source, target = str(tmp_path / "staged"), str(tmp_path / "live")
        every = len(INSTALL.RENAME_RETRY_PAUSES) + 1
        errors: list[OSError] = [PermissionError(13, f"Access is denied ({n})", source) for n in range(every)]
        attempts = self._refusing(monkeypatch, errors)
        paused = self._pauses(monkeypatch)
        with pytest.raises(PermissionError) as excinfo:
            INSTALL.rename_tree(source, target)
        assert excinfo.value is errors[-1]
        assert excinfo.value.errno == 13 and excinfo.value.filename == source
        assert attempts == [source] * every
        assert paused == list(INSTALL.RENAME_RETRY_PAUSES), "no pause after the last attempt"

    def test_a_refusal_that_turns_into_another_error_stops_at_that_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source, target = str(tmp_path / "staged"), str(tmp_path / "live")
        gone = FileNotFoundError(2, "No such file or directory", source)
        attempts = self._refusing(monkeypatch, [PermissionError(13, "Access is denied", source), gone])
        paused = self._pauses(monkeypatch)
        with pytest.raises(FileNotFoundError) as excinfo:
            INSTALL.rename_tree(source, target)
        assert excinfo.value is gone
        assert attempts == [source] * 2 and paused == [INSTALL.RENAME_RETRY_PAUSES[0]]

    @pytest.mark.parametrize("failing", ["staged-in", "moved-aside"])
    def test_a_rename_refused_by_an_error_that_waiting_does_not_clear_is_tried_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
    ) -> None:
        destination = self._previous_tree(tmp_path)
        source = str(destination) + INSTALL.UNPACKING_SUFFIX if failing == "staged-in" else str(destination)
        attempts = self._renames(
            monkeypatch,
            lambda spelled, _attempt: spelled == source,
            lambda spelled: OSError(28, "No space left on device", spelled),
        )
        paused = self._pauses(monkeypatch)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        message = str(excinfo.value)
        assert attempts.count(source) == 1 and paused == []
        assert "could not be replaced" in message and "unchanged" in message and " attempts over " not in message
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"

    def test_the_retried_clause_is_derived_from_the_pauses(self) -> None:
        pauses = INSTALL.RENAME_RETRY_PAUSES
        assert len(pauses) + 1 == 8 and round(sum(pauses), 2) == 7.85, "the documents' published figures"
        assert INSTALL.RENAME_RETRY_CLAUSE == " after 8 attempts over 7.85 s"

    def test_a_previous_tree_an_interrupted_swap_left_is_removed_first(self, tmp_path: Path) -> None:
        destination = self._previous_tree(tmp_path)
        leftover = Path(str(destination) + INSTALL.SUPERSEDED_SUFFIX)
        leftover.mkdir()
        (leftover / "stale.bin").write_bytes(b"from an interrupted swap")
        INSTALL.unpack_payload(str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(destination))
        assert (destination / "bin" / "node").read_bytes() == _NODE_SCRIPT
        assert not (destination / "keep.txt").exists()
        assert not leftover.exists()

    # -- the zip container's own refusals --

    @pytest.mark.parametrize(
        ("entries", "said"),
        [
            pytest.param([("lead/", b"", 0o40755)], "holds nothing", id="only-the-leading-directory"),
            pytest.param([("loose.txt", b"x", 0o100644)], "at its root", id="a-file-at-the-root"),
            pytest.param([("lead/../../escape.txt", b"x", 0o100644)], "outside", id="dot-dot"),
            pytest.param(
                [("lead/a.txt", b"x", 0o100644), ("other/b.txt", b"x", 0o100644)],
                "beside",
                id="two-leading-directories",
            ),
            pytest.param(
                [("lead/", b"", 0o40755), ("lead/npm", b"../lib/npm-cli.js", 0o120777)], "symbolic link", id="a-link"
            ),
        ],
    )
    def test_a_zip_the_rule_cannot_place_is_refused_and_the_previous_tree_stays(
        self, tmp_path: Path, entries, said
    ) -> None:
        destination = tmp_path / "home" / "runtime" / "node"
        destination.mkdir(parents=True)
        (destination / "keep.txt").write_bytes(b"the previous tree")
        archive = _write_zip(tmp_path / "node.zip", entries)
        before = _tree_outside(tmp_path, destination)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(archive), str(destination))
        assert said in str(excinfo.value)
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()
        assert _tree_outside(tmp_path, destination) == before

    def test_a_zip_that_is_not_a_zip_is_one_sentence(self, tmp_path: Path) -> None:
        archive = tmp_path / "node.zip"
        archive.write_bytes(b"PK but not really a zip")
        destination = tmp_path / "runtime" / "node"
        destination.mkdir(parents=True)
        (destination / "keep.txt").write_bytes(b"the previous tree")
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(archive), str(destination))
        assert "could not be unpacked" in str(excinfo.value) and str(excinfo.value).count("\n") == 0
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"

    @pytest.mark.parametrize("damage", ["garbage", "truncated"])
    def test_a_damaged_payload_is_one_sentence_and_the_previous_tree_stays(self, tmp_path: Path, damage) -> None:
        archive = tmp_path / "payload.tar.xz"
        if damage == "garbage":
            archive.write_bytes(b"this is not an archive at all")
        else:
            entries = [("dir", "payload", b"", 0o755), ("file", "payload/big.js", os.urandom(200_000), 0o644)]
            whole = _write_tar(tmp_path / "whole.tar.xz", entries).read_bytes()
            archive.write_bytes(whole[: len(whole) // 2])
        destination = tmp_path / "runtime" / "payload"
        destination.mkdir(parents=True)
        (destination / "keep.txt").write_bytes(b"the previous tree")
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.unpack_payload(str(archive), str(destination))
        message = str(excinfo.value)
        assert "could not be unpacked" in message and "`current`" in message
        assert message.count("\n") == 0, "one sentence"
        assert (destination / "keep.txt").read_bytes() == b"the previous tree"
        assert not Path(str(destination) + INSTALL.UNPACKING_SUFFIX).exists()

    def test_the_uninstall_and_the_removal_take_the_runtime_with_the_version(self, tmp_path: Path) -> None:
        """No new code: the ``remove`` step's ``remove_tree`` already takes the whole version directory."""
        version = tmp_path / "SWCraft" / "versions" / "0.6.0"
        INSTALL.unpack_payload(
            str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(version / "runtime" / "node")
        )
        (version / "bin").mkdir()
        (version / "bin" / "node.exe").write_bytes(_NODE_SCRIPT)
        INSTALL.remove_tree(str(version))
        assert not version.exists()
        INSTALL.remove_tree(str(tmp_path / "SWCraft"))
        assert not (tmp_path / "SWCraft").exists()

    def test_a_link_in_the_version_is_removed_and_never_followed(self, tmp_path: Path) -> None:
        """A link inside a version directory is removed as a link; its target outside stays."""
        skip_without_symlink_support(tmp_path)
        version = tmp_path / "SWCraft" / "versions" / "0.6.0"
        INSTALL.unpack_payload(
            str(_write_tar(tmp_path / "node.tar.xz", _node_shaped())), str(version / "runtime" / "node")
        )
        (version / "bin").mkdir()
        outside = tmp_path / "outside-node"
        outside.write_bytes(b"not the installation's")
        os.symlink(os.path.join("..", "runtime", "node", "bin", "node"), version / "bin" / "node")
        os.symlink(outside, version / "bin" / "stray")
        INSTALL.remove_tree(str(version))
        assert not version.exists()
        assert outside.read_bytes() == b"not the installation's", "a link is removed, never followed"


class TestNodeIsPlaced:
    """:func:`install.place_node` on real files -- a link on POSIX and a copy on Windows."""

    @staticmethod
    def _installation(tmp_path: Path) -> Path:
        home = tmp_path / "SWCraft"
        version = home / "versions" / VERSION
        (version / "runtime" / "node" / "bin").mkdir(parents=True)
        (version / "runtime" / "node" / "bin" / "node").write_bytes(_NODE_SCRIPT)
        (version / "bin").mkdir()
        return home

    def test_the_posix_link_is_relative_and_resolves_through_current(self, tmp_path: Path) -> None:
        skip_without_symlink_support(tmp_path)
        home = self._installation(tmp_path)
        version = home / "versions" / VERSION
        os.symlink(version, home / "current", target_is_directory=True)
        target = INSTALL.node_placement_target(PurePosixPath("/unused") / "versions" / VERSION, "posix")
        INSTALL.place_node(str(version / "bin" / "node"), target, "posix")
        assert os.readlink(version / "bin" / "node") == "../runtime/node/bin/node"
        through_current = home / "current" / "bin" / "node"
        assert through_current.resolve() == (version / "runtime" / "node" / "bin" / "node").resolve()
        assert through_current.read_bytes() == _NODE_SCRIPT

    def test_a_repair_replaces_the_link_the_previous_run_left(self, tmp_path: Path) -> None:
        skip_without_symlink_support(tmp_path)
        version = self._installation(tmp_path) / "versions" / VERSION
        os.symlink("../somewhere/else", version / "bin" / "node")
        INSTALL.place_node(str(version / "bin" / "node"), "../runtime/node/bin/node", "posix")
        assert os.readlink(version / "bin" / "node") == "../runtime/node/bin/node"

    def test_a_payload_without_bin_node_is_refused_and_leaves_no_link(self, tmp_path: Path) -> None:
        skip_without_symlink_support(tmp_path)
        version = self._installation(tmp_path) / "versions" / VERSION
        (version / "runtime" / "node" / "bin" / "node").unlink()
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.place_node(str(version / "bin" / "node"), "../runtime/node/bin/node", "posix")
        assert "does not carry" in str(excinfo.value)
        assert not os.path.lexists(version / "bin" / "node")

    def test_a_directory_where_node_goes_is_refused(self, tmp_path: Path) -> None:
        version = self._installation(tmp_path) / "versions" / VERSION
        (version / "bin" / "node").mkdir()
        (version / "bin" / "node" / "precious.txt").write_bytes(b"somebody's")
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.place_node(str(version / "bin" / "node"), "../runtime/node/bin/node", "posix")
        assert "is a directory" in str(excinfo.value)
        assert (version / "bin" / "node" / "precious.txt").read_bytes() == b"somebody's"

    def test_the_windows_copy_carries_the_payloads_bytes(self, tmp_path: Path) -> None:
        """Asserted on this host's filesystem, which is all a copy needs: the bytes, not the image."""
        version = tmp_path / "SWCraft" / "versions" / VERSION
        (version / "runtime" / "node").mkdir(parents=True)
        (version / "Scripts").mkdir()
        payload = b"MZ" + os.urandom(4096)
        (version / "runtime" / "node" / "node.exe").write_bytes(payload)
        (version / "Scripts" / "node.exe").write_bytes(b"the previous run's copy")
        source = str(version / "runtime" / "node" / "node.exe")
        INSTALL.place_node(str(version / "Scripts" / "node.exe"), source, "nt")
        assert (version / "Scripts" / "node.exe").read_bytes() == payload
        assert not (version / "Scripts" / "node.exe").is_symlink(), "a copy, never a link"

    def test_a_windows_copy_with_no_source_is_one_sentence(self, tmp_path: Path) -> None:
        (tmp_path / "Scripts").mkdir()
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.place_node(str(tmp_path / "Scripts" / "node.exe"), str(tmp_path / "missing" / "node.exe"), "nt")
        assert "could not be placed" in str(excinfo.value)
        assert str(excinfo.value).count("\n") == 0


class TestTheLinkIsReplacedNeverTheDirectory:
    """``replace_link`` on the platform the suite runs on.

    The Windows first spelling -- ``_winapi.CreateJunction``, with ``mklink /J`` behind it -- is made unavailable on
    every host (:func:`_without_the_first_spelling`), because on the Windows runner it works and would end a case
    before the chain it is about; the archive install's ``artifact`` cases measure it. Asserted here is the rule
    governing both halves: an existing link is removed and remade, and a real directory in the link's place is a
    refusal rather than an ``rmtree``.

    The cases that hand ``replace_link`` the ``"posix"`` platform reach ``os.symlink`` inside the installer, which
    Windows performs only with ``SeCreateSymbolicLinkPrivilege`` (else ``WinError 1314``), so they are guarded by
    :func:`symlink_support.skip_without_symlink_support` rather than by a platform check.
    """

    def test_an_existing_link_is_replaced(self, tmp_path: Path) -> None:
        skip_without_symlink_support(tmp_path)
        first = tmp_path / "versions" / "0.6.0"
        second = tmp_path / "versions" / "0.7.0"
        first.mkdir(parents=True)
        second.mkdir(parents=True)
        current = tmp_path / "current"
        INSTALL.replace_link(str(current), str(first), "posix")
        INSTALL.replace_link(str(current), str(second), "posix")
        assert current.is_symlink()
        assert current.resolve() == second.resolve()

    def test_a_real_directory_in_the_links_place_is_refused_by_name(self, tmp_path: Path) -> None:
        current = tmp_path / "current"
        current.mkdir()
        (current / "keepme.txt").write_text("not the installer's\n", encoding="utf-8", newline="\n")
        target = tmp_path / "versions" / "0.7.0"
        target.mkdir(parents=True)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.replace_link(str(current), str(target), "posix")
        assert "current" in str(excinfo.value)
        assert (current / "keepme.txt").is_file(), "a refusal deletes nothing"

    @staticmethod
    def _as_a_junction(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
        """Make *path* -- a real, empty directory -- read the way a Windows junction reads.

        ``os.path.islink`` says no and ``os.lstat`` carries the mount-point reparse tag, stated on a host where no
        junction can be made. Only *path* is affected.
        """
        real_lstat = os.lstat

        class _JunctionStat:
            """The real directory's stat with the junction's tag on top -- and only while it is a directory."""

            st_reparse_tag = INSTALL._JUNCTION_REPARSE_TAG

            def __init__(self, real) -> None:
                self._real = real

            def __getattr__(self, name):
                return getattr(self._real, name)

        def lstat(target, *args, **kwargs):
            result = real_lstat(target, *args, **kwargs)
            if os.fspath(target) == str(path) and stat.S_ISDIR(result.st_mode):
                return _JunctionStat(result)
            return result

        monkeypatch.setattr(INSTALL.os, "lstat", lstat)

    def test_a_junction_is_a_link_and_a_directory_is_not(self, tmp_path: Path, monkeypatch) -> None:
        junction = tmp_path / "current"
        junction.mkdir()
        plain = tmp_path / "plain"
        plain.mkdir()
        self._as_a_junction(monkeypatch, junction)
        assert INSTALL.is_link(str(junction))
        assert not INSTALL.is_link(str(plain))
        assert not INSTALL.is_link(str(tmp_path / "absent"))

    def test_a_junction_in_the_links_place_is_replaced_not_refused(self, tmp_path: Path, monkeypatch) -> None:
        """A repair on Windows replaces the junction the first install made rather than refusing it.

        ``os.remove`` refuses a directory, so the removal has to reach ``os.rmdir``, the spelling that takes a junction
        on Windows.
        """
        skip_without_symlink_support(tmp_path)
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)
        current = tmp_path / "current"
        current.mkdir()
        self._as_a_junction(monkeypatch, current)
        INSTALL.replace_link(str(current), str(target), "posix")
        assert current.is_symlink() and current.resolve() == target.resolve()

    def test_remove_tree_removes_a_junction_and_never_what_it_points_at(self, tmp_path: Path, monkeypatch) -> None:
        current = tmp_path / "current"
        current.mkdir()
        self._as_a_junction(monkeypatch, current)
        removed: list[str] = []
        monkeypatch.setattr(INSTALL.shutil, "rmtree", lambda path, *a, **k: removed.append(("rmtree", path)))
        INSTALL.remove_tree(str(current))
        assert removed == [], "a link is removed as a link, never walked"
        assert not current.exists()

    def test_a_cmd_exe_that_cannot_be_started_still_reaches_the_third_spelling(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A ``cmd.exe`` that cannot be started still lets the chain reach ``os.symlink``.

        The middle spelling runs through ``run_argv``, which raises an :class:`InstallError` for a program that will
        not start; ``replace_link``'s ``except InstallError: raise`` once let that escape, so the ``os.symlink``
        fallback was unreachable on any host without a working ``cmd.exe``. Both Windows spellings are made to fail as
        on such a host: ``_winapi`` unimportable and ``subprocess.run`` answering ``FileNotFoundError`` for
        ``cmd.exe``. The third spelling is a real symlink, so a host that refuses one skips.
        """
        _without_the_first_spelling(monkeypatch)
        monkeypatch.setattr(INSTALL.subprocess, "run", _unstartable)
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)
        symlink_or_skip(tmp_path / "probe", target)
        link = tmp_path / "current"
        INSTALL._create_windows_junction(str(link), str(target))
        assert link.is_symlink() and link.resolve() == target.resolve()

    def test_when_no_spelling_works_the_refusal_names_all_three(self, tmp_path: Path) -> None:
        """The fallback chain is only a chain if its report says what each one did."""
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)
        blocked = tmp_path / "blocked"
        blocked.write_text("not a directory\n", encoding="utf-8", newline="\n")
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL._create_windows_junction(str(blocked / "current"), str(target))
        message = str(excinfo.value)
        assert "CreateJunction" in message and "mklink /J" in message and "os.symlink" in message


class TestTheLinkDispatchAndTheMklinkResult:
    """The link dispatch and the ``mklink`` result, both pinned against a flipped operator.

    ``replace_link``'s ``if platform == "nt"`` and ``_create_windows_junction``'s ``if code == 0`` survived operator
    mutation: the class above reaches ``replace_link`` on ``"posix"`` only, and no case gave ``mklink`` an exit code.
    The dispatch is asserted by recording which link maker ran; the ``mklink`` result by stubbing :func:`run_argv`,
    the only thing between this file and a process. Not reached: Windows -- every case starts one spelling down the
    chain, and what a real ``mklink /J`` does is not observed here.
    """

    @staticmethod
    def _record_symlink(monkeypatch: pytest.MonkeyPatch) -> list:
        made: list = []
        monkeypatch.setattr(INSTALL.os, "symlink", lambda *args, **kwargs: made.append(args))
        return made

    def test_windows_links_through_the_junction_and_posix_does_not(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        junctions: list = []
        monkeypatch.setattr(INSTALL, "_create_windows_junction", lambda path, target: junctions.append((path, target)))
        made = self._record_symlink(monkeypatch)
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)
        link = tmp_path / "current"

        INSTALL.replace_link(str(link), str(target), "nt")

        assert junctions == [(str(link), str(target))]
        assert made == [], "the Windows branch does not also call os.symlink"

    def test_posix_links_through_os_symlink_and_never_the_junction(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        junctions: list = []
        monkeypatch.setattr(INSTALL, "_create_windows_junction", lambda path, target: junctions.append((path, target)))
        made = self._record_symlink(monkeypatch)
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)
        link = tmp_path / "current"

        INSTALL.replace_link(str(link), str(target), "posix")

        assert junctions == []
        assert made == [(str(target), str(link))]

    def test_a_mklink_that_exits_zero_is_the_answer(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """`mklink /J` succeeded, so the third spelling must not run."""
        monkeypatch.setattr(INSTALL, "run_argv", lambda argv: 0)
        made = self._record_symlink(monkeypatch)
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)

        INSTALL._create_windows_junction(str(tmp_path / "current"), str(target))

        assert made == [], "a successful mklink is the answer; os.symlink is not tried after it"

    def test_a_mklink_that_exits_non_zero_falls_through_and_names_the_code(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """…and one that ran and failed is an *attempt*, with its code in the report."""
        _without_the_first_spelling(monkeypatch)
        monkeypatch.setattr(INSTALL, "run_argv", lambda argv: 3)

        def refuse(*args, **kwargs):
            raise OSError(1, "Operation not permitted")

        monkeypatch.setattr(INSTALL.os, "symlink", refuse)
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)

        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL._create_windows_junction(str(tmp_path / "current"), str(target))

        message = str(excinfo.value)
        assert "mklink /J (exit code 3)" in message, message
        assert "os.symlink" in message, "the third spelling still ran"


class TestTheExtensionIdIsThePackagesOwn:
    """``EXTENSION_ID`` is a literal, and it must stay the manifest's ``publisher.name``.

    ``install.py`` runs before any wheel is installed and cannot read ``vscode_extension/package.json`` (the file is
    not in the archive). A renamed publisher or extension would make ``--uninstall`` silently leave the extension
    behind, because ``code --uninstall-extension`` on an unknown id is not an error the installer reads as one. Not
    reached: whether ``code`` accepts the id; this is a string comparison.
    """

    def test_it_equals_the_manifests_publisher_and_name(self) -> None:
        manifest = json.loads((REPO_ROOT / "vscode_extension" / "package.json").read_text(encoding="utf-8"))
        assert INSTALL.EXTENSION_ID == f"{manifest['publisher']}.{manifest['name']}", (
            "`code --uninstall-extension` takes `publisher.name`; a rename here leaves the "
            "extension installed after `--uninstall` and says nothing"
        )


class TestTheInterpreterIsAsked:
    """``interpreter_stamp`` -- the real seam, run against real interpreters.

    This is the one seam in the file that runs a subprocess on the host the suite
    runs on, so what it witnesses is this host's interpreters. It does not reach
    Windows, ``py -3.11`` or an interpreter this host does not carry.
    """

    def test_the_running_interpreter_answers_for_itself(self) -> None:
        assert INSTALL.interpreter_stamp([sys.executable]) == INSTALL.current_stamp()

    def test_an_empty_argv_falls_back_to_the_running_interpreter(self) -> None:
        assert INSTALL.interpreter_stamp(()) == INSTALL.current_stamp()

    def test_an_interpreter_that_is_not_there_is_one_sentence(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.interpreter_stamp(["/nonexistent/python3.11"])
        assert "/nonexistent/python3.11" in str(excinfo.value)

    def test_a_program_that_answers_nothing_is_one_sentence(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.interpreter_stamp([sys.executable, "-c", "print('hello')", "--"])
        assert "--python" in str(excinfo.value)


class TestNeitherProbeCanHang:
    """Neither question this file asks a subprocess can hang.

    ``interpreter_stamp`` and ``venv_is_usable`` start an interpreter to ask it something. ``check-platform`` runs on
    every non-``--index-url`` install, so a ``--python`` that starts and blocks (a wrapper that prompts, a shim
    reading stdin) would hang the installer silently; under the VS Code extension the child's stdin is a pipe nobody
    writes, there is no cancellation, and the in-flight guard then refuses both toolchain commands for the life of
    the window. So both get ``stdin=subprocess.DEVNULL`` and a bound. ``run_argv`` is the run, not a question, so it
    gets no bound; it keeps the inherited stdin only with a log-free run (``--verbose``, ``--uninstall``) and gets
    ``DEVNULL`` when its output goes to ``install.log`` (``TestTheLog``).

    Not reached: a probe that answers slowly but within the bound still costs that time.
    """

    #: Sleeps 30 s, bounded by a shortened `PROBE_TIMEOUT_SECONDS`: a real blocked subprocess, run in under a second.
    _BLOCKS = "import time; time.sleep(30)"

    def test_an_interpreter_that_starts_and_blocks_is_one_sentence(self, monkeypatch) -> None:
        monkeypatch.setattr(INSTALL, "PROBE_TIMEOUT_SECONDS", 0.5)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.interpreter_stamp((sys.executable, "-c", self._BLOCKS))
        message = str(excinfo.value)
        assert sys.executable in message and "--python" in message

    def test_a_venv_interpreter_that_blocks_is_not_usable(self, monkeypatch, tmp_path: Path) -> None:
        """`plan_install` reads this as "rebuild it", which is the recoverable answer."""
        monkeypatch.setattr(INSTALL, "PROBE_TIMEOUT_SECONDS", 0.5)
        blocking = tmp_path / "python"
        blocking.write_text(
            f"#!/bin/sh\nexec {sys.executable} -c 'import time; time.sleep(30)'\n",
            encoding="utf-8",
            newline="\n",
        )
        blocking.chmod(0o755)
        assert INSTALL.venv_is_usable(str(blocking)) is False

    def test_neither_probe_inherits_stdin(self, monkeypatch) -> None:
        """A probe can never read from the console: a prompting wrapper would sit until the bound expires.

        Under the extension there is no console to answer it at all.
        """
        calls = []
        real = INSTALL.subprocess.run

        def record(argv, **kwargs):
            calls.append(kwargs)
            return real([sys.executable, "-c", "print()"], **kwargs)

        monkeypatch.setattr(INSTALL.subprocess, "run", record)
        with contextlib.suppress(INSTALL.InstallError):
            INSTALL.interpreter_stamp((sys.executable,))
        INSTALL.venv_is_usable(sys.executable)

        assert len(calls) == 2, "both probes ran"
        for kwargs in calls:
            assert kwargs["stdin"] is INSTALL.subprocess.DEVNULL
            assert kwargs["timeout"] == INSTALL.PROBE_TIMEOUT_SECONDS


class TestTheVenvIsProbed:
    def test_a_directory_with_no_interpreter_is_not_usable(self, tmp_path: Path) -> None:
        assert INSTALL.venv_is_usable(str(tmp_path / "bin" / "python")) is False

    def test_the_running_interpreter_is_usable(self) -> None:
        assert INSTALL.venv_is_usable(sys.executable) is True


class TestOsErrorsAreSentences:
    """An ``OSError`` from a spawn or a link is a sentence, not a traceback."""

    def test_a_program_that_cannot_be_started_names_itself(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.run_argv(["/nonexistent/python3.11", "-m", "venv", "/tmp/x"])
        assert "/nonexistent/python3.11" in str(excinfo.value)

    def test_a_link_that_cannot_be_made_names_both_paths(self, tmp_path: Path) -> None:
        """A link whose parent is a *file* -- `os.symlink` raises `NotADirectoryError`."""
        blocked = tmp_path / "blocked"
        blocked.write_text("not a directory\n", encoding="utf-8", newline="\n")
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.replace_link(str(blocked / "current"), str(target), "posix")
        assert "current" in str(excinfo.value) and str(target) in str(excinfo.value)


class TestTheCommandInterpreterIsHandedNothingItWouldReParse:
    """``cmd.exe /c`` re-parses its command line, so no step hands it a metacharacter.

    The two ``cmd.exe`` call sites are argv lists, so no shell is involved, but ``subprocess`` joins a list on Windows
    with :func:`subprocess.list2cmdline`, which quotes for the C runtime's rules -- an argument containing a space, a
    tab or a quote, and nothing else. After ``/c``, ``cmd.exe`` re-reads the remainder with its own parser, in which
    ``&``, ``|``, ``<``, ``>``, ``^`` and ``%`` are structure: a ``code.cmd`` under ``C:\\a&b\\`` or a ``--home``
    there would split into two commands, the second a program nobody named.

    The refusal is :func:`run_argv`'s, the one function through which a step's argv reaches the operating system;
    both call sites catch what it raises and have their answer for a ``cmd.exe`` that will not run (the junction
    falls through to its third spelling; the ``vsix`` step reports and leaves the toolchain installed). The probes
    that spawn directly cannot name ``cmd.exe``; :class:`TestTheSpawnSitesAreEnumerated` pins the spawn sites by
    name.

    Not reached: Windows. The refusal is reasoned from ``cmd``'s documented parser and ``list2cmdline``'s source, not
    observed. Whether a quoted argument would have been safe is deliberately not relied on: staking correctness on
    the interaction of two quoting rules on a platform nothing here runs is what the refusal replaces.
    """

    def _recorded(self, monkeypatch) -> list:
        started: list[tuple] = []

        class _Completed:
            returncode = 0

        def record(argv, **kwargs):
            started.append(tuple(argv))
            return _Completed()

        monkeypatch.setattr(INSTALL.subprocess, "run", record)
        return started

    def test_a_cmd_argument_with_a_separator_starts_nothing(self, monkeypatch) -> None:
        started = self._recorded(monkeypatch)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.run_argv(["cmd.exe", "/c", r"C:\a&b\code.cmd", "--install-extension", "x.vsix"])
        assert started == [], "the whole point: nothing is handed to CreateProcess"
        message = str(excinfo.value)
        assert r"C:\a&b\code.cmd" in message and "&" in message
        assert "cmd.exe" in message

    @pytest.mark.parametrize("character", list(INSTALL.CMD_REPARSED_CHARACTERS))
    def test_every_character_cmd_re_reads_is_refused(self, monkeypatch, character: str) -> None:
        """Parametrized over the constant, not a copy of its members, so the case count follows it.

        Not reached: whether the constant is complete -- that ``(`` and ``)`` are rightly absent is decided beside the
        constant and defused by :func:`code_argv`'s ``call``.
        """
        self._recorded(monkeypatch)
        with pytest.raises(INSTALL.InstallError):
            INSTALL.run_argv(["cmd.exe", "/c", "C:\\tools\\a" + character + "b\\code.cmd"])

    def test_the_constant_is_the_one_the_refusal_sentence_offers(self, monkeypatch) -> None:
        """The sentence tells the user which characters to avoid; it must be the constant."""
        self._recorded(monkeypatch)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.run_argv(["cmd.exe", "/c", r"C:\a&b\code.cmd"])
        assert INSTALL.CMD_REPARSED_CHARACTERS in str(excinfo.value)

    def test_no_character_may_leave_the_constant_unnoticed(self) -> None:
        """The constant may grow but never drop below the characters ``cmd`` treats as structure.

        Deleting a character makes a parametrized case disappear, which fails nothing, so the floor is asserted as a
        subset, each character with the role ``cmd /?`` gives it. Not reached: whether the set is the right floor --
        it is read from ``cmd``'s documentation, not measured.
        """
        roles = {
            "&": "separates two commands",
            "|": "pipes one command into the next",
            "<": "redirects input",
            ">": "redirects output",
            "^": "escapes the character after it",
            "%": "starts a variable reference",
            '"': "opens a quoted region",
        }
        missing = sorted(character for character in roles if character not in INSTALL.CMD_REPARSED_CHARACTERS)
        assert missing == [], "".join(f"{character} {roles[character]}; " for character in missing)

    def test_the_refusal_is_the_one_the_two_call_sites_already_catch(self, monkeypatch) -> None:
        """`ProgramWillNotStart`, so `_reason_of` gives the reason without the sentence.

        Both callers embed the reason in a sentence of their own -- "mklink /J
        (...)" and "`code` could not be started (...)" -- and a plain
        `InstallError` would nest a whole sentence inside each.
        """
        self._recorded(monkeypatch)
        with pytest.raises(INSTALL.ProgramWillNotStart) as excinfo:
            INSTALL.run_argv(["cmd.exe", "/c", r"C:\a&b\code.cmd"])
        assert excinfo.value.program == "cmd.exe"
        assert "&" in excinfo.value.reason
        assert not excinfo.value.reason.endswith("."), "a reason, not a sentence"

    def test_the_same_characters_reach_a_program_that_is_not_cmd(self, monkeypatch) -> None:
        """The guard is about ``cmd``'s parser, not about paths.

        ``pip``, ``python -m venv`` and a POSIX ``code`` are handed to the operating
        system with their arguments intact, and a ``&`` in a POSIX path is an
        ordinary character. Refusing it everywhere would refuse installs that work.
        """
        started = self._recorded(monkeypatch)
        assert INSTALL.run_argv(["/usr/local/bin/code", "--install-extension", "/tmp/a&b.vsix"]) == 0
        assert started == [("/usr/local/bin/code", "--install-extension", "/tmp/a&b.vsix")]

    def test_a_windows_code_with_no_metacharacter_is_still_run(self, monkeypatch) -> None:
        started = self._recorded(monkeypatch)
        assert INSTALL.run_argv(["cmd.exe", "/c", WIN_CODE, "--version"]) == 0
        assert started == [("cmd.exe", "/c", WIN_CODE, "--version")]

    def test_the_junction_records_it_as_an_attempt_and_reaches_the_third_spelling(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        """The ``mklink /J`` fallback carries ``--home`` into ``cmd``, so an offending target is refused there.

        A refused attempt belongs in the list of attempts, and ``os.symlink`` -- the Developer-Mode spelling -- still
        runs; the refusal comes before ``cmd.exe`` would have been looked for.
        """
        started = self._recorded(monkeypatch)
        _without_the_first_spelling(monkeypatch)
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)
        symlink_or_skip(tmp_path / "probe", target)
        link = tmp_path / "cur&rent"
        INSTALL._create_windows_junction(str(link), str(target))
        assert link.is_symlink() and link.resolve() == target.resolve()
        assert started == [], "the second spelling was refused, not attempted"

    def test_the_junction_refusal_names_the_character_among_the_three_attempts(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        self._recorded(monkeypatch)
        blocked = tmp_path / "blocked"
        blocked.write_text("not a directory\n", encoding="utf-8", newline="\n")
        target = tmp_path / "versions" / VERSION
        target.mkdir(parents=True)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL._create_windows_junction(str(blocked / "cur&rent"), str(target))
        message = str(excinfo.value)
        assert "mklink /J" in message and "os.symlink" in message
        assert "re-reads" in message, "the attempt says why it was not attempted"

    def test_the_vsix_step_reports_it_and_leaves_the_toolchain_installed(self, monkeypatch) -> None:
        """The ``.vsix`` path lies wherever the user unpacked the archive: the step refuses before starting anything."""
        started = self._recorded(monkeypatch)
        step = INSTALL.Step(
            "vsix",
            argv=("cmd.exe", "/c", WIN_CODE, "--install-extension", r"C:\D&D\swcraft.vsix"),
            path=r"C:\D&D\swcraft.vsix",
        )
        echoed: list[str] = []
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL._install_extension(step, INSTALL.run_argv, echoed.append)
        message = str(excinfo.value)
        assert started == []
        assert r"C:\D&D\swcraft.vsix" in message


class TestTheDurableWindowsPathIsTheAuthority:
    """On Windows the durable ``PATH`` decides "added once", in both directions.

    Planning the ``path`` step only when the process ``PATH`` lacked the entry meant a terminal that already had it
    (an earlier install's, a shell started from VS Code, a re-run) never read ``HKCU\\Environment``, and the durable
    value a future terminal reads was never written. A comparison that did not trim the quotes and padding a Windows
    ``PATH`` routinely carries read ``"C:\\...\\Scripts"`` as a different directory and appended it again.

    So on Windows the plan always carries the step and the registry decides, because it is the only value that
    outlives the run. On POSIX nothing durable is read: the step prints a line for a shell profile, and the process
    ``PATH`` suppresses it. Not reached: the registry itself -- every case drives the injected seam.
    """

    _ENTRY = str(PureWindowsPath(WIN_HOME) / "current" / "Scripts")

    def test_a_process_path_that_has_it_does_not_stop_the_registry_edit(self) -> None:
        """The defect itself: the two values disagree and the durable one loses."""
        journal = Journal(value=(r"C:\Windows", Journal.REG_EXPAND_SZ))
        journal.execute(windows_plan(env={"PATH": r"C:\Windows;" + self._ENTRY}), "nt")
        assert [call for call in journal.calls if call[0] == "registry-write"] == [
            ("registry-write", r"C:\Windows;" + self._ENTRY, Journal.REG_EXPAND_SZ)
        ]

    def test_a_registry_that_already_lists_it_is_read_and_not_written(self) -> None:
        """The other half of "once": the guarantee is kept where the value lives."""
        journal = Journal(value=(r"C:\Windows;" + self._ENTRY, Journal.REG_EXPAND_SZ))
        journal.execute(windows_plan(), "nt")
        assert journal.kinds.count("registry-read") == 1
        assert "registry-write" not in journal.kinds and "registry-broadcast" not in journal.kinds

    def test_a_quoted_entry_in_the_registry_is_the_same_entry(self) -> None:
        journal = Journal(value=(r'C:\Windows;"' + self._ENTRY + '"', Journal.REG_EXPAND_SZ))
        journal.execute(windows_plan(), "nt")
        assert "registry-write" not in journal.kinds

    def test_a_padded_entry_in_the_registry_is_the_same_entry(self) -> None:
        journal = Journal(value=(r"C:\Windows; " + self._ENTRY + " ", Journal.REG_EXPAND_SZ))
        journal.execute(windows_plan(), "nt")
        assert "registry-write" not in journal.kinds

    def test_a_quoted_entry_is_removed_by_the_uninstall(self) -> None:
        """The same normalization, read by ``removed_path`` -- so a quoted entry goes."""
        quoted = '"' + self._ENTRY + '"'
        assert INSTALL.removed_path(r"C:\Windows;" + quoted + r";C:\tools", self._ENTRY, "nt") == (
            r"C:\Windows;C:\tools"
        )

    def test_the_posix_comparison_trims_nothing(self) -> None:
        """A leading space is part of a POSIX directory name, so it is a different one.

        Trimming is a Windows reading -- its ``PATH`` parser tolerates quotes and padding, and a directory name cannot
        end in a space or a period. On POSIX it would decide that ``/home/dev/ .swcraft`` is already there.
        """
        entry = str(PurePosixPath(POSIX_HOME) / "current" / "bin")
        assert INSTALL.appended_path("/usr/bin: " + entry, entry, "posix") is not None


class TestVsixStep:
    def test_an_unresolved_code_is_reported_and_the_run_continues(self) -> None:
        journal = Journal()
        journal.execute(windows_plan(found_code=None, installed=("0.6.0",)), "nt")
        assert journal.kinds[-1] == "remove", "the run continued past the report"
        reports = [line for line in journal.echoed if ".vsix" in line]
        assert len(reports) == 1 and "code" in reports[0]

    def test_a_failing_code_stops_the_run(self) -> None:
        journal = Journal(codes=lambda argv: 1 if argv[0] == "cmd.exe" else 0)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            journal.execute(windows_plan(), "nt")
        message = str(excinfo.value)
        assert "extension" in message

    def test_the_uninstall_direction_reports_an_absent_code_in_its_own_words(self) -> None:
        """An absent ``code`` on uninstall is reported in the uninstall direction, with no hole for a path.

        The install-direction sentence rendered "install  from the Extensions view" -- the wrong direction, with a
        double space where the ``.vsix`` path would be.
        """
        journal = Journal()
        journal.execute(windows_plan("--uninstall", found_code=None), "nt")
        reports = [line for line in journal.echoed if "code" in line]
        assert len(reports) == 1
        assert "was not removed" in reports[0]
        assert "install " not in reports[0] and "  " not in reports[0]

    def test_a_failing_uninstall_extension_does_not_fail_the_run(self) -> None:
        """`code --uninstall-extension` exits non-zero for an extension that is not there."""
        journal = Journal(codes=lambda argv: 1 if argv[0] == "cmd.exe" else 0)
        unremoved = journal.execute(windows_plan("--uninstall"), "nt")
        assert unremoved == ()
        assert [line for line in journal.echoed if "did not remove the extension" in line] != []

    def test_a_code_that_cannot_be_started_does_not_fail_the_uninstall(self) -> None:
        """A ``code`` that resolves at plan time and cannot be started at run time does not fail the uninstall.

        By the time ``vsix-remove`` runs the home is already gone, so an escaping refusal from ``run_argv`` would
        report a failed uninstall after a successful one. The shapes: a dangling shim, a wrapper whose interpreter was
        removed, a removal between the ``which`` and the run.
        """
        journal = Journal(codes=_cannot_be_started("cmd.exe"))
        unremoved = journal.execute(windows_plan("--uninstall"), "nt")
        assert unremoved == (), "the removal happened; nothing here may report otherwise"
        reports = [line for line in journal.echoed if "could not be started" in line]
        assert len(reports) == 1, "one sentence, not a refusal"
        assert "was not removed" in reports[0] and "Extensions view" in reports[0]

    def test_a_code_that_cannot_be_started_stops_the_install_in_the_right_words(self) -> None:
        """The install direction keeps its refusal and loses ``run_argv``'s sentence.

        ``run_argv``'s wording, "so nothing further was changed", is false here: the toolchain is installed and
        ``current`` already points at it. Same exit code, a sentence the reader can act on.
        """
        journal = Journal(codes=_cannot_be_started("cmd.exe"))
        with pytest.raises(INSTALL.InstallError) as excinfo:
            journal.execute(windows_plan(), "nt")
        message = str(excinfo.value)
        assert "nothing further was changed" not in message
        assert ".vsix" in message, "the remedy names the file to sideload"


# ---------------------------------------------------------------------------
# The compatibility floor: `engines.vscode`, read from the archive's own .vsix
# ---------------------------------------------------------------------------


def _vsix_declaring(path: Path, floor, member: str = INSTALL.VSIX_MANIFEST_MEMBER) -> str:
    """A real ``.vsix`` -- a zip -- whose manifest declares *floor*, or none at all.

    A real zip, because :func:`install.engine_floor` opens the file the run hands to ``code``; reading it there is what
    keeps a literal in the installer from going stale.
    """
    manifest = {"name": "swcraft-vscode"}
    if floor is not None:
        manifest["engines"] = {"vscode": floor}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member, json.dumps(manifest))
    return str(path)


class TestTheFloorIsReadFromTheVsix:
    """``engines.vscode`` comes out of the file being installed, never out of this file.

    The floor is not SWCraft's own requirement: it is the **highest**
    ``engines.vscode`` among the pack's members and moves when one of them moves. A number
    written into ``install.py`` would be a second declaration, going stale in the
    direction that refuses a host VS Code would have accepted.
    """

    def test_the_declared_floor_is_read(self, tmp_path: Path) -> None:
        assert INSTALL.engine_floor(_vsix_declaring(tmp_path / "a.vsix", "^1.110.0")) == "^1.110.0"

    def test_no_engines_block_is_not_a_floor(self, tmp_path: Path) -> None:
        assert INSTALL.engine_floor(_vsix_declaring(tmp_path / "b.vsix", None)) is None

    def test_a_vsix_without_the_manifest_member_is_not_a_floor(self, tmp_path: Path) -> None:
        path = _vsix_declaring(tmp_path / "c.vsix", "^1.110.0", member="extension/other.json")
        assert INSTALL.engine_floor(path) is None

    def test_a_file_that_is_not_a_zip_is_not_a_floor(self, tmp_path: Path) -> None:
        path = tmp_path / "d.vsix"
        path.write_text("not a zip", encoding="utf-8", newline="\n")
        assert INSTALL.engine_floor(str(path)) is None

    def test_a_vsix_that_is_not_there_is_not_a_floor(self, tmp_path: Path) -> None:
        assert INSTALL.engine_floor(str(tmp_path / "absent.vsix")) is None

    def test_no_engine_range_is_written_into_the_installers_code(self) -> None:
        """No caret or ``>=`` range is written into the installer's code: a second copy would go stale silently.

        Not reached, deliberately: prose. Comments are not in the AST and docstrings are excluded by name, because the
        argument for reading the floor out of the ``.vsix`` cannot be made without quoting one.
        """
        tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"))
        documented = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                first = node.body[0] if node.body else None
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                    documented.add(id(first.value))
        ranges = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in documented
            and re.search(r"[\^~]\d+\.\d+\.\d+|>=\s*\d+\.\d+\.\d+", node.value)
        ]
        assert ranges == [], f"the floor is read from the .vsix, never written here: {ranges}"


class TestTheHostVersionIsTheFirstLine:
    """``code --version`` answers three lines and only the first is a version."""

    def test_the_first_line_is_the_version(self) -> None:
        assert INSTALL.host_version("1.134.0\nf1a4fb1\narm64\n") == "1.134.0"

    @pytest.mark.parametrize("output", ["", None, "\n", "not a version\n1.134.0", "1.134", "v1.134.0"])
    def test_anything_else_is_not_comparable(self, output) -> None:
        assert INSTALL.host_version(output) is None


class TestTheComparisonIsVsCodesOwn:
    """The same semantics ``healthCheck.ts``'s ``satisfiesEngineRange`` implements.

    Transcribed rather than approximated, and the two rows that make the
    difference are the caret's and the bare range's: ``^1.110.0`` accepts 1.134.0
    and **rejects 2.0.0** (a caret on a non-zero major clears ``minorMustEqual``
    and ``patchMustEqual`` but never ``majorMustEqual``), while a bare ``1.63.0``
    is an exact requirement and not a floor. A ``>=`` approximation gets both
    wrong.
    """

    @pytest.mark.parametrize(
        ("version", "floor", "verdict"),
        [
            ("1.134.0", "^1.110.0", "satisfied"),
            ("1.110.0", "^1.110.0", "satisfied"),
            ("1.109.9", "^1.110.0", "below-floor"),
            ("1.108.0", "^1.110.0", "below-floor"),
            ("2.0.0", "^1.110.0", "below-floor"),
            ("0.9.0", "^1.110.0", "below-floor"),
            ("1.63.0", "1.63.0", "satisfied"),
            ("1.64.0", "1.63.0", "below-floor"),
            ("1.64.0", ">=1.63.0", "satisfied"),
            ("1.62.9", ">=1.63.0", "below-floor"),
            ("1.134.0", "*", "satisfied"),
            ("1.134.0", "^1.x.x", "satisfied"),
        ],
    )
    def test_the_verdict(self, version: str, floor: str, verdict: str) -> None:
        assert INSTALL.engine_floor_verdict(version, floor) == verdict

    @pytest.mark.parametrize(
        ("version", "floor"),
        [
            ("1.134", "^1.110.0"),
            ("", "^1.110.0"),
            ("1.134.0", "^1.110.0 || ^2.0.0"),
            ("1.134.0", "^1.110.0-20260823"),
            ("1.134.0", ""),
            ("1.134.0", "~1.110.0"),
        ],
    )
    def test_what_it_cannot_read_is_not_a_refusal(self, version: str, floor: str) -> None:
        """``not-comparable`` is a real third answer, never a disguised "too old".

        A compound range, a ``notBefore`` build-date tail and a tilde are outside VS Code's own ``isValidVersion``
        grammar; the caller reads anything but ``below-floor`` as "carry on", because refusing an install on a string
        this did not understand would be worse than not checking.
        """
        assert INSTALL.engine_floor_verdict(version, floor) == "not-comparable"


class TestTheFloorIsAskedBeforeTheHandover:
    """:func:`install.engine_floor_refusal` -- the ``vsix`` step's one question.

    The order is the subject: the ``.vsix`` is read **first**, with no subprocess,
    so an archive whose extension declares no floor asks ``code`` nothing at all.
    Only a real floor buys a ``code --version``.
    """

    @staticmethod
    def _step(path: str, probe=("code", "--version")):
        return INSTALL.Step("vsix", argv=("code", "--install-extension", path), path=path, probe=tuple(probe))

    def test_a_host_below_the_floor_is_refused_by_name(self, tmp_path: Path) -> None:
        step = self._step(_vsix_declaring(tmp_path / "e.vsix", "^1.110.0"))
        refusal = INSTALL.engine_floor_refusal(step, ask=lambda argv: "1.108.0\nf1a4fb1\nx64\n")
        assert refusal is not None
        assert "1.108.0" in refusal and "^1.110.0" in refusal, "both numbers, so the reader can act"
        assert step.path in refusal, "and the file to sideload after the editor is updated"

    def test_a_host_above_the_floor_carries_on(self, tmp_path: Path) -> None:
        step = self._step(_vsix_declaring(tmp_path / "f.vsix", "^1.110.0"))
        assert INSTALL.engine_floor_refusal(step, ask=lambda argv: "1.134.0\n") is None

    def test_a_code_that_answers_nothing_carries_on(self, tmp_path: Path) -> None:
        """A ``code`` that dies on start answers ``None``, and the install step reports it in its usual words.

        For example an ICU error with exit ``2147483651`` before any check of VS Code's own; this probe must not turn
        that into a second, wronger sentence.
        """
        step = self._step(_vsix_declaring(tmp_path / "g.vsix", "^1.110.0"))
        assert INSTALL.engine_floor_refusal(step, ask=lambda argv: None) is None

    def test_an_unreadable_floor_asks_code_nothing(self, tmp_path: Path) -> None:
        asked: list = []
        step = self._step(_vsix_declaring(tmp_path / "h.vsix", None))

        def ask(argv):  # pragma: no cover - the point is that it is not called
            asked.append(argv)
            return "1.108.0"

        assert INSTALL.engine_floor_refusal(step, ask=ask) is None
        assert asked == [], "no floor, no subprocess"

    def test_a_step_without_a_probe_asks_nothing(self, tmp_path: Path) -> None:
        """An unresolved ``code`` leaves both argvs empty, and the skip is the report."""
        step = self._step(_vsix_declaring(tmp_path / "i.vsix", "^1.110.0"), probe=())
        assert INSTALL.engine_floor_refusal(step, ask=lambda argv: "1.108.0") is None


class TestTheVsixStepAsksTheFloorFirst:
    """The seam, wired through :func:`execute_plan` the way every other one is."""

    @staticmethod
    def _journal_with(refusal):
        journal = Journal()
        journal.floor_calls: list = []

        def floor(step):
            journal.floor_calls.append(step)
            return refusal

        journal.floor = floor
        return journal

    def _execute(self, journal, steps):
        return INSTALL.execute_plan(
            steps,
            "nt",
            seams=journal.seams(unpack=None, place=None),
        )

    def test_a_refusal_stops_the_run_before_code_is_asked_to_install(self) -> None:
        journal = self._journal_with("VS Code 1.108.0 is older than ^1.110.0 ...")
        with pytest.raises(INSTALL.InstallError) as excinfo:
            self._execute(journal, windows_plan(installed=("0.6.0",)))
        assert str(excinfo.value) == "VS Code 1.108.0 is older than ^1.110.0 ..."
        installs = [call for call in journal.calls if call[0] == "run" and "--install-extension" in call]
        assert installs == [], "the whole point: `--install-extension` is never run"
        assert journal.kinds[-1] != "remove", "and the plan stops there, like every other vsix refusal"

    def test_no_refusal_leaves_the_run_exactly_as_it_was(self) -> None:
        journal = self._journal_with(None)
        self._execute(journal, windows_plan(installed=("0.6.0",)))
        installs = [call for call in journal.calls if call[0] == "run" and "--install-extension" in call]
        assert len(installs) == 1
        assert journal.kinds[-1] == "remove", "the run continued past the extension"

    def test_the_plan_carries_the_probe_and_the_install_for_the_same_code(self) -> None:
        step = [entry for entry in windows_plan() if entry.kind == "vsix"][0]
        assert step.probe == ("cmd.exe", "/c", "call", WIN_CODE, "--version")
        assert step.argv[:4] == step.probe[:4], "one resolved `code`, asked twice"

    def test_an_unresolved_code_leaves_both_argvs_empty(self) -> None:
        step = [entry for entry in windows_plan(found_code=None) if entry.kind == "vsix"][0]
        assert step.argv == () and step.probe == ()

    def test_the_uninstall_step_carries_no_probe(self) -> None:
        """There is no floor question when nothing is being installed."""
        step = [entry for entry in windows_plan("--uninstall") if entry.kind == "vsix-remove"][0]
        assert step.probe == ()
