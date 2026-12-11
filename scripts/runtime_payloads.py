"""The pinned third-party payloads around ``runtime-pins.json``.

The runtime payloads (``dev.py runtime``), the elkjs payload and the pins' update against the marketplace and the
registries (``dev.py update-pins``). Stdlib only, no shell; run through ``build_artifacts.py``'s ``main``.
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import hashlib
import http.client
import json
import re
import shutil
import ssl
import sysconfig
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, NamedTuple, TypeVar, cast

from artifact_base import (
    DIST_DIRNAME,
    PACKAGES_DIR,
    REPO_ROOT,
    VSCODE_PROJECT,
    WORKSTATION_EXTENSIONS_DIRNAME,
    WORKSTATION_RUNTIME_DIRNAME,
    WORKSTATION_SCRIPTS_DIR,
    BuildArtifactsError,
    major_minor,
    probe_interpreter,
    sha256_file,
    swap_in_staged_directory,
    utc_timestamp,
    workstation_platform_token,
)

# ---------------------------------------------------------------------------
# The runtime payloads: `dev.py runtime`
# ---------------------------------------------------------------------------

#: ``dist/runtime/`` -- the pinned payloads the workstation archive composes in beside ``wheels/``;
#: provisioning for one platform, not a manifest entry.
RUNTIME_DIRNAME = "runtime"

#: The shipped record of what one ``runtime`` run used; the pins file says what should be fetched.
RUNTIME_RECORD_FILENAME = "RUNTIME.json"

#: Every build-time pin and publisher digest, the ``elkjs`` payload's included. In a subdirectory,
#: because :func:`build_artifacts.workstation_archive_members` ships every file directly in ``scripts/workstation/``.
RUNTIME_PINS_FILE = WORKSTATION_SCRIPTS_DIR / "pins" / "runtime-pins.json"

#: Where nodejs.org publishes a release: ``<this>/v<version>/<vendor file>``, beside the
#: release's own ``SHASUMS256.txt`` the pinned digests are transcribed from.
NODE_DIST_URL = "https://nodejs.org/dist"

#: The payload file names inside ``dist/runtime/``: no version and no platform token, so no path
#: changes with a bump. The Node file keeps the publisher's extension (:data:`RUNTIME_PLATFORMS`).
NODE_PAYLOAD_STEM = "node"
PYTHON_PAYLOAD_FILENAME = "python.tar.gz"

#: Where python-build-standalone publishes a release: ``<this>/<build tag>/<vendor file>``, beside
#: the ``SHA256SUMS`` asset the pinned digests are transcribed from.
PYTHON_RELEASE_URL = "https://github.com/astral-sh/python-build-standalone/releases/download"

#: The one leading directory of every ``install_only`` tarball, measured on all three
#: platforms: ``python/``. The installer strips it, and so does the build-time unpack.
PYTHON_ARCHIVE_ROOT = "python"

#: ``dist/runtime/python/`` -- the carried interpreter, unpacked at build time so ``dev.py
#: wheelhouse`` resolves the closure on it; never an archive member (that is the vendor's tarball).
RUNTIME_PYTHON_DIRNAME = "python"

#: The archive's platform token mapped to nodejs.org's spelling and file extension,
#: python-build-standalone's triple and where its interpreter and licence sit, and the Marketplace's
#: ``targetPlatform``: one table rather than four ``if`` chains. The extensions are the publishers'
#: (no ``.tar.xz`` of Node is published for macOS); ``{minor}`` is the pinned ``major.minor``.
RUNTIME_PLATFORMS: dict[str, dict[str, str]] = {
    "linux-x64": {
        "node_token": "linux-x64",
        "node_extension": ".tar.xz",
        "python_triple": "x86_64-unknown-linux-gnu",
        "python_executable": "bin/python3",
        "python_licence": "lib/python{minor}/LICENSE.txt",
        "vscode_target": "linux-x64",
    },
    "macos-arm64": {
        "node_token": "darwin-arm64",
        "node_extension": ".tar.gz",
        "python_triple": "aarch64-apple-darwin",
        "python_executable": "bin/python3",
        "python_licence": "lib/python{minor}/LICENSE.txt",
        "vscode_target": "darwin-arm64",
    },
    "windows-x64": {
        "node_token": "win-x64",
        "node_extension": ".zip",
        "python_triple": "x86_64-pc-windows-msvc",
        "python_executable": "python.exe",
        "python_licence": "LICENSE.txt",
        "vscode_target": "win32-x64",
    },
}

#: The Visual Studio Marketplace, with no account or token: ``POST <this>/extensionquery`` names
#: versions, ``GET <this>/publishers/<publisher>/vsextensions/<name>/<version>/vspackage`` serves one
#: package (``HEAD`` answers ``405``).
MARKETPLACE_GALLERY_URL = "https://marketplace.visualstudio.com/_apis/public/gallery"

#: The ``targetPlatform`` of a Marketplace build that declares none: one package for every
#: platform. Written into the pins file by this name, so a pin always says which build it is.
UNIVERSAL_TARGET = "universal"

#: A ``publisher.name`` extension identifier, the way VS Code resolves one from the gallery.
_EXTENSION_ID = re.compile(r"[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9-]*")

#: The notices document ``runtime`` writes and the archive carries at its root.
THIRD_PARTY_NOTICES_FILENAME = "THIRD-PARTY-NOTICES.md"

#: A pinned version is exact -- ``X.Y.Z`` and nothing else -- because a range pins nothing.
_EXACT_VERSION = re.compile(r"\d+\.\d+\.\d+")
_SHA256_DIGEST = re.compile(r"[0-9a-f]{64}")
#: A python-build-standalone release tag: the eight digits of its date.
_BUILD_TAG = re.compile(r"\d{8}")

#: The ``User-Agent`` every request this module makes names itself with.
_USER_AGENT = "swcraft-build-artifacts"


def _is_exact(pattern: re.Pattern[str], value: object) -> bool:
    """Whether *value* is a string *pattern* matches whole -- the one test behind every pin shape."""
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _require_exact_version(value: object, where: str) -> None:
    """*value* an exact ``X.Y.Z`` version, or a refusal naming *where* (``<file>: <key>.version``)."""
    if not _is_exact(_EXACT_VERSION, value):
        raise BuildArtifactsError(f"{where} must be an exact X.Y.Z version, not {value!r}.")


def _require_every_platform(platforms: object, where: str) -> list[str]:
    """The tokens *platforms* pins, sorted, when they are exactly :data:`RUNTIME_PLATFORMS`'; else a refusal."""
    pinned = sorted(platforms) if isinstance(platforms, dict) else []
    if pinned != sorted(RUNTIME_PLATFORMS):
        raise BuildArtifactsError(
            f"{where} must pin exactly {', '.join(sorted(RUNTIME_PLATFORMS))}; "
            f"it pins {', '.join(pinned) or 'nothing'}."
        )
    return pinned


def _require_digest(value: object, where: str) -> None:
    """*value* a SHA-256 as the pins spell one, or a refusal naming *where* (``<...>.sha256``)."""
    if not _is_exact(_SHA256_DIGEST, value):
        raise BuildArtifactsError(f"{where} must be 64 lowercase hexadecimal digits, not {value!r}.")


#: The one sentence every refusal about ``dist/runtime/`` ends with.
_RUNTIME_RERUN = "Repopulate it with `python scripts/dev.py runtime`."

#: Seconds one read of a download may stall; the transfer is then retried over
#: :data:`DOWNLOAD_RETRY_WAITS`, and only then fails by name with ``dist/runtime/`` untouched.
DOWNLOAD_TIMEOUT_SECONDS = 60

#: Seconds waited before the second, third and fourth attempt of a download or Marketplace query that
#: failed in transport (:func:`_is_transport_failure`): a reset connection would otherwise cost a
#: whole CI run, since a run is re-run whole. A content refusal is never retried. Read at call time,
#: so a test patches it. Nothing is cached between runs.
DOWNLOAD_RETRY_WAITS = (5, 15, 45)

#: ``fetch(url, destination)`` -- writes the body at *url* to *destination*, raising on failure.
Fetcher = Callable[[str, Path], None]


def runtime_platform(token: str) -> dict[str, str]:
    """The :data:`RUNTIME_PLATFORMS` row for *token*, or a refusal naming it."""
    row = RUNTIME_PLATFORMS.get(token)
    if row is None:
        raise BuildArtifactsError(
            f"{token!r} is not a platform the runtime payloads are built for -- the three are "
            f"{', '.join(sorted(RUNTIME_PLATFORMS))}."
        )
    return row


def node_vendor_filename(version: str, token: str) -> str:
    """nodejs.org's own file name for *version* on *token*: ``node-v<version>-win-x64.zip``."""
    row = runtime_platform(token)
    return f"node-v{version}-{row['node_token']}{row['node_extension']}"


def node_download_url(version: str, token: str) -> str:
    """The URL nodejs.org serves :func:`node_vendor_filename` at."""
    return f"{NODE_DIST_URL}/v{version}/{node_vendor_filename(version, token)}"


def node_payload_filename(token: str) -> str:
    """``node.tar.xz`` / ``node.tar.gz`` / ``node.zip`` -- version-free, publisher's extension."""
    return f"{NODE_PAYLOAD_STEM}{runtime_platform(token)['node_extension']}"


def _read_json_object(path: Path, repo_root: Path) -> dict[str, Any]:
    """*path* parsed as a JSON object, or a refusal naming it repository-relatively."""
    name = path.relative_to(repo_root).as_posix()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BuildArtifactsError(f"{name} is missing -- it is a committed pin, so restore it from git.") from None
    except (OSError, json.JSONDecodeError) as error:
        raise BuildArtifactsError(f"{name} is not readable JSON: {error}") from error
    if not isinstance(data, dict):
        raise BuildArtifactsError(f"{name} must hold a JSON object, not {type(data).__name__}.")
    return data


def read_runtime_pins(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """The committed pins file, proven complete for every platform, or a refusal.

    Checked whole, for all three tokens, before anything is fetched: a missing platform is a defect of
    the commit and fails on every host, not only on the one that builds it.
    """
    return check_runtime_pins(_read_json_object(repo_root / RUNTIME_PINS_FILE, repo_root))


def check_runtime_pins(pins: dict[str, Any]) -> dict[str, Any]:
    """*pins* proven complete, or a refusal naming the pins file and the key -- :func:`read_runtime_pins`' check.

    Also called by ``update-pins`` on what it minted, before it writes it.
    """
    name = RUNTIME_PINS_FILE.as_posix()
    for section in ("node", "python"):
        release = pins.get(section)
        if not isinstance(release, dict):
            raise BuildArtifactsError(f"{name} has no {section!r} object.")
        _require_exact_version(release.get("version"), f"{name}: {section}.version")
        platforms = cast("dict[str, Any]", release.get("platforms"))
        for token in _require_every_platform(platforms, f"{name}: {section}.platforms"):
            entry = platforms[token]
            digest = entry.get("sha256") if isinstance(entry, dict) else None
            _require_digest(digest, f"{name}: {section}.platforms.{token}.sha256")
    build_tag = pins["python"].get("build_tag")
    if not _is_exact(_BUILD_TAG, build_tag):
        raise BuildArtifactsError(
            f"{name}: python.build_tag must be the python-build-standalone release tag, eight digits, "
            f"not {build_tag!r}."
        )
    elkjs = pins.get(ELKJS_PACKAGE)
    if not isinstance(elkjs, dict):
        raise BuildArtifactsError(f"{name} has no {ELKJS_PACKAGE!r} object.")
    _require_exact_version(elkjs.get("version"), f"{name}: {ELKJS_PACKAGE}.version")
    _require_digest(elkjs.get("sha256"), f"{name}: {ELKJS_PACKAGE}.sha256")
    _check_extension_pins(pins.get("extensions"), name)
    _refuse_the_retired_key(pins, name)
    return pins


def _check_extension_pins(extensions: object, name: str) -> None:
    """The ``extensions`` list: one entry per companion, in the pack's order, pinned for every token.

    Each entry names the extension, one exact version, and per platform the build it takes
    (:data:`UNIVERSAL_TARGET` or that platform's own ``vscode_target``, so no platform gets another's
    native build) with its SHA-256.
    """
    if not isinstance(extensions, list) or not extensions:
        raise BuildArtifactsError(f"{name} has no 'extensions' list naming the companion extensions.")
    seen: set[str] = set()
    for index, entry in enumerate(extensions):
        where = f"{name}: extensions[{index}]"
        ident = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(ident, str) or not _EXTENSION_ID.fullmatch(ident):
            raise BuildArtifactsError(f"{where}.id must be a lowercase publisher.name identifier, not {ident!r}.")
        if ident in seen:
            raise BuildArtifactsError(f"{where} pins {ident} a second time.")
        seen.add(ident)
        _require_exact_version(entry.get("version"), f"{where} ({ident}).version")
        platforms = entry.get("platforms")
        for token in _require_every_platform(platforms, f"{where} ({ident}).platforms"):
            build = platforms[token]
            target = build.get("target") if isinstance(build, dict) else None
            allowed = (UNIVERSAL_TARGET, RUNTIME_PLATFORMS[token]["vscode_target"])
            if target not in allowed:
                raise BuildArtifactsError(
                    f"{where} ({ident}).platforms.{token}.target must be one of {', '.join(allowed)}, not {target!r}."
                )
            _require_digest(build.get("sha256"), f"{where} ({ident}).platforms.{token}.sha256")


#: A retired pins key, refused by name, never ignored: the generator's wheel is built from source.
RETIRED_RUNTIME_PINS_KEY = "bundled"


def _refuse_the_retired_key(pins: Mapping[str, object], name: str) -> None:
    """Refuse a pins object that still carries :data:`RETIRED_RUNTIME_PINS_KEY`, naming the key."""
    if RETIRED_RUNTIME_PINS_KEY in pins:
        raise BuildArtifactsError(
            f"{name} carries {RETIRED_RUNTIME_PINS_KEY!r}, which is retired: the specimen generator's wheel is "
            "built from packages/specimens/ by `python scripts/dev.py artifacts`, so remove the key."
        )
    return None


class ExtensionPin(NamedTuple):
    """One companion extension as the pins name it for one platform: a tuple, so it still unpacks positionally."""

    id: str
    version: str
    target: str
    sha256: str


def extension_pins(pins: dict[str, Any], token: str) -> list[ExtensionPin]:
    """``(id, version, target, sha256)`` of each companion extension for *token*, in the pins' order."""
    runtime_platform(token)
    return [
        ExtensionPin(
            entry["id"], entry["version"], entry["platforms"][token]["target"], entry["platforms"][token]["sha256"]
        )
        for entry in pins["extensions"]
    ]


def extension_payload_filename(ident: str) -> str:
    """``<publisher>.<name>.vsix`` -- no version and no target platform in the name."""
    return f"{ident}.vsix"


def extension_download_url(ident: str, version: str, target: str) -> str:
    """The Marketplace URL of one build: ``?targetPlatform=`` picks a platform build, its absence the universal one."""
    publisher, name = ident.split(".", 1)
    url = f"{MARKETPLACE_GALLERY_URL}/publishers/{publisher}/vsextensions/{name}/{version}/vspackage"
    if target != UNIVERSAL_TARGET:
        url += "?" + urllib.parse.urlencode({"targetPlatform": target})
    return url


def decode_marketplace_package(path: Path) -> Path:
    """Gunzip the Marketplace's body in place, so what is hashed and stored is the ``.vsix`` itself.

    The ``vspackage`` endpoint answers gzip-encoded even under ``Accept-Encoding: identity``, and
    :mod:`urllib` does not decode it. The gzip magic tells it from a zip; anything else is left as
    it came, for the pinned digest to refuse.
    """
    with path.open("rb") as handle:
        magic = handle.read(2)
    if magic == b"\x1f\x8b":
        path.write_bytes(gzip.decompress(path.read_bytes()))
    return path


def node_pin(pins: dict[str, Any], token: str) -> tuple[str, str]:
    """``(version, sha256)`` of the Node payload for *token*, from :func:`read_runtime_pins`' result."""
    runtime_platform(token)
    node = pins["node"]
    return node["version"], node["platforms"][token]["sha256"]


def python_pin(pins: dict[str, Any], token: str) -> tuple[str, str, str]:
    """``(version, build tag, sha256)`` of the CPython payload for *token*.

    One CPython version is rebuilt under many python-build-standalone tags, so the pin is the pair.
    """
    runtime_platform(token)
    python = pins["python"]
    return python["version"], python["build_tag"], python["platforms"][token]["sha256"]


def python_vendor_filename(version: str, build_tag: str, token: str) -> str:
    """The release's own asset name: ``cpython-<version>+<tag>-<triple>-install_only.tar.gz``."""
    return f"cpython-{version}+{build_tag}-{runtime_platform(token)['python_triple']}-install_only.tar.gz"


def python_download_url(version: str, build_tag: str, token: str) -> str:
    """The URL the release serves :func:`python_vendor_filename` at, its ``+`` percent-encoded."""
    filename = urllib.parse.quote(python_vendor_filename(version, build_tag, token))
    return f"{PYTHON_RELEASE_URL}/{build_tag}/{filename}"


def python_executable_in(tree: Path, token: str) -> Path:
    """The interpreter inside an unpacked CPython *tree*: ``bin/python3``, or ``python.exe`` at its root on Windows."""
    return tree.joinpath(*runtime_platform(token)["python_executable"].split("/"))


def runtime_python(dist_root: Path, token: str) -> Path:
    """``dist/runtime/python/bin/python3`` -- ``python.exe`` at the tree's root on Windows."""
    return python_executable_in(dist_root / RUNTIME_DIRNAME / RUNTIME_PYTHON_DIRNAME, token)


def _fetch_pinned(
    fetch: Fetcher,
    url: str,
    destination: Path,
    *,
    pinned: str,
    described: str,
    runtime: Path,
    decode: Callable[[Path], Path] | None = None,
) -> Path:
    """Fetch *url* to *destination* and answer it when its SHA-256 is *pinned*; otherwise a refusal naming *described*.

    *decode*, when given, turns the body into the file that is hashed and kept. *runtime* is the live
    directory the refusal promises is unchanged.
    """
    fetch(url, destination)
    received = sha256_file(destination if decode is None else decode(destination))
    if received != pinned:
        raise BuildArtifactsError(
            f"{described} from {url} has SHA-256 {received}, but {RUNTIME_PINS_FILE.as_posix()} pins {pinned} "
            f"-- nothing was staged and {runtime} is unchanged."
        )
    return destination


def require_runtime_python(repo_root: Path = REPO_ROOT, token: str | None = None) -> Path:
    """The carried interpreter ``runtime`` unpacked, or a refusal naming the stage to run.

    ``dev.py wheelhouse`` resolves the closure on it, never on the build host's interpreter.
    """
    token = workstation_platform_token() if token is None else token
    interpreter = runtime_python(repo_root / DIST_DIRNAME, token)
    if not interpreter.is_file():
        raise BuildArtifactsError(
            f"{interpreter} is missing -- the wheelhouse is downloaded for the Python the workstation "
            "archive carries, so run `python scripts/dev.py runtime` first."
        )
    return interpreter


def unpack_python_payload(archive: Path, destination: Path) -> Path:
    """Unpack the CPython ``install_only`` tarball into *destination*, its ``python/`` stripped.

    The build-time twin of the installer's unpack, version-free for the same reason. Every member
    must sit under :data:`PYTHON_ARCHIVE_ROOT`; a hard link's target is rewritten with the same strip,
    and the rest is :mod:`tarfile`'s ``data`` filter. Delegated to the standard library on purpose,
    so this side is an oracle independent of ``install.py``'s hand-written unpacker (which cannot
    delegate: ``--python`` may name an interpreter without the filter). Without the filter this call
    raises rather than unpack unfiltered.
    """
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive, "r:gz") as bundle:
            members = []
            for member in bundle.getmembers():
                parts = [part for part in member.name.split("/") if part not in ("", ".")]
                if not parts or parts[0] != PYTHON_ARCHIVE_ROOT:
                    raise BuildArtifactsError(
                        f"{archive.name} holds {member.name!r} outside its one leading "
                        f"{PYTHON_ARCHIVE_ROOT}/ directory, so it was not unpacked."
                    )
                if len(parts) == 1:
                    continue
                member.name = "/".join(parts[1:])
                if member.islnk():
                    member.linkname = "/".join(part for part in member.linkname.split("/")[1:] if part)
                members.append(member)
            bundle.extractall(destination, members=members, filter="data")
    except (OSError, tarfile.TarError) as error:
        raise BuildArtifactsError(f"{archive.name} could not be unpacked into {destination}: {error}") from error
    return destination


class _BodyCutOff(Exception):
    """A body short of the ``Content-Length`` it declares -- raised in :func:`_download`, retried as transport."""


def _is_transport_failure(error: BaseException) -> bool:
    """Whether *error* failed the transport, which :func:`_retry_transport` retries, rather than the content.

    Retried: a :class:`urllib.error.URLError` that is not an ``HTTPError``; any other :class:`OSError`
    (a connection reset, a timeout); an :class:`http.client.HTTPException` (``IncompleteRead``); the
    ``Content-Length`` cut-off; an ``HTTPError`` with a 5xx code or 429. Never retried: any other
    ``HTTPError`` (a wrong pin URL's 404) and a certificate that fails verification, bare or as a
    ``URLError``'s ``reason``. ``HTTPError`` is asked first because it is itself a ``URLError``.

    What this does not reach: a local write error (a full disk) is an ``OSError`` and is retried like
    a dropped connection, then refused with its own error.
    """
    if isinstance(error, urllib.error.HTTPError):
        return 500 <= error.code < 600 or error.code == 429
    if isinstance(error, ssl.SSLCertVerificationError):
        return False
    if isinstance(error, urllib.error.URLError):
        return not isinstance(error.reason, ssl.SSLCertVerificationError)
    return isinstance(error, (OSError, http.client.HTTPException, _BodyCutOff))


_Attempted = TypeVar("_Attempted")


def _retry_transport(operation: Callable[[], _Attempted], describe: str) -> _Attempted:
    """Answer *operation*'s result, retrying a transport failure over :data:`DOWNLOAD_RETRY_WAITS`.

    A failure that is not transport, or the last attempt's, is the refusal ``<describe>: <error> (<N>
    attempt[s])``. Any exception outside the three classified families propagates unchanged.
    """
    waits = DOWNLOAD_RETRY_WAITS
    attempts = 0
    while True:
        attempts += 1
        try:
            return operation()
        except (OSError, http.client.HTTPException, _BodyCutOff) as error:
            if attempts > len(waits) or not _is_transport_failure(error):
                counted = "1 attempt" if attempts == 1 else f"{attempts} attempts"
                raise BuildArtifactsError(f"{describe}: {error} ({counted})") from error
            if isinstance(error, urllib.error.HTTPError):
                error.close()  # a retried 5xx/429 holds its response open; release it before the wait
            time.sleep(waits[attempts - 1])


def _download(url: str, destination: Path) -> None:
    """Stream *url* into *destination*; a transport failure, or a body cut off part way, is retried, then refused.

    A chunked body cut off raises ``IncompleteRead``; one with a ``Content-Length`` raises nothing on
    3.11, so the bytes written are compared with the declared length. *destination* is opened once and
    truncated by every attempt, so a retry leaves only a whole body; a refused download may leave it
    partial (every caller writes into a directory it discards). Each attempt flushes before counting,
    so a held-back write error belongs to it; a failure to close afterwards is refused without an
    attempt count.
    """
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        sink = destination.open("wb")
    except OSError as error:
        raise BuildArtifactsError(f"could not download {url}: {destination} cannot be written: {error}") from error

    def attempt() -> None:
        sink.seek(0)
        sink.truncate()
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            shutil.copyfileobj(response, sink, 1024 * 1024)
            declared = response.headers.get("Content-Length")
        sink.flush()
        written = sink.tell()
        if declared is not None and declared.strip().isdigit() and int(declared) != written:
            raise _BodyCutOff(f"the body was cut off, {written} of the {declared.strip()} bytes it declares arrived")

    try:
        _retry_transport(attempt, f"could not download {url}")
    except BaseException:
        with contextlib.suppress(OSError):
            sink.close()  # the refusal already raised is the one to report
        raise
    try:
        sink.close()
    except OSError as error:
        raise BuildArtifactsError(f"could not download {url}: {destination} could not be closed: {error}") from error


def _is_root_licence(name: str) -> bool:
    """``<leading directory>/LICENSE`` -- nodejs.org's licence file, one level inside each of its archives."""
    parts = [part for part in name.split("/") if part]
    return len(parts) == 2 and parts[1] == "LICENSE"


def read_node_licence(payload: Path) -> str:
    """The text of the ``LICENSE`` directly inside nodejs.org's own archive file."""
    text = None
    try:
        if payload.name.endswith(".zip"):
            with zipfile.ZipFile(payload) as bundle:
                names = sorted(name for name in bundle.namelist() if _is_root_licence(name))
                if names:
                    text = bundle.read(names[0]).decode("utf-8", "replace")
        else:
            with tarfile.open(payload, "r:*") as bundle:
                for member in bundle:
                    if member.isfile() and _is_root_licence(member.name):
                        text = cast("IO[bytes]", bundle.extractfile(member)).read().decode("utf-8", "replace")
                        break
    except (OSError, zipfile.BadZipFile, tarfile.TarError) as error:
        raise BuildArtifactsError(f"{payload.name} could not be read for its licence: {error}") from error
    if text is None:
        raise BuildArtifactsError(
            f"{payload.name} holds no LICENSE directly inside its leading directory, so its notice cannot be written."
        )
    return text


def read_python_licence(tree: Path, version: str, token: str) -> str:
    """The text of the unpacked CPython tree's own ``LICENSE.txt``, where :data:`RUNTIME_PLATFORMS` says it sits."""
    relative = runtime_platform(token)["python_licence"].format(minor=major_minor(version))
    try:
        return tree.joinpath(*relative.split("/")).read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise BuildArtifactsError(
            f"the CPython tree holds no readable {relative} ({error}), so its notice cannot be written."
        ) from error


#: Where ``vsce`` puts an extension's own ``package.json`` inside a ``.vsix``, and the package
#: descriptor whose ``<License>`` names the licence file.
VSIX_PACKAGE_MANIFEST = "extension/package.json"
VSIX_PACKAGE_DESCRIPTOR = "extension.vsixmanifest"
_VSIX_LICENSE_ASSET = re.compile(r"<License>\s*([^<]+?)\s*</License>")
_VSIX_LICENSE_FILE = re.compile(r"extension/licen[cs]e[^/]*", re.IGNORECASE)


def read_vsix_notice(package: Path) -> dict[str, str]:
    """What a ``.vsix`` declares about itself: ``version``, ``licence``, and the licence ``text`` and its ``source``.

    The licence is the ``license`` field of the extension's own ``package.json``; the text is the
    member its ``extension.vsixmanifest`` names as ``<License>``, else the one ``LICENSE*`` file at
    ``extension/``'s root. Nothing is transcribed, so a relicensing changes the answer.
    """
    try:
        with zipfile.ZipFile(package) as bundle:
            names = set(bundle.namelist())
            manifest = json.loads(bundle.read(VSIX_PACKAGE_MANIFEST).decode("utf-8"))
            descriptor = (
                bundle.read(VSIX_PACKAGE_DESCRIPTOR).decode("utf-8", "replace")
                if VSIX_PACKAGE_DESCRIPTOR in names
                else ""
            )
            named = _VSIX_LICENSE_ASSET.search(descriptor)
            if named and named.group(1) in names:
                source = named.group(1)
            else:
                source = next(iter(sorted(name for name in names if _VSIX_LICENSE_FILE.fullmatch(name))), "")
            text = bundle.read(source).decode("utf-8", "replace") if source else ""
    except (OSError, KeyError, zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise BuildArtifactsError(
            f"{package.name} is not a readable .vsix ({error}), so its notice cannot be written."
        ) from error
    manifest = manifest if isinstance(manifest, dict) else {}
    declared = manifest.get("license")
    return {
        "version": str(manifest.get("version") or ""),
        "licence": declared if isinstance(declared, str) and declared else "not declared",
        "text": text,
        "source": source,
    }


def _fenced(text: str) -> list[str]:
    """*text* as a fenced block whose fence no run of backticks inside it can close."""
    body = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    longest = max((len(run) for run in re.findall(r"`+", body)), default=0)
    fence = "`" * max(3, longest + 1)
    return [f"{fence}text", *body.split("\n"), fence]


@dataclass(frozen=True, kw_only=True)
class RuntimeVersions:
    """The pinned versions a runtime payload's notices and record both describe."""

    node_version: str
    python_version: str
    python_build_tag: str


def render_third_party_notices(
    *,
    versions: RuntimeVersions,
    node_licence: str,
    python_licence: str,
    extensions: Sequence[tuple[str, str, str, dict[str, str]]],
    elkjs: dict[str, str],
) -> str:
    """``THIRD-PARTY-NOTICES.md``: every payload with the licence its publisher declares, and the text it ships.

    Generated from what travels with the payloads (and *elkjs*, :func:`read_elkjs_notice` of the
    wheel's payload), so nothing is a transcription that could outlive a relicensing. Deterministic.
    It does not judge compatibility between the licences.
    """
    lines = [
        "# Third-party notices",
        "",
        "This archive carries software that SWCraft did not write, beside it and inside the `swcraft-tools`",
        "wheel it installs. Each part is listed here with the licence its publisher declares for it and,",
        "where the part ships one, its licence text as published. Nothing here says whether those licences",
        "suit your use.",
        "",
        f"## Node.js {versions.node_version}",
        "",
        "The `runtime/node.*` file, as nodejs.org publishes it. Its licence text, from the `LICENSE` file",
        "inside it:",
        "",
        *_fenced(node_licence),
        "",
        f"## Python {versions.python_version}",
        "",
        "The `runtime/python.tar.gz` file, as the python-build-standalone project publishes it (release",
        f"{versions.python_build_tag}). Its licence text, from the `LICENSE.txt` file inside it:",
        "",
        *_fenced(python_licence),
        "",
        f"## elkjs {elkjs['version']}",
        "",
        "The layout engine the diagram generator runs, as the npm registry publishes it. It is not a file",
        "beside this notice: five of its files ride inside the `swcraft-tools` wheel, under",
        "`swcraft_tools/writer/diagrams/elkjs/`, so every installation of that wheel carries it.",
        "",
        f"Declared licence: {elkjs['licence']}",
        "",
        f"SWCraft distributes it under {ELKJS_DISTRIBUTED_LICENCE}. Its licence text, from the `LICENSE.md` file",
        "inside it:",
        "",
        *_fenced(elkjs["text"]),
        "",
        "## Visual Studio Code extensions",
    ]
    for ident, _pinned_version, target, notice in extensions:
        build = "the build for every platform" if target == UNIVERSAL_TARGET else f"its {target} build"
        lines += [
            "",
            f"### `{ident}` {notice['version']}",
            "",
            f"The `extensions/{extension_payload_filename(ident)}` file, as the Visual Studio Marketplace",
            f"publishes it: {build}.",
            "",
            f"Declared licence: {notice['licence']}",
            "",
        ]
        if notice["text"]:
            lines += [f"Its licence text, from `{notice['source']}` inside it:", "", *_fenced(notice["text"])]
        else:
            lines.append("The package carries no licence file.")
    return "\n".join(lines) + "\n"


def runtime_record(
    *,
    versions: RuntimeVersions,
    elkjs_version: str,
    python_platform_tag: str,
    token: str,
    extensions: Sequence[dict[str, str]] = (),
    now: datetime | None = None,
) -> dict[str, Any]:
    """What :data:`RUNTIME_RECORD_FILENAME` records -- :func:`wheelhouse_platform`'s pattern.

    ``python_platform_tag`` is what the carried interpreter reports (it differs from the host's
    ``platform_tag`` on macOS), read by :func:`runtime_interpreter_stamp`. ``extensions`` is each
    companion carried, as ``{id, version, target}``, compared with the pins. ``elkjs_version`` is the
    payload staged for the wheel, recorded because the notices beside the record describe it.
    ``python_triple``, ``platform_tag`` and ``created_at`` are a build log that no check reads.
    """
    return {
        "node_version": versions.node_version,
        "elkjs_version": elkjs_version,
        "python_version": versions.python_version,
        "python_build_tag": versions.python_build_tag,
        "python_triple": runtime_platform(token)["python_triple"],
        "python_platform_tag": python_platform_tag,
        "extensions": [dict(entry) for entry in extensions],
        "platform_tag": sysconfig.get_platform(),
        "platform_token": token,
        "created_at": utc_timestamp(now or datetime.now(UTC)),
    }


def build_runtime_payload(
    repo_root: Path = REPO_ROOT,
    *,
    token: str | None = None,
    fetch: Fetcher = _download,
    probe: Callable[[Path], dict[str, str]] = probe_interpreter,
    now: datetime | None = None,
) -> Path:
    """Populate ``dist/runtime/`` with the pinned Node.js, CPython and extension payloads; returns it.

    The only place in this module that fetches a payload, which is why it is a network stage of its
    own (``runtime``) and :func:`build_workstation_archive` downloads nothing. Every version and digest
    comes from :data:`RUNTIME_PINS_FILE`, checked whole before the first byte is fetched; nothing
    committed is written, and no process is started but the carried interpreter's probe.

    * Node -- nodejs.org's archive file, stored byte for byte as :func:`node_payload_filename`, refused
      unless its SHA-256 is the digest transcribed from the release's ``SHASUMS256.txt``.
    * CPython -- python-build-standalone's ``install_only`` tarball, stored byte for byte and refused
      unless its SHA-256 is the digest from the release's ``SHA256SUMS``; also unpacked into
      :data:`RUNTIME_PYTHON_DIRNAME` and asked what it is: another version is refused, and the platform
      tag it reports is recorded for the wheelhouse check.
    * The companion extensions -- each ``.vsix`` the pins name for *token*, from the Marketplace,
      gunzipped and refused unless its SHA-256 is the pinned one. That digest is this project's own
      record of what ``update-pins`` fetched: the Marketplace publishes none, so there is no
      independent oracle behind it.
    * elkjs -- :func:`install_elkjs_payload`, first, staged as ``swcraft-tools`` package data outside
      ``dist/runtime/``; only its notice and version land here.
    * :data:`THIRD_PARTY_NOTICES_FILENAME` and :data:`RUNTIME_RECORD_FILENAME`.

    Everything is assembled in ``dist/runtime.new/`` and swapped in whole
    (:func:`swap_in_staged_directory`), so a dropped connection or a refused digest leaves the
    previous payload as it was.

    What this does not reach: Node.js and the extensions are run only where their platform runs them.
    """
    dist_root = repo_root / DIST_DIRNAME
    token = workstation_platform_token() if token is None else token
    runtime_platform(token)
    pins = read_runtime_pins(repo_root)
    node_version, node_sha256 = node_pin(pins, token)
    python_version, python_build_tag, python_sha256 = python_pin(pins, token)
    versions = RuntimeVersions(
        node_version=node_version, python_version=python_version, python_build_tag=python_build_tag
    )
    runtime = dist_root / RUNTIME_DIRNAME
    # Staged first: the notices below read the payload, and a refusal comes before any staging.
    elkjs_notice = read_elkjs_notice(install_elkjs_payload(repo_root, fetch=fetch))

    staging = dist_root / f"{RUNTIME_DIRNAME}.new"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        node_payload = _fetch_pinned(
            fetch,
            node_download_url(node_version, token),
            staging / node_payload_filename(token),
            pinned=node_sha256,
            described=node_vendor_filename(node_version, token),
            runtime=runtime,
        )

        python_payload = _fetch_pinned(
            fetch,
            python_download_url(python_version, python_build_tag, token),
            staging / PYTHON_PAYLOAD_FILENAME,
            pinned=python_sha256,
            described=python_vendor_filename(python_version, python_build_tag, token),
            runtime=runtime,
        )
        unpacked = unpack_python_payload(python_payload, staging / RUNTIME_PYTHON_DIRNAME)
        interpreter = python_executable_in(unpacked, token)
        reported = probe(interpreter)
        if reported["python_version"] != python_version:
            raise BuildArtifactsError(
                f"the interpreter in {python_vendor_filename(python_version, python_build_tag, token)} reports "
                f"Python {reported['python_version']}, but {RUNTIME_PINS_FILE.as_posix()} pins {python_version} "
                f"-- nothing was staged and {runtime} is unchanged."
            )

        extensions = []
        for pin in extension_pins(pins, token):
            package = _fetch_pinned(
                fetch,
                extension_download_url(pin.id, pin.version, pin.target),
                staging / extension_payload_filename(pin.id),
                pinned=pin.sha256,
                described=f"{pin.id} {pin.version} ({pin.target})",
                runtime=runtime,
                decode=decode_marketplace_package,
            )
            extensions.append((pin.id, pin.version, pin.target, read_vsix_notice(package)))

        notices = render_third_party_notices(
            versions=versions,
            node_licence=read_node_licence(node_payload),
            python_licence=read_python_licence(unpacked, python_version, token),
            extensions=extensions,
            elkjs=elkjs_notice,
        )
        (staging / THIRD_PARTY_NOTICES_FILENAME).write_text(notices, encoding="utf-8", newline="\n")

        record = runtime_record(
            versions=versions,
            elkjs_version=elkjs_notice["version"],
            python_platform_tag=reported["platform_tag"],
            token=token,
            extensions=[
                {"id": ident, "version": version, "target": target} for ident, version, target, _ in extensions
            ],
            now=now,
        )
        (staging / RUNTIME_RECORD_FILENAME).write_text(
            json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    swap_in_staged_directory(staging, runtime, "runtime payload")
    return runtime


def read_runtime_record(runtime: Path) -> tuple[Path, dict[str, Any]]:
    """``(path, contents)`` of ``dist/runtime/RUNTIME.json``, or a refusal naming the stage to run.

    Each of those failures means the ``runtime`` stage never finished, and the message says so.
    """
    if not runtime.is_dir():
        raise BuildArtifactsError(
            f"{runtime} is missing -- the workstation archive carries the Node.js, Python and editor "
            "extension payloads, so run `python scripts/dev.py runtime` first."
        )
    record_path = runtime / RUNTIME_RECORD_FILENAME
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BuildArtifactsError(
            f"{record_path} is missing, so {runtime} was never populated. {_RUNTIME_RERUN}"
        ) from None
    except (OSError, json.JSONDecodeError) as error:
        raise BuildArtifactsError(f"{record_path} is not readable JSON: {error}. {_RUNTIME_RERUN}") from error
    if not isinstance(record, dict):
        raise BuildArtifactsError(f"{record_path} must hold a JSON object. {_RUNTIME_RERUN}")
    return record_path, record


def runtime_interpreter_stamp(runtime: Path) -> dict[str, str]:
    """The ``PLATFORM.json`` keys of the Python the archive carries, as ``RUNTIME.json`` records them.

    ``python_version`` is the pin's ``major.minor``; ``platform_tag`` is what the carried interpreter
    reported. A record naming no interpreter is refused, so the wheelhouse is never checked against nothing.
    """
    record_path, record = read_runtime_record(runtime)
    version = record.get("python_version")
    tag = record.get("python_platform_tag")
    if not isinstance(version, str) or not _EXACT_VERSION.fullmatch(version) or not isinstance(tag, str) or not tag:
        raise BuildArtifactsError(
            f"{record_path} records no Python the archive carries (python_version {version!r}, "
            f"python_platform_tag {tag!r}), so the wheelhouse cannot be checked against it. {_RUNTIME_RERUN}"
        )
    return {"python_version": major_minor(version), "platform_tag": tag}


def runtime_archive_members(repo_root: Path, dist_root: Path, token: str) -> list[tuple[str, Path]]:
    """``(archive path, source file)`` of the payloads ``runtime`` staged for *token*, or a refusal by name.

    Named, not listed: ``RUNTIME.json``, the Node file and :data:`PYTHON_PAYLOAD_FILENAME` under
    ``runtime/``, each pinned companion under ``extensions/``, and :data:`THIRD_PARTY_NOTICES_FILENAME`
    at the root -- never every file of ``dist/runtime/``, so a stray file cannot travel. Refused:

    * ``dist/runtime/`` absent, or ``RUNTIME.json`` missing or unreadable (:func:`read_runtime_record`);
    * ``RUNTIME.json``'s ``platform_token`` is not *token*;
    * its ``node_version``, ``python_version``, ``python_build_tag`` or ``elkjs_version`` (a record
      without one is stale) is not the committed pin, or its ``extensions`` are not exactly the pinned
      ids, versions and targets for *token*;
    * a named file is missing, or a Node, CPython or extension file's SHA-256 is not the committed one.

    What it does not reach: the notices are not opened; the elkjs payload itself is not compared here
    (it travels in the wheel, checked by :func:`require_elkjs_payload`); and ``platform_tag`` is not
    compared, because the payloads bind to the token, not to the build host's interpreter.
    """
    runtime = dist_root / RUNTIME_DIRNAME
    record_path, record = read_runtime_record(runtime)

    recorded_token = record.get("platform_token")
    if recorded_token != token:
        raise BuildArtifactsError(
            f"{runtime} was populated for {recorded_token!r}, and this archive is for {token!r}: its Node.js, "
            f"Python payloads would not run there. {_RUNTIME_RERUN}"
        )
    pins = read_runtime_pins(repo_root)
    node_version, node_sha256 = node_pin(pins, token)
    python_version, python_build_tag, python_sha256 = python_pin(pins, token)
    pinned = {
        "node_version": node_version,
        "python_version": python_version,
        "python_build_tag": python_build_tag,
        "elkjs_version": elkjs_pin(pins)[0],
    }
    stale = [
        f"{key} is {record.get(key)!r} and the committed pin is {value!r}"
        for key, value in pinned.items()
        if record.get(key) != value
    ]
    if stale:
        raise BuildArtifactsError(f"{runtime} is stale ({'; '.join(stale)}). {_RUNTIME_RERUN}")
    companions = extension_pins(pins, token)
    expected = [{"id": ident, "version": version, "target": target} for ident, version, target, _ in companions]
    if record.get("extensions") != expected:
        named = ", ".join(f"{entry['id']} {entry['version']} ({entry['target']})" for entry in expected)
        raise BuildArtifactsError(
            f"{runtime} is stale: it records the companion extensions {record.get('extensions')!r}, and the "
            f"committed pins name {named} for {token}. {_RUNTIME_RERUN}"
        )

    node_payload = runtime / node_payload_filename(token)
    python_payload = runtime / PYTHON_PAYLOAD_FILENAME
    packages = [(runtime / extension_payload_filename(ident), sha256) for ident, _, _, sha256 in companions]
    notices = runtime / THIRD_PARTY_NOTICES_FILENAME
    missing = [
        path.name
        for path in (node_payload, python_payload, *(package for package, _ in packages), notices)
        if not path.is_file()
    ]
    if missing:
        raise BuildArtifactsError(f"{runtime} holds no {' and no '.join(missing)}. {_RUNTIME_RERUN}")
    for payload, pinned_sha256 in ((node_payload, node_sha256), (python_payload, python_sha256), *packages):
        received = sha256_file(payload)
        if received != pinned_sha256:
            raise BuildArtifactsError(
                f"{payload} has SHA-256 {received}, but {RUNTIME_PINS_FILE.as_posix()} pins {pinned_sha256} for "
                f"{token}: the file changed after `runtime` verified it. {_RUNTIME_RERUN}"
            )
    return [
        *((f"{WORKSTATION_RUNTIME_DIRNAME}/{path.name}", path) for path in (record_path, node_payload, python_payload)),
        *((f"{WORKSTATION_EXTENSIONS_DIRNAME}/{package.name}", package) for package, _ in packages),
        (THIRD_PARTY_NOTICES_FILENAME, notices),
    ]


# ---------------------------------------------------------------------------
# The elkjs payload: `dev.py install` and `dev.py runtime` stage it
# ---------------------------------------------------------------------------

#: The npm package the diagram generator lays its graphs out with, and its pins key.
ELKJS_PACKAGE = "elkjs"

#: The npm registry: ``<this>/elkjs/<version>`` answers the version's metadata, and
#: ``<this>/elkjs/-/elkjs-<version>.tgz`` serves its tarball.
NPM_REGISTRY_URL = "https://registry.npmjs.org"

#: The one leading directory of every npm tarball.
NPM_TARBALL_ROOT = "package"

#: The files of the pinned tarball the layout needs: the entry point, the two files it requires, the
#: licence text and the manifest declaring it. ``main.js``'s ``require('web-worker')`` is guarded and
#: falls back to the bundled worker, so no dependency is needed. Sorted, as a tree walk lists them.
ELKJS_PAYLOAD_FILES = ("LICENSE.md", "lib/elk-api.js", "lib/elk-worker.min.js", "lib/main.js", "package.json")

#: Where the payload lives: package data of ``swcraft-tools``, so the generator finds it beside its
#: own module, editable installs included. A gitignored build product, rewritten whole.
PACKAGE_ELKJS_DIRNAME = ELKJS_PACKAGE
PACKAGE_ELKJS_DIR = PACKAGES_DIR / "tools" / "src" / "swcraft_tools" / "writer" / "diagrams" / PACKAGE_ELKJS_DIRNAME

#: The rewrite's two sidecars (the staged tree and the one renamed aside by
#: :func:`swap_in_staged_directory`), excluded from the built archives and the source fingerprint.
PACKAGE_ELKJS_STAGING_DIRNAME = f"{PACKAGE_ELKJS_DIRNAME}.incoming"
PACKAGE_ELKJS_SUPERSEDED_DIRNAME = f"{PACKAGE_ELKJS_DIRNAME}.previous"

#: The licence SWCraft distributes elkjs under: of the declared ``EPL-2.0 OR GPL-3.0-or-later`` the
#: package ships the EPL-2.0 text. A package that stops offering it is refused, not relabelled.
ELKJS_DISTRIBUTED_LICENCE = "EPL-2.0"

#: The one sentence every refusal about the staged payload ends with.
_ELKJS_RERUN = "Stage it with `python scripts/dev.py install` (or `runtime`)."


def elkjs_tarball_filename(version: str) -> str:
    """The registry's own file name for *version*: ``elkjs-<version>.tgz``."""
    return f"{ELKJS_PACKAGE}-{version}.tgz"


def elkjs_tarball_url(version: str) -> str:
    """The URL the npm registry serves :func:`elkjs_tarball_filename` at."""
    return f"{NPM_REGISTRY_URL}/{ELKJS_PACKAGE}/-/{elkjs_tarball_filename(version)}"


def elkjs_metadata_url(version: str) -> str:
    """The URL of the registry's metadata for *version*, which names the tarball and its ``integrity``."""
    return f"{NPM_REGISTRY_URL}/{ELKJS_PACKAGE}/{version}"


def elkjs_pin(pins: dict[str, Any]) -> tuple[str, str]:
    """``(version, sha256)`` of the elkjs tarball, from :func:`read_runtime_pins`' result -- one for every platform."""
    elkjs = pins[ELKJS_PACKAGE]
    return elkjs["version"], elkjs["sha256"]


def unpack_elkjs_payload(tarball: Path, destination: Path) -> Path:
    """Write exactly :data:`ELKJS_PAYLOAD_FILES` out of the npm *tarball* into *destination*; returns it.

    Each file is read by name and written as bytes, so no other name, link or mode of the tarball
    reaches the tree. A named file that is absent or not a regular file is refused by name.
    """
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(tarball, "r:gz") as bundle:
            members = {member.name: member for member in bundle.getmembers()}
            for relative in ELKJS_PAYLOAD_FILES:
                member = members.get(f"{NPM_TARBALL_ROOT}/{relative}")
                if member is None or not member.isfile():
                    raise BuildArtifactsError(
                        f"{tarball.name} holds no regular file {NPM_TARBALL_ROOT}/{relative}, "
                        "which the diagram layout needs."
                    )
                target = destination.joinpath(*relative.split("/"))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(cast("IO[bytes]", bundle.extractfile(member)).read())
    except (OSError, tarfile.TarError) as error:
        raise BuildArtifactsError(f"{tarball.name} could not be unpacked into {destination}: {error}") from error
    return destination


def _staged_elkjs_version(tree: Path) -> object:
    """The ``version`` the staged tree's ``package.json`` declares, or ``None`` when it cannot be read."""
    try:
        manifest = json.loads((tree / "package.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return manifest.get("version") if isinstance(manifest, dict) else None


def install_elkjs_payload(repo_root: Path = REPO_ROOT, *, fetch: Fetcher = _download) -> Path:
    """Fetch the pinned elkjs tarball and stage its five files as package data; returns :data:`PACKAGE_ELKJS_DIR`.

    Uses the network; called only by ``dev.py install`` and ``dev.py runtime``, so ``artifacts`` stays
    offline (:func:`require_elkjs_payload`). The tarball is refused unless its SHA-256 is the
    committed one, the staged ``package.json`` must declare the pinned version, and the tree is
    swapped in whole, so a refusal leaves the previous payload. It fetches on every call: a tree that
    looks current is not proven to be the pinned bytes.
    """
    pins = read_runtime_pins(repo_root)
    version, sha256 = elkjs_pin(pins)
    live = repo_root / PACKAGE_ELKJS_DIR
    staging = live.with_name(PACKAGE_ELKJS_STAGING_DIRNAME)
    shutil.rmtree(staging, ignore_errors=True)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
            tarball = _fetch_pinned(
                fetch,
                elkjs_tarball_url(version),
                Path(scratch) / elkjs_tarball_filename(version),
                pinned=sha256,
                described=elkjs_tarball_filename(version),
                runtime=live,
            )
            unpack_elkjs_payload(tarball, staging)
        declared = _staged_elkjs_version(staging)
        if declared != version:
            raise BuildArtifactsError(
                f"{elkjs_tarball_filename(version)} declares version {declared!r}, but {RUNTIME_PINS_FILE.as_posix()} "
                f"pins {version} -- nothing was staged and {live} is unchanged."
            )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    swap_in_staged_directory(staging, live, "elkjs payload")
    return live


def require_elkjs_payload(repo_root: Path = REPO_ROOT) -> Path:
    """The staged elkjs payload, proven to be exactly the five files at the pinned version, or a refusal by name.

    Asked by ``artifacts`` before it builds a wheel, which carries whatever sits there. What this does
    not reach: the bytes of the ``lib/`` files (the digest pins the tarball, which is not kept), so a
    hand-edited file at the right version passes; :func:`install_elkjs_payload` repairs that.
    """
    version, _ = elkjs_pin(read_runtime_pins(repo_root))
    tree = repo_root / PACKAGE_ELKJS_DIR
    if not tree.is_dir():
        raise BuildArtifactsError(
            f"{tree} is missing, so the swcraft-tools wheel would carry no layout engine. {_ELKJS_RERUN}"
        )
    present = sorted(path.relative_to(tree).as_posix() for path in tree.rglob("*") if path.is_file())
    if present != list(ELKJS_PAYLOAD_FILES):
        raise BuildArtifactsError(
            f"{tree} holds {', '.join(present) or 'no file'}, not exactly {', '.join(ELKJS_PAYLOAD_FILES)}. "
            f"{_ELKJS_RERUN}"
        )
    declared = _staged_elkjs_version(tree)
    if declared != version:
        raise BuildArtifactsError(
            f"{tree} holds elkjs {declared!r}, but {RUNTIME_PINS_FILE.as_posix()} pins {version}. {_ELKJS_RERUN}"
        )
    return tree


def read_elkjs_notice(tree: Path) -> dict[str, str]:
    """What the staged payload declares about itself: ``version``, the declared ``licence`` and the licence ``text``.

    Read out of the payload's own ``package.json`` and ``LICENSE.md``. A declaration that does not offer
    :data:`ELKJS_DISTRIBUTED_LICENCE` is refused, because the notice states that choice.
    """
    try:
        manifest = json.loads((tree / "package.json").read_text(encoding="utf-8"))
        text = (tree / "LICENSE.md").read_text(encoding="utf-8", errors="replace")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BuildArtifactsError(
            f"the elkjs payload at {tree} is not readable ({error}), so its notice cannot be written. {_ELKJS_RERUN}"
        ) from error
    manifest = manifest if isinstance(manifest, dict) else {}
    declared = manifest.get("license")
    alternatives = [part.strip() for part in declared.strip("()").split(" OR ")] if isinstance(declared, str) else []
    if ELKJS_DISTRIBUTED_LICENCE not in alternatives:
        raise BuildArtifactsError(
            f"the elkjs payload declares the licence {declared!r}, which does not offer {ELKJS_DISTRIBUTED_LICENCE}, "
            "the licence SWCraft distributes it under -- decide the notice before shipping it."
        )
    return {"version": str(manifest.get("version") or ""), "licence": cast("str", declared), "text": text}


# ---------------------------------------------------------------------------
# Minting the pins: `dev.py update-pins`
# ---------------------------------------------------------------------------

#: The pins file's ``description``; :func:`update_runtime_pins` writes the whole file, so a hand edit is undone.
RUNTIME_PINS_DESCRIPTION = (
    "Every build-time pin and digest of the workstation archive's runtime payloads, and of the elkjs payload "
    "the swcraft-tools wheel carries. scripts/build_artifacts.py reads "
    "this file and carries no digest or version of its own. "
    "`python scripts/dev.py update-pins` writes it: the Node.js, CPython and elkjs versions are the ones already "
    "here (edit them to bump). Each Node.js and CPython sha256 is transcribed from the publisher's own sums file "
    "(nodejs.org's SHASUMS256.txt, the python-build-standalone release's SHA256SUMS); the elkjs sha256 is "
    "computed from the npm registry's tarball once that tarball matches the sha512 integrity the registry "
    "publishes for the version. The companion "
    "extensions are the vscode_extension/package.json extensionPack, in its order, each at the newest "
    "release version the Visual Studio Marketplace publishes, with the build each platform takes; their "
    "sha256 is computed from the downloaded package, because the Marketplace publishes none."
)

#: The sums file each publisher puts beside a release.
NODE_SUMS_FILENAME = "SHASUMS256.txt"
PYTHON_SUMS_FILENAME = "SHA256SUMS"

#: The manifest whose ``extensionPack`` names the companions, and their order.
EXTENSION_PACK_MANIFEST = Path(VSCODE_PROJECT) / "package.json"

#: The version property that marks a Marketplace pre-release.
_PRE_RELEASE_PROPERTY = "Microsoft.VisualStudio.Code.PreRelease"

#: ``extensionquery``'s flags: ``IncludeVersions`` (``0x1``) and ``IncludeVersionProperties`` (``0x10``);
#: criterion ``7`` is an extension's ``publisher.name``.
_EXTENSION_QUERY_FLAGS = 0x1 | 0x10
_EXTENSION_NAME_CRITERION = 7

#: ``query(ids)`` -- the Marketplace's ``extensionquery`` answer for *ids*.
MarketplaceQuery = Callable[[Sequence[str]], dict[str, object]]


def query_marketplace(ids: Sequence[str]) -> dict[str, Any]:
    """``POST`` one ``extensionquery`` for *ids* (no account, no token) and answer its JSON."""
    body = {
        "filters": [
            {
                "criteria": [{"filterType": _EXTENSION_NAME_CRITERION, "value": ident} for ident in ids],
                "pageNumber": 1,
                "pageSize": max(len(ids), 1),
                "sortBy": 0,
                "sortOrder": 0,
            }
        ],
        "flags": _EXTENSION_QUERY_FLAGS,
    }
    request = urllib.request.Request(
        f"{MARKETPLACE_GALLERY_URL}/extensionquery",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Accept": "application/json;api-version=3.0-preview.1",
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        },
        method="POST",
    )

    # A cut-off answer (`IncompleteRead`) is retried as transport; a 200 whose body is not JSON is
    # content and refuses on the first attempt.
    def attempt() -> bytes:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            return response.read()

    endpoint = f"{MARKETPLACE_GALLERY_URL}/extensionquery"
    received = _retry_transport(attempt, f"could not query {endpoint}")
    try:
        answer = json.loads(received.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BuildArtifactsError(f"could not query {endpoint}: {error}") from error
    if not isinstance(answer, dict):
        raise BuildArtifactsError(f"{endpoint} answered something that is not an object.")
    return answer


def read_extension_pack(repo_root: Path = REPO_ROOT) -> list[str]:
    """The ``extensionPack`` of ``vscode_extension/package.json``, in its order -- the companions, and nothing else."""
    manifest = _read_json_object(repo_root / EXTENSION_PACK_MANIFEST, repo_root)
    pack = manifest.get("extensionPack")
    if (
        not isinstance(pack, list)
        or not pack
        or not all(isinstance(i, str) and _EXTENSION_ID.fullmatch(i) for i in pack)
    ):
        raise BuildArtifactsError(
            f"{EXTENSION_PACK_MANIFEST.as_posix()} declares no extensionPack of publisher.name identifiers, "
            "so there is no companion extension to pin."
        )
    return list(pack)


def published_digest(sums: str, filename: str, source: str) -> str:
    """The SHA-256 *sums* lists for *filename* -- one ``<digest>  <name>`` line -- or a refusal naming *source*."""
    for line in sums.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[1].lstrip("*") == filename and _SHA256_DIGEST.fullmatch(fields[0].lower()):
            return fields[0].lower()
    raise BuildArtifactsError(f"{source} lists no {filename}, so it cannot be pinned.")


def newest_release(extension: dict[str, Any], ident: str) -> tuple[str, frozenset[str]]:
    """The newest version the Marketplace publishes for *extension* as a **release**, and the targets published at it.

    Pre-releases are skipped: VS Code installs one only for a user who asked. Newest is decided by the
    version's numbers, never by the answer's order.
    """
    releases: dict[str, set[str]] = {}
    for entry in extension.get("versions") or []:
        if not isinstance(entry, dict):
            continue
        version = entry.get("version")
        if not isinstance(version, str) or not _EXACT_VERSION.fullmatch(version):
            continue
        properties = {
            item.get("key"): item.get("value") for item in entry.get("properties") or [] if isinstance(item, dict)
        }
        if str(properties.get(_PRE_RELEASE_PROPERTY, "")).lower() == "true":
            continue
        releases.setdefault(version, set()).add(entry.get("targetPlatform") or UNIVERSAL_TARGET)
    if not releases:
        raise BuildArtifactsError(f"the Visual Studio Marketplace publishes no release version of {ident}.")
    newest = max(releases, key=lambda version: tuple(int(part) for part in version.split(".")))
    return newest, frozenset(releases[newest])


def _published_extensions(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """``extensionquery``'s answer, keyed by lowercase ``publisher.name``."""
    try:
        extensions = answer["results"][0]["extensions"]
        return {
            f"{extension['publisher']['publisherName']}.{extension['extensionName']}".lower(): extension
            for extension in extensions
        }
    except (KeyError, IndexError, TypeError) as error:
        raise BuildArtifactsError(
            f"{MARKETPLACE_GALLERY_URL}/extensionquery answered in a shape this cannot read ({error!r})."
        ) from error


def elkjs_registry_digest(version: str, scratch: Path, fetch: Fetcher) -> str:
    """The SHA-256 of the elkjs *version* tarball, computed only once the registry's own sha512 vouches for it.

    The metadata's ``dist.tarball`` must be :func:`elkjs_tarball_url` (what ``install`` and ``runtime``
    fetch) and its ``dist.integrity`` a ``sha512-`` value the downloaded tarball must match.
    """
    metadata_url = elkjs_metadata_url(version)
    metadata_file = scratch / f"{ELKJS_PACKAGE}-{version}.json"
    fetch(metadata_url, metadata_file)
    try:
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        tarball_url = metadata["dist"]["tarball"]
        integrity = metadata["dist"]["integrity"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as error:
        raise BuildArtifactsError(
            f"{metadata_url} answered no readable dist.tarball and dist.integrity ({error!r})."
        ) from error
    expected_url = elkjs_tarball_url(version)
    if tarball_url != expected_url:
        raise BuildArtifactsError(
            f"{metadata_url} names the tarball {tarball_url!r}, not {expected_url}, which install and runtime fetch."
        )
    if not isinstance(integrity, str) or not integrity.startswith("sha512-"):
        raise BuildArtifactsError(f"{metadata_url} publishes no sha512 integrity for the tarball: {integrity!r}.")
    tarball = scratch / elkjs_tarball_filename(version)
    fetch(expected_url, tarball)
    received = "sha512-" + base64.b64encode(hashlib.sha512(tarball.read_bytes()).digest()).decode("ascii")
    if received != integrity:
        raise BuildArtifactsError(
            f"{elkjs_tarball_filename(version)} from {expected_url} has integrity {received}, but {metadata_url} "
            f"publishes {integrity} -- it cannot be pinned."
        )
    return sha256_file(tarball)


def update_runtime_pins(
    repo_root: Path = REPO_ROOT, *, query: MarketplaceQuery = query_marketplace, fetch: Fetcher = _download
) -> Path:
    """Rewrite :data:`RUNTIME_PINS_FILE` from the publishers; returns it.

    The one thing that mints a companion version, and not a ``verify`` stage: a gate that rewrote a
    committed file would dirty every checkout, so this is a maintainer's act whose output is a diff.

    * Node.js and CPython keep the committed versions (a bump edits them by hand); each platform's
      SHA-256 is transcribed from the publisher's own sums file.
    * elkjs keeps the committed version; npm publishes no SHA-256, so it is computed from the tarball,
      but only after the registry's sha512 ``integrity`` vouches for it (:func:`elkjs_registry_digest`).
    * The companion extensions are ``vscode_extension/package.json``'s ``extensionPack``, in order,
      each at its newest release (:func:`newest_release`). Each platform takes the build published for
      it when there is one, else the universal build: ``redhat.vscode-xml``'s platform build carries
      the native LemMinX binary, so it needs no Java and no download at first use. The SHA-256 is this
      project's own, since the Marketplace publishes none.

    The new file is checked with :func:`check_runtime_pins` before it is written; a refusal leaves the
    committed file untouched.
    """
    path = repo_root / RUNTIME_PINS_FILE
    name = RUNTIME_PINS_FILE.as_posix()
    committed = _read_json_object(path, repo_root)
    node = cast("dict[str, Any]", committed.get("node")) if isinstance(committed.get("node"), dict) else {}
    python = cast("dict[str, Any]", committed.get("python")) if isinstance(committed.get("python"), dict) else {}
    elkjs = (
        cast("dict[str, Any]", committed.get(ELKJS_PACKAGE)) if isinstance(committed.get(ELKJS_PACKAGE), dict) else {}
    )
    node_version, python_version, build_tag = node.get("version"), python.get("version"), python.get("build_tag")
    elkjs_version = elkjs.get("version")
    if not (
        _is_exact(_EXACT_VERSION, node_version)
        and _is_exact(_EXACT_VERSION, python_version)
        and _is_exact(_BUILD_TAG, build_tag)
        and _is_exact(_EXACT_VERSION, elkjs_version)
    ):
        raise BuildArtifactsError(
            f"{name} must name node.version, python.version, python.build_tag and elkjs.version before update-pins "
            f"can transcribe their digests (it names {node_version!r}, {python_version!r}, {build_tag!r} and "
            f"{elkjs_version!r}): edit them by hand."
        )
    # Refused before anything is fetched, as the stages' reader refuses it.
    _refuse_the_retired_key(committed, name)
    ids = read_extension_pack(repo_root)
    tokens = sorted(RUNTIME_PLATFORMS)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        scratch = Path(directory)
        node_sums_url = f"{NODE_DIST_URL}/v{node_version}/{NODE_SUMS_FILENAME}"
        fetch(node_sums_url, scratch / NODE_SUMS_FILENAME)
        node_sums = (scratch / NODE_SUMS_FILENAME).read_text(encoding="utf-8")
        python_sums_url = f"{PYTHON_RELEASE_URL}/{build_tag}/{PYTHON_SUMS_FILENAME}"
        fetch(python_sums_url, scratch / PYTHON_SUMS_FILENAME)
        python_sums = (scratch / PYTHON_SUMS_FILENAME).read_text(encoding="utf-8")
        elkjs_sha256 = elkjs_registry_digest(cast("str", elkjs_version), scratch, fetch)

        published = _published_extensions(query(ids))
        extensions = []
        for ident in ids:
            extension = published.get(ident)
            if extension is None:
                raise BuildArtifactsError(f"the Visual Studio Marketplace answered nothing for {ident}.")
            version, targets = newest_release(extension, ident)
            digests: dict[str, str] = {}
            platforms = {}
            for token in tokens:
                wanted = RUNTIME_PLATFORMS[token]["vscode_target"]
                target = wanted if wanted in targets else UNIVERSAL_TARGET if UNIVERSAL_TARGET in targets else None
                if target is None:
                    raise BuildArtifactsError(
                        f"{ident} {version} is published for {', '.join(sorted(targets))}: neither a {wanted} build "
                        f"nor a universal one, so the {token} archive has no build to carry."
                    )
                if target not in digests:
                    package = scratch / f"{ident}-{target}.vsix"
                    fetch(extension_download_url(ident, version, target), package)
                    digests[target] = sha256_file(decode_marketplace_package(package))
                platforms[token] = {"target": target, "sha256": digests[target]}
            extensions.append({"id": ident, "version": version, "platforms": platforms})

        pins = check_runtime_pins(
            {
                "description": RUNTIME_PINS_DESCRIPTION,
                "node": {
                    "version": node_version,
                    "platforms": {
                        token: {
                            "sha256": published_digest(
                                node_sums, node_vendor_filename(cast("str", node_version), token), node_sums_url
                            )
                        }
                        for token in tokens
                    },
                },
                "python": {
                    "version": python_version,
                    "build_tag": build_tag,
                    "platforms": {
                        token: {
                            "sha256": published_digest(
                                python_sums,
                                python_vendor_filename(cast("str", python_version), cast("str", build_tag), token),
                                python_sums_url,
                            )
                        }
                        for token in tokens
                    },
                },
                ELKJS_PACKAGE: {"version": elkjs_version, "sha256": elkjs_sha256},
                "extensions": extensions,
            }
        )
    path.write_text(json.dumps(pins, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path
