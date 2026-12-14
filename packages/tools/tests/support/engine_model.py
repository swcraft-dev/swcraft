"""Build test models through the editing engine, the product's own write path.

A fixture commits change sets through :func:`swcraft_tools.editing.engine.handle_request`,
unscoped, with the host's review boundary played by :func:`approve_both`. Nothing here
writes a model file: every element is written by the engine, and read back by it or, as
stored, by :func:`stored_document`. A fixture's
commit is setup, so :func:`commit` leaves the project's ``dist/`` as it found it: the
engine's audit records of the fixture never reach the log a test reads.

Example::

    project = project_for(tmp_path / "model")
    commit(project, create(layer_of("sender_receiver"), "IFoo", {...}), create(layer_of("swc"), "Foo", {...}))
"""

from __future__ import annotations

import contextlib
import copy
import io
import os
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from model_files import element_path, layer_for_path, write_project_manifest
from swcraft_tools.cli import dispatch, uuid_command
from swcraft_tools.editing.audit import AUDIT_FILENAME
from swcraft_tools.editing.authorization import ApprovalDecision
from swcraft_tools.editing.engine import ChangeSetProposal, HostChannel, handle_request
from swcraft_tools.model_registry import production_registry
from swcraft_tools.project import require_project
from swcraft_tools.yaml_load import load_yaml_document

#: The intent every fixture change set states.
FIXTURE_INTENT = "build a test model"

#: A step of an address path: ``{"field": name}``, ``{"member": identity}`` or ``{"key": key}``.
Step = Mapping[str, Any]

#: The budget a completed component declares for a memory: zero bytes adds nothing to any total.
UNUSED_MEMORY_BUDGET = 0

#: The one core a test's partition may sit on: the whole capacity as its threshold, and advisory, because a
#: test's task declares no ``wcet`` and a strict core refuses a task without one (pass D's
#: ``consistency-violation`` at the task's ``wcet``).
PARTITION_CORE: Mapping[str, Any] = {"name": "CORE0", "kind": "core", "threshold": 1.0, "enforcement": "advisory"}

#: The base type a test's ``float32`` value type rests on: no data prototype may be typed by a base type.
FLOAT32_BASE: Mapping[str, Any] = {
    "name": "float32_base",
    "kind": "base_type",
    "size": 32,
    "encoding": "IEEE754",
    "native_declaration": "float",
}


def layer_of(kind: str) -> str:
    """Return the name of the layer that holds the element *kind*, as the model registry declares it."""
    return production_registry().kind(kind).layer


class EngineModelRefused(AssertionError):
    """The engine did not commit a fixture's change set, or did not answer a read.

    Attributes:
        response: the engine's whole response.
    """

    def __init__(self, response: Mapping[str, Any]) -> None:
        self.response = dict(response)
        if "error" in response:
            detail = f"{response['error']}: {response.get('message', '')}"
        else:
            detail = f"change set {response.get('status')!r}, not committed"
        super().__init__(f"the engine refused the fixture: {detail}")


def project_for(model_root: Path) -> Path:
    """Create *model_root* and a manifest beside it naming it; return the project root.

    An existing manifest in ``model_root.parent`` is kept as it is.
    """
    model_root.mkdir(parents=True, exist_ok=True)
    project = model_root.parent
    if not (project / "swcraft.yaml").exists():
        write_project_manifest(
            project,
            {
                "name": "test-project",
                "schema_version": "1.0",
                "model_root": model_root.name,
                "dist_root": "dist",
                "views_root": "views",
                "outputs": {"arxml": "dist/model.arxml", "needs": "dist/needs.json"},
            },
        )
    return project


def approve_both(proposal: ChangeSetProposal) -> ApprovalDecision:
    """Approve *proposal*'s delta and its safety question, as the host's review boundary."""
    return ApprovalDecision(
        change_set_id=proposal.change_set_id,
        baseline=proposal.baseline,
        approved=True,
        safety_approved=True,
    )


def commit(project: Path, *operations: Mapping[str, Any]) -> dict[str, Any]:
    """Commit *operations* as one change set against *project*; return the response.

    The project's ``dist/`` is left exactly as it was before the call, committed or refused.

    Raises:
        EngineModelRefused: the engine answered anything but ``committed``.
    """
    with _dist_restored(project):
        return _commit(project, operations)


@contextlib.contextmanager
def _dist_restored(project: Path) -> Iterator[None]:
    """Undo what the engine appends under the project's ``dist_root``: its audit log, and the directory itself.

    Used for fixture setup and a test's own action alike, never after a test's own action whose records the
    test reads: such a test drives the engine itself.
    """
    dist = Path(require_project(str(project / "swcraft.yaml")).resolved_dist_root)
    log = dist / AUDIT_FILENAME
    had_dist = dist.is_dir()
    prior_size = log.stat().st_size if log.is_file() else None
    try:
        yield
    finally:
        if prior_size is None:
            log.unlink(missing_ok=True)
        else:
            os.truncate(log, prior_size)
        if not had_dist and dist.is_dir() and not any(dist.iterdir()):
            dist.rmdir()


def assign_uuids(model_root: Path) -> str:
    """Run ``swcraft uuid assign`` over the model at *model_root*, in process; return the command's stdout.

    The manifest beside *model_root* is used, or one :func:`project_for` writes for the run and removes after it;
    ``dist/`` is left as it was. A test comparing the values requests ``fixed_uuids`` first.

    Raises:
        AssertionError: the command exited non-zero, its message carrying the exit code and stderr; or the
            manifest beside *model_root* names another model root.
    """
    manifest = model_root.parent / "swcraft.yaml"
    written = not manifest.exists()
    try:
        return _assign(project_for(model_root), model_root)
    finally:
        if written:
            manifest.unlink(missing_ok=True)


def _assign(project: Path, model_root: Path) -> str:
    named = Path(require_project(str(project / "swcraft.yaml")).resolved_model_root)
    if named.resolve() != model_root.resolve():
        raise AssertionError(f"the manifest beside {model_root.name} names another model root, {named.name}")
    args = dispatch.build_parser().parse_args(["uuid", "assign", "--project", str(project / "swcraft.yaml")])
    stdout, stderr = io.StringIO(), io.StringIO()
    code: int | str | None = 0
    with _dist_restored(project), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            uuid_command.cmd_uuid(args)
        except SystemExit as raised:
            code = raised.code
    if code not in (0, None):
        raise AssertionError(f"swcraft uuid assign exited {code}: {stderr.getvalue().strip()}")
    return stdout.getvalue()


def send(project: Path, *operations: Mapping[str, Any]) -> dict[str, Any]:
    """Send *operations* as one approved change set against *project*'s current baseline; return the response.

    Raises:
        EngineModelRefused: the engine did not answer the baseline ``discover``.
    """
    baseline = handle_request({"operation": "discover", "form": "baseline"}, project=project)
    if "error" in baseline:
        raise EngineModelRefused(baseline)
    request = {
        "operation": "change_set",
        "baseline": baseline["baseline"],
        "intent": FIXTURE_INTENT,
        "operations": [dict(operation) for operation in operations],
    }
    return handle_request(request, project=project, host=HostChannel(review=approve_both))


def _commit(project: Path, operations: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    response = send(project, *operations)
    if response.get("status") != "committed":
        raise EngineModelRefused(response)
    return response


def read(project: Path, layer: str, identity: str) -> Any:
    """Return the element *identity* of *layer* as a ``read`` in ``form: "full"`` answers it.

    Raises:
        EngineModelRefused: the engine refused the read.
    """
    request = {"operation": "read", "address": {"layer": layer, "element": identity}, "form": "full"}
    response = handle_request(request, project=project)
    if "error" in response:
        raise EngineModelRefused(response)
    return response["value"]


def stored_path(project: Path, layer: str, identity: str, **placement: str) -> Path:
    """Return where the registry stores the element *identity* of *layer* in *project*'s model.

    ``placement`` carries a nesting layer's directory component, as :func:`model_files.element_path` takes it.
    """
    model_root = require_project(str(project / "swcraft.yaml")).resolved_model_root
    return element_path(model_root, layer, identity, **placement)


def stored_document(project: Path, layer: str, identity: str, **placement: str) -> Any:
    """Return the document of the file :func:`stored_path` names."""
    return load_yaml_document(stored_path(project, layer, identity, **placement).read_text(encoding="utf-8"))


def commit_on_scaffold(model_root: Path, *operations: Mapping[str, Any]) -> Path:
    """Commit :data:`SCAFFOLD` and *operations* as one change set into *model_root*; return *model_root*.

    The manifest beside *model_root* is kept, or written by :func:`project_for` when there is none.
    """
    commit(project_for(model_root), *scaffold_operations(), *operations)
    return model_root


def scaffold_operations() -> list[dict[str, Any]]:
    """Return the ``create`` of each :data:`SCAFFOLD` element, to lead a model's first change set."""
    return copy.deepcopy(list(_SCAFFOLD_OPERATIONS))


def complete_component(value: Mapping[str, Any], memories: Iterable[str] = ()) -> dict[str, Any]:
    """Return the component *value* with the two fields a test's own component may gain on the scaffold.

    ``handle_termination_and_restart: no_support``, and :data:`UNUSED_MEMORY_BUDGET` for each of
    *memories* in its ``memory`` map; a field or a memory key *value* already sets is kept as given.
    """
    completed = copy.deepcopy(dict(value))
    completed.setdefault("handle_termination_and_restart", "no_support")
    if memories:
        budgets = completed.setdefault("memory", {})
        for memory in memories:
            budgets.setdefault(memory, UNUSED_MEMORY_BUDGET)
    return completed


def application_component(name: str, group: str = "body", **fields: Any) -> dict[str, Any]:
    """Return an application component *name* in *group* with *fields*, completed by :func:`complete_component`."""
    return complete_component({"name": name, "type": "application", "group": group, **fields})


def timed_runnable(name: str) -> dict[str, Any]:
    """Return a runnable *name* with one 10 ms timing event."""
    return {"name": name, "events": [{"type": "timing", "period": 0.01}]}


def partition_operations(partition: str) -> list[dict[str, Any]]:
    """Return the ``create`` of :data:`PARTITION_CORE` and of *partition* on it, for a test's task to name."""
    value = {"name": partition, "kind": "partition", "core": PARTITION_CORE["name"]}
    return [
        create(layer_of(PARTITION_CORE["kind"]), PARTITION_CORE["name"], dict(PARTITION_CORE)),
        create(layer_of(value["kind"]), partition, value),
    ]


def float32_types() -> list[dict[str, Any]]:
    """Return the ``create`` of :data:`FLOAT32_BASE` and of the ``float32`` value type over it."""
    value = {"name": "float32", "kind": "value_type", "base": FLOAT32_BASE["name"]}
    return [
        create(layer_of(FLOAT32_BASE["kind"]), FLOAT32_BASE["name"], dict(FLOAT32_BASE)),
        create(layer_of(value["kind"]), "float32", value),
    ]


def sender_receiver(name: str, element: str, data_type: str, *more: str) -> dict[str, Any]:
    """Return the ``create`` of a sender-receiver interface carrying *element* and each of *more*, of *data_type*."""
    value = {
        "name": name,
        "kind": "sender_receiver",
        "data_elements": [{"name": each, "implementation_type": data_type} for each in (element, *more)],
    }
    return create(layer_of(value["kind"]), name, value)


def requirement(req_id: str, title: str, description: str) -> dict[str, Any]:
    """Return the ``create`` of a version-1 architecture requirement; its ``value`` is the element itself."""
    value = {
        "id": req_id,
        "title": title,
        "description": description,
        "req_type": "req",
        "version": 1,
        "source": "architecture",
    }
    return create(layer_of("requirement"), req_id, value)


def root_member(name: str, **typed: str) -> dict[str, Any]:
    """Return the ``create`` of a member *name* of the scaffold's ``Root``, typed by *typed* or else by *name*."""
    return create(
        layer_of("composition"),
        "Root",
        {"name": name, **(typed or {"type": name})},
        [{"field": "members"}, {"member": name}],
    )


def create(layer: str, identity: str, value: Any, path: Sequence[Step] = ()) -> dict[str, Any]:
    """Return a ``create`` of an element, or of the member *path* addresses inside it."""
    return {"operation": "create", "address": _address(layer, identity, path), "value": value}


def update(layer: str, identity: str, path: Sequence[Step], value: Any) -> dict[str, Any]:
    """Return an ``update`` of the field *path* addresses; an update never replaces a whole element."""
    if not path:
        raise ValueError("an update names a field address, never a whole element")
    return {"operation": "update", "address": _address(layer, identity, path), "value": value}


def remove(layer: str, identity: str, path: Sequence[Step] = ()) -> dict[str, Any]:
    """Return a ``remove`` of an element, or of the member *path* addresses inside it."""
    return {"operation": "remove", "address": _address(layer, identity, path)}


def element_of(operation: Mapping[str, Any]) -> tuple[str, str, Any]:
    """Return the ``(layer, identity, value)`` an element's ``create`` names, for a test writing it by hand.

    Raises:
        ValueError: *operation* creates a member inside an element, not an element.
    """
    address = operation["address"]
    if "path" in address:
        raise ValueError("a member's create names no element of its own")
    return address["layer"], address["element"], operation["value"]


def _address(layer: str, identity: str, path: Sequence[Step]) -> dict[str, Any]:
    address: dict[str, Any] = {"layer": layer, "element": identity}
    if path:
        address["path"] = [dict(step) for step in path]
    return address


#: The ``create`` of the smallest model pass D accepts: the one processor and the root composition every model
#: owes. A test adds nothing to it.
_SCAFFOLD_OPERATIONS = (
    create(layer_of("processor"), "CPU", {"name": "CPU", "kind": "processor"}),
    create(layer_of("composition"), "Root", {"name": "Root", "title": "Root composition", "root": True}),
)

#: :data:`_SCAFFOLD_OPERATIONS` as ``(layer, identity, value)``.
SCAFFOLD: tuple[tuple[str, str, Mapping[str, Any]], ...] = tuple(
    element_of(operation) for operation in _SCAFFOLD_OPERATIONS
)


def engine_twin(model_root: Path, target: Path) -> Path:
    """Commit every element of *model_root* through the editing engine into the model *target*; return *target*.

    Each element's value is the document its file holds, so a file the engine writes differently from the one
    in *model_root* is a byte difference between the two trees.
    """
    registry = production_registry()
    operations = []
    for path in sorted(model_root.rglob("*.yaml"), key=lambda path: path.as_posix()):
        storage_name = path.relative_to(model_root).as_posix()
        facts = layer_for_path(storage_name, registry)
        value = dict(load_yaml_document(path.read_text(encoding="utf-8")))
        if facts.placement is not None:
            depth = len(PurePosixPath(facts.storage.directory).parts)
            value[facts.placement.field] = PurePosixPath(storage_name).parts[depth]
        operations.append(create(facts.name, value[facts.identity_field], value))
    commit(project_for(target), *operations)
    return target
