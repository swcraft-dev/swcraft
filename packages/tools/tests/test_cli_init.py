"""The `swcraft init` command: the scaffolded project and the moon integration (`cli/init_command.py`)."""

from __future__ import annotations

import ast
import importlib
import json
import pkgutil
from importlib.resources import files
from pathlib import Path
from types import ModuleType

import pytest
import yaml
from fixed_uuids import fixed_uuid
from mode_bit_support import read_denied, write_denied
from model_builders import write_swc
from model_files import model_element_path, write_model_element
from repo_paths import TEMPLATE_ROOT
from swcraft_tools import cli
from swcraft_tools.agent_clients import load_client_table
from swcraft_tools.cli import init_command, main
from swcraft_tools.cli.init_command import (
    _HARDWARE_ELEMENT_PLAN_FILES,
    _SWCRAFT_YAML_TEMPLATE,
    _VSCODE_SETTINGS_TEMPLATE,
    _default_file_plan,
    _template_file_plan,
    _withheld_hardware_elements,
)
from swcraft_tools.model_registry import production_registry
from swcraft_tools.validator import check_hardware_topology
from swcraft_tools.yaml_load import load_yaml_document
from test_template_contents import EXPECTED_FILES
from windows_newline_support import assert_no_crlf, windows_newline_translation


def _required_layer_directories() -> tuple[str, ...]:
    """Every non-optional layer's storage directory, in contract order, read off the kernel registry.

    No shipped layer is optional, so this is every layer's directory (`_optional_layer_directories()`
    is empty for the production registry).
    """
    return tuple(facts.storage.directory for facts in production_registry().layers if not facts.optional)


def _optional_layer_directories() -> tuple[str, ...]:
    """The directories `swcraft init` deliberately does **not** create: the optional layers', none shipped."""
    return tuple(facts.storage.directory for facts in production_registry().layers if facts.optional)


def _cli_modules() -> list[ModuleType]:
    """Every module of the ``swcraft_tools.cli`` package at any depth, the package itself first."""
    walked = pkgutil.walk_packages(cli.__path__, prefix=f"{cli.__name__}.")
    return [cli] + [importlib.import_module(info.name) for info in walked]


# swcraft init


class TestCliInit:
    def test_cli_init_creates_swcraft_yaml(self, tmp_path: Path, monkeypatch) -> None:
        """swcraft init <path> → swcraft.yaml with name, schema_version, model_root, etc."""
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        manifest = target / "swcraft.yaml"
        assert manifest.is_file()
        data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        assert "name" in data
        assert data["schema_version"] == "1.0"
        assert data["model_root"] == "model"
        assert data["dist_root"] == "dist"
        assert data["views_root"] == "views"
        # Contract 6.0.0: the diagrams go to `views_root`, so `outputs` names the two files alone.
        assert data["outputs"] == {"arxml": "dist/model.arxml", "needs": "dist/needs.json"}

    def test_cli_init_scaffolds_lf_even_where_the_platform_would_translate(self, tmp_path: Path, monkeypatch) -> None:
        """`swcraft init` writes files the architect commits, so they are LF on every host.

        On Linux the check would be vacuous, so :func:`windows_newline_translation` supplies
        the translating platform at the ``io.open`` boundary.
        """
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        with windows_newline_translation():
            main()

        for relative in ("swcraft.yaml", ".gitignore", ".vscode/settings.json"):
            assert_no_crlf(target / relative, what=f"the scaffolded {relative}")

    def test_cli_init_creates_a_directory_for_every_required_layer(self, tmp_path: Path, monkeypatch) -> None:
        """`swcraft init` creates one directory per non-optional layer, and no more.

        The "optional layers get none" half is asserted in `test_cli_scaffold_generic.py`,
        on a merged registry that has an optional layer.
        """
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        model_root = target / "model"
        required = _required_layer_directories()
        assert _optional_layer_directories() == (), "an optional layer is back; restore the second half"
        assert required, "the assertion is vacuous unless the contract declares a layer"
        # Compared as model-root-relative POSIX paths: the data description layers'
        # directories are nested, so their common parent `data_types` is created too,
        # as a container only.
        parents = {
            "/".join(directory.split("/")[:depth])
            for directory in required
            for depth in range(1, directory.count("/") + 1)
        }
        assert "data_types" in parents and "data_types" not in required
        assert {path.relative_to(model_root).as_posix() for path in model_root.rglob("*") if path.is_dir()} == set(
            required
        ) | parents

    def test_cli_init_writes_a_processor_a_core_and_a_partition(self, tmp_path: Path, monkeypatch) -> None:
        """The three hardware elements a fresh project needs: a processor, a core and a partition.

        `hardware.no-processor` refuses a project without a processor, and a task names a
        partition, so a fresh project's first task needs no hardware edit. No memory is
        scaffolded: a `size` is a hardware fact that cannot be invented.
        """
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        hardware = target / "model" / "hardware"
        assert sorted(path.name for path in hardware.iterdir()) == ["CORE0.yaml", "CPU.yaml", "PARTITION0.yaml"]
        processor = yaml.safe_load((hardware / "CPU.yaml").read_text(encoding="utf-8"))
        core = yaml.safe_load((hardware / "CORE0.yaml").read_text(encoding="utf-8"))
        partition = yaml.safe_load((hardware / "PARTITION0.yaml").read_text(encoding="utf-8"))
        assert processor["name"] == "CPU" and processor["kind"] == "processor"
        assert core["name"] == "CORE0" and core["kind"] == "core"
        # Honest placeholder values: uncapped and report-only until the project
        # sets a real figure, so the scaffold constrains nothing.
        assert core["threshold"] == 1.0
        assert core["enforcement"] == "advisory"
        # The partition sits on the scaffolded core and claims no level: a level
        # is a safety statement only the project can make, and an unrated
        # partition is compared against nothing.
        assert partition["name"] == "PARTITION0" and partition["kind"] == "partition"
        assert partition["core"] == "CORE0"
        assert "asil" not in partition and "coexistence" not in partition
        assert check_hardware_topology(str(target / "model")).consistent

    def test_cli_init_never_overwrites_an_existing_hardware_element(self, tmp_path: Path, monkeypatch) -> None:
        """Re-running `init` keeps a hardware element the architect has replaced."""
        target = tmp_path / "new-project"
        (target / "model" / "hardware").mkdir(parents=True)
        (target / "model" / "hardware" / "CPU.yaml").write_text(
            "name: CPU\nkind: processor\ndescription: Infineon AURIX TC397\n", encoding="utf-8"
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        kept = (target / "model" / "hardware" / "CPU.yaml").read_text(encoding="utf-8")
        assert kept == "name: CPU\nkind: processor\ndescription: Infineon AURIX TC397\n"
        # The file that was not there is still written.
        assert (target / "model" / "hardware" / "CORE0.yaml").is_file()

    def test_cli_init_over_a_project_whose_processor_has_another_filename(self, tmp_path: Path, monkeypatch) -> None:
        """The per-path guard is not enough: "exactly one processor" spans files.

        Re-running `init` over a project whose processor is `hardware/TC397.yaml` is a
        supported flow; writing `hardware/CPU.yaml` beside it would report
        `hardware.multiple-processors`.
        """
        target = tmp_path / "existing-project"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        (hardware / "TC397.yaml").write_text(
            "name: TC397\nkind: processor\ndescription: Infineon AURIX TC397\n", encoding="utf-8"
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        assert not (hardware / "CPU.yaml").exists(), "a second processor was scaffolded"
        # The core is not a processor and its name is free, so it is still written
        # -- and so is the partition on it, because this run writes its core.
        assert (hardware / "CORE0.yaml").is_file()
        assert (hardware / "PARTITION0.yaml").is_file()
        assert check_hardware_topology(str(target / "model")).consistent

    def test_cli_init_withholds_an_element_whose_name_is_already_declared(self, tmp_path: Path, monkeypatch) -> None:
        """`hardware.duplicate-name` spans files too: a `CORE0` in another file withholds the core."""
        target = tmp_path / "existing-project"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        (hardware / "TC397.yaml").write_text("name: TC397\nkind: processor\n", encoding="utf-8")
        (hardware / "ApplicationCore.yaml").write_text(
            "name: CORE0\nkind: core\nthreshold: 0.7\nenforcement: strict\n", encoding="utf-8"
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        assert sorted(path.name for path in hardware.iterdir()) == ["ApplicationCore.yaml", "TC397.yaml"]
        assert check_hardware_topology(str(target / "model")).consistent

    def test_cli_init_withholds_the_partition_with_the_core_it_would_sit_on(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """`init` never writes a partition onto a core it did not write.

        The project's own `CORE0` withholds the core for its name, and the partition with it;
        the reason printed is the core's, not a name clash.
        """
        target = tmp_path / "existing-project"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        (hardware / "TC397.yaml").write_text("name: TC397\nkind: processor\n", encoding="utf-8")
        (hardware / "ApplicationCore.yaml").write_text("name: CORE0\nkind: core\nthreshold: 0.7\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        assert sorted(path.name for path in hardware.iterdir()) == ["ApplicationCore.yaml", "TC397.yaml"]
        out = capsys.readouterr().out
        assert "PARTITION0.yaml (its core 'CORE0' is not one this run writes)" in out
        assert check_hardware_topology(str(target / "model")).consistent

    def test_cli_init_withholds_the_partition_when_the_core_file_is_already_there(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """A kept `hardware/CORE0.yaml` that declares another core withholds the partition.

        `CORE0` is then declared by nothing, so a scaffolded `PARTITION0` on it would be a
        broken reference.
        """
        target = tmp_path / "existing-project"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        (hardware / "CORE0.yaml").write_text("name: MainCore\nkind: core\nthreshold: 0.7\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        assert sorted(path.name for path in hardware.iterdir()) == ["CORE0.yaml", "CPU.yaml"]
        assert (hardware / "CORE0.yaml").read_text(encoding="utf-8") == "name: MainCore\nkind: core\nthreshold: 0.7\n"
        assert check_hardware_topology(str(target / "model")).consistent

    def test_cli_init_withholds_the_partition_whose_name_is_already_declared(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A partition named `PARTITION0` in another file withholds the scaffold's partition alone."""
        target = tmp_path / "existing-project"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        (hardware / "SafetyCore.yaml").write_text("name: SafetyCore\nkind: core\nthreshold: 0.7\n", encoding="utf-8")
        (hardware / "Safety.yaml").write_text("name: PARTITION0\nkind: partition\ncore: SafetyCore\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        assert sorted(path.name for path in hardware.iterdir()) == [
            "CORE0.yaml",
            "CPU.yaml",
            "Safety.yaml",
            "SafetyCore.yaml",
        ]
        assert "PARTITION0.yaml (hardware/ already declares 'PARTITION0')" in capsys.readouterr().out
        assert check_hardware_topology(str(target / "model")).consistent

    def test_cli_init_withholds_both_elements_when_the_hardware_layer_does_not_read(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """A `hardware/` that does not parse withholds both elements; everything else is still written."""
        target = tmp_path / "existing-project"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        (hardware / "Broken.yaml").write_text("name: [unclosed\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()  # must not raise

        assert sorted(path.name for path in hardware.iterdir()) == ["Broken.yaml"]
        assert (target / "swcraft.yaml").is_file()
        assert (target / "model" / "swc").is_dir()

    def test_cli_init_withholds_both_elements_when_hardware_cannot_be_read_at_all(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """An unreadable element file (`PermissionError`) withholds both elements like a parse error.

        Guards a defect: a guard that caught only `ValueError` let it out as a traceback after
        the manifest and the directories were already on disk.
        """
        target = tmp_path / "unreadable-project"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        unreadable = hardware / "Real.yaml"
        unreadable.write_text("name: TC397\nkind: processor\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])
        with read_denied(unreadable):
            main()  # must not raise

        assert sorted(path.name for path in hardware.iterdir()) == ["Real.yaml"]
        assert (target / "swcraft.yaml").is_file()
        assert (target / "model" / "swc").is_dir()
        assert "hardware/ does not read" in capsys.readouterr().out

    def test_cli_init_withholds_both_elements_when_a_hardware_entry_is_a_directory(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A `hardware/Foo.yaml` that is a directory (`IsADirectoryError`) withholds both elements.

        The one OSError shape that reproduces on every platform and for every user, root included.
        """
        target = tmp_path / "directory-shaped-project"
        hardware = target / "model" / "hardware"
        (hardware / "Foo.yaml").mkdir(parents=True)
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()  # must not raise

        assert not (hardware / "CPU.yaml").exists()
        assert not (hardware / "CORE0.yaml").exists()
        assert not (hardware / "PARTITION0.yaml").exists()
        assert (target / "swcraft.yaml").is_file()
        assert "hardware/ does not read" in capsys.readouterr().out

    def test_cli_init_reports_a_write_refusal_the_way_check_model_does(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A read-only `model/hardware/` exits 1 with `check-model`'s `Error: <exc>`, never a traceback.

        Files already created stay created: `init` has never been all-or-nothing.
        """
        target = tmp_path / "read-only-hardware"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])
        with write_denied(hardware), pytest.raises(SystemExit) as excinfo:
            main()

        assert excinfo.value.code == 1
        captured = capsys.readouterr()
        assert captured.err.startswith("Error: ")
        assert "Permission denied" in captured.err
        assert "Traceback" not in captured.err
        assert (target / "swcraft.yaml").is_file()

    def test_cli_init_integration_moon_withholds_the_same_two_elements(self, tmp_path: Path, monkeypatch) -> None:
        """The profile path withholds the same two elements, though another function builds its plan."""
        target = tmp_path / "existing-moon-project"
        hardware = target / "model" / "hardware"
        hardware.mkdir(parents=True)
        (hardware / "TC397.yaml").write_text("name: TC397\nkind: processor\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target), "--integration", "moon"])

        main()

        assert not (hardware / "CPU.yaml").exists(), "a second processor was scaffolded"
        assert check_hardware_topology(str(target / "model")).consistent

    def test_every_withholdable_path_is_a_key_of_both_plans(self, tmp_path: Path) -> None:
        """Every withholdable path is a key of both plans, so the guard's candidate set is never empty.

        `_withheld_hardware_elements` filters by path; a path spelled differently in a plan
        would silence the guard, and the behavioural tests above would then pass for the wrong
        reason. `_template_file_plan` walks the template tree, where a renamed file drifts silently.
        """
        assert _HARDWARE_ELEMENT_PLAN_FILES, "the guard has nothing to guard"
        for label, plan in (
            ("the default plan", _default_file_plan("proj")),
            ("the moon profile plan", _template_file_plan("moon", "proj")),
        ):
            unreachable = [path for path in _HARDWARE_ELEMENT_PLAN_FILES if path not in plan]
            assert unreachable == [], f"{label} spells none of {unreachable}, so the guard cannot reach them"

        hardware = tmp_path / "model" / "hardware"
        hardware.mkdir(parents=True)
        (hardware / "TC397.yaml").write_text("name: CPU\nkind: processor\n", encoding="utf-8")
        (hardware / "Zero.yaml").write_text("name: CORE0\nkind: core\nthreshold: 1.0\n", encoding="utf-8")

        withheld = _withheld_hardware_elements(tmp_path / "model", _default_file_plan("proj"))

        assert [relative for relative, _ in withheld] == list(_HARDWARE_ELEMENT_PLAN_FILES)

    def test_cli_init_scaffolds_a_hardware_layer_that_check_model_accepts(self, tmp_path: Path, monkeypatch) -> None:
        """A fresh project passes the hardware layer's own rules, with no edit by the user."""
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])
        main()

        result = check_hardware_topology(str(target / "model"))

        assert result.consistent, result.issues
        assert result.records == ()

    def test_cli_init_withholds_the_root_composition_a_component_already_claims(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """`init` withholds `compositions/Root.yaml` when a component already declares `Root`.

        `swc` and `compositions` share one `/ComponentTypes` `SHORT-NAME` namespace. Guards a
        defect: the composition was written beside the component and `check-model` then refused
        the project. Asserted end to end because the withholding is useful only if `check-model`
        is then green.
        """
        target = tmp_path / "existing-project"
        swc = target / "model" / "swc" / "app"
        swc.mkdir(parents=True)
        (swc / "Root.yaml").write_text("name: Root\ntype: application\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        assert not (target / "model" / "compositions" / "Root.yaml").exists(), (
            "a composition was scaffolded over a component of that name"
        )

    def test_cli_init_withholds_the_root_composition_a_generated_implementation_claims(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """The namespace includes the name the writer derives: `{name}_Implementation`.

        An `external: true` stub is not a claimant: it emits no implementation.
        """
        target = tmp_path / "existing-project"
        swc = target / "model" / "swc" / "app"
        swc.mkdir(parents=True)
        (swc / "RootBase.yaml").write_text("name: RootBase\ntype: application\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        # `RootBase` generates `RootBase_Implementation`, not `Root`: nothing to withhold.
        assert (target / "model" / "compositions" / "Root.yaml").is_file()

    def test_cli_init_then_check_model_exits_zero(self, tmp_path: Path, monkeypatch) -> None:
        """The real `check-model` over the real `swcraft init` output exits 0, unmocked.

        Does **not** reach `swcraft validate`, which generates ARXML from an empty model.
        """
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])
        main()

        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(target / "swcraft.yaml")])
        main()  # must not raise SystemExit

        assert not (target / "dist").exists(), "check-model wrote an artifact"

    def test_a_first_task_on_a_fresh_init_passes_check_model_without_a_hardware_edit(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """A first task names the scaffold's partition and passes `check-model` with no hardware edit."""
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])
        main()
        model_root = target / "model"
        hardware_before = {path.name: path.read_bytes() for path in (model_root / "hardware").iterdir()}

        # The component satisfies the requirement; the link lives in the component.
        write_swc(
            model_root,
            "FirstSWC",
            runnables=[{"name": "FirstRun", "events": [{"type": "timing", "period": 0.01}]}],
            satisfies=["REQ_FIRST@1"],
        )
        model_element_path(model_root, "REQ_FIRST", layer="requirements").write_text(
            "id: REQ_FIRST\ntitle: First\ndescription: The first component.\nreq_type: req\n"
            "version: 1\nsource: architecture\n",
            encoding="utf-8",
            newline="\n",
        )
        write_model_element(
            model_root,
            {
                "name": "Task_10ms",
                "period": 0.01,
                "priority": 5,
                "partition": "PARTITION0",
                "runnables": [{"swc": "FirstSWC", "runnable": "FirstRun"}],
            },
            layer="tasks",
        )

        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(target / "swcraft.yaml")])
        main()  # must not raise SystemExit

        assert {path.name: path.read_bytes() for path in (model_root / "hardware").iterdir()} == hardware_before

    @pytest.mark.parametrize(
        ("retired", "sentence"),
        [
            (
                "links:\n- FirstSWC\n",
                "'links' moved to the elements by contract 11.0.0: write 'satisfies: [REQ_OLD@N]'",
            ),
            ("status: open\n", "'status' is retired by contract 11.0.0: an external tool owns the lifecycle"),
        ],
        ids=["links", "status"],
    )
    def test_check_model_refuses_a_requirement_file_of_the_retired_shape(
        self, tmp_path: Path, monkeypatch, capsys, retired: str, sentence: str
    ) -> None:
        """The retired requirement shape is refused at the CLI, naming the current one, never converted."""
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])
        main()
        capsys.readouterr()
        model_element_path(target / "model", "REQ_OLD", layer="requirements").write_text(
            "id: REQ_OLD\ntitle: Old\ndescription: The old shape.\nversion: 1\nsource: architecture\n" + retired,
            encoding="utf-8",
            newline="\n",
        )

        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(target / "swcraft.yaml")])
        with pytest.raises(SystemExit) as exit_:
            main()

        assert exit_.value.code not in (0, None)
        assert sentence in capsys.readouterr().err

    def test_cli_init_integration_moon_scaffolds_the_same_hardware_layer(self, tmp_path: Path, monkeypatch) -> None:
        """The profile path really writes the three hardware elements.

        `test_template_contents.py` compares the bytes, which alone does not say they are written.
        """
        target = tmp_path / "moon-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target), "--integration", "moon"])
        main()

        hardware = target / "model" / "hardware"
        assert sorted(path.name for path in hardware.iterdir()) == ["CORE0.yaml", "CPU.yaml", "PARTITION0.yaml"]
        assert check_hardware_topology(str(target / "model")).consistent

    def test_cli_init_writes_no_editor_mcp_configuration_by_any_route(self, tmp_path: Path, monkeypatch) -> None:
        """Neither profile scaffolds an MCP configuration under `.vscode/`.

        The SWCraft extension registers the server with VS Code itself, so such a file would
        be a second, stale server definition. Asserted as "no file whose name says MCP", so a
        differently named file fails too. The template's one such file is Claude Code's
        ``.mcp.json`` at the project root, written only when ``claude`` is chosen.
        """
        for extra, expected in (
            ([], []),
            (["--integration", "moon"], []),
            (["--integration", "moon", "--client", "claude"], [".mcp.json"]),
        ):
            target = tmp_path / f"project{len(extra)}"
            monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target), *extra])

            main()

            written = sorted(path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file())
            assert [name for name in written if "mcp" in Path(name).name.lower()] == expected, (
                f"`swcraft init {' '.join(extra)}` scaffolded MCP configuration: {written}"
            )
            assert [name for name in written if name.startswith(".vscode/")] == [".vscode/settings.json"]

    def test_cli_init_skips_existing_swcraft_yaml(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """swcraft init on existing project → swcraft.yaml not overwritten."""
        target = tmp_path / "existing-project"
        target.mkdir()
        manifest = target / "swcraft.yaml"
        original_content = "name: original\nschema_version: '1.0'\n"
        manifest.write_text(original_content, encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        assert manifest.read_text(encoding="utf-8") == original_content
        captured = capsys.readouterr()
        assert "Skipped" in captured.out
        assert "swcraft.yaml" in captured.out

    def test_cli_init_skips_existing_vscode_settings(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """swcraft init over an existing project → .vscode/settings.json not overwritten."""
        target = tmp_path / "existing-project"
        vscode = target / ".vscode"
        vscode.mkdir(parents=True)
        settings = vscode / "settings.json"
        original = '{"custom": true}'
        settings.write_text(original, encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        assert settings.read_text(encoding="utf-8") == original
        captured = capsys.readouterr()
        assert "Skipped" in captured.out
        assert "settings.json" in captured.out

    def test_cli_init_writes_a_gitignore_that_ignores_dot_env(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Every init keeps ``.env`` -- the Azure keys -- out of the repository."""
        target = tmp_path / "new-project"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        gitignore = target / ".gitignore"
        assert ".env" in [line.strip() for line in gitignore.read_text(encoding="utf-8").splitlines()]
        assert f"Created {gitignore}" in capsys.readouterr().out

    @pytest.mark.parametrize("newline", ["\n", "\r\n"])
    @pytest.mark.parametrize("final_newline", [True, False])
    def test_cli_init_appends_dot_env_to_a_users_gitignore_and_keeps_every_byte(
        self, tmp_path: Path, monkeypatch, capsys, newline: str, final_newline: bool
    ) -> None:
        """The user's lines stay byte for byte; ``.env`` is added once, in the file's own line ending."""
        target = tmp_path / "existing-project"
        target.mkdir()
        gitignore = target / ".gitignore"
        original = newline.join(["# mine", "build/", "*.log"]) + (newline if final_newline else "")
        gitignore.write_bytes(original.encode("utf-8"))
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target)])

        main()

        expected = original + ("" if final_newline else newline) + ".env" + newline
        assert gitignore.read_bytes() == expected.encode("utf-8")
        assert f"Updated {gitignore} (added .env)" in capsys.readouterr().out

    @pytest.mark.parametrize("profile", [(), ("--integration", "moon")])
    def test_cli_init_leaves_a_gitignore_that_already_ignores_dot_env_unchanged(
        self, tmp_path: Path, monkeypatch, capsys, profile: tuple[str, ...]
    ) -> None:
        target = tmp_path / "existing-project"
        target.mkdir()
        gitignore = target / ".gitignore"
        original = b"dist/\n  .env  \n"
        gitignore.write_bytes(original)
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target), *profile])

        main()

        assert gitignore.read_bytes() == original
        assert f"Skipped {gitignore} (already exists)" in capsys.readouterr().out

    def test_cli_init_integration_moon_adds_dot_env_to_a_users_gitignore(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The moon form keeps the user's file too and adds only the ``.env`` line, never the template's others."""
        target = tmp_path / "existing-project"
        target.mkdir()
        gitignore = target / ".gitignore"
        gitignore.write_bytes(b"node_modules/\n")
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target), "--integration", "moon"])

        main()

        assert gitignore.read_bytes() == b"node_modules/\n.env\n"
        assert f"Updated {gitignore} (added .env)" in capsys.readouterr().out


# swcraft init --integration moon


#: Every file a profile-less ``swcraft init`` writes, pinned as a set so a leaked or a
#: missing file fails alike. The hardware elements and ``Root.yaml`` are there because
#: ``hardware/`` and ``compositions/`` are mandatory, so a fresh project must pass the
#: ``check-model`` it is told to run.
_DEFAULT_FILES = frozenset(
    {
        "swcraft.yaml",
        ".gitignore",
        ".vscode/settings.json",
        "model/hardware/CPU.yaml",
        "model/hardware/CORE0.yaml",
        "model/hardware/PARTITION0.yaml",
        "model/compositions/Root.yaml",
    }
)


#: The scaffolded root composition, relative to the project directory, in both shapes.
_ROOT_COMPOSITION = "model/compositions/Root.yaml"


def _template_sources() -> dict[str, str]:
    """``{relative posix path: text}`` for every file the template ships."""
    return {
        path.relative_to(TEMPLATE_ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(TEMPLATE_ROOT.rglob("*"), key=lambda path: path.as_posix())
        if path.is_file() and "__pycache__" not in path.parts
    }


def _scaffolded_files(target: Path) -> set[str]:
    return {path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()}


def _run_init(monkeypatch, target: Path, *extra: str) -> None:
    monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target), *extra])
    main()


class TestCliInitIntegrationMoon:
    """``--integration moon`` scaffolds the packaged vehicle-architecture template.

    1. **Without the flag nothing changes**: the profile is opt-in.
    2. **Existing user files are never overwritten**, in either profile.
    3. **The template is read through ``importlib.resources``**, so the command works from
       an installed wheel with no checkout on disk.
    """

    def test_init_without_the_flag_writes_the_manifest_the_settings_and_the_hardware(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """The profile-less scaffold: exactly ``_DEFAULT_FILES`` and one directory per non-optional layer."""
        target = tmp_path / "plain-project"
        _run_init(monkeypatch, target)

        assert _scaffolded_files(target) == set(_DEFAULT_FILES)
        assert (target / "swcraft.yaml").read_text(encoding="utf-8") == _SWCRAFT_YAML_TEMPLATE.format(
            name="plain-project"
        )
        assert json.loads((target / ".vscode" / "settings.json").read_text(encoding="utf-8")) == (
            _VSCODE_SETTINGS_TEMPLATE
        )
        for subdir in _required_layer_directories():
            assert (target / "model" / subdir).is_dir()

    def test_integration_moon_writes_every_template_file(
        self, tmp_path: Path, monkeypatch, fixed_uuids: list[str]
    ) -> None:
        """Every client chosen: the scaffold is the whole template, verbatim but two files and one line.

        `.vscode/settings.json` is derived; with Copilot and another client chosen it also
        carries the client table's companion keys, and the agent profile is the companion one. The root
        composition gains its minted `uuid` line.
        """
        target = tmp_path / "vehicle-arch"
        table = load_client_table()
        _run_init(
            monkeypatch,
            target,
            "--integration",
            "moon",
            *(word for name in table.names() for word in ("--client", name)),
        )

        sources = _template_sources()
        assert sources, "the packaged template must not be empty"
        assert _scaffolded_files(target) == set(sources), (
            "the scaffold is exactly the template's files -- the one derived write, `.vscode/settings.json`'s "
            "cSpell ignore paths from the manifest's roots, replaces a template file and adds none; another "
            "derived write is a decision"
        )
        settings = sources.pop(".vscode/settings.json")
        assert json.loads((target / ".vscode" / "settings.json").read_text(encoding="utf-8")) == {
            **json.loads(settings),
            **table.companion.settings,
        }
        sources[_ROOT_COMPOSITION] += f"uuid: {fixed_uuid(1)}\n"
        sources[table.companion.profile_file] = (
            files("swcraft_tools").joinpath("templates", table.companion.profile_asset).read_text(encoding="utf-8")
        )
        for relative, source in sources.items():
            expected = source.replace("{{PROJECT_NAME}}", "vehicle-arch")
            assert (target / relative).read_text(encoding="utf-8") == expected, f"{relative} was not copied verbatim"

    def test_integration_moon_scaffolds_the_model_subdirectories_too(self, tmp_path: Path, monkeypatch) -> None:
        """The layer directories come from the contract's non-optional layers, as in the default profile."""
        target = tmp_path / "vehicle-arch"
        _run_init(monkeypatch, target, "--integration", "moon")

        for subdir in _required_layer_directories():
            assert (target / "model" / subdir).is_dir()
        assert (target / "model" / ".gitkeep").is_file()

    def test_project_name_comes_from_the_directory_name(self, tmp_path: Path, monkeypatch) -> None:
        target = tmp_path / "e-drive-platform"
        _run_init(monkeypatch, target, "--integration", "moon")

        manifest = yaml.safe_load((target / "swcraft.yaml").read_text(encoding="utf-8"))
        assert manifest["name"] == "e-drive-platform"
        assert "{{PROJECT_NAME}}" not in (target / "README.md").read_text(encoding="utf-8")
        assert "e-drive-platform" in (target / "README.md").read_text(encoding="utf-8")

    def test_name_flag_overrides_the_directory_name(self, tmp_path: Path, monkeypatch) -> None:
        target = tmp_path / "checkout-dir"
        _run_init(monkeypatch, target, "--integration", "moon", "--name", "VehicleArchitecture")

        manifest = yaml.safe_load((target / "swcraft.yaml").read_text(encoding="utf-8"))
        assert manifest["name"] == "VehicleArchitecture"

    @pytest.mark.parametrize(
        "name",
        [
            "bad: name",  # YAML reads a mapping
            "#comment",  # YAML reads a comment: the value becomes null
            "- item",  # YAML reads a sequence
            "{a: b}",  # YAML reads a flow mapping
            "2024",  # YAML reads an int; the manifest schema wants a string
            "   ",  # nothing at all
        ],
    )
    def test_a_name_yaml_would_not_read_back_is_rejected_before_anything_is_written(
        self, tmp_path: Path, monkeypatch, capsys, name: str
    ) -> None:
        """A name YAML would not read back is rejected before anything is written.

        The name is interpolated into swcraft.yaml as a plain scalar; unchecked, the next
        command would fail to parse the manifest.
        """
        target = tmp_path / "checkout-dir"

        with pytest.raises(SystemExit) as excinfo:
            _run_init(monkeypatch, target, "--integration", "moon", "--name", name)

        assert excinfo.value.code == 1
        assert "--name" in capsys.readouterr().err
        assert not target.exists(), "a rejected name must leave no scaffolding behind"

    def test_a_name_holding_an_undecodable_byte_is_rejected_cleanly(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A non-UTF-8 argv byte (a lone surrogate in ``--name``) exits 1 cleanly, nothing written.

        The surrogate is spelled directly: Windows decodes with ``surrogatepass``, so
        ``os.fsdecode(b"bad\\xff")`` raises there.
        """
        target = tmp_path / "checkout-dir"

        with pytest.raises(SystemExit) as excinfo:
            _run_init(monkeypatch, target, "--integration", "moon", "--name", "bad\udcff")

        assert excinfo.value.code == 1
        err = capsys.readouterr().err
        assert err.startswith("Error: ")
        assert "cannot be written into swcraft.yaml" in err
        assert not target.exists()

    @pytest.mark.parametrize("name", ["vehicle-arch", "Vehicle Architecture", "e_drive.v2", "arch+x", "arch (v2)"])
    def test_a_plain_name_is_accepted_and_round_trips_through_the_manifest(
        self, tmp_path: Path, monkeypatch, name: str
    ) -> None:
        """The rule is a YAML round trip, not a character allow-list: `+` or parentheses still work."""
        target = tmp_path / "checkout-dir"
        _run_init(monkeypatch, target, "--integration", "moon", "--name", name)

        assert yaml.safe_load((target / "swcraft.yaml").read_text(encoding="utf-8"))["name"] == name

    def test_a_directory_name_yaml_would_not_read_back_is_rejected_too(self, tmp_path: Path, monkeypatch) -> None:
        """The default name comes from the directory, and has the same hole."""
        target = tmp_path / "bad: dir"

        with pytest.raises(SystemExit) as excinfo:
            _run_init(monkeypatch, target)

        assert excinfo.value.code == 1

    def test_the_integration_profile_scaffolds_no_editor_mcp_configuration(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The integration profile writes nothing MCP-shaped for the editor, by any route.

        The SWCraft extension registers the server itself. The one MCP-named file is Claude
        Code's portable `.mcp.json` at the project root, written when `claude` is chosen.
        """
        target = tmp_path / "vehicle-arch"
        _run_init(monkeypatch, target, "--integration", "moon", "--client", "claude")
        captured = capsys.readouterr()

        assert not (target / ".vscode" / "mcp.json").exists()
        assert not (target / ".vscode" / "mcp.json.example").exists()
        assert [line for line in captured.out.splitlines() if "mcp" in line.lower()] == [
            f"Created {target / '.mcp.json'}"
        ]

    def test_init_derives_no_file_from_any_other(self) -> None:
        """The `.example` -> generated derivation mechanism is removed, not left empty."""
        # Asked of the module, not its source text: a substring scan would fire on a
        # comment that mentions the identifier.
        assert not [module for module in _cli_modules() if hasattr(module, "_TEMPLATE_DERIVED_FILES")], (
            "the cli package declares a derived-file mapping again -- adding one back is a decision "
            "that belongs in a plan, not in a template edit"
        )

    def test_existing_files_are_reported_as_skipped_and_never_overwritten(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        target = tmp_path / "existing-project"
        (target / ".vscode").mkdir(parents=True)
        (target / "swcraft.yaml").write_text("name: hand-written\n", encoding="utf-8")
        (target / "moon.yml").write_text("# hand-written build graph\n", encoding="utf-8")
        (target / ".vscode" / "settings.json").write_text('{"custom": true}', encoding="utf-8")

        _run_init(monkeypatch, target, "--integration", "moon")
        captured = capsys.readouterr()

        assert (target / "swcraft.yaml").read_text(encoding="utf-8") == "name: hand-written\n"
        assert (target / "moon.yml").read_text(encoding="utf-8") == "# hand-written build graph\n"
        assert (target / ".vscode" / "settings.json").read_text(encoding="utf-8") == '{"custom": true}'
        for name in ("swcraft.yaml", "moon.yml", "settings.json"):
            assert any(line.startswith("Skipped") and name in line for line in captured.out.splitlines()), name
        # …and the rest of the template still arrived: a skip is not an abort.
        assert (target / "README.md").is_file()
        assert (target / ".prototools").is_file()

    def test_a_skipped_profile_file_is_warned_about_on_stderr(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`--integration moon` over a plain-initialised directory warns on stderr about each skipped file.

        The kept `swcraft.yaml` is exactly the file that makes the two shapes disagree.
        """
        target = tmp_path / "existing-project"
        _run_init(monkeypatch, target)  # the default profile first
        capsys.readouterr()

        _run_init(monkeypatch, target, "--integration", "moon")
        captured = capsys.readouterr()

        assert "Warning:" in captured.err
        assert "swcraft.yaml" in captured.err
        assert "moon.yml" not in captured.err, "only the files that were actually kept may be named"

    def test_a_clean_integration_scaffold_warns_about_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        _run_init(monkeypatch, tmp_path / "vehicle-arch", "--integration", "moon")
        assert "Warning:" not in capsys.readouterr().err

    def test_the_default_profile_never_warns_about_skipped_files(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A plain re-init is a documented no-op and stays silent on stderr."""
        target = tmp_path / "plain-project"
        _run_init(monkeypatch, target)
        capsys.readouterr()

        _run_init(monkeypatch, target)

        assert capsys.readouterr().err == ""

    def test_unknown_integration_value_exits_non_zero_listing_the_valid_ones(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        target = tmp_path / "vehicle-arch"
        monkeypatch.setattr("sys.argv", ["swcraft", "init", str(target), "--integration", "azure"])

        with pytest.raises(SystemExit) as excinfo:
            main()

        assert excinfo.value.code != 0
        message = capsys.readouterr().err
        assert "--integration" in message
        assert "moon" in message
        assert not (target / "swcraft.yaml").exists(), "an invalid profile must scaffold nothing"

    def test_template_is_read_through_importlib_resources(self, tmp_path: Path, monkeypatch) -> None:
        """The template is read through the resources API, the only way that works from a wheel."""
        calls: list[str] = []
        real = init_command.resource_files

        def spy(package: str):
            calls.append(package)
            return real(package)

        monkeypatch.setattr(init_command, "resource_files", spy)
        _run_init(monkeypatch, tmp_path / "vehicle-arch", "--integration", "moon")

        assert calls == ["swcraft_tools"]

    def test_cli_never_locates_the_template_through_dunder_file(self) -> None:
        """The cli never locates the template through `__file__`; ast-based, so prose does not trip it."""
        sources = sorted(Path(cli.__file__).parent.rglob("*.py"), key=lambda path: path.as_posix())
        assert len(sources) > 1, "the scan reads every module of the cli package"
        for source in sources:
            tree = ast.parse(source.read_text(encoding="utf-8"))
            assert not [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "__file__"], (
                source.name
            )


# The root composition's UUID


def _model_elements(target: Path) -> dict[str, str]:
    """Every scaffolded model element file below *target*, keyed by its POSIX path relative to *target*."""
    return {
        path.relative_to(target).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted((target / "model").rglob("*.yaml"), key=lambda path: path.as_posix())
    }


class TestInitMintsTheRootCompositionsUuid:
    """``init`` gives the root composition it scaffolds one value from the product's minter, and nothing else."""

    def test_the_default_plan_adds_one_last_uuid_line_to_the_root_composition(
        self, tmp_path: Path, monkeypatch, fixed_uuids: list[str]
    ) -> None:
        target = tmp_path / "plain-project"
        _run_init(monkeypatch, target)

        plan = _default_file_plan("plain-project")
        expected = {relative: text for relative, text in plan.items() if relative.startswith("model/")}
        expected[_ROOT_COMPOSITION] += f"uuid: {fixed_uuid(1)}\n"
        assert _model_elements(target) == expected
        assert fixed_uuids == [fixed_uuid(1)], "init minted exactly one value"
        assert _scaffolded_files(target) == set(_DEFAULT_FILES)

    def test_the_moon_profile_adds_one_last_uuid_line_to_the_templates_root_composition(
        self, tmp_path: Path, monkeypatch, fixed_uuids: list[str]
    ) -> None:
        target = tmp_path / "vehicle-arch"
        table = load_client_table()
        _run_init(
            monkeypatch,
            target,
            "--integration",
            "moon",
            *(word for name in table.names() for word in ("--client", name)),
        )

        sources = _template_sources()
        expected = {
            relative: text
            for relative, text in sources.items()
            if relative.endswith(".yaml") and relative.startswith("model/")
        }
        expected[_ROOT_COMPOSITION] += f"uuid: {fixed_uuid(1)}\n"
        assert _model_elements(target) == expected
        assert fixed_uuids == [fixed_uuid(1)], "init minted exactly one value"
        assert _scaffolded_files(target) == set(EXPECTED_FILES)

    def test_the_committed_template_and_the_default_plan_hold_no_uuid(self) -> None:
        """A committed value would be shared by every scaffolded project; ``init`` mints one per scaffold instead."""
        texts = {**_template_sources(), **_default_file_plan("plain-project")}
        model = {relative: text for relative, text in texts.items() if relative.startswith("model/")}
        assert _ROOT_COMPOSITION in model
        assert [relative for relative, text in model.items() if "uuid:" in text] == []

    @pytest.mark.parametrize("profile", [(), ("--integration", "moon")], ids=["default", "moon"])
    def test_two_scaffolds_get_two_values(self, tmp_path: Path, monkeypatch, profile: tuple[str, ...]) -> None:
        values = []
        for name in ("first", "second"):
            _run_init(monkeypatch, tmp_path / name, *profile)
            root = load_yaml_document((tmp_path / name / _ROOT_COMPOSITION).read_text(encoding="utf-8"))
            values.append(root["uuid"])
        assert values[0] != values[1]

    @pytest.mark.parametrize("profile", [(), ("--integration", "moon")], ids=["default", "moon"])
    def test_a_kept_root_composition_gets_no_value(self, tmp_path: Path, monkeypatch, profile: tuple[str, ...]) -> None:
        target = tmp_path / "existing-project"
        kept = target / _ROOT_COMPOSITION
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b"name: Root\nroot: true\n")

        _run_init(monkeypatch, target, *profile)

        assert kept.read_bytes() == b"name: Root\nroot: true\n"

    @pytest.mark.parametrize("profile", [(), ("--integration", "moon")], ids=["default", "moon"])
    def test_a_withheld_root_composition_gets_no_value(
        self, tmp_path: Path, monkeypatch, fixed_uuids: list[str], profile: tuple[str, ...]
    ) -> None:
        target = tmp_path / "existing-project"
        swc = target / "model" / "swc" / "app"
        swc.mkdir(parents=True)
        (swc / "Root.yaml").write_text("name: Root\ntype: application\n", encoding="utf-8", newline="\n")

        _run_init(monkeypatch, target, *profile)

        assert not (target / _ROOT_COMPOSITION).exists()
        assert fixed_uuids == [], "a value was minted for a file init withheld"


class TestTheRootCompositionBesideAComponentNamedRoot:
    """The scaffolded ``Root`` is written in ``/ComponentTypes``, so only a component written there withholds it."""

    def _component_root(self, target: Path, package: str | None) -> None:
        swc = target / "model" / "swc" / "app"
        swc.mkdir(parents=True)
        lines = ["name: Root", "type: application", *([f"package: {package}"] if package else [])]
        (swc / "Root.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    def test_a_component_root_in_a_sub_package_keeps_the_scaffolded_root(self, tmp_path: Path, monkeypatch) -> None:
        target = tmp_path / "existing-project"
        self._component_root(target, "Shared")

        _run_init(monkeypatch, target)

        written = load_yaml_document((target / _ROOT_COMPOSITION).read_text(encoding="utf-8"))
        assert written["name"] == "Root"
        assert written["root"] is True
        assert "package" not in written

    def test_a_component_root_at_the_home_withholds_it(self, tmp_path: Path, monkeypatch) -> None:
        target = tmp_path / "existing-project"
        self._component_root(target, None)

        _run_init(monkeypatch, target)

        assert not (target / _ROOT_COMPOSITION).exists()
