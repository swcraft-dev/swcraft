"""The projects, runners and assertions the CLI suites share."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
import yaml
from model_files import write_model_element, write_project_manifest, write_yaml_file
from scratch_git import git as _git
from swcraft_tools import toolchain_pin
from swcraft_tools._version import __version__
from swcraft_tools.cli import main

#: The name the CLI suites write a YAML file by: :func:`model_files.write_yaml_file`.
dump_yaml = write_yaml_file


def write_query_project(project_dir: Path) -> Path:
    """Write a manifest and a model rich enough for every `swcraft query` surface.

    It carries an ``implementation_types`` layer of **two kinds** (so the read order and
    the readers' order differ), an ``swc`` layer of two components in two ``group``
    directories, each with a port, and a memory map (so a map collection's rows carry a
    ``key``).
    """
    manifest = write_project_manifest(project_dir)
    model_root = project_dir / "model"
    write_model_element(model_root, {"name": "float32", "kind": "base_type", "size": 32, "encoding": "IEEE754"})
    write_model_element(model_root, {"name": "uint8", "kind": "base_type", "size": 8, "encoding": "NONE"})
    write_model_element(model_root, {"name": "Speed", "kind": "value_type", "base": "float32", "unit": "km/h"})
    write_model_element(model_root, {"name": "Alias", "kind": "reference_type", "base": "Speed"})
    # A data element's `type` resolves in `implementation_types` alone, so the interface
    # names the value type rather than its base type.
    dump_yaml(
        model_root / "interfaces" / "ISpeed.yaml",
        {
            "name": "ISpeed",
            "kind": "sender_receiver",
            "data_elements": [{"name": "speed", "implementation_type": "Speed"}],
        },
    )
    dump_yaml(
        model_root / "swc" / "body" / "SpeedSwc.yaml",
        {
            "name": "SpeedSwc",
            "type": "application",
            "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
            "memory": {"RAM0": 128},
            "handle_termination_and_restart": "no_support",
        },
    )
    dump_yaml(
        model_root / "swc" / "control" / "CtrlSwc.yaml",
        {
            "name": "CtrlSwc",
            "type": "application",
            "ports": [{"name": "rSpeed", "direction": "require", "interface": "ISpeed"}],
            "handle_termination_and_restart": "no_support",
        },
    )
    dump_yaml(
        model_root / "compositions" / "Root.yaml",
        {
            "name": "Root",
            "title": "Root composition",
            "root": True,
            "members": [
                {"name": "speed", "type": "SpeedSwc"},
                {"name": "ctrl", "type": "CtrlSwc"},
            ],
        },
    )
    dump_yaml(model_root / "hardware" / "CPU.yaml", {"name": "CPU", "kind": "processor"})
    dump_yaml(model_root / "hardware" / "CORE0.yaml", {"name": "CORE0", "kind": "core", "threshold": 0.8})
    dump_yaml(
        model_root / "hardware" / "RAM0.yaml",
        {"name": "RAM0", "kind": "memory", "type": "RAM", "size": 4096, "accessible": ["CORE0"], "threshold": 0.8},
    )
    return manifest


def stub_generated_arxml(tmp_path: Path) -> str:
    """Write a real, structurally valid ARXML file for tests that mock ``generate_arxml``; return its path.

    ``cmd_validate`` validates the file the generator says it wrote, so a ``MagicMock``
    return value is no usable stand-in.
    """
    path = tmp_path / "dist" / "model.arxml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<AUTOSAR xmlns="http://autosar.org/schema/r4.0"/>\n',
        encoding="utf-8",
        newline="\n",
    )
    return str(path)


def write_application_swc(
    model_root: Path,
    name: str,
    description: str = "test swc",
    ports: list[dict] | None = None,
    handle_termination_and_restart: str | None = "no_support",
) -> None:
    """Write one application component.

    It declares ``no_support`` unless a test passes ``None`` to leave the field absent (a component without it
    is refused).
    """
    swc_dir = model_root / "swc"
    swc_dir.mkdir(parents=True, exist_ok=True)
    element: dict = {"name": name, "type": "application", "description": description}
    if ports is not None:
        element["ports"] = ports
    if handle_termination_and_restart is not None:
        element["handle_termination_and_restart"] = handle_termination_and_restart
    (swc_dir / f"{name}.yaml").write_text(
        yaml.safe_dump(element, default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n"
    )


def arxml_file_schema_location(arxml_path: Path) -> str:
    """Return the ``xsi:schemaLocation`` the generated file declares."""
    root = ET.parse(arxml_path).getroot()
    return root.attrib.get("{http://www.w3.org/2001/XMLSchema-instance}schemaLocation", "")


def write_version_project(tmp_path: Path, arxml_version: str | None) -> Path:
    """Write a one-SWC project, optionally declaring *arxml_version*; return its manifest."""
    data: dict[str, Any] = {
        "name": "versioned",
        "schema_version": "1.0",
        "model_root": "model",
        "dist_root": "dist",
        "views_root": "views",
    }
    if arxml_version is not None:
        data["arxml_version"] = arxml_version
    manifest = write_project_manifest(tmp_path, data)
    write_application_swc(tmp_path / "model", "SpeedSensorSWC")
    return manifest


#: Each gate's unchanged success line, keyed by command so a swapped line cannot pass.
GATE_SUCCESS_LINES = {"validate": "Validation passed.", "check-model": "Validation passed (no artifacts generated)."}


def project_with_outputs(tmp_path: Path, data: dict | None = None) -> Path:
    """Write a manifest with a populated `dist/`, `views/` and `model/` (the model must stay); return it."""
    manifest = write_project_manifest(tmp_path, data)
    (tmp_path / "dist").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dist" / "model.arxml").write_text("<AUTOSAR/>", encoding="utf-8", newline="\n")
    (tmp_path / "dist" / "components").mkdir(exist_ok=True)
    (tmp_path / "dist" / "components" / "Engine.arxml").write_text("<AUTOSAR/>", encoding="utf-8", newline="\n")
    (tmp_path / "views").mkdir(parents=True, exist_ok=True)
    (tmp_path / "views" / "model.c4").write_text("model {}", encoding="utf-8", newline="\n")
    (tmp_path / "model" / "interfaces").mkdir(parents=True, exist_ok=True)
    (tmp_path / "model" / "interfaces" / "ISpeed.yaml").write_text("name: ISpeed\n", encoding="utf-8", newline="\n")
    return manifest


def run_clean_outputs(manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> str:
    """Run `swcraft clean-outputs` on *manifest* and return what it printed."""
    monkeypatch.setattr("sys.argv", ["swcraft", "clean-outputs", "--project", str(manifest)])
    main()
    return capsys.readouterr().out


def write_pinned_project(project_dir: Path, version: str | None) -> Path:
    """Write a `swcraft query`-grade git repository whose manifest pins *version*; return the manifest."""
    manifest = write_query_project(project_dir)
    # `generate arxml` refuses a data element typed by a base type, so the pinned copy
    # re-points `ISpeed` at the value type `Speed`; the query project keeps the edge its
    # assertions pin.
    dump_yaml(
        project_dir / "model" / "interfaces" / "ISpeed.yaml",
        {
            "name": "ISpeed",
            "kind": "sender_receiver",
            "data_elements": [{"name": "speed", "implementation_type": "Speed"}],
        },
    )
    # `generate arxml` also refuses a base type with no `native_declaration`: the pinned
    # copy declares them.
    write_model_element(
        project_dir / "model",
        {"name": "float32", "kind": "base_type", "size": 32, "encoding": "IEEE754", "native_declaration": "float"},
    )
    write_model_element(
        project_dir / "model",
        {"name": "uint8", "kind": "base_type", "size": 8, "encoding": "NONE", "native_declaration": "uint8_t"},
    )
    if version is not None:
        data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        data["toolchain_version"] = version
        manifest.write_text(
            yaml.safe_dump(data, default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n"
        )
    _git("init", cwd=project_dir)
    _git("add", "-A", cwd=project_dir)
    _git("commit", "-m", "initial commit", cwd=project_dir)
    return manifest


#: The writing commands whose pin refusal withholds the pinned value, naming the field and
#: this release only (a passport's stderr travels with a bug report).
_WITHHOLDS_THE_PIN = frozenset({"passport"})


def assert_the_pin_refusal(error: str, command: str) -> None:
    """Assert *error* is the pin refusal *command* prints for a ``9.9.9`` pin."""
    assert error.startswith("Error: ") and __version__ in error and "install" in error.lower(), error
    if command in _WITHHOLDS_THE_PIN:
        assert error == f"Error: {toolchain_pin.withheld_pin_sentence()}\n" and "9.9.9" not in error, error
    else:
        assert "9.9.9" in error, error
