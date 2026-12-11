"""An element's AUTOSAR ``UUID``: the field's form, its name, and the one function that mints a value.

The standard declares ``Identifiable.uuid`` as the attribute ``UUID`` of type ``AR:STRING--SIMPLE`` (a plain
``xsd:string`` restriction), optional, and documents a "should": a globally unique string, prefixed by the type
of identifier, ``DCE`` assumed when the prefix is omitted (``schemas/AUTOSAR_4-2-2.xsd`` and
``schemas/AUTOSAR_4-3-0.xsd``, byte-identical documentation). So:

- :data:`Uuid` admits any non-empty string, a ``DCE:``-prefixed one, a bare one or one holding whitespace, and
  refuses only the empty string, as a name is refused. The characters XML 1.0 cannot carry are
  ``xml_text.py``'s rule, not restated here.
- :func:`uuid_stripped` is a published value without its UUIDs, the form a whole-value member is identified and a
  rename is paired by, so the field never makes two otherwise equal values differ.
- :func:`uuid_identity` is the form two values are compared by wherever uniqueness is judged: one UUID in any of
  the spellings the standard and RFC 4122 read as one.
- :func:`mint_uuid` returns ``str(uuid.uuid4())``: an RFC 4122 version 4 UUID is a DCE-variant UUID, so the bare
  form is what the standard assumes. A value is minted once, for an element or member the product creates; it is
  never recomputed and never derived from a name or a path.

The product's write paths are the only callers of :func:`mint_uuid`: the editing engine, the importers,
``swcraft uuid assign`` and ``renew`` (``cli/uuid_command.py``, which commit what they mint through the engine) and
``swcraft init`` (``cli/init_command.py::cmd_init``, one value, into the root composition it scaffolds). They reach
it as ``element_identity.mint_uuid()``, through this module, so the tests' ``fixed_uuids`` fixture replaces it in
one place.

A LEAF: ``schema.py``, ``editing/``, ``arxml_import/`` and ``component_exchange/`` all import it, so it imports
nothing of ``swcraft_tools``.

What it does **not** decide: which kinds carry the field (the contract's ``field:*.uuid`` declarations), and
uniqueness within a model (``rule:identity.duplicate-uuid``).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field

#: The field's name on every kind that declares it.
UUID_FIELD = "uuid"

#: The field's type: any non-empty string, kept byte for byte.
Uuid = Annotated[str, Field(min_length=1)]


def mint_uuid() -> str:
    """Return a fresh version 4 UUID in its canonical form: 36 lowercase characters, no prefix."""
    return str(uuid.uuid4())


#: RFC 4122's text form in either case, optionally prefixed by ``DCE:``, the namespace the standard assumes when none
#: is given, so ``DCE:x`` and ``x`` name one UUID.
_USABLE_UUID = re.compile(r"(?:DCE:)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.IGNORECASE)


def usable_uuid(value: str | None) -> str | None:
    """Return the 36-character lowercase UUID *value* names, or ``None`` when it is no usable UUID.

    Usable is RFC 4122's ``8-4-4-4-12`` hexadecimal text, either case, optionally prefixed by ``DCE:`` in either
    case; any other value, surrounding whitespace included, is not.
    """
    match = _USABLE_UUID.fullmatch(value) if value else None
    return match.group(1).lower() if match else None


def uuid_identity(value: str) -> str:
    """Return the form two held values are compared by: :func:`usable_uuid`'s, else *value*'s own bytes.

    The standard assumes ``DCE`` when the prefix is omitted, and RFC 4122 reads the hexadecimal digits in either
    case, so ``DCE:1B4E28BA-...`` and ``1b4e28ba-...`` are one UUID; a value of another form is compared exactly.
    """
    return usable_uuid(value) or value


def uuid_stripped(value: Any) -> Any:
    """Return *value*, a JSON-shaped published value, without the ``uuid`` key at any depth; *value* is not changed.

    Every key named ``uuid`` goes, a keyed map's entry included, so the result is for a whole-value identity (an
    event holds no keyed map) and for display; a comparison over a value that may hold one strips the declared
    field alone (``editing.registry.declared_uuid_stripped``).
    """
    if isinstance(value, Mapping):
        return {key: uuid_stripped(item) for key, item in value.items() if key != UUID_FIELD}
    if isinstance(value, list):
        return [uuid_stripped(item) for item in value]
    return value
