"""Repository paths the test trees share."""

from __future__ import annotations

from pathlib import Path

import swcraft_tools

#: The repository's root directory.
REPO_ROOT = Path(__file__).resolve().parents[4]

#: The requirements interchange fixtures: the needs files, the survey and summary vectors and the Sphinx-Needs build.
REQUIREMENTS_INTERCHANGE_FIXTURES = (
    REPO_ROOT / "packages" / "tools" / "tests" / "fixtures" / "contracts" / "requirements-interchange"
)

#: The ``vehicle-architecture`` template inside the package, the path ``importlib.resources`` resolves.
TEMPLATE_ROOT = Path(swcraft_tools.__file__).resolve().parent / "templates" / "vehicle-architecture"


#: Fixture folders that hold other tests' data, not generator inputs: the agent benchmark's models
#: and the requirements interchange build. The model-tree gates of the byte-identity and termination
#: records leave every tree under them out: no generator record covers these trees.
DATA_FIXTURE_ROOTS = (
    "packages/tools/tests/fixtures/agent-bench/",
    "packages/tools/tests/fixtures/contracts/requirements-interchange/",
)


def is_data_fixture_tree(tree: str) -> bool:
    """Return whether the repository-relative POSIX *tree* lies under one of :data:`DATA_FIXTURE_ROOTS`."""
    return tree.startswith(DATA_FIXTURE_ROOTS)
