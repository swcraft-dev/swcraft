"""Regenerate ``vscode_extension/src/fixtures/parity/scripts.json``, the values the scripts share with TypeScript.

Each value is computed from the scripts by import and by a call, never by reading text, except ``returnedTokens``: no
call can enumerate what ``workstation_platform_token`` may return, so that key is read from the function's syntax
tree. ``scripts/tests/test_scripts_parity_vector.py`` loads this module by path and holds the committed file equal to
:func:`expected_vector`. The file is a change detector, never a correctness proof.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import inspect
import json
import sys
import textwrap
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]
VECTOR = REPO_ROOT / "vscode_extension" / "src" / "fixtures" / "parity" / "scripts.json"

#: The names the tests' ``repo_scripts`` loads the two scripts by, so a test process holds one object of each.
ARTIFACT_BASE_MODULE = "artifact_base"
WORKSTATION_INSTALL_MODULE = "swcraft_workstation_install"

#: The ``sysconfig`` platform tags the workstation archive is built for, one per token.
PLATFORM_TAGS = ("win-amd64", "linux-x86_64", "macosx-11.0-arm64")


def _script(name: str, relative: str) -> ModuleType:
    """Import the repository file *relative* by path under *name*, once per interpreter."""
    # A copy of the tests' `repo_scripts.load_repo_script`, which a script cannot import; held to it by
    # `test_script_loaders.py`.
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)  # a half-built module would answer every later call
        raise
    return module


def returned_string_constants(function: Callable[..., object]) -> list[str]:
    """Return, sorted and with repeats kept, every string a ``return`` in ``function`` gives; refuse any other."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
    returned: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Return):
            continue
        if not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            raise ValueError(f"a return of {function.__qualname__} is not a string literal")
        returned.append(node.value.value)
    return sorted(returned)


def expected_vector() -> dict[str, object]:
    """Return every value of the vector, computed from the scripts."""
    base = _script(ARTIFACT_BASE_MODULE, "scripts/artifact_base.py")
    installer = _script(WORKSTATION_INSTALL_MODULE, "scripts/workstation/install.py")
    return {
        "workstation": {
            "platformTokens": {tag: str(base.workstation_platform_token(tag)) for tag in PLATFORM_TAGS},
            "returnedTokens": returned_string_constants(base.workstation_platform_token),
            "cmdReparsedCharacters": installer.CMD_REPARSED_CHARACTERS,
        },
    }


def rendered(vector: dict[str, object]) -> str:
    """Return *vector* as the committed file holds it."""
    return json.dumps(vector, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Rewrite the vector file from the scripts."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.parse_args(argv)
    VECTOR.parent.mkdir(parents=True, exist_ok=True)
    VECTOR.write_text(rendered(expected_vector()), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
