"""The workstation installer's plan, ``scripts/workstation/install.py``.

The installer is stdlib-only and shipped by copying: it runs before any wheel is installed, so it may import
nothing the wheels bring. Like ``scripts/dev.py`` it is built as a plan: :func:`plan_install` turns arguments, an
environment, a target platform and a found interpreter into an ordered list of :class:`Step` s without touching the
filesystem, the registry or a subprocess. This file asserts on that list, its lookups, stamps and checksums. The
wrappers, the ``PATH`` value and the broadcast are tested in ``test_workstation_install_wrappers.py``, the executing
layer in ``test_workstation_install_execution.py``, and the console, the log, ``main`` and the real archive in
``test_workstation_install_console.py``.

Every case plans for a platform this host is not: ``platform`` is a parameter, and paths are built with
``PureWindowsPath`` / ``PurePosixPath`` and spelled with ``str()``, because an argv, a link target or a ``PATH``
entry must carry the target platform's separators. :class:`TestParseFloor` states its own reach.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from build_artifacts_support import BASE, RUNTIME
from repo_paths import REPO_ROOT
from workstation_install_support import (
    FULL_LINUX_MEMBERS,
    FULL_WINDOWS_MEMBERS,
    INSTALL,
    LINUX_MEMBERS,
    MEMBERS_WITH_COMPANIONS,
    MEMBERS_WITHOUT_RUNTIME,
    POSIX_ARCHIVE,
    POSIX_CODE,
    POSIX_HOME,
    POSIX_PYTHON,
    SCRIPT_PATH,
    VERSION,
    WIN_ARCHIVE,
    WIN_CODE,
    WIN_HOME,
    WIN_PYTHON,
    WINDOWS_MEMBERS,
    Journal,
    posix_home,
    posix_plan,
    small_archive,
    which_of,
    windows_args,
    windows_plan,
)

_VENV_STARTS = lambda path: True  # noqa: E731 - one expression, named for the reader


_MACOS_MEMBERS = MEMBERS_WITHOUT_RUNTIME + ("runtime/RUNTIME.json", "runtime/node.tar.gz")


#: The member a 0.11.0 archive carried beside Node.js, since removed.
_RETIRED_LIKEC4_MEMBER = "runtime/likec4.tar.xz"


def _annotation_nodes(tree: ast.AST) -> set[int]:
    """The ids of every node inside an annotation.

    ``from __future__ import annotations`` makes an annotation a string that is never evaluated, so ``str | None``
    there costs nothing on a 3.7 interpreter; only a *runtime* union is banned.
    """
    inside: set[int] = set()
    for node in ast.walk(tree):
        annotations = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            annotations.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            annotations.append(node.annotation)
        elif isinstance(node, ast.arg):
            annotations.append(node.annotation)
        for annotation in annotations:
            if annotation is None:
                continue
            for child in ast.walk(annotation):
                inside.add(id(child))
    return inside


# ---------------------------------------------------------------------------
# The parse floor
# ---------------------------------------------------------------------------


class TestParseFloor:
    """The refusal has to be printable by the interpreter that found the file.

    ``install.py`` runs only on 3.11, but it must compile under whatever the wrapper found, or "you need Python
    3.11" arrives as a ``SyntaxError`` traceback. The floor is asserted twice:

    * :meth:`test_no_construct_newer_than_the_floor` is a syntactic AST scan; it knows nothing about the standard
      library (a 3.7 interpreter would compile the file and still fail to import a newer stdlib call).
    * :meth:`test_compiles_under_every_interpreter_on_this_host` compiles the file with each interpreter on
      ``PATH``; it reaches the interpreters this host carries and nothing older. It never skips: with no other
      interpreter found it compiles with the running one.

    The floor is 3.7, not 3.6: ``from __future__ import annotations`` is itself a 3.7 feature, so a 3.6 interpreter
    cannot reach the refusal whatever else the file avoids.
    """

    def test_no_construct_newer_than_the_floor(self) -> None:
        tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"))
        annotated = _annotation_nodes(tree)
        offenders: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Match):
                offenders.append(f"match statement at line {node.lineno} (3.10)")
            if isinstance(node, ast.TryStar):
                offenders.append(f"except* at line {node.lineno} (3.11)")
            if isinstance(node, ast.NamedExpr):
                offenders.append(f"walrus at line {node.lineno} (3.8)")
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr) and id(node) not in annotated:
                offenders.append(f"runtime X | Y at line {node.lineno} (3.10)")
            if isinstance(node, ast.arguments) and node.posonlyargs:
                offenders.append("positional-only parameters (3.8)")
        assert offenders == [], (
            f"{SCRIPT_PATH.name} must compile under the interpreter the wrapper found, which is "
            f"not necessarily 3.11: {offenders}"
        )

    def test_the_ban_on_runtime_unions_is_not_vacuous(self) -> None:
        """The scan above exempts annotations, and something has to prove it can still fail."""
        tree = ast.parse("from __future__ import annotations\nx: int | None = None\ny = 1 | 2\n")
        annotated = _annotation_nodes(tree)
        unions = [node for node in ast.walk(tree) if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr)]
        assert len(unions) == 2
        assert [id(node) in annotated for node in unions] == [True, False]

    def test_the_refusal_sentence_names_both_versions(self) -> None:
        assert INSTALL.python_refusal((3, 11, 13)) is None
        message = INSTALL.python_refusal((3, 9, 6))
        assert "3.11" in message and "3.9" in message and "--python" in message

    def test_the_future_import_is_the_first_statement(self) -> None:
        tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"))
        statements = [node for node in tree.body if not isinstance(node, ast.Expr)]
        first = statements[0]
        assert isinstance(first, ast.ImportFrom) and first.module == "__future__"
        assert [alias.name for alias in first.names] == ["annotations"]

    def test_compiles_under_every_interpreter_on_this_host(self) -> None:
        source = SCRIPT_PATH.read_text(encoding="utf-8")
        for interpreter in _older_interpreters():
            result = subprocess.run(
                [interpreter, "-c", "import sys; compile(sys.stdin.read(), 'install.py', 'exec')"],
                input=source,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            assert result.returncode == 0, f"{interpreter} cannot compile install.py: {result.stderr}"

    def test_runs_under_every_interpreter_on_this_host(self) -> None:
        """Each interpreter on this host runs the file, not only compiles it.

        ``--python PATH`` suppresses the version refusal, so an older interpreter executes the imports and argparse;
        ``--help`` is the cheapest whole-file execution. Reaches only the interpreters this host carries.
        """
        for interpreter in _older_interpreters():
            result = subprocess.run(
                [interpreter, str(SCRIPT_PATH), "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            assert result.returncode == 0, f"{interpreter} cannot run install.py: {result.stderr}"
            assert "--python" in result.stdout

    def test_the_installer_imports_only_the_standard_library(self) -> None:
        tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
        assert imported <= set(sys.stdlib_module_names), (
            "the installer runs before any wheel is installed: every import must be stdlib -- "
            f"{sorted(imported - set(sys.stdlib_module_names))}"
        )


# ---------------------------------------------------------------------------
# Arguments and the default home
# ---------------------------------------------------------------------------


class TestArguments:
    def test_source_defaults_to_the_archives_wheels_directory(self) -> None:
        args = windows_args()
        assert args.source is None
        step = [step for step in windows_plan() if step.kind == "pip"][0]
        assert str(PureWindowsPath(WIN_ARCHIVE) / "wheels") in step.argv

    def test_source_with_index_url_is_refused_in_one_sentence(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.parse_args(["--source", "wheels", "--index-url", "https://example.invalid/simple"])
        message = str(excinfo.value)
        assert "--source" in message and "--index-url" in message
        assert message.count(".") <= 1, "a refusal is one sentence"

    def test_home_is_absolute_reads_the_target_platforms_flavour(self) -> None:
        """``--home`` is read under the flavour that will spell the path: the target platform's.

        Reading both flavours at once accepted ``C:\\SWCraft`` on a POSIX target, which ``PurePosixPath`` then spelt
        as relative, and the ``current`` link dangled behind an exit-0 "is installed in ...". In production the
        flavour is the host's (``platform`` defaults to ``os.name``).
        """
        for accepted, platform in (
            ("/home/dev/.swcraft", "posix"),
            ("//srv/share/swcraft", "posix"),
            (WIN_HOME, "nt"),
            (r"\\srv\share\swcraft", "nt"),
        ):
            assert INSTALL.home_is_absolute(accepted, platform) is True, (accepted, platform)
        for refused, platform in (
            ("relhome", "posix"),
            ("./relhome", "posix"),
            ("relhome/versions", "posix"),
            ("~/swcraft", "posix"),
            ("relhome", "nt"),
            ("C:dist", "nt"),
            ("\\dist", "nt"),
            # The two mirrors: each is what the other platform calls absolute.
            (r"C:\SWCraft", "posix"),
            (r"\\srv\share\swc", "posix"),
            ("/dist", "nt"),
        ):
            assert INSTALL.home_is_absolute(refused, platform) is False, (refused, platform)

    def test_the_gate_agrees_with_the_path_that_is_actually_built(self) -> None:
        """``home_is_absolute`` and ``home_directory`` read one flavour.

        Asserting their agreement, not a list of spellings, makes a future divergence a failure here.
        """
        for spelling in ("/home/dev/.swcraft", r"C:\SWCraft", "relhome", "C:dist", "//srv/x"):
            for platform in ("posix", "nt"):
                args = INSTALL.parse_args(["--home", spelling, "--version", VERSION], archive_root=POSIX_ARCHIVE)
                assert (
                    INSTALL.home_is_absolute(spelling, platform)
                    == INSTALL.home_directory(args, {}, platform).is_absolute()
                ), (spelling, platform)

    def test_home_replaces_the_default(self) -> None:
        args = windows_args()
        assert INSTALL.home_directory(args, {}, "nt") == PureWindowsPath(WIN_HOME)

    def test_the_default_windows_home_is_localappdata(self) -> None:
        args = INSTALL.parse_args(["--version", VERSION], archive_root=WIN_ARCHIVE)
        home = INSTALL.home_directory(args, {"LOCALAPPDATA": r"C:\Users\dev\AppData\Local"}, "nt")
        assert home == PureWindowsPath(r"C:\Users\dev\AppData\Local\SWCraft")

    def test_the_default_posix_home_is_dot_swcraft(self) -> None:
        args = INSTALL.parse_args(["--version", VERSION], archive_root=POSIX_ARCHIVE)
        home = INSTALL.home_directory(args, {"HOME": "/home/dev"}, "posix")
        assert home == PurePosixPath("/home/dev/.swcraft")

    def test_a_windows_environment_without_a_profile_is_refused(self) -> None:
        args = INSTALL.parse_args(["--version", VERSION], archive_root=WIN_ARCHIVE)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.home_directory(args, {}, "nt")
        assert "--home" in str(excinfo.value)


# ---------------------------------------------------------------------------
# The fresh install
# ---------------------------------------------------------------------------


class TestFreshInstall:
    def test_the_windows_order(self) -> None:
        steps = windows_plan()
        assert [step.kind for step in steps] == [
            "check-platform",
            "venv",
            "pip",
            "link",
            "path",
            "vsix",
        ]

        home = PureWindowsPath(WIN_HOME)
        archive = PureWindowsPath(WIN_ARCHIVE)
        target = home / "versions" / VERSION
        assert steps[0].path == str(archive / "wheels" / "PLATFORM.json")
        assert steps[1].argv == ("py", "-3.11", "-m", "venv", str(target))
        assert steps[2].argv == (
            str(target / "Scripts" / "python.exe"),
            "-m",
            "pip",
            "install",
            "--no-index",
            "--find-links",
            str(archive / "wheels"),
            f"swcraft-agent=={VERSION}",
            f"swcraft-specimens=={VERSION}",
        )
        assert (steps[3].path, steps[3].target) == (str(home / "current"), str(target))
        assert steps[4].entry == str(home / "current" / "Scripts")
        assert steps[5].argv == (
            "cmd.exe",
            "/c",
            "call",
            WIN_CODE,
            "--install-extension",
            str(archive / f"swcraft-vscode-{VERSION}.vsix"),
            "--force",
        )

    def test_the_vsix_step_forces_so_a_rollback_rolls_the_extension_back_too(self) -> None:
        """`--force`, so a rollback rolls the extension back too.

        `code --install-extension` refuses to replace a newer version with an older one and exits zero ("Use
        '--force' option to downgrade"), so running an older installer rolled the toolchain back, reported success and
        left the extension at the newer version. Asserted on both platform plans.
        """
        for steps in (windows_plan(), posix_plan()):
            vsix = [step for step in steps if step.kind == "vsix"]
            assert len(vsix) == 1, "one extension step, whichever platform"
            assert vsix[0].argv[-1] == "--force"
            assert vsix[0].argv[-2] == vsix[0].path, "the flag follows the package it is about"

    def test_the_posix_order_uses_bin(self) -> None:
        steps = posix_plan()
        assert [step.kind for step in steps] == [
            "check-platform",
            "venv",
            "pip",
            "link",
            "path",
            "vsix",
        ]
        home = PurePosixPath(POSIX_HOME)
        target = home / "versions" / VERSION
        assert steps[1].argv == (POSIX_PYTHON[0], "-m", "venv", str(target))
        assert steps[2].argv[0] == str(target / "bin" / "python")
        assert steps[4].entry == str(home / "current" / "bin")
        assert steps[5].argv[0] == POSIX_CODE

    def test_a_fresh_install_removes_nothing(self) -> None:
        assert [step for step in windows_plan() if step.kind in {"remove", "path-remove"}] == []


# ---------------------------------------------------------------------------
# Update, repair, uninstall
# ---------------------------------------------------------------------------


class TestUpdateAndRepair:
    def test_the_removals_come_after_the_vsix(self) -> None:
        steps = windows_plan(installed=("0.6.0", "0.5.3"))
        assert [step.kind for step in steps] == [
            "check-platform",
            "venv",
            "pip",
            "link",
            "path",
            "vsix",
            "remove",
            "remove",
        ]
        home = PureWindowsPath(WIN_HOME)
        assert [step.path for step in steps if step.kind == "remove"] == [
            str(home / "versions" / "0.5.3"),
            str(home / "versions" / "0.6.0"),
        ]

    def test_the_same_version_is_a_repair(self) -> None:
        steps = windows_plan(installed=(VERSION,), venv_usable=_VENV_STARTS)
        assert [step.kind for step in steps] == ["check-platform", "pip", "link", "path", "vsix"]
        assert "--force-reinstall" in steps[1].argv

    def test_a_repair_beside_an_older_version_still_removes_it(self) -> None:
        steps = windows_plan(installed=(VERSION, "0.6.0"), venv_usable=_VENV_STARTS)
        assert [step.kind for step in steps] == [
            "check-platform",
            "pip",
            "link",
            "path",
            "vsix",
            "remove",
        ]

    def test_a_version_directory_whose_interpreter_is_missing_is_rebuilt(self) -> None:
        """A version directory whose interpreter does not start gets its venv rebuilt.

        ``python -m venv`` can create ``versions/<v>/`` and then fail (an interrupt, a full disk, no ``ensurepip``).
        Deciding the repair from the directory name made every later run fail with ``FileNotFoundError``, and the user
        has no checkout and is never told to delete the directory.
        """
        asked: list[str] = []

        def venv_usable(path):
            asked.append(path)
            return False

        steps = windows_plan(installed=(VERSION,), venv_usable=venv_usable)
        assert [step.kind for step in steps] == ["check-platform", "venv", "pip", "link", "path", "vsix"]
        assert asked == [str(PureWindowsPath(WIN_HOME) / "versions" / VERSION / "Scripts" / "python.exe")]
        assert "--force-reinstall" in [step for step in steps if step.kind == "pip"][0].argv, (
            "it is still a repair: the directory is the one that is already there"
        )

    def test_an_absent_answer_plans_the_venv_step(self) -> None:
        """The default is the safe one: a directory name is not an installation."""
        assert "venv" in [step.kind for step in windows_plan(installed=(VERSION,))]

    def test_an_update_does_not_force_reinstall(self) -> None:
        steps = windows_plan(installed=("0.6.0",))
        pip = [step for step in steps if step.kind == "pip"][0]
        assert "--force-reinstall" not in pip.argv


class TestUninstall:
    def test_the_four_steps_in_order(self) -> None:
        steps = windows_plan("--uninstall")
        assert [step.kind for step in steps] == ["remove", "path-remove", "vsix-remove", "bootstrap-remove"]
        home = PureWindowsPath(WIN_HOME)
        assert steps[0].path == str(home)
        assert steps[1].entry == str(home / "current" / "Scripts")
        assert steps[2].argv == ("cmd.exe", "/c", "call", WIN_CODE, "--uninstall-extension", INSTALL.EXTENSION_ID)
        assert steps[3].path == str(PureWindowsPath(WIN_ARCHIVE) / INSTALL.BOOTSTRAP_DIRNAME)

    def test_no_path_and_no_vsix_apply_to_uninstall_too(self) -> None:
        steps = windows_plan("--uninstall", "--no-path", "--no-vsix")
        assert [step.kind for step in steps] == ["remove", "bootstrap-remove"]

    def test_the_bootstrap_copy_a_wrapper_made_is_removed_and_a_locked_one_is_a_sentence(self) -> None:
        """Both wrappers unpack ``.bootstrap`` whatever the arguments, so an uninstall removes it too.

        A copy that cannot be removed (on Windows the running interpreter lives in it) is a sentence, never an
        unremoved home that fails the run.
        """
        journal = Journal(locked=INSTALL.BOOTSTRAP_DIRNAME)
        unremoved = journal.execute(posix_plan("--uninstall", "--no-path", "--no-vsix"), "posix")
        assert unremoved == ()
        assert journal.kinds == ["remove", "remove", "echo"]
        assert journal.calls[1] == ("remove", str(PurePosixPath(POSIX_ARCHIVE) / INSTALL.BOOTSTRAP_DIRNAME))
        assert "delete that directory yourself" in journal.echoed[0]

    def test_on_windows_the_locked_bootstrap_copy_is_left_to_the_wrapper_without_a_word(self) -> None:
        """``python.exe`` runs from inside ``.bootstrap``, so Windows never lets go of it.

        The ``.cmd`` wrapper removes the directory once ``install.py`` has exited
        (:meth:`TestWrappers.test_the_cmd_wrapper_removes_the_bootstrap_copy_after_the_installer_returns`). That is the
        normal path, so the run says nothing: a line about it read as a failure on every install.
        """
        journal = Journal(locked=INSTALL.BOOTSTRAP_DIRNAME)
        plan = windows_plan("--uninstall", "--no-path", "--no-vsix")
        bootstrap = [step.path for step in plan if step.kind == "bootstrap-remove"]
        assert len(bootstrap) == 1, plan
        unremoved = journal.execute(plan, "nt")
        assert ("remove", bootstrap[0]) in journal.calls, "the removal is still attempted"
        assert unremoved == ()
        assert [line for line in journal.echoed if INSTALL.BOOTSTRAP_DIRNAME in line] == [], journal.echoed

    def test_uninstall_checks_no_platform(self) -> None:
        assert [step for step in windows_plan("--uninstall") if step.kind == "check-platform"] == []


# ---------------------------------------------------------------------------
# The runtime payloads: planned
# ---------------------------------------------------------------------------


class TestTheRuntimeIsPlanned:
    """The ``runtime`` and ``node`` steps, as a plan: where, when, and only when carried.

    Both kinds sit after ``pip`` and before ``link``: install beside the old version, switch ``current`` last.
    Whether anything is unpacked is not reached here; :class:`TestTheRuntimePayloadIsUnpacked` and
    :class:`TestNodeIsPlaced` do that on this host's filesystem.
    """

    def test_the_posix_order_with_the_payloads(self) -> None:
        steps = posix_plan(members=LINUX_MEMBERS)
        assert [step.kind for step in steps] == [
            "check-platform",
            "venv",
            "pip",
            "runtime",
            "node",
            "link",
            "path",
            "vsix",
        ]
        archive = PurePosixPath(POSIX_ARCHIVE)
        target = PurePosixPath(POSIX_HOME) / "versions" / VERSION
        assert [(step.path, step.target) for step in steps if step.kind == "runtime"] == [
            (str(archive / "runtime" / "node.tar.xz"), str(target / "runtime" / "node")),
        ]
        node = [step for step in steps if step.kind == "node"][0]
        assert node.path == str(target / "bin" / "node")
        assert node.target == "../runtime/node/bin/node", "a RELATIVE link, so it resolves through `current`"

    def test_the_windows_order_copies_node_exe_into_scripts(self) -> None:
        steps = windows_plan(members=WINDOWS_MEMBERS)
        assert [step.kind for step in steps] == [
            "check-platform",
            "venv",
            "pip",
            "runtime",
            "node",
            "link",
            "path",
            "vsix",
        ]
        archive = PureWindowsPath(WIN_ARCHIVE)
        target = PureWindowsPath(WIN_HOME) / "versions" / VERSION
        runtime = [step for step in steps if step.kind == "runtime"]
        assert (runtime[0].path, runtime[0].target) == (
            str(archive / "runtime" / "node.zip"),
            str(target / "runtime" / "node"),
        )
        node = [step for step in steps if step.kind == "node"][0]
        assert (node.path, node.target) == (
            str(target / "Scripts" / "node.exe"),
            str(target / "runtime" / "node" / "node.exe"),
        ), "the planned destination and the absolute source it is copied from"

    def test_the_macos_node_file_is_planned_the_same_way(self) -> None:
        steps = posix_plan(members=_MACOS_MEMBERS)
        assert [step.path for step in steps if step.kind == "runtime"][0] == str(
            PurePosixPath(POSIX_ARCHIVE) / "runtime" / "node.tar.gz"
        )
        assert [step.kind for step in steps].count("node") == 1

    def test_an_archive_without_runtime_plans_exactly_what_it_did_before(self) -> None:
        """Every new step is conditional on its payload, so an older archive installs unchanged."""
        assert posix_plan(members=MEMBERS_WITHOUT_RUNTIME) == posix_plan()
        assert windows_plan(members=MEMBERS_WITHOUT_RUNTIME) == windows_plan()
        assert windows_plan(installed=("0.6.0",), members=MEMBERS_WITHOUT_RUNTIME) == windows_plan(installed=("0.6.0",))

    def test_a_repair_unpacks_again_before_the_link(self) -> None:
        steps = windows_plan(installed=(VERSION,), venv_usable=_VENV_STARTS, members=WINDOWS_MEMBERS)
        assert [step.kind for step in steps] == [
            "check-platform",
            "pip",
            "runtime",
            "node",
            "link",
            "path",
            "vsix",
        ]

    def test_a_likec4_payload_is_unpacked_by_no_step(self) -> None:
        """The likec4 tree left the archive; a member of that name plans nothing, beside Node.js or alone."""
        assert not [name for name in vars(INSTALL) if "likec4" in name.lower()]
        assert posix_plan(members=MEMBERS_WITHOUT_RUNTIME + (_RETIRED_LIKEC4_MEMBER,)) == posix_plan()
        for plan, members in ((posix_plan, LINUX_MEMBERS), (windows_plan, WINDOWS_MEMBERS)):
            steps = plan(members=members + (_RETIRED_LIKEC4_MEMBER,))
            assert steps == plan(members=members), "Node.js is placed as before, and nothing else is unpacked"
            assert not [step for step in steps if "likec4" in (step.path + step.target).lower()]

    def test_each_payload_is_planned_on_its_own(self) -> None:
        node_only = posix_plan(members=MEMBERS_WITHOUT_RUNTIME + ("runtime/node.tar.xz",))
        assert [step.kind for step in node_only][3:5] == ["runtime", "node"]

    def test_the_record_alone_plans_nothing(self) -> None:
        assert posix_plan(members=MEMBERS_WITHOUT_RUNTIME + ("runtime/RUNTIME.json",)) == posix_plan()

    def test_two_node_payloads_are_refused_by_name(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            posix_plan(members=LINUX_MEMBERS + ("runtime/node.zip",))
        message = str(excinfo.value)
        assert "runtime/node.tar.xz" in message and "runtime/node.zip" in message

    def test_uninstall_plans_no_runtime(self) -> None:
        steps = windows_plan("--uninstall", members=WINDOWS_MEMBERS)
        assert [step.kind for step in steps] == ["remove", "path-remove", "vsix-remove", "bootstrap-remove"]

    @pytest.mark.parametrize(
        "extra, installed",
        [
            ((), ()),
            (("--no-path",), ()),
            (("--no-vsix",), ("0.6.0",)),
            (("--no-path", "--no-vsix"), ("0.6.0", "0.5.3")),
        ],
    )
    def test_every_runtime_step_follows_pip_and_precedes_the_link(self, extra, installed) -> None:
        for steps in (
            posix_plan(*extra, installed=installed, members=LINUX_MEMBERS),
            windows_plan(*extra, installed=installed, members=WINDOWS_MEMBERS),
        ):
            kinds = [step.kind for step in steps]
            runtime = [index for index, kind in enumerate(kinds) if kind in ("runtime", "node")]
            assert len(runtime) == 2
            assert kinds.index("pip") < min(runtime) and max(runtime) < kinds.index("link")

    def test_the_payload_names_are_the_ones_the_archive_builder_writes(self) -> None:
        """The two readers of one vocabulary agree: the builder's names are the installer's."""
        for token in RUNTIME.RUNTIME_PLATFORMS:
            member = f"{BASE.WORKSTATION_RUNTIME_DIRNAME}/{RUNTIME.node_payload_filename(token)}"
            assert member in INSTALL.NODE_PAYLOAD_MEMBERS, token
        assert f"{BASE.WORKSTATION_RUNTIME_DIRNAME}/{RUNTIME.PYTHON_PAYLOAD_FILENAME}" == INSTALL.PYTHON_PAYLOAD_MEMBER
        for token, row in RUNTIME.RUNTIME_PLATFORMS.items():
            platform = "nt" if token.startswith("windows") else "posix"
            pure = PureWindowsPath if platform == "nt" else PurePosixPath
            assert INSTALL.installed_python(pure("v"), platform) == pure(
                "v", "runtime", "python", *row["python_executable"].split("/")
            ), "the builder's interpreter path and the installer's name one place in the tree"

    def test_the_python_payload_is_unpacked_before_the_venv_and_builds_it(self) -> None:
        """The venv is built on the installation's own copy, so its unpack precedes ``venv``."""
        steps = posix_plan(members=FULL_LINUX_MEMBERS)
        assert [step.kind for step in steps] == [
            "check-platform",
            "runtime",
            "venv",
            "pip",
            "runtime",
            "node",
            "link",
            "path",
            "vsix",
            "bootstrap-remove",
        ]
        archive = PurePosixPath(POSIX_ARCHIVE)
        target = PurePosixPath(POSIX_HOME) / "versions" / VERSION
        assert (steps[1].path, steps[1].target) == (
            str(archive / "runtime" / "python.tar.gz"),
            str(target / "runtime" / "python"),
        )
        assert steps[2].argv == (str(target / "runtime" / "python" / "bin" / "python3"), "-m", "venv", str(target))
        assert steps[0].argv == POSIX_PYTHON, (
            "check-platform asks the interpreter running the installer -- the wrapper's bootstrap copy of "
            "the same build"
        )
        assert steps[-1] == INSTALL.Step("bootstrap-remove", path=str(archive / ".bootstrap"))

    def test_the_windows_venv_is_built_on_the_unpacked_python_exe(self) -> None:
        steps = windows_plan(members=FULL_WINDOWS_MEMBERS)
        kinds = [step.kind for step in steps]
        target = PureWindowsPath(WIN_HOME) / "versions" / VERSION
        venv = steps[kinds.index("venv")]
        assert venv.argv[0] == str(target / "runtime" / "python" / "python.exe")
        assert kinds.index("runtime") < kinds.index("venv")
        assert steps[kinds.index("runtime")].target == str(target / "runtime" / "python")
        assert steps[-1].path == str(PureWindowsPath(WIN_ARCHIVE) / ".bootstrap")

    def test_python_names_the_interpreter_and_unpacks_no_python_payload(self) -> None:
        """``--python`` means *build on this one, unpack none* -- the plan of an archive without the payload."""
        with_payload = posix_plan("--python", "/opt/py311/bin/python3.11", members=FULL_LINUX_MEMBERS)
        assert with_payload == posix_plan("--python", "/opt/py311/bin/python3.11", members=LINUX_MEMBERS)
        assert "bootstrap-remove" not in [step.kind for step in with_payload]
        assert [step for step in with_payload if step.kind == "venv"][0].argv[0] == POSIX_PYTHON[0]

    def test_an_archive_without_the_python_payload_builds_on_the_found_interpreter_as_before(self) -> None:
        steps = posix_plan(members=LINUX_MEMBERS)
        assert [step for step in steps if step.kind == "venv"][0].argv[0] == POSIX_PYTHON[0]
        assert "bootstrap-remove" not in [step.kind for step in steps]

    def test_a_repair_unpacks_the_python_again_and_keeps_the_venv_it_has(self) -> None:
        steps = posix_plan(installed=(VERSION,), venv_usable=_VENV_STARTS, members=FULL_LINUX_MEMBERS)
        assert [step.kind for step in steps] == [
            "check-platform",
            "runtime",
            "pip",
            "runtime",
            "node",
            "link",
            "path",
            "vsix",
            "bootstrap-remove",
        ]

    def test_the_bootstrap_is_removed_after_the_older_versions(self) -> None:
        steps = windows_plan(installed=("0.6.0",), members=FULL_WINDOWS_MEMBERS)
        assert steps[-2] == INSTALL.Step("remove", path=str(PureWindowsPath(WIN_HOME) / "versions" / "0.6.0"))
        assert steps[-1].kind == "bootstrap-remove"

    def test_an_index_url_still_builds_on_the_carried_python(self) -> None:
        steps = posix_plan("--index-url", "https://example.invalid/simple", members=FULL_LINUX_MEMBERS)
        assert [step.kind for step in steps][:3] == ["runtime", "venv", "pip"]

    def test_uninstall_plans_no_python_and_removes_the_bootstrap_copy_last(self) -> None:
        steps = posix_plan("--uninstall", members=FULL_LINUX_MEMBERS)
        assert [step.kind for step in steps] == ["remove", "path-remove", "vsix-remove", "bootstrap-remove"]
        # The same step whether or not the archive carries a Python: uninstall reads no member list.
        assert steps == posix_plan("--uninstall")


# ---------------------------------------------------------------------------
# The companion extensions
# ---------------------------------------------------------------------------


class TestTheCompanionExtensionsAreHandedOverFirst:
    """The pack's members from ``extensions/``, before SWCraft's own ``.vsix`` -- and never a refusal.

    The plan half asserts the argv list; the execution half asserts that a failed companion is one sentence and that
    SWCraft's floor is asked once, before anything is handed over. Not reached: VS Code itself -- whether it installs
    a companion, and which version it keeps once a reachable Marketplace updates one (the archive's copy is a floor,
    not a pin).
    """

    def test_four_handovers_companions_first_swcraft_last_each_forced(self) -> None:
        for plan, archive, pure in (
            (posix_plan, POSIX_ARCHIVE, PurePosixPath),
            (windows_plan, WIN_ARCHIVE, PureWindowsPath),
        ):
            steps = plan(members=MEMBERS_WITH_COMPANIONS)
            handovers = [step for step in steps if step.kind in ("vsix-companion", "vsix")]
            assert [step.kind for step in handovers] == ["vsix-companion"] * 2 + ["vsix"]
            assert [step.path for step in handovers] == [
                str(pure(archive, "extensions", "redhat.vscode-xml.vsix")),
                str(pure(archive, "extensions", "redhat.vscode-yaml.vsix")),
                str(pure(archive, f"swcraft-vscode-{VERSION}.vsix")),
            ]
            for step in handovers:
                assert step.argv[-3:] == ("--install-extension", step.path, "--force"), step
            assert [step.target for step in handovers[:2]] == [
                "redhat.vscode-xml",
                "redhat.vscode-yaml",
            ]
            kinds = [step.kind for step in steps]
            assert kinds.index("link") < kinds.index("vsix-companion"), "the toolchain is current first"

    def test_the_companions_use_the_one_resolved_code(self) -> None:
        steps = windows_plan(members=MEMBERS_WITH_COMPANIONS)
        package = [step for step in steps if step.kind == "vsix"][0]
        companions = [step for step in steps if step.kind == "vsix-companion"]
        assert len(companions) == 2, "the loop below must have something to assert on"
        for step in companions:
            assert step.argv[:4] == package.argv[:4] == ("cmd.exe", "/c", "call", WIN_CODE)

    def test_no_vsix_drops_all_three(self) -> None:
        for plan in (posix_plan, windows_plan):
            steps = plan("--no-vsix", members=MEMBERS_WITH_COMPANIONS)
            assert not [step for step in steps if step.kind in ("vsix", "vsix-companion")]
            assert steps == plan("--no-vsix")

    def test_an_archive_without_extensions_plans_exactly_what_it_did_before(self) -> None:
        with_companions = posix_plan(members=MEMBERS_WITH_COMPANIONS)
        assert [step for step in with_companions if step.kind != "vsix-companion"] == posix_plan()

    def test_uninstall_hands_nothing_over_and_removes_no_companion(self) -> None:
        steps = windows_plan("--uninstall", members=MEMBERS_WITH_COMPANIONS)
        assert [step.kind for step in steps] == ["remove", "path-remove", "vsix-remove", "bootstrap-remove"]
        assert steps[2].argv[-2:] == ("--uninstall-extension", INSTALL.EXTENSION_ID)

    def test_only_a_flat_publisher_name_vsix_under_extensions_is_a_companion(self) -> None:
        names = (
            "extensions/redhat.vscode-yaml.vsix",
            "extensions/nested/example.ext.vsix",
            "extensions/notes.txt",
            "extensions/Not.An.Id.vsix",
            "wheels/example.ext.vsix",
            f"swcraft-vscode-{VERSION}.vsix",
        )
        assert INSTALL.companion_packages(names) == (("extensions/redhat.vscode-yaml.vsix", "redhat.vscode-yaml"),)

    def test_the_companion_names_are_the_ones_the_archive_builder_writes(self) -> None:
        """The builder's names for the **committed** pins are exactly what the installer reads back."""
        pins = RUNTIME.read_runtime_pins(REPO_ROOT)
        for token in RUNTIME.RUNTIME_PLATFORMS:
            pairs = [
                (f"{BASE.WORKSTATION_EXTENSIONS_DIRNAME}/{RUNTIME.extension_payload_filename(ident)}", ident)
                for ident, _, _, _ in RUNTIME.extension_pins(pins, token)
            ]
            assert INSTALL.companion_packages(name for name, _ in pairs) == tuple(sorted(pairs))
        assert BASE.WORKSTATION_EXTENSIONS_DIRNAME == INSTALL.EXTENSIONS_DIRNAME

    # -- execution ------------------------------------------------------------------

    @staticmethod
    def _installs(journal) -> list[tuple]:
        return [call for call in journal.calls if call[0] == "run" and "--install-extension" in call]

    def test_every_handover_runs_when_code_installs_them_all(self) -> None:
        journal = Journal()
        journal.execute(windows_plan(members=MEMBERS_WITH_COMPANIONS, installed=("0.6.0",)), "nt")
        installs = self._installs(journal)
        assert len(installs) == 3
        assert installs[-1][-2] == str(PureWindowsPath(WIN_ARCHIVE) / f"swcraft-vscode-{VERSION}.vsix")
        assert journal.kinds[-1] == "remove"
        assert not [line for line in journal.echoed if "was not installed" in line]

    def test_a_companion_code_will_not_install_is_one_sentence_and_the_run_goes_on(self) -> None:
        """By now the toolchain is installed, so a pack member that fails never costs the installation."""
        journal = Journal(codes=lambda argv: 1 if any("redhat.vscode-xml.vsix" in part for part in argv) else 0)
        journal.execute(windows_plan(members=MEMBERS_WITH_COMPANIONS, installed=("0.6.0",)), "nt")
        sentences = [line for line in journal.echoed if "was not installed" in line]
        assert len(sentences) == 1
        assert sentences[0].startswith("`redhat.vscode-xml` was not installed (`code` exited with code 1)")
        assert "install it by name from the Extensions view" in sentences[0]
        assert str(PureWindowsPath(WIN_ARCHIVE) / "extensions" / "redhat.vscode-xml.vsix") in sentences[0]
        assert len(self._installs(journal)) == 3, "the remaining companion and SWCraft's own were still handed over"
        assert journal.kinds[-1] == "remove", "and the run finished"

    def test_a_companion_code_cannot_start_is_one_sentence_too(self) -> None:
        def codes(argv):
            if any("redhat.vscode-yaml.vsix" in part for part in argv):
                raise INSTALL.InstallError("the program could not be started")
            return 0

        journal = Journal(codes=codes)
        journal.execute(windows_plan(members=MEMBERS_WITH_COMPANIONS), "nt")
        sentences = [line for line in journal.echoed if "was not installed" in line]
        assert sentences == [
            "`redhat.vscode-yaml` was not installed (`code` could not be started: the program could not be started) "
            "-- install it by name from the Extensions view, or install "
            f"{PureWindowsPath(WIN_ARCHIVE) / 'extensions' / 'redhat.vscode-yaml.vsix'} there with Install from VSIX"
        ]

    def test_without_code_each_companion_is_named_and_swcraft_keeps_its_own_sentence(self) -> None:
        journal = Journal()
        plan = windows_plan(members=MEMBERS_WITH_COMPANIONS, found_code=None)
        journal.execute(plan, "nt")
        swcraft_vsix = next(step.path for step in plan if step.kind == "vsix")
        named = [
            line for line in journal.echoed if "` was not installed (VS Code's `code` command was not found)" in line
        ]
        assert [line.split("`")[1] for line in named] == [
            "redhat.vscode-xml",
            "redhat.vscode-yaml",
        ]
        assert [line for line in journal.echoed if swcraft_vsix in line] != [], "SWCraft's own sentence is still said"
        assert self._installs(journal) == []

    def test_swcraft_failing_after_the_companions_still_stops_the_run(self) -> None:
        """SWCraft's own ``.vsix`` keeps today's outcomes exactly: a ``code`` that fails it is a refusal."""
        journal = Journal(codes=lambda argv: 1 if any("swcraft-vscode-" in part for part in argv) else 0)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            journal.execute(windows_plan(members=MEMBERS_WITH_COMPANIONS, installed=("0.6.0",)), "nt")
        assert "swcraft-vscode-" in str(excinfo.value), "the refusal names SWCraft's own file"
        assert len(self._installs(journal)) == 3
        assert journal.kinds[-1] != "remove"

    @staticmethod
    def _execute_with_floor(steps, refusal):
        journal = Journal()
        asked: list = []

        def floor(step):
            asked.append(step)
            return refusal

        INSTALL.execute_plan(
            steps,
            "nt",
            seams=journal.seams(unpack=None, place=None, floor=floor),
        )
        return journal, asked

    def test_a_floor_refusal_comes_before_anything_is_handed_over(self) -> None:
        steps = windows_plan(members=MEMBERS_WITH_COMPANIONS)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            self._execute_with_floor(steps, "VS Code 1.108.0 is older than ^1.110.0 ...")
        assert str(excinfo.value) == "VS Code 1.108.0 is older than ^1.110.0 ..."

        journal = Journal()
        with pytest.raises(INSTALL.InstallError):
            INSTALL.execute_plan(
                steps,
                "nt",
                seams=journal.seams(unpack=None, place=None, floor=lambda step: "too old"),
            )
        assert self._installs(journal) == [], "no companion is handed to a VS Code too old for SWCraft"

    def test_the_floor_is_asked_once_and_of_swcrafts_own_package(self) -> None:
        steps = windows_plan(members=MEMBERS_WITH_COMPANIONS)
        journal, asked = self._execute_with_floor(steps, None)
        assert asked == [step for step in steps if step.kind == "vsix"], "one question, about SWCraft's package"
        assert len(self._installs(journal)) == 3


# ---------------------------------------------------------------------------
# The flags that drop steps
# ---------------------------------------------------------------------------


class TestFlags:
    def test_no_path_drops_exactly_the_path_step(self) -> None:
        steps = windows_plan("--no-path")
        assert [step.kind for step in steps] == ["check-platform", "venv", "pip", "link", "vsix"]

    def test_no_vsix_drops_exactly_the_vsix_step(self) -> None:
        steps = windows_plan("--no-vsix")
        assert [step.kind for step in steps] == ["check-platform", "venv", "pip", "link", "path"]

    def test_the_windows_step_is_planned_whatever_the_process_path_says(self) -> None:
        """On Windows the path step is always planned, and ``_add_path_entry`` decides.

        The process ``PATH`` is not the value that decides there: the durable one is ``HKCU\\Environment``'s, the two
        disagree routinely, and reading the process value planned no step and never wrote the registry. "Added once"
        is asserted in :class:`TestTheDurableWindowsPathIsTheAuthority` and :class:`TestPathValue`.
        """
        entry = str(PureWindowsPath(WIN_HOME) / "current" / "Scripts")
        for value in (r"C:\Windows;" + entry, r"C:\Windows;" + entry.upper().replace("\\", "/")):
            steps = windows_plan(env={"PATH": value})
            assert [step.entry for step in steps if step.kind == "path"] == [entry]

    def test_the_posix_path_entry_is_added_only_when_absent(self) -> None:
        """On POSIX the step is advice (nothing durable is edited), so a listed directory plans none."""
        entry = str(PurePosixPath(POSIX_HOME) / "current" / "bin")
        steps = posix_plan(env={"PATH": "/usr/bin:" + entry})
        assert [step for step in steps if step.kind == "path"] == []

    def test_the_posix_path_comparison_is_case_sensitive(self) -> None:
        entry = str(PurePosixPath(POSIX_HOME) / "current" / "bin")
        env = {"PATH": "/usr/bin:" + entry.upper()}
        assert [step.kind for step in posix_plan(env=env)].count("path") == 1

    def test_source_redirects_both_the_find_links_and_the_platform_stamp(self) -> None:
        """``--source`` moves both the find-links directory and the platform stamp."""
        source = r"C:\build\wheels"
        steps = windows_plan("--source", source)
        stamp = [step for step in steps if step.kind == "check-platform"][0]
        assert stamp.path == str(PureWindowsPath(source) / INSTALL.PLATFORM_FILENAME), (
            "the stamp read is the named directory's, not the archive's"
        )
        pip = [step for step in steps if step.kind == "pip"][0].argv
        assert pip[pip.index("--find-links") + 1] == source
        assert "--no-index" in pip

    def test_an_index_url_replaces_the_source_and_skips_the_platform_check(self) -> None:
        steps = windows_plan("--index-url", "https://artifactory.example/api/pypi/simple")
        assert [step.kind for step in steps] == ["venv", "pip", "link", "path", "vsix"]
        pip = steps[1].argv
        assert "--no-index" not in pip and "--find-links" not in pip
        assert pip[-3:] == (
            "https://artifactory.example/api/pypi/simple",
            f"swcraft-agent=={VERSION}",
            f"swcraft-specimens=={VERSION}",
        )
        assert pip[-4] == "--index-url"


# ---------------------------------------------------------------------------
# The specimen generator, installed by name beside the toolchain
# ---------------------------------------------------------------------------


class TestTheSpecimenGeneratorIsInstalledInTheSamePipCall:
    """``swcraft-specimens==<version>`` goes into the one ``pip install`` beside ``swcraft-agent``.

    One call, so pip resolves SWCraft and the generator together against the one wheelhouse; two calls would let the
    second upgrade or downgrade what the first installed. Named, because no SWCraft distribution depends on the
    generator, and at the release's own version. Not reached: whether the wheelhouse carries the generator's wheel --
    ``pip`` refuses a missing one, and the archive composer's ``require_swcraft_wheels`` refuses to zip a wheelhouse
    without it.
    """

    def test_the_one_pip_call_names_both_requirements_at_the_version(self) -> None:
        for plan, python in (
            (posix_plan, str(PurePosixPath(POSIX_HOME) / "versions" / VERSION / "bin" / "python")),
            (windows_plan, str(PureWindowsPath(WIN_HOME) / "versions" / VERSION / "Scripts" / "python.exe")),
        ):
            steps = plan()
            pips = [step for step in steps if step.kind == "pip"]
            assert len(pips) == 1, "one pip call, so the generator is resolved together with SWCraft"
            argv = pips[0].argv
            assert argv[0] == python
            assert "--no-index" in argv
            assert argv[-2:] == (f"{INSTALL.REQUIREMENT}=={VERSION}", f"{INSTALL.GENERATOR_REQUIREMENT}=={VERSION}")

    def test_the_generator_requirement_is_the_generators_distribution(self) -> None:
        """The name the installer passes is the one ``packages/specimens/pyproject.toml`` declares."""
        declared = tomllib.loads((REPO_ROOT / "packages" / "specimens" / "pyproject.toml").read_text(encoding="utf-8"))
        assert INSTALL.GENERATOR_REQUIREMENT == declared["project"]["name"]
        assert INSTALL.REQUIREMENTS == (INSTALL.REQUIREMENT, INSTALL.GENERATOR_REQUIREMENT)

    def test_a_repair_reinstalls_the_generator_too(self) -> None:
        steps = posix_plan(installed=(VERSION,), venv_usable=_VENV_STARTS)
        argv = [step for step in steps if step.kind == "pip"][0].argv
        assert "--force-reinstall" in argv and argv[-1] == f"{INSTALL.GENERATOR_REQUIREMENT}=={VERSION}"

    def test_an_index_url_installs_the_generator_too(self) -> None:
        steps = posix_plan("--index-url", "https://example.invalid/simple")
        argv = [step for step in steps if step.kind == "pip"][0].argv
        assert argv[-1] == f"{INSTALL.GENERATOR_REQUIREMENT}=={VERSION}"

    def test_main_installs_both_from_a_stamp_with_no_bundled_key(self, tmp_path: Path) -> None:
        """The stamp names the platform alone; the requirements are the installer's own."""
        stamp = {"python_version": "3.11", "platform_tag": "linux-x86_64"}
        archive = _stamped_archive(tmp_path / "archive", stamp)
        journal = Journal()
        code = journal.main(
            ["--home", posix_home(tmp_path / "SWCraft"), "--no-vsix", "--no-path"],
            env={"PATH": "/usr/bin"},
            platform="posix",
            which=which_of({}),
            archive_root=posix_home(archive),
            version_info=sys.version_info,
        )
        assert code == 0
        pips = [call[1:] for call in journal.calls if call[0] == "run" and "pip" in call]
        assert len(pips) == 1
        assert pips[0][-2:] == (f"{INSTALL.REQUIREMENT}=={VERSION}", f"{INSTALL.GENERATOR_REQUIREMENT}=={VERSION}")
        assert journal.kinds.count("stamp") == 1, "the check-platform step reads the stamp once"

    def test_the_retired_stamp_readers_are_gone(self) -> None:
        """The ``bundled`` rows, their two readers and the plan check went with the private generator."""
        for retired in ("bundled_requirements", "stamp_bundled_requirements", "check_planned_bundled"):
            assert not hasattr(INSTALL, retired), retired


def _stamped_archive(root: Path, stamp) -> Path:
    """A small archive whose ``wheels/PLATFORM.json`` holds *stamp*, listed in ``SHA256SUMS``."""
    names = (f"wheels/swcraft_agent-{VERSION}-py3-none-any.whl", "wheels/PLATFORM.json")
    archive = small_archive(root, names)
    payload = (json.dumps(stamp, indent=2) + "\n").encode()
    (archive / "wheels" / "PLATFORM.json").write_bytes(payload)
    lines = [f"{hashlib.sha256((archive / name).read_bytes()).hexdigest()}  {name}\n" for name in names]
    (archive / "SHA256SUMS").write_text("".join(lines), encoding="utf-8", newline="\n")
    return archive


# ---------------------------------------------------------------------------
# The interpreter lookup and the ``code`` invocation
# ---------------------------------------------------------------------------


class TestInterpreterLookup:
    """Nothing looks a Python up on the machine any more: the archive carries one."""

    def test_no_candidate_list_is_left_to_search(self) -> None:
        assert not hasattr(INSTALL, "PYTHON_CANDIDATES")
        assert not hasattr(INSTALL, "python_spellings")
        # `find_python(requested)` had become `return (requested,)`, so `main` spells the override's argv itself.
        assert not hasattr(INSTALL, "find_python")

    def test_the_override_names_the_interpreter_verbatim_and_nothing_is_looked_up(self, tmp_path: Path) -> None:
        looked_up: list[str] = []

        def which(name):
            looked_up.append(name)
            return None

        argv = ["--home", posix_home(tmp_path / "SWCraft"), "--version", VERSION, "--no-vsix"]
        argv += ["--index-url", "https://example.invalid/simple"]
        for extra, expected in (((), []), (("--python", "/opt/py311/bin/python3.11"), ["/opt/py311/bin/python3.11"])):
            journal = Journal()
            code = journal.main(
                [*argv, *extra],
                env={"PATH": "/usr/bin"},
                platform="posix",
                which=which,
                archive_root=posix_home(tmp_path / "archive"),
                executable="/opt/running/bin/python3",
            )
            assert code == 0
            # The venv's own `run`: the named interpreter verbatim, or the running one.
            assert journal.calls[0][1] == (expected[0] if expected else "/opt/running/bin/python3"), extra
        assert looked_up == [], "no executable was looked up on PATH for an interpreter"


class TestTheSpawnSitesAreEnumerated:
    """``install.py`` hands an argv to the operating system in exactly four places.

    The ``cmd.exe`` guard lives in :func:`run_argv`. Two probes, :func:`interpreter_stamp` and :func:`venv_is_usable`,
    call ``subprocess.run`` directly and reach no guard: each builds its argv from an interpreter path plus a literal
    ``-c`` program, so ``cmd.exe`` can never be ``argv[0]``. The fourth, :func:`code_version_output`, gets its argv
    from :func:`code_argv`, so ``argv[0]`` is ``cmd.exe`` on Windows; it asks :func:`cmd_reparsed_part` the same
    question ``run_argv`` asks but answers a "no" with ``None``, because it runs before the install and every
    unreadable answer must leave the install path as it was.

    The four are enumerated by enclosing function, read from the file's AST: a fifth site fails this case and its
    author has to decide which kind it is. Not reached: the shape of what any of them spawn -- a probe rewritten to
    spawn ``cmd.exe`` would still pass, which is why the enumeration is by name.
    """

    SPAWN_SITES = {
        "run_argv": "the guarded one: every `run` step's argv, and the `cmd.exe` refusal",
        "interpreter_stamp": "an interpreter path plus a literal `-c` program",
        "venv_is_usable": "an interpreter path plus a literal `-c` program",
        "code_version_output": "`code --version`: guarded like `run_argv`, but every refusal is None",
    }

    @staticmethod
    def _enclosing_functions_of_subprocess_run(source: str) -> list[str]:
        tree = ast.parse(source)
        found = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for inner in ast.walk(node):
                if not isinstance(inner, ast.Call):
                    continue
                function = inner.func
                if (
                    isinstance(function, ast.Attribute)
                    and function.attr == "run"
                    and isinstance(function.value, ast.Name)
                    and function.value.id == "subprocess"
                ):
                    found.append(node.name)
        return found

    def test_the_four_and_no_fifth(self) -> None:
        source = SCRIPT_PATH.read_text(encoding="utf-8")
        assert sorted(self._enclosing_functions_of_subprocess_run(source)) == sorted(self.SPAWN_SITES)

    def test_the_runtime_steps_spawn_nothing(self) -> None:
        """The ``runtime`` and ``node`` steps spawn nothing: unpacking is ``tarfile``/``zipfile``.

        Names the unpack functions, so a reader who makes one shell out to ``tar`` meets the reason before the count.
        """
        source = SCRIPT_PATH.read_text(encoding="utf-8")
        sites = self._enclosing_functions_of_subprocess_run(source)
        for name in ("unpack_payload", "_unpack_tar", "_unpack_zip", "place_node"):
            assert hasattr(INSTALL, name), name
            assert name not in sites, name
        assert len(sites) == len(self.SPAWN_SITES)

    def test_the_scan_finds_a_spawn_it_is_not_told_about(self) -> None:
        """Non-vacuity: the same reading over a source with one more site names it."""
        source = SCRIPT_PATH.read_text(encoding="utf-8") + (
            "\n\ndef _another_spawn_site():\n    return subprocess.run(['x'])\n"
        )
        assert "_another_spawn_site" in self._enclosing_functions_of_subprocess_run(source)

    def test_the_code_probe_is_guarded_the_way_run_argv_is(self) -> None:
        """``code_version_output`` refuses what ``run_argv`` refuses, answering ``None`` and starting nothing.

        ``code_argv`` puts ``cmd.exe`` at ``argv[0]`` for a ``code.cmd``, so this probe is the one site besides
        :func:`run_argv` the guard applies to.
        """
        started: list = []

        def record(*args, **kwargs):  # pragma: no cover - it must not be called
            started.append(args)
            raise AssertionError("the guard must refuse before anything is started")

        argv = INSTALL.code_argv(WIN_CODE, ("--version",))[:3] + (r"C:\a&b\code.cmd", "--version")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(INSTALL.subprocess, "run", record)
            assert INSTALL.code_version_output(argv) is None
        assert started == []


class TestCodeInvocation:
    def test_a_cmd_shim_is_run_through_cmd_exe(self) -> None:
        assert INSTALL.code_argv(WIN_CODE, ("--install-extension", "x.vsix")) == (
            "cmd.exe",
            "/c",
            "call",
            WIN_CODE,
            "--install-extension",
            "x.vsix",
        )

    def test_a_bat_shim_too(self) -> None:
        assert INSTALL.code_argv(r"C:\tools\code.BAT", ("--version",))[:4] == (
            "cmd.exe",
            "/c",
            "call",
            r"C:\tools\code.BAT",
        )

    def test_a_posix_executable_is_invoked_directly(self) -> None:
        assert INSTALL.code_argv(POSIX_CODE, ("--version",)) == (POSIX_CODE, "--version")

    def test_no_argv_part_is_a_shell_string(self) -> None:
        for step in windows_plan() + posix_plan():
            for part in step.argv:
                assert not any(operator in part for operator in ("&&", "||", "|", ">", "<")), part

    def test_an_unresolved_code_leaves_the_step_with_the_vsix_and_no_argv(self) -> None:
        steps = windows_plan(found_code=None)
        vsix = [step for step in steps if step.kind == "vsix"][0]
        assert vsix.argv == ()
        assert vsix.path == str(PureWindowsPath(WIN_ARCHIVE) / f"swcraft-vscode-{VERSION}.vsix")


class TestTheCommandLineCmdActuallyReads:
    """What ``cmd.exe`` receives is a joined line, and its first token decides.

    ``subprocess`` joins an argv on Windows with :func:`subprocess.list2cmdline`, and ``cmd /?`` documents two rules
    for what follows ``/c``: quotes survive only when the line carries exactly two of them, none of ``&<>()@^|``
    between them, whitespace between them and an executable name between them -- otherwise, if the first character
    is a quote, ``cmd`` strips that quote and the last quote on the line and parses what is left. Both real
    configurations fail rule 1: a ``.vsix`` under ``C:\\Users\\John Smith\\Downloads`` puts four quotes on the line,
    and ``C:\\Program Files (x86)\\Microsoft VS Code\\bin\\code.cmd`` puts ``(`` and ``)`` between the two; rule 2
    then turns the command into ``C:\\Program``.

    So the assertion is on the joined line: the first character after ``/c `` must not be a quote. ``call`` puts an
    ordinary letter there while leaving the batch file's path quoted. Not reached: Windows -- ``cmd``'s parser is
    read from its documentation, not observed.
    """

    @staticmethod
    def _after_slash_c(argv) -> str:
        line = subprocess.list2cmdline(list(argv))
        assert "/c " in line, line
        return line.split("/c ", 1)[1]

    def _assert_rule_two_cannot_fire(self, argv) -> None:
        remainder = self._after_slash_c(argv)
        assert remainder[0] != '"', (
            f"`cmd /c` strips the leading and the last quote when the line does not meet rule 1, "
            f"and this one begins with one: {remainder}"
        )

    def test_a_cmd_shim_with_a_spacey_vsix_path(self) -> None:
        argv = INSTALL.code_argv(
            WIN_CODE,
            ("--install-extension", r"C:\Users\John Smith\Downloads\swcraft\swcraft-vscode-0.7.0.vsix"),
        )
        self._assert_rule_two_cannot_fire(argv)

    def test_a_32_bit_vs_code_shim(self) -> None:
        argv = INSTALL.code_argv(
            r"C:\Program Files (x86)\Microsoft VS Code\bin\code.cmd",
            ("--install-extension", r"C:\d\x.vsix"),
        )
        self._assert_rule_two_cannot_fire(argv)

    @pytest.mark.parametrize("extra", [(), ("--uninstall",)])
    def test_every_cmd_argv_the_plan_builds(self, extra) -> None:
        planned = windows_plan(*extra) + posix_plan(*extra)
        cmd_argvs = [step.argv for step in planned if step.argv and INSTALL.cmd_reparsed_part(step.argv) is None]
        cmd_argvs = [argv for argv in cmd_argvs if os.path.basename(str(argv[0])).lower() == "cmd.exe"]
        assert cmd_argvs, "the Windows plan builds no cmd.exe argv -- this oracle would assert nothing"
        for argv in cmd_argvs:
            self._assert_rule_two_cannot_fire(argv)

    def test_the_junction_argv_too(self) -> None:
        # `_create_windows_junction`'s second spelling, built at run time: its first token is a `cmd` command,
        # so rule 2 cannot fire -- the case catches a rewrite that quotes it.
        self._assert_rule_two_cannot_fire(
            ["cmd.exe", "/c", "mklink", "/J", r"C:\Users\dev\AppData\Local\SWCraft\current", WIN_HOME]
        )


# ---------------------------------------------------------------------------
# The refusals that read the archive
# ---------------------------------------------------------------------------


class TestPlatformStamp:
    def test_a_matching_stamp_passes(self) -> None:
        stamp = {"python_version": "3.11", "platform_tag": "win-amd64"}
        assert INSTALL.check_platform_stamp(dict(stamp), dict(stamp)) is None

    def test_a_foreign_platform_names_both_tags(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.check_platform_stamp(
                {"python_version": "3.11", "platform_tag": "macosx-11.0-arm64"},
                {"python_version": "3.11", "platform_tag": "win-amd64"},
            )
        message = str(excinfo.value)
        assert "macosx-11.0-arm64" in message and "win-amd64" in message

    def test_a_foreign_python_names_both_versions(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.check_platform_stamp(
                {"python_version": "3.12", "platform_tag": "win-amd64"},
                {"python_version": "3.11", "platform_tag": "win-amd64"},
            )
        message = str(excinfo.value)
        assert "3.12" in message and "3.11" in message

    def test_two_macos_deployment_targets_are_one_platform(self) -> None:
        """macOS stamps that differ only in the deployment target are one platform.

        ``sysconfig.get_platform()``'s middle field on macOS is the interpreter's build-time deployment target, not a
        property of the host: a ``.venv`` saying ``macosx-11.0-arm64`` and a Homebrew 3.11 saying
        ``macosx-26.0-arm64`` install each other's wheels. Compared for identity, an archive refused the machine it was
        built on.
        """
        assert (
            INSTALL.check_platform_stamp(
                {"python_version": "3.11", "platform_tag": "macosx-11.0-arm64"},
                {"python_version": "3.11", "platform_tag": "macosx-26.0-arm64"},
            )
            is None
        )

    def test_another_architecture_is_still_refused(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.check_platform_stamp(
                {"python_version": "3.11", "platform_tag": "macosx-11.0-arm64"},
                {"python_version": "3.11", "platform_tag": "macosx-11.0-x86_64"},
            )
        assert "x86_64" in str(excinfo.value)

    def test_an_unknown_tag_is_still_compared_whole(self) -> None:
        """Nothing here decomposes a tag it does not know, so it compares it entire."""
        assert INSTALL.platform_compatibility("linux-aarch64") == ("linux-aarch64",)
        with pytest.raises(INSTALL.InstallError):
            INSTALL.check_platform_stamp(
                {"python_version": "3.11", "platform_tag": "linux-aarch64"},
                {"python_version": "3.11", "platform_tag": "linux-x86_64"},
            )

    def test_a_missing_tag_is_not_a_traceback(self) -> None:
        with pytest.raises(INSTALL.InstallError):
            INSTALL.check_platform_stamp({}, {"python_version": "3.11", "platform_tag": "win-amd64"})


class TestChecksums:
    _WHEEL = "wheels/swcraft_agent-0.7.0-py3-none-any.whl"
    _SUMS = f"{'0' * 63}1  install.py\n{'0' * 63}2  {_WHEEL}\n"

    def test_the_coreutils_format_is_parsed(self) -> None:
        assert INSTALL.parse_sha256sums(self._SUMS) == (
            ("0" * 63 + "1", "install.py"),
            ("0" * 63 + "2", self._WHEEL),
        )

    def test_a_malformed_line_is_refused_by_number(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.parse_sha256sums("not a checksum line\n")
        assert "line 1" in str(excinfo.value)

    def test_a_member_name_that_leaves_the_archive_is_refused(self) -> None:
        """A ``SHA256SUMS`` name that leaves the archive is refused by name.

        ``member_digest`` only reads, so the impact would be a read beside the archive, not an overwrite; it is refused
        anyway, because "it only reads" is a property of today's callers and not of the format.
        """
        for name in ("../outside.txt", "/etc/passwd", r"..\outside.txt", r"C:\Windows\x"):
            with pytest.raises(INSTALL.InstallError) as excinfo:
                INSTALL.parse_sha256sums(f"{'0' * 64}  {name}\n")
            assert name in str(excinfo.value)

    def test_a_missing_member_is_named(self) -> None:
        entries = INSTALL.parse_sha256sums(self._SUMS)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.verify_members(entries, lambda name: None if name == "install.py" else "0" * 63 + "2")
        assert "install.py" in str(excinfo.value)

    def test_a_mismatched_member_is_named(self) -> None:
        entries = INSTALL.parse_sha256sums(self._SUMS)
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.verify_members(entries, lambda name: "f" * 64)
        assert "install.py" in str(excinfo.value)

    def test_an_intact_archive_passes(self) -> None:
        entries = INSTALL.parse_sha256sums(self._SUMS)
        digests = dict((name, digest) for digest, name in entries)
        assert INSTALL.verify_members(entries, digests.get) is None


class TestArchiveVersion:
    def test_the_version_comes_from_the_members(self) -> None:
        names = (
            "install.py",
            "swcraft_install.cmd",
            "wheels/swcraft_agent-0.7.0-py3-none-any.whl",
            "wheels/swcraft_tools-0.7.0-py3-none-any.whl",
            "swcraft-vscode-0.7.0.vsix",
        )
        assert INSTALL.archive_version(names) == "0.7.0"

    def test_a_companion_file_beside_the_vsix_is_not_a_second_version(self) -> None:
        """A checksum or signature file beside the ``.vsix`` does not slice a second version out of its name.

        Guards the conjunction ``startsWith(VSIX_PREFIX) and endswith(VSIX_SUFFIX)``: mutated to ``or``, a file a
        mirror or a signing step adds is read as a second version and a working archive is refused.
        """
        names = ("install.py", "swcraft-vscode-0.7.0.vsix", "swcraft-vscode-0.7.0.vsix.sha256")

        assert INSTALL.archive_version(names) == "0.7.0"

    def test_the_runtime_members_carry_no_version(self) -> None:
        """The runtime members are neither a ``.whl`` nor a ``swcraft-vscode-*.vsix``, so they are ignored."""
        for members in (LINUX_MEMBERS, _MACOS_MEMBERS, WINDOWS_MEMBERS):
            assert INSTALL.archive_version(members) == VERSION

    def test_two_versions_are_refused(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.archive_version(("wheels/swcraft_agent-0.7.0-py3-none-any.whl", "swcraft-vscode-0.6.0.vsix"))
        assert "0.7.0" in str(excinfo.value) and "0.6.0" in str(excinfo.value)

    def test_no_version_at_all_is_refused(self) -> None:
        with pytest.raises(INSTALL.InstallError) as excinfo:
            INSTALL.archive_version(("install.py", "SHA256SUMS"))
        assert "--version" in str(excinfo.value)

    def test_a_plan_without_a_version_is_refused(self) -> None:
        args = INSTALL.parse_args([], archive_root=WIN_ARCHIVE)
        with pytest.raises(INSTALL.InstallError):
            INSTALL.plan_install(args, {"PATH": ""}, "nt", WIN_PYTHON)


def _older_interpreters() -> list[str]:
    """This interpreter, plus every older spelling that happens to be on this host.

    The wrapper falls back to a plain ``python`` when it finds no 3.11, so an older interpreter still reaches
    ``install.py`` and must get a sentence rather than a ``SyntaxError``. Measures what is here; installs nothing.
    """
    interpreters = [sys.executable]
    for candidate in ("/usr/bin/python3", "python3.7", "python3.8", "python3.9", "python3.10"):
        resolved = candidate if Path(candidate).is_file() else shutil.which(candidate)
        if resolved and resolved not in interpreters:
            interpreters.append(resolved)
    return interpreters
