"""Integration test: a model built through the editing engine, read, validated and generated."""

from __future__ import annotations

import pathlib

from engine_model import (
    commit_on_scaffold,
    complete_component,
    create,
    float32_types,
    requirement,
    root_member,
    sender_receiver,
)
from node_support import requires_node
from swcraft_tools.reader import read_data_types
from swcraft_tools.validator import (
    check_cross_layer_consistency,
    check_data_type_cycles,
    check_data_type_references,
)
from swcraft_tools.writer import generate_arxml, generate_diagrams, generate_needs

# The committed model; these smoke tests read it and never write to it.
_REAL_MODEL_ROOT = str(pathlib.Path(__file__).parents[3] / "examples" / "basic" / "model")


def test_a_model_built_through_the_engine_generates_every_artifact_and_is_consistent(tmp_path):
    """Build a model through the editing engine, generate ARXML, diagrams and needs, and check its consistency."""
    model_root = tmp_path / "model"
    components = [
        complete_component({"name": "SpeedSensorSWC", "group": "powertrain", "satisfies": ["REQ_SPEED_001@1"]}),
        complete_component(
            {
                "name": "SpeedCtrlSWC",
                "group": "powertrain",
                "runnables": [{"name": "SpeedCtrl_Run", "events": [{"type": "timing", "period": 0.01}]}],
                "satisfies": ["REQ_SPEED_001@1"],
            }
        ),
    ]
    commit_on_scaffold(
        model_root,
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        requirement("REQ_SPEED_001", "Speed signal", "The system shall provide the current vehicle speed."),
        *(create("swc", component["name"], component) for component in components),
        create(
            "swc",
            "SpeedSensorSWC",
            {"name": "pSpeed", "direction": "provide", "interface": "ISpeed"},
            [{"field": "ports"}, {"member": "pSpeed"}],
        ),
        create(
            "swc",
            "SpeedCtrlSWC",
            {"name": "rSpeed", "direction": "require", "interface": "ISpeed"},
            [{"field": "ports"}, {"member": "rSpeed"}],
        ),
        root_member("SpeedSensorSWC"),
        root_member("SpeedCtrlSWC"),
        create(
            "connectors",
            "SpeedSensor_to_SpeedCtrl",
            {
                "name": "SpeedSensor_to_SpeedCtrl",
                "from": {"swc": "SpeedSensorSWC", "port": "pSpeed"},
                "to": {"swc": "SpeedCtrlSWC", "port": "rSpeed"},
            },
        ),
    )

    # Generate artifacts
    arxml_path = tmp_path / "dist" / "model.arxml"
    generate_arxml(str(model_root), str(arxml_path))
    assert arxml_path.exists(), "ARXML file was not created"
    arxml_content = arxml_path.read_text(encoding="utf-8")
    assert "<?xml" in arxml_content
    assert "SpeedCtrlSWC" in arxml_content
    assert "ASSEMBLY-SW-CONNECTOR" in arxml_content

    views_root = tmp_path / "views"
    diagrams = generate_diagrams(str(model_root), str(views_root), "integration", node=requires_node())
    # The root composition's internal block diagram names both placed components.
    assert "ibd-Root" in diagrams.views, diagrams.views
    ibd = (views_root / "ibd-Root.svg").read_text(encoding="utf-8")
    assert "SpeedSensorSWC" in ibd
    assert "SpeedCtrlSWC" in ibd

    needs_path = tmp_path / "dist" / "needs.json"
    generate_needs(str(model_root), str(needs_path), "integration")
    assert needs_path.exists(), "needs.json was not created"
    needs_content = needs_path.read_text(encoding="utf-8")
    assert "REQ_SPEED_001" in needs_content

    # Cross-layer consistency
    result = check_cross_layer_consistency(str(model_root))
    assert result.consistent, f"Consistency check failed: {result.issues}"


# Smoke tests on the committed model


def test_read_data_types_returns_seed_primitives():
    """read_data_types loads the twelve seed types of examples/basic."""
    data_types = read_data_types(_REAL_MODEL_ROOT)
    names = {dt.name for dt in data_types}
    expected_primitives = {
        "float32",
        "float64",
        "uint8",
        "uint16",
        "uint32",
        "uint64",
        "int8",
        "int16",
        "int32",
        "int64",
        "bool",
        "boolean",
    }
    assert expected_primitives.issubset(names), f"Missing seed primitives: {expected_primitives - names}"


def test_check_data_type_references_no_issues_on_real_model():
    """check_data_type_references must report no issues on the committed model."""
    result = check_data_type_references(_REAL_MODEL_ROOT)
    assert result.consistent, f"Unexpected reference issues in real model: {result.issues}"


def test_check_data_type_cycles_no_issues_on_seed_primitives():
    """check_data_type_cycles must report no cycles in the seed primitive types."""
    result = check_data_type_cycles(_REAL_MODEL_ROOT)
    assert result.consistent, f"Unexpected cycles in real model data types: {result.issues}"
