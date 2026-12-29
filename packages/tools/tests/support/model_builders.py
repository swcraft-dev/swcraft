"""Builders of model elements and the small model values tests share.

The elements are hardware, tasks, components and the root composition; the values are requirements interchange
needs and the stored answers that read them in SWCraft's own names, a state snapshot, finding codes and the editing
vectors' base fixture name.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Any

from fixed_uuids import minted
from model_files import element_path, write_yaml_file
from swcraft_tools.model_state import ModelState
from swcraft_tools.project import RequirementsImportAnswers, SourceAnswers
from swcraft_tools.requirements_answers import (
    KEPT,
    NOT_IMPORTED,
    REMOVES,
    REQUIREMENT,
    block_replaced,
    read_manifest_text,
)
from swcraft_tools.requirements_interchange import SelectedNeeds, parse_needs_text, read_needs_text
from swcraft_tools.resource_analysis import Finding


@dataclasses.dataclass(frozen=True)
class StateSnapshot:
    """Anything that answers ``.state`` is a snapshot to ``resolve`` and ``read_answer``.

    Deliberately not ``ModelSnapshot``: ``test_generic_core_gate.py`` counts that adapter's importers,
    and both functions read only the generic kernel state.
    """

    state: ModelState


def need(requirement_id: str, **fields: Any) -> dict[str, Any]:
    """A requirements interchange need with the three required texts defaulted from its id."""
    return {
        "id": requirement_id,
        "title": fields.pop("title", f"Title of {requirement_id}"),
        "content": fields.pop("content", f"Text of {requirement_id}."),
        "type": fields.pop("type", "req"),
        **fields,
    }


#: The status that removes a requirement under :func:`own_names`, as the retired own-names mapping read it.
OWN_NAMES_REMOVES = ("rejected",)

#: Each field question's key in SWCraft's own names.
_OWN_FIELDS = {"asil": "asil", "parent": "derived_from", "document": "document", "status": "status"}


def selected_needs(document: object) -> list[dict[str, Any]]:
    """The needs of *document*'s current version that are JSON objects, or none when it holds no such version."""
    if not isinstance(document, dict):
        return []
    versions = document.get("versions")
    version = versions.get(document.get("current_version")) if isinstance(versions, dict) else None
    needs = version.get("needs") if isinstance(version, dict) else None
    return [raw for raw in needs.values() if isinstance(raw, dict)] if isinstance(needs, dict) else []


def own_names_source(
    document: object,
    *,
    not_imported: Iterable[str] = (),
    removes: Iterable[str] = OWN_NAMES_REMOVES,
    none: Iterable[str] = (),
    context: Iterable[str] = (),
) -> SourceAnswers:
    """One source's answers reading *document* in SWCraft's own names, every answer given.

    Every type a requirement (but *not_imported*); ``asil``, ``derived_from``, ``document`` and ``status`` each the
    field of its question when a need holds it and the question is not in *none*, else none; a status in *removes*
    removes, any other is kept; *context* the fields kept for the assistant.
    """
    needs = selected_needs(document)
    held = {key for raw in needs for key in raw} - {_OWN_FIELDS[question] for question in none}
    skipped = set(not_imported)
    types = {raw["type"]: raw["type"] for raw in needs if isinstance(raw.get("type"), str)}
    statuses = {raw["status"]: None for raw in needs if isinstance(raw.get("status"), str) and raw["status"]}
    removing = set(removes)
    project = document.get("project") if isinstance(document, dict) else None
    return SourceAnswers(
        project=project if isinstance(project, str) else None,
        types={name: NOT_IMPORTED if name in skipped else REQUIREMENT for name in types},
        asil={"asil": {}} if "asil" in held else {},
        parent=["derived_from"] if "derived_from" in held else [],
        document=["document"] if "document" in held else [],
        status={"status": {value: REMOVES if value in removing else KEPT for value in statuses}}
        if "status" in held
        else {},
        context=list(context),
    )


def own_names(document: object, *, file_name: str = "needs.json", **options: Any) -> RequirementsImportAnswers:
    """The stored answers of one source, :func:`own_names_source`, keyed as the import recognises *document*.

    The key is the document's ``project``, else *file_name* without its suffix. *document* is a parsed document,
    its JSON text or a path to it.
    """
    if isinstance(document, Path):
        file_name = document.name
        try:
            document = document.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            document = None
    if isinstance(document, str):
        try:
            document = json.loads(document)
        except (ValueError, RecursionError):
            # A text the reader refuses before any answer is read: no answer is needed.
            document = None
    source = own_names_source(document, **options)
    key = source.project if source.project is not None else PurePosixPath(file_name).stem
    return RequirementsImportAnswers(sources={key: source})


def read_needs(path: Path, answers: RequirementsImportAnswers) -> SelectedNeeds:
    """Read the interchange file at *path* through *answers* as the command does: its text, then the reader."""
    return parse_needs_text(read_needs_text(path), answers, file_name=path.name)


def parse_own_names(text: str, *, file_name: str = "needs.json", **options: Any) -> SelectedNeeds:
    """Read the interchange *text* through :func:`own_names` of itself, by the product's reader."""
    return parse_needs_text(text, own_names(text, file_name=file_name, **options), file_name=file_name)


def answer_own_names(manifest: Path, needs_file: Path, **options: Any) -> RequirementsImportAnswers:
    """Write :func:`own_names` of *needs_file* into *manifest*'s ``requirements_import`` block, and return them.

    The source records *needs_file*'s name, as an applied import of it does, so that run leaves the block as it is.
    """
    answers = own_names(needs_file, **options)
    for source in answers.sources.values():
        source.file = needs_file.name
    store_answers(manifest, answers)
    return answers


def store_answers(manifest: Path, answers: RequirementsImportAnswers) -> None:
    """Write *answers* into *manifest*'s block as an applied import does: :func:`block_replaced`'s text, as bytes."""
    manifest.write_bytes(block_replaced(read_manifest_text(manifest), answers).encode("utf-8"))


def needs_document(*needs: dict[str, Any], baseline: str = "SRS-1") -> dict[str, Any]:
    """A requirements interchange document whose one version, *baseline*, holds *needs* and is current."""
    return {"current_version": baseline, "versions": {baseline: {"needs": {item["id"]: item for item in needs}}}}


#: The vector harness's plain base fixture — ``examples/basic`` with no overlay.
BASE_VECTOR = "read-swc-element"


def finding_codes(findings: Iterable[Finding]) -> list[str]:
    """The finding codes of *findings*, in order."""
    return [f.code for f in findings]


#: The core name every builder defaults to, so a task and a core written without names still resolve.
DEFAULT_CORE = "CORE0"


def partition_on(core: str) -> str:
    """The name of the unrated partition :func:`write_core` writes on *core*.

    A task runs on its partition's core; a test names it with
    ``write_task(…, partition=partition_on("CORE1"))``. ``CORE<n>`` carries ``PARTITION<n>``, as in the
    in-repo fixtures (``examples/basic``), and any other core ``<core>_PARTITION``.
    """
    if core.startswith("CORE"):
        return "PARTITION" + core[len("CORE") :]
    return f"{core}_PARTITION"


#: The partition every task builder defaults to: the one :func:`write_core` writes on
#: :data:`DEFAULT_CORE`.
DEFAULT_PARTITION = partition_on(DEFAULT_CORE)


def write_processor(model_root: Path | str, name: str = "CPU", **extra) -> None:
    """The one processor every complete model declares.

    Needed by a fixture that runs ``check-model``: ``hardware.no-processor`` refuses a model without one.
    """
    write_yaml_file(element_path(model_root, "hardware", name), {"name": name, "kind": "processor", **extra})


def write_core(model_root: Path | str, name: str, threshold: float = 0.7, *, partition: bool = True, **extra) -> None:
    """One ``kind: core`` and, unless *partition* is false, the unrated partition :func:`partition_on` names.

    A test about the hardware layer's own element set passes ``partition=False``.
    """
    write_yaml_file(
        element_path(model_root, "hardware", name),
        {"name": name, "kind": "core", "threshold": threshold, **extra},
    )
    if partition:
        write_partition(model_root, partition_on(name), core=name)


def write_partition(model_root: Path | str, name: str = DEFAULT_PARTITION, core: str = DEFAULT_CORE, **extra) -> None:
    """One ``kind: partition`` on *core*, unrated unless *extra* carries an ``asil``."""
    write_yaml_file(
        element_path(model_root, "hardware", name),
        {"name": name, "kind": "partition", "core": core, **extra},
    )


def write_memory(
    model_root: Path | str,
    name: str,
    size: int = 1024,
    threshold: float = 0.8,
    accessible: list[str] | None = None,
    memory_type: str = "RAM",
    **extra,
) -> None:
    """One ``kind: memory``; ``accessible`` defaults to :data:`DEFAULT_CORE`."""
    write_yaml_file(
        element_path(model_root, "hardware", name),
        {
            "name": name,
            "kind": "memory",
            "type": memory_type,
            "size": size,
            "accessible": list(accessible) if accessible is not None else [DEFAULT_CORE],
            "threshold": threshold,
            **extra,
        },
    )


def write_task(
    model_root: Path | str,
    name: str,
    period: float = 0.01,
    priority: int = 10,
    partition: str = DEFAULT_PARTITION,
    **extra,
) -> None:
    """One task in *partition*.

    By default the one :func:`write_core` writes on :data:`DEFAULT_CORE`."""
    write_yaml_file(
        element_path(model_root, "tasks", name),
        {"name": name, "period": period, "priority": priority, "partition": partition, **extra},
    )


def write_swc(
    model_root: Path | str, name: str, handle_termination_and_restart: str | None = "no_support", **extra
) -> None:
    """One SWC, in the fixed group ``group``.

    It declares ``handle_termination_and_restart: no_support`` unless the caller
    passes another value, or ``None`` for a component that declares none (a test
    about the absence); see :func:`declare_no_support`.
    """
    termination = (
        {}
        if handle_termination_and_restart is None
        else {"handle_termination_and_restart": handle_termination_and_restart}
    )
    write_yaml_file(
        element_path(model_root, "swc", name, group="group"),
        {"name": name, "type": "application", **extra, **termination},
    )


def declare_no_support(swc_file: str | Path) -> None:
    """Append ``handle_termination_and_restart: no_support`` to the component file *swc_file*.

    A component that sets no ``handle_termination_and_restart`` is
    ``rule:swc.undeclared-termination-and-restart``'s finding and the ARXML writer's refusal, and no
    schema default stands in for it. The line is appended to a component file
    already written.
    """
    path = Path(swc_file)
    path.write_text(
        path.read_text(encoding="utf-8") + "handle_termination_and_restart: no_support\n",
        encoding="utf-8",
        newline="\n",
    )


def model_safety_reading(model_root: Path | str):
    """The validator's :class:`~swcraft_tools.validator.SafetyReading` of the model under *model_root*."""
    from swcraft_tools.reader import (
        read_compositions,
        read_hardware,
        read_interfaces,
        read_requirements,
        read_swc_model,
        read_tasks,
    )
    from swcraft_tools.validator import safety_reading

    root = str(model_root)
    return safety_reading(
        read_swc_model(root),
        read_interfaces(root),
        read_tasks(root),
        read_requirements(root),
        read_hardware(root),
        read_compositions(root),
    )


def write_root_composition(
    model_root: Path | str,
    members: Iterable[str | dict] = (),
    name: str = "Root",
    title: str = "Root composition",
    **extra,
) -> None:
    """The root composition every model owes: `rule:composition.no-root` refuses a model without one.

    A connector naming no composition belongs to the root, and ``generate arxml`` refuses one it cannot
    place. *members* are bare type names (member named after its type) or mappings written verbatim; the
    writer emits the ``SW-COMPONENT-PROTOTYPE``s in their declared order. The composition and each member
    hold a UUID from the product's mint unless they state one.
    """
    declared = [{"name": m, "type": m} if isinstance(m, str) else dict(m) for m in members]
    declared = [member if "uuid" in member else minted(member) for member in declared]
    document = {"name": name, "title": title, "root": True, **extra, "members": declared}
    write_yaml_file(element_path(model_root, "compositions", name), document if "uuid" in extra else minted(document))
