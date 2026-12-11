"""The `swcraft diff` command (`cli/read_commands.py`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cli_projects import write_application_swc
from model_files import write_project_manifest
from scratch_git import git as _git
from standalone_project import commit_link_out_of_the_tree
from swcraft_tools.cli import main


def _port(name: str) -> dict:
    return {"name": name, "direction": "provide", "interface": "ISpeed"}


class TestCliDiff:
    """swcraft diff — semantic diff between two model revisions.

    Arguments mirror git diff: zero args -> HEAD vs working tree; one -> REV vs working tree;
    two -> REV_A vs REV_B.
    """

    def test_cli_diff_requires_project(self, monkeypatch) -> None:
        """swcraft diff with no --project -> SystemExit(1)."""
        monkeypatch.setattr("sys.argv", ["swcraft", "diff"])

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    def test_cli_diff_zero_args_head_vs_working_tree(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """swcraft diff --project P (no revs) diffs HEAD vs working tree."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)

        write_application_swc(model_root, "SwcOne", description="changed swc")

        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "~ SwcOne" in out
        assert "test swc" in out
        assert "changed swc" in out

    def test_cli_diff_one_rev_vs_working_tree(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """swcraft diff --project P REV diffs REV vs working tree."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)
        first_rev = _git("rev-parse", "HEAD", cwd=tmp_path).stdout.strip()

        write_application_swc(model_root, "SwcTwo")

        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "diff", "--project", str(manifest), first_rev],
        )

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "+ SwcTwo (added)" in out

    def test_cli_diff_two_revs(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """swcraft diff --project P REV_A REV_B diffs both as git revisions."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)
        first_rev = _git("rev-parse", "HEAD", cwd=tmp_path).stdout.strip()

        write_application_swc(model_root, "SwcOne", description="changed swc")
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "modify SwcOne", cwd=tmp_path)
        second_rev = _git("rev-parse", "HEAD", cwd=tmp_path).stdout.strip()

        # Both revs are historical: the working tree is not consulted at all.
        write_application_swc(model_root, "SwcOne", description="uncommitted swc")

        monkeypatch.setattr(
            "sys.argv",
            [
                "swcraft",
                "diff",
                "--project",
                str(manifest),
                first_rev,
                second_rev,
            ],
        )

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "~ SwcOne" in out
        assert "test swc" in out
        assert "changed swc" in out
        assert "uncommitted swc" not in out

    def test_cli_diff_invalid_revision_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """An invalid revision surfaces the ValueError message and exits non-zero."""
        monkeypatch.setenv("LC_ALL", "C")
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)

        monkeypatch.setattr(
            "sys.argv",
            ["swcraft", "diff", "--project", str(manifest), "not-a-real-revision"],
        )

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        err = capsys.readouterr().err
        assert "git archive failed" in err
        assert "fatal:" in err

    def test_cli_diff_failed_extraction_prints_tarfiles_own_text(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The terminal keeps what `tarfile` said; the shared sentence is a reply's."""
        manifest = write_project_manifest(tmp_path)
        write_application_swc(tmp_path / "model", "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)
        commit_link_out_of_the_tree(tmp_path, tmp_path)

        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        err = capsys.readouterr().err
        assert "failed to extract archive for revision 'HEAD'" in err
        assert "outside the destination" in err
        assert "could not be unpacked safely" not in err

    def test_cli_diff_duplicate_identity_key_exits_nonzero(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A duplicate identity key raised by diff_snapshots() is caught at the CLI boundary.

        Guards a defect: diff_snapshots() was called outside cmd_diff's try/except.
        """
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)

        # A second file still declaring `name: SwcOne`: a duplicate on the working-tree side only.
        (model_root / "swc" / "SwcOne_dup.yaml").write_text(
            (model_root / "swc" / "SwcOne.yaml").read_text(encoding="utf-8"), encoding="utf-8"
        )

        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        err = capsys.readouterr().err
        assert "duplicate key" in err
        assert "SwcOne" in err

    def test_cli_diff_malformed_yaml_exits_nonzero_not_traceback(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Malformed YAML exits non-zero via ElementParseError (a ValueError), never a traceback."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)

        (model_root / "swc" / "SwcOne.yaml").write_text("name: [unclosed\n", encoding="utf-8")

        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        err = capsys.readouterr().err
        assert "Error:" in err

    # `--format`

    def _committed_project_with_a_changed_swc(self, tmp_path: Path) -> Path:
        """A git project whose working tree differs from HEAD by one SWC field."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)
        write_application_swc(model_root, "SwcOne", description="changed swc")
        return manifest

    def test_cli_diff_format_json_exits_zero_and_emits_parseable_json(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """`diff --format json` exits 0 and emits a document that parses."""
        manifest = self._committed_project_with_a_changed_swc(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest), "--format", "json"])

        main()  # must not raise SystemExit

        document = json.loads(capsys.readouterr().out)
        assert document["schema_version"] == 2  # DIFF_SCHEMA_VERSION
        changed = document["layers"]["swcs"]["changed"]
        assert [item["key"] for item in changed] == ["SwcOne"]
        assert {"field": "description", "old": "test swc", "new": "changed swc"} in changed[0]["fields"]

    def test_cli_diff_over_a_nan_model_refuses_it_at_load_and_names_the_file(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A `.nan` in the model is refused at load: exit 1, no document, the file named on the clean `Error:` path.

        `ModelElement`'s `allow_inf_nan=False` refuses it at the source.
        """
        manifest = write_project_manifest(tmp_path)
        swc_dir = tmp_path / "model" / "swc"
        swc_dir.mkdir(parents=True, exist_ok=True)
        (swc_dir / "SwcOne.yaml").write_text(
            "name: SwcOne\ntype: application\nrunnables:\n  - name: Run\n    min_start_interval: 0.01\n",
            encoding="utf-8",
        )
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)
        (swc_dir / "SwcOne.yaml").write_text(
            "name: SwcOne\ntype: application\nrunnables:\n  - name: Run\n    min_start_interval: .nan\n",
            encoding="utf-8",
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest), "--format", "json"])

        with pytest.raises(SystemExit) as excinfo:
            main()

        assert excinfo.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == "", "a refused model must produce no document at all"
        assert captured.err.startswith("Error: "), "the refusal must take the clean path, not a traceback"
        assert "SwcOne.yaml" in captured.err, "the message must name the offending file"
        assert "finite" in captured.err, "and say what is wrong with it"

    def test_cli_diff_format_json_encoder_error_exits_nonzero_not_traceback(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A `ValueError` from the strict JSON encoder takes the clean `Error:` path, not a traceback.

        `format_diff_json` renders with `allow_nan=False`, so a value `_json_finite`'s walk
        missed raises. Guards a defect: the JSON write was outside cmd_diff's try/except.
        """
        manifest = write_project_manifest(tmp_path)
        swc_dir = tmp_path / "model" / "swc"
        swc_dir.mkdir(parents=True, exist_ok=True)
        (swc_dir / "SwcOne.yaml").write_text(
            "name: SwcOne\ntype: application\nrunnables:\n  - name: Run\n    min_start_interval: 0.01\n",
            encoding="utf-8",
        )
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)
        (swc_dir / "SwcOne.yaml").write_text(
            "name: SwcOne\ntype: application\nrunnables:\n  - name: Run\n    min_start_interval: .nan\n",
            encoding="utf-8",
        )
        # Blinding the walk is the one way to reach the encoder's guard.
        monkeypatch.setattr("swcraft_tools.differ._json_finite", lambda document: document)
        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest), "--format", "json"])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        assert "Error:" in capsys.readouterr().err

    # Collection changes, end to end

    def _committed_project_with_an_added_port(self, tmp_path: Path) -> Path:
        """A git project whose working tree adds one port to a committed SWC."""
        manifest = write_project_manifest(tmp_path)
        model_root = tmp_path / "model"
        write_application_swc(model_root, "SwcOne", ports=[_port("pSpeed")])
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)
        write_application_swc(model_root, "SwcOne", ports=[_port("pSpeed"), _port("pTorqueLimit")])
        return manifest

    def test_cli_diff_names_the_added_port_and_does_not_restate_the_port_list(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """An added port is named alone: the unchanged `pSpeed` and `ports: [...] -> [...]` never appear."""
        manifest = self._committed_project_with_an_added_port(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest)])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "~ SwcOne" in out
        assert "+ pTorqueLimit (added)" in out
        assert "pSpeed" not in out, "the unchanged port is restated"
        assert "'direction'" not in out, "a whole port dict reached the output"

    def test_cli_diff_format_json_carries_the_added_port_as_a_collection_change(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """JSON: the added port is a `collections` entry; `fields` carries nothing for `ports`."""
        manifest = self._committed_project_with_an_added_port(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest), "--format", "json"])

        main()  # must not raise SystemExit

        changed = json.loads(capsys.readouterr().out)["layers"]["swcs"]["changed"]
        assert [item["key"] for item in changed] == ["SwcOne"]
        assert [field["field"] for field in changed[0]["fields"]] == []
        collections = changed[0]["collections"]
        assert [collection["field"] for collection in collections] == ["ports"]
        assert collections[0]["added"] == ["pTorqueLimit"]
        assert (collections[0]["removed"], collections[0]["changed"], collections[0]["reordered"]) == ([], [], False)

    def test_cli_diff_format_json_on_an_unchanged_model_still_emits_the_envelope(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The "No changes." message is prose for a reader; a consumer gets a document."""
        manifest = write_project_manifest(tmp_path)
        write_application_swc(tmp_path / "model", "SwcOne")
        _git("init", cwd=tmp_path)
        _git("add", "-A", cwd=tmp_path)
        _git("commit", "-m", "initial commit", cwd=tmp_path)

        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest), "--format", "json"])

        main()  # must not raise SystemExit

        out = capsys.readouterr().out
        assert "No changes." not in out
        assert json.loads(out)["layers"]["swcs"] == {
            "added": [],
            "removed": [],
            "changed": [],
            "rename_hints": [],
        }

    def test_cli_diff_defaults_to_text(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`--format text` is the default: the output is the same with and without it."""
        manifest = self._committed_project_with_a_changed_swc(tmp_path)

        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest)])
        main()
        default_out = capsys.readouterr().out

        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest), "--format", "text"])
        main()
        explicit_out = capsys.readouterr().out

        assert default_out == explicit_out
        assert default_out == "SWCs:\n  ~ SwcOne\n      description: 'test swc' -> 'changed swc'\n"

    def test_cli_diff_rejects_an_unknown_format(self, tmp_path: Path, monkeypatch) -> None:
        """An unknown format is argparse's usage error, not a silent fallback to text."""
        manifest = write_project_manifest(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "diff", "--project", str(manifest), "--format", "yaml"])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
