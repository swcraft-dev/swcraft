"""``engine_model.assign_uuids``: a hand-written model gains its UUIDs through ``swcraft uuid assign``."""

from __future__ import annotations

from pathlib import Path

import pytest
from engine_model import assign_uuids, project_for
from fixed_uuids import fixed_uuid, without_uuid_lines
from model_files import element_path, write_model_element, write_yaml_file
from swcraft_tools.editing.audit import AUDIT_FILENAME
from swcraft_tools.validator import check_cross_layer_consistency

MISSING_UUID = "identity.missing-uuid"


def _valid_model(model_root: Path) -> Path:
    """Write the scaffold and one component with a port and a timed runnable by hand; return *model_root*."""
    project_for(model_root)
    write_model_element(model_root, {"name": "CPU", "kind": "processor"})
    write_model_element(model_root, {"name": "Root", "title": "Root composition", "root": True}, layer="compositions")
    write_model_element(
        model_root,
        {
            "name": "float32_base",
            "kind": "base_type",
            "size": 32,
            "encoding": "IEEE754",
            "native_declaration": "float",
        },
    )
    write_model_element(model_root, {"name": "float32", "kind": "value_type", "base": "float32_base"})
    write_model_element(
        model_root,
        {
            "name": "ISpeed",
            "kind": "sender_receiver",
            "data_elements": [{"name": "speed", "implementation_type": "float32"}],
        },
    )
    swc = element_path(model_root, "swc", "SpeedSwc", group="body")
    swc.parent.mkdir(parents=True)
    write_yaml_file(
        swc,
        {
            "name": "SpeedSwc",
            "type": "application",
            "handle_termination_and_restart": "no_support",
            "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
            "runnables": [{"name": "Step", "events": [{"type": "timing", "period": 0.01}]}],
        },
    )
    return model_root


def _uuids_in(model_root: Path) -> dict[str, list[str]]:
    """Every ``uuid`` value of each file under *model_root*, in file order, by storage name."""
    found: dict[str, list[str]] = {}
    for path in sorted(model_root.rglob("*.yaml"), key=lambda path: path.as_posix()):
        values = [
            line.split(":", 1)[1].strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip().removeprefix("- ").startswith("uuid:")
        ]
        if values:
            found[path.relative_to(model_root).as_posix()] = values
    return found


def _missing_uuid_findings(model_root: Path) -> list[str]:
    warnings = check_cross_layer_consistency(str(model_root)).warnings
    return [record.rule for record in warnings if record.rule == MISSING_UUID]


class TestAValidModel:
    def test_it_gains_every_uuid_and_the_warning_is_gone(self, tmp_path: Path, fixed_uuids: list[str]) -> None:
        model_root = _valid_model(tmp_path / "model")
        assert _missing_uuid_findings(model_root) != []

        assign_uuids(model_root)

        assert _missing_uuid_findings(model_root) == []
        # The element, its port, its runnable and the runnable's event; then the interface and its data element.
        assert _uuids_in(model_root) == {
            "compositions/Root.yaml": [fixed_uuid(9)],
            "data_types/base/float32_base.yaml": [fixed_uuid(8)],
            "data_types/implementation/float32.yaml": [fixed_uuid(7)],
            "interfaces/ISpeed.yaml": [fixed_uuid(6), fixed_uuid(5)],
            "swc/body/SpeedSwc.yaml": [fixed_uuid(1), fixed_uuid(2), fixed_uuid(4), fixed_uuid(3)],
        }

    def test_it_changes_nothing_but_uuid_lines(self, tmp_path: Path, fixed_uuids: list[str]) -> None:
        model_root = _valid_model(tmp_path / "model")
        before = {
            path.relative_to(model_root).as_posix(): path.read_text(encoding="utf-8")
            for path in model_root.rglob("*.yaml")
        }

        assign_uuids(model_root)

        for storage_name, text in before.items():
            after = (model_root / storage_name).read_text(encoding="utf-8")
            assert without_uuid_lines(after) == text, storage_name

    def test_the_commands_stdout_is_returned(self, tmp_path: Path, fixed_uuids: list[str]) -> None:
        model_root = _valid_model(tmp_path / "model")

        output = assign_uuids(model_root)

        assert output.splitlines() == [
            f"Assigned {len(fixed_uuids)} UUID(s) in 5 element(s):",
            "  base_types:float32_base",
            "  compositions:Root",
            "  implementation_types:float32",
            "  interfaces:ISpeed",
            "  swc:SpeedSwc",
        ]

    def test_a_model_holding_every_uuid_returns_the_nothing_sentence(self, tmp_path: Path) -> None:
        model_root = _valid_model(tmp_path / "model")
        assign_uuids(model_root)

        assert assign_uuids(model_root) == (
            "Nothing to assign: every element and member of the model that carries a UUID holds one.\n"
        )


class TestDist:
    def test_a_project_without_dist_is_left_without_it(self, tmp_path: Path) -> None:
        model_root = _valid_model(tmp_path / "model")

        assign_uuids(model_root)

        assert not (tmp_path / "dist").exists()

    def test_an_existing_audit_log_keeps_its_bytes(self, tmp_path: Path) -> None:
        model_root = _valid_model(tmp_path / "model")
        log = tmp_path / "dist" / AUDIT_FILENAME
        log.parent.mkdir()
        log.write_text('{"a test": "record"}\n', encoding="utf-8", newline="\n")

        assign_uuids(model_root)

        assert log.read_text(encoding="utf-8") == '{"a test": "record"}\n'


class TestTheManifest:
    def test_a_manifest_written_for_the_run_is_removed_after_it(self, tmp_path: Path) -> None:
        model_root = _valid_model(tmp_path / "model")
        (tmp_path / "swcraft.yaml").unlink()

        assign_uuids(model_root)

        assert sorted(path.name for path in tmp_path.iterdir()) == ["model"]
        assert _missing_uuid_findings(model_root) == []

    def test_an_existing_manifest_is_kept(self, tmp_path: Path) -> None:
        model_root = _valid_model(tmp_path / "model")
        before = (tmp_path / "swcraft.yaml").read_bytes()

        assign_uuids(model_root)

        assert (tmp_path / "swcraft.yaml").read_bytes() == before


class TestARefusal:
    def test_it_raises_with_the_exit_code_and_stderr_and_no_system_exit_escapes(self, tmp_path: Path) -> None:
        model_root = _valid_model(tmp_path / "model")
        (model_root / "compositions" / "Root.yaml").unlink()

        with pytest.raises(AssertionError) as raised:
            assign_uuids(model_root)

        assert not isinstance(raised.value, SystemExit)
        message = str(raised.value)
        assert message.startswith("swcraft uuid assign exited 1: Error: ")
        assert "Nothing was written." in message
        assert _uuids_in(model_root) == {}


class TestAnotherModelRoot:
    def test_a_manifest_naming_another_root_is_refused_before_the_command_runs(self, tmp_path: Path) -> None:
        _valid_model(tmp_path / "model")
        other = _valid_model(tmp_path / "other")

        with pytest.raises(AssertionError, match="names another model root, model"):
            assign_uuids(other)

        assert _uuids_in(tmp_path / "model") == {}
