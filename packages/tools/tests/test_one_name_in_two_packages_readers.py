"""Every reader a user reaches tells a component and a composition of one name apart.

The model is ``examples/basic`` with a composition ``ExampleSWC`` (``package: Compositions``, a member of ``Root``)
beside the component ``ExampleSWC``; each satisfies a requirement of its own. Each reader runs through its live entry
(the CLI's ``main``, the editing engine's ``handle_request``, ``requirement_link_parts.propose_links``) and must name
the right one of the pair: by its layer, its need id, its link label, its view or its file. Nothing new is linked to a
composition, so the link view and ``propose_links`` list the component alone and Apply writes into its file alone;
the composition's link in the model is still named by its own label.

What it does not reach: a function handed both layers' names in one list by a caller. ``trace.satisfying_elements_of``
is such a place: it folds equal names across layers into one key, and its one reader, the traceability check that
``check-model`` runs, reads only the keys; a reader of its values would have to split it first. Nor does it reach
the MCP and agent packages' rendering, the extension, or consumers outside SWCraft.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run_swcraft
from engine_model import assign_uuids
from link_store_support import write_approvals
from lxml import etree
from node_support import requires_node
from repo_paths import REPO_ROOT
from scratch_git import git
from swcraft_tools.editing.authorization import ApprovalDecision
from swcraft_tools.editing.engine import ChangeSetProposal, HostChannel, handle_request
from swcraft_tools.link_identity import NEVER_LINKED
from swcraft_tools.model_state import load_model_state
from swcraft_tools.project import require_project
from swcraft_tools.requirement_link_parts import LinkAsk, PartBound, propose_links
from swcraft_tools.requirement_links import NO_DOCUMENT_STEM
from swcraft_tools.writer import trace_page
from swcraft_tools.yaml_load import load_yaml_document
from trace_models import approvals_file, person_approval

NAME = "ExampleSWC"
#: The member of ``Root`` that places the composition.
GROUP = "ExampleGroup"
COMPONENT_FILE = "swc/example/ExampleSWC.yaml"
COMPOSITION_FILE = "compositions/ExampleSWC.yaml"
#: ``examples/basic``'s requirement, which the component satisfies.
COMPONENT_REQUIREMENT = "REQ_EXAMPLE_001"
COMPOSITION_REQUIREMENT = "REQ_EXAMPLE_002"

#: Each side of the pair: its layer and its file.
SIDES = [("swc", COMPONENT_FILE), ("compositions", COMPOSITION_FILE)]
_SIDE_IDS = ["component", "composition"]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _requirement(model_root: Path, identifier: str, title: str) -> None:
    _write(
        model_root / "requirements" / f"{identifier}.yaml",
        f"id: {identifier}\ntitle: {title}\ndescription: {title}.\nreq_type: req\nversion: 1\nsource: architecture\n",
    )


def _copy_basic(base: Path) -> Path:
    """Copy ``examples/basic`` without its outputs; return the project directory."""
    root = base / "basic"
    shutil.copytree(REPO_ROOT / "examples" / "basic", root, ignore=shutil.ignore_patterns("dist", "views"))
    return root


def _add_the_composition(root: Path) -> None:
    """Add the composition :data:`NAME`, its requirement and its member of ``Root``; assign the new UUIDs."""
    model_root = root / "model"
    _requirement(model_root, COMPOSITION_REQUIREMENT, "The composition groups the example functionality")
    _write(
        model_root / COMPOSITION_FILE,
        f"name: {NAME}\ntitle: A composition named like a component\npackage: Compositions\nmembers: []\n"
        f"satisfies:\n  - {COMPOSITION_REQUIREMENT}@1\n",
    )
    root_file = model_root / "compositions" / "Root.yaml"
    text = root_file.read_text(encoding="utf-8")
    anchor = "\nuuid: "
    assert text.count(anchor) == 1
    member = f"\n  - name: {GROUP}\n    composition: {NAME}"
    root_file.write_text(text.replace(anchor, member + anchor), encoding="utf-8", newline="\n")
    assign_uuids(model_root)


@pytest.fixture
def manifest(tmp_path: Path) -> Path:
    root = _copy_basic(tmp_path)
    _add_the_composition(root)
    return root / "swcraft.yaml"


def _document(path: Path) -> Any:
    return load_yaml_document(path.read_text(encoding="utf-8"))


def _uuid(manifest: Path, storage: str) -> str:
    return _document(manifest.parent / "model" / storage)["uuid"]


def _files(model_root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(model_root).as_posix(): path.read_bytes()
        for path in sorted(model_root.rglob("*"), key=lambda path: path.as_posix())
        if path.is_file()
    }


def _changed(before: dict[str, bytes], after: dict[str, bytes]) -> set[str]:
    return {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}


def _json_of(argv: list[str], manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> Any:
    code, out, err = run_swcraft([*argv, "--format", "json", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, err) == (0, ""), out + err
    return json.loads(out)


def test_check_model_accepts_the_pair(manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    """The model every other test reads is valid; its traceability check reads ``satisfying_elements_of``'s keys."""
    code, out, err = run_swcraft(["check-model", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, err) == (0, ""), out + err


def test_diff_adds_one_composition_and_changes_no_component(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    root = _copy_basic(tmp_path)
    git("init", cwd=root)
    git("add", "-A", cwd=root)
    git("commit", "-m", "without the composition", cwd=root)
    _add_the_composition(root)

    layers = _json_of(["diff"], root / "swcraft.yaml", monkeypatch, capsys)["layers"]

    assert layers["compositions"]["added"] == [NAME]
    assert layers["compositions"]["removed"] == []
    assert [change["key"] for change in layers["compositions"]["changed"]] == ["Root"]
    assert layers["swcs"] == {"added": [], "removed": [], "changed": [], "rename_hints": []}


def test_impact_names_both_roots_each_under_its_layer(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    matched = _json_of(["impact", NAME], manifest, monkeypatch, capsys)["matched"]

    def dependents(layer: str) -> set[tuple[str, str, str]]:
        return {
            (entry["layer"], entry["name"], detail["value"]) for entry in matched[layer] for detail in entry["details"]
        }

    assert set(matched) == {"swc", "composition"}
    assert dependents("composition") == {("composition", "Root", GROUP)}
    assert dependents("swc") == {("composition", "Root", NAME), ("connector", "Example_to_Consumer", f"{NAME}.pOut")}


def test_generate_needs_writes_one_need_per_element_with_its_own_link(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    code, out, err = run_swcraft(["generate", "needs", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, err) == (0, ""), out + err
    document = json.loads((manifest.parent / "dist" / "needs.json").read_text(encoding="utf-8"))
    needs = document["versions"][document["current_version"]]["needs"]
    by_file = {need["swcraft_path"]: need for need in needs.values() if need.get("title") == NAME}

    assert set(by_file) == {COMPONENT_FILE, COMPOSITION_FILE}
    component, composition = by_file[COMPONENT_FILE], by_file[COMPOSITION_FILE]
    assert (component["id"], component["satisfies"]) == (
        f"SWC-{_uuid(manifest, COMPONENT_FILE)}",
        [COMPONENT_REQUIREMENT],
    )
    assert (composition["id"], composition["satisfies"]) == (
        f"COMP-{_uuid(manifest, COMPOSITION_FILE)}",
        [COMPOSITION_REQUIREMENT],
    )


def test_links_view_lists_the_component_alone_and_each_link_by_its_own_label(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    view = _json_of(["links", "view"], manifest, monkeypatch, capsys)
    labels = [element["label"] for element in view["elements"]]
    links = {requirement["id"]: requirement["links"] for requirement in view["requirements"]}

    assert view["problems"] == []
    assert (labels.count(f"swc:{NAME}"), labels.count(f"composition:{NAME}")) == (1, 0)
    assert {"element": f"swc:{NAME}", "version": 1} in links[COMPONENT_REQUIREMENT]
    assert {"element": f"composition:{NAME}", "version": 1} not in links[COMPONENT_REQUIREMENT]
    assert links[COMPOSITION_REQUIREMENT] == [{"element": f"composition:{NAME}", "version": 1}]


def test_propose_links_offers_the_component_by_its_own_label_and_not_the_composition(manifest: Path) -> None:
    project = require_project(str(manifest))
    page = propose_links(project, LinkAsk(document=NO_DOCUMENT_STEM, elements_after=""), PartBound(budget=10**7))
    kinds = {element["label"]: element["kind"] for element in page["elements"]}

    assert page["elements_next"] is None
    assert kinds[f"swc:{NAME}"] == "swc" and f"composition:{NAME}" not in kinds


def test_links_apply_writes_the_component_s_link_into_its_file_alone_and_no_composition_link(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    model_root = manifest.parent / "model"
    _requirement(model_root, "REQ_EXAMPLE_003", "The composition is the unit of integration")
    _requirement(model_root, "REQ_EXAMPLE_004", "The component is the unit of behaviour")
    project = require_project(str(manifest))
    held = {each.id: each for each in load_model_state(project.resolved_model_root)["requirements"]}
    approvals = [
        person_approval(held["REQ_EXAMPLE_003"], {"kind": "composition", "owner": None, "name": NAME}),
        person_approval(held["REQ_EXAMPLE_004"], {"kind": "swc", "owner": None, "name": NAME}),
    ]
    write_approvals(project, approvals_file(None, approvals), None)
    before = _files(model_root)

    code, out, err = run_swcraft(["links", "apply", "--project", str(manifest)], monkeypatch, capsys)

    assert (code, err) == (0, ""), out + err
    assert NEVER_LINKED in out
    assert _changed(before, _files(model_root)) == {COMPONENT_FILE}
    assert _document(model_root / COMPONENT_FILE)["satisfies"][-1] == "REQ_EXAMPLE_004@1"
    assert _document(model_root / COMPOSITION_FILE)["satisfies"] == [f"{COMPOSITION_REQUIREMENT}@1"]


def test_the_trace_page_holds_two_elements_each_with_its_own_requirement(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    code, out, err = run_swcraft(["generate", "trace", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, err) == (0, ""), out + err
    page = (manifest.parent / "dist" / "trace.html").read_text(encoding="utf-8")
    opening = f'<script type="application/json" id="{trace_page.DATA_SCRIPT_ID}">'
    assert page.count(opening) == 1
    data = json.loads(page.split(opening, 1)[1].split("</script>", 1)[0])
    elements = data["elements"]
    pair = {index for index, element in enumerate(elements) if element["name"] == NAME}

    assert sorted(
        (elements[index]["layer"], elements[index]["kind"], elements[index]["storage"]) for index in pair
    ) == [
        ("compositions", "composition", COMPOSITION_FILE),
        ("swc", "swc", COMPONENT_FILE),
    ]
    assert {
        (elements[site["element"]]["layer"], site["requirement"], site["confirmed"])
        for site in data["sites"]
        if site["element"] in pair
    } == {("swc", COMPONENT_REQUIREMENT, True), ("compositions", COMPOSITION_REQUIREMENT, True)}


@pytest.fixture
def node() -> str:
    return requires_node()


def test_generate_diagrams_draws_views_for_the_composition_alone_and_the_component_as_a_member(
    manifest: Path, node: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    code, out, err = run_swcraft(["generate", "diagrams", "--project", str(manifest)], monkeypatch, capsys)
    assert (code, err) == (0, ""), out + err
    views = manifest.parent / "views"

    def members(view: str) -> set[tuple[str | None, ...]]:
        tree = etree.parse(str(views / f"{view}.svg"))
        return {
            (each.get("data-name"), each.get("data-type"), each.get("data-kind"))
            for each in tree.iter()
            if each.get("data-role") == "member"
        }

    assert sorted(path.name for path in views.glob(f"*{NAME}*")) == [
        f"ibd-{NAME}.html",
        f"ibd-{NAME}.svg",
        f"overview-{NAME}.html",
        f"overview-{NAME}.svg",
    ]
    frames = [each for each in etree.parse(str(views / f"ibd-{NAME}.svg")).iter() if each.get("data-role") == "frame"]
    assert [(frame.get("data-name"), frame.get("data-parents")) for frame in frames] == [(NAME, f"Root#{GROUP}")]
    assert {(NAME, NAME, "component"), (GROUP, NAME, "composition")} <= members("ibd-Root")


@pytest.mark.parametrize(("layer", "storage"), SIDES, ids=_SIDE_IDS)
def test_list_and_query_of_each_layer_answer_its_own_element(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any, layer: str, storage: str
) -> None:
    listed = _json_of(["list", layer], manifest, monkeypatch, capsys)["layers"][layer]["elements"]
    queried = _json_of(["query", layer, "--where", f"name={NAME}", "--form", "full"], manifest, monkeypatch, capsys)[
        "elements"
    ]

    assert listed.count(NAME) == 1
    assert [(element["name"], element["uuid"]) for element in queried] == [(NAME, _uuid(manifest, storage))]


def _approve(proposal: ChangeSetProposal) -> ApprovalDecision:
    return ApprovalDecision(change_set_id=proposal.change_set_id, baseline=proposal.baseline, approved=True)


def _commit(manifest: Path, *operations: dict[str, Any]) -> None:
    project = manifest.parent
    baseline = handle_request({"operation": "discover", "form": "baseline"}, project=project)["baseline"]
    request = {"operation": "change_set", "baseline": baseline, "operations": list(operations)}
    response = handle_request(request, project=project, host=HostChannel(review=_approve))
    assert response["status"] == "committed", response


@pytest.mark.parametrize(("layer", "storage"), SIDES, ids=_SIDE_IDS)
def test_a_change_set_updating_one_of_the_pair_touches_its_own_file_alone(
    manifest: Path, layer: str, storage: str
) -> None:
    model_root = manifest.parent / "model"
    before = _files(model_root)
    address = {"layer": layer, "element": NAME, "path": [{"field": "description"}]}

    _commit(manifest, {"operation": "update", "address": address, "value": f"The {layer} side of the pair"})

    assert _changed(before, _files(model_root)) == {storage}
    assert _document(model_root / storage)["description"] == f"The {layer} side of the pair"


def test_confirming_the_composition_requirement_touches_the_composition_link_alone(manifest: Path) -> None:
    model_root = manifest.parent / "model"
    before = _files(model_root)
    address = {"layer": "requirements", "element": COMPOSITION_REQUIREMENT, "path": [{"field": "version"}]}

    _commit(manifest, {"operation": "update", "address": address, "value": 2, "confirm_links": True})

    assert _changed(before, _files(model_root)) == {f"requirements/{COMPOSITION_REQUIREMENT}.yaml", COMPOSITION_FILE}
    assert _document(model_root / COMPOSITION_FILE)["satisfies"] == [f"{COMPOSITION_REQUIREMENT}@2"]


def test_metrics_and_resource_report_count_one_component(
    manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    state = _json_of(["metrics"], manifest, monkeypatch, capsys)["state"]
    report = _json_of(["resource-report"], manifest, monkeypatch, capsys)
    consumers = [consumer for memory in report["memories"] for consumer in memory["consumers"]]

    assert (state["size"]["components"], state["size"]["compositions"]) == (2, 2)
    assert [component["name"] for component in state["components"]].count(NAME) == 1
    assert [consumer["layer"] for consumer in consumers if consumer["name"] == NAME] == ["swc"]
