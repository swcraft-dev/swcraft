"""The allocation experiment's errors and configuration.

:class:`AllocationConfig`, :func:`parse_config`, :func:`load_config` and the model-dependent
:func:`check_config_names`.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator

from swcraft_tools import experiment_frame
from swcraft_tools.model_state import ModelState
from swcraft_tools.schema import Partition

# ---------------------------------------------------------------------------
# The errors
# ---------------------------------------------------------------------------


class AllocationError(Exception):
    """Every refusal and failure of the experiment: ``swcraft experiment allocation`` prints its sentence and exits 1.

    Each sentence names a key, a component, a partition or a count -- never a path.
    """


class ExperimentError(AllocationError, ValueError):
    """A configuration file, or a name it uses, the experiment refuses -- the sentence names the key, never a path."""


class ConfigFileUnreadableError(ExperimentError):
    """The configuration file cannot be read at all; the sentence carries the reason, the caller names the file."""


class ModelRefusedError(ExperimentError):
    """The model has ``check-model`` error findings: the table explains, the gate is the gate.

    The count is the error findings'. A warning refuses nothing here, as in ``check-model``.
    """

    def __init__(self, count: int) -> None:
        self.count = count
        super().__init__(
            f"the model is refused: check-model reports {count} error{'' if count == 1 else 's'} "
            "(run swcraft check-model to see them), and an experiment runs only on a model the gate passes"
        )


class SolverMissingError(ExperimentError):
    """The solver ``scipy`` cannot be imported, so the allocation search cannot run."""


class SolverUnloadableError(SolverMissingError):
    """``scipy`` is installed, but importing it fails other than by its absence: its native libraries will not load."""


class NotRepresentableError(ExperimentError):
    """A constraint, the objective or the tolerance bound does not fit the solver's integers."""


class SolverExecutionError(AllocationError, RuntimeError):
    """The solver answered an error status, or a solution that is no exact 0/1 assignment: never a curve status."""


# ---------------------------------------------------------------------------
# The configuration file
# ---------------------------------------------------------------------------

#: ``time_limit_s``' default: the smallest of 10, 30 and 60 seconds that is at least
#: five times the slowest time to a proved optimum measured on a 160-component model
#: with 30 free (0.0139 s).
DEFAULT_TIME_LIMIT_S = 10.0

#: The experiment's kind, and the name a configuration that names none takes: the
#: report of a run with no ``name`` goes to ``<dist_root>/experiments/allocation/``.
DEFAULT_NAME = "allocation"


class AllocationSearch(BaseModel):
    """The configuration's ``search`` section: how far the search goes and how much it lists.

    ``extra="forbid"`` and ``strict``, as :class:`AllocationConfig`.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    max_moves: int = Field(default=3, ge=1)
    candidates: int = Field(default=3, ge=1)
    #: The curve point the candidates are enumerated at; ``max_moves`` when omitted.
    candidates_at: int | None = Field(default=None, ge=1, validate_default=True)
    #: A fraction of the point's optimum, in ``[0, 1]``, taken exactly (its shortest decimal).
    tolerance: float = Field(default=0.0, ge=0, le=1, allow_inf_nan=False)
    #: One deadline per curve point, in seconds: finite and above zero (``.inf`` would pass ``gt=0``).
    time_limit_s: float = Field(default=DEFAULT_TIME_LIMIT_S, gt=0, allow_inf_nan=False)

    @field_validator("candidates_at")
    @classmethod
    def _candidates_at_within_the_curve(cls, value: int | None, info: ValidationInfo) -> int | None:
        # `max_moves` is absent from `info.data` when it is itself refused.
        if "max_moves" not in info.data:
            return value
        max_moves = info.data["max_moves"]
        if value is None:
            return max_moves
        if value > max_moves:
            raise ValueError(
                f"candidates_at ({value}) must be at most max_moves ({max_moves}): "
                "the candidates are enumerated at a point of the curve"
            )
        return value


class AllocationConstraints(BaseModel):
    """The configuration's ``constraints`` section: what the search may not move, or not move there."""

    model_config = ConfigDict(extra="forbid", strict=True)

    locked: list[str] = []
    #: Per component, the only partitions it may move to.
    allowed_partitions: dict[str, list[str]] = {}


class AllocationConfig(BaseModel):
    """One allocation experiment, as its configuration file declares it -- every key optional.

    Unknown keys are refused (``extra="forbid"``), each named by its dotted key.
    ``strict``: a ``"3"`` or a ``true`` is not a count, and an explicit
    ``name: null`` is refused, not read as the default (an absent key is).
    ``kind`` is the class's, never the file's: the command line names the kind.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    #: The kind, from the class: a ``kind`` key in the file is an unknown key.
    kind: ClassVar[str] = DEFAULT_NAME

    #: The report directory's name: one directory segment, never a device name Windows reserves.
    name: str = DEFAULT_NAME
    #: The report directory, relative to the project directory; ``<dist_root>/experiments/<name>/`` when absent.
    output: str | None = None
    search: AllocationSearch = AllocationSearch()
    constraints: AllocationConstraints = AllocationConstraints()

    @field_validator("name")
    @classmethod
    def _name_is_one_directory_segment(cls, value: str) -> str:
        refusal = experiment_frame.report_name_refusal(value)
        if refusal is not None:
            raise ValueError(refusal)
        return value


def parse_config(document: object) -> AllocationConfig:
    """The configuration *document* (an already-parsed YAML value) declares, or :class:`ExperimentError`.

    ``None`` -- an empty file, or one of comments only -- is the defaults, the
    same configuration as no file at all.
    """
    if document is None:
        return AllocationConfig()
    if not isinstance(document, dict):
        raise ExperimentError("the configuration file must be a mapping of keys to values")
    try:
        return AllocationConfig.model_validate(document)
    except ValidationError as exc:
        raise ExperimentError(
            "the configuration file is refused: " + "; ".join(experiment_frame.refusal_lines(exc))
        ) from None


def load_config(path: str | Path) -> tuple[AllocationConfig, str]:
    """Read and validate the configuration file at *path*: ``(configuration, "sha256:<hex>")``.

    The digest is of the bytes exactly (a CRLF copy digests differently and
    parses equal); they are decoded as strict UTF-8. A refusal names the key and
    never the path.

    Raises:
        OSError: the file cannot be read.
        UnicodeDecodeError: the bytes are not UTF-8.
        ExperimentError: the text is not YAML, not a mapping, or the mapping is refused.
    """
    try:
        document, digest = experiment_frame.read_config_document(path)
    except experiment_frame.ConfigDocumentError as exc:
        raise ExperimentError(str(exc)) from None
    return parse_config(document), digest


def check_config_names(experiment: AllocationConfig, state: ModelState) -> None:
    """Refuse a component or partition name *experiment* uses that the model does not declare.

    Raises:
        ExperimentError: the first undeclared name by its dotted key, ``locked`` before ``allowed_partitions``.
    """
    components = {swc.name for swc in state["swc"]}
    partitions = {element.name for element in state["hardware"] if isinstance(element, Partition)}
    for name in experiment.constraints.locked:
        if name not in components:
            raise ExperimentError(f"'constraints.locked' names component '{name}', which the model does not declare")
    for name, allowed in experiment.constraints.allowed_partitions.items():
        if name not in components:
            raise ExperimentError(
                f"'constraints.allowed_partitions' names component '{name}', which the model does not declare"
            )
        for partition in allowed:
            if partition not in partitions:
                raise ExperimentError(
                    f"'constraints.allowed_partitions' of '{name}' names partition '{partition}', "
                    "which the model does not declare"
                )
