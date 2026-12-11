"""The member split table the trace leaf's spellings and the extension's are held to."""

from __future__ import annotations

#: ``member -> (id the resolver yields or None, version, suffix)``. The ``id``
#: column is what both Python spellings and the extension's strip agree on: the
#: text before the first ``@``, and nothing for a member holding ``:`` (the
#: element form, which is not a member of the relation). The two other columns
#: are ``parse_link``'s alone. The extension reads the id column through the
#: parity vector (``test_extension_parity_vector.py``).
SPLIT_TABLE: tuple[tuple[str, str | None, int | None, str | None], ...] = (
    ("REQ-12@3", "REQ-12", 3, "3"),
    ("REQ-12", "REQ-12", None, None),
    ("REQ-12@0", "REQ-12", None, "0"),
    ("REQ-12@01", "REQ-12", None, "01"),
    ("REQ-12@x", "REQ-12", None, "x"),
    ("REQ-12@3@4", "REQ-12", None, "3@4"),
    ("REQ-12@", "REQ-12", None, ""),
    ("REQ_EXAMPLE_001@12", "REQ_EXAMPLE_001", 12, "12"),
    ("hardware:Core0", None, None, None),
    ("swc:SpeedCtrlSWC", None, None, None),
    ("connectors:X", None, None, None),
)
