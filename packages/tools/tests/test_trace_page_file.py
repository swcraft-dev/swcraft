"""The trace page as a file: ``writer/trace_page.py``'s page and write rule, and ``swcraft generate trace``.

The page is the same bytes for the same model, holds no URL outside its data block and no absolute path, and is
written as ``needs.json`` is: built in memory, a failure removing the previous file, a failed replace leaving it.
The page's behaviour is ``test_trace_page_script.py``'s; its data, ``test_trace_page.py``'s.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest
from cli_runner import run_swcraft
from model_files import write_project_manifest
from repo_paths import REPO_ROOT
from swcraft_tools.project import TRACE_PAGE_FILE, require_project
from swcraft_tools.writer import trace_page
from symlink_support import symlink_or_skip
from trace_models import TraceModel, every_link_state, failing_replace, write_project

#: A requirement text that would end the data block, or name an address, if it were written as it stands.
HOSTILE = 'see http://example.org/a?b=1&c=2 </script><script>alert("x")</script> <!-- & -->'


def _project(tmp_path: Path, model: TraceModel | None = None) -> Path:
    """*model* (:func:`every_link_state` by default) as a project under *tmp_path*; return its manifest."""
    manifest = write_project(model or every_link_state(), tmp_path / "project")
    return manifest


def _hostile() -> TraceModel:
    model = every_link_state()
    model.requirement("R-HTTP", HOSTILE, HOSTILE, document=HOSTILE)
    return model


def _data_block(page: str) -> str:
    opening = f'<script type="application/json" id="{trace_page.DATA_SCRIPT_ID}">'
    assert page.count(opening) == 1
    return page.split(opening, 1)[1].split("</script>", 1)[0]


def _without_data(page: str) -> str:
    return page.replace(_data_block(page), "")


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))


def _external_resources(text: str) -> list[str]:
    """Every way *text* could reach outside itself: a fetching tag or attribute, an address, a network call."""
    parser = _Tags()
    parser.feed(text)
    offenders = [f"<{tag}>" for tag, _ in parser.tags if tag in {"link", "iframe", "object", "embed", "img", "base"}]
    for tag, attributes in parser.tags:
        offenders.extend(
            f"{tag} {name}" for name in attributes if name in {"src", "srcset", "href", "action", "xlink:href"}
        )
    offenders.extend(re.findall(r"url\(|@import|fetch\(|XMLHttpRequest|WebSocket|sendBeacon|import\(", text))
    offenders.extend(re.findall(r"(?:https?|ftp|file):|//[A-Za-z]", text))
    return offenders


class TestThePage:
    def test_the_same_model_gives_the_same_bytes_twice_and_from_a_copied_root(self, tmp_path: Path) -> None:
        root = _hostile().write(tmp_path / "a" / "model")
        first = trace_page.render_trace_page(root, "P")
        assert trace_page.render_trace_page(root, "P") == first
        copy = tmp_path / "elsewhere" / "deeper" / "model"
        shutil.copytree(root, copy)
        assert trace_page.render_trace_page(copy, "P") == first

    def test_outside_the_data_block_the_page_names_no_address_and_reaches_nothing(self, tmp_path: Path) -> None:
        page = trace_page.render_trace_page(_hostile().write(tmp_path / "model"), "P")
        assert _external_resources(_without_data(page)) == []
        assert "http://example.org" in _data_block(page), "the text is carried, inside the data block"

    def test_the_check_finds_what_it_forbids(self) -> None:
        assert _external_resources('<img src="x.png">') == ["<img>", "img src"]
        assert _external_resources("<style>a{background:url(x)}</style>") == ["url("]
        assert _external_resources("<script>fetch('https://x')</script>") == ["fetch(", "https:", "//x"]

    def test_a_text_cannot_end_the_data_block_and_reads_back_unchanged(self, tmp_path: Path) -> None:
        page = trace_page.render_trace_page(_hostile().write(tmp_path / "model"), "P")
        block = _data_block(page)
        assert "<" not in block and ">" not in block and "&" not in block
        assert page.count("</script>") == 2, "the data block's end and the script's, nothing a text adds"
        document = json.loads(block)
        (row,) = [row for row in document["rows"] if row["id"] == "R-HTTP"]
        assert (row["title"], row["description"], row["document"]) == (HOSTILE, HOSTILE, HOSTILE)

    def test_the_data_block_is_the_data_and_the_project(self, tmp_path: Path) -> None:
        root = every_link_state().write(tmp_path / "model")
        document = json.loads(_data_block(trace_page.render_trace_page(root, "Vehicle")))
        assert document == {"project": "Vehicle", **trace_page.build_trace_data(root).to_json()}

    def test_the_page_names_no_absolute_path(self, tmp_path: Path) -> None:
        root = every_link_state().write(tmp_path / "model")
        page = trace_page.render_trace_page(root, "P")
        for location in (str(tmp_path), tmp_path.as_posix(), str(root)):
            assert location not in page
        assert all(not element["storage"].startswith("/") for element in json.loads(_data_block(page))["elements"])

    def test_the_script_and_the_style_are_inlined_as_they_stand(self, tmp_path: Path) -> None:
        (tmp_path / "model").mkdir()
        page = trace_page.render_trace_page(tmp_path / "model", "P")
        assert f"<script>{trace_page.page_script()}</script>" in page
        assert f"<style>\n{trace_page.page_style()}</style>" in page
        assert page.startswith('<!DOCTYPE html>\n<html lang="en">\n<head>')


class TestTheWrite:
    def test_a_build_error_removes_the_previous_page(self, tmp_path: Path) -> None:
        root = every_link_state().write(tmp_path / "model")
        (root / "requirements" / "R-OK.yaml").write_text("id: [unclosed\n", encoding="utf-8", newline="\n")
        previous = tmp_path / "dist" / TRACE_PAGE_FILE
        previous.parent.mkdir()
        previous.write_text("old page\n", encoding="utf-8", newline="\n")
        with pytest.raises(ValueError):
            trace_page.generate_trace_page(root, str(previous), "P")
        assert not previous.exists()

    def test_a_replace_that_fails_leaves_the_previous_page_and_no_temporary_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = every_link_state().write(tmp_path / "model")
        previous = tmp_path / "dist" / TRACE_PAGE_FILE
        previous.parent.mkdir()
        previous.write_bytes(b"old page\n")
        calls = failing_replace(monkeypatch, 1)
        with pytest.raises(OSError, match="injected rename failure"):
            trace_page.generate_trace_page(root, str(previous), "P")
        assert calls == [previous]
        assert previous.read_bytes() == b"old page\n"
        assert sorted(path.name for path in previous.parent.iterdir()) == [TRACE_PAGE_FILE]

    def test_the_file_is_the_page_in_utf8_with_lf(self, tmp_path: Path) -> None:
        root = _hostile().write(tmp_path / "model")
        out = tmp_path / "dist" / TRACE_PAGE_FILE
        assert trace_page.generate_trace_page(root, str(out), "P") == str(out)
        assert out.read_bytes() == trace_page.render_trace_page(root, "P").encode("utf-8")
        assert b"\r\n" not in out.read_bytes()


class TestGenerateTrace:
    def test_generate_trace_writes_the_page_into_dist_root_and_names_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = _project(tmp_path)
        code, out, err = run_swcraft(["generate", "trace", "--project", str(manifest)], monkeypatch, capsys)
        page = tmp_path / "project" / "dist" / TRACE_PAGE_FILE
        assert (code, err) == (0, "")
        assert out == f"Generated trace.html: {page}\n"
        project = require_project(str(manifest))
        assert page.read_bytes() == trace_page.render_trace_page(project.resolved_model_root, project.name).encode()

    def test_a_model_it_cannot_read_is_one_error_line_exit_1_and_no_page(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = _project(tmp_path)
        page = tmp_path / "project" / "dist" / TRACE_PAGE_FILE
        assert run_swcraft(["generate", "trace", "--project", str(manifest)], monkeypatch, capsys)[0] == 0
        broken = tmp_path / "project" / "model" / "requirements" / "R-OK.yaml"
        broken.write_text("id: [unclosed\n", encoding="utf-8", newline="\n")
        code, out, err = run_swcraft(["generate", "trace", "--project", str(manifest)], monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert err.startswith("Error: ") and err.count("\n") == 1, err
        assert not page.exists(), "no old page is left to be read as the model"

    def test_a_replace_that_fails_exits_1_and_leaves_the_previous_page(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = _project(tmp_path)
        page = tmp_path / "project" / "dist" / TRACE_PAGE_FILE
        page.parent.mkdir()
        page.write_bytes(b"old page\n")
        calls = failing_replace(monkeypatch, 1)
        code, out, err = run_swcraft(["generate", "trace", "--project", str(manifest)], monkeypatch, capsys)
        assert calls == [page]
        assert (code, out) == (1, "")
        assert err == "Error: injected rename failure\n"
        assert page.read_bytes() == b"old page\n"
        assert sorted(path.name for path in page.parent.iterdir()) == [TRACE_PAGE_FILE]

    def test_a_link_at_the_page_is_replaced_and_what_it_points_to_is_left(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = _project(tmp_path)
        page = tmp_path / "project" / "dist" / TRACE_PAGE_FILE
        page.parent.mkdir()
        victim = tmp_path / "outside" / "victim.html"
        victim.parent.mkdir()
        victim.write_bytes(b"not the project's\n")
        symlink_or_skip(page, victim)
        code, out, err = run_swcraft(["generate", "trace", "--project", str(manifest)], monkeypatch, capsys)
        assert (code, err) == (0, "")
        assert out == f"Generated trace.html: {page}\n"
        assert victim.read_bytes() == b"not the project's\n"
        assert not page.is_symlink()
        project = require_project(str(manifest))
        assert page.read_bytes() == trace_page.render_trace_page(project.resolved_model_root, project.name).encode()

    def test_a_model_it_cannot_read_removes_a_link_at_the_page_and_not_what_it_points_to(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = _project(tmp_path)
        page = tmp_path / "project" / "dist" / TRACE_PAGE_FILE
        page.parent.mkdir()
        victim = tmp_path / "outside" / "victim.html"
        victim.parent.mkdir()
        victim.write_bytes(b"not the project's\n")
        symlink_or_skip(page, victim)
        broken = tmp_path / "project" / "model" / "requirements" / "R-OK.yaml"
        broken.write_text("id: [unclosed\n", encoding="utf-8", newline="\n")
        code, out, _err = run_swcraft(["generate", "trace", "--project", str(manifest)], monkeypatch, capsys)
        assert (code, out) == (1, "")
        assert victim.read_bytes() == b"not the project's\n"
        assert not page.is_symlink() and not page.exists()

    def test_a_needs_output_on_the_trace_page_is_refused_at_load(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (tmp_path / "model").mkdir()
        manifest = write_project_manifest(
            tmp_path,
            {
                "name": "p",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
                "outputs": {"needs": "dist/trace.html"},
            },
        )
        for command in (["generate", "trace"], ["generate", "needs"]):
            code, out, err = run_swcraft([*command, "--project", str(manifest)], monkeypatch, capsys)
            assert (code, out) == (1, ""), command
            assert err.startswith("Error: Manifest field 'outputs.needs' resolves to ") and err.count("\n") == 1, err
            assert "which is the trace page in 'dist_root'" in err
        assert not (tmp_path / "dist").exists()

    def test_an_arxml_output_on_the_trace_page_is_refused_at_load_and_the_file_is_left(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """No command writes either file over the other: each refuses before it writes."""
        (tmp_path / "model").mkdir()
        manifest = write_project_manifest(
            tmp_path,
            {
                "name": "p",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "dist",
                "views_root": "views",
                "outputs": {"arxml": "dist/trace.html"},
            },
        )
        page = tmp_path / "dist" / TRACE_PAGE_FILE
        page.parent.mkdir()
        page.write_bytes(b"kept\n")
        for command in (["generate", "trace"], ["generate", "arxml"], ["validate"]):
            code, out, err = run_swcraft([*command, "--project", str(manifest)], monkeypatch, capsys)
            assert (code, out) == (1, ""), command
            assert err.startswith("Error: Manifest field 'outputs.arxml' resolves to ") and err.count("\n") == 1, err
            assert "which is the trace page in 'dist_root'" in err
        assert page.read_bytes() == b"kept\n"
        assert sorted(path.name for path in page.parent.iterdir()) == [TRACE_PAGE_FILE]

    def test_the_trace_page_is_named_in_dist_root_whatever_the_needs_output(self, tmp_path: Path) -> None:
        (tmp_path / "model").mkdir()
        manifest = write_project_manifest(
            tmp_path,
            {
                "name": "p",
                "schema_version": "1.0",
                "model_root": "model",
                "dist_root": "out/build",
                "views_root": "views",
                "outputs": {"needs": "out/needs/needs.json", "arxml": "out/model.arxml"},
            },
        )
        assert require_project(str(manifest)).resolved_trace_path == str(tmp_path / "out" / "build" / "trace.html")


#: A child interpreter running one ``swcraft`` command in process, then saying how it exited and whether the page's
#: module was loaded.
_CHILD = """
import sys
from swcraft_tools.cli import main
sys.argv = ["swcraft", *sys.argv[1:]]
code = 0
try:
    main()
except SystemExit as stopped:
    code = stopped.code or 0
print(f"exit {code}", file=sys.stderr)
print("loaded" if "swcraft_tools.writer.trace_page" in sys.modules else "not loaded", file=sys.stderr)
"""


@pytest.mark.parametrize(
    ("command", "expected"),
    [(["generate", "arxml"], "not loaded"), (["validate"], "not loaded"), (["generate", "trace"], "loaded")],
    ids=["generate-arxml", "validate", "generate-trace"],
)
def test_generate_arxml_and_validate_never_load_the_page_module(
    tmp_path: Path, command: list[str], expected: str
) -> None:
    """``generate trace`` is the witness that the check sees a loaded module; each command ran to exit 0."""
    shutil.copytree(REPO_ROOT / "examples" / "basic" / "model", tmp_path / "model")
    shutil.copy(REPO_ROOT / "examples" / "basic" / "swcraft.yaml", tmp_path / "swcraft.yaml")
    result = subprocess.run(
        [sys.executable, "-c", _CHILD, *command, "--project", str(tmp_path / "swcraft.yaml")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.stderr.splitlines()[-2:] == ["exit 0", expected], result.stderr


def test_the_trace_link_names_the_extension_of_this_repository() -> None:
    """The authority is ``<publisher>.<name>`` of the extension's ``package.json``, read, never transcribed."""
    manifest = json.loads((REPO_ROOT / "vscode_extension" / "package.json").read_text(encoding="utf-8"))
    assert trace_page.TRACE_LINK == f"vscode://{manifest['publisher']}.{manifest['name']}/trace"
