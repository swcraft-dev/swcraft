"""Patch a module-level name of a package where it is looked up: on every module that binds it.

A function looks a global up in its own module's namespace, so a patch on a package's facade, or on one
of its modules alone, leaves every other module's lookup real.

What this does not reach: a module of a subpackage (the walk is one level deep); a module outside the
package that bound the name by its own ``from`` import; a value captured at import time, in a table, a
default argument, a closure or a ``functools.partial``; and a name bound by an import inside a function
body. Patch the capturing module or the table entry for those.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterable
from types import ModuleType
from typing import Any

import pytest


def package_modules(package: ModuleType | str) -> tuple[ModuleType, ...]:
    """Return the facade of *package* and every module of it, in that order, the modules in name order."""
    facade = importlib.import_module(package) if isinstance(package, str) else package
    return (
        facade,
        *(importlib.import_module(f"{facade.__name__}.{info.name}") for info in pkgutil.iter_modules(facade.__path__)),
    )


def binding_modules(package: ModuleType | str, name: str) -> tuple[ModuleType, ...]:
    """Return every module of *package* whose namespace binds *name*, the facade included."""
    return tuple(module for module in package_modules(package) if name in vars(module))


def patch_modules(
    monkeypatch: pytest.MonkeyPatch, modules: Iterable[ModuleType], name: str, value: Any
) -> tuple[ModuleType, ...]:
    """Set *name* to *value* on every module of *modules* whose namespace binds it, and return those modules.

    A patch that would reach nothing is an error, never a silent no-op, and an unrelated name spelled the
    same is never patched with it.

    Raises:
        LookupError: no module of *modules* binds *name*.
        ValueError: two of them bind *name* to different objects.
    """
    candidates = tuple(modules)
    bound = tuple(module for module in candidates if name in vars(module))
    if not bound:
        raise LookupError(f"no module of {[m.__name__ for m in candidates]} binds {name}")
    distinct = {id(vars(module)[name]) for module in bound}
    if len(distinct) != 1:
        raise ValueError(f"{name} names {len(distinct)} different objects in {[m.__name__ for m in bound]}")
    for module in bound:
        monkeypatch.setattr(module, name, value)
    return bound


def patch_everywhere(
    monkeypatch: pytest.MonkeyPatch, package: ModuleType | str, name: str, value: Any
) -> tuple[ModuleType, ...]:
    """Set *name* to *value* on every module of *package* that binds it, and return those modules.

    *package* is the package's facade module or its dotted name; the refusals are :func:`patch_modules`'s.
    """
    return patch_modules(monkeypatch, package_modules(package), name, value)
