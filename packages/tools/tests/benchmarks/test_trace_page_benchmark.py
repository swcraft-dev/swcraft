"""``swcraft generate trace`` at the scale of a large project: report-only, with no assertion on time.

``python scripts/dev.py benchmark`` runs it (``-m benchmark``, deselected from the fast gate). The model is
``trace_models.scale_model``'s with 13 000 requirements over 20 documents, a third of them linked, and 100
components of 10 ports and 3 runnables each -- synthetic and deterministic, written as YAML at test time and never
committed. The figures printed are the page's size and the command's time.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from cli_runner import run_swcraft
from trace_models import scale_model, write_project

REQUIREMENTS = 13_000
COMPONENTS = 100


@pytest.mark.benchmark(group="trace_page")
def test_benchmark_generate_trace_at_the_large_scale(
    benchmark: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = write_project(scale_model(requirements=REQUIREMENTS, components=COMPONENTS), tmp_path / "p")
    argv = ["generate", "trace", "--project", str(manifest)]

    code, out, err = benchmark.pedantic(run_swcraft, args=(argv, monkeypatch, capsys), rounds=1, iterations=1)

    assert (code, err) == (0, "")
    page = tmp_path / "p" / "dist" / "trace.html"
    assert out.startswith("Generated trace.html: ")
    assert page.read_text(encoding="utf-8").count('class="row"') == 0, "the rows are drawn by the script, not written"
    print("\n--- swcraft generate trace at the large scale ---")
    print(f"requirements = {REQUIREMENTS}, components = {COMPONENTS}")
    print(f"bytes = {page.stat().st_size}, seconds = {benchmark.stats.stats.max:.1f}")
