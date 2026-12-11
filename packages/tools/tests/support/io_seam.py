"""Find the storage reads a module's source makes outside :class:`~swcraft_tools.model_view.ModelView`.

:func:`storage_reads` reports every call or import of a forbidden name, and every call of a path or ``os``
function that reads, probes or lists the disk. The caller names the forbidden set; :data:`READER_FUNCTIONS`,
:data:`STORAGE_LOADERS` and :data:`PATH_METHODS` are the shared parts of it.

A name a ``from ... import`` binds to a forbidden function, under its own name or an ``as`` alias, is
resolved: its call is reported under the function's own name.

What it does not reach: I/O behind a function whose name is not forbidden, a path method recognised by its
name alone on any receiver, a name reached by a string (``getattr(reader, "read_tasks")``), a forbidden
function rebound by an assignment (``layer = read_tasks``), and a module bound by a plain ``import`` and
called by an attribute not on the lists.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import ModuleType

from swcraft_tools import data_description, model_state, reader
from swcraft_tools.model_view import ModelView


def module_functions(module: ModuleType, *, prefixes: tuple[str, ...] = ("",)) -> frozenset[str]:
    """Return the names of the public top-level functions *module* defines that start with one of *prefixes*.

    Read from the module's source, so a name it merely imports is not counted.
    """
    tree = ast.parse(Path(module.__file__ or "").read_text(encoding="utf-8"))
    return frozenset(
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_") and node.name.startswith(prefixes)
    )


#: Every layer reader ``reader.py`` defines.
READER_FUNCTIONS: frozenset[str] = module_functions(reader, prefixes=("read_", "find_"))

#: Every public function of the storage modules ``model_state`` and ``data_description``, and ``open``.
STORAGE_LOADERS: frozenset[str] = module_functions(model_state) | module_functions(data_description) | {"open"}

#: Path methods and ``os``/``os.path`` functions that read, probe or list the disk, recognised by name
#: on any receiver.
PATH_METHODS: frozenset[str] = frozenset(
    {
        "read_text",
        "read_bytes",
        "open",
        "exists",
        "glob",
        "rglob",
        "iterdir",
        "stat",
        "lstat",
        "is_file",
        "is_dir",
        "isfile",
        "isdir",
        "listdir",
        "scandir",
        "walk",
    }
)

#: The modules whose disk functions an import may bind by name.
OS_MODULES: frozenset[str] = frozenset({"os", "os.path"})

#: The view's own public methods and properties: a call of one on a view is the edge, not a read.
VIEW_MEMBERS: frozenset[str] = frozenset(name for name in vars(ModelView) if not name.startswith("_"))


def storage_reads(source: str, *, label: str, forbidden: frozenset[str], function: str | None = None) -> list[str]:
    """Return every forbidden call or import in *source*, as ``label:line name``.

    A call of a name a ``from ... import`` anywhere in *source* binds to a forbidden function (``read_tasks as
    layer``, or ``exists`` from ``os.path``) is reported as a call of the function's own name.

    A call of a forbidden name that is a view member passes on any receiver but a module the source
    imports, reached directly or through an attribute chain (``model_state.declared_identity(...)`` and
    ``swcraft_tools.model_state.declared_identity(...)`` are refused, ``view.declared_identity(...)`` is not).
    With *function*, only the calls inside that one top-level function are returned; the module's imports
    still tell a module from a view.

    Raises:
        ValueError: *function* is not defined exactly once at the top level of *source*.
    """
    tree = ast.parse(source)
    scope: ast.AST = tree
    if function is not None:
        defined = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function]
        if len(defined) != 1:
            raise ValueError(f"{label} defines {function} {len(defined)} times")
        scope = defined[0]
    imported_modules = {
        alias.asname or alias.name.partition(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None and not node.module.startswith("typing")
        for alias in node.names
    }
    bound = {
        alias.asname or alias.name: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if _forbidden_import(node, alias.name, forbidden)
    }
    found: list[str] = []
    for node in ast.walk(scope):
        if isinstance(node, ast.ImportFrom):
            found.extend(
                f"{label}:{node.lineno} imports {alias.name}"
                for alias in node.names
                if _forbidden_import(node, alias.name, forbidden)
            )
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and (func.id in bound or func.id in forbidden):
                found.append(f"{label}:{node.lineno} calls {bound.get(func.id, func.id)}")
            elif isinstance(func, ast.Attribute) and _reads(func, imported_modules, forbidden):
                found.append(f"{label}:{node.lineno} calls .{func.attr}")
    return found


def _forbidden_import(node: ast.ImportFrom, name: str, forbidden: frozenset[str]) -> bool:
    """Return whether *node* importing *name* binds a forbidden function or an ``os`` disk function."""
    return name in forbidden or (node.module in OS_MODULES and name in PATH_METHODS)


def _reads(func: ast.Attribute, imported_modules: set[str], forbidden: frozenset[str]) -> bool:
    """Return whether the attribute call *func* reads: a disk name, or a forbidden name not the view's own."""
    if func.attr in PATH_METHODS:
        return True
    if func.attr not in forbidden:
        return False
    return _root_name(func.value) in imported_modules or func.attr not in VIEW_MEMBERS


def _root_name(node: ast.expr) -> str | None:
    """Return the name an attribute chain starts from (``a`` for ``a.b.c``), or ``None`` for another start.

    A plain ``import a.b`` binds ``a``, so ``a.b.f(...)`` is a call on that module, not on a view.
    """
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None
