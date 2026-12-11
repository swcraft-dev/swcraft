"""No module of the validator package reads storage: every read goes through the edge.

Every check reads the model through a ``ModelView`` (``swcraft_tools/model_view.py``, outside the
package). This scan parses every module of the package and fails on a call to a layer reader, to
any public function of ``model_state`` or ``data_description``, to one of the named analyses, to
``open``, or to a path or ``os`` function that reads, probes or lists the disk; and on an import of
any of those names, so an alias cannot hide a call. A call of a ``ModelView`` method on any receiver
is the view's own and passes, unless the receiver is a module the source imports
(``model_state.declared_identity(...)``).

**What it does not reach.** The lists are closed by name: I/O behind another module's function that is
not on them is not seen, a path method is recognised by its name alone, and a name reached by a string
(``getattr(reader, "read_tasks")``) or a module bound by a plain ``import`` and called by an
attribute not on the lists is not seen. Nor does it reach the laziness itself: a check still reads the
disk *through* the view on its first access to a layer, and no test runs a check without a disk.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import validator_package
from io_seam import READER_FUNCTIONS, STORAGE_LOADERS, storage_reads
from swcraft_tools import model_view

#: The storage helpers outside the package, and the three analyses whose pure cores a check calls instead
#: (``analyze_resources``, ``identities_from``, ``satisfying_elements_of``): a check is handed the model it
#: reads and computes over it, so it never starts an analysis of its own, view or no view.
STORAGE_HELPERS: frozenset[str] = frozenset(
    {
        "scan_layer",
        "declared_identity",
        "load_model_state",
        "read_data_description",
        "analyze_resource_budgets",
        "identities_for",
        "satisfying_elements",
        "open",
    }
)

#: ``yaml_load`` is not forbidden: parsing text taken from ``view.stored_text`` is no storage read.
FORBIDDEN: frozenset[str] = READER_FUNCTIONS | STORAGE_LOADERS | STORAGE_HELPERS


def _reads(source: str, label: str = "planted.py") -> list[str]:
    return storage_reads(source, label=label, forbidden=FORBIDDEN)


def test_the_lists_are_populated() -> None:
    assert {"read_swc_model", "read_interfaces", "read_hardware", "read_sequences"} <= READER_FUNCTIONS
    assert {
        "load_layer",
        "load_layer_with_placement",
        "stored_element_files",
        "stored_storage_names",
        "parse_element",
        "read_data_description",
    } <= FORBIDDEN
    assert "load_yaml_document" not in FORBIDDEN


def test_the_edge_exists_outside_the_package_and_it_reads() -> None:
    edge = Path(model_view.__file__ or "")

    assert edge.name not in {path.name for path in validator_package.paths()}
    assert _reads(edge.read_text(encoding="utf-8"), label=edge.name)


def test_no_module_of_the_package_reads_storage() -> None:
    found = [
        read for path in validator_package.paths() for read in _reads(path.read_text(encoding="utf-8"), label=path.name)
    ]

    assert found == [], "storage read outside the view:\n" + "\n".join(found)


@pytest.mark.parametrize(
    "planted",
    [
        "from swcraft_tools.reader import read_swc_model\n\ndef f(root):\n    return read_swc_model(root)\n",
        "from swcraft_tools import reader\n\ndef f(root):\n    return reader.read_tasks(root)\n",
        "from swcraft_tools.reader import read_hardware as hw\n",
        "from swcraft_tools.model_state import scan_layer\n",
        "from swcraft_tools.model_state import load_layer\n\ndef f(root):\n    return load_layer(root, 'tasks')\n",
        "from swcraft_tools import model_state\n\ndef f(r):\n    return model_state.load_layer_with_placement(r)\n",
        "from swcraft_tools.model_state import stored_element_files, parse_element\n",
        "def f(root):\n    return identities_for(root)\n",
        "def f(root):\n    return satisfying_elements(root)\n",
        "def f(root):\n    return analyze_resource_budgets(root)\n",
        "def f(path):\n    return open(path).read()\n",
        "def f(path):\n    return path.read_text(encoding='utf-8')\n",
        "def f(path):\n    return list(path.glob('*.yaml'))\n",
        "def f(path):\n    return path.exists()\n",
        "def f(path):\n    return path.is_file()\n",
        "def f(path):\n    return path.is_dir()\n",
        "def f(path):\n    return path.lstat()\n",
        "import os\n\ndef f(path):\n    return os.listdir(path)\n",
        "import os\n\ndef f(path):\n    return list(os.scandir(path))\n",
        "import os\n\ndef f(path):\n    return list(os.walk(path))\n",
        "import os\n\ndef f(path):\n    return os.path.isfile(path)\n",
        "from os import listdir\n",
        "from swcraft_tools import model_state\n\ndef f(path):\n    return model_state.declared_identity(path, 'id')\n",
        "import swcraft_tools.model_state\n\ndef f(p):\n    return swcraft_tools.model_state.declared_identity(p, 1)\n",
    ],
)
def test_a_planted_module_that_reads_is_refused(planted: str) -> None:
    assert _reads(planted)


def test_a_loader_planted_in_a_real_module_is_refused() -> None:
    storage = next(path for path in validator_package.paths() if path.name == "storage.py")
    source = storage.read_text(encoding="utf-8") + "\n\ndef _planted(root):\n    return load_layer(root, 'tasks')\n"

    assert [found.partition(" ")[2] for found in _reads(source)] == ["calls load_layer"]


def test_a_module_reading_through_the_view_passes() -> None:
    source = (
        "def f(model_root):\n"
        "    view = as_view(model_root)\n"
        "    return view.swcs, view.stored_text('swc', 'swc/a/A.yaml')\n"
        "\n"
        "def g(view, path):\n"
        "    return view.declared_identity('swc', path), view.layer_present('hardware'), view.stored_paths('swc')\n"
    )

    assert _reads(source, label="clean.py") == []
