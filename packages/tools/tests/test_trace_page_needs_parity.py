"""The trace page never disagrees with ``needs.json``: both outputs of one model, compared on what the file publishes.

Three models: ``examples/basic``; the working cycle (:func:`trace_models.cycle_model`) with its requirements brought
in by the product's import; and :func:`trace_models.every_link_state`, holding every state a link can be in, with
UUIDs from the product's minter, so a need id is the UUID form. Two comparisons:

- **links**: every element need's ``satisfies`` and ``satisfies_unconfirmed``, as ``(need id, requirement id,
  confirmed)``, equal the page's sites, each site's holder mapped to its need id by the exporter's own rule;
- **architecture requirements**: their ids, and their ``derived_from`` and ``derived_from_unconfirmed``, equal the
  page's rows and parents for them.

What it does not reach: the incoming requirements' texts and parents and every version, which no need carries
(``test_trace_page.py`` compares them with the model); a model ``needs.json`` refuses, which the page draws with no
file to compare with; and one known difference on a model it accepts, pinned below as such: a requirement-form parent
whose id equals an element-form parent's need id (``SWC-Ctl@1`` beside ``swc:Ctl``, the id no row's) is two parents
on the page and one confirmed link in the file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run_swcraft
from model_builders import answer_own_names
from repo_paths import REPO_ROOT
from swcraft_tools.element_identity import mint_uuid
from swcraft_tools.model_view import ModelView
from swcraft_tools.writer import needs_export
from swcraft_tools.writer.trace_page import TraceData, TraceParent, TraceSite, build_trace_data
from trace_models import (
    CYCLE_REQUIREMENTS,
    TraceModel,
    cycle_model,
    cycle_need,
    cycle_needs,
    every_link_state,
    write_project,
)

_REQUIREMENT_TYPES = set(needs_export.REQUIREMENT_TYPES.values())


def _published_uuid(view: ModelView, layer: str, name: str) -> str | None:
    """The UUID the exporter publishes for the top-level element *name* of *layer*: none for a task or hardware."""
    if layer == "swc":
        return next(swc.uuid for swc in view.swcs if swc.name == name)
    if layer == "interfaces":
        return needs_export._interface_uuid(next(each for each in view.interfaces if each.name == name))
    if layer == "compositions":
        return next(each.uuid for each in view.compositions if each.name == name)
    return None


def _holder_need(view: ModelView, data: TraceData, site: TraceSite) -> str:
    """The need id the exporter gives the holder of *site*."""
    element = data.elements[site.element]
    if site.member is None:
        return needs_export._element_id(element.layer, element.name, _published_uuid(view, element.layer, element.name))
    kind, name = site.member
    swc = next(swc for swc in view.swcs if swc.name == element.name)
    members = swc.ports if kind == "port" else swc.runnables
    uuid = next(member.uuid for member in members if member.name == name)
    return needs_export._member_id(kind, element.name, name, uuid)


def _parent_target(view: ModelView, data: TraceData, parent: TraceParent) -> str:
    """The id a ``derived_from`` link to *parent* is written by."""
    if parent.requirement is not None:
        return parent.requirement
    if parent.element is not None:
        element = data.elements[parent.element]
        return needs_export._element_id(element.layer, element.name, _published_uuid(view, element.layer, element.name))
    assert parent.reference is not None
    return needs_export._element_id(*parent.reference)


def _needs(root: Path) -> dict[str, dict[str, Any]]:
    document = json.loads(needs_export.build_needs_json(str(root), "Parity"))
    return document["versions"][document["current_version"]]["needs"]


def _assert_parity(root: Path) -> TraceData:
    needs = _needs(root)
    view = ModelView(root)
    data = build_trace_data(view)

    published = {
        (need_id, target, confirmed)
        for need_id, need in needs.items()
        if need["type"] == needs_export.ELEMENT_TYPE
        for field, confirmed in ((needs_export.SATISFIES, True), (needs_export.SATISFIES_UNCONFIRMED, False))
        for target in need.get(field, ())
    }
    shown = {(_holder_need(view, data, site), site.requirement, site.confirmed) for site in data.sites}
    assert shown == published
    assert len(shown) == len(data.sites)

    architecture = {need_id: need for need_id, need in needs.items() if need["type"] in _REQUIREMENT_TYPES}
    rows = {row.id: row for row in data.rows if row.source == "architecture"}
    assert set(rows) == set(architecture)
    for identifier, row in rows.items():
        need = architecture[identifier]
        for field, confirmed in ((needs_export.DERIVED_FROM, True), (needs_export.DERIVED_FROM_UNCONFIRMED, False)):
            shown_parents = [
                _parent_target(view, data, parent) for parent in row.parents if parent.confirmed is confirmed
            ]
            assert sorted(shown_parents) == sorted(need.get(field, ())), (identifier, field)
    return data


def test_examples_basic() -> None:
    data = _assert_parity(REPO_ROOT / "examples" / "basic" / "model")

    assert data.sites


def test_the_working_cycle_imported_by_the_product(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = write_project(cycle_model(), tmp_path / "project")
    source = tmp_path / "needs.json"
    needs = cycle_needs(*(cycle_need(row[0]) for row in CYCLE_REQUIREMENTS))
    source.write_text(json.dumps(needs), encoding="utf-8", newline="\n")
    answer_own_names(manifest, source)
    argv = [
        "import",
        "requirements",
        "--source",
        str(source),
        "--project",
        str(manifest),
    ]
    assert run_swcraft(argv, monkeypatch, capsys)[0] == 0

    data = _assert_parity(tmp_path / "project" / "model")

    assert len(data.rows) == len(CYCLE_REQUIREMENTS)
    assert {site.requirement for site in data.sites} == {"PL-1", "PF-1", "PF-2"}


def test_every_link_state(tmp_path: Path) -> None:
    # Broken on purpose, so the engine assigns nothing: the product's minter gives what is written by hand.
    model = every_link_state()
    for relative in ("swc/app/Ctl.yaml", "swc/app/Other.yaml", "interfaces/IFlow.yaml", "compositions/Top.yaml"):
        document = model.get(relative)
        for member in (document, *document.get("ports", ()), *document.get("runnables", ())):
            member["uuid"] = mint_uuid()
    root = model.write(tmp_path / "model")

    data = _assert_parity(root)

    assert {site.confirmed for site in data.sites} == {True, False}
    assert data.not_held
    assert any(parent.reference is not None for row in data.rows for parent in row.parents)


def test_the_known_difference_a_requirement_parent_named_like_an_element_need(tmp_path: Path) -> None:
    """``SWC-Ctl@1`` names no requirement and ``swc:Ctl`` a component with no UUID, whose need id is ``SWC-Ctl``."""
    model = TraceModel()
    model.requirement("ARCH-1", "Architecture", source="architecture", derived_from=["SWC-Ctl@1", "swc:Ctl"])
    model.component("Ctl")
    root = model.write(tmp_path / "model")

    (need,) = [need for need in _needs(root).values() if need["type"] in _REQUIREMENT_TYPES]
    assert (need.get(needs_export.DERIVED_FROM), need.get(needs_export.DERIVED_FROM_UNCONFIRMED)) == (["SWC-Ctl"], None)
    (row,) = build_trace_data(root).rows
    assert row.parents == (TraceParent(False, requirement="SWC-Ctl"), TraceParent(True, element=0))
