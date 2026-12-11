"""``package_patch.patch_everywhere`` sets a name on every module of a package that binds it, and nowhere else."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import package_patch
import pytest

_FILES = {
    "__init__.py": "from .owner import shared\n",
    "owner.py": "def shared():\n    return 'real'\n\n\ndef other():\n    return 'real'\n",
    "reader.py": "from .owner import shared\n",
    "bystander.py": "VALUE = 1\n",
    "clash.py": "def other():\n    return 'unrelated'\n",
    "inner/__init__.py": "",
    "inner/deep.py": "from ..owner import shared\n",
}


@pytest.fixture
def planted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """A package ``planted_pkg`` under *tmp_path*: a facade, four modules and a subpackage."""
    for relative, text in _FILES.items():
        path = tmp_path / "planted_pkg" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in [name for name in sys.modules if name.split(".")[0] == "planted_pkg"]:
        monkeypatch.delitem(sys.modules, name)
    package = importlib.import_module("planted_pkg")
    importlib.import_module("planted_pkg.inner.deep")
    yield package
    for name in [name for name in sys.modules if name.split(".")[0] == "planted_pkg"]:
        del sys.modules[name]


def _stand_in() -> str:
    return "stand-in"


def test_the_facade_comes_first_then_the_modules_in_name_order(planted: ModuleType) -> None:
    names = [module.__name__ for module in package_patch.package_modules(planted)]
    assert names == [f"planted_pkg{suffix}" for suffix in ("", ".bystander", ".clash", ".inner", ".owner", ".reader")]
    assert package_patch.package_modules("planted_pkg") == package_patch.package_modules(planted)


def test_every_binding_module_is_patched_and_no_other(planted: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, reader, bystander = (
        importlib.import_module(f"planted_pkg.{name}") for name in ("owner", "reader", "bystander")
    )
    bound = package_patch.patch_everywhere(monkeypatch, "planted_pkg", "shared", _stand_in)

    assert bound == (planted, owner, reader)
    assert all(module.shared is _stand_in for module in bound)
    assert "shared" not in vars(bystander)


def test_a_subpackage_module_is_not_reached(planted: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    package_patch.patch_everywhere(monkeypatch, planted, "shared", _stand_in)

    assert sys.modules["planted_pkg.inner.deep"].shared is not _stand_in


@pytest.mark.parametrize(
    ("name", "refusal"), [("no_such_name", LookupError), ("other", ValueError)], ids=["bound-nowhere", "two-objects"]
)
def test_a_name_bound_nowhere_or_to_two_objects_is_refused_and_patches_nothing(
    planted: ModuleType, monkeypatch: pytest.MonkeyPatch, name: str, refusal: type[Exception]
) -> None:
    before = {module.__name__: vars(module).get(name) for module in package_patch.package_modules(planted)}
    with pytest.raises(refusal, match=name):
        package_patch.patch_everywhere(monkeypatch, planted, name, _stand_in)
    assert {module.__name__: vars(module).get(name) for module in package_patch.package_modules(planted)} == before
