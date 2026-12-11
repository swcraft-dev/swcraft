"""The ``swcraft list --format json`` wire format, as ``format_listing_json`` renders it.

The extension's ``parseListJson`` reads this document. The two declarations are held together by
the parity vector ``test_extension_parity_vector.py`` writes, which the extension's
``pythonParity.test.ts`` parses with the real parser; this module holds the document's own shape.

**What this module does not reach**: ``--format text``, and the extension's side, which is
``pythonParity.test.ts``'s.
"""

from __future__ import annotations

import json

from swcraft_tools.listing import LISTING_SCHEMA_VERSION, LayerListing, format_listing_json


def test_the_python_document_is_what_the_extension_shape_expects() -> None:
    """Each layer entry is an object with an element array, the shape ``parseListJson`` requires."""
    document = json.loads(
        format_listing_json(
            {
                "swc": LayerListing(identity_field="name", identities=("A", "B")),
                "requirements": LayerListing(identity_field="id", identities=()),
            }
        )
    )
    assert document["schemaVersion"] == LISTING_SCHEMA_VERSION
    assert list(document["layers"]) == ["swc", "requirements"], "the layer order is the document's own"
    assert document["layers"]["swc"]["elements"] == ["A", "B"]
    assert document["layers"]["requirements"]["elements"] == [], "an empty layer keeps its key"
