"""The names the artifact builder and the runtime payloads both read.

The repository root and the dist names, the error, hashing, the staged-directory swap, the interpreter probe and the
platform token. Stdlib only; imported by ``build_artifacts.py`` and ``runtime_payloads.py``, never the other way
round.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sysconfig
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

#: The folder, relative to the repo root, holding the Python projects; each label below is its folder there.
PACKAGES_DIR = Path("packages")

#: The VS Code extension project, packaged through npm.
VSCODE_PROJECT = "vscode_extension"

DIST_DIRNAME = "dist"

#: The archive directory the runtime payloads travel in, beside ``wheels/``; named apart from
#: :data:`runtime_payloads.RUNTIME_DIRNAME`, a build directory.
WORKSTATION_RUNTIME_DIRNAME = "runtime"

#: The archive directory the companion extensions travel in: ``extensions/<publisher>.<name>.vsix``,
#: no version and no target.
WORKSTATION_EXTENSIONS_DIRNAME = "extensions"

#: The files the archive ships by copying, never by a wheel: they run before any wheel is installed.
WORKSTATION_SCRIPTS_DIR = Path("scripts") / "workstation"


class BuildArtifactsError(RuntimeError):
    """A build step failed in a way this script can explain."""


def sha256_file(path: Path) -> str:
    """Hex SHA-256 of a file, read in chunks so a large ``.vsix`` is not slurped."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_timestamp(moment: datetime) -> str:
    """UTC ISO-8601 to the second, ``Z``-suffixed -- the one timestamp format used."""
    return moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def major_minor(version: str) -> str:
    """``X.Y`` of a dotted version -- the part a wheelhouse, a stamp and a licence path key on."""
    return ".".join(version.split(".")[:2])


#: What :func:`probe_interpreter` asks another interpreter to print, as JSON (``%``-formatting so it
#: parses on any Python). ``install.py``'s ``_STAMP_PROGRAM`` plus the version's third field; a test
#: holds the two to one answer.
_INTERPRETER_STAMP_PROGRAM = (
    "import json, sys, sysconfig; "
    "print(json.dumps({'python_version': '%d.%d.%d' % sys.version_info[:3], "
    "'platform_tag': sysconfig.get_platform()}))"
)


def probe_interpreter(python_executable: str | Path) -> dict[str, str]:
    """``{"python_version": "X.Y.Z", "platform_tag": ...}`` as *python_executable* reports them.

    ``-I`` so no environment variable or user site changes the answer. Any failure to answer is a
    :class:`BuildArtifactsError` naming the interpreter.
    """
    try:
        completed = subprocess.run(
            [str(python_executable), "-I", "-c", _INTERPRETER_STAMP_PROGRAM],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            encoding="utf-8",
            check=False,
        )
    except OSError as error:
        raise BuildArtifactsError(f"{python_executable} could not be started to ask what it is: {error}") from error
    try:
        answer = json.loads(completed.stdout) if completed.returncode == 0 else None
    except json.JSONDecodeError:
        answer = None
    if not isinstance(answer, dict) or not all(
        isinstance(answer.get(key), str) for key in ("python_version", "platform_tag")
    ):
        raise BuildArtifactsError(
            f"{python_executable} did not say which Python and platform it is "
            f"(exit {completed.returncode}): {completed.stderr.strip() or completed.stdout.strip()}"
        )
    return {"python_version": answer["python_version"], "platform_tag": answer["platform_tag"]}


#: The pauses between attempts of a directory rename or removal in the guide payload swap. On
#: Windows a directory cannot be renamed while a handle inside it is open (a scanner on the freshly
#: copied tree is the ordinary cause, and it clears on its own). About 1.5 s in total: enough for a
#: handle about to be released, too little to hide a permanent refusal. Not guarded by
#: ``sys.platform``, so the Windows path is the one every run executes.
GUIDE_TREE_RETRY_WAITS = (0.1, 0.2, 0.4, 0.8)


def retry_guide_tree_operation(operation: Callable[[], object]) -> None:
    """Run *operation*, retrying an ``OSError`` over :data:`GUIDE_TREE_RETRY_WAITS`.

    The last attempt's exception propagates unchanged. What this does not reach: it cannot tell a
    transient failure from a permanent one, nor say why an attempt failed.
    """
    for wait in GUIDE_TREE_RETRY_WAITS:
        try:
            operation()
            return
        except OSError:
            time.sleep(wait)
    operation()


def workstation_platform_token(platform_tag: str | None = None) -> str:
    """``windows-x64`` / ``macos-arm64`` / ``linux-x64`` for a ``sysconfig`` tag.

    The token carries the architecture, not only the OS. Any other tag is refused by name, never
    guessed: a wrong guess surfaces offline as pip failing to find a distribution. The first of three
    platform checks, beside ``wheels/PLATFORM.json`` and the installer's ``check-platform``: build,
    archive and install are checked separately.
    """
    tag = sysconfig.get_platform() if platform_tag is None else platform_tag
    if tag == "win-amd64":
        return "windows-x64"
    if tag == "linux-x86_64":
        return "linux-x64"
    if tag.startswith("macosx-") and tag.endswith("-arm64"):
        return "macos-arm64"
    raise BuildArtifactsError(
        f"{tag!r} is not a platform the workstation archive is built for -- the three are "
        "win-amd64 (windows-x64), macosx-<version>-arm64 (macos-arm64) and linux-x86_64 (linux-x64). "
        "Build the archive on one of them; the closure inside it cannot be cross-resolved."
    )


def swap_in_staged_directory(staging: Path, live: Path, what: str) -> None:
    """Move *staging* into *live*'s place, putting the previous *live* back on any failure.

    The previous directory is renamed aside to ``<live>.previous`` (never deleted in place, which can
    leave it half-deleted; on Windows a rename onto an existing path fails), the staged one takes its
    name, and only then is the old one dropped. Each failure is one sentence naming *live*, and
    *staging* is discarded: a failed move aside leaves *live* unchanged; a failed move into place puts
    the previous tree back, or names the ``.previous`` path it is left at. Both renames are retried
    by :func:`retry_guide_tree_operation`.
    """
    superseded = live.with_name(f"{live.name}.previous")
    shutil.rmtree(superseded, ignore_errors=True)
    moved_aside = live.exists()
    if moved_aside:
        try:
            retry_guide_tree_operation(lambda: live.replace(superseded))
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise BuildArtifactsError(
                f"could not move the previous {what} aside from {live}: {exc} -- "
                "it is unchanged and the staged one was discarded"
            ) from exc
    try:
        retry_guide_tree_operation(lambda: staging.replace(live))
    except OSError as exc:
        restored = True
        if moved_aside:
            try:
                retry_guide_tree_operation(lambda: superseded.replace(live))
            except OSError:
                restored = False
        shutil.rmtree(staging, ignore_errors=True)
        where = (
            f"the previous one is unchanged at {live}"
            if restored
            else f"the previous one could not be put back and is at {superseded}"
        )
        raise BuildArtifactsError(f"could not move the staged {what} into {live}: {exc} -- {where}") from exc
    shutil.rmtree(superseded, ignore_errors=True)
