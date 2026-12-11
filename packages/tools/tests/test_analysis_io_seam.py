"""The six read-side analyses read the model only through the view.

``scheduling_identity``, ``resource_analysis``, ``trace``, ``data_arrival``, ``implicit_access`` and
``resource_report`` take a ``ModelInput`` and read every layer through ``swcraft_tools.model_view``. This
scan parses each module whole and fails on a call or an import of a layer reader, of a storage helper, of
``open``, or of a path or ``os`` function that reads, probes or lists the disk. Calling one of the six
from another is allowed: the callee reads through a view too.

**What it does not reach.** I/O behind a function of a module other than ``reader``, ``model_state``,
``yaml_load`` and ``data_description`` that is not on the lists; a name reached by a string; one of the six
called with a path instead of the view it holds, or a ``ModelView`` built directly, which reads through a
new view, still through the edge but not shared (sharing is proven for ``resource_report`` alone, by
``test_resource_report.py::TestOneView``); the laziness, since the view still reads the disk on first
access; and the pure cores the validator calls (``identities_from``, ``analyze_resources``,
``satisfying_elements_of``) as such: a read planted in one fails the scan of its module, but they are not
singled out.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest
from io_seam import READER_FUNCTIONS, STORAGE_LOADERS, module_functions, storage_reads
from swcraft_tools import (
    data_arrival,
    implicit_access,
    model_view,
    resource_analysis,
    resource_report,
    scheduling_identity,
    trace,
    yaml_load,
)

#: Every public function of the storage modules beside ``reader``, the YAML parser's included, and ``open``.
STORAGE_HELPERS: frozenset[str] = STORAGE_LOADERS | module_functions(yaml_load)

FORBIDDEN: frozenset[str] = READER_FUNCTIONS | STORAGE_HELPERS

ANALYSES = (scheduling_identity, resource_analysis, trace, data_arrival, implicit_access, resource_report)


def _source(module: ModuleType) -> str:
    return Path(module.__file__ or "").read_text(encoding="utf-8")


def _reads(source: str, label: str = "planted.py") -> list[str]:
    return storage_reads(source, label=label, forbidden=FORBIDDEN)


@pytest.mark.parametrize("module", ANALYSES, ids=lambda module: module.__name__.rpartition(".")[2])
def test_the_analysis_reads_nothing_outside_the_view(module: ModuleType) -> None:
    found = _reads(_source(module), label=Path(module.__file__ or "").name)

    assert found == [], "storage read outside the view:\n" + "\n".join(found)


def test_the_edge_itself_is_flagged() -> None:
    assert _reads(_source(model_view), label="model_view.py")


def test_the_storage_helpers_hold_the_layer_loaders_and_the_yaml_parser() -> None:
    assert {
        "scan_layer",
        "declared_identity",
        "load_model_state",
        "load_layer",
        "load_layer_with_placement",
        "stored_element_files",
        "stored_storage_names",
        "parse_element",
        "load_yaml_document",
        "read_data_description",
    } <= STORAGE_HELPERS


@pytest.mark.parametrize(
    "planted",
    [
        "from swcraft_tools.reader import read_tasks\n",
        "from swcraft_tools.reader import read_swc_model as swcs\n",
        "from swcraft_tools import reader\n\ndef f(root):\n    return reader.read_hardware(root)\n",
        "def f(root):\n    return read_compositions(root)\n",
        "from swcraft_tools.model_state import scan_layer, load_model_state\n",
        "from swcraft_tools import model_state\n\ndef f(path):\n    return model_state.declared_identity(path, 'id')\n",
        "import swcraft_tools.model_state\n\ndef f(p):\n    return swcraft_tools.model_state.declared_identity(p, 1)\n",
        "from swcraft_tools.data_description import read_data_description\n",
        "def f(path):\n    return open(path).read()\n",
        "def f(path):\n    return path.read_text(encoding='utf-8')\n",
        "def f(path):\n    return path.exists()\n",
        "def f(path):\n    return sorted(path.glob('*.yaml'))\n",
        "import os\n\ndef f(path):\n    return os.listdir(path)\n",
        "from os.path import isfile\n",
        "from swcraft_tools.model_state import load_layer\n\ndef f(root):\n    return load_layer(root, 'tasks')\n",
        "from swcraft_tools import model_state\n\ndef f(r):\n    return model_state.load_layer_with_placement(r)\n",
        "from swcraft_tools.model_state import stored_element_files\n",
        "from swcraft_tools.model_state import stored_storage_names\n",
        "from swcraft_tools.model_state import parse_element\n",
        "from swcraft_tools.yaml_load import load_yaml_document\n",
        "from swcraft_tools import yaml_load\n\ndef f(text):\n    return yaml_load.load_yaml_document(text)\n",
    ],
)
def test_a_planted_read_is_refused(planted: str) -> None:
    assert _reads(planted)


def test_a_read_planted_in_a_real_analysis_is_refused() -> None:
    source = _source(data_arrival) + "\n\ndef _planted(root):\n    return read_tasks(root)\n"

    assert [found.partition(" ")[2] for found in _reads(source)] == ["calls read_tasks"]


def test_reading_through_the_view_and_calling_another_analysis_passes() -> None:
    source = (
        "from swcraft_tools.model_view import ModelInput, as_view\n"
        "from swcraft_tools.scheduling_identity import identities_for\n"
        "from swcraft_tools.resource_analysis import analyze_resource_budgets\n"
        "\n"
        "def f(model_root: ModelInput):\n"
        "    view = as_view(model_root)\n"
        "    return view.swcs, view.tasks, identities_for(view), analyze_resource_budgets(view)\n"
    )

    assert _reads(source) == []
