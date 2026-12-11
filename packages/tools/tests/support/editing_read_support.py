"""The helpers and fixtures the parts of the ``read`` tests share.

The parts are ``test_editing_read.py`` and ``test_editing_read_members_derived.py``: the seeded project, the
forms and the sliced reads they build their cases from.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
from repo_paths import REPO_ROOT
from swcraft_tools.editing.engine import handle_request
from swcraft_tools.editing.read import READ_FORMS
from swcraft_tools.project import require_project

#: The widths, read off the protocol: a form declared there and not exercised here would be a hole.
FORMS = READ_FORMS


#: ``examples/basic``'s model root, the project the byte-identity baselines were taken on.
BASIC_MODEL_ROOT = REPO_ROOT / "examples" / "basic" / "model"


def vector_project(tmp_path: Path, vector: str = "read-swc-element") -> Any:
    """The project a recorded vector seeds under *tmp_path*, loaded as the engine reads it."""
    root = fixtures.build_fixture(tmp_path / vector, vector)
    return require_project(str(root / "swcraft.yaml"))


@pytest.fixture
def project(tmp_path: Path) -> Any:
    """The project of the ``read-swc-element`` vector."""
    return vector_project(tmp_path)


def member_slice_read(project: Any, address: dict[str, Any], members: str, **extra: Any) -> dict[str, Any]:
    """One member-slice read through the engine seam, as a client sends it."""
    return handle_request({"operation": "read", "address": address, "members": members} | extra, project=project)
