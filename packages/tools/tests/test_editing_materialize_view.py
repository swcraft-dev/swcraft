"""One materialization reads the model once: the guards' view stays equal to the files each write leaves.

``StagedChangeSet.materialize`` hands ``write_element`` one view of the shadow tree for the whole change set. A
write's name guards must still judge the files the earlier writes of the same change set left, in either order of
the two colliding writes, and the view must answer exactly what a fresh read of the shadow tree answers: the same
elements in the same order, a type layer merged by name, after creates, updates and same-named types of two layers.

What this does not reach: a guard that reads storage itself (``stored_path_of``, ``stored_text``), which the view
does not hold; the shadow tree outside one materialization.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import editing_vector_fixtures as fixtures
import pytest
import swcraft_tools.editing.staging as staging_mod
from engine_model import create, send
from swcraft_tools.model_registry import production_registry
from swcraft_tools.model_view import ModelView
from swcraft_tools.writer.write_checks import ReservedNameError


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The vector harness's base model: two interfaces, the value and base types, two components."""
    return fixtures.build_fixture(tmp_path / "project", "read-swc-element")


def _tree_state(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"), key=lambda path: path.as_posix())
        if path.is_file()
    }


def _element(layer: str, value: dict[str, Any]) -> dict[str, Any]:
    return create(layer, value["name"], value)


def _swc(name: str) -> dict[str, Any]:
    return _element(
        "swc",
        {
            "name": name,
            "group": "example",
            "type": "application",
            "description": "x",
            "handle_termination_and_restart": "no_support",
        },
    )


def _sender_receiver(name: str, element: str) -> dict[str, Any]:
    return _element(
        "interfaces",
        {
            "name": name,
            "kind": "sender_receiver",
            "data_elements": [{"name": element, "implementation_type": "float32"}],
        },
    )


_ENUM_MODE = _element("application_types", {"name": "Mode", "kind": "enum", "literals": [{"name": "A", "value": 0}]})
_MODE_COMPU_METHOD = _element("application_types", {"name": "Mode_CompuMethod", "kind": "application_type"})


@pytest.fixture
def guard_errors(monkeypatch: pytest.MonkeyPatch) -> list[BaseException]:
    """Every exception ``write_element`` raises during the test, so a refusal is known to be the guard's."""
    raised: list[BaseException] = []
    original = staging_mod.write_element

    def spied(*args: Any, **kwargs: Any) -> str:
        try:
            return original(*args, **kwargs)
        except Exception as error:
            raised.append(error)
            raise

    monkeypatch.setattr(staging_mod, "write_element", spied)
    return raised


class TestACollisionBetweenTwoWritesOfOneChangeSetIsRefused:
    """The second of two colliding writes is refused by its guard, whichever of the pair is written first."""

    @pytest.mark.parametrize(
        ("operations", "refused"),
        [
            pytest.param([_ENUM_MODE, _MODE_COMPU_METHOD], "Mode_CompuMethod", id="enum-then-compu-method-name"),
            pytest.param([_MODE_COMPU_METHOD, _ENUM_MODE], "Mode", id="compu-method-name-then-enum"),
            pytest.param(
                [_sender_receiver("IA", "B_C"), _sender_receiver("IA_B", "C")], "IA_B", id="init-constant-ia-first"
            ),
            pytest.param(
                [_sender_receiver("IA_B", "C"), _sender_receiver("IA", "B_C")], "IA", id="init-constant-ia-b-first"
            ),
            pytest.param([_swc("Foo"), _swc("Foo_Implementation")], "Foo_Implementation", id="swc-then-implementation"),
            pytest.param([_swc("Foo_Implementation"), _swc("Foo")], "Foo", id="implementation-then-swc"),
        ],
    )
    def test_the_later_write_is_refused_and_nothing_is_written(
        self, project: Path, guard_errors: list[BaseException], operations: list[dict[str, Any]], refused: str
    ) -> None:
        before = _tree_state(project / "model")

        response = send(project, *operations)

        layer = operations[0]["address"]["layer"]
        assert response["error"] == "consistency-violation", response
        assert response["addresses"] == [{"layer": layer, "element": refused}], response
        assert [type(error) for error in guard_errors] == [ReservedNameError]
        assert _tree_state(project / "model") == before

    def test_an_update_written_before_a_create_is_what_the_create_is_judged_on(
        self, project: Path, guard_errors: list[BaseException]
    ) -> None:
        # `IExample` is written before the created `IExample_B` (an existing element precedes a created one in its
        # layer), and only its updated value derives `IExample_B_C_Init`, which `IExample_B`'s `C` derives too.
        before = _tree_state(project / "model")
        new_element = {"name": "B_C", "implementation_type": "float32"}

        response = send(
            project,
            create("interfaces", "IExample", new_element, [{"field": "data_elements"}, {"member": "B_C"}]),
            _sender_receiver("IExample_B", "C"),
        )

        assert response["error"] == "consistency-violation", response
        assert response["addresses"] == [{"layer": "interfaces", "element": "IExample_B"}], response
        assert [type(error) for error in guard_errors] == [ReservedNameError]
        assert _tree_state(project / "model") == before

    def test_without_the_update_the_same_create_commits(self, project: Path) -> None:
        response = send(project, _sender_receiver("IExample_B", "C"))

        assert response["status"] == "committed", response


def _snapshot_of(view: ModelView) -> dict[str, list[Any]]:
    """Every layer *view* answers, each element as its dump, in the order the view gives."""
    return {
        facts.name: [element.model_dump(mode="json") for element in view.elements(facts.name)]
        for facts in production_registry().layers
    }


def _type_order(view: ModelView) -> list[tuple[str, str]]:
    return [(type(each).__name__, each.name) for each in view.data_description.data_types]


class TestTheViewAnswersWhatAFreshReadAnswers:
    """Before each write the view, compared in full, equals a new view over the files the earlier writes left."""

    @pytest.fixture
    def compared(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        """Compare the view handed to ``write_element`` with a fresh read before every write; the targets compared."""
        written: list[str] = []
        original = staging_mod.write_element

        def compared_write(view: ModelView, target: str, *args: Any, **kwargs: Any) -> str:
            # Before the write: what its guards are about to read must be what the files hold.
            fresh = ModelView(view.model_root)
            assert _snapshot_of(view) == _snapshot_of(fresh), target
            assert _type_order(view) == _type_order(fresh), target
            written.append(target)
            return original(view, target, *args, **kwargs)

        monkeypatch.setattr(staging_mod, "write_element", compared_write)
        return written

    def test_creates_updates_and_a_same_named_pair_leave_the_view_equal_to_the_files(
        self, project: Path, compared: list[str]
    ) -> None:
        response = send(
            project,
            # A same-named pair across two type layers, which a read merges by name, beside the existing types.
            _element("application_types", {"name": "Torque", "kind": "application_type"}),
            _element("implementation_types", {"name": "Torque", "kind": "value_type", "base": "float32_base"}),
            _element("implementation_types", {"name": "Aaa", "kind": "value_type", "base": "float32_base"}),
            _sender_receiver("IAaa", "x"),
            create(
                "interfaces",
                "IExample",
                {"name": "y", "implementation_type": "float32"},
                [
                    {"field": "data_elements"},
                    {"member": "y"},
                ],
            ),
            {
                "operation": "update",
                "address": {"layer": "swc", "element": "ExampleSWC", "path": [{"field": "description"}]},
                "value": "rewritten",
            },
        )

        assert response["status"] == "committed", response
        assert len(compared) == 6

    def test_a_layer_first_read_after_its_writes_holds_them(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The view is compared only before the last write, so every layer the guards did not read is read then.
        targets: list[str] = []
        original = staging_mod.write_element

        def last_compared(view: ModelView, target: str, *args: Any, **kwargs: Any) -> str:
            targets.append(target)
            if len(targets) == 3:
                assert _snapshot_of(view) == _snapshot_of(ModelView(view.model_root))
            return original(view, target, *args, **kwargs)

        monkeypatch.setattr(staging_mod, "write_element", last_compared)

        response = send(
            project,
            _sender_receiver("IFirst", "x"),
            _element("implementation_types", {"name": "Second", "kind": "value_type", "base": "float32_base"}),
            _element("units", {"name": "Third", "display_name": "t"}),
        )

        assert response["status"] == "committed", response
        assert len(targets) == 3
