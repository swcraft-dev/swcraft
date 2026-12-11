"""The `swcraft clean-outputs` command: what it removes, what it keeps, what it refuses (`cli/build_commands.py`)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from cli_projects import project_with_outputs, run_clean_outputs
from model_files import write_project_manifest
from swcraft_tools.cli import build_commands, main
from swcraft_tools.guide_reference import cli as guide_reference_cli
from swcraft_tools.project import SwcraftProject, require_project


class TestCliCleanOutputs:
    """`swcraft clean-outputs` deletes what the manifest declares as output and nothing else.

    It removes `dist_root` and `views_root`. It is a *write* command, not in
    `guide_reference.cli.ALWAYS_EXITS_ZERO`.
    """

    def test_the_two_declared_roots_go_and_the_model_stays(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = project_with_outputs(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        main()
        capsys.readouterr()

        assert sorted(path.name for path in (tmp_path / "dist").iterdir()) == ["model_old.arxml"]
        assert not (tmp_path / "views").exists()
        assert (tmp_path / "model" / "interfaces" / "ISpeed.yaml").is_file()
        assert manifest.is_file()

    def test_each_removed_path_is_reported(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Each removed path is reported.

        `dist/` survives for the kept `_old` file, so its removed children are reported one by one; a root with nothing
        to keep is reported whole.
        """
        manifest = project_with_outputs(tmp_path)
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        main()

        out = capsys.readouterr().out
        assert out.splitlines() == [
            f"Previous ARXML kept: {tmp_path / 'dist' / 'model_old.arxml'}",
            f"Removed {tmp_path / 'dist' / 'components'}",
            f"Removed {tmp_path / 'views'}",
        ]

    def test_without_an_arxml_or_its_old_file_the_dist_root_is_removed_whole(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = project_with_outputs(tmp_path)
        (tmp_path / "dist" / "model.arxml").unlink()
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        main()

        assert f"Removed {tmp_path / 'dist'}" in capsys.readouterr().out
        assert not (tmp_path / "dist").exists()

    def test_the_audit_log_survives_and_everything_around_it_goes(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The audit log survives: it is the record of every model mutation, and `.gitignore` excludes `dist/`."""
        manifest = project_with_outputs(tmp_path)
        audit = tmp_path / "dist" / "audit.jsonl"
        audit.write_text('{"op": "create"}\n', encoding="utf-8", newline="\n")
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        main()
        capsys.readouterr()

        assert audit.is_file()
        assert not (tmp_path / "dist" / "model.arxml").exists()
        assert not (tmp_path / "dist" / "components").exists()

    def test_it_creates_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """A project whose outputs were never generated is left as it was: no empty `dist/` appears."""
        manifest = write_project_manifest(tmp_path)
        (tmp_path / "model").mkdir(exist_ok=True)
        before = sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*"))
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        main()
        capsys.readouterr()

        assert sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")) == before

    def test_a_declared_root_that_is_a_file_is_removed_like_any_other_output(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """A declared root that is a file is removed, not `iterdir()`-ed into an `OSError` traceback.

        `views_root` is a declaration; an interrupted run or an editor can leave a file there.
        """
        manifest = project_with_outputs(tmp_path)
        shutil.rmtree(tmp_path / "views")
        (tmp_path / "views").write_text("not a directory\n", encoding="utf-8", newline="\n")
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        main()

        assert f"Removed {tmp_path / 'views'}" in capsys.readouterr().out
        assert not (tmp_path / "views").exists()
        assert sorted(path.name for path in (tmp_path / "dist").iterdir()) == ["model_old.arxml"]

    def test_it_requires_project(self, monkeypatch) -> None:
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs"])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1

    def test_a_manifest_it_cannot_read_exits_nonzero_and_deletes_nothing(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        manifest = project_with_outputs(tmp_path)
        manifest.write_text("name: [unclosed\n", encoding="utf-8", newline="\n")
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        assert "Error" in capsys.readouterr().err
        assert (tmp_path / "dist" / "model.arxml").is_file()

    def test_it_is_not_a_command_that_always_exits_zero(self) -> None:
        """It writes, by deleting, so neither read-only tuple names it nor does the reference page."""
        assert "clean-outputs" not in guide_reference_cli.ALWAYS_EXITS_ZERO
        assert "clean-outputs" not in guide_reference_cli.WRITES_NOTHING
        assert "clean-outputs" not in guide_reference_cli.REFUSES_AN_UNANSWERABLE_REQUEST


def _outputs_manifest(tmp_path: Path, *, dist_root: str, views_root: str, arxml: str, needs: str) -> Path:
    return write_project_manifest(
        tmp_path,
        {
            "name": "test-project",
            "schema_version": "1.0",
            "model_root": "model",
            "dist_root": dist_root,
            "views_root": views_root,
            "outputs": {"arxml": arxml, "needs": needs},
        },
    )


class TestCliCleanOutputsKeepsThePreviousArxml:
    """The first step moves the ARXML aside and removes the rest.

    The manifest's ARXML, when a **direct child** of `dist_root`, is moved to
    `<stem>_old<suffix>` and kept with `audit.jsonl`; the three cases
    the move does not reach are pinned as stated limits.
    """

    def test_the_arxml_moves_aside_and_survives_with_the_audit_log(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = project_with_outputs(tmp_path)
        (tmp_path / "dist" / "model.arxml").write_bytes(b"<AUTOSAR>first</AUTOSAR>")
        (tmp_path / "dist" / "audit.jsonl").write_text('{"op": "create"}\n', encoding="utf-8", newline="\n")
        (tmp_path / "dist" / "needs.json").write_text("{}\n", encoding="utf-8", newline="\n")

        out = run_clean_outputs(manifest, monkeypatch, capsys)

        assert sorted(path.name for path in (tmp_path / "dist").iterdir()) == ["audit.jsonl", "model_old.arxml"]
        assert (tmp_path / "dist" / "model_old.arxml").read_bytes() == b"<AUTOSAR>first</AUTOSAR>"
        assert not (tmp_path / "views").exists()
        assert out.splitlines()[0] == f"Previous ARXML kept: {tmp_path / 'dist' / 'model_old.arxml'}"
        assert out.count("Previous ARXML kept") == 1

    def test_a_second_clean_replaces_the_old_file(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = project_with_outputs(tmp_path)
        run_clean_outputs(manifest, monkeypatch, capsys)
        (tmp_path / "dist" / "model.arxml").write_bytes(b"<AUTOSAR>second</AUTOSAR>")

        run_clean_outputs(manifest, monkeypatch, capsys)

        assert (tmp_path / "dist" / "model_old.arxml").read_bytes() == b"<AUTOSAR>second</AUTOSAR>"
        assert not (tmp_path / "dist" / "model.arxml").exists()

    def test_a_dist_root_holding_only_the_old_file_and_the_audit_log_is_left_as_it_is(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """After a build that failed at `check-model`, the last written ARXML survives the next clean too."""
        manifest = write_project_manifest(tmp_path)
        (tmp_path / "dist").mkdir()
        (tmp_path / "dist" / "model_old.arxml").write_bytes(b"<AUTOSAR>kept</AUTOSAR>")
        (tmp_path / "dist" / "audit.jsonl").write_text("{}\n", encoding="utf-8", newline="\n")

        out = run_clean_outputs(manifest, monkeypatch, capsys)

        assert out == ""
        assert (tmp_path / "dist" / "model_old.arxml").read_bytes() == b"<AUTOSAR>kept</AUTOSAR>"
        assert (tmp_path / "dist" / "audit.jsonl").is_file()

    def test_a_nested_arxml_is_not_moved_and_its_old_file_goes_with_its_directory(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The stated limit: the keep set is one level deep."""
        manifest = _outputs_manifest(
            tmp_path, dist_root="dist", views_root="views", arxml="dist/sub/model.arxml", needs="dist/needs.json"
        )
        (tmp_path / "dist" / "sub").mkdir(parents=True)
        (tmp_path / "dist" / "sub" / "model.arxml").write_bytes(b"<AUTOSAR/>")
        (tmp_path / "dist" / "sub" / "model_old.arxml").write_bytes(b"<AUTOSAR/>")

        out = run_clean_outputs(manifest, monkeypatch, capsys)

        assert "Previous ARXML kept" not in out
        assert not (tmp_path / "dist").exists()

    def test_a_dist_root_inside_the_views_root_loses_the_kept_file_on_the_second_pass(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """The stated limit: `views_root` is cleaned after `dist_root`, with the base keep set only."""
        manifest = _outputs_manifest(
            tmp_path, dist_root="out/dist", views_root="out", arxml="out/dist/model.arxml", needs="out/dist/needs.json"
        )
        (tmp_path / "out" / "dist").mkdir(parents=True)
        (tmp_path / "out" / "dist" / "model.arxml").write_bytes(b"<AUTOSAR/>")

        out = run_clean_outputs(manifest, monkeypatch, capsys)

        assert f"Previous ARXML kept: {tmp_path / 'out' / 'dist' / 'model_old.arxml'}" in out
        assert not (tmp_path / "out").exists()

    def test_an_arxml_directly_under_the_views_root_is_never_moved(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _outputs_manifest(
            tmp_path, dist_root="dist", views_root="views", arxml="views/model.arxml", needs="dist/needs.json"
        )
        (tmp_path / "views").mkdir()
        (tmp_path / "views" / "model.arxml").write_bytes(b"<AUTOSAR/>")

        out = run_clean_outputs(manifest, monkeypatch, capsys)

        assert "Previous ARXML kept" not in out
        assert not (tmp_path / "views").exists()

    def test_an_unusual_arxml_name_derives_its_old_name(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = _outputs_manifest(
            tmp_path, dist_root="dist", views_root="views", arxml="dist/Vehicle.System.arxml", needs="dist/needs.json"
        )
        (tmp_path / "dist").mkdir()
        (tmp_path / "dist" / "Vehicle.System.arxml").write_bytes(b"<AUTOSAR/>")

        run_clean_outputs(manifest, monkeypatch, capsys)

        assert sorted(path.name for path in (tmp_path / "dist").iterdir()) == ["Vehicle.System_old.arxml"]

    def test_a_refused_manifest_moves_nothing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Every refusal is decided before the move."""
        manifest = _outputs_manifest(
            tmp_path, dist_root="dist", views_root="views", arxml="dist/model.arxml", needs="needs.json"
        )
        (tmp_path / "dist").mkdir()
        (tmp_path / "dist" / "model.arxml").write_bytes(b"<AUTOSAR/>")
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "declares outputs.needs: needs.json, which is outside the directories" in capsys.readouterr().err
        assert sorted(path.name for path in (tmp_path / "dist").iterdir()) == ["model.arxml"]


class TestCliCleanOutputsRefusals:
    """The refusals, checked on the manifest's *fields*.

    A `dist_root` / `views_root` that is the project directory, absolute, or escapes through
    `..` is refused before anything is deleted, the message naming the field. The loader
    refuses most of these first, so both layers are asserted: the command through `main()`,
    and its own guard directly, because a guard never seen to fire proves nothing.
    """

    def _manifest_with(self, tmp_path: Path, **roots: str) -> Path:
        return project_with_outputs(
            tmp_path,
            {
                "name": "test-project",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": roots.get("dist_root", "dist"),
                "views_root": roots.get("views_root", "views"),
                "outputs": {
                    "arxml": "dist/model.arxml",
                    "needs": "dist/needs.json",
                },
            },
        )

    def _refuses(self, tmp_path: Path, manifest: Path, monkeypatch, capsys, field: str) -> None:
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code != 0
        assert field in capsys.readouterr().err
        assert (tmp_path / "dist" / "model.arxml").is_file()
        assert (tmp_path / "views" / "model.c4").is_file()

    def test_an_absolute_root_is_refused_by_name(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """Absolute even when it points inside the project; the loader refuses it for every command."""
        manifest = self._manifest_with(tmp_path, dist_root=str(tmp_path / "dist"))
        self._refuses(tmp_path, manifest, monkeypatch, capsys, "dist_root")

    def test_every_other_command_refuses_the_absolute_root_too(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`check-model` refuses the absolute root too.

        `clean-outputs` is the moon graph's first task, so a manifest only it refused failed the
        build at step one while every other command accepted the project.
        """
        manifest = self._manifest_with(tmp_path, dist_root=str(tmp_path / "dist"))
        monkeypatch.setattr("sys.argv", ["swcraft", "check-model", "--project", str(manifest)])
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code != 0
        assert "dist_root" in capsys.readouterr().err

    def test_a_windows_absolute_root_is_refused_on_every_platform(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`C:/dist` is refused as absolute on every platform, not only where `WindowsPath` says so.

        The message promises the manifest means the same on every machine; `Path.is_absolute()`
        disagrees across platforms, and `clean-outputs` would have rmtree'd `<project>/C:/dist`.
        """
        self._refuses_as_absolute(tmp_path, monkeypatch, capsys, dist_root="C:/dist")

    def test_a_backslash_windows_root_is_refused_too(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """The spelling a Windows reader actually writes."""
        self._refuses_as_absolute(tmp_path, monkeypatch, capsys, views_root="C:\\views")

    def _refuses_as_absolute(self, tmp_path: Path, monkeypatch, capsys, **roots: str) -> None:
        """Refused, by name, **and for being absolute**.

        Not `_refuses`: a moved root is also refused by the outputs rule, which names the same
        field, so asserting the field alone would pass on the wrong rule.
        """
        (field,) = roots
        manifest = self._manifest_with(tmp_path, **roots)
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code != 0
        error = capsys.readouterr().err
        assert field in error and "absolute" in error, error
        assert (tmp_path / "dist" / "model.arxml").is_file()
        assert (tmp_path / "views" / "model.c4").is_file()

    def test_a_relative_root_that_merely_contains_a_colon_is_still_accepted(self, tmp_path: Path) -> None:
        """The negative control: `build:2024` is a legal relative path; the rule is "absolute", not "a colon"."""
        project = require_project(str(self._manifest_with(tmp_path, dist_root="build:2024")))
        assert project.resolved_dist_root == str(tmp_path / "build:2024")

    def test_the_project_directory_itself_is_refused_by_name(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """`dist_root: .` would delete the model."""
        manifest = self._manifest_with(tmp_path, dist_root=".")
        self._refuses(tmp_path, manifest, monkeypatch, capsys, "dist_root")

    def test_a_root_escaping_the_project_is_refused_by_name(self, tmp_path: Path, monkeypatch, capsys) -> None:
        manifest = self._manifest_with(tmp_path, views_root="../elsewhere")
        self._refuses(tmp_path, manifest, monkeypatch, capsys, "views_root")

    def _unvalidated_project(self, tmp_path: Path, **fields: str) -> SwcraftProject:
        """A manifest object built as the loader builds one, minus `_validate_project_paths`.

        The only way to put the command's own guard in front of a layout the loader refuses first."""
        project = SwcraftProject.model_validate(
            {"name": "test-project", "model_root": "model", "dist_root": "dist", "views_root": "views", **fields}
        )
        project._project_dir = tmp_path.resolve()
        return project

    #: ``(id, field, value)`` for the layouts ``_clean_root_problems`` refuses on its own.
    #: *value* is a callable because one layout needs the case's ``tmp_path``.
    _REFUSED_ROOTS = (
        ("a_windows_absolute_root", "dist_root", lambda tmp_path: "C:/dist"),
        ("the_project_directory", "dist_root", lambda tmp_path: "."),
        ("an_escape", "views_root", lambda tmp_path: "../elsewhere"),
        ("an_absolute_root", "dist_root", lambda tmp_path: str(tmp_path / "dist")),
    )

    @pytest.mark.parametrize(
        ("field", "value"),
        [(field, value) for _, field, value in _REFUSED_ROOTS],
        ids=[name for name, _, _ in _REFUSED_ROOTS],
    )
    def test_the_guard_itself_refuses(self, tmp_path: Path, field: str, value) -> None:
        """The guard refuses each layout, naming its field."""
        project = self._unvalidated_project(tmp_path, **{field: value(tmp_path)})
        problems = build_commands._clean_root_problems(project)
        assert [problem for problem in problems if field in problem]

    def test_the_guard_passes_a_manifest_that_declares_ordinary_roots(self, tmp_path: Path) -> None:
        """The negative control: the harness itself does not refuse everything."""
        assert build_commands._clean_root_problems(self._unvalidated_project(tmp_path)) == []

    def test_an_output_written_outside_both_roots_is_refused(self, tmp_path: Path, monkeypatch, capsys) -> None:
        """An output declared outside both roots is refused rather than accommodated.

        It would survive a failing build as a stale artifact; deleting it instead would mean a
        build step that removes arbitrary paths on the strength of a manifest line.
        """
        manifest = project_with_outputs(
            tmp_path,
            {
                "name": "test-project",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
                "outputs": {"arxml": "dist/model.arxml", "needs": "needs.json"},
            },
        )
        monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code != 0
        err = capsys.readouterr().err
        assert "outputs.needs" in err
        assert (tmp_path / "dist" / "model.arxml").is_file()
