"""The parity vector the extension's tests read: each value a repository script shares with TypeScript.

``vscode_extension/src/fixtures/parity/scripts.json`` holds each value as the scripts compute it, by import
and by a call, never by reading text, except ``returnedTokens``: no call can enumerate what
``workstation_platform_token`` may return, so that key is read from the function's syntax tree. The
extension's ``pythonParity.test.ts`` holds its own constants and functions to the file by behaviour. The
test here holds the committed file equal to ``scripts/scripts_parity_vector.py``'s ``expected_vector``.

The file is a **change detector, never a correctness proof**: it shows both languages agree on the values it
holds, not that either is right. Regenerate it deliberately, after reading the difference, with
``.venv/bin/python scripts/scripts_parity_vector.py``.
"""

from __future__ import annotations

import repo_scripts
from repo_scripts import scripts_parity_vector_module

_PARITY = scripts_parity_vector_module()


def test_the_committed_vector_is_what_the_scripts_compute() -> None:
    vector = _PARITY.VECTOR
    assert vector.read_text(encoding="utf-8") == _PARITY.rendered(_PARITY.expected_vector()), (
        f"{vector.name} differs from what the scripts compute: read the difference, then regenerate it "
        "deliberately with scripts/scripts_parity_vector.py"
    )


def test_the_scripts_are_loaded_under_the_tests_names() -> None:
    """One module object per script: the vector loads each under the name the tests' loader uses."""
    assert _PARITY.ARTIFACT_BASE_MODULE == repo_scripts.ARTIFACT_BASE_MODULE
    assert _PARITY.WORKSTATION_INSTALL_MODULE == repo_scripts.WORKSTATION_INSTALL_MODULE
