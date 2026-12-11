"""The helpers and constants the parts of the skip-category tests share.

The parts are ``test_skip_categories.py`` and ``test_skip_categories_connectors.py``: the package root the AST
gates read, the categories, the model builders and the duplicate-name assertion.
"""

from __future__ import annotations

from pathlib import Path

from arxml_import_shapes_support import raw_element
from swcraft_tools.arxml_import import ExportDecisions, MappedInterfaces, map_swcs
from swcraft_tools.arxml_reader import (
    VARIANT_RICH_DUPLICATE_CLAUSE,
    ConstantScalar,
    ConstantSpecInfo,
    ImplDataTypeInfo,
    ImportModel,
    PortComSpecInitInfo,
    SkipCategory,
    SkipEntry,
    SkipLog,
    SRDataElementInfo,
    SRInterfaceInfo,
    StandardRule,
    SwBaseTypeInfo,
    SwcAccessInfo,
    SwcEventInfo,
    SwcInfo,
    SwcPortInfo,
    SwcRunnableInfo,
)

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "swcraft_tools"


SWC_PATH = "/Acme/Components/Ctrl"


ACME_UINT8_REF = "/Acme/Types/uint8"


ACME_COUNTER_REF = "/Acme/Types/Counter"


ACME_SIG_INIT_REF = "/Acme/Constants/SigInit"


def swc_model(
    *,
    ports: list[SwcPortInfo] | None = None,
    runnables: list[SwcRunnableInfo] | None = None,
    events: list[SwcEventInfo] | None = None,
    variant_rich: bool = False,
) -> ImportModel:
    """One component at :data:`SWC_PATH` (its path in the path index) and nothing else."""
    model = ImportModel(source_path="inline-test", variant_rich=variant_rich)
    model.swcs.append(
        SwcInfo(
            path=SWC_PATH,
            name="Ctrl",
            description="",
            ports=ports or [],
            runnables=runnables or [],
            events=events or [],
        )
    )
    model.path_index[SWC_PATH] = raw_element(SWC_PATH)
    return model


def runnable(name: str = "Run", accesses: list[SwcAccessInfo] | None = None) -> SwcRunnableInfo:
    """A runnable of the component at ``SWC_PATH`` with *accesses*."""
    return SwcRunnableInfo(
        path=f"{SWC_PATH}/IB/{name}", name=name, min_start_interval=0.0, description="", accesses=accesses or []
    )


def write_access(port_ref: str) -> SwcAccessInfo:
    """A data-send-point access writing through *port_ref*."""
    return SwcAccessInfo(
        path=f"{SWC_PATH}/IB/Run/W_value",
        name="W_value",
        kind="DATA-SEND-POINTS",
        tag="VARIABLE-ACCESS",
        port_ref=port_ref,
        target_ref="/Acme/Interfaces/ISig/value",
    )


def operation_event(port_ref: str) -> SwcEventInfo:
    """An operation-invoked event raised through *port_ref*."""
    return SwcEventInfo(
        path=f"{SWC_PATH}/IB/OnCall",
        name="OnCall",
        kind="OPERATION-INVOKED-EVENT",
        runnable_ref=f"{SWC_PATH}/IB/Run",
        period=None,
        context_port_ref=port_ref,
        target_operation_ref="/Acme/Interfaces/IServe/Ping",
    )


def one_swc_skip(model: ImportModel, path: str) -> SkipEntry:
    """The one skip entry ``map_swcs`` records for *path* in *model*."""
    _swcs, skips = map_swcs(ExportDecisions(model), MappedInterfaces([], SkipLog()), port_inits={}, variable_types={})
    (entry,) = [entry for entry in skips if entry.path == path]
    return entry


CATEGORY_NOT_SUPPORTED = SkipCategory.NOT_SUPPORTED


def sig_types(model: ImportModel) -> None:
    """Add the ``uint8`` base type, the ``Counter`` implementation type and the ``SigInit`` constant to *model*."""
    model.sw_base_types.append(
        SwBaseTypeInfo(
            path=ACME_UINT8_REF, name="uint8", size=8, encoding="NONE", native_declaration="uint8", description=""
        )
    )
    model.impl_data_types.append(
        ImplDataTypeInfo(
            path=ACME_COUNTER_REF,
            name="Counter",
            category="VALUE",
            base_type_ref=ACME_UINT8_REF,
            impl_type_ref=None,
            description="",
        )
    )
    model.constant_specs.append(
        ConstantSpecInfo(path=ACME_SIG_INIT_REF, name="SigInit", value=ConstantScalar(value=3), unreadable_reason=None)
    )


def com_spec_model(*, trees: dict[str, str], port_interface: str, element_ref: str) -> ImportModel:
    """``ISig`` once per entry of *trees* (package → element name), and one port COM-SPEC naming *element_ref*."""
    model = ImportModel(source_path="inline-test")
    sig_types(model)
    for tree, element in trees.items():
        model.sr_interfaces.append(
            SRInterfaceInfo(
                path=f"/Acme/{tree}/ISig",
                name="ISig",
                description="",
                data_elements=[SRDataElementInfo(name=element, type_ref=ACME_COUNTER_REF)],
            )
        )
    model.swcs.append(
        SwcInfo(
            path=SWC_PATH,
            name="Ctrl",
            description="",
            ports=[
                SwcPortInfo(
                    path=f"{SWC_PATH}/rSig",
                    name="rSig",
                    kind="R-PORT-PROTOTYPE",
                    interface_ref=port_interface,
                    description="",
                    com_spec_inits=[
                        PortComSpecInitInfo(
                            port_path=f"{SWC_PATH}/rSig",
                            com_spec_tag="NONQUEUED-RECEIVER-COM-SPEC",
                            data_element_ref=element_ref,
                            constant_ref=ACME_SIG_INIT_REF,
                            unreadable_reason=None,
                        )
                    ],
                )
            ],
            runnables=[],
            events=[],
        )
    )
    for declaration in (*model.sr_interfaces, *model.swcs):
        model.path_index[declaration.path] = raw_element(declaration.path)
    return model


def assert_duplicate_under_one_parent(entry: SkipEntry, text: str, *, variant_rich: bool) -> None:
    """Assert a duplicate's entry: section 1 under ``[constr_2508]``, or not supported in a variant-rich file."""
    if variant_rich:
        assert (entry.category, entry.rule) == (CATEGORY_NOT_SUPPORTED, None)
        assert entry.reason == f"{text} {VARIANT_RICH_DUPLICATE_CLAUSE}"
    else:
        assert (entry.category, entry.rule) == (SkipCategory.EXPORT_DEFECT, StandardRule.SHORT_NAME_UNIQUE)
        assert entry.reason == text


CATEGORY_EXPORT_DEFECT = SkipCategory.EXPORT_DEFECT
