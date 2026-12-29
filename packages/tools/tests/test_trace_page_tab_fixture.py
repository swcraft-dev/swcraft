"""The traceability tab's fixture: ``examples/basic``'s page, as ``swcraft generate trace`` writes it.

``vscode_extension/src/fixtures/trace-page/trace.html`` is the page ``tracePageTab.test.ts`` opens, refuses and marks
out of date, so the tab is tested on what Python writes: the file's name, the head, the body's markup, the data block's
tag and id. The test here writes the page afresh and holds the committed file byte-equal. It is a change detector,
never a correctness proof, and a change of the model, ``writer/trace_page.py``, ``trace_page.js`` or ``trace_page.css``
moves it: regenerate it deliberately, after reading the difference, with
``.venv/bin/python -m pytest packages/tools/tests/test_trace_page_tab_fixture.py --regenerate-fixtures``.
"""

from __future__ import annotations

from pathlib import Path

from repo_paths import REPO_ROOT
from swcraft_tools.project import TRACE_PAGE_FILE, require_project
from swcraft_tools.writer import trace_page

FIXTURE = REPO_ROOT / "vscode_extension" / "src" / "fixtures" / "trace-page" / TRACE_PAGE_FILE

_MANIFEST = REPO_ROOT / "examples" / "basic" / "swcraft.yaml"


def _write(target: Path) -> None:
    project = require_project(str(_MANIFEST))
    trace_page.generate_trace_page(project.resolved_model_root, str(target), project.name)


def test_the_tabs_fixture_is_the_page_generate_trace_writes(tmp_path: Path) -> None:
    fresh = tmp_path / TRACE_PAGE_FILE
    _write(fresh)
    assert FIXTURE.read_bytes() == fresh.read_bytes(), (
        "regenerate with: .venv/bin/python -m pytest packages/tools/tests/test_trace_page_tab_fixture.py "
        "--regenerate-fixtures"
    )


def regenerate() -> None:
    """Rewrite :data:`FIXTURE`; ``--regenerate-fixtures`` calls it."""
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    _write(FIXTURE)
    print(f"wrote {FIXTURE}")
