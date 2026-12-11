"""The files a mandatory acceptance scans for skips, and what a scan of them reports."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import tools_helpers
from skip_scan import SUPPORT_DIR, acceptance_scan_modules, no_skip_offenders

_TESTS_DIR = Path(__file__).resolve().parent
_HELPER_FILES = [SUPPORT_DIR / f"{name}.py" for name in tools_helpers.HELPER_MODULES]

#: The mandatory acceptances, beside the tools suite's own.
_ACCEPTANCES = (
    _TESTS_DIR / "test_template_acceptance.py",
    _TESTS_DIR.parents[2] / "scripts" / "tests" / "test_archive_specimen_generator.py",
    _TESTS_DIR.parents[2] / "scripts" / "tests" / "test_reproducibility.py",
)

#: The ``support/`` modules the scanned files import that the scan does not read, each with its reason.
_NOT_SCANNED = {
    "xsd_support": "skips on purpose: the licensed-XSD policy",
    "node_support": "skips on purpose: the Node.js precondition",
    "single_read_support": "an autouse fixture and its tripwire; holds no acceptance setup",
    "copilot_guard_support": "the guard hooks' fixtures; holds no acceptance setup",
    "package_patch": "patches a name on every module of a package, failing when none binds it; never skips",
    "scratch_git": "git configuration of a scratch repository; holds no acceptance setup",
    "scale_model": "the scale model's builder; holds no acceptance setup",
    "editing_vector_fixtures": "the editing-protocol vectors' seed table; holds no acceptance setup",
    "engine_model": "the fixture builder: commits through the product's editing engine, imports no pytest, never skips",
    "fixed_uuids": "replaces the product's one mint with a counter; holds no acceptance setup, never skips",
}


def _support_imports(path: Path) -> set[str]:
    """Return the ``support/`` modules *path* imports, at any depth."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return {name for name in names if (SUPPORT_DIR / f"{name}.py").is_file()}


def test_the_list_holds_the_acceptance_its_conftest_the_plugin_and_every_helper_file() -> None:
    scanned = acceptance_scan_modules(Path(__file__))
    expected = {
        Path(__file__).resolve(),
        _TESTS_DIR / "conftest.py",
        SUPPORT_DIR / "tools_plugin.py",
        SUPPORT_DIR / "tools_helpers.py",
        SUPPORT_DIR / "fixture_regeneration.py",
        *_HELPER_FILES,
    }
    assert set(scanned) == expected
    assert all(path.is_file() for path in scanned), [path for path in scanned if not path.is_file()]


def test_every_support_module_the_scanned_files_import_is_scanned_or_named_as_not_scanned() -> None:
    scanned = {path.stem for path in acceptance_scan_modules(Path(__file__)) if path.parent == SUPPORT_DIR}
    importers = [SUPPORT_DIR / "tools_plugin.py", *_HELPER_FILES, *_ACCEPTANCES]
    imported = set().union(*(_support_imports(path) for path in importers))
    assert sorted(imported - scanned - set(_NOT_SCANNED)) == []
    assert sorted(set(_NOT_SCANNED) - imported) == [], "an exemption no scanned file needs any more"


def test_the_conftest_is_the_one_beside_the_acceptance(tmp_path: Path) -> None:
    assert tmp_path / "conftest.py" in acceptance_scan_modules(tmp_path / "test_acceptance.py")


@pytest.mark.parametrize("helper", _HELPER_FILES, ids=lambda path: path.stem)
def test_a_skip_planted_in_a_helper_file_is_reported(tmp_path: Path, helper: Path) -> None:
    planted = tmp_path / helper.name
    text = helper.read_text(encoding="utf-8")
    planted.write_text(text + "\n\ndef _planted():\n    pytest.skip('planted')\n", encoding="utf-8", newline="\n")
    assert no_skip_offenders(helper) == []
    assert [entry.split(" ")[0] for entry in no_skip_offenders(planted)] == ["skip"]


def test_a_skipping_module_outside_the_list_is_not_reached() -> None:
    """The stated limit: a module the helpers import may skip on purpose, and the scan does not read it."""
    xsd_support = SUPPORT_DIR / "xsd_support.py"
    assert no_skip_offenders(xsd_support), "xsd_support no longer skips; the limit needs another witness"
    assert xsd_support not in acceptance_scan_modules(Path(__file__))
