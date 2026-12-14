"""The test-model builder commits through the editing engine and refuses what pass D refuses."""

from __future__ import annotations

import ast
import shutil
from pathlib import Path
from typing import Any

import engine_model
import pytest
from editing_vector_fixtures import BASE_MODEL_ROOT
from engine_refusal import model_tree
from model_files import rewrite_element
from swcraft_tools.auditor import AuditLog
from swcraft_tools.editing.audit import (
    AUDIT_FILENAME,
    CHANGE_SET_APPROVED,
    CHANGE_SET_COMMITTED,
    CHANGE_SET_REJECTED,
    CHANGE_SET_STAGED,
)
from swcraft_tools.editing.authorization import ApprovalDecision
from swcraft_tools.editing.engine import ChangeSetProposal, HostChannel, handle_request
from swcraft_tools.model_registry import ModelRegistry, production_registry
from swcraft_tools.project import require_project
from swcraft_tools.yaml_load import load_yaml_document


def _extra_interface() -> dict[str, Any]:
    return engine_model.sender_receiver("IExtra", "level", "uint8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    shutil.copytree(BASE_MODEL_ROOT, tmp_path / "model")
    return engine_model.project_for(tmp_path / "model")


def _operations(project: Path) -> list[str]:
    return [entry["operation"] for entry in AuditLog(str(project / "dist" / AUDIT_FILENAME)).get_entries()]


def _port(name: str, interface: str) -> dict[str, Any]:
    return {"name": name, "direction": "provide", "interface": interface}


def _lifecycle_per_change_set(monkeypatch: pytest.MonkeyPatch, project: Path) -> list[list[str]]:
    """Record the audit log's operations as the engine leaves them after each change set the builder sends."""
    seen: list[list[str]] = []
    engine = engine_model.handle_request

    def spy(request: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        response = engine(request, **kwargs)
        if request["operation"] == "change_set":
            seen.append(_operations(project))
        return response

    monkeypatch.setattr(engine_model, "handle_request", spy)
    return seen


def test_project_for_writes_a_manifest_naming_the_model_root(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "elsewhere")

    assert project == tmp_path
    assert (tmp_path / "elsewhere").is_dir()
    resolved = require_project(str(tmp_path / "swcraft.yaml")).resolved_model_root
    assert Path(resolved) == tmp_path / "elsewhere"


def test_project_for_keeps_an_existing_manifest(tmp_path: Path) -> None:
    manifest = tmp_path / "swcraft.yaml"
    manifest.write_text(
        "name: kept\nschema_version: '1.0'\nmodel_root: model\ndist_root: out\n", encoding="utf-8", newline="\n"
    )
    before = manifest.read_bytes()

    engine_model.project_for(tmp_path / "model")

    assert manifest.read_bytes() == before


def test_a_committed_change_set_writes_the_elements_and_the_lifecycle_records(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The engine writes its lifecycle records; the builder takes them back out of ``dist/`` afterwards."""
    seen = _lifecycle_per_change_set(monkeypatch, project)

    response = engine_model.commit(project, _extra_interface())

    assert response["status"] == "committed"
    assert (project / "model" / "interfaces" / "IExtra.yaml").is_file()
    assert engine_model.read(project, "interfaces", "IExtra")["data_elements"][0]["name"] == "level"
    (operations,) = seen
    for lifecycle in (CHANGE_SET_STAGED, CHANGE_SET_APPROVED, CHANGE_SET_COMMITTED):
        assert lifecycle in operations
    assert not (project / "dist").exists()


def test_a_refused_change_set_raises_writes_nothing_and_records_one_rejection(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = model_tree(project / "model")
    seen = _lifecycle_per_change_set(monkeypatch, project)

    with pytest.raises(engine_model.EngineModelRefused) as refused:
        engine_model.commit(
            project,
            engine_model.create(
                "swc", "ExampleSWC", _port("pDangling", "INowhere"), path=[{"field": "ports"}, {"member": "pDangling"}]
            ),
        )

    assert refused.value.response["error"] == "broken-reference"
    assert model_tree(project / "model") == before
    (operations,) = seen
    assert operations.count(CHANGE_SET_REJECTED) == 1
    assert CHANGE_SET_COMMITTED not in operations
    assert not (project / "dist").exists()


def test_an_absent_audit_log_stays_absent_after_a_commit(project: Path) -> None:
    (project / "dist").mkdir()

    engine_model.commit(project, _extra_interface())

    assert model_tree(project / "dist") == {}
    assert (project / "dist").is_dir()


def test_a_prior_audit_log_keeps_its_exact_bytes_after_a_commit(project: Path) -> None:
    log = project / "dist" / AUDIT_FILENAME
    log.parent.mkdir()
    log.write_bytes(b'{"operation": "earlier"}\n')

    engine_model.commit(project, _extra_interface())

    assert model_tree(project / "dist") == {AUDIT_FILENAME: b'{"operation": "earlier"}\n'}


def test_a_refused_change_set_leaves_a_prior_audit_log_with_its_exact_bytes(project: Path) -> None:
    log = project / "dist" / AUDIT_FILENAME
    log.parent.mkdir()
    log.write_bytes(b'{"operation": "earlier"}\n')

    with pytest.raises(engine_model.EngineModelRefused):
        engine_model.commit(
            project, engine_model.create("swc", "ExampleSWC", {}, [{"field": "ports"}, {"member": "p"}])
        )

    assert model_tree(project / "dist") == {AUDIT_FILENAME: b'{"operation": "earlier"}\n'}


def test_a_refused_discover_raises_before_any_change_set(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[str] = []

    def refusing(request: dict[str, Any], **_: Any) -> dict[str, Any]:
        requests.append(request["operation"])
        return {"response": "error", "error": "unreadable-model"}

    monkeypatch.setattr(engine_model, "handle_request", refusing)

    with pytest.raises(engine_model.EngineModelRefused) as refused:
        engine_model.commit(project, _extra_interface())

    assert refused.value.response["error"] == "unreadable-model"
    assert requests == ["discover"]


def test_a_later_commit_by_the_test_itself_is_not_restored(project: Path) -> None:
    engine_model.commit(project, _extra_interface())
    baseline = handle_request({"operation": "discover", "form": "baseline"}, project=project)["baseline"]
    request = {
        "operation": "change_set",
        "baseline": baseline,
        "intent": "the test's own edit",
        "operations": [engine_model.remove("interfaces", "IExtra")],
    }

    response = handle_request(request, project=project, host=HostChannel(review=engine_model.approve_both))

    assert response["status"] == "committed"
    operations = _operations(project)
    assert operations.count(CHANGE_SET_COMMITTED) == 1
    assert CHANGE_SET_STAGED in operations


def test_a_member_create_and_a_field_update_commit_and_read_back(project: Path) -> None:
    engine_model.commit(
        project,
        engine_model.create(
            "swc", "ExampleSWC", _port("pSecond", "IExample"), path=[{"field": "ports"}, {"member": "pSecond"}]
        ),
        engine_model.update("swc", "ExampleSWC", [{"field": "description"}], "Rewritten"),
    )

    value = engine_model.read(project, "swc", "ExampleSWC")
    assert "pSecond" in [port["name"] for port in value["ports"]]
    assert value["description"] == "Rewritten"


def test_a_safety_weakening_commits_because_both_questions_are_approved(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposals: list[ChangeSetProposal] = []
    approve_both = engine_model.approve_both

    def spy(proposal: ChangeSetProposal) -> ApprovalDecision:
        proposals.append(proposal)
        return approve_both(proposal)

    monkeypatch.setattr(engine_model, "approve_both", spy)
    engine_model.commit(project, engine_model.update("hardware", "RAM0", [{"field": "threshold"}], 0.95))

    (proposal,) = proposals
    assert proposal.safety.changes
    assert engine_model.read(project, "hardware", "RAM0")["threshold"] == 0.95


def test_a_removal_commits(project: Path) -> None:
    engine_model.commit(project, engine_model.remove("interfaces", "IDiagnosticService"))

    with pytest.raises(engine_model.EngineModelRefused):
        engine_model.read(project, "interfaces", "IDiagnosticService")


def test_an_update_without_a_field_address_is_refused_before_the_engine() -> None:
    with pytest.raises(ValueError):
        engine_model.update("swc", "ExampleSWC", [], "x")


def _component(name: str, **fields: Any) -> dict[str, Any]:
    return {"name": name, "group": "body", "type": "application", **fields}


def test_the_scaffold_alone_commits_on_an_empty_model_root(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "model")

    engine_model.commit(project, *engine_model.scaffold_operations())

    for layer, identity, value in engine_model.SCAFFOLD:
        assert dict(value).items() <= engine_model.read(project, layer, identity).items()


def test_an_empty_model_root_without_the_scaffold_is_refused(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "model")

    with pytest.raises(engine_model.EngineModelRefused) as refused:
        engine_model.commit(project, engine_model.create("hardware", "CPU", {"name": "CPU", "kind": "processor"}))

    assert refused.value.response["error"] == "consistency-violation"
    assert refused.value.response["addresses"] == [{"layer": "compositions"}]


def test_a_completed_component_commits_on_the_scaffold(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "model")

    engine_model.commit(
        project,
        *engine_model.scaffold_operations(),
        engine_model.create("swc", "Lone", engine_model.complete_component(_component("Lone"))),
    )

    assert engine_model.read(project, "swc", "Lone")["handle_termination_and_restart"] == "no_support"


def test_a_component_without_the_completion_is_refused_on_the_scaffold(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "model")

    with pytest.raises(engine_model.EngineModelRefused) as refused:
        engine_model.commit(
            project, *engine_model.scaffold_operations(), engine_model.create("swc", "Lone", _component("Lone"))
        )

    assert refused.value.response["addresses"] == [
        {"layer": "swc", "element": "Lone", "path": [{"field": "handle_termination_and_restart"}]}
    ]


def test_the_completion_budgets_the_named_memories_and_keeps_what_the_value_sets() -> None:
    value = _component("Own", handle_termination_and_restart="can_be_terminated", memory={"ROM0": 64})

    completed = engine_model.complete_component(value, memories=("RAM0", "ROM0"))

    assert completed == {
        **value,
        "memory": {"ROM0": 64, "RAM0": engine_model.UNUSED_MEMORY_BUDGET},
    }
    assert value["memory"] == {"ROM0": 64}


def test_a_component_budgeting_a_tests_own_memory_commits_on_the_scaffold(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "model")
    core = {"name": "CORE0", "kind": "core", "threshold": 0.7}
    memory = {"name": "RAM0", "kind": "memory", "type": "RAM", "size": 1024, "accessible": ["CORE0"], "threshold": 0.8}

    engine_model.commit(
        project,
        *engine_model.scaffold_operations(),
        engine_model.create("hardware", "CORE0", core),
        engine_model.create("hardware", "RAM0", memory),
        engine_model.create("swc", "Lone", engine_model.complete_component(_component("Lone"), memories=["RAM0"])),
    )

    assert engine_model.read(project, "swc", "Lone")["memory"] == {"RAM0": engine_model.UNUSED_MEMORY_BUDGET}


def test_a_connector_between_root_members_commits_on_the_scaffold(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "model")
    base = {"name": "uint8_base", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8_t"}
    value = {"name": "uint8", "kind": "value_type", "base": "uint8_base"}
    provider = _component("A", ports=[_port("pOut", "IExtra")])
    requirer = _component("B", ports=[{**_port("rIn", "IExtra"), "direction": "require"}])
    connector = {"name": "A_to_B", "from": {"swc": "A", "port": "pOut"}, "to": {"swc": "B", "port": "rIn"}}

    engine_model.commit(
        project,
        *engine_model.scaffold_operations(),
        engine_model.create("base_types", "uint8_base", base),
        engine_model.create("implementation_types", "uint8", value),
        _extra_interface(),
        engine_model.create("swc", "A", engine_model.complete_component(provider)),
        engine_model.create("swc", "B", engine_model.complete_component(requirer)),
        engine_model.root_member("A"),
        engine_model.root_member("B"),
        engine_model.create("connectors", "A_to_B", connector),
    )

    members = engine_model.read(project, "compositions", "Root")["members"]
    assert [(member["name"], member["type"]) for member in members] == [("A", "A"), ("B", "B")]


def test_a_task_in_the_partition_on_the_partition_core_commits_on_the_scaffold(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "model")
    runnable = {"name": "Run", "events": []}
    task = {"name": "T", "period": 0.01, "priority": 5, "partition": "PARTITION0"}

    engine_model.commit(
        project,
        *engine_model.scaffold_operations(),
        *engine_model.partition_operations("PARTITION0"),
        engine_model.create("swc", "Lone", engine_model.complete_component(_component("Lone", runnables=[runnable]))),
        engine_model.create("tasks", "T", {**task, "runnables": [{"swc": "Lone", "runnable": "Run"}]}),
    )

    assert engine_model.read(project, "hardware", "PARTITION0")["core"] == engine_model.PARTITION_CORE["name"]
    assert dict(engine_model.PARTITION_CORE).items() <= engine_model.read(project, "hardware", "CORE0").items()


def test_a_strict_core_refuses_the_partitions_task_without_a_wcet(tmp_path: Path) -> None:
    project = engine_model.project_for(tmp_path / "model")
    strict = {**engine_model.PARTITION_CORE, "enforcement": "strict"}
    partition = {"name": "PARTITION0", "kind": "partition", "core": "CORE0"}
    lone = engine_model.complete_component(_component("Lone", runnables=[{"name": "Run", "events": []}]))
    task = {"name": "T", "period": 0.01, "priority": 5, "partition": "PARTITION0"}

    with pytest.raises(engine_model.EngineModelRefused) as refused:
        engine_model.commit(
            project,
            *engine_model.scaffold_operations(),
            engine_model.create("hardware", "CORE0", strict),
            engine_model.create("hardware", "PARTITION0", partition),
            engine_model.create("swc", "Lone", lone),
            engine_model.create("tasks", "T", {**task, "runnables": [{"swc": "Lone", "runnable": "Run"}]}),
        )

    assert refused.value.response["error"] == "consistency-violation"
    assert refused.value.response["addresses"] == [{"layer": "tasks", "element": "T", "path": [{"field": "wcet"}]}]


def test_commit_on_scaffold_commits_the_scaffold_with_the_operations_and_returns_the_model_root(tmp_path: Path) -> None:
    model = engine_model.commit_on_scaffold(
        tmp_path / "model",
        *engine_model.float32_types(),
        engine_model.sender_receiver("ISpeed", "v", "float32"),
        engine_model.requirement("REQ-1", "Speed", "The speed shall be measured."),
    )

    assert model == tmp_path / "model"
    project = model.parent
    assert engine_model.read(project, "compositions", "Root")["root"] is True
    assert engine_model.read(project, "base_types", "float32_base")["size"] == engine_model.FLOAT32_BASE["size"]
    assert engine_model.read(project, "requirements", "REQ-1")["version"] == 1


def test_element_of_names_an_elements_create_and_refuses_a_members() -> None:
    interface = engine_model.sender_receiver("ISpeed", "v", "float32")

    assert engine_model.element_of(interface) == ("interfaces", "ISpeed", interface["value"])
    with pytest.raises(ValueError):
        engine_model.element_of(engine_model.root_member("Lone"))


@pytest.mark.parametrize("placement", [{"group": "body"}, {}], ids=["composed", "found"])
def test_a_hand_break_rewrites_the_stored_file_and_nothing_the_file_does_not_hold(
    tmp_path: Path, placement: dict[str, str]
) -> None:
    model = engine_model.commit_on_scaffold(
        tmp_path / "model", engine_model.create("swc", "Lone", engine_model.complete_component(_component("Lone")))
    )
    stored = load_yaml_document((model / "swc" / "body" / "Lone.yaml").read_text(encoding="utf-8"))

    path = rewrite_element(
        model, "swc", "Lone", lambda document: document.update(satisfies=["REQ_GHOST@1"]), **placement
    )

    assert path == model / "swc" / "body" / "Lone.yaml"
    assert load_yaml_document(path.read_text(encoding="utf-8")) == {**stored, "satisfies": ["REQ_GHOST@1"]}


def _layer_literals(source: str, registry: ModelRegistry) -> list[tuple[int, str]]:
    """Return each string constant of *source* that is a layer's name or directory, or a path under a directory."""
    vocabulary = {facts.name for facts in registry.layers} | {facts.storage.directory for facts in registry.layers}
    directories = tuple(f"{facts.storage.directory}/" for facts in registry.layers)
    return [
        (node.lineno, node.value)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and (node.value in vocabulary or node.value.startswith(directories))
    ]


def test_the_builder_names_no_layer_and_asks_the_registry_for_each() -> None:
    """Every layer the builder writes to is the registry's answer for a kind; none is spelled in its source."""
    source = Path(engine_model.__file__).read_text(encoding="utf-8")

    assert _layer_literals(source, production_registry()) == []


def test_the_layer_literal_scan_reports_a_name_a_directory_and_a_path_under_one() -> None:
    source = 'a = "base_types"\nb = "data_types/base"\nc = "swc/g/A.yaml"\nd = "CPU"\n'

    assert _layer_literals(source, production_registry()) == [
        (1, "base_types"),
        (2, "data_types/base"),
        (3, "swc/g/A.yaml"),
    ]


def test_layer_of_answers_the_layer_that_declares_the_kind() -> None:
    registry = production_registry()

    for kind in ("processor", "partition", "composition", "base_type", "value_type", "requirement", "swc"):
        assert kind in {facts.kind for facts in registry.layer(engine_model.layer_of(kind)).kinds}
