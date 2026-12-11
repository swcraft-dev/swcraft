"""Regenerate the diagram goldens, the renderer's recorded layouts and its SVG goldens.

Three flags, run in this order when several are given:

- ``--freeze`` writes ``packages/tools/tests/fixtures/diagrams_golden/``, the generator's whole output on four
  models (needs Node);
- ``--record-layouts`` lays the diagram fixture model's graphs out through the real bridge into
  ``fixtures/diagrams/laid-out/`` (needs Node);
- ``--freeze-svg`` renders the recorded layouts and the grid views into ``fixtures/diagrams/svg/``.

``test_diagram_generation.py`` and ``test_diagram_svg.py`` load this module by path and compare the committed files
with what its functions produce. The goldens are change detectors, never correctness proofs.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from swcraft_tools.writer import diagrams
from swcraft_tools.writer.diagrams import deployment, graph, layout, nesting, sequence, svg

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "packages" / "tools" / "tests" / "fixtures"
GOLDEN_DIR = FIXTURES / "diagrams_golden"
FIXTURE_DIR = FIXTURES / "diagrams"
FIXTURE_MODEL = FIXTURE_DIR / "model"
LAID_OUT_DIR = FIXTURE_DIR / "laid-out"
SVG_DIR = FIXTURE_DIR / "svg"

#: The four models the goldens are frozen on: golden directory -> (model root, project name).
#: ``examples/basic`` and the showcase take their manifest's ``name``; the two fixture models
#: have no manifest and take a name of their own.
GOLDEN_MODELS: dict[str, tuple[Path, str]] = {
    "basic": (REPO_ROOT / "examples" / "basic" / "model", "swcraft-basic-example"),
    "showcase": (FIXTURES / "showcase" / "model", "vehicle-control-showcase"),
    "compositions": (FIXTURES / "compositions" / "model", "Composition fixture"),
    "diagrams": (FIXTURE_MODEL, "Diagram fixture"),
}

#: The recorded views, in the extractor's view order.
VIEWS = ("ibd-Chassis", "overview-Chassis", "ibd-Vehicle", "overview-Vehicle")

#: The views drawn from Python grids rather than ELK layouts: no recording, only a golden.
GRID_VIEWS = ("nesting", "deployment", "sequence-speed_cycle")


def laid_out(view: str) -> dict[str, Any]:
    """Return the recorded layout of ``view``."""
    return json.loads((LAID_OUT_DIR / f"{view}.json").read_text(encoding="utf-8"))


@functools.cache
def fixture_contents() -> Mapping[str, tuple[str, ...]]:
    """Return the fixture model's interface member lines, as the generator hands them to the renderers."""
    return graph.build_graphs(str(FIXTURE_MODEL)).interface_contents


def render(view: str, laid_out_view: dict[str, Any] | None = None) -> str:
    """Return the SVG of ``view``, from its recorded layout unless ``laid_out_view`` is given."""
    graph_document = laid_out(view) if laid_out_view is None else laid_out_view
    if view.startswith("ibd-"):
        return svg.render_ibd(graph_document, fixture_contents())
    return svg.render_overview(graph_document)


def freeze() -> None:
    """Write the generator's output on each golden model into its golden directory."""
    for golden, (model_root, project_name) in sorted(GOLDEN_MODELS.items()):
        target = GOLDEN_DIR / golden
        result = diagrams.generate_diagrams(str(model_root), str(target), project_name)
        print(f"{golden}: {len(result.written)} written, {len(result.kept)} kept, {len(result.removed)} removed")


def record_layouts() -> None:
    """Lay the fixture model's graphs out through the bridge and record each view's layout."""
    built = graph.build_graphs(str(FIXTURE_MODEL)).elk_graphs()
    LAID_OUT_DIR.mkdir(parents=True, exist_ok=True)
    for view, laid_out_view in zip(VIEWS, layout.layout(built), strict=True):
        text = json.dumps(laid_out_view, indent=1, ensure_ascii=False) + "\n"
        (LAID_OUT_DIR / f"{view}.json").write_text(text, encoding="utf-8", newline="\n")


def freeze_svg() -> None:
    """Render the recorded views and the grid views into the SVG goldens."""
    SVG_DIR.mkdir(parents=True, exist_ok=True)
    for view in VIEWS:
        (SVG_DIR / f"{view}.svg").write_text(render(view), encoding="utf-8", newline="\n")
    extracted = graph.build_graphs(str(FIXTURE_MODEL))
    if extracted.nesting is None or extracted.deployment is None:
        raise RuntimeError("the diagram fixture model draws no nesting or no deployment view")
    grids = {
        "nesting": nesting.render_nesting(extracted.nesting),
        "deployment": deployment.render_deployment(extracted.deployment),
    }
    contents = extracted.interface_contents
    grids.update({f"sequence-{view.name}": sequence.render_sequence(view, contents) for view in extracted.sequences})
    if tuple(grids) != GRID_VIEWS:
        raise RuntimeError(f"the grid views are {tuple(grids)}, not {GRID_VIEWS}")
    for view, text in grids.items():
        (SVG_DIR / f"{view}.svg").write_text(text, encoding="utf-8", newline="\n")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the regenerations the flags name; at least one flag is required."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("--freeze", action="store_true", help="write fixtures/diagrams_golden/ (needs Node)")
    parser.add_argument("--record-layouts", action="store_true", help="write fixtures/diagrams/laid-out/ (needs Node)")
    parser.add_argument("--freeze-svg", action="store_true", help="write fixtures/diagrams/svg/")
    arguments = parser.parse_args(argv)
    if not (arguments.freeze or arguments.record_layouts or arguments.freeze_svg):
        parser.error("name at least one of --freeze, --record-layouts, --freeze-svg")
    try:
        if arguments.freeze:
            freeze()
        if arguments.record_layouts:
            record_layouts()
        if arguments.freeze_svg:
            freeze_svg()
    except RuntimeError as refusal:
        parser.exit(1, f"{parser.prog}: {refusal}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
