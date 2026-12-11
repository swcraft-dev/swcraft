"""``--regenerate-fixtures`` writes through each selected module's ``regenerate()``, then fails the run.

Each case runs pytest in a subprocess over a scratch tree with the real hook module loaded alone
(``-p fixture_regeneration``), not ``tools_plugin``, whose session start warms every pinned specimen.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import fixture_regeneration
import pytest
import test_extension_parity_vector as parity_vector
from fixture_regeneration import OPTION

SUPPORT_DIR = Path(__file__).resolve().parent / "support"
TESTS_DIR = Path(__file__).resolve().parent

#: The modules whose fixtures are built from test helpers, so they regenerate through the option.
CLASS_B_MODULES = (
    "test_extension_parity_vector.py",
    "test_resource_panel_fixtures.py",
    "test_trace_panel_fixtures.py",
    "test_trace_search_showcase_shape.py",
)

WRITTEN = "written.txt"

TREE = {
    "pyproject.toml": "[tool.pytest.ini_options]\n",
    "test_regenerating.py": (
        "from pathlib import Path\n\n\n"
        "def regenerate():\n"
        f"    with open(Path(__file__).parent / {WRITTEN!r}, 'a', encoding='utf-8', newline='\\n') as stream:\n"
        "        stream.write('x\\n')\n\n\n"
        "def test_one():\n    pass\n\n\n"
        "def test_two():\n    pass\n"
    ),
    "test_unrelated.py": "def test_unrelated():\n    pass\n",
}


def _run(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    for relative, text in TREE.items():
        (root / relative).write_text(text, encoding="utf-8", newline="\n")
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    # `-p` imports the plugin before pytest applies an ini `pythonpath`, so the directory comes from the environment.
    environment["PYTHONPATH"] = str(SUPPORT_DIR)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "fixture_regeneration", *arguments],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )


def test_the_option_writes_then_fails(tmp_path: Path) -> None:
    result = _run(tmp_path, OPTION)

    assert "3 passed" in result.stdout, result.stdout + result.stderr
    assert result.returncode == 1, result.stdout + result.stderr
    assert (tmp_path / WRITTEN).read_text(encoding="utf-8") == "x\n"


def test_without_the_option_nothing_is_written(tmp_path: Path) -> None:
    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / WRITTEN).exists()


def test_an_unrelated_selection_still_fails(tmp_path: Path) -> None:
    result = _run(tmp_path, OPTION, "-k", "unrelated")

    assert "1 passed" in result.stdout, result.stdout + result.stderr
    assert result.returncode == 1, result.stdout + result.stderr
    assert "no regenerator selected" in result.stdout
    assert not (tmp_path / WRITTEN).exists()


def test_the_option_refuses_xdist(tmp_path: Path) -> None:
    result = _run(tmp_path, OPTION, "-n", "2")

    assert result.returncode == 4, result.stdout + result.stderr
    assert "refuses -n/xdist" in result.stderr
    assert not (tmp_path / WRITTEN).exists()


def test_a_refused_precondition_is_a_usage_error(tmp_path: Path) -> None:
    (tmp_path / "test_refusing.py").write_text(
        "import pytest\n\n\ndef regenerate():\n    raise pytest.UsageError('refused precondition')\n\n\n"
        "def test_refusing():\n    pass\n",
        encoding="utf-8",
        newline="\n",
    )
    result = _run(tmp_path, OPTION, "test_refusing.py")

    assert result.returncode == 4, result.stdout + result.stderr
    assert "refused precondition" in result.stderr
    assert "INTERNALERROR" not in result.stdout + result.stderr
    assert "no regenerator selected" not in result.stdout


def test_a_refusal_after_a_write_names_what_was_written(tmp_path: Path) -> None:
    (tmp_path / "test_zz_refusing.py").write_text(
        "import pytest\n\n\ndef regenerate():\n    raise pytest.UsageError('refused precondition')\n\n\n"
        "def test_refusing():\n    pass\n",
        encoding="utf-8",
        newline="\n",
    )
    result = _run(tmp_path, OPTION)

    assert result.returncode == 4, result.stdout + result.stderr
    assert (tmp_path / WRITTEN).read_text(encoding="utf-8") == "x\n"
    assert "refused precondition" in result.stderr
    assert "test_regenerating.py" in result.stderr


def test_an_error_after_a_write_surfaces_and_names_what_was_written(tmp_path: Path) -> None:
    (tmp_path / "test_zz_failing.py").write_text(
        "def regenerate():\n    raise RuntimeError('broken regenerator')\n\n\ndef test_failing():\n    pass\n",
        encoding="utf-8",
        newline="\n",
    )
    result = _run(tmp_path, OPTION)
    output = result.stdout + result.stderr

    assert result.returncode not in (0, 4), output
    assert "broken regenerator" in output
    assert (tmp_path / WRITTEN).read_text(encoding="utf-8") == "x\n"
    assert "no regenerator selected" not in output
    assert "test_zz_failing.py" in result.stdout
    assert "test_regenerating.py" in result.stdout


def test_the_tools_plugin_registers_the_hooks(pytestconfig: pytest.Config) -> None:
    """This run loads ``tools_plugin``: the option and both hooks are fixture_regeneration's, not a stand-in."""
    plugin = pytestconfig.pluginmanager.get_plugin("fixture_regeneration")
    assert plugin is fixture_regeneration
    hook = pytestconfig.pluginmanager.hook
    for name in ("pytest_collection_finish", "pytest_sessionfinish", "pytest_configure"):
        assert plugin in [implementation.plugin for implementation in getattr(hook, name).get_hookimpls()], name
    assert pytestconfig.getoption(OPTION) is False


def test_each_class_b_module_defines_a_regenerator() -> None:
    def defines_regenerate(path: Path) -> bool:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return any(isinstance(node, ast.FunctionDef) and node.name == "regenerate" for node in tree.body)

    assert [name for name in CLASS_B_MODULES if not defines_regenerate(TESTS_DIR / name)] == []


def test_the_parity_vector_refuses_another_python_as_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parity_vector, "on_the_regeneration_python", lambda: False)
    with pytest.raises(pytest.UsageError):
        parity_vector.regenerate()
