"""A strict reader of a JSON file: strict UTF-8, no repeated key, no non-finite constant, every refusal by its pointer.

:func:`load_object` reads one file's bytes into a plain ``dict``; :func:`validation_refusal` turns the first error of
a Pydantic validation of that ``dict`` into a refusal at its key path in the file. A refusal is a
:class:`StrictJsonError`, or the subclass of it the caller names, carrying the file as the caller named it, an
RFC 6901 pointer and one sentence.

It imports neither ``writer``, ``editing``, ``allocation`` nor ``scipy``.

**What it does not reach:** a rule that compares one object with another (an id in two entries); that is the
caller's, after the validation.
"""

from __future__ import annotations

import json
from typing import Any, NoReturn

from pydantic import ValidationError

from swcraft_tools.trace_address import DIGITS_PER_STEP, TraceExperimentError


class StrictJsonError(TraceExperimentError):
    """One refusal of a JSON file: the file as named, the RFC 6901 pointer, and why.

    The file is named as the caller gave it, never by a resolved location.
    """

    def __init__(self, file: str, pointer: str, sentence: str) -> None:
        self.file = file
        self.pointer = pointer
        self.sentence = sentence
        super().__init__(f"{file}: {pointer or '(top level)'}: {sentence}")


def pointer(*segments: object) -> str:
    """Return an RFC 6901 JSON pointer to ``segments`` (``~`` and ``/`` escaped)."""
    return "".join("/" + str(segment).replace("~", "~0").replace("/", "~1") for segment in segments)


class _Object(dict[str, Any]):
    """A parsed JSON object that remembers the first key it saw twice (``json`` keeps the last silently)."""

    duplicate: str | None = None


def _object_pairs(pairs: list[tuple[str, Any]]) -> _Object:
    built = _Object()
    for key, value in pairs:
        if key in built and built.duplicate is None:
            built.duplicate = key
        built[key] = value
    return built


def _repeated_key(value: object, *segments: object) -> str | None:
    """Return the pointer of the first repeated key, depth first in file order, or ``None``."""
    if isinstance(value, _Object):
        if value.duplicate is not None:
            return pointer(*segments, value.duplicate)
        children: Any = value.items()
    elif isinstance(value, list):
        children = enumerate(value)
    else:
        return None
    for key, child in children:
        found = _repeated_key(child, *segments, key)
        if found is not None:
            return found
    return None


def _plain(value: object) -> Any:
    """Return *value* with every :class:`_Object` turned into a plain ``dict``, so no copy sees the subclass."""
    if isinstance(value, dict):
        return {key: _plain(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_plain(child) for child in value]
    return value


def _integer(text: str) -> int:
    """Return a JSON integer at any width: converted in chunks, so ``int()``'s digit limit never applies."""
    sign, digits = (-1, text[1:]) if text.startswith("-") else (1, text)
    value = 0
    for start in range(0, len(digits), DIGITS_PER_STEP):
        chunk = digits[start : start + DIGITS_PER_STEP]
        value = value * 10 ** len(chunk) + int(chunk)
    return sign * value


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not a JSON value")


def load_object(data: bytes, file: str, error: type[StrictJsonError] = StrictJsonError) -> dict[str, Any]:
    """Return the JSON object *data* holds, as plain ``dict`` and ``list`` values, or raise *error*.

    Refused at the top level: bytes that are not UTF-8, text that is not JSON (``NaN`` and the infinities
    included) and a value that is not an object; and a key repeated in one object, at its pointer. An integer is
    read at any width.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise error(file, "", f"is not UTF-8 text (byte {exc.start})") from None
    try:
        parsed = json.loads(text, object_pairs_hook=_object_pairs, parse_int=_integer, parse_constant=_refuse_constant)
    except json.JSONDecodeError as exc:
        raise error(file, "", f"is not JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})") from None
    except ValueError as exc:
        raise error(file, "", f"is not JSON: {exc}") from None
    repeated = _repeated_key(parsed)
    if repeated is not None:
        raise error(file, repeated, "the key appears twice in one object")
    document = _plain(parsed)
    if not isinstance(document, dict):
        raise error(file, "", "must be a JSON object")
    return document


#: Pydantic's type errors in JSON's words.
_JSON_TYPE_SENTENCES = {
    "model_type": "must be a JSON object",
    "dict_type": "must be a JSON object",
    "list_type": "must be a JSON array",
    "string_type": "must be a string",
    "int_type": "must be an integer",
    "bool_type": "must be true or false",
    "missing": "is required",
    "extra_forbidden": "is not a key of the format",
}


def _file_loc(data: object, loc: tuple[int | str, ...]) -> list[int | str]:
    """Return *loc* as the file's key path: a segment the data does not hold is a union branch Pydantic inserted.

    Walking the parsed document keeps each segment it can follow and drops the others, but always keeps the last
    one, which may name a key that is missing.
    """
    path: list[int | str] = []
    for position, segment in enumerate(loc):
        if isinstance(data, dict) and isinstance(segment, str) and segment in data:
            data = data[segment]
        elif isinstance(data, list) and isinstance(segment, int) and 0 <= segment < len(data):
            data = data[segment]
        elif position != len(loc) - 1:
            continue
        path.append(segment)
    return path


def validation_refusal(
    file: str, exc: ValidationError, data: object, error: type[StrictJsonError] = StrictJsonError
) -> StrictJsonError:
    """Return the first Pydantic error of validating *data* as an *error* refusal at its key path in the file."""
    first = exc.errors(include_url=False)[0]
    if first["type"] == "value_error":
        sentence = str(first["ctx"]["error"])
    else:
        sentence = _JSON_TYPE_SENTENCES.get(first["type"], first["msg"])
    return error(file, pointer(*_file_loc(data, first["loc"])), sentence)
