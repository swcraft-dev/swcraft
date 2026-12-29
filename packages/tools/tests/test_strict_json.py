"""The strict JSON reader: each refusal by its pointer and sentence, raised as the caller's error class."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError
from swcraft_tools.requirement_links import StoreFileError, parse_approvals
from swcraft_tools.strict_json import StrictJsonError, load_object, pointer, validation_refusal
from swcraft_tools.trace_address import TraceExperimentError


class _Part(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    name: str
    count: int


class _Document(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    parts: list[_Part]


class _CallersError(StrictJsonError):
    pass


def _refusal(data: bytes) -> StrictJsonError:
    with pytest.raises(StrictJsonError) as caught:
        load_object(data, "x.json")
    return caught.value


@pytest.mark.parametrize(
    ("data", "where", "sentence"),
    [
        (b"\xff{}", "", "is not UTF-8 text (byte 0)"),
        (b"{", "", "is not JSON: Expecting property name enclosed in double quotes (line 1, column 2)"),
        (b'{"a": NaN}', "", "is not JSON: NaN is not a JSON value"),
        (b'{"a": -Infinity}', "", "is not JSON: -Infinity is not a JSON value"),
        (b"[1]", "", "must be a JSON object"),
        (b'{"a": [{"b": 1, "b": 2}]}', "/a/0/b", "the key appears twice in one object"),
        (b'{"a/b~": {"c": 1, "c": 1}}', "/a~1b~0/c", "the key appears twice in one object"),
    ],
)
def test_each_refusal_names_its_pointer_and_sentence(data: bytes, where: str, sentence: str) -> None:
    refusal = _refusal(data)
    assert (refusal.file, refusal.pointer, refusal.sentence) == ("x.json", where, sentence)
    assert str(refusal) == f"x.json: {where or '(top level)'}: {sentence}"


def test_an_object_is_read_as_plain_values_with_every_integer_exact() -> None:
    wide = 10**5000 - 1
    document = load_object(('{"a": [{"b": ' + "9" * 5000 + '}], "c": -1}').encode(), "x.json")
    assert document == {"a": [{"b": wide}], "c": -1}
    assert type(document) is dict and type(document["a"][0]) is dict


def test_the_refusal_is_the_callers_class() -> None:
    with pytest.raises(_CallersError):
        load_object(b"[]", "x.json", _CallersError)


def test_a_validation_error_is_refused_at_its_key_path_in_json_words() -> None:
    document = load_object(b'{"parts": [{"name": "n", "count": 1}, {"name": 2, "count": 1, "more": 0}]}', "x.json")
    with pytest.raises(ValidationError) as caught:
        _Document.model_validate(document)
    refusal = validation_refusal("x.json", caught.value, document, _CallersError)
    assert isinstance(refusal, _CallersError)
    assert (refusal.pointer, refusal.sentence) == ("/parts/1/name", "must be a string")


def test_a_pointer_escapes_tilde_and_slash() -> None:
    assert pointer("a/b", "~c", 0) == "/a~1b/~0c/0"
    assert pointer() == ""


def test_a_store_refusal_is_a_strict_json_refusal_of_the_trace_error_family() -> None:
    assert issubclass(StoreFileError, StrictJsonError)
    assert issubclass(StrictJsonError, TraceExperimentError)
    with pytest.raises(StoreFileError) as caught:
        parse_approvals(b'{"formatVersion": 1, "formatVersion": 1}', "x.approvals.json")
    assert (caught.value.pointer, caught.value.sentence) == ("/formatVersion", "the key appears twice in one object")
