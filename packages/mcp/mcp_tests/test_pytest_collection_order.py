"""The installed pytest keeps a nested conftest's fixtures whatever order test files are named in.

This suite's ``mcp_tests/functional/conftest.py`` serves its fixtures to ``mcp_tests/functional/`` alone. Named by
path as ``functional/a.py mcp_tests/b.py functional/c.py``, pytest 9.1 re-collected ``mcp_tests/`` for the
top-level file and built a second ``functional`` package node, which never received the conftest's
fixtures, so every test of the third file failed at setup (pytest #14635). The tree here has that
shape and nothing else, so the check reads no specimen and starts no server.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

TREE = {
    "pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["mcp_tests"]\n',
    "mcp_tests/__init__.py": "",
    "mcp_tests/functional/__init__.py": "",
    "mcp_tests/functional/conftest.py": "import pytest\n\n\n@pytest.fixture\ndef nested():\n    return 1\n",
    "mcp_tests/functional/test_first.py": "def test_first(nested):\n    assert nested == 1\n",
    "mcp_tests/test_top.py": "def test_top():\n    pass\n",
    "mcp_tests/functional/test_third.py": "def test_third(nested):\n    assert nested == 1\n",
}

ORDER = ("mcp_tests/functional/test_first.py", "mcp_tests/test_top.py", "mcp_tests/functional/test_third.py")


def test_a_nested_conftest_fixture_survives_a_top_level_file_named_between_two_of_its_files(tmp_path: Path) -> None:
    for relative, text in TREE.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *ORDER],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )

    assert "not found" not in result.stdout, result.stdout
    assert result.returncode == 0, result.stdout + result.stderr
