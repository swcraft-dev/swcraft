"""Tests for the builder's pinned third-party payloads: the runtime, the companion extensions, the pins' update, elkjs.

Each payload is built from the pins in ``runtime-pins.json`` through fakes of the network and the probes; the
download retry, the staged-directory swap and the notices travel with them.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import http.client
import inspect
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import sysconfig
import tarfile
import tomllib
import urllib.error
import urllib.parse
import zipfile
from pathlib import Path

import pytest
from build_artifacts_support import (
    ARCHIVE_TOKENS,
    ARTIFACTS,
    BASE,
    FIXTURE_ELKJS_LICENCE,
    FIXTURE_ELKJS_VERSION,
    FIXTURE_EXTENSIONS,
    FIXTURE_NODE_VERSION,
    FIXTURE_PYTHON_BUILD_TAG,
    FIXTURE_PYTHON_VERSION,
    NPM_LICENCE_DECOY,
    RUNTIME,
    VERSION,
    fixture_elkjs_body,
    fixture_node_body,
    fixture_python_body,
    fixture_target,
    fixture_vsix_body,
    stage_fixture_elkjs_payload,
    write_pin_files,
    write_runtime_pins,
)
from repo_paths import REPO_ROOT
from repo_scripts import workstation_install_module
from runtime_payloads_support import (
    FIXTURE_STAMP_MOMENT,
    no_download_retry,  # noqa: F401 - the fixture, found by name
    notice_section,
    write_runtime_payload,
)
from symlink_support import skip_without_symlink_support

RuntimeVersions = RUNTIME.RuntimeVersions


@pytest.mark.parametrize("token", sorted(RUNTIME.RUNTIME_PLATFORMS))
def test_every_runtime_member_name_is_one_the_installers_sums_reader_accepts(token: str) -> None:
    """POSIX-spelled, no ``..``, no ``:`` and not absolute, on every platform.

    The names are derived from the builder's own constants rather than restated, so a Node
    payload name that grew a version or a drive-like ``:`` fails here before any archive
    is built for that platform.
    """
    install = workstation_install_module()
    names = [
        f"{BASE.WORKSTATION_RUNTIME_DIRNAME}/{filename}"
        for filename in (
            RUNTIME.RUNTIME_RECORD_FILENAME,
            RUNTIME.node_payload_filename(token),
            RUNTIME.PYTHON_PAYLOAD_FILENAME,
        )
    ]
    text = "".join(f"{'0' * 64}  {name}\n" for name in names)

    assert [name for _, name in install.parse_sha256sums(text)] == names
    for name in names:
        assert "\\" not in name and ":" not in name and ".." not in name.split("/"), name
        assert not re.search(r"\d+\.\d+", name), f"{name} carries a version"


#: The epoch every hermetic pack in this section is stamped with.
_RUNTIME_EPOCH = "1700000000"


def _marketplace_body(url: str) -> bytes:
    """What the fake Marketplace serves at a ``vspackage`` URL: the package for that id and target, gzip-encoded."""
    parsed = urllib.parse.urlsplit(url)
    parts = parsed.path.split("/")
    ident = f"{parts[parts.index('publishers') + 1]}.{parts[parts.index('vsextensions') + 1]}"
    target = urllib.parse.parse_qs(parsed.query).get("targetPlatform", [RUNTIME.UNIVERSAL_TARGET])[0]
    return gzip.compress(fixture_vsix_body(ident, target), mtime=0)


class _FakeProbe:
    """Stands in for asking the unpacked interpreter what it is; records what was asked, and whether it was there."""

    def __init__(self, version: str = FIXTURE_PYTHON_VERSION, platform_tag: str = "macosx-11.0-arm64") -> None:
        self.version = version
        self.platform_tag = platform_tag
        self.asked: list[Path] = []
        self.present: list[bool] = []

    def __call__(self, interpreter: Path) -> dict[str, str]:
        self.asked.append(Path(interpreter))
        self.present.append(Path(interpreter).is_file())
        return {"python_version": self.version, "platform_tag": self.platform_tag}


def _make_runtime_repo(tmp_path: Path, *, node_version: str = FIXTURE_NODE_VERSION) -> Path:
    """A checkout holding a pins file for fake payload bodies."""
    repo_root = tmp_path / "repo"
    write_pin_files(repo_root, node_version=node_version)
    return repo_root


class _RuntimeFetcher:
    """Serves Node for nodejs.org, CPython for the release, each package for the Marketplace and elkjs for npm.

    *vsix* replaces what the Marketplace serves, for a case that needs a package other than
    the one pinned; *elkjs* what the npm registry serves. Records the URLs.
    """

    def __init__(
        self,
        body: bytes,
        python_body: bytes = b"no CPython body was given to this fetcher\n",
        vsix: bytes | None = None,
        elkjs: bytes | None = None,
    ) -> None:
        self.body = body
        self.python_body = python_body
        self.vsix = vsix
        self.elkjs = elkjs
        self.urls: list[str] = []

    def __call__(self, url: str, destination: Path) -> None:
        self.urls.append(url)
        if url.startswith(RUNTIME.NPM_REGISTRY_URL):
            destination.write_bytes(fixture_elkjs_body() if self.elkjs is None else self.elkjs)
        elif url.startswith(RUNTIME.MARKETPLACE_GALLERY_URL):
            destination.write_bytes(_marketplace_body(url) if self.vsix is None else self.vsix)
        elif url.startswith(RUNTIME.PYTHON_RELEASE_URL):
            destination.write_bytes(self.python_body)
        else:
            destination.write_bytes(self.body)


def _build_runtime(repo_root: Path, token: str = "macos-arm64", **overrides) -> Path:
    arguments = {
        "token": token,
        "fetch": _RuntimeFetcher(fixture_node_body(token), fixture_python_body(token)),
        "probe": _FakeProbe(),
        "now": FIXTURE_STAMP_MOMENT,
    }
    arguments.update(overrides)
    return RUNTIME.build_runtime_payload(repo_root, **arguments)


#: What a macOS ``runtime`` build leaves in ``dist/runtime/``, sorted as ``iterdir`` names sort.
_RUNTIME_DIRECTORY_LISTING = sorted(
    [
        "RUNTIME.json",
        "THIRD-PARTY-NOTICES.md",
        "node.tar.gz",
        "python",
        "python.tar.gz",
        *(f"{ident}.vsix" for ident, _, _ in FIXTURE_EXTENSIONS),
    ]
)


def _directory_bytes(directory: Path) -> dict[str, bytes]:
    """Every file under *directory*, by POSIX path relative to it -- the unpacked ``python/`` tree included."""
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"), key=lambda path: path.as_posix())
        if path.is_file()
    }


def test_the_runtime_platform_table_maps_exactly_the_archives_three_tokens() -> None:
    assert sorted(RUNTIME.RUNTIME_PLATFORMS) == ARCHIVE_TOKENS


@pytest.mark.parametrize(
    ("token", "vendor_file", "payload"),
    [
        ("linux-x64", "node-v1.2.3-linux-x64.tar.xz", "node.tar.xz"),
        ("windows-x64", "node-v1.2.3-win-x64.zip", "node.zip"),
        ("macos-arm64", "node-v1.2.3-darwin-arm64.tar.gz", "node.tar.gz"),
    ],
)
def test_each_platform_row_spells_the_publishers_file(token: str, vendor_file: str, payload: str) -> None:
    """The platform table row by row, with the publisher's measured extensions, and no npm keys.

    npm's ``--os`` / ``--cpu`` spelled the platform for staging a tree the archive no longer carries.
    """
    assert RUNTIME.node_vendor_filename("1.2.3", token) == vendor_file
    assert RUNTIME.node_download_url("1.2.3", token) == f"https://nodejs.org/dist/v1.2.3/{vendor_file}"
    assert RUNTIME.node_payload_filename(token) == payload
    assert not [key for key in RUNTIME.RUNTIME_PLATFORMS[token] if key.startswith("npm")]


@pytest.mark.parametrize(
    ("token", "triple", "interpreter"),
    [
        ("linux-x64", "x86_64-unknown-linux-gnu", "bin/python3"),
        ("windows-x64", "x86_64-pc-windows-msvc", "python.exe"),
        ("macos-arm64", "aarch64-apple-darwin", "bin/python3"),
    ],
)
def test_each_platform_row_spells_the_python_release_file_and_where_its_interpreter_sits(
    token: str, triple: str, interpreter: str
) -> None:
    """The release's own asset name (a ``.tar.gz`` on all three, measured) and a version-free interpreter."""
    vendor_file = f"cpython-1.2.3+20000101-{triple}-install_only.tar.gz"
    assert RUNTIME.python_vendor_filename("1.2.3", "20000101", token) == vendor_file
    assert RUNTIME.python_download_url("1.2.3", "20000101", token) == (
        "https://github.com/astral-sh/python-build-standalone/releases/download/20000101/"
        f"cpython-1.2.3%2B20000101-{triple}-install_only.tar.gz"
    )
    assert RUNTIME.runtime_python(Path("dist"), token) == Path("dist", "runtime", "python", *interpreter.split("/"))


@pytest.mark.parametrize(
    ("token", "vscode_target", "licence"),
    [
        ("linux-x64", "linux-x64", "lib/python3.11/LICENSE.txt"),
        ("windows-x64", "win32-x64", "LICENSE.txt"),
        ("macos-arm64", "darwin-arm64", "lib/python3.11/LICENSE.txt"),
    ],
)
def test_each_platform_row_names_its_marketplace_target_and_where_cpython_keeps_its_licence(
    token: str, vscode_target: str, licence: str
) -> None:
    """The fifth vocabulary (the Marketplace's ``targetPlatform``) and the licence path, measured on all three trees."""
    row = RUNTIME.RUNTIME_PLATFORMS[token]
    assert row["vscode_target"] == vscode_target
    assert row["python_licence"].format(minor="3.11") == licence


@pytest.mark.parametrize("token", ["macos-x64", "linux-arm64", "win-x64", "darwin-arm64", ""])
def test_an_unmapped_runtime_token_is_refused_by_name(token: str) -> None:
    for resolve in (RUNTIME.runtime_platform, RUNTIME.node_payload_filename):
        with pytest.raises(BASE.BuildArtifactsError) as excinfo:
            resolve(token)
        assert repr(token) in str(excinfo.value)


def test_the_committed_pins_pin_node_for_exactly_the_three_tokens() -> None:
    """Every key present for every platform the archive is built for."""
    pins = RUNTIME.read_runtime_pins(REPO_ROOT)

    assert sorted(pins["node"]["platforms"]) == ARCHIVE_TOKENS
    digests = set()
    for token in ARCHIVE_TOKENS:
        version, digest = RUNTIME.node_pin(pins, token)
        assert re.fullmatch(r"\d+\.\d+\.\d+", version)
        assert re.fullmatch(r"[0-9a-f]{64}", digest)
        digests.add(digest)
    assert len(digests) == len(ARCHIVE_TOKENS), "three platforms are three different vendor files"


def test_the_committed_pins_pin_the_carried_python_for_exactly_the_three_tokens() -> None:
    """One release tag and version for all three, a digest each, and the language version the wheels bind."""
    pins = RUNTIME.read_runtime_pins(REPO_ROOT)

    assert sorted(pins["python"]["platforms"]) == ARCHIVE_TOKENS
    digests = set()
    for token in ARCHIVE_TOKENS:
        version, build_tag, digest = RUNTIME.python_pin(pins, token)
        assert re.fullmatch(r"\d+\.\d+\.\d+", version)
        assert re.fullmatch(r"\d{8}", build_tag)
        assert re.fullmatch(r"[0-9a-f]{64}", digest)
        digests.add(digest)
        assert tuple(int(part) for part in version.split(".")[:2]) == workstation_install_module().REQUIRED_PYTHON, (
            "the wheelhouse's cp311 wheels bind the minor version the installer requires"
        )
    assert len(digests) == len(ARCHIVE_TOKENS), "three platforms are three different release files"


def test_the_likec4_payload_is_gone_from_the_builder_the_pins_and_the_checkout() -> None:
    """No ``likec4`` constant or function, no lockfile directory, no pins entry, no npm in ``runtime``."""
    assert [name for name in vars(ARTIFACTS) if "likec4" in name.lower()] == []
    assert not (REPO_ROOT / "scripts" / "workstation" / "likec4").exists()
    pins_text = (REPO_ROOT / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8")
    assert "likec4" not in pins_text.lower()
    assert "likec4" not in RUNTIME.RUNTIME_PINS_DESCRIPTION.lower()
    parameters = inspect.signature(RUNTIME.build_runtime_payload).parameters
    assert "npm" not in parameters and "run" not in parameters, "the runtime stage downloads files and packs nothing"


def test_the_pin_files_live_in_subdirectories_the_archive_does_not_ship(tmp_path: Path) -> None:
    """The four-file guard above still holds although ``scripts/workstation/`` holds a directory.

    :func:`workstation_archive_members` ships every file directly in that directory and skips directories, so the
    pins never reach a user -- asserted against a copy of the real directory. A copy, because composing members also
    checks ``dist/runtime/`` against the pins and no synthetic body matches a real publisher digest: the copy's pins
    file alone is rewritten, while every shipped file stays the repository's own bytes.
    """
    scripts = REPO_ROOT / BASE.WORKSTATION_SCRIPTS_DIR
    directories = sorted(path.name for path in scripts.iterdir() if path.is_dir() and path.name != "__pycache__")
    assert directories == ["pins"]
    assert (REPO_ROOT / RUNTIME.RUNTIME_PINS_FILE).parent.name == "pins"

    repo_root = tmp_path / "repo"
    shutil.copytree(scripts, repo_root / BASE.WORKSTATION_SCRIPTS_DIR, ignore=shutil.ignore_patterns("__pycache__"))
    write_pin_files(repo_root)
    write_runtime_payload(repo_root, token="macos-arm64")
    dist_root = repo_root / BASE.DIST_DIRNAME
    (dist_root / ARTIFACTS.WHEELHOUSE_DIRNAME).mkdir(parents=True)
    vsix = tmp_path / f"swcraft-vscode-{VERSION}.vsix"
    vsix.write_bytes(b"vsix")
    from_runtime = {arcname for arcname, _ in RUNTIME.runtime_archive_members(repo_root, dist_root, "macos-arm64")}
    members = sorted(
        arcname
        for arcname, _ in ARTIFACTS.workstation_archive_members(repo_root, dist_root, vsix, "macos-arm64")
        if arcname not in from_runtime
    )

    assert members == sorted(["README.md", "install.py", "swcraft_install.cmd", "swcraft_install.sh", vsix.name])


def test_a_runtime_build_stages_the_node_file_byte_for_byte_and_the_record_and_no_likec4(tmp_path: Path) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    fetch = _RuntimeFetcher(fixture_node_body("macos-arm64"), fixture_python_body("macos-arm64"))

    runtime = _build_runtime(repo_root, fetch=fetch)

    assert runtime == repo_root / "dist" / "runtime"
    assert sorted(path.name for path in runtime.iterdir()) == _RUNTIME_DIRECTORY_LISTING
    assert (runtime / "node.tar.gz").read_bytes() == fixture_node_body("macos-arm64")
    assert fetch.urls == [
        "https://registry.npmjs.org/elkjs/-/elkjs-0.9.9.tgz",
        "https://nodejs.org/dist/v1.2.3/node-v1.2.3-darwin-arm64.tar.gz",
        RUNTIME.python_download_url(FIXTURE_PYTHON_VERSION, FIXTURE_PYTHON_BUILD_TAG, "macos-arm64"),
        f"{RUNTIME.MARKETPLACE_GALLERY_URL}/publishers/example/vsextensions/universal-ext/1.0.0/vspackage",
        f"{RUNTIME.MARKETPLACE_GALLERY_URL}/publishers/example/vsextensions/platform-ext/2.0.0/vspackage"
        "?targetPlatform=darwin-arm64",
    ]
    assert not [path.name for path in runtime.rglob("*") if "likec4" in path.name.lower()]
    assert not (repo_root / "dist" / "runtime.new").exists()
    assert not (repo_root / "dist" / "runtime.previous").exists()


def test_the_record_names_what_was_used_and_agrees_with_both_pins(tmp_path: Path) -> None:
    """The pins say what should be fetched, ``RUNTIME.json`` what was -- and they agree."""
    repo_root = _make_runtime_repo(tmp_path)

    runtime = _build_runtime(repo_root, token="linux-x64")

    record = json.loads((runtime / "RUNTIME.json").read_text(encoding="utf-8"))
    assert record == {
        "node_version": "1.2.3",
        "elkjs_version": FIXTURE_ELKJS_VERSION,
        "python_version": FIXTURE_PYTHON_VERSION,
        "python_build_tag": FIXTURE_PYTHON_BUILD_TAG,
        "python_triple": "x86_64-unknown-linux-gnu",
        "python_platform_tag": "macosx-11.0-arm64",
        "extensions": [
            {"id": "example.universal-ext", "version": "1.0.0", "target": "universal"},
            {"id": "example.platform-ext", "version": "2.0.0", "target": "linux-x64"},
        ],
        "platform_tag": sysconfig.get_platform(),
        "platform_token": "linux-x64",
        "created_at": BASE.utc_timestamp(FIXTURE_STAMP_MOMENT),
    }
    pins = RUNTIME.read_runtime_pins(repo_root)
    assert record["elkjs_version"] == pins["elkjs"]["version"], "the elkjs payload the same run staged"


def test_a_runtime_build_needs_no_npm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stage downloads files and packs nothing, so no npm is asked for.

    Both guards are patched on the standard library itself: they hold that nothing in the stage's reach looks a
    program up or starts one, whichever module would.
    """
    repo_root = _make_runtime_repo(tmp_path)
    monkeypatch.setattr(shutil, "which", lambda *_args, **_kwargs: None)

    def no_subprocess(*_args, **_kwargs):
        raise AssertionError("the runtime stage started a process")

    monkeypatch.setattr(subprocess, "run", no_subprocess)

    runtime = _build_runtime(repo_root)

    assert sorted(path.name for path in runtime.iterdir()) == _RUNTIME_DIRECTORY_LISTING


def test_a_node_download_whose_digest_does_not_match_is_refused_and_leaves_dist_runtime_untouched(
    tmp_path: Path,
) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    previous = repo_root / "dist" / "runtime"
    previous.mkdir(parents=True)
    (previous / "RUNTIME.json").write_bytes(b"the previous payload's record")
    before = _directory_bytes(previous)
    fetch = _RuntimeFetcher(b"not the publisher's bytes")

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        _build_runtime(repo_root, fetch=fetch)

    message = str(excinfo.value)
    assert "node-v1.2.3-darwin-arm64.tar.gz" in message
    assert RUNTIME.RUNTIME_PINS_FILE.as_posix() in message
    assert hashlib.sha256(fixture_node_body("macos-arm64")).hexdigest() in message
    assert hashlib.sha256(b"not the publisher's bytes").hexdigest() in message
    assert len(fetch.urls) == 2, "the elkjs tarball, then the refused Node file -- and nothing after it"
    assert _directory_bytes(previous) == before
    assert not (repo_root / "dist" / "runtime.new").exists()


def test_a_rebuild_replaces_the_previous_payload_whole(tmp_path: Path) -> None:
    """A Node file of another platform left by an earlier run does not survive beside this one's."""
    repo_root = _make_runtime_repo(tmp_path)
    previous = repo_root / "dist" / "runtime"
    previous.mkdir(parents=True)
    (previous / "node.zip").write_bytes(b"another platform's node")

    runtime = _build_runtime(repo_root)

    assert sorted(path.name for path in runtime.iterdir()) == _RUNTIME_DIRECTORY_LISTING


def test_a_staging_directory_left_by_a_crashed_run_ships_none_of_its_files(tmp_path: Path) -> None:
    """``dist/runtime.new/`` from a run that died is emptied before this run stages into it."""
    repo_root = _make_runtime_repo(tmp_path)
    leftover = repo_root / "dist" / "runtime.new"
    (leftover / "python").mkdir(parents=True)
    (leftover / "node.zip").write_bytes(b"another platform's node, from a run that died")
    (leftover / "python" / "stray.py").write_bytes(b"left behind in the interpreter tree")

    runtime = _build_runtime(repo_root)

    assert sorted(path.name for path in runtime.iterdir()) == _RUNTIME_DIRECTORY_LISTING
    assert not (runtime / "python" / "stray.py").exists()
    assert not leftover.exists()


def _live_and_staged(tmp_path: Path) -> tuple[Path, Path]:
    """A previous ``dist/runtime/`` and a complete ``dist/runtime.new/`` beside it."""
    live = tmp_path / "dist" / "runtime"
    live.mkdir(parents=True)
    (live / "RUNTIME.json").write_bytes(b"the previous payload")
    staging = tmp_path / "dist" / "runtime.new"
    staging.mkdir()
    (staging / "RUNTIME.json").write_bytes(b"the staged payload")
    return live, staging


def _refuse_renames(monkeypatch: pytest.MonkeyPatch, *refused: tuple[str, str]) -> None:
    """``Path.replace`` raises for each ``(source name, target name)`` in *refused*, on every retry, with no wait."""
    real = Path.replace

    def replace(self: Path, target):
        if (self.name, Path(target).name) in refused:
            raise PermissionError(13, "refused by the test", str(self))
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(BASE, "GUIDE_TREE_RETRY_WAITS", (0,))


_ASIDE = ("runtime", "runtime.previous")
_INTO_PLACE = ("runtime.new", "runtime")
_PUT_BACK = ("runtime.previous", "runtime")


def test_a_previous_payload_that_cannot_be_moved_aside_is_left_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live, staging = _live_and_staged(tmp_path)
    _refuse_renames(monkeypatch, _ASIDE)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        BASE.swap_in_staged_directory(staging, live, "runtime payload")

    message = str(excinfo.value)
    assert message.startswith(f"could not move the previous runtime payload aside from {live}: ")
    assert message.endswith("it is unchanged and the staged one was discarded")
    assert (live / "RUNTIME.json").read_bytes() == b"the previous payload"
    assert not staging.exists()
    assert not live.with_name("runtime.previous").exists()


def test_a_staged_payload_that_cannot_take_its_place_puts_the_previous_one_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live, staging = _live_and_staged(tmp_path)
    _refuse_renames(monkeypatch, _INTO_PLACE)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        BASE.swap_in_staged_directory(staging, live, "runtime payload")

    message = str(excinfo.value)
    assert message.startswith(f"could not move the staged runtime payload into {live}: ")
    assert message.endswith(f"the previous one is unchanged at {live}")
    assert (live / "RUNTIME.json").read_bytes() == b"the previous payload"
    assert not staging.exists()
    assert not live.with_name("runtime.previous").exists()


def test_a_previous_payload_that_cannot_be_put_back_is_named_where_it_was_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live, staging = _live_and_staged(tmp_path)
    _refuse_renames(monkeypatch, _INTO_PLACE, _PUT_BACK)
    superseded = live.with_name("runtime.previous")

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        BASE.swap_in_staged_directory(staging, live, "runtime payload")

    assert str(excinfo.value).endswith(f"the previous one could not be put back and is at {superseded}")
    assert (superseded / "RUNTIME.json").read_bytes() == b"the previous payload"
    assert not live.exists()
    assert not staging.exists()


def test_a_runtime_build_whose_swap_fails_leaves_the_previous_payload_standing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The staged-swap promise of :func:`build_runtime_payload`, reached where it can fail: at the swap itself."""
    repo_root = _make_runtime_repo(tmp_path)
    previous = repo_root / "dist" / "runtime"
    previous.mkdir(parents=True)
    (previous / "RUNTIME.json").write_bytes(b"the previous payload's record")
    before = _directory_bytes(previous)
    _refuse_renames(monkeypatch, _INTO_PLACE)

    with pytest.raises(BASE.BuildArtifactsError, match="could not move the staged runtime payload"):
        _build_runtime(repo_root)

    assert _directory_bytes(previous) == before
    assert not (repo_root / "dist" / "runtime.new").exists()


def test_the_carried_python_is_fetched_verified_stored_unpacked_and_asked(tmp_path: Path) -> None:
    """The release's own file byte for byte, and a version-free interpreter ``wheelhouse`` can run."""
    repo_root = _make_runtime_repo(tmp_path)
    probe = _FakeProbe(platform_tag="linux-x86_64")

    runtime = _build_runtime(repo_root, token="linux-x64", probe=probe)

    assert (runtime / "python.tar.gz").read_bytes() == fixture_python_body("linux-x64")
    interpreter = runtime / "python" / "bin" / "python3"
    assert interpreter.read_bytes() == b"the interpreter for linux-x64\n"
    assert not (runtime / "python" / "python").exists(), "the release's leading python/ is stripped"
    assert probe.asked == [repo_root / "dist" / "runtime.new" / "python" / "bin" / "python3"]
    assert probe.present == [True], "the interpreter is asked once it is on disk, before the swap"
    record = json.loads((runtime / "RUNTIME.json").read_text(encoding="utf-8"))
    assert record["python_platform_tag"] == "linux-x86_64", "what the carried interpreter reported, not the host"
    assert RUNTIME.runtime_python(repo_root / "dist", "linux-x64") == interpreter


def test_a_python_download_whose_digest_does_not_match_is_refused_and_leaves_dist_runtime_untouched(
    tmp_path: Path,
) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    previous = repo_root / "dist" / "runtime"
    previous.mkdir(parents=True)
    (previous / "RUNTIME.json").write_bytes(b"the previous payload's record")
    before = _directory_bytes(previous)
    fetch = _RuntimeFetcher(fixture_node_body("macos-arm64"), b"not the release's bytes")
    probe = _FakeProbe()

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        _build_runtime(repo_root, fetch=fetch, probe=probe)

    message = str(excinfo.value)
    assert RUNTIME.python_vendor_filename(FIXTURE_PYTHON_VERSION, FIXTURE_PYTHON_BUILD_TAG, "macos-arm64") in message
    assert RUNTIME.RUNTIME_PINS_FILE.as_posix() in message
    assert hashlib.sha256(fixture_python_body("macos-arm64")).hexdigest() in message
    assert hashlib.sha256(b"not the release's bytes").hexdigest() in message
    assert probe.asked == [], "nothing is unpacked or asked after a refused download"
    assert len(fetch.urls) == 3, "no companion is fetched after a refused download"
    assert _directory_bytes(previous) == before
    assert not (repo_root / "dist" / "runtime.new").exists()


def test_an_interpreter_that_reports_another_version_than_the_pin_is_refused(tmp_path: Path) -> None:
    repo_root = _make_runtime_repo(tmp_path)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        _build_runtime(repo_root, probe=_FakeProbe(version="3.0.0"))

    assert "reports Python 3.0.0" in str(excinfo.value)
    assert FIXTURE_PYTHON_VERSION in str(excinfo.value)
    assert not (repo_root / "dist" / "runtime").exists()
    assert not (repo_root / "dist" / "runtime.new").exists()


def _write_python_tarball(path: Path, entries: list[tarfile.TarInfo]) -> Path:
    with tarfile.open(path, "w:gz") as bundle:
        for info in entries:
            bundle.addfile(info, io.BytesIO(b"x" * info.size) if info.isfile() else None)
    return path


def _tar_file(name: str) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size = 1
    return info


def test_a_python_tarball_with_a_member_outside_its_leading_directory_is_refused(tmp_path: Path) -> None:
    archive = _write_python_tarball(tmp_path / "python.tar.gz", [_tar_file("python/bin/python3"), _tar_file("etc/x")])

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME.unpack_python_payload(archive, tmp_path / "python")

    assert "'etc/x'" in str(excinfo.value)


def test_a_link_out_of_the_python_tree_is_refused(tmp_path: Path) -> None:
    """The ``data`` filter: no link may point outside the directory it is unpacked into."""
    link = tarfile.TarInfo("python/bin/escape")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    archive = _write_python_tarball(tmp_path / "python.tar.gz", [_tar_file("python/bin/python3"), link])

    with pytest.raises(BASE.BuildArtifactsError, match="could not be unpacked"):
        RUNTIME.unpack_python_payload(archive, tmp_path / "python")


def test_a_member_that_climbs_out_through_its_leading_directory_is_refused(tmp_path: Path) -> None:
    """``python/../../x`` passes the leading-directory check, and the stripped ``../../x`` is the filter's to refuse."""
    archive = _write_python_tarball(
        tmp_path / "python.tar.gz", [_tar_file("python/bin/python3"), _tar_file("python/../../escaped")]
    )

    with pytest.raises(BASE.BuildArtifactsError, match="could not be unpacked"):
        RUNTIME.unpack_python_payload(archive, tmp_path / "out" / "python")

    assert not (tmp_path / "escaped").exists()


def test_a_hard_link_is_rewritten_under_the_stripped_leading_directory(tmp_path: Path) -> None:
    """A hard link names its target from the archive's root, so the strip that renames members must rename it too."""
    link = tarfile.TarInfo("python/bin/python3")
    link.type, link.linkname = tarfile.LNKTYPE, "python/bin/python3.11"
    archive = _write_python_tarball(tmp_path / "python.tar.gz", [_tar_file("python/bin/python3.11"), link])

    unpacked = RUNTIME.unpack_python_payload(archive, tmp_path / "python")

    assert (unpacked / "bin" / "python3").read_bytes() == b"x"
    assert (unpacked / "bin" / "python3.11").read_bytes() == b"x"
    assert not (unpacked / "python").exists()


def test_a_relative_link_inside_the_python_tree_survives_the_unpack(tmp_path: Path) -> None:
    """Every real ``install_only`` build carries ``bin/python3 -> python3.11``; the filter must keep it a link."""
    skip_without_symlink_support(tmp_path)
    link = tarfile.TarInfo("python/bin/python3")
    link.type, link.linkname = tarfile.SYMTYPE, "python3.11"
    archive = _write_python_tarball(tmp_path / "python.tar.gz", [_tar_file("python/bin/python3.11"), link])

    unpacked = RUNTIME.unpack_python_payload(archive, tmp_path / "python")

    interpreter = unpacked / "bin" / "python3"
    assert interpreter.is_symlink()
    assert os.readlink(interpreter) == "python3.11"
    assert interpreter.read_bytes() == b"x"


def test_the_wheelhouse_is_resolved_on_the_carried_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mapped_build_host: str
) -> None:
    """``--wheelhouse`` hands the carried interpreter from ``runtime`` to ``pip download``."""
    repo_root = tmp_path / "repo"
    interpreter = RUNTIME.runtime_python(repo_root.resolve() / "dist", mapped_build_host)
    interpreter.parent.mkdir(parents=True)
    interpreter.write_bytes(b"")
    calls: list[tuple[Path, dict]] = []

    def building(root: Path, **keywords) -> Path:
        calls.append((root, keywords))
        return root / "dist" / "wheelhouse"

    monkeypatch.setattr(ARTIFACTS, "build_wheelhouse", building)

    assert ARTIFACTS.main(["--repo-root", str(repo_root), "--wheelhouse"]) == 0
    assert calls == [(repo_root.resolve(), {"python_executable": str(interpreter)})]


@pytest.mark.parametrize(
    ("mutate", "named"),
    [
        (lambda pins: pins["node"]["platforms"].pop("windows-x64"), "node.platforms must pin exactly"),
        (lambda pins: pins["node"]["platforms"]["linux-x64"].update(sha256="ABC"), "node.platforms.linux-x64.sha256"),
        (lambda pins: pins["node"].update(version="^22"), "node.version"),
        (lambda pins: pins.pop("node"), "no 'node' object"),
        (lambda pins: pins["python"]["platforms"].pop("linux-x64"), "python.platforms must pin exactly"),
        (lambda pins: pins["python"]["platforms"]["windows-x64"].update(sha256=None), "python.platforms.windows-x64"),
        (lambda pins: pins["python"].update(build_tag="latest"), "python.build_tag"),
        (lambda pins: pins.pop("python"), "no 'python' object"),
    ],
)
def test_an_incomplete_pins_file_is_refused_by_name_before_anything_is_fetched(tmp_path: Path, mutate, named) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    path = repo_root / RUNTIME.RUNTIME_PINS_FILE
    pins = json.loads(path.read_text(encoding="utf-8"))
    mutate(pins)
    write_runtime_pins(repo_root, pins)
    fetch = _RuntimeFetcher(fixture_node_body("macos-arm64"))

    with pytest.raises(BASE.BuildArtifactsError, match=re.escape(named)):
        _build_runtime(repo_root, fetch=fetch)

    assert fetch.urls == []
    assert not (repo_root / "dist").exists()


def test_a_missing_pins_file_is_refused_by_name(tmp_path: Path) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    (repo_root / RUNTIME.RUNTIME_PINS_FILE).unlink()

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        _build_runtime(repo_root)

    assert RUNTIME.RUNTIME_PINS_FILE.as_posix() in str(excinfo.value)
    assert "missing" in str(excinfo.value)


def test_two_runtime_builds_from_the_same_inputs_are_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ARTIFACTS.SOURCE_DATE_EPOCH_ENV, _RUNTIME_EPOCH)
    repo_root = _make_runtime_repo(tmp_path)

    first = _directory_bytes(_build_runtime(repo_root))
    second = _directory_bytes(_build_runtime(repo_root))

    assert first == second


def test_a_failed_download_is_a_refusal_naming_the_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(*_args, **_kwargs):
        raise OSError("network is unreachable")

    monkeypatch.setattr(RUNTIME.urllib.request, "urlopen", offline)

    with pytest.raises(BASE.BuildArtifactsError, match=re.escape("https://nodejs.org/dist/v1.2.3/x.zip")):
        RUNTIME._download("https://nodejs.org/dist/v1.2.3/x.zip", tmp_path / "x.zip")


class _CannedSocket:
    """Just enough of a socket for a real :class:`http.client.HTTPResponse` to read *raw* from."""

    def __init__(self, raw: bytes) -> None:
        self._file = io.BytesIO(raw)

    def makefile(self, *_args, **_kwargs) -> io.BytesIO:
        return self._file


def _serve_over_urlopen(monkeypatch: pytest.MonkeyPatch, raw: bytes) -> list[tuple[object, object]]:
    """Answer every ``urlopen`` with a real ``HTTPResponse`` parsed from *raw*; returns the requests it was handed."""
    requests: list[tuple[object, object]] = []

    def urlopen(request, timeout=None):
        requests.append((request, timeout))
        response = http.client.HTTPResponse(_CannedSocket(raw), method=request.get_method())
        response.begin()
        return response

    monkeypatch.setattr(RUNTIME.urllib.request, "urlopen", urlopen)
    return requests


_DOWNLOAD_URL = "https://nodejs.org/dist/v1.2.3/x.tar.gz"


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\npartial", id="short-of-its-content-length"),
        pytest.param(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n64\r\npartial", id="cut-mid-chunk"),
    ],
)
def test_a_download_cut_off_part_way_is_a_refusal_naming_the_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    """Neither cut-off is an ``OSError``, and one of them does not raise at all.

    A chunked body raises ``http.client.IncompleteRead``, an ``HTTPException``, which escaped ``main`` as a traceback.
    A body short of its ``Content-Length`` raises nothing on 3.11: ``HTTPResponse.read(amt)`` answers what arrived and
    then ``b""``, so the file was silently kept short -- and ``update-pins`` would have pinned it.
    """
    _serve_over_urlopen(monkeypatch, raw)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME._download(_DOWNLOAD_URL, tmp_path / "x.tar.gz")

    assert str(excinfo.value).startswith(f"could not download {_DOWNLOAD_URL}: ")


def test_a_complete_download_writes_the_body_and_names_itself_with_a_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _serve_over_urlopen(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 13\r\n\r\nthe whole body")
    destination = tmp_path / "x.tar.gz"

    RUNTIME._download(_DOWNLOAD_URL, destination)

    assert destination.read_bytes() == b"the whole bod", "exactly the declared length is read"
    ((request, timeout),) = requests
    assert request.full_url == _DOWNLOAD_URL
    assert request.get_header("User-agent") == "swcraft-build-artifacts"
    assert timeout == RUNTIME.DOWNLOAD_TIMEOUT_SECONDS


# ---------------------------------------------------------------------------
# The download retry: transport is retried over DOWNLOAD_RETRY_WAITS, content never
# ---------------------------------------------------------------------------

_WHOLE_BODY = b"the whole body"
_WHOLE = b"HTTP/1.1 200 OK\r\nContent-Length: 14\r\n\r\n" + _WHOLE_BODY
#: Longer than :data:`_WHOLE_BODY` on purpose: a retry that rewound without truncating
#: would leave its tail behind the whole body.
_CUT_OFF_LONGER = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n" + b"x" * 40
_CUT_MID_CHUNK = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n64\r\n" + b"x" * 40


def _http_error(code: int, reason: str) -> urllib.error.HTTPError:
    """A real :class:`urllib.error.HTTPError`, the exception ``urlopen`` raises for a non-2xx answer."""
    return urllib.error.HTTPError(_DOWNLOAD_URL, code, reason, http.client.HTTPMessage(), None)


def _serve_in_turn(monkeypatch: pytest.MonkeyPatch, *answers: bytes | BaseException) -> list[object]:
    """Answer the n-th ``urlopen`` with the n-th of *answers* -- raised when an exception, served when bytes.

    The last answer repeats, so one exception is a failure on every attempt. Returns the
    requests handed to ``urlopen``, one per attempt.
    """
    requests: list[object] = []

    def urlopen(request, timeout=None):
        requests.append(request)
        answer = answers[min(len(requests), len(answers)) - 1]
        if isinstance(answer, BaseException):
            raise answer
        response = http.client.HTTPResponse(_CannedSocket(answer), method=request.get_method())
        response.begin()
        return response

    monkeypatch.setattr(RUNTIME.urllib.request, "urlopen", urlopen)
    return requests


@pytest.fixture
def retry_waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Three retries with distinct waits; returns the waits :func:`time.sleep` was asked for, in order.

    ``time.sleep`` is replaced, so no test waits; the waits are distinct so that a retry
    reading the wrong one (the first every time, or one ahead) fails on the recorded order.
    """
    monkeypatch.setattr(RUNTIME, "DOWNLOAD_RETRY_WAITS", (1, 2, 3))
    taken: list[float] = []
    monkeypatch.setattr(RUNTIME.time, "sleep", taken.append)
    return taken


def test_a_download_that_fails_twice_then_answers_writes_the_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    requests = _serve_in_turn(
        monkeypatch, ConnectionResetError(10054, "An existing connection was forcibly closed"), TimeoutError(), _WHOLE
    )
    destination = tmp_path / "x.tar.gz"

    RUNTIME._download(_DOWNLOAD_URL, destination)

    assert destination.read_bytes() == _WHOLE_BODY
    assert len(requests) == 3
    assert retry_waits == [1, 2], "the first two waits, in order, one before each retry"


def test_a_download_that_fails_every_time_is_refused_naming_four_attempts_and_the_last_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    requests = _serve_in_turn(monkeypatch, OSError("network is unreachable"))

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME._download(_DOWNLOAD_URL, tmp_path / "x.tar.gz")

    assert str(excinfo.value) == f"could not download {_DOWNLOAD_URL}: network is unreachable (4 attempts)"
    assert len(requests) == 4
    assert retry_waits == [1, 2, 3]


@pytest.mark.parametrize(
    "cut_off", [_CUT_OFF_LONGER, _CUT_MID_CHUNK], ids=["short-of-its-content-length", "cut-mid-chunk"]
)
def test_a_cut_off_body_is_retried_and_the_retry_leaves_exactly_the_whole_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float], cut_off: bytes
) -> None:
    """The destination is truncated between attempts: the cut-off's 40 bytes do not survive behind the 14."""
    requests = _serve_in_turn(monkeypatch, cut_off, _WHOLE)
    destination = tmp_path / "x.tar.gz"

    RUNTIME._download(_DOWNLOAD_URL, destination)

    assert destination.read_bytes() == _WHOLE_BODY
    assert len(requests) == 2
    assert retry_waits == [1]


def test_a_body_cut_off_on_every_attempt_is_refused_naming_the_cut_off_and_four_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    requests = _serve_in_turn(monkeypatch, _CUT_OFF_LONGER)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME._download(_DOWNLOAD_URL, tmp_path / "x.tar.gz")

    assert str(excinfo.value) == (
        f"could not download {_DOWNLOAD_URL}: "
        "the body was cut off, 40 of the 100 bytes it declares arrived (4 attempts)"
    )
    assert len(requests) == 4
    assert retry_waits == [1, 2, 3]


def test_a_retried_http_error_is_closed_before_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    """A 5xx holds its response open; the retry releases it rather than leaving it to the collector."""
    body = io.BytesIO(b"busy")
    error = urllib.error.HTTPError(_DOWNLOAD_URL, 503, "Service Unavailable", http.client.HTTPMessage(), body)
    closed_at_wait: list[bool] = []
    monkeypatch.setattr(RUNTIME.time, "sleep", lambda _seconds: closed_at_wait.append(body.closed))
    _serve_in_turn(monkeypatch, error, _WHOLE)

    RUNTIME._download(_DOWNLOAD_URL, tmp_path / "x.tar.gz")

    assert closed_at_wait == [True]


def test_a_destination_that_cannot_be_opened_is_refused_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    """No attempt was made, so the refusal carries no attempt count."""
    requests = _serve_in_turn(monkeypatch, _WHOLE)
    destination = tmp_path / "no-such-directory" / "x.tar.gz"

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME._download(_DOWNLOAD_URL, destination)

    message = str(excinfo.value)
    assert message.startswith(f"could not download {_DOWNLOAD_URL}: {destination} cannot be written: ")
    assert "attempt" not in message
    assert requests == []
    assert retry_waits == []


@pytest.mark.parametrize(("code", "reason"), [(503, "Service Unavailable"), (429, "Too Many Requests")])
def test_a_server_error_or_too_many_requests_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float], code: int, reason: str
) -> None:
    requests = _serve_in_turn(monkeypatch, _http_error(code, reason), _WHOLE)
    destination = tmp_path / "x.tar.gz"

    RUNTIME._download(_DOWNLOAD_URL, destination)

    assert destination.read_bytes() == _WHOLE_BODY
    assert len(requests) == 2
    assert retry_waits == [1]


def test_a_not_found_is_refused_on_the_first_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    """A wrong pin URL is content, not transport: no wait, one request, *(1 attempt)*."""
    requests = _serve_in_turn(monkeypatch, _http_error(404, "Not Found"), _WHOLE)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME._download(_DOWNLOAD_URL, tmp_path / "x.tar.gz")

    assert str(excinfo.value) == f"could not download {_DOWNLOAD_URL}: HTTP Error 404: Not Found (1 attempt)"
    assert len(requests) == 1
    assert retry_waits == []


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(
            urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed")),
            id="as-a-urlerror-reason",
        ),
        pytest.param(ssl.SSLCertVerificationError(1, "certificate verify failed"), id="bare"),
    ],
)
def test_a_certificate_that_fails_verification_is_refused_on_the_first_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float], failure: BaseException
) -> None:
    requests = _serve_in_turn(monkeypatch, failure, _WHOLE)

    with pytest.raises(BASE.BuildArtifactsError, match=re.escape("(1 attempt)")) as excinfo:
        RUNTIME._download(_DOWNLOAD_URL, tmp_path / "x.tar.gz")

    assert "certificate verify failed" in str(excinfo.value)
    assert len(requests) == 1
    assert retry_waits == []


def test_a_write_error_from_the_sink_is_retried_three_times_and_refused_with_it_as_the_last_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    """A full disk is an ``OSError`` the retry cannot tell from transport, so it is retried like one."""
    requests = _serve_in_turn(monkeypatch, _WHOLE)

    def full_disk(_source, _sink, _length=0):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(RUNTIME.shutil, "copyfileobj", full_disk)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME._download(_DOWNLOAD_URL, tmp_path / "x.tar.gz")

    assert str(excinfo.value).endswith("No space left on device (4 attempts)")
    assert len(requests) == 4
    assert retry_waits == [1, 2, 3]


class _SinkThatFails(io.BytesIO):
    """A destination whose ``flush`` fails *flush_failures* times, and whose ``close`` fails if *close_fails*."""

    def __init__(self, flush_failures: int = 0, close_fails: bool = False) -> None:
        super().__init__()
        self.flush_failures = flush_failures
        self.close_fails = close_fails

    def flush(self) -> None:
        if self.flush_failures:
            self.flush_failures -= 1
            raise OSError(28, "No space left on device")
        super().flush()

    def close(self) -> None:
        if self.close_fails:
            self.close_fails = False
            raise OSError(5, "Input/output error")
        super().close()


def _open_destination_as(monkeypatch: pytest.MonkeyPatch, destination: Path, sink: io.BytesIO) -> None:
    """``destination.open`` answers *sink*; every other path opens as usual."""
    original = Path.open

    def open_(self, *args, **kwargs):
        return sink if self == destination else original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_)


def test_a_write_error_held_back_by_the_buffer_is_retried_inside_the_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    """The flush is part of the attempt: a deferred write error is retried, not raised bare after it."""
    requests = _serve_in_turn(monkeypatch, _WHOLE)
    destination = tmp_path / "x.tar.gz"
    sink = _SinkThatFails(flush_failures=1)
    _open_destination_as(monkeypatch, destination, sink)

    RUNTIME._download(_DOWNLOAD_URL, destination)

    assert len(requests) == 2
    assert retry_waits == [1]
    assert sink.closed


def test_a_destination_that_cannot_be_closed_is_refused_naming_the_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    """Not a raw ``OSError``: the refusal names the download, and carries no attempt count, since none failed."""
    requests = _serve_in_turn(monkeypatch, _WHOLE)
    destination = tmp_path / "x.tar.gz"
    _open_destination_as(monkeypatch, destination, _SinkThatFails(close_fails=True))

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME._download(_DOWNLOAD_URL, destination)

    message = str(excinfo.value)
    assert (
        message
        == f"could not download {_DOWNLOAD_URL}: {destination} could not be closed: [Errno 5] Input/output error"
    )
    assert len(requests) == 1
    assert retry_waits == []


def test_a_digest_mismatch_is_refused_with_no_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    """The digest check sits outside the attempts: a whole body of the wrong bytes is a pin question."""
    repo_root = _make_runtime_repo(tmp_path)
    wrong = b"not the registry's bytes"
    requests = _serve_in_turn(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(wrong) + wrong)

    with pytest.raises(BASE.BuildArtifactsError, match=re.escape(hashlib.sha256(wrong).hexdigest())):
        RUNTIME.install_elkjs_payload(repo_root)

    assert len(requests) == 1
    assert retry_waits == []


def test_the_committed_pins_carry_the_extension_pack_in_its_order_for_exactly_the_three_tokens() -> None:
    """The pack's ids in its order, one exact release, a build per platform -- its own or universal."""
    pins = RUNTIME.read_runtime_pins(REPO_ROOT)
    manifest = json.loads((REPO_ROOT / "vscode_extension" / "package.json").read_text(encoding="utf-8"))

    assert [entry["id"] for entry in pins["extensions"]] == manifest["extensionPack"]
    assert RUNTIME.read_extension_pack(REPO_ROOT) == manifest["extensionPack"]
    for token in ARCHIVE_TOKENS:
        for _, version, target, digest in RUNTIME.extension_pins(pins, token):
            assert re.fullmatch(r"\d+\.\d+\.\d+", version)
            assert target in (RUNTIME.UNIVERSAL_TARGET, RUNTIME.RUNTIME_PLATFORMS[token]["vscode_target"])
            assert re.fullmatch(r"[0-9a-f]{64}", digest)
    for entry in pins["extensions"]:
        builds = {build["target"] for build in entry["platforms"].values()}
        digests = {build["sha256"] for build in entry["platforms"].values()}
        assert len(digests) == len(builds), f"{entry['id']}: one file per build -- a universal build is one file"


def _drop_extensions(pins: dict) -> None:
    del pins["extensions"]


def _empty_extensions(pins: dict) -> None:
    pins["extensions"] = []


def _rename_first(pins: dict) -> None:
    pins["extensions"][0]["id"] = "Not An Id"


def _pin_first_twice(pins: dict) -> None:
    pins["extensions"].append(json.loads(json.dumps(pins["extensions"][0])))


def _range_the_first(pins: dict) -> None:
    pins["extensions"][0]["version"] = "^1.0.0"


def _drop_a_platform(pins: dict) -> None:
    del pins["extensions"][0]["platforms"]["linux-x64"]


def _foreign_target(pins: dict) -> None:
    pins["extensions"][1]["platforms"]["linux-x64"]["target"] = "win32-x64"


def _bad_digest(pins: dict) -> None:
    pins["extensions"][0]["platforms"]["macos-arm64"]["sha256"] = "ABC"


#: Each way an extension pin can be unfit, and the words its refusal must carry.
_EXTENSION_PIN_DEFECTS = {
    "no-list": (_drop_extensions, "no 'extensions' list"),
    "empty-list": (_empty_extensions, "no 'extensions' list"),
    "not-an-id": (_rename_first, "lowercase publisher.name"),
    "pinned-twice": (_pin_first_twice, "a second time"),
    "a-range": (_range_the_first, "exact X.Y.Z"),
    "a-platform-missing": (_drop_a_platform, "must pin exactly"),
    "another-platforms-build": (_foreign_target, "linux-x64.target must be one of universal, linux-x64"),
    "a-bad-digest": (_bad_digest, "64 lowercase hexadecimal"),
}


@pytest.mark.parametrize("case", sorted(_EXTENSION_PIN_DEFECTS))
def test_an_unfit_extension_pin_is_refused_by_name_before_anything_is_fetched(tmp_path: Path, case: str) -> None:
    mutate, named = _EXTENSION_PIN_DEFECTS[case]
    repo_root = _make_runtime_repo(tmp_path)
    pins = json.loads((repo_root / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
    mutate(pins)
    write_runtime_pins(repo_root, pins)
    fetch = _RuntimeFetcher(fixture_node_body("macos-arm64"), fixture_python_body("macos-arm64"))

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        _build_runtime(repo_root, fetch=fetch)

    assert named in str(excinfo.value)
    assert fetch.urls == [], "the pins are checked whole before the first byte is fetched"


@pytest.mark.parametrize(("target", "query"), [("universal", ""), ("win32-x64", "?targetPlatform=win32-x64")])
def test_the_marketplace_url_names_a_platform_build_only_when_one_is_pinned(target: str, query: str) -> None:
    assert RUNTIME.extension_download_url("example.platform-ext", "1.2.3", target) == (
        "https://marketplace.visualstudio.com/_apis/public/gallery/publishers/example/vsextensions/platform-ext/"
        f"1.2.3/vspackage{query}"
    )


def test_a_gzip_encoded_marketplace_body_is_decoded_and_a_plain_package_is_left_as_it_came(tmp_path: Path) -> None:
    """The endpoint gzips even under ``Accept-Encoding: identity``; what is hashed and stored is the ``.vsix``."""
    package = fixture_vsix_body("example.universal-ext", "universal")
    encoded = tmp_path / "encoded.vsix"
    encoded.write_bytes(gzip.compress(package, mtime=0))
    plain = tmp_path / "plain.vsix"
    plain.write_bytes(package)

    assert RUNTIME.decode_marketplace_package(encoded).read_bytes() == package
    assert RUNTIME.decode_marketplace_package(plain).read_bytes() == package


def test_each_companion_is_stored_gunzipped_under_a_version_free_name_as_the_build_its_platform_pins(
    tmp_path: Path,
) -> None:
    repo_root = _make_runtime_repo(tmp_path)

    runtime = _build_runtime(
        repo_root,
        token="windows-x64",
        fetch=_RuntimeFetcher(fixture_node_body("windows-x64"), fixture_python_body("windows-x64")),
    )

    assert (runtime / "example.universal-ext.vsix").read_bytes() == fixture_vsix_body(
        "example.universal-ext", "universal"
    )
    assert (runtime / "example.platform-ext.vsix").read_bytes() == fixture_vsix_body(
        "example.platform-ext", "win32-x64"
    )
    for package in runtime.glob("*.vsix"):
        assert not re.search(r"\d+\.\d+", package.name), f"{package.name} carries a version"
        assert not any(target in package.name for target in ("win32", "linux", "darwin")), package.name


def test_a_companion_whose_digest_does_not_match_is_refused_and_leaves_dist_runtime_untouched(tmp_path: Path) -> None:
    """Another platform's build served in place of the pinned one is exactly what the pinned digest is for."""
    repo_root = _make_runtime_repo(tmp_path)
    previous = repo_root / "dist" / "runtime"
    previous.mkdir(parents=True)
    (previous / "RUNTIME.json").write_bytes(b"the previous payload's record")
    before = _directory_bytes(previous)
    impostor = gzip.compress(fixture_vsix_body("example.platform-ext", "linux-x64"), mtime=0)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        _build_runtime(
            repo_root,
            fetch=_RuntimeFetcher(fixture_node_body("macos-arm64"), fixture_python_body("macos-arm64"), vsix=impostor),
        )

    message = str(excinfo.value)
    assert "example.universal-ext 1.0.0 (universal)" in message
    assert RUNTIME.RUNTIME_PINS_FILE.as_posix() in message
    assert hashlib.sha256(fixture_vsix_body("example.universal-ext", "universal")).hexdigest() in message
    assert _directory_bytes(previous) == before
    assert not (repo_root / "dist" / "runtime.new").exists()


@pytest.mark.parametrize("token", ARCHIVE_TOKENS)
def test_the_notices_carry_each_payloads_own_licence_text_and_no_likec4(tmp_path: Path, token: str) -> None:
    """Node's ``LICENSE`` and CPython's ``LICENSE.txt``, read out of the payloads.

    On every token, because the three differ where it matters: Node's zip on Windows against
    its tarballs, and CPython's licence at the tree's root on Windows against beside the
    standard library elsewhere. npm's nested ``LICENSE`` must never stand in for Node's.
    """
    repo_root = _make_runtime_repo(tmp_path)

    runtime = _build_runtime(repo_root, token=token)

    notices = (runtime / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    assert notices.startswith("# Third-party notices\n")
    assert "## Node.js 1.2.3" in notices
    assert f"The Node.js licence, as published for {token}." in notices
    assert NPM_LICENCE_DECOY.strip() not in notices, "npm's nested LICENSE is not Node's"
    assert f"## Python {FIXTURE_PYTHON_VERSION}" in notices
    assert f"The CPython licence, as built for {token}." in notices
    assert FIXTURE_PYTHON_BUILD_TAG in notices
    assert "likec4" not in notices.lower(), "the likec4 tree and its closure left the archive"
    assert [line for line in notices.splitlines() if line.startswith("| ")] == [], "no closure table is left"
    assert [line for line in notices.splitlines() if line.startswith("## ")] == [
        "## Node.js 1.2.3",
        f"## Python {FIXTURE_PYTHON_VERSION}",
        f"## elkjs {FIXTURE_ELKJS_VERSION}",
        "## Visual Studio Code extensions",
    ]


def test_the_notices_rederive_each_companions_licence_from_its_own_manifest(tmp_path: Path) -> None:
    """The licence is read out of each staged package here, and looked for in its section.

    Not compared with a transcribed MIT / EPL-2.0: a publisher that relicenses changes the
    package, the package changes the notice, and this reads the package.
    """
    repo_root = _make_runtime_repo(tmp_path)

    runtime = _build_runtime(repo_root)

    notices = (runtime / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    for ident, _, _ in FIXTURE_EXTENSIONS:
        with zipfile.ZipFile(runtime / f"{ident}.vsix") as package:
            manifest = json.loads(package.read("extension/package.json").decode("utf-8"))
            text = package.read("extension/LICENSE.txt").decode("utf-8")
        section = notice_section(notices, ident)
        assert section.splitlines()[0] == f"### `{ident}` {manifest['version']}"
        assert f"Declared licence: {manifest['license']}" in section.splitlines()
        assert text.strip() in section
        assert "from `extension/LICENSE.txt` inside it" in section


def test_two_runtime_builds_write_byte_identical_notices(tmp_path: Path) -> None:
    repo_root = _make_runtime_repo(tmp_path)

    first = (_build_runtime(repo_root) / "THIRD-PARTY-NOTICES.md").read_bytes()
    second = (_build_runtime(repo_root) / "THIRD-PARTY-NOTICES.md").read_bytes()

    assert first == second


def test_a_package_that_carries_no_licence_file_is_named_as_carrying_none(tmp_path: Path) -> None:
    package = tmp_path / "bare.vsix"
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("extension/package.json", json.dumps({"version": "1.0.0"}))

    notice = RUNTIME.read_vsix_notice(package)
    rendered = RUNTIME.render_third_party_notices(
        versions=RuntimeVersions(node_version="1.2.3", python_version="3.11.0", python_build_tag="20000101"),
        node_licence="n",
        python_licence="p",
        extensions=[("example.bare", "1.0.0", "universal", notice)],
        elkjs={"version": "0.9.9", "licence": "EPL-2.0", "text": "e"},
    )

    assert notice == {"version": "1.0.0", "licence": "not declared", "text": "", "source": ""}
    section = notice_section(rendered, "example.bare")
    assert "Declared licence: not declared" in section.splitlines()
    assert "The package carries no licence file." in section


def test_a_licence_text_holding_a_fence_cannot_close_its_own_block() -> None:
    lines = RUNTIME._fenced("before\n```\nafter\r\n")
    assert lines == ["````text", "before", "```", "after", "````"]


def test_a_payload_without_its_licence_file_is_refused_by_name(tmp_path: Path) -> None:
    archive = tmp_path / "node.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        info = tarfile.TarInfo("node-v1.2.3-darwin-arm64/README.md")
        bundle.addfile(info, io.BytesIO(b""))

    with pytest.raises(BASE.BuildArtifactsError, match="holds no LICENSE"):
        RUNTIME.read_node_licence(archive)
    with pytest.raises(BASE.BuildArtifactsError, match="LICENSE.txt"):
        RUNTIME.read_python_licence(tmp_path, "3.11.0", "windows-x64")


def test_a_node_zip_without_its_licence_file_or_that_is_no_zip_is_refused_by_name(tmp_path: Path) -> None:
    """The zip branch Windows takes: npm's nested ``LICENSE`` is not the one directly inside the leading directory."""
    archive = tmp_path / "node.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("node-v1.2.3-win-x64/README.md", "")
        bundle.writestr("node-v1.2.3-win-x64/node_modules/npm/LICENSE", NPM_LICENCE_DECOY)
    with pytest.raises(BASE.BuildArtifactsError, match="node.zip holds no LICENSE"):
        RUNTIME.read_node_licence(archive)

    archive.write_bytes(b"not a zip at all")
    with pytest.raises(BASE.BuildArtifactsError, match="node.zip could not be read for its licence"):
        RUNTIME.read_node_licence(archive)


def _write_vsix(path: Path, members: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        for name, text in members.items():
            bundle.writestr(name, text)
    return path


_VSIX_MANIFEST_MEMBER = ("extension/package.json", json.dumps({"version": "1.0.0", "license": "MIT"}))


@pytest.mark.parametrize(
    "descriptor",
    [
        pytest.param(None, id="no-descriptor"),
        pytest.param("<PackageManifest><Metadata/></PackageManifest>", id="a-descriptor-naming-no-licence"),
        pytest.param("<License>extension/LICENSE.txt</License>", id="a-descriptor-naming-an-absent-member"),
    ],
)
def test_a_vsix_whose_descriptor_names_no_licence_it_holds_falls_back_to_its_top_level_licence_file(
    tmp_path: Path, descriptor: str | None
) -> None:
    """The fallback: the one ``LICENSE*`` at ``extension/``'s root -- never one nested deeper, like a dependency's."""
    members = dict(
        [
            _VSIX_MANIFEST_MEMBER,
            ("extension/node_modules/dependency/LICENSE", "a dependency's licence, not the extension's"),
            ("extension/Licence.md", "the extension's own licence"),
        ]
    )
    if descriptor is not None:
        members["extension.vsixmanifest"] = descriptor
    package = _write_vsix(tmp_path / "fallback.vsix", members)

    assert RUNTIME.read_vsix_notice(package) == {
        "version": "1.0.0",
        "licence": "MIT",
        "text": "the extension's own licence",
        "source": "extension/Licence.md",
    }


@pytest.mark.parametrize(
    "write",
    [
        pytest.param(
            lambda path: _write_vsix(path, {"extension/LICENSE.txt": "a licence with no package beside it"}),
            id="no-package-json",
        ),
        pytest.param(lambda path: path.write_bytes(b"not a zip at all"), id="not-a-zip"),
    ],
)
def test_a_vsix_that_cannot_be_read_is_refused_by_name(tmp_path: Path, write) -> None:
    package = tmp_path / "broken.vsix"
    write(package)

    with pytest.raises(BASE.BuildArtifactsError, match=r"broken\.vsix is not a readable \.vsix"):
        RUNTIME.read_vsix_notice(package)


@pytest.mark.parametrize("token", sorted(RUNTIME.RUNTIME_PLATFORMS))
def test_every_extension_member_name_is_version_and_target_free_and_one_the_sums_reader_accepts(token: str) -> None:
    """Over the committed pins: ``extensions/<publisher>.<name>.vsix`` and nothing else in the name."""
    install = workstation_install_module()
    pins = RUNTIME.read_runtime_pins(REPO_ROOT)
    names = [
        f"{BASE.WORKSTATION_EXTENSIONS_DIRNAME}/{RUNTIME.extension_payload_filename(ident)}"
        for ident, _, _, _ in RUNTIME.extension_pins(pins, token)
    ]
    names.append(RUNTIME.THIRD_PARTY_NOTICES_FILENAME)
    text = "".join(f"{'0' * 64}  {name}\n" for name in names)

    assert [name for _, name in install.parse_sha256sums(text)] == names
    targets = {row["vscode_target"] for row in RUNTIME.RUNTIME_PLATFORMS.values()}
    for name in names:
        assert "\\" not in name and ":" not in name and ".." not in name.split("/"), name
        assert not re.search(r"\d+\.\d+", name), f"{name} carries a version"
        assert not any(target in name for target in (*targets, *RUNTIME.RUNTIME_PLATFORMS)), name


@pytest.mark.parametrize("token", sorted(RUNTIME.RUNTIME_PLATFORMS))
def test_the_record_names_the_build_each_extension_took_for_its_own_platform(tmp_path: Path, token: str) -> None:
    """``RUNTIME.json``'s platform is the archive's token, and each extension build recorded is its own or universal."""
    repo_root = _make_runtime_repo(tmp_path)

    runtime = _build_runtime(repo_root, token=token)

    record = json.loads((runtime / "RUNTIME.json").read_text(encoding="utf-8"))
    assert record["platform_token"] == token
    assert record["extensions"] == [
        {"id": ident, "version": version, "target": fixture_target(ident, token)}
        for ident, version, _ in FIXTURE_EXTENSIONS
    ]
    for entry in record["extensions"]:
        assert entry["target"] in (RUNTIME.UNIVERSAL_TARGET, RUNTIME.RUNTIME_PLATFORMS[token]["vscode_target"])


def _marketplace_version(version: str, target: str | None = None, *, pre_release: bool = False) -> dict:
    entry: dict = {"version": version, "properties": []}
    if pre_release:
        entry["properties"].append({"key": "Microsoft.VisualStudio.Code.PreRelease", "value": "true"})
    if target is not None:
        entry["targetPlatform"] = target
    return entry


def _marketplace_answer() -> dict:
    """An ``extensionquery`` answer for the two fixture extensions, pre-releases newest as measured on the real ones."""
    return {
        "results": [
            {
                "extensions": [
                    {
                        "publisher": {"publisherName": "example"},
                        "extensionName": "universal-ext",
                        "versions": [
                            _marketplace_version("1.1.0", pre_release=True),
                            _marketplace_version("1.0.0"),
                            _marketplace_version("0.9.0"),
                        ],
                    },
                    {
                        "publisher": {"publisherName": "example"},
                        "extensionName": "platform-ext",
                        "versions": [
                            _marketplace_version("3.0.0", "linux-x64", pre_release=True),
                            *(
                                _marketplace_version("2.0.0", target)
                                for target in ("win32-x64", "linux-x64", "darwin-arm64", "linux-arm64", None)
                            ),
                            _marketplace_version("1.0.0"),
                        ],
                    },
                ]
            }
        ]
    }


def _elkjs_registry_metadata(tarball: bytes | None = None) -> dict:
    """What the npm registry answers for the fixture version: the tarball's URL and its sha512 ``integrity``."""
    body = fixture_elkjs_body() if tarball is None else tarball
    return {
        "name": "elkjs",
        "version": FIXTURE_ELKJS_VERSION,
        "dist": {
            "tarball": RUNTIME.elkjs_tarball_url(FIXTURE_ELKJS_VERSION),
            "integrity": "sha512-" + base64.b64encode(hashlib.sha512(body).digest()).decode("ascii"),
        },
    }


class _PinsFetcher:
    """Serves both publishers' sums files and the Marketplace's packages; records the URLs."""

    def __init__(
        self,
        *,
        drop_node_line: str | None = None,
        drop_python_line: str | None = None,
        elkjs_metadata: object = None,
        elkjs_tarball: bytes | None = None,
    ) -> None:
        self.drop_node_line = drop_node_line
        self.drop_python_line = drop_python_line
        self.elkjs_metadata = _elkjs_registry_metadata() if elkjs_metadata is None else elkjs_metadata
        self.elkjs_tarball = fixture_elkjs_body() if elkjs_tarball is None else elkjs_tarball
        self.urls: list[str] = []

    def __call__(self, url: str, destination: Path) -> None:
        self.urls.append(url)
        if url == RUNTIME.elkjs_metadata_url(FIXTURE_ELKJS_VERSION):
            destination.write_text(json.dumps(self.elkjs_metadata), encoding="utf-8", newline="\n")
        elif url.startswith(RUNTIME.NPM_REGISTRY_URL):
            destination.write_bytes(self.elkjs_tarball)
        elif url.endswith("/SHASUMS256.txt"):
            lines = [f"{'1' * 64}  node-v1.2.3-headers.tar.gz"]
            for token in ARCHIVE_TOKENS:
                name = RUNTIME.node_vendor_filename(FIXTURE_NODE_VERSION, token)
                if name != self.drop_node_line:
                    lines.append(f"{hashlib.sha256(fixture_node_body(token)).hexdigest()}  {name}")
            destination.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        elif url.endswith("/SHA256SUMS"):
            names = {
                token: RUNTIME.python_vendor_filename(FIXTURE_PYTHON_VERSION, FIXTURE_PYTHON_BUILD_TAG, token)
                for token in ARCHIVE_TOKENS
            }
            lines = [
                f"{hashlib.sha256(fixture_python_body(token)).hexdigest()}  {name}"
                for token, name in names.items()
                if name != self.drop_python_line
            ]
            destination.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        else:
            destination.write_bytes(_marketplace_body(url))


def _make_pins_repo(tmp_path: Path) -> Path:
    """A checkout whose pins name the fixture Node and CPython releases with stale digests and no extensions."""
    repo_root = tmp_path / "repo"
    write_pin_files(repo_root)
    stale = json.loads((repo_root / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
    for section in ("node", "python"):
        for build in stale[section]["platforms"].values():
            build["sha256"] = "0" * 64
    stale["elkjs"]["sha256"] = "0" * 64
    del stale["extensions"]
    write_runtime_pins(repo_root, stale)
    manifest = repo_root / "vscode_extension" / "package.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        json.dumps({"extensionPack": [ident for ident, _, _ in FIXTURE_EXTENSIONS]}), encoding="utf-8", newline="\n"
    )
    return repo_root


def test_update_pins_transcribes_the_publishers_digests_and_mints_each_companions_newest_release(
    tmp_path: Path,
) -> None:
    """What ``update-pins`` writes is exactly the pins the runtime cases build from."""
    repo_root = _make_pins_repo(tmp_path)
    expected_root = tmp_path / "expected"
    write_pin_files(expected_root)
    expected = json.loads((expected_root / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
    expected["description"] = RUNTIME.RUNTIME_PINS_DESCRIPTION
    fetch = _PinsFetcher()
    asked: list[list[str]] = []

    def query(ids):
        asked.append(list(ids))
        return _marketplace_answer()

    path = RUNTIME.update_runtime_pins(repo_root, query=query, fetch=fetch)

    assert path == repo_root / RUNTIME.RUNTIME_PINS_FILE
    assert json.loads(path.read_text(encoding="utf-8")) == expected
    assert path.read_text(encoding="utf-8").endswith("}\n")
    assert list(json.loads(path.read_text(encoding="utf-8"))) == [
        "description",
        "node",
        "python",
        "elkjs",
        "extensions",
    ]
    assert "likec4" not in path.read_text(encoding="utf-8").lower(), "elkjs is touched, and no likec4"
    assert asked == [["example.universal-ext", "example.platform-ext"]], "the pack's ids, in the pack's order"
    packages = [url for url in fetch.urls if url.startswith(RUNTIME.MARKETPLACE_GALLERY_URL)]
    assert len(packages) == 4, "a universal build is downloaded once; a platform build once per platform"
    assert fetch.urls[:4] == [
        "https://nodejs.org/dist/v1.2.3/SHASUMS256.txt",
        f"{RUNTIME.PYTHON_RELEASE_URL}/{FIXTURE_PYTHON_BUILD_TAG}/SHA256SUMS",
        "https://registry.npmjs.org/elkjs/0.9.9",
        "https://registry.npmjs.org/elkjs/-/elkjs-0.9.9.tgz",
    ], "the elkjs metadata is read before the tarball it vouches for"
    # The round trip: the stages' own reader accepts the written file, and a runtime builds from it.
    assert RUNTIME.read_runtime_pins(repo_root) == expected
    assert sorted(path.name for path in _build_runtime(repo_root).iterdir()) == _RUNTIME_DIRECTORY_LISTING


def _answer_in_the_publishers_own_case() -> dict:
    """The answer with ``publisherName`` and ``extensionName`` as a publisher may capitalise them."""
    answer = _marketplace_answer()
    for extension in answer["results"][0]["extensions"]:
        extension["publisher"]["publisherName"] = "Example"
        extension["extensionName"] = extension["extensionName"].title()
    return answer


def test_update_pins_matches_the_packs_lowercase_ids_to_a_publishers_own_capitals(tmp_path: Path) -> None:
    """VS Code resolves ``publisher.name`` case-insensitively, and the pins keep the pack's spelling."""
    repo_root = _make_pins_repo(tmp_path)
    expected_root = tmp_path / "expected"
    write_pin_files(expected_root)
    expected = json.loads((expected_root / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
    expected["description"] = RUNTIME.RUNTIME_PINS_DESCRIPTION

    path = RUNTIME.update_runtime_pins(
        repo_root, query=lambda ids: _answer_in_the_publishers_own_case(), fetch=_PinsFetcher()
    )

    assert json.loads(path.read_text(encoding="utf-8")) == expected


_SUMS_DIGEST = hashlib.sha256(b"a published file").hexdigest()


@pytest.mark.parametrize(
    "line",
    [
        pytest.param(f"{_SUMS_DIGEST}  node.zip", id="text-mode"),
        pytest.param(f"{_SUMS_DIGEST} *node.zip", id="binary-mode"),
        pytest.param(f"{_SUMS_DIGEST.upper()}  node.zip", id="uppercase-digest"),
        pytest.param(f"{_SUMS_DIGEST.upper()} *node.zip\r", id="uppercase-binary-crlf"),
    ],
)
def test_a_sums_line_is_read_in_each_spelling_a_sums_tool_writes(line: str) -> None:
    """``sha256sum`` marks a binary-mode name ``*``, and a digest may arrive in capitals; the pin is lowercase."""
    sums = "\n".join([f"{'1' * 64}  node.zip.sig", "not a sums line", line, ""])

    assert RUNTIME.published_digest(sums, "node.zip", "https://example.invalid/SUMS") == _SUMS_DIGEST


def test_a_sums_file_naming_the_file_only_beside_a_malformed_digest_is_refused_by_name() -> None:
    sums = f"{'1' * 64}  node.zip.sig\nnot-a-digest  node.zip\n{'2' * 63}  node.zip\n"

    with pytest.raises(BASE.BuildArtifactsError, match=re.escape("https://example.invalid/SUMS lists no node.zip")):
        RUNTIME.published_digest(sums, "node.zip", "https://example.invalid/SUMS")


def test_the_marketplace_query_asks_for_every_version_with_its_properties_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Marketplace query's request body, literally.

    ``flags`` is ``17`` -- ``IncludeVersions`` (``0x1``) and ``IncludeVersionProperties`` (``0x10``) -- and
    ``filterType`` ``7`` is ``ExtensionName``. Without ``0x10`` no version carries its ``properties``,
    :func:`newest_release` reads such a version as a release, and ``update-pins`` would silently pin the newest
    pre-release, as measured on the two Red Hat extensions. The literals are written here, not read off the module.
    """
    answer = json.dumps({"results": []}).encode("utf-8")
    requests = _serve_over_urlopen(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(answer) + answer)

    assert RUNTIME.query_marketplace(["redhat.vscode-yaml", "redhat.vscode-xml"]) == {"results": []}

    ((request, timeout),) = requests
    assert request.full_url == "https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery"
    assert request.get_method() == "POST"
    assert request.get_header("Accept") == "application/json;api-version=3.0-preview.1"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data.decode("utf-8")) == {
        "filters": [
            {
                "criteria": [
                    {"filterType": 7, "value": "redhat.vscode-yaml"},
                    {"filterType": 7, "value": "redhat.vscode-xml"},
                ],
                "pageNumber": 1,
                "pageSize": 2,
                "sortBy": 0,
                "sortOrder": 0,
            }
        ],
        "flags": 17,
    }
    assert timeout == RUNTIME.DOWNLOAD_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"results"', id="cut-off"),
        pytest.param(b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nnot json!", id="not-json"),
        pytest.param(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n[]", id="not-an-object"),
    ],
)
def test_a_marketplace_answer_that_cannot_be_used_is_a_refusal_naming_the_endpoint(
    monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    _serve_over_urlopen(monkeypatch, raw)

    with pytest.raises(BASE.BuildArtifactsError, match=re.escape(f"{RUNTIME.MARKETPLACE_GALLERY_URL}/extensionquery")):
        RUNTIME.query_marketplace(["example.universal-ext"])


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        pytest.param(
            b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nnot json!",
            f"could not query {RUNTIME.MARKETPLACE_GALLERY_URL}/extensionquery: "
            "Expecting value: line 1 column 1 (char 0)",
            id="not-json",
        ),
        pytest.param(
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n[]",
            f"{RUNTIME.MARKETPLACE_GALLERY_URL}/extensionquery answered something that is not an object.",
            id="not-an-object",
        ),
    ],
)
def test_a_marketplace_answer_that_is_not_usable_json_is_refused_on_the_first_attempt(
    monkeypatch: pytest.MonkeyPatch, retry_waits: list[float], raw: bytes, message: str
) -> None:
    """A 200 with bad JSON is content: the decoding sits outside the attempts, and its refusal counts none."""
    requests = _serve_in_turn(monkeypatch, raw, b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME.query_marketplace(["example.universal-ext"])

    assert str(excinfo.value) == message
    assert "attempt" not in str(excinfo.value)
    assert len(requests) == 1
    assert retry_waits == []


def test_a_marketplace_query_cut_off_is_retried(monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]) -> None:
    answer = b'{"results": []}'
    requests = _serve_in_turn(
        monkeypatch,
        b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"results"',
        b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(answer) + answer,
    )

    assert RUNTIME.query_marketplace(["example.universal-ext"]) == {"results": []}
    assert len(requests) == 2
    assert retry_waits == [1]


def test_a_marketplace_query_that_fails_every_time_names_its_attempts(
    monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    _serve_in_turn(monkeypatch, _http_error(502, "Bad Gateway"))

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME.query_marketplace(["example.universal-ext"])

    assert str(excinfo.value) == (
        f"could not query {RUNTIME.MARKETPLACE_GALLERY_URL}/extensionquery: HTTP Error 502: Bad Gateway (4 attempts)"
    )


def test_a_version_that_declares_no_properties_is_a_release() -> None:
    """The Marketplace omits ``properties`` on a version that has none; only a declared pre-release is skipped."""
    extension = {
        "versions": [
            {"version": "2.0.0"},
            {"version": "3.0.0", "properties": None},
            {"version": "4.0.0", "properties": [{"key": "Microsoft.VisualStudio.Code.PreRelease", "value": "True"}]},
        ]
    }

    assert RUNTIME.newest_release(extension, "example.ext") == ("3.0.0", frozenset({"universal"}))


def test_the_newest_release_skips_pre_releases_and_is_decided_by_the_versions_numbers() -> None:
    extension = {
        "versions": [
            _marketplace_version("11.0.0", pre_release=True),
            _marketplace_version("9.0.0"),
            _marketplace_version("10.0.0", "linux-x64"),
            _marketplace_version("10.0.0"),
            _marketplace_version("not-a-version"),
        ]
    }

    assert RUNTIME.newest_release(extension, "example.ext") == ("10.0.0", frozenset({"linux-x64", "universal"}))


def _answer_without_platform_ext() -> dict:
    answer = _marketplace_answer()
    answer["results"][0]["extensions"].pop()
    return answer


def _answer_with_only_pre_releases() -> dict:
    answer = _marketplace_answer()
    answer["results"][0]["extensions"][0]["versions"] = [_marketplace_version("1.1.0", pre_release=True)]
    return answer


def _answer_with_no_build_for_a_platform() -> dict:
    answer = _marketplace_answer()
    answer["results"][0]["extensions"][1]["versions"] = [_marketplace_version("2.0.0", "linux-arm64")]
    return answer


@pytest.mark.parametrize(
    ("answer", "fetch_options", "named"),
    [
        (_answer_without_platform_ext, {}, "answered nothing for example.platform-ext"),
        (_answer_with_only_pre_releases, {}, "publishes no release version of example.universal-ext"),
        (_answer_with_no_build_for_a_platform, {}, "neither a linux-x64 build nor a universal one"),
        (_marketplace_answer, {"drop_node_line": "node-v1.2.3-win-x64.zip"}, "lists no node-v1.2.3-win-x64.zip"),
        (
            _marketplace_answer,
            {
                "drop_python_line": RUNTIME.python_vendor_filename(
                    FIXTURE_PYTHON_VERSION, FIXTURE_PYTHON_BUILD_TAG, "linux-x64"
                )
            },
            f"SHA256SUMS lists no cpython-{FIXTURE_PYTHON_VERSION}+{FIXTURE_PYTHON_BUILD_TAG}-x86_64-unknown-linux-gnu",
        ),
        (lambda: {}, {}, "answered in a shape this cannot read"),
        (lambda: {"results": []}, {}, "answered in a shape this cannot read"),
        (lambda: {"results": [{"extensions": [{"publisher": "example"}]}]}, {}, "answered in a shape this cannot read"),
        (lambda: {"results": [{"extensions": None}]}, {}, "answered in a shape this cannot read"),
    ],
)
def test_update_pins_refuses_by_name_and_leaves_the_committed_pins_untouched(
    tmp_path: Path, answer, fetch_options: dict, named: str
) -> None:
    repo_root = _make_pins_repo(tmp_path)
    before = (repo_root / RUNTIME.RUNTIME_PINS_FILE).read_bytes()

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME.update_runtime_pins(repo_root, query=lambda ids: answer(), fetch=_PinsFetcher(**fetch_options))

    assert named in str(excinfo.value)
    assert (repo_root / RUNTIME.RUNTIME_PINS_FILE).read_bytes() == before


def test_update_pins_needs_the_releases_it_transcribes_named_first(tmp_path: Path) -> None:
    repo_root = _make_pins_repo(tmp_path)
    pins = json.loads((repo_root / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
    pins["node"]["version"] = "22"
    write_runtime_pins(repo_root, pins)
    fetch = _PinsFetcher()

    with pytest.raises(BASE.BuildArtifactsError, match="edit them by hand"):
        RUNTIME.update_runtime_pins(repo_root, query=lambda ids: _marketplace_answer(), fetch=fetch)
    assert fetch.urls == []


# ---------------------------------------------------------------------------
# The retired ``bundled`` key, and the lock the wheelhouse is resolved under
# ---------------------------------------------------------------------------


def test_the_committed_pins_carry_no_bundled_entry_and_the_description_names_none() -> None:
    """The committed pins carry no ``bundled`` entry, and the description names none.

    The specimen generator is built from source, so no pin names a prebuilt copy of it.
    """
    pins = RUNTIME.read_runtime_pins(REPO_ROOT)

    assert RUNTIME.RETIRED_RUNTIME_PINS_KEY not in pins
    for retired in ("bundled", "private", "Carchetype", "SHA256SUMS;"):
        assert retired not in RUNTIME.RUNTIME_PINS_DESCRIPTION, retired


def _runtime_pins_fixture() -> dict:
    """The synthetic pins :func:`write_pin_files` writes, as an object."""
    return {
        "description": "synthetic",
        "node": {
            "version": FIXTURE_NODE_VERSION,
            "platforms": {token: {"sha256": "0" * 64} for token in ARCHIVE_TOKENS},
        },
        "python": {
            "version": FIXTURE_PYTHON_VERSION,
            "build_tag": FIXTURE_PYTHON_BUILD_TAG,
            "platforms": {token: {"sha256": "0" * 64} for token in ARCHIVE_TOKENS},
        },
        "elkjs": {"version": FIXTURE_ELKJS_VERSION, "sha256": "0" * 64},
        "extensions": [
            {
                "id": ident,
                "version": version,
                "platforms": {
                    token: {"target": fixture_target(ident, token), "sha256": "0" * 64} for token in ARCHIVE_TOKENS
                },
            }
            for ident, version, _ in FIXTURE_EXTENSIONS
        ],
    }


def test_a_pins_object_that_still_carries_bundled_is_refused_by_name() -> None:
    """Refused, never ignored: a hand-edited or stale pins file would otherwise pin a wheel nothing reads."""
    assert RUNTIME.check_runtime_pins(_runtime_pins_fixture())
    pins = {**_runtime_pins_fixture(), "bundled": []}

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME.check_runtime_pins(pins)

    message = str(excinfo.value)
    assert "'bundled'" in message and "retired" in message and "python scripts/dev.py artifacts" in message


def test_update_pins_refuses_a_bundled_key_before_anything_is_fetched(tmp_path: Path) -> None:
    repo_root = _make_pins_repo(tmp_path)
    pins = json.loads((repo_root / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
    pins["bundled"] = []
    write_runtime_pins(repo_root, pins)
    before = (repo_root / RUNTIME.RUNTIME_PINS_FILE).read_bytes()
    fetch = _PinsFetcher()

    with pytest.raises(BASE.BuildArtifactsError, match="'bundled', which is retired"):
        RUNTIME.update_runtime_pins(repo_root, query=lambda ids: _marketplace_answer(), fetch=fetch)
    assert fetch.urls == []
    assert (repo_root / RUNTIME.RUNTIME_PINS_FILE).read_bytes() == before


# ---------------------------------------------------------------------------
# The elkjs payload: pinned, staged by `install` and `runtime`, checked by `artifacts`
# ---------------------------------------------------------------------------


def test_the_committed_pins_pin_elkjs_by_version_and_digest() -> None:
    """The committed elkjs pin, by version and digest: one tarball for every platform."""
    pins = RUNTIME.read_runtime_pins(REPO_ROOT)

    assert pins["elkjs"] == {
        "version": "0.12.0",
        "sha256": "c1d7719723e020b10724e3ccbc935696a2884f1e78d361cdd03766309e8e8e2a",
    }
    assert list(pins) == ["description", "node", "python", "elkjs", "extensions"], "update-pins' own key order"
    assert pins["description"] == RUNTIME.RUNTIME_PINS_DESCRIPTION, "the file is update-pins' output"


def test_the_payload_is_the_five_files_the_layout_needs() -> None:
    assert RUNTIME.ELKJS_PAYLOAD_FILES == (
        "LICENSE.md",
        "lib/elk-api.js",
        "lib/elk-worker.min.js",
        "lib/main.js",
        "package.json",
    )
    assert RUNTIME.PACKAGE_ELKJS_DIR.as_posix() == "packages/tools/src/swcraft_tools/writer/diagrams/elkjs"


@pytest.mark.parametrize(
    ("mutate", "named"),
    [
        (lambda pins: pins.pop("elkjs"), "no 'elkjs' object"),
        (lambda pins: pins["elkjs"].update(version="^0.12.0"), "elkjs.version must be an exact X.Y.Z"),
        (lambda pins: pins["elkjs"].update(sha256="ABC"), "elkjs.sha256 must be 64 lowercase"),
    ],
    ids=["absent", "a-range", "a-bad-digest"],
)
def test_an_unfit_elkjs_pin_is_refused_by_name_before_anything_is_fetched(tmp_path: Path, mutate, named: str) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    pins = json.loads((repo_root / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
    mutate(pins)
    write_runtime_pins(repo_root, pins)
    fetch = _RuntimeFetcher(fixture_node_body("macos-arm64"))

    with pytest.raises(BASE.BuildArtifactsError, match=re.escape(named)):
        RUNTIME.install_elkjs_payload(repo_root, fetch=fetch)
    assert fetch.urls == []


def test_install_stages_exactly_the_five_files_of_the_pinned_tarball(tmp_path: Path) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    fetch = _RuntimeFetcher(b"unused")

    payload = RUNTIME.install_elkjs_payload(repo_root, fetch=fetch)

    assert payload == repo_root / RUNTIME.PACKAGE_ELKJS_DIR
    assert fetch.urls == ["https://registry.npmjs.org/elkjs/-/elkjs-0.9.9.tgz"]
    staged = _directory_bytes(payload)
    assert sorted(staged) == list(RUNTIME.ELKJS_PAYLOAD_FILES), "no README, no fourth lib file, no nested tree"
    with tarfile.open(fileobj=io.BytesIO(fixture_elkjs_body())) as bundle:
        for relative, content in staged.items():
            assert content == bundle.extractfile(f"package/{relative}").read(), f"{relative} is not byte for byte"
    assert not payload.with_name("elkjs.incoming").exists()
    assert not payload.with_name("elkjs.previous").exists()
    assert RUNTIME.require_elkjs_payload(repo_root) == payload


def test_install_replaces_a_previous_payload_whole(tmp_path: Path) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    stale = stage_fixture_elkjs_payload(repo_root, version="0.1.0")
    (stale / "lib" / "leftover.js").write_bytes(b"from an older release")

    RUNTIME.install_elkjs_payload(repo_root, fetch=_RuntimeFetcher(b"unused"))

    assert sorted(_directory_bytes(stale)) == list(RUNTIME.ELKJS_PAYLOAD_FILES)
    assert json.loads((stale / "package.json").read_text(encoding="utf-8"))["version"] == FIXTURE_ELKJS_VERSION


def test_a_tarball_whose_digest_is_not_the_pinned_one_is_refused_and_leaves_the_previous_payload(
    tmp_path: Path,
) -> None:
    repo_root = _make_runtime_repo(tmp_path)
    previous = stage_fixture_elkjs_payload(repo_root)
    before = _directory_bytes(previous)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME.install_elkjs_payload(repo_root, fetch=_RuntimeFetcher(b"unused", elkjs=b"not the registry's bytes"))

    message = str(excinfo.value)
    assert "elkjs-0.9.9.tgz from https://registry.npmjs.org/elkjs/-/elkjs-0.9.9.tgz" in message
    assert hashlib.sha256(fixture_elkjs_body()).hexdigest() in message
    assert RUNTIME.RUNTIME_PINS_FILE.as_posix() in message
    assert _directory_bytes(previous) == before
    assert not previous.with_name("elkjs.incoming").exists()


def test_a_tarball_of_another_version_is_refused_even_when_its_digest_is_pinned(tmp_path: Path) -> None:
    """The version check is the second guard: a pins file whose digest and version disagree is a commit's defect."""
    repo_root = _make_runtime_repo(tmp_path)
    body = fixture_elkjs_body(version="0.9.8")
    pins = json.loads((repo_root / RUNTIME.RUNTIME_PINS_FILE).read_text(encoding="utf-8"))
    pins["elkjs"]["sha256"] = hashlib.sha256(body).hexdigest()
    write_runtime_pins(repo_root, pins)
    previous = stage_fixture_elkjs_payload(repo_root)
    before = _directory_bytes(previous)

    with pytest.raises(BASE.BuildArtifactsError, match="declares version '0.9.8'"):
        RUNTIME.install_elkjs_payload(repo_root, fetch=_RuntimeFetcher(b"unused", elkjs=body))

    assert _directory_bytes(previous) == before
    assert not previous.with_name("elkjs.incoming").exists()


def test_a_tarball_missing_a_payload_file_is_refused_by_name(tmp_path: Path) -> None:
    tarball = tmp_path / "elkjs-0.9.9.tgz"
    with tarfile.open(tarball, "w:gz") as bundle:
        info = tarfile.TarInfo("package/lib/main.js")
        bundle.addfile(info, io.BytesIO(b""))

    with pytest.raises(BASE.BuildArtifactsError, match=r"no regular file package/LICENSE\.md"):
        RUNTIME.unpack_elkjs_payload(tarball, tmp_path / "out")


def test_a_runtime_build_stages_the_elkjs_payload_and_notices_it_as_riding_the_wheel(tmp_path: Path) -> None:
    repo_root = _make_runtime_repo(tmp_path)

    runtime = _build_runtime(repo_root)

    assert RUNTIME.require_elkjs_payload(repo_root) == repo_root / RUNTIME.PACKAGE_ELKJS_DIR
    assert sorted(path.name for path in runtime.iterdir()) == _RUNTIME_DIRECTORY_LISTING, "no elkjs file in runtime/"
    notices = (runtime / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    assert "inside the `swcraft-tools`\nwheel it installs" in notices, "the preamble covers the wheel too"
    section = notices.split(f"## elkjs {FIXTURE_ELKJS_VERSION}\n", 1)[1].split("\n## ", 1)[0]
    assert "`swcraft_tools/writer/diagrams/elkjs/`" in section
    assert "`swcraft-tools` wheel" in section
    assert f"Declared licence: {FIXTURE_ELKJS_LICENCE}" in section.splitlines()
    assert "SWCraft distributes it under EPL-2.0. Its licence text, from the `LICENSE.md` file" in section
    assert "Eclipse Public License - v 2.0 (the fixture's text)" in section, "the text is read out of the payload"


def test_a_payload_that_no_longer_offers_epl_is_refused_rather_than_relabelled(tmp_path: Path) -> None:
    tree = stage_fixture_elkjs_payload(tmp_path)
    (tree / "package.json").write_text(
        json.dumps({"version": "1.0.0", "license": "GPL-3.0-or-later"}), encoding="utf-8", newline="\n"
    )

    with pytest.raises(BASE.BuildArtifactsError, match="does not offer EPL-2.0"):
        RUNTIME.read_elkjs_notice(tree)


def test_update_pins_computes_the_elkjs_digest_the_runtime_then_verifies(tmp_path: Path) -> None:
    repo_root = _make_pins_repo(tmp_path)

    RUNTIME.update_runtime_pins(repo_root, query=lambda ids: _marketplace_answer(), fetch=_PinsFetcher())

    pins = RUNTIME.read_runtime_pins(repo_root)
    assert pins["elkjs"] == {
        "version": FIXTURE_ELKJS_VERSION,
        "sha256": hashlib.sha256(fixture_elkjs_body()).hexdigest(),
    }
    RUNTIME.install_elkjs_payload(repo_root, fetch=_RuntimeFetcher(b"unused"))


_FOREIGN_TARBALL_METADATA = {"dist": {"tarball": "https://example.invalid/elkjs.tgz", "integrity": "sha512-x"}}
_SHA1_METADATA = {"dist": {"tarball": "https://registry.npmjs.org/elkjs/-/elkjs-0.9.9.tgz", "integrity": "sha1-abc"}}


@pytest.mark.parametrize(
    ("fetch_options", "named"),
    [
        ({"elkjs_tarball": b"a tarball the registry did not publish"}, "has integrity sha512-"),
        ({"elkjs_metadata": _FOREIGN_TARBALL_METADATA}, "names the tarball 'https://example.invalid/elkjs.tgz'"),
        ({"elkjs_metadata": _SHA1_METADATA}, "publishes no sha512 integrity"),
        ({"elkjs_metadata": ["not", "an", "object"]}, "answered no readable dist.tarball"),
    ],
    ids=["a-tarball-the-integrity-refuses", "a-foreign-tarball-url", "no-sha512", "unreadable-metadata"],
)
def test_update_pins_refuses_an_elkjs_tarball_the_registry_does_not_vouch_for(
    tmp_path: Path, fetch_options: dict, named: str
) -> None:
    repo_root = _make_pins_repo(tmp_path)
    before = (repo_root / RUNTIME.RUNTIME_PINS_FILE).read_bytes()

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        RUNTIME.update_runtime_pins(
            repo_root, query=lambda ids: _marketplace_answer(), fetch=_PinsFetcher(**fetch_options)
        )

    assert named in str(excinfo.value)
    assert (repo_root / RUNTIME.RUNTIME_PINS_FILE).read_bytes() == before


def test_the_elkjs_payload_and_its_sidecars_are_ignored_and_the_sidecars_ship_in_no_archive() -> None:
    entries = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    parent = RUNTIME.PACKAGE_ELKJS_DIR.parent
    names = (
        RUNTIME.PACKAGE_ELKJS_DIRNAME,
        RUNTIME.PACKAGE_ELKJS_STAGING_DIRNAME,
        RUNTIME.PACKAGE_ELKJS_SUPERSEDED_DIRNAME,
    )
    for dirname in names:
        assert f"/{parent.as_posix()}/{dirname}/" in entries
    config = tomllib.loads((REPO_ROOT / "packages" / "tools" / "pyproject.toml").read_text(encoding="utf-8"))
    excluded = config["tool"]["hatch"]["build"]["exclude"]
    package_parent = parent.relative_to(BASE.PACKAGES_DIR / "tools").as_posix()
    for dirname in names[1:]:
        assert f"/{package_parent}/{dirname}" in excluded
    assert f"/{package_parent}/{names[0]}" not in excluded, "the payload itself must ship"
    assert set(names) <= ARTIFACTS.IGNORED_SOURCE_DIRS, "package data the build stages, not a source of it"
    assert RUNTIME.RUNTIME_PINS_FILE.as_posix() in ARTIFACTS.ARTIFACT_SOURCE_FILES, "a bump marks dist/ stale"


@pytest.mark.artifact
def test_the_built_wheel_carries_the_elkjs_payload(tmp_path: Path) -> None:
    """Against a real wheel: the ignored payload under ``writer/diagrams/elkjs/`` ships.

    The payload is staged into the checkout as ``dev.py install`` does (network use here is provisioning, like
    ``python -m build``'s isolated environment) and left there: a build product the developer's install would write.
    """
    RUNTIME.install_elkjs_payload(REPO_ROOT)

    outdir = tmp_path / "wheel"
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(outdir), str(REPO_ROOT / "packages" / "tools")],
        cwd=str(REPO_ROOT),
        check=True,
    )
    (wheel,) = sorted(outdir.glob("swcraft_tools-*.whl"), key=lambda path: path.as_posix())

    prefix = "swcraft_tools/writer/diagrams/elkjs/"
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        carried = sorted(name.removeprefix(prefix) for name in names if name.startswith(prefix))

    assert carried == list(RUNTIME.ELKJS_PAYLOAD_FILES), "the wheel carries exactly the five payload files"
    # The bridge's Node script is committed package data beside the payload; `layout.py` imports it by the path
    # `elkjs/lib/main.js` relative to itself.
    assert "swcraft_tools/writer/diagrams/elk-layout.mjs" in names, "the wheel carries the layout script"
