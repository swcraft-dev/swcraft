"""Fixtures the builder's test modules share: one download attempt, the fixture notices, a written runtime payload."""

from __future__ import annotations

import json
import sysconfig
from datetime import UTC, datetime
from pathlib import Path

import pytest
from build_artifacts_support import (
    BASE,
    FIXTURE_ELKJS_VERSION,
    FIXTURE_EXTENSIONS,
    FIXTURE_NODE_VERSION,
    FIXTURE_PYTHON_BUILD_TAG,
    FIXTURE_PYTHON_VERSION,
    RUNTIME,
    fixture_node_body,
    fixture_python_body,
    fixture_target,
    fixture_vsix_body,
)

RuntimeVersions = RUNTIME.RuntimeVersions


@pytest.fixture(autouse=True, name="_no_download_retry")
def no_download_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every download and Marketplace query in a test module that imports this fixture makes one attempt by default.

    With the real ``DOWNLOAD_RETRY_WAITS`` each test whose fake fails transport on every
    attempt would sleep 65 s -- four of them, 260 s added to the fast gate. The retry's own
    tests set the waits to ``(0, 0, 0)`` and record them through a patched ``time.sleep``.
    """
    monkeypatch.setattr(RUNTIME, "DOWNLOAD_RETRY_WAITS", ())


#: The ``created_at`` every fixture ``PLATFORM.json`` carries, pinned so two builds of the fixture are byte-identical:
#: ``wheelhouse_platform()`` stamps the current second, and the archive copies the
#: file in verbatim. ``check_wheelhouse_platform`` compares only ``python_version``
#: and ``platform_tag``, so pinning the third key changes nothing it reads.
FIXTURE_STAMP_MOMENT = datetime(2026, 1, 1, tzinfo=UTC)


#: The ``THIRD-PARTY-NOTICES.md`` every workstation fixture carries. The archive builder never opens it.
FIXTURE_NOTICES = "# Third-party notices\n"


def write_runtime_payload(repo_root: Path, token: str | None = None) -> Path:
    """Write what a successful ``runtime`` stage leaves in ``dist/runtime/`` for *token*; return the directory.

    *token* defaults to the running platform's -- which every archive case pins through
    ``mapped_build_host`` -- so the record agrees with the archive being built.
    """
    token = BASE.workstation_platform_token() if token is None else token
    directory = repo_root / BASE.DIST_DIRNAME / RUNTIME.RUNTIME_DIRNAME
    directory.mkdir(parents=True, exist_ok=True)
    (directory / RUNTIME.node_payload_filename(token)).write_bytes(fixture_node_body(token))
    (directory / RUNTIME.PYTHON_PAYLOAD_FILENAME).write_bytes(fixture_python_body(token))
    # The build-time tree `runtime` unpacks for `wheelhouse`, so a case can show it never travels.
    interpreter = RUNTIME.runtime_python(repo_root / BASE.DIST_DIRNAME, token)
    interpreter.parent.mkdir(parents=True, exist_ok=True)
    interpreter.write_bytes(b"the carried interpreter, unpacked at build time\n")
    for ident, _, _ in FIXTURE_EXTENSIONS:
        (directory / RUNTIME.extension_payload_filename(ident)).write_bytes(
            fixture_vsix_body(ident, fixture_target(ident, token))
        )
    (directory / RUNTIME.THIRD_PARTY_NOTICES_FILENAME).write_text(FIXTURE_NOTICES, encoding="utf-8", newline="\n")
    record = RUNTIME.runtime_record(
        versions=RuntimeVersions(
            node_version=FIXTURE_NODE_VERSION,
            python_version=FIXTURE_PYTHON_VERSION,
            python_build_tag=FIXTURE_PYTHON_BUILD_TAG,
        ),
        elkjs_version=FIXTURE_ELKJS_VERSION,
        # What the fixture PLATFORM.json says too, so the exact wheelhouse check passes.
        python_platform_tag=sysconfig.get_platform(),
        token=token,
        extensions=[
            {"id": ident, "version": version, "target": fixture_target(ident, token)}
            for ident, version, _ in FIXTURE_EXTENSIONS
        ],
        now=FIXTURE_STAMP_MOMENT,
    )
    (directory / RUNTIME.RUNTIME_RECORD_FILENAME).write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return directory


def notice_section(notices: str, ident: str) -> str:
    """Return the ``### `<id>` <version>`` section of *notices*, up to the next heading of that level or the end."""
    sections = [section for section in notices.split("\n### ") if section.startswith(f"`{ident}` ")]
    assert len(sections) == 1, f"the notices hold {len(sections)} sections for {ident}"
    return "### " + sections[0]
