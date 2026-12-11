"""The `swcraft list` command (`cli/read_commands.py`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cli_projects import dump_yaml, write_application_swc
from model_files import write_model_element, write_project_manifest
from scratch_git import git as _git
from swcraft_tools.cli import main
from swcraft_tools.model_registry import production_registry


class TestCliList:
    """swcraft list — every declared layer's elements, by identity.

    Read-only: a successful run always exits 0, and only a project the command could not
    *read* exits non-zero; both halves are asserted. The renderers are tested in
    `test_listing.py`; these tests own the argv shapes, exit codes and output stream.
    """

    def test_cli_list_requires_project(self, monkeypatch) -> None:
        """swcraft list with no --project -> SystemExit(1)."""
        monkeypatch.setattr("sys.argv", ["swcraft", "list"])

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_cli_list_unresolvable_project_exits_nonzero(self, tmp_path: Path, monkeypatch) -> None:
        """A --project path with no swcraft.yaml behind it exits non-zero."""
        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "list", "--project", str(tmp_path / "nope" / "swcraft.yaml")],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code != 0

    def test_cli_list_prints_every_layer_in_display_order(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """One `layer: element` line per element, layers in the contract's displayOrder, derived from the registry."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        dump_yaml(
            model_root / "tasks" / "Task_10ms.yaml",
            {"name": "Task_10ms", "period": 0.01, "priority": 5, "partition": "PARTITION0"},
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])

        main()  # must not raise SystemExit

        lines = capsys.readouterr().out.splitlines()
        assert lines == ["swc: SwcOne", "tasks: Task_10ms"]
        order = production_registry().display_order
        assert order.index("swc") < order.index("tasks")

    def test_cli_list_named_layer_lists_only_that_layer(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        dump_yaml(
            model_root / "tasks" / "Task_10ms.yaml",
            {"name": "Task_10ms", "period": 0.01, "priority": 5, "partition": "PARTITION0"},
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "swc", "--project", str(manifest)])

        main()  # must not raise SystemExit

        assert capsys.readouterr().out.splitlines() == ["swc: SwcOne"]

    def test_cli_list_names_the_compositions_layer_like_any_other(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """``compositions`` is accepted and listed by its declared identity field: `LAYER`'s set is the registry's."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        dump_yaml(
            model_root / "compositions" / "Root.yaml",
            {"name": "Root", "title": "Root composition", "root": True, "members": [{"name": "one", "type": "SwcOne"}]},
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "compositions", "--project", str(manifest)])

        main()  # must not raise SystemExit

        assert capsys.readouterr().out.splitlines() == ["compositions: Root"]

    def test_cli_list_json_carries_the_schema_version_and_every_layer(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The document the VS Code QuickPick parses: versioned, every layer a key.

        An absent layer directory is an **empty** list, not an absent key, so a consumer can
        tell "no SWCs" from "no such layer".
        """
        manifest = write_project_manifest(tmp_path)
        write_application_swc(tmp_path / "model", "SwcOne")
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest), "--format", "json"])

        main()  # must not raise SystemExit

        document = json.loads(capsys.readouterr().out)
        assert document["schemaVersion"] == 1
        assert list(document["layers"]) == list(production_registry().display_order)
        assert document["layers"]["swc"] == {"identityField": "name", "elements": ["SwcOne"]}
        assert document["layers"]["hardware"]["elements"] == []

    def test_cli_list_layer_order_matches_the_order_diff_renders(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`list` and `diff` order their layers alike, compared in the bytes a user sees.

        Over the layers that have elements: `format_diff` emits no section for an unchanged
        layer, and every element here is new against an empty HEAD.

        Does not reach: the `choices` set (tested by
        `test_cli_list_unknown_layer_is_refused_with_the_accepted_set`), `impact`'s layer
        grouping, and the order of elements inside a layer (pinned in `test_listing.py`).
        """
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        model_root.mkdir(exist_ok=True)
        # The `.gitkeep` makes the model root exist at HEAD: git tracks no empty
        # directory, and `diff` refuses a revision with no model root.
        (model_root / ".gitkeep").write_text("", encoding="utf-8")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)

        write_application_swc(model_root, "SwcOne")
        dump_yaml(
            model_root / "tasks" / "Task_10ms.yaml",
            {"name": "Task_10ms", "period": 0.01, "priority": 5, "partition": "PARTITION0"},
        )
        write_model_element(model_root, {"name": "float32", "kind": "base_type", "size": 32, "encoding": "IEEE754"})
        dump_yaml(
            model_root / "requirements" / "REQ_ONE.yaml",
            {
                "id": "REQ_ONE",
                "title": "One",
                "description": "The system shall list.",
                "req_type": "req",
                "version": 1,
                "source": "architecture",
            },
        )

        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])
        main()
        listed: list[str] = []
        for line in capsys.readouterr().out.splitlines():
            layer = line.split(":", 1)[0]
            if layer not in listed:
                listed.append(layer)

        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest)])
        main()
        headings = [
            line[:-1]
            for line in capsys.readouterr().out.splitlines()
            if line.endswith(":") and not line.startswith(" ")
        ]

        registry = production_registry()
        assert len(listed) >= 3, "a vacuous comparison: the fixture must populate several layers"
        assert headings == [registry.layer(layer).display_label for layer in listed]

    def test_cli_list_unknown_layer_is_refused_with_the_accepted_set(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """argparse rejects an unknown layer, naming the contract's accepted set, never a literal list."""
        manifest = write_project_manifest(tmp_path)
        write_application_swc(tmp_path / "model", "SwcOne")
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "not_a_layer", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        err = capsys.readouterr().err
        assert "invalid choice" in err
        for layer in production_registry().display_order:
            assert layer in err

    def test_cli_list_one_unparseable_element_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """One broken file fails the whole run: the reader Pydantic-validates every file.

        The extension keeps its input-box fallback for this case rather than reading the
        failure as an empty model.
        """
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        (model_root / "swc" / "Broken.yaml").write_text("name: [unclosed\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        assert "Error:" in capsys.readouterr().err

    def test_cli_list_absent_model_root_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A model root that is not there exits non-zero: empty layers would look like a fresh scaffold."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        assert "Error:" in capsys.readouterr().err

    def test_cli_list_empty_model_exits_0_with_no_output(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """An existing but empty model root exits 0 and prints nothing, not even a blank line."""
        manifest = write_project_manifest(tmp_path)
        (tmp_path / "model").mkdir()
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest)])

        main()  # must not raise SystemExit

        assert capsys.readouterr().out == ""

    def test_cli_list_empty_model_json_still_names_every_layer(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The JSON envelope is unconditional: a consumer parses it, empty or not."""
        manifest = write_project_manifest(tmp_path)
        (tmp_path / "model").mkdir()
        monkeypatch.setattr("sys.argv", ["swcraft", "list", "--project", str(manifest), "--format", "json"])

        main()  # must not raise SystemExit

        document = json.loads(capsys.readouterr().out)
        assert list(document["layers"]) == list(production_registry().display_order)
        assert all(layer["elements"] == [] for layer in document["layers"].values())
