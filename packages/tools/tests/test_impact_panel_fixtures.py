"""The Impact view's recorded documents: what the CLI writes, the TypeScript side reads.

Each file under ``vscode_extension/src/fixtures/impact/`` is, or is shaped from, the stdout of
``swcraft impact --format json -- <name>`` on ``examples/basic`` with no ``--depth`` (the run the
Impact view makes); ``navigationCore.references.test.ts`` and the view's tests parse it. Every
test here runs the CLI afresh and holds the committed file equal to its output.

Recorded: ``IExample.json`` (six dependents in five layers), ``REQ_EXAMPLE_001.json`` (two direct
dependents, four transitive), ``NoSuchElement.json`` (an empty ``matched``), ``Root.json`` (no
dependents). Shaped from a fresh run: ``two-roots.json`` (a second matched layer, a name two layers
declare) and ``unknown-token.json`` (a row of a layer token no ``references.json`` layer carries,
and a matched token no layer carries: a toolchain newer than the extension).

They are **change detectors, never correctness proofs**: regenerate them deliberately, after
reading the difference, with
``.venv/bin/python scripts/panel_fixtures.py impact``, never to make a red run green.
"""

from __future__ import annotations

import json

import pytest
from repo_scripts import panel_fixtures_module

_PANELS = panel_fixtures_module()

FIXTURES = _PANELS.IMPACT_FIXTURES
UNKNOWN_TOKEN = _PANELS.UNKNOWN_TOKEN


@pytest.mark.parametrize("name", sorted(_PANELS.IMPACT_CASES))
def test_the_committed_document_is_the_cli_s(name: str) -> None:
    assert (FIXTURES / name).read_text(encoding="utf-8") == _PANELS.IMPACT_CASES[name]()


def test_the_documents_hold_what_the_panel_tests_need() -> None:
    """Each case shows what its name says, so a model edit cannot hollow one out."""
    read = {name: json.loads((FIXTURES / name).read_text(encoding="utf-8")) for name in _PANELS.IMPACT_CASES}
    for document in read.values():
        assert document["depth"] is None, "the view's run is the whole walk"
    interface = read["IExample.json"]["matched"]["interface"]
    assert [row["layer"] for row in interface] == ["swc", "swc", "connector", "composition", "task", "sequence"]
    assert all(row["detail"] for row in interface)
    requirement = read["REQ_EXAMPLE_001.json"]["matched"]["requirement"]
    # The two components link it directly (no detail); the rest are reached through them.
    assert [row["detail"] for row in requirement[:2]] == ["", ""]
    assert {row["layer"] for row in requirement[2:]} == {"connector", "composition", "task", "sequence"}
    assert read["NoSuchElement.json"]["matched"] == {}
    assert read["Root.json"]["matched"] == {"composition": []}
    assert list(read["two-roots.json"]["matched"]) == ["interface", "swc"]
    unknown = read["unknown-token.json"]["matched"]
    assert list(unknown) == ["interface", UNKNOWN_TOKEN]
    assert unknown["interface"][-1]["layer"] == UNKNOWN_TOKEN


@pytest.mark.parametrize(("code", "status"), [(None, 0), (0, 0), (3, 3), ("refused with a message", 1)])
def test_a_cli_exit_maps_to_its_status(monkeypatch: pytest.MonkeyPatch, code: object, status: int) -> None:
    def exits() -> None:
        raise SystemExit(code)

    monkeypatch.setattr(_PANELS, "cli_main", exits)
    assert _PANELS._run_cli("impact") == (status, "")


def test_a_refused_regeneration_exits_1_naming_the_refusal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuses() -> None:
        raise RuntimeError("impact refused IExample")

    monkeypatch.setitem(_PANELS.WRITERS, "impact", refuses)
    with pytest.raises(SystemExit) as raised:
        _PANELS.main(["impact"])
    assert raised.value.code == 1
    assert "impact refused IExample" in capsys.readouterr().err
