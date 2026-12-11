"""Count and list the reads a function makes through :class:`~swcraft_tools.model_view.ModelView`.

:func:`count_view_reads` counts the reader calls a view makes, :func:`count_view_reads_by_root` counts them per
root; :func:`view_members_read` lists the view members a module's source reads.
"""

from __future__ import annotations

import ast
import os
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest
from io_seam import VIEW_MEMBERS
from swcraft_tools import model_view

#: The readers the view looks up on :mod:`swcraft_tools.model_view`, by name.
VIEW_READERS = tuple(sorted(name for name in vars(model_view) if name.startswith("read_")))


def _wrap_readers(monkeypatch: pytest.MonkeyPatch, record: Callable[[str, str], None]) -> None:
    """Wrap every layer reader the view calls so that each call is recorded as ``(root, reader)`` and still reads."""
    for name in VIEW_READERS:
        real = getattr(model_view, name)

        def counted(
            root: str | os.PathLike[str],
            *args: object,
            _name: str = name,
            _real: Callable[..., object] = real,
            **kwargs: object,
        ) -> object:
            record(os.fspath(root), _name)
            return _real(root, *args, **kwargs)

        monkeypatch.setattr(model_view, name, counted)


def count_view_reads(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Count the layer reader calls the view makes, keyed by reader name; the readers still read.

    What this does not count: the view's other disk reads, through ``scan_layer``, ``declared_identity`` and
    ``stored_storage_names`` (``layer_present``, ``stored_paths``, ``declared_identity``, ``storage_names``),
    ``find_element_file`` (``stored_path_of``) and ``Path.read_text`` (``stored_text``).
    """
    calls: Counter[str] = Counter()
    _wrap_readers(monkeypatch, lambda _root, name: calls.update((name,)))
    return calls


def count_view_reads_by_root(monkeypatch: pytest.MonkeyPatch) -> dict[str, Counter[str]]:
    """Count as :func:`count_view_reads` does, per ``os.fspath(root)``; a root is entered on its first read."""
    calls: dict[str, Counter[str]] = {}
    _wrap_readers(monkeypatch, lambda root, name: calls.setdefault(root, Counter()).update((name,)))
    return calls


def view_members_read(source: Path) -> set[str]:
    """Return the view members *source* reads, as ``view.<member>`` or ``as_view(…).<member>``.

    What this does not reach: a view bound to another name than ``view``, and a member reached by ``getattr``.
    """
    tree = ast.parse(source.read_text(encoding="utf-8"))
    members: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or node.attr not in VIEW_MEMBERS:
            continue
        value = node.value
        on_a_view = (isinstance(value, ast.Name) and value.id == "view") or (
            isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "as_view"
        )
        if on_a_view:
            members.add(node.attr)
    return members
