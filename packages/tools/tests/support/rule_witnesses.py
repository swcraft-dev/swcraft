"""The witness table's mechanism: one broken model per row, run through the composer, every finding observed.

Each row of :data:`WITNESSES` breaks a fresh copy of ``examples/basic/model`` so its rule fires; :func:`observe`
runs every row once per process under the :class:`Recorder`, which sees each ``ConsistencyIssue``,
``CompatibilityResult`` and ``resource_analysis.Finding`` a ``swcraft_tools`` frame constructs, with its call
node, its subjects' layers and the frame that minted its rule. :func:`shipped_site_readings` is the emission
scan's reading per site, built from the scan's own API and held equal to ``emission_layers()`` by a standing test;
:func:`scan_parity_failures` holds the observations equal to it site by site.

What this does not reach:

* the scan's own limits (``cross_element_layer_failures``' docstring): parity holds the table to the scan's
  reading, so an arm the scan cannot see is demanded of no row, and a shape it cannot read fails as before;
* a rule's layers are observed only at the arms its rows run; an arm added later is caught through scan parity
  (the scan reads it, no row fires it), never by the table alone;
* the minting frame is a dataflow approximation: a frame that receives the rule as a parameter hands the
  decision outward, but one that receives it inside a container is taken as the minter;
* a relay is proved by the identity of one forwarded value (a result's ``reason``, a finding's ``subjects``)
  built at run time, never a constant of the product's compiled code or globals;
  a record that forwards anything else is an independent minting event;
* a stored constant is refused when a module global or a class it defines holds it, directly or inside a
  dict, list, tuple, set or mapping proxy; one held only by an instance, another container type or an
  object built at import time still proves a relay;
* a table rule is held to its row only for the tables :data:`RULE_TABLES` names;
* ``model.unknown-key`` has rows only at the layers its ``appliesTo`` names: at the others the shipped loader refuses
  the key before any check runs, which ``test_unknown_key_oracle.py`` shows at every mapping of its corpus.
"""

from __future__ import annotations

import ast
import functools
import importlib
import inspect
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from types import CellType, CodeType, FrameType, FunctionType, MappingProxyType, ModuleType
from typing import Any

import validator_package
import yaml
from emission_scan import EmissionScan, _identified, _rule_translations, emission_modules, field_layers
from model_contract_fixtures import load_binding, load_contract, rules_of, unknown_key_applies_to
from repo_paths import REPO_ROOT
from swcraft_tools import resource_analysis
from swcraft_tools.model_registry import ModelRegistry, production_registry
from swcraft_tools.validator import check_cross_layer_consistency
from swcraft_tools.validator.results import CompatibilityResult, ConsistencyIssue
from swcraft_tools.yaml_load import load_yaml_document

#: A call node: ``(module, line, column)``.
Site = tuple[str, int, int]

BASIC_MODEL = REPO_ROOT / "examples" / "basic" / "model"

ISSUE = "ConsistencyIssue"
RESULT = "CompatibilityResult"
FINDING = "Finding"

#: The classes the recorder observes, by the name a construction's call node spells.
RECORDED: dict[str, type] = {ISSUE: ConsistencyIssue, RESULT: CompatibilityResult, FINDING: resource_analysis.Finding}

_PRODUCT = ("swcraft_tools.",)

SWC = "swc"
INTERFACES = "interfaces"
APP = "application_types"
IMPL = "implementation_types"
REQUIREMENTS = "requirements"

#: Base-model files the rows break, model-root-relative.
PROVIDER = "swc/example/ExampleSWC.yaml"
CONSUMER = "swc/example/ExampleConsumerSWC.yaml"
SR_INTERFACE = "interfaces/IExample.yaml"
ROOT = "compositions/Root.yaml"
REQUIREMENT = "requirements/REQ_EXAMPLE_001.yaml"

Build = Callable[[Path], None]
Document = dict[str, Any]


def put(root: Path, relative: str, document: Document) -> None:
    """Write *document* as the model-root-relative file *relative*."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8", newline="\n")


def change(root: Path, relative: str, mutate: Callable[[Document], object]) -> None:
    """Load the file *relative*, apply *mutate* to its document and write it back."""
    document = load_yaml_document((root / relative).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    mutate(document)
    put(root, relative, document)


@dataclass(frozen=True)
class Witness:
    """One row: a break of the base model and the exact layers its rule must report at.

    ``site``, when set, is ``(module, function)``: the row's points read only its observations whose scan site
    lies in that function. ``context`` is entered around the run.
    """

    build: Build
    layers: frozenset[str]
    site: tuple[str, str] | None = None
    context: Callable[[], AbstractContextManager[None]] | None = None

    @classmethod
    def of(cls, build: Build, *layers: str, site: tuple[str, str] | None = None) -> Witness:
        """Return the row *build* witnesses at exactly *layers*."""
        return cls(build=build, layers=frozenset(layers), site=site)


def one(build: Build, *layers: str, site: tuple[str, str] | None = None) -> tuple[Witness, ...]:
    """Return the one row of a rule: *build* witnessed at exactly *layers*."""
    return (Witness.of(build, *layers, site=site),)


@dataclass(frozen=True, eq=False)
class Observation:
    """One construction a product frame made: its class, rule, subjects' layers, sites and minting event.

    ``rule`` is a finding's ``code`` for a ``Finding``. ``minter`` is the code of the frame that decided the
    rule; ``relay_of`` is the observation a relay forwards, whose minting event is this one's too.
    """

    kind: str
    rule: str
    layers: frozenset[str]
    subjects: int
    call_site: Site
    scan_site: Site
    function: str
    minter: CodeType
    relay_of: Observation | None = None


class UnmappedConstruction(AssertionError):
    """A recorded class was constructed at a position no call node of that class contains."""


@functools.cache
def _module_tree(module: str) -> ast.Module:
    return ast.parse(inspect.getsource(importlib.import_module(module)))


@dataclass
class _ModuleIndex:
    """The call nodes of each recorded class in one module, with the function each sits in."""

    calls: dict[str, list[ast.Call]] = field(default_factory=dict)
    functions: dict[ast.Call, str] = field(default_factory=dict)


def _callee_class(call: ast.Call, namespace: Mapping[str, Any]) -> str | None:
    """Return the recorded class *call* constructs, by the name the module binds it to."""
    func = call.func
    if isinstance(func, ast.Name):
        bound = namespace.get(func.id)
    elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        bound = getattr(namespace.get(func.value.id), func.attr, None)
    else:
        return None
    return next((name for name, cls in RECORDED.items() if bound is cls), None)


def index_module(tree: ast.Module, namespace: Mapping[str, Any]) -> _ModuleIndex:
    """Return every call node of a recorded class in *tree*, by class, and each node's enclosing function."""
    index = _ModuleIndex()

    def visit(node: ast.AST, qualname: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = qualname
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inner = f"{qualname}.{child.name}" if qualname else child.name
            if isinstance(child, ast.Call) and (name := _callee_class(child, namespace)) is not None:
                index.calls.setdefault(name, []).append(child)
                index.functions[child] = qualname
            visit(child, inner)

    visit(tree, "")
    return index


@functools.cache
def _product_index(module: str) -> _ModuleIndex:
    return index_module(_module_tree(module), vars(importlib.import_module(module)))


def _contains(node: ast.AST, start: tuple[int, int], end: tuple[int, int]) -> bool:
    node_end = (node.end_lineno or 0, node.end_col_offset or 0)
    return (node.lineno, node.col_offset) <= start and end <= node_end


def _parameters(frame: FrameType) -> list[Any]:
    """Return the values of *frame*'s parameters, a star parameter's items included."""
    code = frame.f_code
    count = code.co_argcount + code.co_kwonlyargcount
    names = list(code.co_varnames[:count])
    values = [frame.f_locals.get(name) for name in names]
    position = count
    if code.co_flags & inspect.CO_VARARGS:
        values.extend(frame.f_locals.get(code.co_varnames[position], ()))
        position += 1
    if code.co_flags & inspect.CO_VARKEYWORDS:
        values.extend(frame.f_locals.get(code.co_varnames[position], {}).values())
    return values


def minting_frame(frame: FrameType, rule: str) -> FrameType:
    """Return the frame that decided *rule*: outward from *frame* while the rule arrived as a parameter."""
    current = frame
    while current.f_back is not None and any(
        isinstance(value, str) and value == rule for value in _parameters(current)
    ):
        current = current.f_back
    return current


def _module_codes(module: ModuleType) -> set[CodeType]:
    """Return the code objects reachable from *module*'s namespace, nested code included.

    It follows functions, class members, method wrappers, ``__wrapped__`` and closure cells; code held only in
    a container or an instance is not reached.
    """
    codes: set[CodeType] = set()
    seen: set[int] = set()
    pending: list[object] = list(vars(module).values())
    while pending:
        value = pending.pop()
        if id(value) in seen or isinstance(value, ModuleType):
            continue
        seen.add(id(value))
        if isinstance(value, (staticmethod, classmethod)):
            pending.append(value.__func__)
        elif isinstance(value, property):
            pending += [value.fget, value.fset, value.fdel]
        elif isinstance(value, functools.partial):
            pending.append(value.func)
        elif isinstance(value, type):
            if value.__module__ == module.__name__:
                pending += list(vars(value).values())
        elif isinstance(value, FunctionType):
            codes |= _nested_codes(value.__code__)
            pending += [cell.cell_contents for cell in value.__closure__ or () if _filled(cell)]
        if callable(value) and not isinstance(value, type):
            pending.append(getattr(value, "__wrapped__", None))
    return codes


def _filled(cell: CellType) -> bool:
    try:
        cell.cell_contents  # noqa: B018 - an empty cell raises on read
    except ValueError:
        return False
    return True


def _constants(values: Iterable[object], module: str) -> Iterator[object]:
    """Yield the str and tuple values in *values*, through containers and the classes *module* defines."""
    seen: set[int] = set()
    pending = list(values)
    while pending:
        value = pending.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        if isinstance(value, (str, tuple)):
            yield value
        if isinstance(value, (dict, MappingProxyType)):
            pending += [*value.keys(), *value.values()]
        elif isinstance(value, (tuple, list, set, frozenset)):
            pending += value
        elif isinstance(value, type) and value.__module__ == module:
            pending.append(vars(value))


@functools.cache
def _compiled_in(module: ModuleType) -> Mapping[int, object]:
    """Return the str and tuple constants of *module*'s code and its globals, by id, kept alive here."""
    values = [constant for code in _module_codes(module) for constant in _constants(code.co_consts, module.__name__)]
    values += _constants(vars(module).values(), module.__name__)
    return MappingProxyType({id(value): value for value in values})


def compiled_constants(prefixes: tuple[str, ...]) -> dict[int, object]:
    """Return ``id -> value`` over the compiled constants of every loaded module whose name has one of *prefixes*."""
    constants: dict[int, object] = {}
    for name, module in list(sys.modules.items()):
        if name.startswith(prefixes):
            constants.update(_compiled_in(module))
    return constants


def is_provenance(value: object, compiled: Mapping[int, object]) -> bool:
    """Return whether *value* can prove a relay by identity: built at run time, never empty or interned.

    A constant of compiled code (*compiled*, by id) is refused: CPython shares one equal constant across the
    functions of a module, so two independent constructions can hold the same object.
    """
    if compiled.get(id(value)) is value:
        return False
    if isinstance(value, str):
        return bool(value) and sys.intern("".join(list(value))) is not value
    return isinstance(value, tuple) and bool(value)


class Recorder:
    """Observe every construction of the recorded classes from a product frame while entered.

    Args:
        translations: ``finding code -> rule``, which a ``Finding`` relay's rule must match.
        prefixes: the module-name prefixes that are product frames.
        index: ``module -> its index``; :func:`index_module` over the module's own source by default.
    """

    def __init__(
        self,
        translations: Mapping[str, str],
        *,
        prefixes: tuple[str, ...] = _PRODUCT,
        index: Callable[[str], _ModuleIndex] = _product_index,
    ) -> None:
        self.translations = translations
        self.prefixes = prefixes
        self.index = index
        self.refusals: list[str] = []
        self._records: list[tuple[object, Observation]] = []
        self._saved: dict[str, Callable[..., None]] = {}
        self._compiled: dict[int, object] = {}
        self._modules = 0

    @property
    def observations(self) -> list[Observation]:
        """Return the observations in construction order."""
        return [observation for _record, observation in self._records]

    def __enter__(self) -> Recorder:
        self._saved = {name: cls.__init__ for name, cls in RECORDED.items()}
        for name, cls in RECORDED.items():
            cls.__init__ = self._wrap(name, self._saved[name])  # type: ignore[misc]
        return self

    def __exit__(self, *exc: object) -> None:
        for name, cls in RECORDED.items():
            cls.__init__ = self._saved[name]  # type: ignore[misc]

    def _wrap(self, kind: str, original: Callable[..., None]) -> Callable[..., None]:
        recorder = self

        def __init__(record: object, *args: Any, **kwargs: Any) -> None:
            original(record, *args, **kwargs)
            recorder._observe(kind, record, sys._getframe(1))

        return __init__

    def _product_frame(self, frame: FrameType | None) -> FrameType | None:
        while frame is not None and not str(frame.f_globals.get("__name__", "")).startswith(self.prefixes):
            frame = frame.f_back
        return frame

    def _site(self, kind: str, frame: FrameType) -> tuple[Site, str] | None:
        module = frame.f_globals["__name__"]
        positions = inspect.getframeinfo(frame, context=0).positions
        if positions is None or positions.lineno is None:
            return None
        index = self.index(module)
        start = (positions.lineno, positions.col_offset or 0)
        end = (positions.end_lineno or positions.lineno, positions.end_col_offset or 0)
        nodes = [call for call in index.calls.get(kind, []) if _contains(call, start, end)]
        if not nodes:
            return None
        node = max(nodes, key=lambda call: (call.lineno, call.col_offset))
        return (module, node.lineno, node.col_offset), index.functions[node]

    def _observe(self, kind: str, record: Any, caller: FrameType) -> None:
        frame = self._product_frame(caller)
        if frame is None:
            return
        located = self._site(kind, frame)
        if located is None:
            info = inspect.getframeinfo(frame, context=0)
            self.refusals.append(
                f"{kind} constructed at {frame.f_globals['__name__']}:{info.positions}, in no call node"
            )
            return
        site, function = located
        rule = record.code if kind == FINDING else record.rule
        subjects = getattr(record, "subjects", ())
        relayed = self._relayed(kind, record)
        forwarded = relayed if relayed is not None and relayed.kind == FINDING else None
        observation = Observation(
            kind=kind,
            rule=rule,
            layers=frozenset(subject.layer for subject in subjects),
            subjects=len(subjects),
            call_site=site,
            scan_site=forwarded.call_site if forwarded else site,
            function=forwarded.function if forwarded else function,
            minter=relayed.minter if relayed is not None else minting_frame(frame, rule).f_code,
            relay_of=relayed,
        )
        self._records.append((record, observation))

    def _relayed(self, kind: str, record: Any) -> Observation | None:
        """Return the observation *record* forwards, proved by the identity of a forwarded value."""
        if kind != ISSUE:
            return None
        if len(sys.modules) != self._modules:
            self._modules = len(sys.modules)
            self._compiled = compiled_constants(self.prefixes)
        message = is_provenance(record.message, self._compiled)
        subjects = is_provenance(record.subjects, self._compiled)
        for earlier, observation in self._records:
            if observation.kind == RESULT and message and earlier.reason is record.message:
                if earlier.rule == record.rule:
                    return observation
            if observation.kind == FINDING and subjects and earlier.subjects is record.subjects:
                if self.translations.get(earlier.code) == record.rule:
                    return observation
        return None


def _rows() -> dict[str, tuple[Witness, ...]]:
    from rule_witnesses_components import COMPONENT_WITNESSES
    from rule_witnesses_composition import COMPOSITION_WITNESSES
    from rule_witnesses_runtime import RUNTIME_WITNESSES
    from rule_witnesses_types import TYPE_WITNESSES

    return {**TYPE_WITNESSES, **COMPONENT_WITNESSES, **COMPOSITION_WITNESSES, **RUNTIME_WITNESSES}


#: ``rule -> its rows``, the rule without its ``rule:`` prefix.
WITNESSES: Mapping[str, tuple[Witness, ...]] = MappingProxyType(_rows())


def cross_element_rules(contract: Mapping[str, Any]) -> dict[str, frozenset[str]]:
    """Return ``rule -> the layers its appliesTo names``, over the contract's cross-element rules."""
    return {
        rule["id"][len("rule:") :]: frozenset(entry.split(":", 1)[1].split(".")[0] for entry in rule["appliesTo"])
        for rule in rules_of(contract, "cross-element")
    }


#: :func:`unknown_key_scope_failures`' reason for a layer ``appliesTo`` names and the registry does not open.
NAMED_NOT_OPEN = "named-not-open"

#: :func:`unknown_key_scope_failures`' reason for a layer the registry opens and ``appliesTo`` does not name.
OPEN_NOT_NAMED = "open-not-named"

#: :func:`unknown_key_scope_failures`' reason for the same layers named in another order.
ORDER = "order"


def unknown_key_scope_failures(contract: Mapping[str, Any], registry: ModelRegistry) -> list[tuple[str | None, str]]:
    """Return how ``model.unknown-key``'s ``appliesTo`` differs from *registry*'s open layers, as ``(layer, reason)``.

    ``(layer, NAMED_NOT_OPEN)`` per layer ``appliesTo`` names and *registry* does not open, ``(layer, OPEN_NOT_NAMED)``
    per open layer it does not name, and, when the two sets agree, ``(None, ORDER)`` when their orders differ; ``[]``
    when they are equal.
    """
    named = list(unknown_key_applies_to(contract))
    opened = list(registry.open_layer_names)
    failures: list[tuple[str | None, str]] = [(layer, NAMED_NOT_OPEN) for layer in named if layer not in opened]
    failures += [(layer, OPEN_NOT_NAMED) for layer in opened if layer not in named]
    if not failures and named != opened:
        failures.append((None, ORDER))
    return failures


@contextmanager
def _model_copy() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / "model"
        shutil.copytree(BASIC_MODEL, root)
        yield root


def run_witness(row: Witness, translations: Mapping[str, str]) -> tuple[Observation, ...]:
    """Run *row* on its own copy of the base model and return what the recorder observed."""
    with _model_copy() as root:
        row.build(root)
        with (row.context or nullcontext)(), Recorder(translations) as recorder:
            check_cross_layer_consistency(root, None)
    if recorder.refusals:
        raise UnmappedConstruction("; ".join(recorder.refusals))
    return tuple(recorder.observations)


def _nothing(_root: Path) -> None:
    """Leave the base model as it is."""


#: The untouched base, run as a row.
BASE = Witness(build=_nothing, layers=frozenset())


@functools.cache
def translations() -> Mapping[str, str]:
    """Return ``finding code -> rule`` from the binding's table rules."""
    return MappingProxyType(_rule_translations(load_binding()))


@functools.cache
def observe() -> Mapping[tuple[str, int], tuple[Observation, ...]]:
    """Return every row's observations, keyed ``(rule, row index)``, each row run once per process."""
    return MappingProxyType(
        {
            (rule, index): run_witness(row, translations())
            for rule, rows in WITNESSES.items()
            for index, row in enumerate(rows)
        }
    )


Reading = tuple[frozenset[str], frozenset[str] | None]


@functools.cache
def shipped_site_readings() -> Mapping[Site, Reading]:
    """Return the scan's reading per emission site over the shipped contract and binding, once per process.

    ``(module, line, column) -> (rules, layers)``, built from the scan's own API as ``emission_layers()`` builds
    its fold, in the scan's order; ``layers`` is ``scan.layers(subjects)``, ``None`` for a site it cannot read.
    """
    contract, binding = load_contract(), load_binding()
    declared = set(cross_element_rules(contract))
    declared_layers = frozenset(layer["name"] for layer in contract["layers"])
    # The shipped registry, not the one in effect: this reading is cached for the process, so a first call under
    # `use_registry(copy)` would otherwise fix a copy's open layers for every later caller. `emission_layers()` is
    # not cached, and its default follows the registry in effect.
    open_layers = frozenset(production_registry().open_layer_names)
    translation = _rule_translations(binding)
    readings: dict[Site, Reading] = {}
    for module_name in emission_modules(binding, contract):
        module = importlib.import_module(module_name)
        scan = EmissionScan(
            inspect.getsource(module),
            vars(module),
            declared_layers=declared_layers,
            open_layers=open_layers,
            field_layers=field_layers(contract),
        )
        for call in scan.sites():
            subjects = EmissionScan.keyword(call, "subjects")
            if isinstance(subjects, ast.Attribute) and subjects.attr == "subjects":
                continue
            own = scan.keyword_strings(call)
            identified = _identified(own or set(), translation, declared)
            if own is not None and not identified:
                identified = _identified(scan.table_strings(call), translation, declared)
            key = (module_name, call.lineno, call.col_offset)
            assert key not in readings, f"two emission sites share {key}"
            readings[key] = (frozenset(identified), scan.layers(subjects))
    return MappingProxyType(readings)


def fold_readings(readings: Mapping[Site, Reading]) -> dict[str, list[frozenset[str] | None]]:
    """Return *readings* in ``emission_layers()``' shape: ``rule id -> one entry per site``."""
    folded: dict[str, list[frozenset[str] | None]] = {}
    for (module, line, _column), (rules, layers) in readings.items():
        keys = [f"rule:{rule}" for rule in sorted(rules)] or [f"unattributed:{module}:{line}"]
        for key in keys:
            folded.setdefault(key, []).append(layers or None)
    return folded


def _where(site: Site) -> str:
    return f"{site[0]}:{site[1]}:{site[2]}"


def scan_parity_failures(readings: Mapping[Site, Reading], observed: Iterable[Observation]) -> list[str]:
    """Return every site where the scan's reading and the observed issues disagree.

    The observed side is the ``ConsistencyIssue`` observations whose scan site lies in a module the readings
    cover, keyed by scan site.
    """
    modules = {site[0] for site in readings}
    fired: dict[Site, tuple[set[str], set[str]]] = {}
    for observation in observed:
        if observation.kind == ISSUE and observation.scan_site[0] in modules:
            rules_at, layers_at = fired.setdefault(observation.scan_site, (set(), set()))
            rules_at.add(observation.rule)
            layers_at.update(observation.layers)
    failures: list[str] = []
    for site, (read_rules, read_layers) in readings.items():
        where = _where(site)
        rules_at, layers_at = fired.get(site, (set(), set()))
        if read_layers is None:
            failures.append(f"the scan cannot read the subjects at {where}")
        failures += [
            f"rule {rule} is attributed at {where}, which no row fires there" for rule in sorted(read_rules - rules_at)
        ]
        failures += [
            f"rule {rule} is fired at {where}, which the scan does not attribute to it"
            for rule in sorted(rules_at - read_rules)
        ]
        failures += [
            f"the scan reads layer {layer} at {where}, which no row fires"
            for layer in sorted((read_layers or set()) - layers_at)
        ]
        failures += [
            f"layer {layer} is fired at {where}, which the scan does not read"
            for layer in sorted(layers_at - (read_layers or set()))
        ]
    failures += [
        f"site {_where(site)} is fired and not read by the scan" for site in sorted(set(fired) - set(readings))
    ]
    return failures


def call_nodes() -> dict[Site, str]:
    """Return every ``ConsistencyIssue`` call node of the validator and every ``Finding`` one of resource analysis."""
    nodes: dict[Site, str] = {}
    for module in (*(each.__name__ for each in validator_package.modules()), resource_analysis.__name__):
        kind = FINDING if module == resource_analysis.__name__ else ISSUE
        for call in _product_index(module).calls.get(kind, []):
            nodes[(module, call.lineno, call.col_offset)] = kind
    return nodes


def row_failures(rule: str, row: Witness, observed: Iterable[Observation], applies: frozenset[str]) -> list[str]:
    """Return why *row* does not witness *rule*: no subjected firing, or layers other than the row's exactly."""
    mine = [
        observation
        for observation in observed
        if observation.kind == ISSUE
        and observation.rule == rule
        and (row.site is None or (observation.scan_site[0], observation.function) == row.site)
    ]
    if not mine:
        return [f"{rule} does not fire on its row"]
    failures = [f"{rule} fires with no subject at {_where(each.call_site)}" for each in mine if not each.subjects]
    layers = frozenset().union(*(each.layers for each in mine))
    if layers != row.layers:
        failures.append(f"{rule} reports at {sorted(layers)}, its row says {sorted(row.layers)}")
    failures += [
        f"{rule}'s row names layer {layer}, which its appliesTo does not" for layer in sorted(row.layers - applies)
    ]
    return failures


def base_failures(observed: Iterable[Observation]) -> list[str]:
    """Return every finding the untouched base model fires."""
    return [
        f"the base fires {each.rule} at {_where(each.call_site)}" for each in observed if each.kind in (ISSUE, FINDING)
    ]


def inventory_failures(witnesses: Mapping[str, Iterable[object]], declared: Iterable[str]) -> list[str]:
    """Return every declared rule with no row, every row that is no ``Witness``, and every undeclared rule."""
    rows = {rule: tuple(each) for rule, each in witnesses.items()}
    witnessed = {rule for rule, each in rows.items() if each}
    declared = set(declared)
    return (
        [f"{rule} has no witness row" for rule in sorted(declared - witnessed)]
        + [
            f"{rule}'s row {index} is no Witness"
            for rule, each in sorted(rows.items())
            for index, row in enumerate(each)
            if not isinstance(row, Witness)
        ]
        + [f"{rule} has a row and is no cross-element rule" for rule in sorted(set(rows) - declared)]
    )


def unreached_nodes(nodes: Iterable[Site], observed: Iterable[Observation]) -> list[str]:
    """Return every call node no observation was constructed at."""
    reached = {each.call_site for each in observed}
    return [f"no row reaches the call node at {_where(node)}" for node in sorted(set(nodes) - reached)]


def outside_inventory(observed: Iterable[Observation], declared: Iterable[str]) -> list[str]:
    """Return every issue rule observed that the declared inventory does not hold."""
    rules = {each.rule for each in observed if each.kind == ISSUE}
    return [f"a row fires {rule}, which the inventory does not declare" for rule in sorted(rules - set(declared))]


#: The tables a rule is picked from at run time: ``(module, name)``. A rule a table holds is bound to its row.
RULE_TABLES = (
    ("swcraft_tools.validator.hardware", "_RESOURCE_FINDING_RULES"),
    ("swcraft_tools.validator.connectors", "_UNRESOLVED_ENDPOINT_RULES"),
)


def _nested_codes(code: CodeType) -> set[CodeType]:
    """Return *code* and every code object nested in it."""
    codes = {code}
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            codes |= _nested_codes(constant)
    return codes


def minting_failures(
    contract: Mapping[str, Any], binding: Mapping[str, Any], observed: Iterable[Observation]
) -> list[str]:
    """Return every callable-bound rule minted outside its bound callable or the code nested in it.

    A minting event is an observed issue or compatibility result of the rule; a relay carries the minter of the
    record it forwards. A rule no row mints fails too.
    """
    minters: dict[str, set[CodeType]] = {}
    for observation in observed:
        if observation.kind in (ISSUE, RESULT):
            minters.setdefault(observation.rule, set()).add(observation.minter)
    failures: list[str] = []
    for rule in sorted(cross_element_rules(contract)):
        bound = binding["rules"].get(f"rule:{rule}")
        if bound is None:
            failures.append(f"{rule} has no binding entry")
            continue
        if "callable" not in bound:
            continue
        owner = inspect.unwrap(getattr(importlib.import_module(bound["module"]), bound["callable"]))
        if rule not in minters:
            failures.append(f"{rule} is minted nowhere a row reaches")
        outside = {code.co_qualname for code in minters.get(rule, set()) - _nested_codes(owner.__code__)}
        failures += [f"{rule} is minted in {name}, not in its bound {bound['callable']}" for name in sorted(outside)]
    return failures


def table_row_failures(binding: Mapping[str, Any]) -> list[str]:
    """Return every rule a table of :data:`RULE_TABLES` holds that the binding does not bind to that table's row."""
    failures: list[str] = []
    for module, name in RULE_TABLES:
        for key, rule in getattr(importlib.import_module(module), name).items():
            if binding["rules"].get(f"rule:{rule}") != {"module": module, "table": name, "key": key}:
                failures.append(f"{rule} is picked from {name}[{key!r}] and not bound to that row")
    return failures
