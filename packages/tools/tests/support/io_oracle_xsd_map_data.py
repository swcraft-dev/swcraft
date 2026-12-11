"""The input/output oracle's committed XSD map, read from the JSON the generator writes.

``io_oracle_xsd_map.py`` writes the map and states its convention and limits; never hand-edit the JSON.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

#: The committed map; restated, not imported from the generator, so the reader does not import lxml.
MAP_FILE = Path(__file__).resolve().parent.parent / "fixtures" / "io_oracle" / "xsd-map.json"


def contexts(document: Mapping[str, Any]) -> tuple[dict[tuple[str, str], str], frozenset[tuple[str, str]]]:
    """Return the numeric contexts and the wrapper contexts of a parsed map, keyed by ``(parent tag, tag)``."""
    numeric = {
        (parent, tag): klass for parent, tags in document["numeric_contexts"].items() for tag, klass in tags.items()
    }
    wrappers = frozenset((parent, tag) for parent, tags in document["wrapper_contexts"].items() for tag in tags)
    return numeric, wrappers


_NUMERIC, _WRAPPERS = contexts(json.loads(MAP_FILE.read_text(encoding="utf-8")))

#: ``(parent tag, tag)`` -> the number class of the child's text.
NUMERIC_CONTEXTS: Mapping[tuple[str, str], str] = _NUMERIC

#: Every ``(parent tag, tag)`` whose child is a role or type wrapper (an anonymous element-only type).
WRAPPER_CONTEXTS: frozenset[tuple[str, str]] = _WRAPPERS
