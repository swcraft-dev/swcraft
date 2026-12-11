"""Tests for ``scripts/build_artifacts.py`` — the local artifact builder.

The builder is split into pure helpers (filename -> kind/name mapping, SHA-256,
manifest assembly, ``SHA256SUMS`` rendering) and orchestration whose every
subprocess call goes through an injectable ``run`` callable. That split is what
lets the expensive-to-reproduce failure modes be tested without executing a real
build:

* a stale wheel from an earlier version must not survive into the manifest;
* a failing sub-build must abort with a non-zero exit and write **no** manifest —
  a half-written manifest describing a partial artifact set is worse than none;
* the extension must always be packaged through ``npm ci`` -> ``clean`` ->
  ``build`` -> ``package``, since ``checkPackagePreconditions()``'s freshness
  guard is only half the protection against shipping a stale bundle.

The one end-to-end case (``@pytest.mark.artifact``) really builds the wheels and
the ``.vsix``; it is deselected from the fast test run and executed only by
``dev.py test-artifacts``.

The runtime payloads, the download retry, the companion extensions and their notices, the pins' update and
the elkjs payload are tested in ``test_runtime_payloads.py``.
"""

from __future__ import annotations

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
import tarfile
import tomllib
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from build_artifacts_support import (
    ARTIFACTS,
    BASE,
    BUILT_AT,
    FIXTURE_EXTENSIONS,
    FIXTURE_WHEEL_TIMESTAMP,
    RUNTIME,
    VERSION,
    FakeRunner,
    fixture_node_body,
    fixture_python_body,
    fixture_vsix_body,
    make_source_repo,
    stage_fixture_elkjs_payload,
    write_pin_files,
)
from mode_bit_support import require_executable_bit
from no_shell_scan import parse_modules, shell_escape_hatch_offenders, shell_keyword_offenders
from repo_paths import REPO_ROOT
from repo_scripts import workstation_install_module
from runtime_payloads_support import (
    FIXTURE_NOTICES,
    FIXTURE_STAMP_MOMENT,
    no_download_retry,  # noqa: F401 - the fixture, found by name
    notice_section,
    write_runtime_payload,
)
from toolchain_install import require_workstation_archive
from windows_newline_support import assert_no_crlf, windows_newline_translation

_SCRIPT_PATH = REPO_ROOT / "scripts" / "build_artifacts.py"

#: The builder's three modules: the entry, its leaf and its runtime payloads; the source-structure checks below
#: parse all three.
_BUILDER_PATHS = (
    _SCRIPT_PATH,
    REPO_ROOT / "scripts" / "artifact_base.py",
    REPO_ROOT / "scripts" / "runtime_payloads.py",
)

#: The agent's system prompt, tracked inside the package hatchling packages.
AGENT_PACKAGE_PROMPT = Path("packages") / "agent" / "src" / "swcraft_agent" / "agent-system-prompt.md"


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "kind"),
    [
        ("swcraft_tools-0.1.0-py3-none-any.whl", "wheel"),
        ("swcraft_mcp-0.1.0.tar.gz", "sdist"),
        ("swcraft-vscode-0.1.0.vsix", "vsix"),
        ("swcraft-guide-0.1.0.zip", "docs"),
    ],
)
def test_artifact_kind(filename: str, kind: str) -> None:
    assert ARTIFACTS.artifact_kind(filename) == kind


def test_artifact_kind_rejects_an_unrecognized_filename() -> None:
    """`.zip` alone is not a kind — the docs rule keys off the *prefix*.

    This is why `artifact_kind` matches `swcraft-guide-`, not `.zip`: a stray
    archive in `dist/` must keep raising rather than be filed as documentation and
    silently gain a manifest entry.
    """
    with pytest.raises(ValueError, match="unrecognized artifact filename"):
        ARTIFACTS.artifact_kind("swcraft_tools-0.1.0.zip")


@pytest.mark.parametrize(
    ("filename", "name"),
    [
        ("swcraft_tools-0.1.0-py3-none-any.whl", "swcraft-tools"),
        ("swcraft_mcp-0.1.0-py3-none-any.whl", "swcraft-mcp"),
        ("swcraft_agent-0.1.0.tar.gz", "swcraft-agent"),
        ("swcraft-vscode-0.1.0.vsix", "swcraft-vscode"),
        ("swcraft-guide-0.1.0.zip", "swcraft-guide"),
    ],
)
def test_artifact_name_reports_the_canonical_distribution_name(filename: str, name: str) -> None:
    assert ARTIFACTS.artifact_name(filename) == name


def test_artifact_name_does_not_strip_a_vsix_length_suffix_off_the_docs_archive() -> None:
    """`.zip` is four characters and `.vsix` is five: a shared branch would mangle it.

    Asserted on a version whose last character survives being over-stripped, so
    the case fails on the length rather than on a name that happens to differ.
    """
    assert ARTIFACTS.artifact_name("swcraft-guide-1.2.3.zip") == "swcraft-guide"


@pytest.mark.parametrize(
    ("kind", "filename", "expected"),
    [
        ("wheel", "swcraft_tools-0.1.0-py3-none-any.whl", "python/swcraft_tools-0.1.0-py3-none-any.whl"),
        ("sdist", "swcraft_tools-0.1.0.tar.gz", "python/swcraft_tools-0.1.0.tar.gz"),
        ("vsix", "swcraft-vscode-0.1.0.vsix", "vscode/swcraft-vscode-0.1.0.vsix"),
        ("docs", "swcraft-guide-0.1.0.zip", "docs/swcraft-guide-0.1.0.zip"),
    ],
)
def test_artifact_relative_path_files_each_kind_in_its_own_directory(kind: str, filename: str, expected: str) -> None:
    assert ARTIFACTS.artifact_relative_path({"kind": kind, "filename": filename}) == expected


def test_artifact_relative_path_refuses_an_unrecognized_kind() -> None:
    """Not defaulted to `dist/vscode/`: SHA256SUMS would point at nothing."""
    with pytest.raises(BASE.BuildArtifactsError, match="unrecognized artifact kind"):
        ARTIFACTS.artifact_relative_path({"kind": "tarball", "filename": "swcraft-0.1.0.tar"})


def test_sha256_file_matches_hashlib(tmp_path: Path) -> None:
    target = tmp_path / "artifact.whl"
    payload = b"x" * (1024 * 1024 + 17)  # spans the reader's chunk boundary
    target.write_bytes(payload)

    assert BASE.sha256_file(target) == hashlib.sha256(payload).hexdigest()


def test_build_manifest_describes_every_artifact(tmp_path: Path) -> None:
    files = []
    for filename in (
        "swcraft-vscode-0.1.0.vsix",
        "swcraft-guide-0.1.0.zip",
        "swcraft_tools-0.1.0-py3-none-any.whl",
        "swcraft_tools-0.1.0.tar.gz",
    ):
        path = tmp_path / filename
        path.write_text(filename, encoding="utf-8")
        files.append(path)

    manifest = ARTIFACTS.build_manifest(
        version="0.1.0",
        git_commit="abc123",
        built_at=datetime(2026, 8, 1, 10, 30, 0, 123456, tzinfo=UTC),
        artifact_paths=files,
        sources={"count": 4, "sha256": "deadbeef"},
    )

    assert manifest["version"] == "0.1.0"
    assert manifest["git_commit"] == "abc123"
    assert manifest["built_at"] == "2026-08-01T10:30:00Z"
    assert manifest[ARTIFACTS.SOURCES_KEY] == {"count": 4, "sha256": "deadbeef"}

    # Sorted by filename, so two builds of the same tree render the same document.
    # `swcraft-g` sorts before `swcraft-v`, which is what puts the docs archive first.
    assert [entry["filename"] for entry in manifest["artifacts"]] == [
        "swcraft-guide-0.1.0.zip",
        "swcraft-vscode-0.1.0.vsix",
        "swcraft_tools-0.1.0-py3-none-any.whl",
        "swcraft_tools-0.1.0.tar.gz",
    ]
    assert [entry["kind"] for entry in manifest["artifacts"]] == ["docs", "vsix", "wheel", "sdist"]
    for entry, path in zip(manifest["artifacts"], sorted(files, key=lambda p: p.name), strict=True):
        assert set(entry) == {"name", "kind", "filename", "sha256", "size"}
        assert entry["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert entry["size"] == path.stat().st_size


# ---------------------------------------------------------------------------
# Artifact staleness (what makes `dev.py test-artifacts` assert against the
# sources on disk rather than against whatever was built last)
# ---------------------------------------------------------------------------


#: The repository's own exclusion list, read rather than transcribed: the
#: freshness derivation is only as good as this file, so the fixtures exercise it.
_VSCODEIGNORE = (REPO_ROOT / BASE.VSCODE_PROJECT / ARTIFACTS.VSCODE_IGNORE_FILENAME).read_text(encoding="utf-8")


def _write_vscodeignore(repo_root: Path) -> None:
    """Give a synthetic repo the real packaging exclusions."""
    target = repo_root / BASE.VSCODE_PROJECT / ARTIFACTS.VSCODE_IGNORE_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_VSCODEIGNORE, encoding="utf-8")
    os.utime(target, (BUILT_AT - 60, BUILT_AT - 60))


def _built_repo(tmp_path: Path) -> tuple[Path, Path, dict[str, object]]:
    """A repo tree with one packaged source file and one built artifact for it.

    The real ``.vscodeignore`` is written *before* the manifest, so the recorded
    source inventory describes the same tree every case below then edits. A test
    that adds a file afterwards is exercising an addition (which the mtime scan
    reports); the deletion cases need the inventory.
    """
    repo_root = tmp_path / "repo"
    source = repo_root / "packages" / "tools" / "src" / "swcraft_tools" / "writer.py"
    source.parent.mkdir(parents=True)
    source.write_text("# source\n", encoding="utf-8")
    _write_vscodeignore(repo_root)

    dist_root = repo_root / BASE.DIST_DIRNAME
    wheel = dist_root / ARTIFACTS.PYTHON_DIRNAME / f"swcraft_tools-{VERSION}-py3-none-any.whl"
    wheel.parent.mkdir(parents=True)
    wheel.write_text("wheel", encoding="utf-8")
    os.utime(wheel, (BUILT_AT, BUILT_AT))
    os.utime(source, (BUILT_AT - 60, BUILT_AT - 60))

    manifest = ARTIFACTS.build_manifest(
        version=VERSION,
        git_commit="abc123",
        built_at=datetime(2026, 8, 1, 10, 30, tzinfo=UTC),
        artifact_paths=[wheel],
        sources=ARTIFACTS.source_inventory(repo_root),
    )
    return repo_root, dist_root, manifest


def test_stale_artifact_source_reports_nothing_when_the_artifacts_are_newer(tmp_path: Path) -> None:
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    assert ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) is None


def test_stale_artifact_source_names_a_source_edited_after_the_build(tmp_path: Path) -> None:
    """A source edited after the build makes the artifacts stale, whatever the manifest's version says.

    The defect this exists for: the version in `manifest.json` is a constant for the whole of
    development, so "the version matches" accepted wheels built from older sources and
    `dev.py test-artifacts` asserted against code it never packaged — and reported green.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    source = repo_root / "packages" / "tools" / "src" / "swcraft_tools" / "writer.py"
    os.utime(source, (BUILT_AT + 60, BUILT_AT + 60))

    assert (
        ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) == "packages/tools/src/swcraft_tools/writer.py"
    )


def test_stale_artifact_source_watches_the_extension_sources_too(tmp_path: Path) -> None:
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    extension_source = repo_root / BASE.VSCODE_PROJECT / "src" / "extension.ts"
    extension_source.parent.mkdir(parents=True)
    extension_source.write_text("// source\n", encoding="utf-8")
    os.utime(extension_source, (BUILT_AT + 60, BUILT_AT + 60))

    assert ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) == "vscode_extension/src/extension.ts"


@pytest.mark.parametrize("relative", ["package-lock.json", "tsconfig.json", ".vscodeignore"])
def test_stale_artifact_source_watches_the_vsix_packaging_inputs(relative: str, tmp_path: Path) -> None:
    """A change to the `.vsix` packaging inputs makes the extension stale.

    The `.vsix` is not built from `src/` alone: `npm ci` restores the locked dependency tree,
    `tsc`/esbuild read the TypeScript configuration, and vsce honours the packaging exclusions. A
    change confined to one of those (a dependency bump, an exclusion edit) would otherwise leave the
    packaged extension judged fresh.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    packaging_input = repo_root / BASE.VSCODE_PROJECT / relative
    packaging_input.parent.mkdir(parents=True, exist_ok=True)
    packaging_input.write_text("{}\n", encoding="utf-8")
    os.utime(packaging_input, (BUILT_AT + 60, BUILT_AT + 60))

    assert ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) == f"vscode_extension/{relative}"


@pytest.mark.parametrize("relative", ["media/icon.svg", "README.md", "biome.json"])
def test_stale_artifact_source_watches_files_that_only_ship_in_the_vsix(relative: str, tmp_path: Path) -> None:
    """A file that only ships in the `.vsix` is watched: the set is derived from `.vscodeignore`.

    The defect this exists for: the freshness set was a hand-list of *build* inputs, so an icon, a
    README or a bundled config -- packaged verbatim, read by no build step -- could change with the
    `.vsix` still judged fresh, and `dev.py test-artifacts` would reuse yesterday's archive.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    packaged = repo_root / BASE.VSCODE_PROJECT / relative
    packaged.parent.mkdir(parents=True, exist_ok=True)
    packaged.write_text("shipped\n", encoding="utf-8")
    os.utime(packaged, (BUILT_AT + 60, BUILT_AT + 60))

    assert ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) == f"vscode_extension/{relative}"


def test_stale_artifact_source_ignores_extension_files_that_are_not_packaged(tmp_path: Path) -> None:
    """A touched extension file that is not packaged forces no rebuild.

    `.vscodeignore` is the authority in both directions: a debug launch config neither ships nor
    builds anything.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    excluded = repo_root / BASE.VSCODE_PROJECT / ".vscode" / "launch.json"
    excluded.parent.mkdir(parents=True, exist_ok=True)
    excluded.write_text("{}\n", encoding="utf-8")
    os.utime(excluded, (BUILT_AT + 60, BUILT_AT + 60))

    assert ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) is None


def test_stale_artifact_source_notices_a_packaged_source_that_was_deleted(tmp_path: Path) -> None:
    """A packaged source deleted after the build makes the artifacts stale.

    The defect this exists for: mtimes can only compare files that are still there. A module or
    asset *deleted* after the build leaves no path to be found newer than anything, so the wheels and
    the `.vsix` — which still carry the removed code — were judged current and `dev.py
    test-artifacts` reused them.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    (repo_root / "packages" / "tools" / "src" / "swcraft_tools" / "writer.py").unlink()

    stale = ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root)

    assert stale is not None
    assert "packaged sources changed" in stale


def test_stale_artifact_source_notices_a_packaged_file_that_was_renamed(tmp_path: Path) -> None:
    """A rename with the mtime carried over makes the artifacts stale.

    A rename by `cp -p` or an archive restore changes no content and ages nothing — only the inventory
    sees it.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    source = repo_root / "packages" / "tools" / "src" / "swcraft_tools" / "writer.py"
    renamed = source.with_name("mutations.py")
    source.rename(renamed)
    os.utime(renamed, (BUILT_AT - 60, BUILT_AT - 60))

    assert ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) is not None


def test_stale_artifact_source_notices_a_content_edit_that_did_not_age_the_file(tmp_path: Path) -> None:
    """A content edit that did not age the file makes the artifacts stale.

    The defect this exists for: the inventory used to fingerprint the source *paths* only, so content
    freshness rested entirely on mtimes -- and an mtime is not a truthful record of content. `cp -p`,
    an archive or worktree restore, a checkout that rewinds a file, or a coarse-granularity filesystem
    all reproduce an edit with an unchanged (here: deliberately older) timestamp, and `dev.py
    test-artifacts` would install wheels built from different code.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    source = repo_root / "packages" / "tools" / "src" / "swcraft_tools" / "writer.py"
    source.write_text("# edited, same length as before\n", encoding="utf-8")
    os.utime(source, (BUILT_AT - 60, BUILT_AT - 60))

    stale = ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root)

    assert stale is not None
    assert "packaged sources changed" in stale


def test_source_inventory_moves_when_a_packaged_file_s_content_changes(tmp_path: Path) -> None:
    """The fingerprint moves with a packaged file's bytes, independent of any mtime.

    Same path, same file count, different bytes must be a different digest.
    """
    repo_root, _, _ = _built_repo(tmp_path)
    before = ARTIFACTS.source_inventory(repo_root)
    source = repo_root / "packages" / "tools" / "src" / "swcraft_tools" / "writer.py"
    source.write_text("# different content\n", encoding="utf-8")

    after = ARTIFACTS.source_inventory(repo_root)

    assert after["count"] == before["count"]
    assert after["sha256"] != before["sha256"]


def test_source_inventory_ignores_mtimes(tmp_path: Path) -> None:
    """The negative control: touching a file does not move the inventory.

    Touching changes nothing about what was packaged (the mtime scan owns that question, and it is the
    one that can name the file).
    """
    repo_root, _, _ = _built_repo(tmp_path)
    before = ARTIFACTS.source_inventory(repo_root)
    os.utime(repo_root / "packages" / "tools" / "src" / "swcraft_tools" / "writer.py", (BUILT_AT + 600, BUILT_AT + 600))

    assert ARTIFACTS.source_inventory(repo_root) == before


def test_stale_artifact_source_treats_a_manifest_without_an_inventory_as_stale(tmp_path: Path) -> None:
    """A manifest without a source inventory is stale.

    A `dist/` built before the inventory existed cannot answer the deletion question at all. One
    rebuild is cheaper than an acceptance run against artifacts nothing can verify.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    del manifest[ARTIFACTS.SOURCES_KEY]

    stale = ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root)

    assert stale is not None
    assert "no packaged-source inventory" in stale


def test_source_inventory_covers_the_same_set_the_freshness_scan_walks(tmp_path: Path) -> None:
    """The inventory watches the same file set the mtime scan walks.

    One derivation, not two: a different set would leave a deletion outside it unreported.
    """
    repo_root, _, _ = _built_repo(tmp_path)
    inventory = ARTIFACTS.source_inventory(repo_root)

    assert inventory["count"] == len(ARTIFACTS.collect_artifact_sources(repo_root))
    assert ARTIFACTS.source_inventory(repo_root) == inventory, "the fingerprint must be stable"


def test_source_inventory_ignores_a_file_that_is_not_packaged(tmp_path: Path) -> None:
    """The negative control: a file the `.vsix` never ships does not move the fingerprint.

    Adding it (and so also removing it) leaves the inventory as it was.
    """
    repo_root, _, _ = _built_repo(tmp_path)
    before = ARTIFACTS.source_inventory(repo_root)
    excluded = repo_root / BASE.VSCODE_PROJECT / ".vscode" / "launch.json"
    excluded.parent.mkdir(parents=True, exist_ok=True)
    excluded.write_text("{}\n", encoding="utf-8")

    assert ARTIFACTS.source_inventory(repo_root) == before


def test_packaged_vscode_files_covers_the_repository_extension() -> None:
    """The packaged-file derivation holds for the real extension project, not a fixture."""
    packaged = {
        path.relative_to(REPO_ROOT / BASE.VSCODE_PROJECT).as_posix()
        for path in ARTIFACTS.packaged_vscode_files(REPO_ROOT)
    }

    assert {"package.json", "README.md", "biome.json", "media/icon.svg"} <= packaged
    assert not [name for name in packaged if name.startswith(("src/", "out/", "node_modules/", ".vscode/"))]


@pytest.mark.parametrize(
    ("relative", "packaged"),
    [
        ("package.json", True),
        ("media/icon.svg", True),
        ("scripts/tsc.mjs", True),
        ("src/extension.ts", False),
        (".vscode/launch.json", False),
        ("src/deep/nested/thing.ts", False),
        ("fixtures/agents/copilot-instructions.md", False),
        ("dist/extension.js.map", False),
        ("tsconfig.json", False),
    ],
)
def test_is_packaged_follows_the_vscodeignore_globs(relative: str, packaged: bool) -> None:
    rules = ARTIFACTS.parse_vscodeignore(_VSCODEIGNORE)
    assert ARTIFACTS.is_packaged(relative, rules) is packaged


def test_parse_vscodeignore_skips_comments_and_honours_negation() -> None:
    rules = ARTIFACTS.parse_vscodeignore("# a comment\n\nfixtures/**\n!fixtures/keep.json\n")

    assert rules == [("fixtures/**", False), ("fixtures/keep.json", True)]
    assert ARTIFACTS.is_packaged("fixtures/drop.json", rules) is False
    assert ARTIFACTS.is_packaged("fixtures/keep.json", rules) is True


def test_stale_artifact_source_ignores_build_output_and_caches(tmp_path: Path) -> None:
    """Build output and caches never make the artifacts stale.

    A `__pycache__` written by the very test run asking the question would otherwise make every
    artifact set permanently stale.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    for relative in (
        BASE.PACKAGES_DIR / "tools" / "src" / "swcraft_tools" / "__pycache__" / "writer.cpython-311.pyc",
        BASE.PACKAGES_DIR / "tools" / "src" / "swcraft_tools.egg-info" / "PKG-INFO",
        Path(BASE.VSCODE_PROJECT) / "src" / "node_modules" / "pkg" / "index.js",
    ):
        noise = repo_root / relative
        noise.parent.mkdir(parents=True, exist_ok=True)
        noise.write_text("noise", encoding="utf-8")
        os.utime(noise, (BUILT_AT + 60, BUILT_AT + 60))

    assert ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) is None


def test_stale_artifact_source_reports_nothing_when_no_artifact_is_on_disk(tmp_path: Path) -> None:
    """With no artifact on disk, the freshness check reports nothing.

    Absence is the caller's own (earlier) condition; this function only answers the freshness
    question, and must not claim staleness it cannot see.
    """
    repo_root, dist_root, manifest = _built_repo(tmp_path)
    (dist_root / ARTIFACTS.PYTHON_DIRNAME / f"swcraft_tools-{VERSION}-py3-none-any.whl").unlink()

    assert ARTIFACTS.stale_artifact_source(dist_root, manifest, repo_root) is None


def test_format_sha256sums_uses_coreutils_format_with_dist_relative_paths() -> None:
    entries = [
        {"kind": "vsix", "filename": "swcraft-vscode-0.1.0.vsix", "sha256": "cc"},
        {"kind": "wheel", "filename": "swcraft_tools-0.1.0-py3-none-any.whl", "sha256": "aa"},
        {"kind": "sdist", "filename": "swcraft_tools-0.1.0.tar.gz", "sha256": "bb"},
    ]

    assert ARTIFACTS.format_sha256sums(entries) == (
        "aa  python/swcraft_tools-0.1.0-py3-none-any.whl\n"
        "bb  python/swcraft_tools-0.1.0.tar.gz\n"
        "cc  vscode/swcraft-vscode-0.1.0.vsix\n"
    )


def test_write_manifest_emits_lf_even_where_the_platform_would_translate(tmp_path: Path) -> None:
    """``write_manifest`` writes LF bytes even where the platform would translate them.

    ``SHA256SUMS`` is consumed by ``sha256sum -c``, and a CRLF one fails on the machine that checks it:
    coreutils reads the trailing ``\r`` as part of the filename and reports "No such file or
    directory". ``manifest.json`` travels beside it and is compared across builds.

    The bytes are the assertion, not the keyword -- on Linux ``newline=None``
    already writes LF, so :func:`windows_newline_translation` supplies the
    translating platform. ``write_manifest`` opens two files, which is the case
    a source `grep` would get wrong: naming the keyword on one of them and not
    the other still fails here.
    """
    dist_root = tmp_path / "dist"
    dist_root.mkdir()
    manifest = {
        "version": "1.2.3",
        "artifacts": [
            {"kind": "wheel", "filename": "swcraft_tools-1.2.3-py3-none-any.whl", "sha256": "aa"},
            {"kind": "vsix", "filename": "swcraft-vscode-1.2.3.vsix", "sha256": "bb"},
        ],
    }

    with windows_newline_translation():
        manifest_path = ARTIFACTS.write_manifest(dist_root, manifest)

    assert_no_crlf(manifest_path, what="the written manifest.json")
    sums = assert_no_crlf(dist_root / ARTIFACTS.SHA256SUMS_FILENAME, what="the written SHA256SUMS")
    assert sums == ARTIFACTS.format_sha256sums(manifest["artifacts"]).encode("utf-8")


def test_read_version_reads_the_single_source_of_truth(tmp_path: Path) -> None:
    repo_root = make_source_repo(tmp_path, version="1.2.3")

    assert ARTIFACTS.read_version(repo_root) == "1.2.3"


def test_read_version_reports_a_version_module_with_no_literal(tmp_path: Path) -> None:
    repo_root = make_source_repo(tmp_path)
    (repo_root / ARTIFACTS.VERSION_MODULE).write_text("__version__ = str(1)\n", encoding="utf-8")

    with pytest.raises(BASE.BuildArtifactsError, match="__version__"):
        ARTIFACTS.read_version(repo_root)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def test_build_all_writes_the_manifest_and_sha256sums(tmp_path: Path) -> None:
    repo_root = make_source_repo(tmp_path)
    runner = FakeRunner(repo_root)

    manifest_path = ARTIFACTS.build_all(repo_root, run=runner, npm="npm")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["version"] == VERSION
    assert {entry["filename"] for entry in manifest["artifacts"]} == {
        f"swcraft_tools-{VERSION}-py3-none-any.whl",
        f"swcraft_tools-{VERSION}.tar.gz",
        f"swcraft_mcp-{VERSION}-py3-none-any.whl",
        f"swcraft_mcp-{VERSION}.tar.gz",
        f"swcraft_agent-{VERSION}-py3-none-any.whl",
        f"swcraft_agent-{VERSION}.tar.gz",
        f"swcraft_specimens-{VERSION}-py3-none-any.whl",
        f"swcraft_specimens-{VERSION}.tar.gz",
        f"swcraft-vscode-{VERSION}.vsix",
        f"swcraft-guide-{VERSION}.zip",
    }

    sums = (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.SHA256SUMS_FILENAME).read_text(encoding="utf-8")
    assert len(sums.splitlines()) == len(manifest["artifacts"])
    assert f"vscode/swcraft-vscode-{VERSION}.vsix" in sums
    assert f"docs/swcraft-guide-{VERSION}.zip" in sums

    # The .vsix is moved out of the extension project into dist/vscode/.
    assert not list((repo_root / BASE.VSCODE_PROJECT).glob("*.vsix"))
    assert (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.VSCODE_DIRNAME / f"swcraft-vscode-{VERSION}.vsix").is_file()


def test_extension_is_packaged_through_npm_ci_clean_package(tmp_path: Path) -> None:
    repo_root = make_source_repo(tmp_path)
    runner = FakeRunner(repo_root)

    ARTIFACTS.build_all(repo_root, run=runner, npm="npm")

    assert runner.npm_calls == [list(step) for step in ARTIFACTS.NPM_PACKAGE_SEQUENCE]
    assert runner.npm_calls == [["ci"], ["run", "clean"], ["run", "package"]], (
        "the .vsix must always be built from the checked-out sources against the locked "
        "dependency tree — dropping ci or clean lets a stale bundle ship (`run package` "
        "rebuilds the bundle itself, which is why there is no separate `run build` step)"
    )


def test_a_package_run_that_produces_no_vsix_fails_with_a_named_error(tmp_path: Path) -> None:
    """`npm run package` exiting 0 without writing a .vsix must not pass silently."""
    repo_root = make_source_repo(tmp_path)
    runner = FakeRunner(repo_root, package_effect=lambda: None)  # the package step produces nothing

    with pytest.raises(BASE.BuildArtifactsError, match="produced no .vsix"):
        ARTIFACTS.build_vscode_artifact(repo_root, repo_root / BASE.DIST_DIRNAME, run=runner, npm="npm")


def test_two_vsix_files_after_packaging_fail_rather_than_pick_one(tmp_path: Path) -> None:
    """Which of two archives is *the* artifact is not something to guess."""
    repo_root = make_source_repo(tmp_path)
    project_root = repo_root / BASE.VSCODE_PROJECT

    def two_vsix_files() -> None:
        for name in (f"swcraft-vscode-{VERSION}.vsix", "swcraft-vscode-other.vsix"):
            (project_root / name).write_text("vsix", encoding="utf-8")

    runner = FakeRunner(repo_root, package_effect=two_vsix_files)

    with pytest.raises(BASE.BuildArtifactsError) as error:
        ARTIFACTS.build_vscode_artifact(repo_root, repo_root / BASE.DIST_DIRNAME, run=runner, npm="npm")

    assert "exactly one .vsix" in str(error.value)
    assert "swcraft-vscode-other.vsix" in str(error.value), "the message must name what it found"


def test_main_reports_an_os_error_in_the_error_shape_rather_than_a_traceback(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """A full disk or an unwritable dist/ is a failure, not a stack trace."""
    repo_root = make_source_repo(tmp_path)

    def explode(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ARTIFACTS, "build_all", explode)

    assert ARTIFACTS.main(["--repo-root", str(repo_root)]) == 1
    assert "Error: " in capsys.readouterr().err


def test_the_builder_never_passes_shell_to_a_subprocess_call() -> None:
    """The repo-wide no-shell rule (moon ``command:`` and Windows PowerShell 5.x), asserted on the AST.

    Any ``shell=`` keyword is refused, ``shell=False`` included (stricter than ``dev.py``'s check). AST-based
    rather than a substring scan, so the modules can keep documenting the rule in prose. It reads the
    three modules of :data:`_BUILDER_PATHS` and nothing else: a script outside them, and a shell started some way
    other than a ``shell=`` keyword or the escape hatches the next test names, are not reached.
    """
    trees = parse_modules(_BUILDER_PATHS, REPO_ROOT)
    offenders = [f"{name}:{line}" for name, line in shell_keyword_offenders(trees, strict=True)]
    assert offenders == [], f"the builder passes shell= at {offenders}"


def test_the_builder_calls_no_shell_escape_hatch() -> None:
    """No ``os.system``/``os.popen``/``subprocess.getoutput``/``getstatusoutput`` call in the builder's modules.

    The scan ``test_dev_script.py::TestNoShellUsage`` holds ``dev.py`` to; a hatch imported by bare name
    (``from os import system``) is not reached.
    """
    trees = parse_modules(_BUILDER_PATHS, REPO_ROOT)
    offenders = [f"{name}:{line} {attr}" for name, line, attr in shell_escape_hatch_offenders(trees)]
    assert offenders == [], f"shell escape hatches in the builder: {offenders}"


def test_stale_dist_from_an_earlier_version_leaves_no_foreign_wheel_in_the_manifest(
    tmp_path: Path,
) -> None:
    repo_root = make_source_repo(tmp_path)
    stale = repo_root / BASE.DIST_DIRNAME / ARTIFACTS.PYTHON_DIRNAME / "swcraft_tools-0.0.9-py3-none-any.whl"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale wheel from an earlier version", encoding="utf-8")
    stale_vsix = repo_root / BASE.DIST_DIRNAME / ARTIFACTS.VSCODE_DIRNAME / "swcraft-vscode-0.0.9.vsix"
    stale_vsix.parent.mkdir(parents=True)
    stale_vsix.write_text("stale vsix", encoding="utf-8")

    manifest_path = ARTIFACTS.build_all(repo_root, run=FakeRunner(repo_root), npm="npm")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    filenames = [entry["filename"] for entry in manifest["artifacts"]]
    assert not any("0.0.9" in filename for filename in filenames), filenames
    assert not stale.exists()
    assert not stale_vsix.exists()


def test_a_stale_vsix_in_the_extension_project_is_removed_before_packaging(tmp_path: Path) -> None:
    # vsce writes the .vsix into the (gitignored) project root; a leftover from an
    # earlier version would otherwise make the "exactly one .vsix" glob ambiguous.
    repo_root = make_source_repo(tmp_path)
    (repo_root / BASE.VSCODE_PROJECT / "swcraft-vscode-0.0.9.vsix").write_text("stale", encoding="utf-8")

    manifest_path = ARTIFACTS.build_all(repo_root, run=FakeRunner(repo_root), npm="npm")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    vsix_entries = [entry for entry in manifest["artifacts"] if entry["kind"] == "vsix"]
    assert [entry["filename"] for entry in vsix_entries] == [f"swcraft-vscode-{VERSION}.vsix"]


def test_a_failing_sub_build_aborts_and_writes_no_manifest(tmp_path: Path) -> None:
    repo_root = make_source_repo(tmp_path)
    runner = FakeRunner(repo_root, fail_on=lambda argv: argv[-1].endswith("mcp"))

    with pytest.raises(subprocess.CalledProcessError):
        ARTIFACTS.build_all(repo_root, run=runner, npm="npm")

    dist_root = repo_root / BASE.DIST_DIRNAME
    assert not (dist_root / ARTIFACTS.MANIFEST_FILENAME).exists()
    assert not (dist_root / ARTIFACTS.SHA256SUMS_FILENAME).exists()
    # The extension is never even reached once a Python build fails.
    assert runner.npm_calls == []


def test_a_failing_npm_step_aborts_and_writes_no_manifest(tmp_path: Path) -> None:
    repo_root = make_source_repo(tmp_path)
    runner = FakeRunner(repo_root, fail_on=lambda argv: argv[:3] == ["npm", "run", "package"])

    with pytest.raises(subprocess.CalledProcessError):
        ARTIFACTS.build_all(repo_root, run=runner, npm="npm")

    assert not (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.MANIFEST_FILENAME).exists()


def test_main_reports_a_failing_sub_build_with_a_non_zero_exit(tmp_path, monkeypatch, capsys) -> None:
    repo_root = make_source_repo(tmp_path)

    def failing_build_all(*_args, **_kwargs):
        raise subprocess.CalledProcessError(3, ["python", "-m", "build", "tools"])

    monkeypatch.setattr(ARTIFACTS, "build_all", failing_build_all)

    assert ARTIFACTS.main(["--repo-root", str(repo_root)]) == 3
    assert "build step failed" in capsys.readouterr().err
    assert not (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.MANIFEST_FILENAME).exists()


def test_main_reports_a_missing_npm_actionably(tmp_path, monkeypatch, capsys) -> None:
    repo_root = make_source_repo(tmp_path)
    monkeypatch.setattr(ARTIFACTS.shutil, "which", lambda _name: None)

    assert ARTIFACTS.main(["--repo-root", str(repo_root)]) == 1
    assert "npm was not found on PATH" in capsys.readouterr().err


def test_main_succeeds_and_prints_the_manifest_path(tmp_path, monkeypatch, capsys) -> None:
    repo_root = make_source_repo(tmp_path)
    monkeypatch.setattr(ARTIFACTS, "build_all", lambda *_a, **_k: repo_root / "dist" / "manifest.json")

    assert ARTIFACTS.main(["--repo-root", str(repo_root)]) == 0
    assert "manifest.json" in capsys.readouterr().out


def _write_wheel(path: Path, metadata: str | None = None, files: dict[str, str] | None = None) -> Path:
    """A real (tiny) wheel at *path*: ``<name>-<version>.dist-info/METADATA`` and *files*, by member name.

    ``require_swcraft_wheels`` reads it as a zip and the notices' *Python packages* section reads its
    ``METADATA``. *metadata* defaults to a name and a version and no licence field.
    """
    name, version = path.name.split("-")[:2]
    dist_info = f"{name}-{version}.dist-info"
    if metadata is None:
        metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(zipfile.ZipInfo(f"{dist_info}/METADATA", date_time=FIXTURE_WHEEL_TIMESTAMP), metadata)
        for member, text in sorted((files or {}).items()):
            archive.writestr(zipfile.ZipInfo(member, date_time=FIXTURE_WHEEL_TIMESTAMP), text)
    return path


_THIRD_PARTY_CLOSURE = (
    "lxml-6.1.3-cp311-cp311-macosx_11_0_arm64.whl",
    "pyyaml-6.0.3-py3-none-any.whl",
)


def _make_workstation_repo(
    tmp_path: Path,
    version: str = VERSION,
    *,
    stamp: dict | None = None,
    third_party: tuple[str, ...] = _THIRD_PARTY_CLOSURE,
    vsix: bool = True,
    wheelhouse: bool = True,
    wheelhouse_swcraft: bool = True,
    runtime: bool = True,
) -> Path:
    """A checkout whose ``dist/`` already holds everything the archive composes.

    The builder downloads and builds nothing: it copies ``scripts/workstation/``, the ``.vsix``, ``dist/wheelhouse/``
    and ``dist/runtime/``'s payload into one zip, so this fixture writes those and no runner is injected in this
    section. The runtime payloads are what :func:`write_runtime_payload` leaves.
    """
    repo_root = tmp_path / "repo"
    version_module = repo_root / ARTIFACTS.VERSION_MODULE
    version_module.parent.mkdir(parents=True)
    version_module.write_text(f'__version__ = "{version}"\n', encoding="utf-8", newline="\n")

    scripts = repo_root / BASE.WORKSTATION_SCRIPTS_DIR
    scripts.mkdir(parents=True)
    (scripts / "README.md").write_text("# SWCraft\n\nUnpacked archive.\n", encoding="utf-8", newline="\n")
    (scripts / "install.py").write_text("print('installer')\n", encoding="utf-8", newline="\n")
    (scripts / "swcraft_install.cmd").write_text("@echo off\npy -3.11 install.py %*\n", encoding="utf-8", newline="\n")
    (scripts / "swcraft_install.sh").write_text(
        '#!/bin/sh\nexec python3.11 install.py "$@"\n', encoding="utf-8", newline="\n"
    )

    dist_root = repo_root / BASE.DIST_DIRNAME
    for distribution in ARTIFACTS.SWCRAFT_DISTRIBUTIONS:
        _write_wheel(dist_root / ARTIFACTS.PYTHON_DIRNAME / f"{distribution}-{version}-py3-none-any.whl")

    (dist_root / ARTIFACTS.VSCODE_DIRNAME).mkdir(parents=True, exist_ok=True)
    if vsix:
        (dist_root / ARTIFACTS.VSCODE_DIRNAME / f"swcraft-vscode-{version}.vsix").write_text(
            "vsix", encoding="utf-8", newline="\n"
        )

    if wheelhouse:
        directory = dist_root / ARTIFACTS.WHEELHOUSE_DIRNAME
        directory.mkdir(parents=True, exist_ok=True)
        if wheelhouse_swcraft:
            for distribution in ARTIFACTS.SWCRAFT_DISTRIBUTIONS:
                _write_wheel(directory / f"{distribution}-{version}-py3-none-any.whl")
        for name in third_party:
            _write_wheel(directory / name)
        if stamp is None:
            stamp = ARTIFACTS.wheelhouse_platform(FIXTURE_STAMP_MOMENT)
        (directory / ARTIFACTS.WHEELHOUSE_PLATFORM_FILENAME).write_text(
            json.dumps(stamp, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    write_pin_files(repo_root)
    if runtime:
        write_runtime_payload(repo_root)
    return repo_root


def _archive_members(archive: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(archive) as opened:
        return {name: opened.read(name) for name in opened.namelist()}


@pytest.mark.parametrize(
    ("tag", "token"),
    [
        ("win-amd64", "windows-x64"),
        ("macosx-11.0-arm64", "macos-arm64"),
        ("macosx-14.0-arm64", "macos-arm64"),
        ("linux-x86_64", "linux-x64"),
    ],
)
def test_the_platform_token_maps_the_three_platforms_the_archive_is_built_for(tag: str, token: str) -> None:
    assert BASE.workstation_platform_token(tag) == token


@pytest.mark.parametrize(
    "tag",
    ["macosx-10.9-x86_64", "macosx-11.0-universal2", "win32", "win-arm64", "linux-aarch64", "linux-armv7l"],
)
def test_an_unmapped_platform_is_refused_by_name(tag: str) -> None:
    """Refused rather than guessed: the archive's name carries the architecture."""
    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        BASE.workstation_platform_token(tag)
    assert tag in str(excinfo.value)


def test_the_default_token_is_the_running_interpreters_platform() -> None:
    """The no-argument call is ``sysconfig.get_platform()``, refusal included.

    Asserted as an equivalence, because this host's tag need not be one the archive is built for: on an Intel Mac or
    an aarch64 Linux both calls refuse. That is why this case alone does not take :func:`mapped_build_host`.
    """
    tag = sysconfig.get_platform()
    try:
        explicit = BASE.workstation_platform_token(tag)
    except BASE.BuildArtifactsError as refusal:
        with pytest.raises(BASE.BuildArtifactsError, match=re.escape(str(refusal))):
            BASE.workstation_platform_token()
    else:
        assert BASE.workstation_platform_token() == explicit


#: The tag, the pin and the fixture are ``toolchain_install.MAPPED_BUILD_TAG`` / :func:`tools_plugin.mapped_build_host`.
#: Every case here composes a synthetic wheelhouse whose stamp is written by the same patched call, so the two
#: sides of a platform comparison agree by construction.


def test_the_archive_lands_in_dist_workstation_named_for_its_version_and_platform(
    tmp_path: Path, mapped_build_host: str
) -> None:
    repo_root = _make_workstation_repo(tmp_path)

    archive = ARTIFACTS.build_workstation_archive(repo_root)

    assert archive.parent == repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WORKSTATION_DIRNAME
    assert archive.name == f"swcraft-{VERSION}-{mapped_build_host}.zip"
    assert zipfile.is_zipfile(archive)


@pytest.mark.usefixtures("mapped_build_host")
def test_the_archive_holds_the_readme_the_installer_the_two_wrappers_the_vsix_and_the_wheelhouse(
    tmp_path: Path,
) -> None:
    repo_root = _make_workstation_repo(tmp_path)

    members = _archive_members(ARTIFACTS.build_workstation_archive(repo_root))

    assert set(members) == {
        ARTIFACTS.SHA256SUMS_FILENAME,
        "README.md",
        "install.py",
        "swcraft_install.cmd",
        "swcraft_install.sh",
        f"swcraft-vscode-{VERSION}.vsix",
        f"wheels/{ARTIFACTS.WHEELHOUSE_PLATFORM_FILENAME}",
        *(f"wheels/{name}" for name in _THIRD_PARTY_CLOSURE),
        *(f"wheels/{distribution}-{VERSION}-py3-none-any.whl" for distribution in ARTIFACTS.SWCRAFT_DISTRIBUTIONS),
        "runtime/RUNTIME.json",
        "runtime/node.tar.gz",  # the pinned host is macos-arm64, whose publisher file is a .tar.gz
        "runtime/python.tar.gz",
        *(f"extensions/{ident}.vsix" for ident, _, _ in FIXTURE_EXTENSIONS),
        "THIRD-PARTY-NOTICES.md",
    }


@pytest.mark.usefixtures("mapped_build_host")
def test_the_members_are_written_in_sorted_order_and_under_no_root_directory(tmp_path: Path) -> None:
    """Flat by design: ``swcraft_install.cmd`` runs ``install.py`` *beside itself*.

    Three directories and no fourth: ``wheels/``, ``runtime/`` (the Node.js and CPython
    payloads) and ``extensions/`` (the companion editor extensions).
    """
    repo_root = _make_workstation_repo(tmp_path)

    with zipfile.ZipFile(ARTIFACTS.build_workstation_archive(repo_root)) as opened:
        names = opened.namelist()

    assert names == sorted(names), "the filesystem's directory order must not reach the archive"
    assert {name.split("/")[0] for name in names if "/" in name} == {"wheels", "runtime", "extensions"}
    assert {name.count("/") for name in names if name.startswith("extensions/")} == {1}, "extensions/ is flat"


@pytest.mark.usefixtures("mapped_build_host")
def test_the_checksums_inside_cover_every_other_member(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path)

    members = _archive_members(ARTIFACTS.build_workstation_archive(repo_root))
    text = members[ARTIFACTS.SHA256SUMS_FILENAME].decode("utf-8")
    listed = {name: digest for digest, name in (line.split("  ", 1) for line in text.splitlines())}

    assert set(listed) == set(members) - {ARTIFACTS.SHA256SUMS_FILENAME}
    for name, digest in listed.items():
        assert hashlib.sha256(members[name]).hexdigest() == digest, name


@pytest.mark.usefixtures("mapped_build_host")
def test_the_checksums_beside_the_archive_cover_the_zip(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path)

    archive = ARTIFACTS.build_workstation_archive(repo_root)
    beside = (archive.parent / ARTIFACTS.SHA256SUMS_FILENAME).read_text(encoding="utf-8")

    assert beside == f"{BASE.sha256_file(archive)}  {archive.name}\n"


@pytest.mark.usefixtures("mapped_build_host")
def test_the_installer_shipped_inside_can_read_the_archive_it_travels_in(tmp_path: Path) -> None:
    """The installer's three archive readers against the builder's writer, on real bytes."""
    install = workstation_install_module()
    repo_root = _make_workstation_repo(tmp_path)
    members = _archive_members(ARTIFACTS.build_workstation_archive(repo_root))

    entries = install.parse_sha256sums(members[ARTIFACTS.SHA256SUMS_FILENAME].decode("utf-8"))
    install.verify_members(
        entries,
        lambda name: hashlib.sha256(members[name]).hexdigest() if name in members else None,
    )
    assert install.archive_version(members) == VERSION
    install.check_platform_stamp(
        json.loads(members[f"wheels/{ARTIFACTS.WHEELHOUSE_PLATFORM_FILENAME}"].decode("utf-8")),
        ARTIFACTS.wheelhouse_platform(),
    )


@pytest.mark.usefixtures("mapped_build_host")
def test_two_builds_from_the_same_inputs_are_byte_identical(tmp_path: Path) -> None:
    """Two checkouts, written at different moments: no mtime may reach the bytes.

    The checkouts are identical by construction only because the fixture pins ``FIXTURE_WHEEL_TIMESTAMP`` and
    ``FIXTURE_STAMP_MOMENT``; what this asserts is the builder's own contribution -- the member set, their order, and
    the timestamp, mode and create-system every member carries.
    """
    first = ARTIFACTS.build_workstation_archive(_make_workstation_repo(tmp_path / "a"))
    os.utime(_make_workstation_repo(tmp_path / "b") / BASE.WORKSTATION_SCRIPTS_DIR / "install.py", (0, 0))
    second = ARTIFACTS.build_workstation_archive(tmp_path / "b" / "repo")

    assert first.read_bytes() == second.read_bytes()


@pytest.mark.usefixtures("mapped_build_host")
def test_a_rebuild_in_the_same_checkout_produces_the_same_bytes(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path)

    before = ARTIFACTS.build_workstation_archive(repo_root).read_bytes()
    after = ARTIFACTS.build_workstation_archive(repo_root).read_bytes()

    assert before == after


@pytest.mark.usefixtures("mapped_build_host")
def test_every_member_pins_its_timestamp_mode_and_create_system(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path)
    expected = ARTIFACTS.zip_timestamp(ARTIFACTS.source_date_epoch(repo_root))

    with zipfile.ZipFile(ARTIFACTS.build_workstation_archive(repo_root)) as opened:
        infos = opened.infolist()

    assert infos, "an empty archive would pass every assertion below vacuously"
    for info in infos:
        assert info.date_time == expected, info.filename
        assert info.create_system == 3, info.filename  # Unix, pinned against the build host
        expected_mode = 0o755 if info.filename.endswith(".sh") else 0o644
        assert (info.external_attr >> 16) & 0o777 == expected_mode, info.filename
        # The file-type bits, not only the permission bits: `ditto -x -k` (Finder's Archive Utility, the default
        # double-click unpack on macOS) reads a zero type nibble as "not a regular file" and falls back to the
        # umask, so `swcraft_install.sh` arrived non-executable.
        # `test_the_shell_wrapper_survives_a_finder_style_unpack` is the end-to-end half.
        assert (info.external_attr >> 16) & 0o170000 == 0o100000, (
            f"{info.filename}: S_IFREG is missing from the external attributes"
        )


@pytest.mark.usefixtures("mapped_build_host")
def test_the_unix_create_system_is_written_and_not_inherited(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The ``create_system`` pin, asserted where it can fail.

    ``zipfile.ZipInfo`` defaults ``create_system`` to ``3`` on every host but ``win32``, so the case above passes with
    the assignment deleted; an archive built on Windows would record ``0``, and an extractor that reads the external
    attributes as a Unix mode only for a Unix creator would drop the wrapper's executable bit. So ``sys.platform`` is
    patched for the build (the platform token comes from ``mapped_build_host``). Not reached: building on Windows.
    """
    repo_root = _make_workstation_repo(tmp_path)
    monkeypatch.setattr(zipfile.sys, "platform", "win32")

    with zipfile.ZipFile(ARTIFACTS.build_workstation_archive(repo_root)) as opened:
        systems = {info.filename: info.create_system for info in opened.infolist()}

    assert systems, "an empty archive would pass vacuously"
    assert set(systems.values()) == {3}, systems


@pytest.mark.artifact
def test_the_shell_wrapper_survives_a_finder_style_unpack(tmp_path: Path) -> None:
    """The real archive, unpacked the way a macOS user unpacks it, keeps the wrapper executable.

    The guide says to unpack and run ``./swcraft_install.sh``. Finder runs ``ditto -x -k``, which reads a member's
    external attributes as a full ``st_mode`` and, with the file-type nibble missing, restores no permission bits.
    ``unzip`` masks the type off, so this case deliberately does not use ``zipfile.extractall`` (which restores no
    mode at all). ``artifact``-marked because it reads ``dist/workstation/``.

    Not reached: Windows. ``bsdtar`` stands in where ``ditto`` is absent (the Linux CI runner carries
    ``libarchive-tools``); a POSIX host with neither fails rather than skips, since a silent skip is how this defect
    survived. The one skip is probed: ``require_executable_bit`` skips where the executable bit means nothing.
    """
    require_executable_bit(tmp_path)
    archive = require_workstation_archive()
    unpacked = tmp_path / "unpacked"
    unpacked.mkdir()

    ditto = shutil.which("ditto")
    bsdtar = shutil.which("bsdtar")
    if ditto:
        argv = [ditto, "-x", "-k", str(archive), str(unpacked)]
    elif bsdtar:
        argv = [bsdtar, "-x", "-f", str(archive), "-C", str(unpacked)]
    else:
        pytest.fail("neither `ditto` nor `bsdtar` is on this host, so the mode-honouring unpack cannot be measured")
    subprocess.run(argv, check=True)

    wrapper = unpacked / ARTIFACTS.WORKSTATION_SHELL_WRAPPER
    assert wrapper.is_file(), sorted(path.name for path in unpacked.iterdir())
    assert os.access(wrapper, os.X_OK), (
        f"`{argv[0]}` restored {oct(wrapper.stat().st_mode & 0o777)} -- "
        "`./swcraft_install.sh` would end in `permission denied`"
    )
    installer = unpacked / "install.py"
    assert installer.is_file()
    assert not os.access(installer, os.X_OK), "only the shell wrapper is executable"


@pytest.mark.artifact
def test_the_real_archive_carries_the_pinned_runtime_payloads_for_its_own_platform() -> None:
    """The real archive against the committed pins, not a fixture's synthetic ones.

    ``artifact``-marked because it reads ``dist/workstation/``. The three runtime members are present and stored, the
    inner ``SHA256SUMS`` covers each, the Node member's digest is the publisher digest committed for this platform
    (still comparable with nodejs.org's ``SHASUMS256.txt``), and ``RUNTIME.json`` names this platform and the
    committed versions, elkjs included although that payload rides in the ``swcraft-tools`` wheel. Not reached:
    whether the payloads run, which is asserted where the installer is.
    """
    archive = require_workstation_archive()
    token = BASE.workstation_platform_token()
    node_member = f"runtime/{RUNTIME.node_payload_filename(token)}"
    expected = {"runtime/RUNTIME.json", node_member, "runtime/python.tar.gz"}

    with zipfile.ZipFile(archive) as opened:
        runtime = {info.filename: info for info in opened.infolist() if info.filename.startswith("runtime/")}
        assert set(runtime) == expected
        sums = opened.read(ARTIFACTS.SHA256SUMS_FILENAME).decode("utf-8")
        listed = {name: digest for digest, name in (line.split("  ", 1) for line in sums.splitlines())}
        for name in expected:
            assert listed[name] == hashlib.sha256(opened.read(name)).hexdigest(), name
        record = json.loads(opened.read("runtime/RUNTIME.json").decode("utf-8"))
        platform_stamp = json.loads(opened.read("wheels/PLATFORM.json").decode("utf-8"))

    assert {name for name, info in runtime.items() if info.compress_type == zipfile.ZIP_STORED} == expected - {
        "runtime/RUNTIME.json"
    }
    pins = RUNTIME.read_runtime_pins(REPO_ROOT)
    node_version, node_sha256 = RUNTIME.node_pin(pins, token)
    python_version, python_build_tag, python_sha256 = RUNTIME.python_pin(pins, token)
    assert listed[node_member] == node_sha256
    assert listed["runtime/python.tar.gz"] == python_sha256, (
        "the release's own file, still comparable with its SHA256SUMS"
    )
    assert record["platform_token"] == token
    assert record["node_version"] == node_version
    assert (record["python_version"], record["python_build_tag"]) == (python_version, python_build_tag)
    assert record["elkjs_version"] == pins["elkjs"]["version"]
    assert not [key for key in record if "likec4" in key], record
    assert platform_stamp["platform_tag"] == record["python_platform_tag"], (
        "the wheels were resolved on the carried Python, which stamped PLATFORM.json itself"
    )


@pytest.mark.artifact
def test_the_real_archive_carries_the_pinned_companion_extensions_and_notices_that_rederive_their_licences() -> None:
    """The real archive's ``extensions/`` against the committed pins, and its notices against the packages.

    Each ``.vsix`` is stored, its SHA-256 is the pinned one and the inner ``SHA256SUMS``'s, its own
    ``extension/package.json`` names the pinned version, and ``RUNTIME.json`` records the build each took for this
    platform. Each companion's licence is read out of its package and looked for in its notice section, never compared
    with a transcribed string. Not reached: whether VS Code installs them, and any platform but this one.
    """
    archive = require_workstation_archive()
    token = BASE.workstation_platform_token()
    pins = RUNTIME.read_runtime_pins(REPO_ROOT)
    pinned = RUNTIME.extension_pins(pins, token)
    expected = {
        f"extensions/{RUNTIME.extension_payload_filename(ident)}": entry for entry in pinned for ident in entry[:1]
    }

    with zipfile.ZipFile(archive) as opened:
        infos = {info.filename: info for info in opened.infolist() if info.filename.startswith("extensions/")}
        assert set(infos) == set(expected)
        sums = opened.read(ARTIFACTS.SHA256SUMS_FILENAME).decode("utf-8")
        listed = {name: digest for digest, name in (line.split("  ", 1) for line in sums.splitlines())}
        record = json.loads(opened.read("runtime/RUNTIME.json").decode("utf-8"))
        notices = opened.read(RUNTIME.THIRD_PARTY_NOTICES_FILENAME).decode("utf-8")
        assert RUNTIME.THIRD_PARTY_NOTICES_FILENAME in listed
        for name, (ident, version, _target, digest) in expected.items():
            data = opened.read(name)
            assert infos[name].compress_type == zipfile.ZIP_STORED, name
            assert listed[name] == digest == hashlib.sha256(data).hexdigest(), name
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                manifest = json.loads(package.read("extension/package.json").decode("utf-8"))
            assert manifest["version"] == version, f"{name} is not the version the pins name"
            section = notice_section(notices, ident).splitlines()
            assert section[0] == f"### `{ident}` {manifest['version']}"
            assert f"Declared licence: {manifest['license']}" in section

    assert record["platform_token"] == token
    assert record["extensions"] == [
        {"id": ident, "version": version, "target": target} for ident, version, target, _ in pinned
    ]


@pytest.mark.usefixtures("mapped_build_host")
def test_the_batch_wrapper_is_the_one_member_converted_to_windows_line_endings(tmp_path: Path) -> None:
    """The archive is the last moment a ``.cmd`` bound for `cmd.exe` can gain its CRLF."""
    repo_root = _make_workstation_repo(tmp_path)

    members = _archive_members(ARTIFACTS.build_workstation_archive(repo_root))

    batch = members["swcraft_install.cmd"]
    assert b"\r\n" in batch
    assert batch.replace(b"\r\n", b"").count(b"\n") == 0, "a bare LF is left in the batch file"
    assert b"\r" not in members["swcraft_install.sh"], "a CR would break the shell wrapper's shebang"
    assert b"\r" not in members["install.py"]


@pytest.mark.usefixtures("mapped_build_host")
def test_the_readme_is_a_member_at_the_archives_root(tmp_path: Path) -> None:
    """Flat like every other member: the first file the unpacker sees, not one level down."""
    repo_root = _make_workstation_repo(tmp_path)

    members = _archive_members(ARTIFACTS.build_workstation_archive(repo_root))

    assert "README.md" in members
    assert members["README.md"].decode("utf-8").startswith("# SWCraft")


def test_the_shipped_scripts_directory_holds_exactly_the_four_files_it_ships() -> None:
    """The real ``scripts/workstation/`` holds exactly the four files the archive ships.

    ``workstation_archive_members`` ships every file in that directory, with no allow-list, and the archive is the one
    file a user with no checkout is handed: anything left beside the installer (a scratch copy, a ``.DS_Store``) would
    travel with every other gate green, since the member-set case runs on a fixture. Not reached: nested directories,
    which ``is_file()`` drops -- widen the builder before widening this set.
    """
    scripts = REPO_ROOT / BASE.WORKSTATION_SCRIPTS_DIR
    present = sorted(path.name for path in scripts.iterdir() if path.is_file())

    assert present == ["README.md", "install.py", "swcraft_install.cmd", "swcraft_install.sh"], (
        f"{scripts} holds {present}; every one of those files ships inside the workstation archive. "
        "Remove what does not belong there, or add it here deliberately."
    )


@pytest.mark.usefixtures("mapped_build_host")
def test_the_source_wrappers_are_left_untouched_in_the_checkout(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path)
    batch = repo_root / BASE.WORKSTATION_SCRIPTS_DIR / "swcraft_install.cmd"
    before = batch.read_bytes()

    ARTIFACTS.build_workstation_archive(repo_root)

    assert batch.read_bytes() == before, "the conversion belongs to the archive, not to the tree"


@pytest.mark.usefixtures("mapped_build_host")
def test_it_empties_dist_workstation_before_writing(tmp_path: Path) -> None:
    """Nothing else would remove a previous version's archive sitting beside the new one."""
    repo_root = _make_workstation_repo(tmp_path)
    workstation = repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WORKSTATION_DIRNAME
    workstation.mkdir(parents=True)
    stale = workstation / "swcraft-0.0.1-windows-x64.zip"
    stale.write_text("yesterday's release", encoding="utf-8", newline="\n")

    archive = ARTIFACTS.build_workstation_archive(repo_root)

    assert not stale.exists()
    assert sorted(path.name for path in workstation.iterdir()) == sorted([archive.name, ARTIFACTS.SHA256SUMS_FILENAME])


@pytest.mark.usefixtures("mapped_build_host")
def test_it_refuses_a_dist_python_with_no_wheels_of_the_current_version(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path)
    for wheel in (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.PYTHON_DIRNAME).glob("*.whl"):
        wheel.unlink()

    with pytest.raises(BASE.BuildArtifactsError, match="is missing from"):
        ARTIFACTS.build_workstation_archive(repo_root)


@pytest.mark.usefixtures("mapped_build_host")
def test_it_refuses_a_wheelhouse_that_was_never_populated(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path, wheelhouse=False)

    with pytest.raises(BASE.BuildArtifactsError, match="--wheelhouse"):
        ARTIFACTS.build_workstation_archive(repo_root)


@pytest.mark.usefixtures("mapped_build_host")
def test_it_refuses_a_wheelhouse_populated_for_another_platform(tmp_path: Path) -> None:
    foreign = dict(ARTIFACTS.wheelhouse_platform(), platform_tag="win-amd64", python_version="3.9")
    repo_root = _make_workstation_repo(tmp_path, stamp=foreign)

    with pytest.raises(BASE.BuildArtifactsError, match="different environment"):
        ARTIFACTS.build_workstation_archive(repo_root)


@pytest.mark.usefixtures("mapped_build_host")
def test_it_refuses_a_wheelhouse_that_holds_no_swcraft_wheel(tmp_path: Path) -> None:
    """The second ``require_swcraft_wheels``, over the wheelhouse the installer's ``pip`` resolves against.

    A wheelhouse populated before the version bump, or by a ``--wheelhouse`` run whose copy step failed, carries the
    third-party closure and no SWCraft wheel; the archive built from it would fail on the user's machine with no
    checkout to debug it in.
    """
    repo_root = _make_workstation_repo(tmp_path, wheelhouse_swcraft=False)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        ARTIFACTS.build_workstation_archive(repo_root)

    message = str(excinfo.value)
    assert ARTIFACTS.WHEELHOUSE_DIRNAME in message, message
    assert "swcraft-tools" in message or "swcraft_tools" in message, message


@pytest.mark.usefixtures("mapped_build_host")
def test_it_refuses_a_missing_vsix(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path, vsix=False)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        ARTIFACTS.build_workstation_archive(repo_root)
    assert ".vsix" in str(excinfo.value)


@pytest.mark.usefixtures("mapped_build_host")
def test_it_refuses_a_wheelhouse_holding_two_versions_of_one_distribution_by_name(tmp_path: Path) -> None:
    """A wheelhouse that accreted versions holds one distribution twice; it is refused by name."""
    repo_root = _make_workstation_repo(
        tmp_path,
        third_party=(
            "lxml-6.1.1-cp311-cp311-macosx_11_0_arm64.whl",
            "lxml-6.1.3-cp311-cp311-macosx_11_0_arm64.whl",
            "pyyaml-6.0.3-py3-none-any.whl",
        ),
    )

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        ARTIFACTS.build_workstation_archive(repo_root)

    message = str(excinfo.value)
    assert "lxml" in message and "6.1.1" in message and "6.1.3" in message
    assert "pyyaml" not in message, "a distribution present once is not an offender"


@pytest.mark.usefixtures("mapped_build_host")
def test_a_duplicated_distribution_is_found_whichever_way_its_name_is_cased(tmp_path: Path) -> None:
    """``PyYAML`` and ``pyyaml`` are one distribution (PEP 503), and both spellings ship.

    Not a hypothetical: PyYAML's own wheels carry the project's casing
    (``PyYAML-6.0.1-cp311-...whl``) while pip's newer builds write it lowercase, so
    a directory that has seen both holds one distribution under two names.
    """
    repo_root = _make_workstation_repo(
        tmp_path,
        third_party=("PyYAML-6.0.1-cp311-cp311-macosx_11_0_arm64.whl", "pyyaml-6.0.3-py3-none-any.whl"),
    )

    with pytest.raises(BASE.BuildArtifactsError, match="pyyaml") as excinfo:
        ARTIFACTS.build_workstation_archive(repo_root)
    assert "6.0.1" in str(excinfo.value) and "6.0.3" in str(excinfo.value)


def _wheelhouse_of(repo_root: Path) -> Path:
    return repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WHEELHOUSE_DIRNAME


@pytest.mark.usefixtures("mapped_build_host")
def test_a_stamp_with_retired_bundled_rows_still_composes_and_ships_no_extra_wheel(tmp_path: Path) -> None:
    """``PLATFORM.json`` is read for the platform alone: a ``bundled`` key an older wheelhouse wrote is ignored.

    No wheel is taken on its word; SWCraft's four wheels are required by name instead.
    """
    repo_root = _make_workstation_repo(tmp_path)
    stamp = {
        **ARTIFACTS.wheelhouse_platform(FIXTURE_STAMP_MOMENT),
        "bundled": [{"distribution": "example-gen", "version": "0.9.0", "sha256": "1" * 64}],
    }
    (_wheelhouse_of(repo_root) / ARTIFACTS.WHEELHOUSE_PLATFORM_FILENAME).write_text(
        json.dumps(stamp, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    with zipfile.ZipFile(ARTIFACTS.build_workstation_archive(repo_root)) as opened:
        names = opened.namelist()
    assert not [name for name in names if "example_gen" in name]
    assert f"wheels/swcraft_specimens-{VERSION}-py3-none-any.whl" in names


@pytest.mark.usefixtures("mapped_build_host")
def test_a_wheelhouse_without_the_generators_wheel_is_refused_by_name(tmp_path: Path) -> None:
    """A wheelhouse without the specimen generator's wheel is refused by name before anything is written.

    The specimen generator is one of SWCraft's own wheels: an archive without it would install no
    ``swcraft-specimens``.
    """
    repo_root = _make_workstation_repo(tmp_path)
    (_wheelhouse_of(repo_root) / f"swcraft_specimens-{VERSION}-py3-none-any.whl").unlink()

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        ARTIFACTS.build_workstation_archive(repo_root)

    assert f"swcraft_specimens-{VERSION}-*.whl is missing" in str(excinfo.value)
    assert not (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WORKSTATION_DIRNAME).exists()


@pytest.mark.usefixtures("mapped_build_host")
def test_a_wheelhouse_holding_an_sdist_is_refused_by_name(tmp_path: Path) -> None:
    """The notices list wheels alone, so an sdist pip fell back to would ship unlisted."""
    repo_root = _make_workstation_repo(tmp_path)
    (_wheelhouse_of(repo_root) / "nowheel-1.0.tar.gz").write_bytes(b"an sdist")

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        ARTIFACTS.build_workstation_archive(repo_root)

    assert "nowheel-1.0.tar.gz" in str(excinfo.value) and "not a wheel" in str(excinfo.value)


@pytest.mark.usefixtures("mapped_build_host")
def test_a_refusal_writes_no_archive(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path, vsix=False)

    with pytest.raises(BASE.BuildArtifactsError):
        ARTIFACTS.build_workstation_archive(repo_root)

    assert not (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WORKSTATION_DIRNAME).exists()


@pytest.mark.usefixtures("mapped_build_host")
def test_a_refusal_leaves_the_archive_of_the_previous_run_standing(tmp_path: Path) -> None:
    """The ordering the case above cannot see: refuse **before** the emptying.

    ``build_workstation_archive`` ``rmtree``s ``dist/workstation/`` -- nothing else
    would ever remove a previous version's archive, since it carries no manifest
    entry. On a repo that never had one, moving that ``rmtree`` above the four
    refusals still leaves the directory absent, so the case above passes either
    way. This is the state the ordering was written for: an archive a person could
    reasonably already have handed to a colleague, and a build that then failed.
    """
    repo_root = _make_workstation_repo(tmp_path, vsix=False)
    workstation = repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WORKSTATION_DIRNAME
    workstation.mkdir(parents=True)
    stale = workstation / f"swcraft-0.0.1-{BASE.workstation_platform_token()}.zip"
    stale.write_bytes(b"the archive of the previous run")

    with pytest.raises(BASE.BuildArtifactsError):
        ARTIFACTS.build_workstation_archive(repo_root)

    assert stale.read_bytes() == b"the archive of the previous run"


# ---------------------------------------------------------------------------
# The runtime payloads inside the archive
# ---------------------------------------------------------------------------

#: The three runtime members an archive built on the pinned (macos-arm64) host carries.
_RUNTIME_MEMBERS = ("runtime/RUNTIME.json", "runtime/node.tar.gz", "runtime/python.tar.gz")


@pytest.mark.usefixtures("mapped_build_host")
def test_the_runtime_payloads_are_ordinary_0o644_regular_files(tmp_path: Path) -> None:
    """What travelling as single archive files buys: no loose executable, so no mode to lose.

    A loose ``node`` binary would need ``0o755`` and would arrive non-executable under
    Finder's ``ditto`` unpack -- the defect class the shell wrapper already paid for. The
    payloads are containers, so the mode table stays one executable name wide.
    """
    repo_root = _make_workstation_repo(tmp_path)

    with zipfile.ZipFile(ARTIFACTS.build_workstation_archive(repo_root)) as opened:
        infos = {info.filename: info for info in opened.infolist()}

    for name in _RUNTIME_MEMBERS:
        assert infos[name].external_attr >> 16 == stat.S_IFREG | 0o644, name


@pytest.mark.usefixtures("mapped_build_host")
def test_the_checksums_inside_cover_the_runtime_payloads_and_the_node_digest_is_the_pinned_one(
    tmp_path: Path,
) -> None:
    repo_root = _make_workstation_repo(tmp_path)

    members = _archive_members(ARTIFACTS.build_workstation_archive(repo_root))
    text = members[ARTIFACTS.SHA256SUMS_FILENAME].decode("utf-8")
    listed = {name: digest for digest, name in (line.split("  ", 1) for line in text.splitlines())}

    for name in _RUNTIME_MEMBERS:
        assert listed[name] == hashlib.sha256(members[name]).hexdigest(), name
    pins = RUNTIME.read_runtime_pins(repo_root)
    _, pinned = RUNTIME.node_pin(pins, "macos-arm64")
    assert listed["runtime/node.tar.gz"] == pinned
    assert members["runtime/node.tar.gz"] == fixture_node_body("macos-arm64"), "the Node file travels byte for byte"
    assert listed["runtime/python.tar.gz"] == RUNTIME.python_pin(pins, "macos-arm64")[2]
    assert members["runtime/python.tar.gz"] == fixture_python_body("macos-arm64"), "so does the CPython file"


@pytest.mark.usefixtures("mapped_build_host")
def test_the_runtime_payloads_are_stored_and_every_other_member_is_deflated(tmp_path: Path) -> None:
    """The payloads are already compressed; deflating them buys kilobytes for a recompression."""
    repo_root = _make_workstation_repo(tmp_path)

    with zipfile.ZipFile(ARTIFACTS.build_workstation_archive(repo_root)) as opened:
        methods = {info.filename: info.compress_type for info in opened.infolist()}

    stored = {name for name, method in methods.items() if method == zipfile.ZIP_STORED}
    assert stored == {
        "runtime/node.tar.gz",
        "runtime/python.tar.gz",
        *(f"extensions/{ident}.vsix" for ident, _, _ in FIXTURE_EXTENSIONS),
    }
    assert all(method == zipfile.ZIP_DEFLATED for name, method in methods.items() if name not in stored)


@pytest.mark.parametrize(
    ("arcname", "expected"),
    [
        ("runtime/node.tar.xz", zipfile.ZIP_STORED),
        ("runtime/node.tar.gz", zipfile.ZIP_STORED),
        ("runtime/node.zip", zipfile.ZIP_STORED),
        ("runtime/python.tar.gz", zipfile.ZIP_STORED),
        ("runtime/RUNTIME.json", zipfile.ZIP_DEFLATED),
        ("extensions/redhat.vscode-xml.vsix", zipfile.ZIP_STORED),
        ("extensions/notes.txt", zipfile.ZIP_DEFLATED),
        ("THIRD-PARTY-NOTICES.md", zipfile.ZIP_DEFLATED),
        ("swcraft-vscode-9.9.9.vsix", zipfile.ZIP_DEFLATED),
        ("wheels/lxml-6.1.3-cp311-cp311-macosx_11_0_arm64.whl", zipfile.ZIP_DEFLATED),
        ("node.zip", zipfile.ZIP_DEFLATED),
    ],
)
def test_only_a_runtime_container_is_stored(arcname: str, expected: int) -> None:
    """The existing members keep their deflate, so their bytes in the archive do not move."""
    assert ARTIFACTS.workstation_member_compression(arcname) == expected


@pytest.mark.usefixtures("mapped_build_host")
def test_two_builds_from_the_same_inputs_carry_the_runtime_payloads_byte_identically(tmp_path: Path) -> None:
    """The reproducibility cases above cover the payloads only if the payloads are there."""
    first = ARTIFACTS.build_workstation_archive(_make_workstation_repo(tmp_path / "a"))
    second = ARTIFACTS.build_workstation_archive(_make_workstation_repo(tmp_path / "b"))

    with zipfile.ZipFile(first) as opened:
        assert set(_RUNTIME_MEMBERS) <= set(opened.namelist())
    assert first.read_bytes() == second.read_bytes()


def _remove_runtime_directory(repo_root: Path) -> None:
    shutil.rmtree(repo_root / BASE.DIST_DIRNAME / RUNTIME.RUNTIME_DIRNAME)


def _runtime_file(repo_root: Path, name: str) -> Path:
    return repo_root / BASE.DIST_DIRNAME / RUNTIME.RUNTIME_DIRNAME / name


def _rewrite_record(repo_root: Path, **changes: str) -> None:
    path = _runtime_file(repo_root, RUNTIME.RUNTIME_RECORD_FILENAME)
    record = dict(json.loads(path.read_text(encoding="utf-8")), **changes)
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


#: A CPython version of the fixture's own minor that is not its pin: stale, yet still the
#: interpreter PLATFORM.json names, so the refusal is the staleness one and not the wheels'.
_STALE_PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}.0"

#: Each way ``dist/runtime/`` can be unfit to ship, and the words its refusal must carry.
_RUNTIME_REFUSALS = {
    "stale-python": (
        lambda root: _rewrite_record(root, python_version=_STALE_PYTHON_VERSION),
        f"python_version is '{_STALE_PYTHON_VERSION}'",
    ),
    "stale-python-build": (
        lambda root: _rewrite_record(root, python_build_tag="19990101"),
        "python_build_tag is '19990101'",
    ),
    "no-python": (lambda root: _runtime_file(root, "python.tar.gz").unlink(), "python.tar.gz"),
    "python-changed": (
        lambda root: _runtime_file(root, "python.tar.gz").write_bytes(b"a different python archive\n"),
        "changed after `runtime` verified it",
    ),
    "no-interpreter-recorded": (
        lambda root: _rewrite_record(root, python_platform_tag=""),
        "records no Python the archive carries",
    ),
    "never-populated": (_remove_runtime_directory, "dev.py runtime"),
    "no-record": (lambda root: _runtime_file(root, "RUNTIME.json").unlink(), "RUNTIME.json is missing"),
    "unreadable-record": (
        lambda root: _runtime_file(root, "RUNTIME.json").write_text("{", encoding="utf-8", newline="\n"),
        "not readable JSON",
    ),
    "another-platform": (lambda root: _rewrite_record(root, platform_token="windows-x64"), "'windows-x64'"),
    "stale-node": (lambda root: _rewrite_record(root, node_version="0.0.1"), "node_version is '0.0.1'"),
    "stale-elkjs": (lambda root: _rewrite_record(root, elkjs_version="0.0.1"), "elkjs_version is '0.0.1'"),
    "no-elkjs-recorded": (lambda root: _rewrite_record(root, elkjs_version=None), "elkjs_version is None"),
    "no-node": (lambda root: _runtime_file(root, "node.tar.gz").unlink(), "node.tar.gz"),
    "node-changed": (
        lambda root: _runtime_file(root, "node.tar.gz").write_bytes(b"a different node archive\n"),
        "changed after `runtime` verified it",
    ),
    "stale-extension": (
        lambda root: _rewrite_record(
            root,
            extensions=[
                {"id": "example.universal-ext", "version": "0.0.1", "target": "universal"},
                {"id": "example.platform-ext", "version": "2.0.0", "target": "darwin-arm64"},
            ],
        ),
        "committed pins name example.universal-ext 1.0.0 (universal)",
    ),
    "another-platforms-extension-build": (
        lambda root: _rewrite_record(
            root,
            extensions=[
                {"id": "example.universal-ext", "version": "1.0.0", "target": "universal"},
                {"id": "example.platform-ext", "version": "2.0.0", "target": "win32-x64"},
            ],
        ),
        "example.platform-ext 2.0.0 (darwin-arm64) for macos-arm64",
    ),
    "no-extensions-recorded": (lambda root: _rewrite_record(root, extensions=None), "the companion extensions None"),
    "no-extension": (
        lambda root: _runtime_file(root, "example.platform-ext.vsix").unlink(),
        "example.platform-ext.vsix",
    ),
    "extension-changed": (
        lambda root: _runtime_file(root, "example.universal-ext.vsix").write_bytes(b"a different package\n"),
        "changed after `runtime` verified it",
    ),
    "no-notices": (lambda root: _runtime_file(root, "THIRD-PARTY-NOTICES.md").unlink(), "THIRD-PARTY-NOTICES.md"),
}


@pytest.mark.usefixtures("mapped_build_host")
@pytest.mark.parametrize("case", sorted(_RUNTIME_REFUSALS))
def test_an_unfit_runtime_payload_is_refused_by_name_and_writes_no_archive(tmp_path: Path, case: str) -> None:
    mutate, named = _RUNTIME_REFUSALS[case]
    repo_root = _make_workstation_repo(tmp_path)
    mutate(repo_root)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        ARTIFACTS.build_workstation_archive(repo_root)

    assert named in str(excinfo.value)
    assert not (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WORKSTATION_DIRNAME).exists()


@pytest.mark.usefixtures("mapped_build_host")
def test_another_platforms_node_beside_this_ones_does_not_travel(tmp_path: Path) -> None:
    """Named members, not a directory listing: a stray file in ``dist/runtime/`` stays there."""
    repo_root = _make_workstation_repo(tmp_path)
    _runtime_file(repo_root, "node.zip").write_bytes(fixture_node_body("windows-x64"))
    _runtime_file(repo_root, "notes.txt").write_text("scratch\n", encoding="utf-8", newline="\n")

    names = set(_archive_members(ARTIFACTS.build_workstation_archive(repo_root)))

    assert {name for name in names if name.startswith("runtime/")} == set(_RUNTIME_MEMBERS)


@pytest.mark.usefixtures("mapped_build_host")
def test_a_likec4_payload_an_earlier_runtime_left_does_not_travel(tmp_path: Path) -> None:
    """A ``dist/runtime/`` staged by an older ``runtime`` still holds ``likec4.tar.xz``; it does not travel.

    Named members keep it out, and its record -- ``likec4_version`` and no ``elkjs_version`` -- is refused as stale
    before anything is written.
    """
    repo_root = _make_workstation_repo(tmp_path)
    _runtime_file(repo_root, "likec4.tar.xz").write_bytes(b"a packed likec4 tree\n")

    names = set(_archive_members(ARTIFACTS.build_workstation_archive(repo_root)))

    assert {name for name in names if name.startswith("runtime/")} == set(_RUNTIME_MEMBERS)
    assert not [name for name in names if "likec4" in name.lower()]

    record_path = _runtime_file(repo_root, RUNTIME.RUNTIME_RECORD_FILENAME)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    del record["elkjs_version"]
    record["likec4_version"] = "1.59.3"
    record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    with pytest.raises(BASE.BuildArtifactsError, match="elkjs_version is None"):
        ARTIFACTS.build_workstation_archive(repo_root)


@pytest.mark.usefixtures("mapped_build_host")
def test_the_build_time_python_tree_is_never_an_archive_member(tmp_path: Path) -> None:
    """``dist/runtime/python/`` is where ``wheelhouse`` resolves; the member is the vendor's tarball.

    The fixture writes the unpacked interpreter beside the payloads, exactly where
    ``runtime`` leaves it, so a builder that listed the directory would ship it.
    """
    repo_root = _make_workstation_repo(tmp_path)
    assert RUNTIME.runtime_python(repo_root / "dist", "macos-arm64").is_file()

    names = set(_archive_members(ARTIFACTS.build_workstation_archive(repo_root)))

    assert not any(name.startswith("runtime/python/") for name in names)
    assert "runtime/python.tar.gz" in names


@pytest.mark.usefixtures("mapped_build_host")
def test_a_wheelhouse_resolved_for_another_deployment_target_is_refused_by_the_archive(tmp_path: Path) -> None:
    """The archive compares ``PLATFORM.json`` with the carried Python **exactly**.

    A closure resolved by the build host's interpreter (``macosx-26.0-arm64``, measured) can
    hold a wheel the carried Python (``macosx-11.0-arm64``) cannot install, although the two
    agree on family and architecture -- which is all the clean-install check compares.
    """
    stamp = dict(ARTIFACTS.wheelhouse_platform(FIXTURE_STAMP_MOMENT), platform_tag="macosx-26.0-arm64")
    repo_root = _make_workstation_repo(tmp_path, stamp=stamp)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        ARTIFACTS.build_workstation_archive(repo_root)

    message = str(excinfo.value)
    assert "different environment" in message and "the Python the archive carries" in message
    assert "macosx-26.0-arm64" in message and "macosx-11.0-arm64" in message
    assert not (repo_root / "dist" / "workstation").exists()


@pytest.mark.usefixtures("mapped_build_host")
def test_an_absent_runtime_payload_leaves_the_archive_of_the_previous_run_standing(tmp_path: Path) -> None:
    """The runtime refusal sits with the six wheel refusals, before ``dist/workstation/`` is emptied."""
    repo_root = _make_workstation_repo(tmp_path, runtime=False)
    workstation = repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WORKSTATION_DIRNAME
    workstation.mkdir(parents=True)
    stale = workstation / f"swcraft-0.0.1-{BASE.workstation_platform_token()}.zip"
    stale.write_bytes(b"the archive of the previous run")

    with pytest.raises(BASE.BuildArtifactsError, match="dev.py runtime"):
        ARTIFACTS.build_workstation_archive(repo_root)

    assert stale.read_bytes() == b"the archive of the previous run"


def test_the_archive_is_not_an_artifact_the_manifest_can_record() -> None:
    """It is provisioning, like the wheelhouse it wraps, and carries no manifest entry."""
    assert ARTIFACTS.WORKSTATION_DIRNAME not in set(ARTIFACTS.ARTIFACT_DIRECTORIES.values())
    with pytest.raises(ValueError, match="unrecognized artifact filename"):
        ARTIFACTS.artifact_kind(f"swcraft-{VERSION}-windows-x64.zip")


@pytest.mark.usefixtures("mapped_build_host")
def test_building_the_archive_leaves_the_manifest_and_its_sums_untouched(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path)
    dist_root = repo_root / BASE.DIST_DIRNAME
    (dist_root / ARTIFACTS.MANIFEST_FILENAME).write_text('{"artifacts": []}\n', encoding="utf-8", newline="\n")
    (dist_root / ARTIFACTS.SHA256SUMS_FILENAME).write_text("", encoding="utf-8", newline="\n")

    ARTIFACTS.build_workstation_archive(repo_root)

    assert (dist_root / ARTIFACTS.MANIFEST_FILENAME).read_text(encoding="utf-8") == '{"artifacts": []}\n'
    assert (dist_root / ARTIFACTS.SHA256SUMS_FILENAME).read_text(encoding="utf-8") == ""


def test_main_workstation_archive_flag_builds_and_reports(tmp_path, capsys, mapped_build_host: str) -> None:
    repo_root = _make_workstation_repo(tmp_path)

    assert ARTIFACTS.main(["--repo-root", str(repo_root), "--workstation-archive"]) == 0

    out = capsys.readouterr().out
    assert f"swcraft-{VERSION}-{mapped_build_host}.zip" in out


@pytest.mark.parametrize("other", ["--wheelhouse", "--docs-only"])
def test_main_refuses_the_workstation_flag_beside_another_mode(tmp_path, capsys, other: str) -> None:
    with pytest.raises(SystemExit) as excinfo:
        ARTIFACTS.main(["--repo-root", str(tmp_path), "--workstation-archive", other])

    assert excinfo.value.code == 2
    assert "at most one" in capsys.readouterr().err


@pytest.mark.usefixtures("mapped_build_host")
def test_main_reports_a_workstation_refusal_in_the_error_shape(tmp_path, capsys) -> None:
    repo_root = _make_workstation_repo(tmp_path, vsix=False)

    assert ARTIFACTS.main(["--repo-root", str(repo_root), "--workstation-archive"]) == 1
    assert capsys.readouterr().err.startswith("Error: ")


def test_the_wheelhouse_refuses_by_name_before_runtime_has_run(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch, mapped_build_host: str
) -> None:
    called: list[Path] = []
    monkeypatch.setattr(ARTIFACTS, "build_wheelhouse", lambda root, **_: called.append(root))

    assert ARTIFACTS.main(["--repo-root", str(tmp_path), "--wheelhouse"]) == 1

    error = capsys.readouterr().err
    assert error.startswith("Error: ") and "python scripts/dev.py runtime" in error
    assert called == [], "nothing is resolved for the build host's interpreter instead"


def test_main_runtime_flag_builds_and_reports(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[Path] = []

    def fake_build(repo_root: Path) -> Path:
        built.append(repo_root)
        return repo_root / "dist" / "runtime"

    monkeypatch.setattr(ARTIFACTS, "build_runtime_payload", fake_build)

    assert ARTIFACTS.main(["--repo-root", str(tmp_path), "--runtime"]) == 0
    assert built == [tmp_path.resolve()]
    assert "Populated" in capsys.readouterr().out


#: Every function ``main`` dispatches a mode to.
_MODE_SEAMS = (
    "build_all",
    "build_wheelhouse",
    "build_docs_site",
    "build_workstation_archive",
    "build_runtime_payload",
    "update_runtime_pins",
    "install_elkjs_payload",
)


def _record_every_mode(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace each mode's function with a recorder; returns the names called."""
    called: list[str] = []
    for name in _MODE_SEAMS:
        monkeypatch.setattr(ARTIFACTS, name, lambda *_args, _name=name, **_kwargs: called.append(_name))
    return called


@pytest.mark.parametrize("other", ["--wheelhouse", "--docs-only", "--workstation-archive", "--update-pins", "--elkjs"])
def test_main_refuses_the_runtime_flag_beside_another_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other: str
) -> None:
    """A usage error (exit 2) before any mode runs: nothing is built, and nothing is written."""
    called = _record_every_mode(monkeypatch)

    with pytest.raises(SystemExit) as excinfo:
        ARTIFACTS.main(["--repo-root", str(tmp_path), "--runtime", other])

    assert excinfo.value.code == 2
    assert called == []
    assert list(tmp_path.iterdir()) == []


def test_main_reports_a_runtime_refusal_in_the_error_shape(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refusing(_repo_root: Path) -> Path:
        raise BASE.BuildArtifactsError("the pins say otherwise")

    monkeypatch.setattr(ARTIFACTS, "build_runtime_payload", refusing)

    assert ARTIFACTS.main(["--repo-root", str(tmp_path), "--runtime"]) == 1
    assert capsys.readouterr().err.startswith("Error: the pins say otherwise")


@pytest.mark.usefixtures("mapped_build_host")
def test_the_companion_extensions_travel_stored_as_ordinary_files_with_the_pinned_digest(tmp_path: Path) -> None:
    repo_root = _make_workstation_repo(tmp_path)

    archive = ARTIFACTS.build_workstation_archive(repo_root)

    with zipfile.ZipFile(archive) as opened:
        infos = {info.filename: info for info in opened.infolist()}
        sums = opened.read(ARTIFACTS.SHA256SUMS_FILENAME).decode("utf-8")
        listed = {name: digest for digest, name in (line.split("  ", 1) for line in sums.splitlines())}
        pins = RUNTIME.read_runtime_pins(repo_root)
        for ident, _, target, digest in RUNTIME.extension_pins(pins, "macos-arm64"):
            name = f"extensions/{ident}.vsix"
            assert opened.read(name) == fixture_vsix_body(ident, target), "the package travels byte for byte"
            assert listed[name] == digest
            assert infos[name].compress_type == zipfile.ZIP_STORED
            assert infos[name].external_attr >> 16 == stat.S_IFREG | 0o644
        notices = opened.read("THIRD-PARTY-NOTICES.md").decode("utf-8")
        assert notices.startswith(FIXTURE_NOTICES), "the runtime's notices travel first, unchanged"
        assert "\n## Python packages\n" in notices
        assert infos["THIRD-PARTY-NOTICES.md"].compress_type == zipfile.ZIP_DEFLATED


# ---------------------------------------------------------------------------
# The notices' Python packages section: every third-party wheel, read from the wheel
# ---------------------------------------------------------------------------

#: Five third-party wheels, one per way a wheel states its licence, written in an order that is
#: not the sorted one. ``(file name, METADATA, extra members)``.
_NOTICE_WHEELS = (
    (
        "zeta_pkg-1.0.0-py3-none-any.whl",
        "Metadata-Version: 2.1\nName: zeta-pkg\nVersion: 1.0.0\n",
        {},
    ),
    (
        "numpy-2.4.6-cp311-cp311-macosx_14_0_arm64.whl",
        "Metadata-Version: 2.4\nName: numpy\nVersion: 2.4.6\nLicense-Expression: BSD-3-Clause AND MIT\n"
        "License: ignored when an expression is declared\nLicense-File: LICENSE.txt\n"
        "License-File: numpy/random/LICENSE.md\n",
        {
            "numpy-2.4.6.dist-info/licenses/LICENSE.txt": "BSD",
            "numpy-2.4.6.dist-info/licenses/numpy/random/LICENSE.md": "MIT",
            "numpy-2.4.6.dist-info/RECORD": "",
            "numpy/__init__.py": "",
        },
    ),
    (
        "pyyaml-6.0.3-cp311-cp311-macosx_11_0_arm64.whl",
        "Metadata-Version: 2.1\nName: PyYAML\nVersion: 6.0.3\nLicense: MIT\n"
        "Classifier: License :: OSI Approved :: MIT License\n",
        {"pyyaml-6.0.3.dist-info/licenses/LICENSE": "MIT"},
    ),
    (
        "scipy-1.17.1-cp311-cp311-macosx_14_0_arm64.whl",
        "Metadata-Version: 2.1\nName: scipy\nVersion: 1.17.1\n"
        "License: Copyright (c) 2001-2002 Enthought, Inc.\n        All rights reserved.\n"
        "Classifier: License :: OSI Approved :: BSD License\nClassifier: Programming Language :: Python\n",
        {"scipy-1.17.1.dist-info/LICENSE.txt": "BSD"},
    ),
    (
        "mdurl-0.1.2-py3-none-any.whl",
        "Metadata-Version: 2.1\nName: mdurl\nVersion: 0.1.2\nClassifier: License :: OSI Approved :: MIT License\n",
        {"mdurl-0.1.2.dist-info/LICENSE": "MIT", "mdurl-0.1.2.dist-info/WHEEL": ""},
    ),
)


def _make_notices_repo(tmp_path: Path, wheels: Sequence[tuple[str, str, dict[str, str]]] = _NOTICE_WHEELS) -> Path:
    """A workstation checkout whose wheelhouse holds *wheels* and SWCraft's four."""
    repo_root = _make_workstation_repo(tmp_path, third_party=())
    wheelhouse = _wheelhouse_of(repo_root)
    for name, metadata, files in wheels:
        _write_wheel(wheelhouse / name, metadata, files)
    return repo_root


def _archive_notices(repo_root: Path) -> str:
    with zipfile.ZipFile(ARTIFACTS.build_workstation_archive(repo_root)) as opened:
        return opened.read(RUNTIME.THIRD_PARTY_NOTICES_FILENAME).decode("utf-8")


def _python_packages(notices: str) -> str:
    """The ``## Python packages`` section of *notices*, which closes the document."""
    head, found, section = notices.partition("\n## Python packages\n")
    assert found, "the notices hold no Python packages section"
    assert "\n## " not in section, "the Python packages section is the last one"
    return section


@pytest.mark.usefixtures("mapped_build_host")
def test_the_notices_list_every_third_party_wheel_with_its_declared_licence_and_licence_files(
    tmp_path: Path,
) -> None:
    """Name, version, the declared licence (``License-Expression``, ``License``, then classifiers), licence files."""
    notices = _archive_notices(_make_notices_repo(tmp_path))

    assert notices.startswith(FIXTURE_NOTICES), "the runtime's own notices come first, as written"
    section = _python_packages(notices)
    headings = [line for line in section.splitlines() if line.startswith("### ")]
    assert headings == [
        "### `mdurl` 0.1.2",
        "### `numpy` 2.4.6",
        "### `PyYAML` 6.0.3",
        "### `scipy` 1.17.1",
        "### `zeta-pkg` 1.0.0",
    ], "every third-party wheel, under the name and version its METADATA declares, in canonical-name order"

    numpy = notice_section(notices, "numpy").splitlines()
    assert "The `wheels/numpy-2.4.6-cp311-cp311-macosx_14_0_arm64.whl` file." in numpy
    assert "Declared licence: BSD-3-Clause AND MIT (its `License-Expression` field)" in numpy
    assert "- `numpy-2.4.6.dist-info/licenses/LICENSE.txt`" in numpy
    assert "- `numpy-2.4.6.dist-info/licenses/numpy/random/LICENSE.md`" in numpy
    assert not [line for line in numpy if "RECORD" in line or "__init__" in line], "only licence files are named"

    pyyaml = notice_section(notices, "PyYAML").splitlines()
    assert "Declared licence: MIT (its `License` field)" in pyyaml
    assert "- `pyyaml-6.0.3.dist-info/licenses/LICENSE`" in pyyaml

    scipy = notice_section(notices, "scipy").splitlines()
    assert "Declared licence: BSD License (its `License ::` classifiers)" in scipy, (
        "a License field that is a licence text and not a name gives way to the classifiers"
    )
    assert "- `scipy-1.17.1.dist-info/LICENSE.txt`" in scipy, "a licence file at the .dist-info's root counts"

    mdurl = notice_section(notices, "mdurl").splitlines()
    assert "Declared licence: MIT License (its `License ::` classifiers)" in mdurl
    assert "- `mdurl-0.1.2.dist-info/LICENSE`" in mdurl
    assert not [line for line in mdurl if "WHEEL" in line]


@pytest.mark.usefixtures("mapped_build_host")
def test_a_wheel_that_declares_no_licence_is_listed_as_not_declared_never_skipped(tmp_path: Path) -> None:
    notices = _archive_notices(_make_notices_repo(tmp_path))

    zeta = notice_section(notices, "zeta-pkg").splitlines()
    assert "Declared licence: not declared" in zeta
    assert "It carries no licence file in its `.dist-info`." in zeta


@pytest.mark.usefixtures("mapped_build_host")
def test_swcrafts_own_wheels_the_specimen_generators_among_them_are_not_listed(tmp_path: Path) -> None:
    """Not third-party: SWCraft's four, the specimen generator's among them."""
    repo_root = _make_notices_repo(tmp_path)
    archive = ARTIFACTS.build_workstation_archive(repo_root)
    with zipfile.ZipFile(archive) as opened:
        names = opened.namelist()
        section = _python_packages(opened.read(RUNTIME.THIRD_PARTY_NOTICES_FILENAME).decode("utf-8"))

    assert "swcraft_specimens" in ARTIFACTS.SWCRAFT_DISTRIBUTIONS
    for distribution in ARTIFACTS.SWCRAFT_DISTRIBUTIONS:
        assert f"wheels/{distribution}-{VERSION}-py3-none-any.whl" in names
        assert f"### `{distribution}`" not in section
        assert f"### `{distribution.replace('_', '-')}`" not in section
    preamble = section.split("\n### ", 1)[0]
    assert "the specimen generator's among them, are not third-party" in preamble
    assert "bundled" not in preamble, "the bundled sequence went with the private generator"


@pytest.mark.usefixtures("mapped_build_host")
def test_the_python_packages_section_is_deterministic(tmp_path: Path) -> None:
    """Two builds are byte-identical, and the order is the names', not the order the wheels were written in."""
    first = _archive_notices(_make_notices_repo(tmp_path / "first"))
    second = _archive_notices(_make_notices_repo(tmp_path / "second", tuple(reversed(_NOTICE_WHEELS))))

    assert first == second
    assert str(tmp_path) not in first, "no host path reaches the notices"


@pytest.mark.usefixtures("mapped_build_host")
def test_a_third_party_wheel_without_metadata_is_refused_by_name(tmp_path: Path) -> None:
    """Its notice cannot be written, so the archive is not: nothing is skipped silently."""
    repo_root = _make_notices_repo(tmp_path)
    broken = _wheelhouse_of(repo_root) / "broken-1.0-py3-none-any.whl"
    with zipfile.ZipFile(broken, "w") as archive:
        archive.writestr("broken/__init__.py", "")

    with pytest.raises(BASE.BuildArtifactsError, match=re.escape(broken.name)):
        ARTIFACTS.build_workstation_archive(repo_root)
    assert not (repo_root / BASE.DIST_DIRNAME / ARTIFACTS.WORKSTATION_DIRNAME).exists()


def test_main_update_pins_flag_rewrites_and_reports(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    rewritten: list[Path] = []

    def fake_update(repo_root: Path) -> Path:
        rewritten.append(repo_root)
        return repo_root / RUNTIME.RUNTIME_PINS_FILE

    monkeypatch.setattr(ARTIFACTS, "update_runtime_pins", fake_update)

    assert ARTIFACTS.main(["--repo-root", str(tmp_path), "--update-pins"]) == 0
    assert rewritten == [tmp_path.resolve()]
    assert "Wrote" in capsys.readouterr().out


@pytest.mark.parametrize("other", ["--wheelhouse", "--docs-only", "--workstation-archive", "--runtime", "--elkjs"])
def test_main_refuses_the_update_pins_flag_beside_another_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other: str
) -> None:
    """A usage error (exit 2) before any mode runs: no pins file is rewritten and nothing is built."""
    called = _record_every_mode(monkeypatch)

    with pytest.raises(SystemExit) as excinfo:
        ARTIFACTS.main(["--repo-root", str(tmp_path), "--update-pins", other])

    assert excinfo.value.code == 2
    assert called == []
    assert list(tmp_path.iterdir()) == []


def _lock_pin(constraints: str, name: str) -> list[str]:
    """The lines of *constraints* that pin *name*, by canonical name."""
    return [line for line in constraints.splitlines() if ARTIFACTS.requirement_name(line) == name]


_RANGE_CLAUSE = re.compile(r"^(>=|<)(\d+(?:\.\d+)*)$")
_NUMERIC_RELEASE = re.compile(r"^\d+(?:\.\d+)*$")


def _release(version: str) -> tuple[int, ...]:
    """A plain numeric release, padded so ``2.4`` and ``2.4.0`` compare equal; any other form fails the test by name."""
    assert _NUMERIC_RELEASE.match(version), f"{version!r} is not a plain numeric release"
    parts = tuple(int(part) for part in version.split("."))
    return parts + (0,) * (4 - len(parts))


def _range_bounds(specifier: str) -> dict[str, str]:
    """The ``>=A,<B`` *specifier* as ``{">=": A, "<": B}``; any other set of clauses fails the test by name."""
    matches = [_RANGE_CLAUSE.match(clause) for clause in specifier.split(",")]
    clauses = [match.groups() for match in matches if match]
    assert len(clauses) == len(matches) == 2, f"{specifier!r} is not two '>=' / '<' clauses over a numeric release"
    bounds = dict(clauses)
    assert sorted(bounds) == ["<", ">="], f"{specifier!r} is not one bounded '>=A,<B' range"
    return bounds


def test_the_wheelhouse_constraints_pin_numpy_scipy_and_pyyaml_at_the_locks_runtime_versions() -> None:
    """The constraints rendered from the committed lock pin numpy, scipy and PyYAML at the runtime's versions.

    For the runtime's CPython the three distributions the specimens' bytes rest on are pinned once each, at the
    version the lock resolves for that interpreter. The lock alone pins numpy and scipy: the generator declares a
    bounded range for each, and the lock's version lies inside it.
    """
    runtime = ARTIFACTS.runtime_python_version(REPO_ROOT)
    assert runtime.startswith("3.11."), "the workstation runtime is CPython 3.11, the specimens' measured one"
    lock = (REPO_ROOT / ARTIFACTS.DEV_LOCK_FILE).read_text(encoding="utf-8")
    constraints = ARTIFACTS.lock_constraints(REPO_ROOT)
    assert constraints == ARTIFACTS.lock_constraints_text(lock, runtime)

    generator = tomllib.loads((REPO_ROOT / "packages" / "specimens" / "pyproject.toml").read_text(encoding="utf-8"))
    declared: dict[str, list[str]] = {}
    for requirement in generator["project"]["dependencies"]:
        declared.setdefault(ARTIFACTS.requirement_name(requirement), []).append(requirement.replace(" ", ""))
    ranges: dict[str, dict[str, str]] = {}
    for name in ("numpy", "scipy"):
        (requirement,) = declared[name]
        assert ";" not in requirement, f"{name} is declared for every platform: {requirement}"
        project_name, specifier = re.split(r"(?=[<>=!~])", requirement, maxsplit=1)
        assert ARTIFACTS.requirement_name(project_name) == name, (name, requirement)
        ranges[name] = _range_bounds(specifier)
    for name in ("numpy", "scipy", "pyyaml"):
        (line,) = _lock_pin(constraints, name)
        assert ";" not in line, f"{name} is pinned for every platform of the runtime"
        locked = [entry for entry in lock.splitlines() if ARTIFACTS.requirement_name(entry) == name]
        assert any(entry.startswith(line) for entry in locked), (name, line, locked)
        if name in ranges:
            pinned = line.split("==", 1)[1]
            low, high = ranges[name][">="], ranges[name]["<"]
            assert _release(low) <= _release(pinned) < _release(high), (name, pinned, ranges[name])


def _extra_payload_file(repo_root: Path) -> None:
    (stage_fixture_elkjs_payload(repo_root) / "README.md").write_bytes(b"x")


def _missing_payload_file(repo_root: Path) -> None:
    (stage_fixture_elkjs_payload(repo_root) / "lib" / "main.js").unlink()


@pytest.mark.parametrize(
    ("prepare", "named"),
    [
        (lambda repo_root: None, "is missing"),
        (_extra_payload_file, "not exactly LICENSE.md"),
        (_missing_payload_file, "not exactly LICENSE.md"),
        (lambda repo_root: stage_fixture_elkjs_payload(repo_root, version="0.1.0"), "holds elkjs '0.1.0'"),
    ],
    ids=["absent", "an-extra-file", "a-missing-file", "a-stale-version"],
)
def test_artifacts_refuses_a_payload_that_is_not_the_pinned_one_by_name(tmp_path: Path, prepare, named: str) -> None:
    repo_root = make_source_repo(tmp_path, elkjs=False)
    prepare(repo_root)
    runner = FakeRunner(repo_root)

    with pytest.raises(BASE.BuildArtifactsError) as excinfo:
        ARTIFACTS.build_all(repo_root, run=runner, npm="npm")

    message = str(excinfo.value)
    assert named in message
    assert "elkjs" in message
    assert "python scripts/dev.py install" in message
    assert runner.calls == [], "refused before the first build step"
    assert not (repo_root / BASE.DIST_DIRNAME).exists(), "refused before dist/ is touched"


def test_artifacts_fetches_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The payload is checked by ``artifacts`` and never fetched there."""

    def no_network(*_args, **_kwargs):
        raise AssertionError("artifacts reached for the network")

    monkeypatch.setattr(RUNTIME, "_download", no_network)
    monkeypatch.setattr(RUNTIME.urllib.request, "urlopen", no_network)
    repo_root = make_source_repo(tmp_path)

    ARTIFACTS.build_all(repo_root, run=FakeRunner(repo_root), npm="npm")


def test_main_elkjs_flag_stages_and_reports(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    staged: list[Path] = []

    def fake_install(repo_root: Path) -> Path:
        staged.append(repo_root)
        return repo_root / RUNTIME.PACKAGE_ELKJS_DIR

    monkeypatch.setattr(ARTIFACTS, "install_elkjs_payload", fake_install)

    assert ARTIFACTS.main(["--repo-root", str(tmp_path), "--elkjs"]) == 0
    assert staged == [tmp_path.resolve()]
    assert "Staged" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# End-to-end (deselected from the fast run; executed by `dev.py test-artifacts`)
# ---------------------------------------------------------------------------


@pytest.mark.artifact
def test_build_artifacts_produces_the_full_local_artifact_set() -> None:
    """Really build the four wheels + sdists (the specimen generator's the fifth artifact pair) and the ``.vsix``.

    Provisioning is allowed to use the network here (``python -m build`` creates an
    isolated build env, ``npm ci`` restores the locked tree); the *assertions* only
    read local files.
    """
    manifest_path = ARTIFACTS.build_all(REPO_ROOT)
    dist_root = REPO_ROOT / BASE.DIST_DIRNAME

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = ARTIFACTS.read_version(REPO_ROOT)
    assert manifest["version"] == version

    python_dir = dist_root / ARTIFACTS.PYTHON_DIRNAME
    assert len(list(python_dir.glob("*.whl"))) == 4
    assert len(list(python_dir.glob("*.tar.gz"))) == 4
    assert (python_dir / f"swcraft_specimens-{version}-py3-none-any.whl").is_file(), "the generator's wheel"
    assert len(list((dist_root / ARTIFACTS.VSCODE_DIRNAME).glob("*.vsix"))) == 1
    assert len(list((dist_root / ARTIFACTS.DOCS_DIRNAME).glob("*.zip"))) == 1

    # Every wheel carries the root licence and notice in its `.dist-info/licenses/`, every sdist at its root, and the
    # .vsix both (vsce renames the licence `LICENSE.txt`), each byte-equal to the root file.
    root_files = {name: (REPO_ROOT / name).read_bytes() for name in ARTIFACTS.LICENCE_FILENAMES}
    for wheel in sorted(python_dir.glob("*.whl"), key=lambda path: path.as_posix()):
        with zipfile.ZipFile(wheel) as opened:
            for name, content in root_files.items():
                (member,) = [m for m in opened.namelist() if m.endswith(f".dist-info/licenses/{name}")]
                assert opened.read(member) == content, f"{wheel.name}: {member} is not the root {name}"
    for sdist in sorted(python_dir.glob("*.tar.gz"), key=lambda path: path.as_posix()):
        with tarfile.open(sdist) as opened:
            for name, content in root_files.items():
                (member,) = [m for m in opened.getnames() if m.count("/") == 1 and m.endswith(f"/{name}")]
                extracted = opened.extractfile(member)
                assert extracted is not None and extracted.read() == content, f"{sdist.name}: {member}"
    # The agent wheel carries the tracked system prompt, byte-equal.
    with zipfile.ZipFile(python_dir / f"swcraft_agent-{version}-py3-none-any.whl") as opened:
        assert opened.read("swcraft_agent/agent-system-prompt.md") == (REPO_ROOT / AGENT_PACKAGE_PROMPT).read_bytes()
    (vsix,) = (dist_root / ARTIFACTS.VSCODE_DIRNAME).glob("*.vsix")
    with zipfile.ZipFile(vsix) as opened:
        assert opened.read("extension/LICENSE.txt") == root_files["LICENSE"]
        assert opened.read("extension/NOTICE") == root_files["NOTICE"]

    assert {entry["name"] for entry in manifest["artifacts"]} == {
        "swcraft-tools",
        "swcraft-mcp",
        "swcraft-agent",
        "swcraft-specimens",
        "swcraft-vscode",
        "swcraft-guide",
    }

    # Every recorded digest matches the file actually on disk.
    for entry in manifest["artifacts"]:
        path = dist_root / ARTIFACTS.artifact_relative_path(entry)
        assert path.is_file()
        assert entry["sha256"] == BASE.sha256_file(path)
        assert entry["size"] == path.stat().st_size

    sums = (dist_root / ARTIFACTS.SHA256SUMS_FILENAME).read_text(encoding="utf-8")
    assert len(sums.splitlines()) == len(manifest["artifacts"]) == 10

    # The guide ships as one archive, and it is a real rendered site rather than
    # whatever a `mkdocs build` that wrote nothing would have left behind.
    (docs_entry,) = [entry for entry in manifest["artifacts"] if entry["kind"] == "docs"]
    archive = dist_root / ARTIFACTS.artifact_relative_path(docs_entry)
    assert archive.name == f"swcraft-guide-{version}.zip"
    assert f"{docs_entry['sha256']}  {ARTIFACTS.DOCS_DIRNAME}/{archive.name}\n" in sums
    with zipfile.ZipFile(archive) as opened:
        members = opened.namelist()
    root = f"swcraft-guide-{version}"
    assert f"{root}/index.html" in members
    assert ARTIFACTS.DOCS_ARCHIVE_README in members, "the archive must say what it is and that it has to be served"
    assert all(name.startswith(f"{root}/") for name in members if name != ARTIFACTS.DOCS_ARCHIVE_README), (
        "the rendered site must unpack into one directory; only the note sits beside it"
    )
    assert members == sorted(members), "member order is pinned so the archive is reproducible"

    # The wheelhouse is machine-local provisioning, not a release artifact.
    assert not any(
        ARTIFACTS.WHEELHOUSE_DIRNAME in ARTIFACTS.artifact_relative_path(entry) for entry in manifest["artifacts"]
    )
    assert ARTIFACTS.WHEELHOUSE_DIRNAME not in manifest_path.read_text(encoding="utf-8")


@pytest.mark.artifact
def test_the_built_wheel_carries_the_rendered_guide(tmp_path: Path) -> None:
    """The guide payload, asserted against a real wheel rather than a layout.

    The payload is gitignored at the repository root while the wheel's project root is ``packages/tools/``, a
    combination the "no force-include needed" comment in ``packages/tools/pyproject.toml`` says nothing about, so it is
    measured. The render is real and installed into the checkout as ``build_all`` does, so the case does not depend on
    ``dev.py artifacts`` having run. ``search/search_index.json`` is asserted because it is one level down: a
    packaging that shipped only the payload's root would pass on ``index.html``.

    It leaves ``docs/guide/version.md`` and the payload tree in the checkout: both are gitignored build products, and
    removing the payload would delete one the developer's own ``dev.py artifacts`` had installed. That shared state is
    safe because the ``artifact`` stage runs sequentially.
    """
    site_dir = ARTIFACTS.build_docs_site(REPO_ROOT, python_executable=sys.executable, site_dir=tmp_path / "site")
    ARTIFACTS.install_guide_site_payload(REPO_ROOT, site_dir)

    outdir = tmp_path / "wheel"
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(outdir), str(REPO_ROOT / "packages" / "tools")],
        cwd=str(REPO_ROOT),
        check=True,
    )
    (wheel,) = sorted(outdir.glob("swcraft_tools-*.whl"), key=lambda path: path.as_posix())

    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())

    assert "swcraft_tools/guide_site/index.html" in names, (
        "the wheel carries no guide payload -- `swcraft docs` would refuse on every pip install; "
        "the fallback is [tool.hatch.build.targets.wheel] artifacts = ['swcraft_tools/guide_site/**']"
    )
    assert "swcraft_tools/guide_site/search/search_index.json" in names, (
        "the payload's subdirectories did not ship, so the served guide would not search"
    )
    assert f"swcraft_tools/guide_site/{ARTIFACTS.GUIDE_CORPUS_FILENAME}" in names, (
        "the wheel carries no guide corpus -- the assistant's `guide` tool would answer guide-missing"
    )


@pytest.mark.artifact
def test_the_built_wheel_carries_the_passport_schema(tmp_path: Path) -> None:
    """The passport schema is package data beside the pass, so an installed toolchain reads it.

    ``swcraft_tools.passport.schema_text`` reads it through ``importlib.resources``; a wheel without
    it would leave the pass's schema behind in the checkout. Committed under ``packages``, so it
    needs no payload staged first.
    """
    outdir = tmp_path / "wheel"
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(outdir), str(REPO_ROOT / "packages" / "tools")],
        cwd=str(REPO_ROOT),
        check=True,
    )
    (wheel,) = sorted(outdir.glob("swcraft_tools-*.whl"), key=lambda path: path.as_posix())

    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())

    assert "swcraft_tools/model_passport.schema.json" in names, "the wheel carries no passport schema"
    assert "swcraft_tools/passport.py" in names, "the wheel carries no passport pass"


@pytest.mark.artifact
def test_no_sidecar_of_the_payload_rewrite_rides_the_wheel_or_the_sdist(tmp_path: Path) -> None:
    """No sidecar of the payload rewrite rides the wheel or the sdist, against real archives.

    Hatchling ships everything under ``packages``, so ``guide_site.incoming/`` or ``guide_site.outgoing/`` would ship
    if present at build time -- and one can be: ``install_guide_site_payload`` runs just before
    ``build_python_artifacts`` and its last step, removing the superseded tree, is best-effort.
    ``IGNORED_SOURCE_DIRS`` governs the source fingerprint, not packaging. Both sidecars are planted with a file one
    level down too, since an exclusion matching only the directory entry would still carry the contents.

    Two builds: the bare ``python -m build`` is what a release runs, but it builds the wheel from the sdist, so the
    direct ``--wheel`` build is what shows the shared ``[tool.hatch.build]`` table reaches the wheel target. Any
    sidecar already present is removed first, and both are removed afterwards.
    """
    package_dir = REPO_ROOT / ARTIFACTS.PACKAGE_GUIDE_SITE_DIR.parent
    sidecars = [
        package_dir / ARTIFACTS.PACKAGE_GUIDE_SITE_STAGING_DIRNAME,
        package_dir / ARTIFACTS.PACKAGE_GUIDE_SITE_SUPERSEDED_DIRNAME,
    ]
    try:
        for sidecar in sidecars:
            shutil.rmtree(sidecar, ignore_errors=True)
            (sidecar / "search").mkdir(parents=True)
            (sidecar / ARTIFACTS.SITE_INDEX_FILENAME).write_text("<html>stale</html>", encoding="utf-8")
            (sidecar / "search" / "search_index.json").write_text("{}", encoding="utf-8")

        release_outdir = tmp_path / "dist"
        subprocess.run(
            [sys.executable, "-m", "build", "--outdir", str(release_outdir), str(REPO_ROOT / "packages" / "tools")],
            cwd=str(REPO_ROOT),
            check=True,
        )
        wheel_outdir = tmp_path / "wheel"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "build",
                "--wheel",
                "--outdir",
                str(wheel_outdir),
                str(REPO_ROOT / "packages" / "tools"),
            ],
            cwd=str(REPO_ROOT),
            check=True,
        )
        (release_wheel,) = sorted(release_outdir.glob("swcraft_tools-*.whl"), key=lambda path: path.as_posix())
        (sdist,) = sorted(release_outdir.glob("swcraft_tools-*.tar.gz"), key=lambda path: path.as_posix())
        (direct_wheel,) = sorted(wheel_outdir.glob("swcraft_tools-*.whl"), key=lambda path: path.as_posix())
        with zipfile.ZipFile(release_wheel) as archive:
            release_wheel_names = archive.namelist()
        with tarfile.open(sdist) as archive:
            sdist_names = archive.getnames()
        with zipfile.ZipFile(direct_wheel) as archive:
            direct_wheel_names = archive.namelist()
    finally:
        for sidecar in sidecars:
            shutil.rmtree(sidecar, ignore_errors=True)

    archives = (
        ("wheel of the release build", release_wheel_names),
        ("sdist", sdist_names),
        ("directly built wheel", direct_wheel_names),
    )
    for dirname in (ARTIFACTS.PACKAGE_GUIDE_SITE_STAGING_DIRNAME, ARTIFACTS.PACKAGE_GUIDE_SITE_SUPERSEDED_DIRNAME):
        for label, names in archives:
            carried = [name for name in names if f"/{dirname}/" in f"/{name}"]
            assert carried == [], (
                f"the {label} carries {len(carried)} file(s) from {dirname}/, so a payload rewrite whose "
                f"cleanup failed would ship a stale or half-copied guide: {sorted(carried)[:3]}"
            )


def test_the_agent_package_carries_its_system_prompt_as_source() -> None:
    """The prompt an installation reads ships because it is package source, not a build copy.

    It is tracked, not ignored, inside ``packages/agent/pyproject.toml``'s packaged directory, and a source of the
    artifacts (an edit marks ``dist/`` stale). That the build writes no copy is ``test_build_artifacts_guide.py``'s
    ``test_build_all_writes_two_trees_and_the_named_files_outside_dist``; that a real wheel carries it is
    ``test_build_artifacts_produces_the_full_local_artifact_set``'s.
    """
    relative = AGENT_PACKAGE_PROMPT.as_posix()
    assert (REPO_ROOT / AGENT_PACKAGE_PROMPT).is_file(), f"{relative} is missing"
    pyproject = tomllib.loads((REPO_ROOT / "packages" / "agent" / "pyproject.toml").read_text(encoding="utf-8"))
    (package,) = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]
    assert relative.startswith(f"packages/agent/{package}/"), f"{relative} is outside the packaged {package}"
    assert relative not in ARTIFACTS.GENERATED_SOURCE_FILES, "the prompt is a source of the artifacts"
    tracked = subprocess.run(
        ["git", "ls-files", "--error-unmatch", relative],
        cwd=REPO_ROOT,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert tracked.returncode == 0, f"{relative} is not tracked (this test needs a git checkout): {tracked.stderr}"
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "-q", relative], cwd=REPO_ROOT, capture_output=True, check=False
    )
    assert ignored.returncode == 1, f"{relative} is VCS-ignored, so hatchling would leave it out of the wheel"


def test_install_licence_payload_copies_both_root_files_into_every_python_project(tmp_path: Path) -> None:
    """Each wheel and sdist carries the root licence and notice, copied to each project's root.

    There hatchling's default ``license-files`` patterns find them; that a real wheel carries them is
    ``test_build_artifacts_produces_the_full_local_artifact_set``'s.
    """
    repo_root = make_source_repo(tmp_path)
    (repo_root / "packages" / "tools" / "LICENSE").write_text("stale\n", encoding="utf-8", newline="\n")

    copies = ARTIFACTS.install_licence_payload(repo_root)

    assert sorted(path.relative_to(repo_root).as_posix() for path in copies) == sorted(
        f"{BASE.PACKAGES_DIR.as_posix()}/{project}/{name}"
        for project in ARTIFACTS.PYTHON_PROJECTS
        for name in ARTIFACTS.LICENCE_FILENAMES
    )
    for path in copies:
        assert path.read_bytes() == (repo_root / path.name).read_bytes(), f"{path} is not the root file's bytes"
    assert not any(path.name.endswith(".incoming") for path in (repo_root / "packages" / "tools").iterdir()), (
        "no staging name beside the copy: hatchling's LICEN[CS]E* pattern would ship it"
    )


@pytest.mark.parametrize("name", ["LICENSE", "NOTICE"])
def test_install_licence_payload_refuses_a_missing_root_file(tmp_path: Path, name: str) -> None:
    repo_root = make_source_repo(tmp_path)
    (repo_root / name).unlink()

    with pytest.raises(BASE.BuildArtifactsError, match=name):
        ARTIFACTS.install_licence_payload(repo_root)

    assert not (repo_root / "packages" / "tools" / name).exists(), "nothing staged when a root file is missing"


def test_build_all_stages_the_licence_files_before_the_first_wheel(tmp_path: Path) -> None:
    repo_root = make_source_repo(tmp_path)
    staged_at_first_build: list[bool] = []

    class Recording(FakeRunner):
        def __call__(self, argv, cwd):  # type: ignore[override]
            if list(argv[1:3]) == ["-m", "build"] and not staged_at_first_build:
                staged_at_first_build.append(
                    all(
                        (repo_root / BASE.PACKAGES_DIR / project / name).is_file()
                        for project in ARTIFACTS.PYTHON_PROJECTS
                        for name in ARTIFACTS.LICENCE_FILENAMES
                    )
                )
            return super().__call__(argv, cwd)

    ARTIFACTS.build_all(repo_root, run=Recording(repo_root), npm="npm")

    assert staged_at_first_build == [True]


def test_the_staged_licence_copies_are_gitignored_and_no_source_of_the_artifacts(tmp_path: Path) -> None:
    entries = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    packages = BASE.PACKAGES_DIR.as_posix()
    for project in (*(f"{packages}/{label}" for label in ARTIFACTS.PYTHON_PROJECTS), BASE.VSCODE_PROJECT):
        for name in ARTIFACTS.LICENCE_FILENAMES:
            assert f"/{project}/{name}" in entries, f"{project}/{name} is a build product and must be ignored"
    for name in ARTIFACTS.LICENCE_FILENAMES:
        assert f"{BASE.VSCODE_PROJECT}/{name}" in ARTIFACTS.GENERATED_SOURCE_FILES
    for name in ARTIFACTS.LICENCE_FILENAMES:
        assert name in ARTIFACTS.ARTIFACT_SOURCE_FILES, f"an edit to the root {name} must mark dist/ stale"

    repo_root = make_source_repo(tmp_path)
    before = ARTIFACTS.source_inventory(repo_root)
    for name in ARTIFACTS.LICENCE_FILENAMES:
        (repo_root / BASE.VSCODE_PROJECT / name).write_bytes((repo_root / name).read_bytes())
    assert ARTIFACTS.source_inventory(repo_root) == before, "a staged .vsix copy changed the fingerprint"
    (repo_root / "LICENSE").write_text("edited\n", encoding="utf-8", newline="\n")
    assert ARTIFACTS.source_inventory(repo_root) != before, "an edited root licence left the fingerprint"
