"""The wheelhouse, the workstation archive and the installation a standalone build runs on."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest
from process_support import output_text, run_captured
from repo_paths import REPO_ROOT
from repo_scripts import artifact_base_module, build_artifacts_module, workstation_install_module

#: The offline install source. Populated by ``python scripts/dev.py wheelhouse``
#: (a provisioning step, network allowed) and consumed here with ``--no-index``
#: (an assertion, offline always).
WHEELHOUSE = REPO_ROOT / "dist" / "wheelhouse"


#: The name given to the scaffolded project; also the manifest's ``name``.
PROJECT_NAME = "vehicle-architecture"


def require_moon() -> str:
    """The ``moon`` executable, or a hard failure naming what to install."""
    moon = shutil.which("moon")
    if moon is None:
        pytest.fail(
            "moon was not found on PATH -- the standalone-architecture integration acceptance "
            "cannot run, and it must not be skipped. Install moon (see the template's .prototools) "
            "and re-run `python scripts/dev.py test-model-integration`."
        )
    return moon


def require_wheelhouse() -> Path:
    """The local wheelhouse, or a hard failure naming the command that fills it."""
    wheels = sorted(WHEELHOUSE.glob("swcraft_*.whl"), key=lambda path: path.as_posix()) if WHEELHOUSE.is_dir() else []
    # One wheel per SWCraft distribution, the specimen generator's among them (the installer requires it).
    expected = len(build_artifacts_module().SWCRAFT_DISTRIBUTIONS)
    if len(wheels) < expected:
        pytest.fail(
            f"{WHEELHOUSE} does not hold the {expected} SWCraft wheels (found {len(wheels)}). "
            "This acceptance installs offline from it. Run `python scripts/dev.py artifacts`, "
            "`python scripts/dev.py runtime` and `python scripts/dev.py wheelhouse`, in that order, "
            "or run the whole gate with `python scripts/dev.py verify`."
        )
    return WHEELHOUSE


#: Where ``python scripts/dev.py workstation-archive`` writes the archive (provisioning, like the wheelhouse).
WORKSTATION_DIR = REPO_ROOT / "dist" / "workstation"


def require_workstation_archive() -> Path:
    """The workstation archive for **this** version and platform, or a hard failure.

    Fails naming the command that builds one rather than skip: a skipped packaging acceptance reports
    the opposite of what it checked. Resolved by exact name, the builder's own derivation of version
    and platform token, never "the newest zip": a switched checkout can leave a foreign archive.

    What it does **not** reach: it stats a filename. Nothing here opens the zip, so
    an archive of the right name built from stale inputs is accepted; the staleness
    of the *inputs* is `dev.py verify`'s stage order, and the archive's own
    ``SHA256SUMS`` is checked by the installer that unpacks it.
    """
    artifacts = build_artifacts_module()
    version = artifacts.read_version(REPO_ROOT)
    token = artifact_base_module().workstation_platform_token()
    expected = artifacts.workstation_archive_filename(version, token)
    archive = WORKSTATION_DIR / expected
    if not archive.is_file():
        present = (
            sorted(path.name for path in WORKSTATION_DIR.iterdir() if path.is_file())
            if WORKSTATION_DIR.is_dir()
            else []
        )
        pytest.fail(
            f"{WORKSTATION_DIR} does not hold {expected} (found: {', '.join(present) or 'nothing'}). "
            "This acceptance installs that archive into a temporary home. Run "
            "`python scripts/dev.py workstation-archive` (it needs `artifacts`, `runtime` and "
            "`wheelhouse` first), or run the whole gate with `python scripts/dev.py verify`."
        )
    return archive


#: The platform tag the hermetic workstation cases are built against, pinned rather than read off the
#: host: ``workstation_platform_token()`` refuses a tag outside the three the archive is built for, so
#: these fast-gate cases about the builder would error on any other host.
MAPPED_BUILD_TAG = "macosx-11.0-arm64"


def pin_build_platform(monkeypatch: pytest.MonkeyPatch) -> str:
    """Pin ``sysconfig.get_platform()`` to :data:`MAPPED_BUILD_TAG`; return its token.

    A plain function too, because a helper method cannot request the :func:`mapped_build_host` fixture.

    What it does **not** reach: it makes the *token* deterministic and nothing
    else. Whether this host could actually run the wheels an archive carries is
    ``check_wheelhouse_platform``'s question and the installer's.
    """
    monkeypatch.setattr(sysconfig, "get_platform", lambda: MAPPED_BUILD_TAG)
    return artifact_base_module().workstation_platform_token(MAPPED_BUILD_TAG)


#: The directory the workstation archive is installed into, a **sibling** of the scaffolded project:
#: an architecture project holds no toolchain (``test_template_contents.py::TestIndependenceFromTheSwcraftCheckout``,
#: its ``test_no_template_file_puts_a_toolchain_back_inside_the_project``; the whole node id is over the line limit).
#: Derived twice, off a project (:func:`toolchain_home`) and off the session base directory
#: (:func:`archive_install`); :func:`architecture_project` asserts the two agree.
TOOLCHAIN_HOME_DIRNAME = "swcraft-home"


def installed_bin(home: Path) -> Path:
    """``<home>/current/bin`` -- ``<home>\\current\\Scripts`` on Windows.

    The names come from ``scripts/workstation/install.py``, which defines the layout.
    """
    install = workstation_install_module()
    return home / install.CURRENT_LINK_NAME / install.bin_dirname(os.name)


def installed_executable(home: Path, name: str) -> Path:
    """``<home>/current/bin/<name>``, with Windows' ``.exe``."""
    return installed_bin(home) / (name + (".exe" if os.name == "nt" else ""))


def toolchain_home(project: Path) -> Path:
    """The installation the *project*'s build runs against."""
    return project.parent / TOOLCHAIN_HOME_DIRNAME


def toolchain_bin(project: Path) -> Path:
    """The directory :func:`build_environment` puts first on the build's ``PATH``."""
    return installed_bin(toolchain_home(project))


def toolchain_python(project: Path) -> Path:
    """The installation's own interpreter -- the one the console scripts run on."""
    return installed_executable(toolchain_home(project), "python")


def build_environment(project: Path, env: dict[str, str] | None = None) -> dict[str, str]:
    """*env* (default the current process') with the installation first on ``PATH``.

    Prepended and de-duplicated: this installation is *the* toolchain, so it must win over anything the
    developer's environment already offers.
    """
    environ = dict(os.environ if env is None else env)
    entry = str(toolchain_bin(project))
    kept = [part for part in environ.get("PATH", "").split(os.pathsep) if part and part != entry]
    environ["PATH"] = os.pathsep.join([entry, *kept])
    return environ


def install_workstation_archive(unpacked: Path, home: Path) -> subprocess.CompletedProcess:
    """Run *unpacked*'s own ``install.py`` into *home*; the completed process.

    ``--python sys.executable`` is the installer's developer seam: build on this interpreter (a 3.11
    of the wheelhouse's platform) and unpack no Python payload; the carried-Python run is
    ``test_workstation_install_console.py``'s own. ``--no-path --no-vsix``: an acceptance must not edit the
    developer's environment or touch their VS Code.

    A failed run's message carries the home's ``install.log``: the run is the quiet one under test,
    so pip's output is only in the log.
    """
    completed = run_captured(
        [
            sys.executable,
            unpacked / "install.py",
            "--home",
            home,
            "--python",
            sys.executable,
            "--no-path",
            "--no-vsix",
        ],
        cwd=unpacked,
    )
    if completed.returncode != 0:
        log = home / "install.log"
        logged = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else f"(no {log})"
        raise AssertionError(f"{output_text(completed)}\n--- {log} ---\n{logged}")
    return completed
