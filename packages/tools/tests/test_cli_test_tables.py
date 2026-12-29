"""``swcraft generate test-tables`` on the command line: the bundle, the refusals, the write.

The rows, the hashes and the annotations are ``test_test_tables.py``'s; this module holds what the command adds
around them: the four files and their bytes, the printed lines, the refusals before anything is written (a model
``check-model`` refuses, the manifest's own findings, a pin mismatch, a format flag on another format, an output or
annotations directory in the wrong place, an element without a uuid) and the two ways a write can fail. Every run
is on a copy of ``examples/basic``, a model ``check-model`` passes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from engine_model import assign_uuids
from fixed_uuids import minted
from swcraft_tools import experiment_frame, model_view, tables_for_testing
from swcraft_tools._version import __version__
from swcraft_tools.cli import main
from swcraft_tools.model_registry import current_registry
from swcraft_tools.project import require_project
from swcraft_tools.validator import check_cross_layer_consistency
from symlink_support import symlink_or_skip
from test_tables_support import bytes_of, csv_rows, write_rows
from view_reads import count_view_reads_by_root

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "basic"
BUNDLE = ["components.csv", "manifest.json", "orphaned-annotations.csv", "scheduling.csv"]
TASK_ROW = "task:Task_10ms"
ENTRY_ROW = "entry:Task_10ms:ExampleConsumerSWC:ExampleConsumerRun"


def _project(tmp_path: Path) -> Path:
    """A copy of ``examples/basic`` under *tmp_path*; returns its manifest."""
    project = tmp_path / "project"
    shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("dist", "views"))
    return project / "swcraft.yaml"


def _run(argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    """``swcraft generate ...`` in process: ``(exit code, stdout, stderr)``, 0 when it returned."""
    monkeypatch.setattr("sys.argv", ["swcraft", "generate", *argv])
    try:
        main()
        code = 0
    except SystemExit as exc:
        code = int(exc.code or 0)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _generate(manifest: Path, monkeypatch, capsys, *extra: str) -> tuple[int, str, str]:
    return _run(["test-tables", "--project", str(manifest), *extra], monkeypatch, capsys)


def _bundle(manifest: Path) -> Path:
    return manifest.parent / "dist" / "test-tables"


def _write_yaml(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")


def _edit_manifest(manifest: Path, **changes: object) -> None:
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    for key, value in changes.items():
        data[key] = value
    _write_yaml(manifest, data)


def model_root_document(manifest: Path, relative: str) -> dict:
    """The model file *relative* to the project's model root, as loaded."""
    return yaml.safe_load((manifest.parent / "model" / relative).read_text(encoding="utf-8"))


# The bundle


def test_a_run_writes_the_four_files_and_prints_the_counts(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)

    code, out, err = _generate(manifest, monkeypatch, capsys)

    directory = _bundle(manifest).resolve()
    assert (code, err) == (0, "")
    assert sorted(path.name for path in directory.iterdir()) == BUNDLE
    assert out == (
        f"Generated test tables: {directory}\n"
        "components.csv: 4 rows (0 accepted, 0 stale, 0 rejected, 4 not reviewed)\n"
        "scheduling.csv: 2 rows (0 accepted, 0 stale, 0 rejected, 2 not reviewed)\n"
    )
    scheduling = {row["row_id"]: row for row in csv_rows((directory / "scheduling.csv").read_text(encoding="utf-8"))}
    task = model_root_document(manifest, "tasks/Task_10ms.yaml")
    assert {key: scheduling[TASK_ROW][key] for key in ("row_uuid", "period_s", "priority", "core")} == {
        "row_uuid": task["uuid"],
        "period_s": "0.01",
        "priority": "5",
        "core": "CORE0",
    }
    assert "runnables" not in scheduling[TASK_ROW]
    assert (scheduling[ENTRY_ROW]["row_uuid"], scheduling[ENTRY_ROW]["position"]) == (task["runnables"][0]["uuid"], "1")
    assert (directory / "orphaned-annotations.csv").read_bytes() == (
        b'"table","row_id","row_uuid","verification_method","comment","accepted","accepted_facts_hash"\n'
    )


def test_the_manifest_states_the_versions_the_digest_and_every_column(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0

    text = (_bundle(manifest) / "manifest.json").read_text(encoding="utf-8")
    document = json.loads(text)
    project = require_project(str(manifest))
    built = tables_for_testing.build_test_tables(project.resolved_model_root, project.name)

    assert str(tmp_path) not in text
    assert {key: document[key] for key in ("schema_version", "swcraft_version", "contract_version", "project")} == {
        "schema_version": "3.0.0",
        "swcraft_version": __version__,
        "contract_version": current_registry().contract_version,
        "project": "swcraft-basic-example",
    }
    assert document["facts_digest"] == tables_for_testing.facts_digest(built.tables)
    assert "not declared in the model" in document["empty_cell"]
    assert [entry["file"] for entry in document["tables"]] == ["components.csv", "scheduling.csv"]
    assert [[kind["row_kind"] for kind in entry["row_kinds"]] for entry in document["tables"]] == [
        ["component", "runnable"],
        ["task", "entry"],
    ]
    for entry, table in zip(document["tables"], built.tables, strict=True):
        assert entry["revision"] == 1
        assert entry["rows"] == len(table.rows) == sum(kind["rows"] for kind in entry["row_kinds"])
        assert entry["review_states"] == {"accepted": 0, "stale": 0, "rejected": 0, "not-reviewed": len(table.rows)}
        assert {kind["row_kind"]: tuple(kind["fact_columns"]) for kind in entry["row_kinds"]} == table.fact_columns
        for kind in entry["row_kinds"]:
            assert not {"row_id", "row_uuid", "component", "occurrence", "runnable", "task"} & set(kind["fact_columns"])
            # A task row's name stands for nothing it hashes: its entries carry rows of their own.
            assert kind["identity_facts"] or kind["row_kind"] == "task"
            assert kind["row_id"] != kind["row_uuid"]
        assert [column["name"] for column in entry["columns"]] == list(table.columns)
        owners = {column["name"]: column["owner"] for column in entry["columns"]}
        assert {name for name, owner in owners.items() if owner == "test"} == set(tables_for_testing.TEST_COLUMNS)
        assert owners["review_state"] == "swcraft"
        assert all(column["meaning"] for column in entry["columns"])
        kinds = {column["name"]: column["row_kinds"] for column in entry["columns"]}
        for kind in entry["row_kinds"]:
            assert all(kind["row_kind"] in kinds[name] for name in kind["fact_columns"])
    assert [
        {kind["row_kind"]: kind["identity_facts"] for kind in entry["row_kinds"]} for entry in document["tables"]
    ] == [
        {"component": ["occurrences"], "runnable": ["type", "effective_symbol", "mapped"]},
        {"task": [], "entry": ["task", "target"]},
    ]
    components, scheduling = ({column["name"]: column for column in entry["columns"]} for entry in document["tables"])
    assert (components["mapped"]["row_kinds"], components["row_uuid"]["row_kinds"]) == (
        ["runnable"],
        ["component", "runnable"],
    )
    assert (scheduling["position"]["row_kinds"], scheduling["wcet"]["row_kinds"]) == (["entry"], ["task"])
    assert components["wcet"]["meaning"] != scheduling["wcet"]["meaning"]
    assert "uuid" in components["row_uuid"]["meaning"]
    assert "row_uuid" in components["facts_hash"]["meaning"]
    assert document["orphaned_annotations"]["rows"] == 0


def test_two_runs_and_a_reversed_reading_give_the_same_bytes(tmp_path, monkeypatch, capsys) -> None:
    """The rows are ordered by the module, never by the order the elements are read in.

    The reader already sorts a layer's elements, so a reversed directory listing reaches no row: each layer the
    tables read is reversed after the reader's own sort, on the names the model view looks up. The gate shares
    that view, so its verdict sees the reversed layers too.
    """
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    first = bytes_of(_bundle(manifest))
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    assert bytes_of(_bundle(manifest)) == first

    reversed_layers: list[str] = []
    for name in ("read_swc_model", "read_requirements", "read_hardware", "read_tasks"):
        real = getattr(model_view, name)

        def reversed_read(*args, _name=name, _real=real, **kwargs):
            elements = list(_real(*args, **kwargs))
            if len(elements) > 1:
                reversed_layers.append(_name)
            return elements[::-1]

        monkeypatch.setattr(model_view, name, reversed_read)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    assert bytes_of(_bundle(manifest)) == first
    assert "read_swc_model" in reversed_layers, "the reversal reached a layer of more than one element"


def test_one_generation_reads_each_layer_once_for_the_gate_and_the_tables(tmp_path, monkeypatch) -> None:
    """Outside a single-read block, the gate and the tables share one view: every layer of the root is read once."""
    project = require_project(str(_project(tmp_path)))
    calls = count_view_reads_by_root(monkeypatch)
    tables_for_testing.generate_test_tables(project)
    assert list(calls) == [os.fspath(project.resolved_model_root)]
    counts = calls[os.fspath(project.resolved_model_root)]
    assert {"read_swc_model", "read_requirements", "read_hardware", "read_tasks", "read_compositions"} <= set(counts)
    assert set(counts.values()) == {1}, counts


def test_every_record_ends_in_a_line_feed(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0

    for name, data in bytes_of(_bundle(manifest)).items():
        assert data.endswith(b"\n"), name
        assert b"\r" not in data, name


# What the model and the manifest refuse


def test_a_model_check_model_refuses_writes_no_file(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    task = manifest.parent / "model" / "tasks" / "Task_10ms.yaml"
    data = yaml.safe_load(task.read_text(encoding="utf-8"))
    # A copy holding UUIDs of its own, so the one error is the double mapping and no duplicate UUID.
    data = {**minted({**data, "name": "Task_20ms"}), "runnables": [minted(entry) for entry in data["runnables"]]}
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    before = bytes_of(_bundle(manifest))
    _write_yaml(task.with_name("Task_20ms.yaml"), data)  # the same runnable mapped to two tasks: an error

    code, out, err = _generate(manifest, monkeypatch, capsys)

    assert (code, out) == (1, "")
    assert err.startswith("Error: the model is refused: check-model reports 1 error (run swcraft check-model")
    assert bytes_of(_bundle(manifest)) == before, "the previous bundle is left as it was"


def test_a_model_with_warnings_only_is_written(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    _write_yaml(
        manifest.parent / "model" / "requirements" / "REQ_EXAMPLE_009.yaml",
        {
            "id": "REQ_EXAMPLE_009",
            "title": "Unallocated",
            "description": "Nothing satisfies it.",
            "req_type": "req",
            "version": 1,
            "source": "architecture",
        },
    )

    checked = check_cross_layer_consistency(str(manifest.parent / "model"))
    assert (checked.issues, bool(checked.warnings)) == ([], True)

    code, _out, err = _generate(manifest, monkeypatch, capsys)

    assert (code, err) == (0, "")
    assert sorted(path.name for path in _bundle(manifest).iterdir()) == BUNDLE


def test_an_element_without_a_uuid_refuses_with_one_line_and_writes_no_file(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    before = bytes_of(_bundle(manifest))
    task = manifest.parent / "model" / "tasks" / "Task_10ms.yaml"
    data = yaml.safe_load(task.read_text(encoding="utf-8"))
    data["runnables"][0].pop("uuid")
    _write_yaml(task, data)

    code, out, err = _generate(manifest, monkeypatch, capsys)

    assert (code, out) == (1, "")
    assert err == (
        "Error: the test tables need a uuid on every component type, runnable, composition member, task and task "
        "entry; 1 holds none: tasks:Task_10ms entry {swc: ExampleConsumerSWC, runnable: ExampleConsumerRun}. Run "
        "swcraft uuid assign.\n"
    )
    assert bytes_of(_bundle(manifest)) == before


@pytest.mark.parametrize(("version", "refused"), [(None, True), ("4.2.2", True), ("4.3.0", False)])
def test_the_model_is_judged_at_the_manifests_arxml_version(tmp_path, monkeypatch, capsys, version, refused) -> None:
    """The tables refuse what ``check-model`` refuses at the manifest's ``arxml_version`` (4.2.2 when unstated).

    An asynchronous call with no result point is ``[constr_2006]``'s finding at 4.2.2 alone."""
    manifest = _project(tmp_path)
    model = manifest.parent / "model"
    shutil.rmtree(model)
    shutil.copytree(Path(__file__).resolve().parent / "fixtures" / "access_forms" / "model", model)
    assign_uuids(model)  # the fixture's tasks hold none, which the tables refuse
    controller = model / "swc" / "chassis" / "BrakeController.yaml"
    document = yaml.safe_load(controller.read_text(encoding="utf-8"))
    (runnable,) = [entry for entry in document["runnables"] if entry["name"] == "ComputeBrakeTorque"]
    (call,) = [
        entry for entry in runnable["calls"] if (entry["port"], entry["operation"]) == ("rCalibration", "ReadBlock")
    ]
    call.pop("poll")
    _write_yaml(controller, document)
    if version is not None:
        _edit_manifest(manifest, arxml_version=version)

    code, out, err = _generate(manifest, monkeypatch, capsys)

    if refused:
        assert (code, out) == (1, "")
        assert err.startswith("Error: the model is refused: check-model reports 1 error")
    else:
        assert (code, err) == (0, "")
        assert sorted(path.name for path in _bundle(manifest).iterdir()) == BUNDLE


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"unknown_setting": 1}, id="top-level"),
        pytest.param(
            {"outputs": {"arxml": "dist/model.arxml", "needs": "dist/needs.json", "tables": "x"}}, id="outputs"
        ),
    ],
)
def test_an_undeclared_manifest_key_refuses(tmp_path, monkeypatch, capsys, changes) -> None:
    manifest = _project(tmp_path)
    _edit_manifest(manifest, **changes)

    code, out, err = _generate(manifest, monkeypatch, capsys)

    assert (code, out) == (1, "")
    assert err.startswith("Error: the model is refused: check-model reports 1 error")
    assert not _bundle(manifest).exists() or not any(_bundle(manifest).iterdir())


def test_a_pin_mismatch_refuses(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    _edit_manifest(manifest, toolchain_version="9.9.9")

    code, out, err = _generate(manifest, monkeypatch, capsys)

    assert (code, out) == (1, "")
    assert "9.9.9" in err
    assert not _bundle(manifest).exists()


@pytest.mark.parametrize("fmt", ["arxml", "diagrams", "needs", "trace"])
def test_annotations_with_another_format_are_refused_by_name(tmp_path, monkeypatch, capsys, fmt) -> None:
    manifest = _project(tmp_path)
    (tmp_path / "ann").mkdir()

    code, out, err = _run(
        [fmt, "--project", str(manifest), "--annotations", str(tmp_path / "ann")], monkeypatch, capsys
    )

    assert (code, out, err) == (1, "", "Error: --annotations applies only to 'generate test-tables'.\n")
    assert not (manifest.parent / "dist").exists()


# The annotations


def test_the_round_trip_prints_the_review_and_the_orphans(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    annotations = tmp_path / "review"
    annotations.mkdir()
    rows = csv_rows((_bundle(manifest) / "scheduling.csv").read_text(encoding="utf-8"))
    for row in rows:
        row["accepted"] = "yes"
    rows.append({**rows[0], "row_id": "entry:Gone:x:Run", "row_uuid": "gone-uuid", "comment": "kept"})
    write_rows(annotations / "scheduling.csv", rows)
    (annotations / "notes.txt").write_bytes(b"mine\n")
    before = bytes_of(annotations)
    task = manifest.parent / "model" / "tasks" / "Task_10ms.yaml"
    task.write_text(
        task.read_text(encoding="utf-8").replace("priority: 5", "priority: 6"), encoding="utf-8", newline="\n"
    )

    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))

    assert code == 0, err
    assert err == "Warning: the annotations directory holds files that name no table, ignored: notes.txt\n"
    assert "scheduling.csv: 2 rows (1 accepted, 1 stale, 0 rejected, 0 not reviewed)\n" in out
    assert out.endswith("Orphaned annotations: 1\n")
    assert bytes_of(annotations) == before
    scheduling = {
        row["row_id"]: row for row in csv_rows((_bundle(manifest) / "scheduling.csv").read_text(encoding="utf-8"))
    }
    assert (scheduling[TASK_ROW]["review_state"], scheduling[TASK_ROW]["accepted"]) == ("stale", "yes")
    assert scheduling[ENTRY_ROW]["review_state"] == "accepted"
    orphans = csv_rows((_bundle(manifest) / "orphaned-annotations.csv").read_text(encoding="utf-8"))
    assert [(row["table"], row["row_id"], row["row_uuid"], row["comment"]) for row in orphans] == [
        ("scheduling", "entry:Gone:x:Run", "gone-uuid", "kept")
    ]


def test_a_whole_bundle_handed_back_warns_of_nothing_and_orphans_only_annotated_rows(
    tmp_path, monkeypatch, capsys
) -> None:
    manifest = _project(tmp_path)
    component = manifest.parent / "model" / "swc" / "example" / "ExampleConsumerSWC.yaml"
    original = component.read_text(encoding="utf-8")
    data = yaml.safe_load(original)
    data["runnables"] += [minted({"name": "Spare"}), minted({"name": "Noted"})]
    _write_yaml(component, data)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    annotations = tmp_path / "review"
    shutil.copytree(_bundle(manifest), annotations)  # manifest.json and all, as the test side hands it back
    rows = csv_rows((annotations / "components.csv").read_text(encoding="utf-8"))
    for row in rows:
        if row["row_id"] == "runnable:ExampleConsumerSWC:Noted":
            row["comment"] = "check on target"
    write_rows(annotations / "components.csv", rows)

    data["runnables"] = [runnable for runnable in data["runnables"] if runnable["name"] != "Spare"]
    _write_yaml(component, data)
    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))
    assert (code, err) == (0, "")
    assert out.endswith("Orphaned annotations: 0\n")

    component.write_text(original, encoding="utf-8", newline="\n")
    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))
    assert (code, err) == (0, "")
    assert out.endswith("Orphaned annotations: 1\n")
    orphans = csv_rows((_bundle(manifest) / "orphaned-annotations.csv").read_text(encoding="utf-8"))
    assert [(row["row_id"], row["comment"]) for row in orphans] == [
        ("runnable:ExampleConsumerSWC:Noted", "check on target")
    ]


def test_a_retired_tables_file_left_in_the_bundle_is_removed_so_a_bundle_handed_back_reads_once(
    tmp_path, monkeypatch, capsys
) -> None:
    manifest = _project(tmp_path)
    bundle = _bundle(manifest)
    bundle.mkdir(parents=True)
    old_header = '"row_id","row_uuid","verification_method","comment","accepted","accepted_facts_hash"\n'
    (bundle / "runnable-scheduling.csv").write_text(
        old_header + '"occurrence:X:Run","","","an old note","",""\n', encoding="utf-8", newline="\n"
    )
    (bundle / "component-placement.csv").write_text(old_header, encoding="utf-8", newline="\n")
    annotations = tmp_path / "review"
    shutil.copytree(bundle, annotations)

    assert _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))[0] == 0
    assert not (bundle / "runnable-scheduling.csv").exists()
    assert not (bundle / "component-placement.csv").exists()

    shutil.rmtree(annotations)
    shutil.copytree(bundle, annotations)
    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))
    assert (code, err) == (0, "")
    assert out.endswith("Orphaned annotations: 1\n")


@pytest.mark.parametrize("row_uuid", ["m1/r1", ""], ids=["2.0.0-joined-by-uuid", "1.0.0-joined-by-row-id"])
def test_a_retired_file_kept_beside_the_orphan_file_carrying_it_reads_once_until_the_two_differ(
    tmp_path, monkeypatch, capsys, row_uuid
) -> None:
    manifest = _project(tmp_path)
    annotations = tmp_path / "review"
    annotations.mkdir()
    (annotations / "runnable-scheduling.csv").write_text(
        '"row_id","row_uuid","verification_method","comment","accepted","accepted_facts_hash"\n'
        f'"occurrence:s1:Read","{row_uuid}","HIL","checked","yes",""\n',
        encoding="utf-8",
        newline="\n",
    )
    assert _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))[0] == 0
    orphan_file = _bundle(manifest) / "orphaned-annotations.csv"
    first = orphan_file.read_bytes()
    shutil.copy(orphan_file, annotations)  # the team's folder keeps its old file beside the carried orphans

    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))
    assert (code, err) == (0, "")
    assert out.endswith("Orphaned annotations: 1\n")
    assert orphan_file.read_bytes() == first

    carried = (annotations / "orphaned-annotations.csv").read_text(encoding="utf-8")
    (annotations / "orphaned-annotations.csv").write_text(
        carried.replace('"checked"', '"checked again"'), encoding="utf-8", newline="\n"
    )
    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))
    key = f"row_uuid '{row_uuid}'" if row_uuid else "row_id 'occurrence:s1:Read'"
    assert (code, out) == (1, "")
    assert err == (
        f"Error: {annotations / 'runnable-scheduling.csv'}: line 2: the {key} of runnable-scheduling is annotated "
        f"twice (also {annotations / 'orphaned-annotations.csv'}: line 2)\n"
    )


def test_a_retired_file_that_cannot_be_removed_is_a_warning_and_the_bundle_is_whole(
    tmp_path, monkeypatch, capsys
) -> None:
    manifest = _project(tmp_path)
    blocker = _bundle(manifest) / "runnable-scheduling.csv"
    blocker.mkdir(parents=True)
    (blocker / "inside").write_bytes(b"x")  # a non-empty directory under the retired name: unlink refuses it

    code, out, err = _generate(manifest, monkeypatch, capsys)

    assert code == 0, err
    assert err == (
        "Warning: an earlier format's table file could not be removed from the test tables' directory: "
        "runnable-scheduling.csv\n"
    )
    assert out.startswith("Generated test tables: ")
    assert sorted(path.name for path in _bundle(manifest).iterdir()) == sorted([*BUNDLE, "runnable-scheduling.csv"])


def test_an_annotations_file_refused_writes_nothing(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    before = bytes_of(_bundle(manifest))
    annotations = tmp_path / "review"
    annotations.mkdir()
    (annotations / "components.csv").write_bytes(b"row_uuid,accepted\nu1,TRUE\n")

    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))

    assert (code, out) == (1, "")
    assert err.startswith(f"Error: {annotations / 'components.csv'}: line 2, column 2: accepted is 'TRUE'")
    assert bytes_of(_bundle(manifest)) == before


def test_a_missing_annotations_directory_is_refused(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    missing = tmp_path / "nowhere"

    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(missing))

    assert (code, out, err) == (1, "", f"Error: {missing}: the annotations directory does not exist\n")


@pytest.mark.parametrize(
    ("relative", "root"),
    [
        ("dist/review", "dist_root"),
        ("model/review", "model_root"),
        ("views/review", "views_root"),
        ("Dist/review", "dist_root"),
        ("MODEL/review", "model_root"),
    ],
)
def test_an_annotations_directory_inside_a_root_is_refused(tmp_path, monkeypatch, capsys, relative, root) -> None:
    """Another case of a root is the root on APFS and NTFS, and refused on every platform."""
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    before = bytes_of(_bundle(manifest))
    annotations = manifest.parent / relative
    annotations.mkdir(parents=True, exist_ok=True)

    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))

    assert (code, out, err) == (1, "", f"Error: {annotations}: the annotations directory lies inside {root}\n")
    assert bytes_of(_bundle(manifest)) == before


@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_annotations_directory_is_refused_by_name(tmp_path, monkeypatch, capsys, blank) -> None:
    """An empty path would name the working directory: refused before anything is read or written."""
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    before = bytes_of(_bundle(manifest))

    code, out, err = _generate(manifest, monkeypatch, capsys, f"--annotations={blank}")

    assert (code, out) == (1, "")
    assert err == ("Error: --annotations names no directory; give the test side's directory or leave it out\n")
    assert bytes_of(_bundle(manifest)) == before


@pytest.mark.parametrize("spelling", ["dist/test-tables", "DIST/Test-Tables"])
def test_the_output_directory_as_the_annotations_directory_is_refused(tmp_path, monkeypatch, capsys, spelling) -> None:
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    before = bytes_of(_bundle(manifest))
    annotations = manifest.parent / spelling
    annotations.mkdir(parents=True, exist_ok=True)

    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))

    assert (code, out) == (1, "")
    assert err == f"Error: {annotations}: the annotations directory overlaps the test tables' output directory\n"
    assert bytes_of(_bundle(manifest)) == before


def test_an_output_link_to_the_annotations_directory_is_refused_and_leaves_it_untouched(
    tmp_path, monkeypatch, capsys
) -> None:
    manifest = _project(tmp_path)
    annotations = manifest.parent / "review"
    annotations.mkdir()
    (annotations / "components.csv").write_bytes(b'"row_id","comment"\n"component:ExampleSWC","mine"\n')
    before = bytes_of(annotations)
    (manifest.parent / "dist").mkdir()
    symlink_or_skip(_bundle(manifest), annotations)

    code, out, err = _generate(manifest, monkeypatch, capsys, "--annotations", str(annotations))

    assert (code, out) == (1, "")
    assert err == "Error: the report directory '<dist_root>/test-tables' resolves outside 'dist_root'\n"
    assert bytes_of(annotations) == before


# The write


def _refuse_rename(monkeypatch: pytest.MonkeyPatch, which: int) -> None:
    """Make the *which*-th ``os.replace`` of the run raise, every other one go through."""
    real = os.replace
    calls = {"n": 0}

    def replace(source, target):
        calls["n"] += 1
        if calls["n"] == which:
            raise PermissionError(13, "held open")
        return real(source, target)

    monkeypatch.setattr(experiment_frame.os, "replace", replace)


def test_a_rename_refused_on_the_second_file_reports_a_partly_replaced_bundle(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    before = bytes_of(_bundle(manifest))
    task = manifest.parent / "model" / "tasks" / "Task_10ms.yaml"
    task.write_text(
        task.read_text(encoding="utf-8").replace("priority: 5", "priority: 6"), encoding="utf-8", newline="\n"
    )
    _refuse_rename(monkeypatch, 2)

    code, out, err = _generate(manifest, monkeypatch, capsys)

    assert (code, out) == (1, "")
    assert err == "Error: the test tables were only partly replaced (held open); run the command again\n"
    assert not [path for path in _bundle(manifest).iterdir() if path.name.endswith(".partial")]
    after = bytes_of(_bundle(manifest))
    assert after["manifest.json"] != before["manifest.json"], "the first file was replaced"
    assert {name: data for name, data in after.items() if name != "manifest.json"} == {
        name: data for name, data in before.items() if name != "manifest.json"
    }, "every later file is the previous run's"


def test_a_rename_refused_on_the_first_file_replaces_nothing(tmp_path, monkeypatch, capsys) -> None:
    manifest = _project(tmp_path)
    assert _generate(manifest, monkeypatch, capsys)[0] == 0
    before = bytes_of(_bundle(manifest))
    task = manifest.parent / "model" / "tasks" / "Task_10ms.yaml"
    task.write_text(
        task.read_text(encoding="utf-8").replace("priority: 5", "priority: 6"), encoding="utf-8", newline="\n"
    )
    _refuse_rename(monkeypatch, 1)

    code, out, err = _generate(manifest, monkeypatch, capsys)

    assert (code, out) == (1, "")
    assert err.startswith("Error: the test tables could not be written: ")
    assert bytes_of(_bundle(manifest)) == before


def test_the_module_form_reaches_the_command(tmp_path) -> None:
    """``python -m swcraft_tools.cli generate test-tables`` writes the bundle.

    The in-process runs cannot see a helper defined below the ``__main__`` guard, which the module form runs
    before that helper exists.
    """
    manifest = _project(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "swcraft_tools.cli", "generate", "test-tables", "--project", str(manifest)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in (manifest.parent / "dist" / "test-tables").iterdir()) == BUNDLE


def test_the_annotations_help_names_the_join_by_row_uuid_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The flag's help states the one join there is: a name-based join is no longer made."""
    monkeypatch.setattr("sys.argv", ["swcraft", "generate", "--help"])
    with pytest.raises(SystemExit):
        main()
    help_text = " ".join(capsys.readouterr().out.split())
    assert "to join by row_uuid alone" in help_text
    assert "row_id" not in help_text
