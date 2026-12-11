"""Shared fixtures for MCP server tests.

``_project_env``, the autouse isolation, is ``support/project_env.py``'s, imported by name. It and
``model_root`` share the test's ``tmp_path``, so every test is isolated and order-independent.

The ``tools`` helpers come through the declared ``pythonpath``; ``mcp_tests/__init__.py`` makes this directory a
package, so ``conftest`` names do not collide.
"""

from __future__ import annotations

# Registers the tools helper modules for assertion rewriting, so it is imported before the first of them.
import tools_helpers  # noqa: F401

# isort: split
import pytest
from fixed_uuids import fixed_uuids  # noqa: F401 - a fixture, found by name
from mcp_specimens import MCP_SPECIMENS
from model_files import element_path, model_element_path, write_yaml_file

# Autouse fixtures, found by name: the isolation is shared with a closed half, the tripwire defined once in `tools`.
from project_env import _project_env  # noqa: F401
from single_read_support import reads, single_read_tripwire  # noqa: F401
from specimen_cache import warm_specimens

from mcp_tests.functional import real_models


def pytest_addoption(parser) -> None:
    """Register ``--require-real-models``, the real-export tier's flag.

    Pytest reads ``pytest_addoption`` only from an initial conftest; the skip-or-fail decision
    is ``mcp_tests/functional/real_models.py``'s.
    """
    parser.addoption(
        real_models.FLAG,
        action="store_true",
        default=False,
        help=(
            f"Fail, rather than skip, when {real_models.ENV_VAR} is not set. Passed by "
            "`python scripts/dev.py test-real-models --require-real-models`, where the exports really are; "
            "see mcp_tests/functional/real_models.py for the three states it separates."
        ),
    )


def pytest_sessionstart(session) -> None:
    """Warm the specimens this project reads once per pytest run, in the controller.

    Uses the `tools` tree's ``warm_specimens``, so both trees warm the cache one way.
    """
    warm_specimens(session, MCP_SPECIMENS)


@pytest.fixture()
def model_root(tmp_path):
    """Populate the model directories with a minimal tree covering all element types; return its root.

    Both components set ``handle_termination_and_restart: no_support`` explicitly: the writer
    refuses an emitted component that sets none.
    """
    root = tmp_path / "model"

    # The connector belongs to the root composition and the writer resolves its endpoints to
    # members there, so without the members `validate`/`build` refuse the model.
    write_yaml_file(
        element_path(root, "compositions", "PowertrainCtrl"),
        {
            "name": "PowertrainCtrl",
            "title": "Powertrain Controller",
            "root": True,
            "members": [
                {"name": "SpeedSensorSWC", "type": "SpeedSensorSWC"},
                {"name": "SpeedCtrlSWC", "type": "SpeedCtrlSWC"},
            ],
        },
    )

    write_yaml_file(
        model_element_path(root, "float32_base", kind="base_type"),
        {
            "name": "float32_base",
            "kind": "base_type",
            "size": 32,
            "encoding": "IEEE754",
            "native_declaration": "float",
        },
    )

    write_yaml_file(
        model_element_path(root, "float32", kind="value_type"),
        {"name": "float32", "kind": "value_type", "base": "float32_base"},
    )

    write_yaml_file(
        element_path(root, "interfaces", "ISpeed"),
        {
            "name": "ISpeed",
            "kind": "sender_receiver",
            "data_elements": [{"name": "speed", "implementation_type": "float32"}],
        },
    )

    write_yaml_file(
        element_path(root, "swc", "SpeedSensorSWC", group="example"),
        {
            "name": "SpeedSensorSWC",
            "type": "application",
            "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
            "runnables": [],
            "handle_termination_and_restart": "no_support",
            "satisfies": ["REQ_001@1"],
        },
    )

    write_yaml_file(
        element_path(root, "swc", "SpeedCtrlSWC", group="example"),
        {
            "name": "SpeedCtrlSWC",
            "type": "application",
            "ports": [{"name": "rSpeed", "direction": "require", "interface": "ISpeed"}],
            "runnables": [],
            "handle_termination_and_restart": "no_support",
        },
    )

    write_yaml_file(
        element_path(root, "requirements", "REQ_001"),
        {
            "id": "REQ_001",
            "title": "Speed monitoring",
            "description": "The system shall monitor vehicle speed.",
            "req_type": "req",
            "version": 1,
            "source": "architecture",
        },
    )

    write_yaml_file(
        element_path(root, "connectors", "Speed_to_Ctrl"),
        {
            "name": "Speed_to_Ctrl",
            "from": {"swc": "SpeedSensorSWC", "port": "pSpeed"},
            "to": {"swc": "SpeedCtrlSWC", "port": "rSpeed"},
            "description": "Speed sensor to controller",
        },
    )

    return str(root)
