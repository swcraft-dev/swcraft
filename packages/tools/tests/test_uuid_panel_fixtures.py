"""The extension's recorded ``check-model`` document of a missing UUID: what the CLI prints, the TypeScript side reads.

``vscode_extension/src/fixtures/uuid/check-model-missing.json`` is the stdout of
``swcraft check-model --format json`` over a copy of ``examples/basic`` whose ``ExampleConsumerSWC`` had every
``uuid:`` line removed by hand; ``uuidHelp.test.ts`` parses it. The test runs the CLI afresh and holds the committed
file equal to its output: a change detector, never a correctness proof. Re-record it the same way, after reading the
difference, when the CLI's output moves.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fixed_uuids import without_uuid_lines
from repo_paths import REPO_ROOT
from swcraft_tools.cli import main

RECORDED = REPO_ROOT / "vscode_extension" / "src" / "fixtures" / "uuid" / "check-model-missing.json"
EXAMPLE = REPO_ROOT / "examples" / "basic"


def test_the_recorded_missing_uuid_document_is_the_clis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copytree(EXAMPLE / "model", tmp_path / "model")
    shutil.copyfile(EXAMPLE / "swcraft.yaml", tmp_path / "swcraft.yaml")
    component = tmp_path / "model" / "swc" / "example" / "ExampleConsumerSWC.yaml"
    text = component.read_text(encoding="utf-8")
    assert without_uuid_lines(text) != text
    component.write_text(without_uuid_lines(text), encoding="utf-8", newline="\n")
    monkeypatch.setattr(
        "sys.argv", ["swcraft", "check-model", "--project", str(tmp_path / "swcraft.yaml"), "--format", "json"]
    )

    main()

    assert capsys.readouterr().out == RECORDED.read_text(encoding="utf-8")
