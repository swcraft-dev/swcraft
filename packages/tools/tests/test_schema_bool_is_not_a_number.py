"""A ``bool`` is refused wherever the model holds a number; a numeric string and an integral float still coerce.

The schema walk below is the test's own: it classifies every annotation of every model element and fails on a
shape it does not know, so a new field reaches these tests by its type alone.
"""

from __future__ import annotations

import inspect
import shutil
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import pytest
from engine_model import commit, create, read, stored_path, update
from engine_refusal import refused
from pydantic import ValidationError
from swcraft_tools import reader, schema
from swcraft_tools.model_state import ElementParseError

REPO_ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_PROJECT = REPO_ROOT / "examples" / "basic"

#: Every model element class of the schema.
MODELS: tuple[type[schema.ModelElement], ...] = tuple(
    model
    for _, model in sorted(vars(schema).items())
    if inspect.isclass(model) and issubclass(model, schema.ModelElement) and model is not schema.ModelElement
)


def _members(annotation: Any) -> tuple[Any, ...]:
    if get_origin(annotation) is Annotated:
        # A constrained type is its base type for where a number may sit.
        return _members(get_args(annotation)[0])
    if isinstance(annotation, types.UnionType) or get_origin(annotation) is Union:
        return tuple(member for arg in get_args(annotation) for member in _members(arg))
    return (annotation,)


def _samples(annotation: Any) -> Iterator[tuple[str, Any, tuple[str | int, ...]]]:
    """Yield ``(number type, value, place)`` for each number place of *annotation*, *value* putting ``True`` there.

    The number type is ``int``, ``float`` or ``int | float``; *place* is where ``True`` sits inside *value*.

    Raises:
        AssertionError: an annotation shape this walk does not classify.
    """
    members = _members(annotation)
    if any(member in (int, float) for member in members) and bool not in members:
        yield " | ".join(member.__name__ for member in (int, float) if member in members), True, ()
    for member in members:
        origin = get_origin(member)
        if origin is list:
            yield from ((kind, [value], (0, *place)) for kind, value, place in _samples(get_args(member)[0]))
        elif origin is dict:
            assert get_args(member)[0] is str, f"a map keyed by {get_args(member)[0]!r}"
            yield from ((kind, {"k": value}, ("k", *place)) for kind, value, place in _samples(get_args(member)[1]))
        elif origin is Literal:
            assert all(isinstance(item, str) for item in get_args(member)), f"a non-text literal {member!r}"
        elif member is schema.InitValue or member is schema.FieldValue:
            pass  # admits `true` as itself
        else:
            known = (str, int, float, bool, type(None))
            assert member in known or (inspect.isclass(member) and issubclass(member, schema.ModelElement)), (
                f"an annotation shape the walk does not classify: {member!r}"
            )


#: ``(model, input key, number type, value with True in its number place, its location in the model)`` for every
#: number place of the schema.
NUMBER_PLACES: tuple[tuple[type[schema.ModelElement], str, str, Any, tuple[str | int, ...]], ...] = tuple(
    (model, field.alias or name, kind, value, (field.alias or name, *place))
    for model in MODELS
    for name, field in model.model_fields.items()
    for kind, value, place in _samples(field.annotation)
)

#: The integer places, by ``(model name, input key)``.
INTEGER_FIELDS = frozenset((model.__name__, key) for model, key, kind, _, _ in NUMBER_PLACES if kind == "int")

#: The refusal a bool in a number place is reported with.
REFUSAL = "Value error, true or false is not a number"


def _with_false(value: Any) -> Any:
    if value is True:
        return False
    if isinstance(value, list):
        return [_with_false(item) for item in value]
    return {key: _with_false(item) for key, item in value.items()}


@pytest.mark.parametrize(
    ("model", "key", "value", "location"),
    [
        pytest.param(model, key, sample, location, id=f"{model.__name__}.{key}-{flag}")
        for model, key, _, value, location in NUMBER_PLACES
        for flag, sample in (("true", value), ("false", _with_false(value)))
    ],
)
def test_every_number_place_refuses_a_bool_at_its_own_location(
    model: type[schema.ModelElement], key: str, value: Any, location: tuple[str | int, ...]
) -> None:
    with pytest.raises(ValidationError) as raised:
        model.model_validate({key: value})

    (error,) = raised.value.errors()
    assert (error["type"], error["loc"], error["msg"]) == ("value_error", location, REFUSAL)


def test_every_bool_of_an_element_is_reported_at_once() -> None:
    data = {"name": "C", "type": "application", "memory": {"RAM0": True, "RAM1": 4, "ROM0": False}}

    with pytest.raises(ValidationError) as raised:
        schema.SWComponent.model_validate(data)

    assert [(error["loc"], error["msg"]) for error in raised.value.errors()] == [
        (("memory", "RAM0"), REFUSAL),
        (("memory", "ROM0"), REFUSAL),
    ]


def test_a_bool_in_a_nested_element_keeps_its_list_indexes() -> None:
    port = {"name": "rIn", "direction": "require", "interface": "I", "com_specs": [{"data_element": "v"}]}
    port["com_specs"].append({"data_element": "w", "queue_length": True})

    with pytest.raises(ValidationError) as raised:
        schema.SWComponent.model_validate({"name": "C", "type": "application", "ports": [port]})

    assert [(error["loc"], error["msg"]) for error in raised.value.errors()] == [
        (("ports", 0, "com_specs", 1, "queue_length"), REFUSAL)
    ]


def test_the_walk_reaches_the_known_integer_fields_and_the_number_types_both() -> None:
    assert {("Task", "priority"), ("Memory", "size"), ("Core", "hw_id"), ("SWComponent", "memory")} <= INTEGER_FIELDS
    assert {kind for _, _, kind, _, _ in NUMBER_PLACES} == {"int", "float", "int | float"}


def _bool_places() -> Iterator[tuple[type[schema.ModelElement], str]]:
    for model in MODELS:
        for name, field in model.model_fields.items():
            if bool in _members(field.annotation) or schema.InitValue in _members(field.annotation):
                yield model, field.alias or name


@pytest.mark.parametrize(("model", "key"), [pytest.param(m, k, id=f"{m.__name__}.{k}") for m, k in _bool_places()])
def test_a_field_whose_type_admits_a_bool_keeps_it(model: type[schema.ModelElement], key: str) -> None:
    try:
        model.model_validate({key: True})
    except ValidationError as error:
        assert all(key not in item["loc"] and item["loc"] for item in error.errors()), error.errors()


def test_a_numeric_string_and_an_integral_float_still_coerce() -> None:
    task = {"name": "T", "period": "0.01", "partition": "P"}

    assert schema.Task.model_validate({**task, "priority": "5"}).priority == 5
    assert schema.Task.model_validate({**task, "priority": 5.0}).priority == 5
    component = schema.SWComponent.model_validate({"name": "C", "type": "application", "memory": {"RAM0": 1024.0}})
    assert component.memory == {"RAM0": 1024}


# ---------------------------------------------------------------------------
# The live write path: the editing engine
# ---------------------------------------------------------------------------

_FLAG = object()


def _flagged(value: Any, replacement: Any) -> Any:
    if value is _FLAG:
        return replacement
    if isinstance(value, (list, tuple)):
        return [_flagged(item, replacement) for item in value]
    if isinstance(value, dict):
        return {key: _flagged(item, replacement) for key, item in value.items()}
    return value


#: The change set of each integer field, ``_FLAG`` where the bool goes, keyed as :data:`INTEGER_FIELDS`. Each commits
#: when a whole number stands in its place (:func:`test_each_engine_case_commits_with_a_whole_number`).
ENGINE_CASES: dict[tuple[str, str], tuple[dict[str, Any], ...]] = {
    ("Task", "priority"): (update("tasks", "Task_10ms", [{"field": "priority"}], _FLAG),),
    ("Memory", "size"): (update("hardware", "RAM0", [{"field": "size"}], _FLAG),),
    ("Core", "hw_id"): (update("hardware", "CORE0", [{"field": "hw_id"}], _FLAG),),
    ("SWComponent", "memory"): (update("swc", "ExampleConsumerSWC", [{"field": "memory"}, {"key": "RAM0"}], _FLAG),),
    ("Requirement", "version"): (update("requirements", "REQ_EXAMPLE_001", [{"field": "version"}], _FLAG),),
    ("BaseDataType", "size"): (update("base_types", "int8_base", [{"field": "size"}], _FLAG),),
    ("ArrayDataType", "length"): (
        create("application_types", "U", {"name": "U", "kind": "application_type"}),
        create("application_types", "A", {"name": "A", "kind": "array", "element_type": "U", "length": _FLAG}),
    ),
    ("EnumLiteral", "value"): (
        create("application_types", "E", {"name": "E", "kind": "enum", "literals": [{"name": "L", "value": _FLAG}]}),
    ),
    ("ImplementationArrayDataType", "length"): (
        create(
            "implementation_types",
            "IA",
            {
                "name": "IA",
                "kind": "implementation_array",
                "element_type": "uint8",
                "length": _FLAG,
                "element_name": "e",
            },
        ),
    ),
    ("TableEntry", "value"): (
        create("compu_methods", "TT", {"name": "TT", "kind": "texttable", "entries": [{"name": "L", "value": _FLAG}]}),
    ),
    ("DataConstr", "level"): (create("data_constraints", "DC", {"name": "DC", "level": _FLAG}),),
    ("PortComSpec", "queue_length"): (
        create(
            "interfaces",
            "IQueued",
            {
                "name": "IQueued",
                "kind": "sender_receiver",
                "data_elements": [{"name": "value", "implementation_type": "uint8", "sw_impl_policy": "queued"}],
            },
        ),
        create(
            "swc",
            "Q",
            {
                "name": "Q",
                "group": "example",
                "type": "application",
                "memory": {"RAM0": 0},
                "handle_termination_and_restart": "no_support",
                "ports": [
                    {
                        "name": "rIn",
                        "direction": "require",
                        "interface": "IQueued",
                        "com_specs": [{"data_element": "value", "queue_length": _FLAG}],
                    }
                ],
            },
        ),
    ),
}

#: A whole number every integer field of :data:`ENGINE_CASES` admits (``RAM0`` must hold the example's budget).
_WHOLE = 8192


@pytest.fixture
def project(tmp_path: Path) -> Path:
    target = tmp_path / "project"
    shutil.copytree(EXAMPLE_PROJECT, target, ignore=shutil.ignore_patterns("dist", "views", "__pycache__"))
    return target


def test_every_integer_field_has_an_engine_case() -> None:
    assert set(ENGINE_CASES) == INTEGER_FIELDS


@pytest.mark.parametrize("field", sorted(ENGINE_CASES), ids=lambda field: ".".join(field))
def test_each_engine_case_commits_with_a_whole_number(project: Path, field: tuple[str, str]) -> None:
    commit(project, *_flagged(ENGINE_CASES[field], _WHOLE))


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("field", sorted(ENGINE_CASES), ids=lambda field: ".".join(field))
def test_the_engine_refuses_a_bool_in_every_integer_field(project: Path, field: tuple[str, str], flag: bool) -> None:
    response = refused(project, *_flagged(ENGINE_CASES[field], flag))

    located = f"{field[1]}.RAM0" if field == ("SWComponent", "memory") else field[1]
    assert response["error"] == "schema-violation"
    assert response["message"].endswith(f".{located}: {REFUSAL}")


#: ``(layer, element, its placement, the field path, the line its whole number is written on)`` per coerced field.
_COERCED: dict[str, tuple[str, str, dict[str, str], list[dict[str, str]], str]] = {
    "task.priority": ("tasks", "Task_10ms", {}, [{"field": "priority"}], "priority: 8192"),
    "memory.size": ("hardware", "RAM0", {}, [{"field": "size"}], "size: 8192"),
    "core.hw_id": ("hardware", "CORE0", {}, [{"field": "hw_id"}], "hw_id: 8192"),
    "swc.memory": (
        "swc",
        "ExampleConsumerSWC",
        {"group": "example"},
        [{"field": "memory"}, {"key": "RAM0"}],
        "RAM0: 8192",
    ),
}


@pytest.mark.parametrize("given", ["8192", 8192.0], ids=["numeric-string", "integral-float"])
@pytest.mark.parametrize("field", sorted(_COERCED))
def test_the_engine_still_coerces_a_numeric_string_and_an_integral_float(project: Path, field: str, given: Any) -> None:
    layer, element, placement, path, line = _COERCED[field]

    commit(project, update(layer, element, path, given))

    value = read(project, layer, element)
    for step in path:
        value = value[step.get("field", step.get("key"))]
    assert type(value) is int and value == _WHOLE
    written = stored_path(project, layer, element, **placement).read_text(encoding="utf-8").splitlines()
    assert line in [text.strip() for text in written]


# ---------------------------------------------------------------------------
# Loading a model file
# ---------------------------------------------------------------------------


def test_a_model_file_with_true_in_an_integer_field_does_not_load(project: Path) -> None:
    task_file = stored_path(project, "tasks", "Task_10ms")
    text = task_file.read_text(encoding="utf-8")
    task_file.write_text(text.replace("priority: 5", "priority: true"), encoding="utf-8", newline="\n")

    with pytest.raises(ElementParseError) as refused:
        reader.read_tasks(str(project / "model"))

    message = str(refused.value)
    assert "tasks/Task_10ms.yaml" in message
    assert message.endswith(f": priority: {REFUSAL}")
    assert str(project) not in message
