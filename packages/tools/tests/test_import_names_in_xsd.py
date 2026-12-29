"""Every AUTOSAR name the ARXML import's code states exists in a licensed schema of a release SWCraft writes.

The import names tags as strings (``ar_tag("PERIOD")``); a tag AUTOSAR does not have reads nothing, and the value is
lost without a word. The names are collected at test time, by AST, from ``arxml_reader/``, ``arxml_import/`` and
``component_exchange/``, and from each module-level constant those trees import from another ``swcraft_tools``
module (re-exports followed). Each name takes a kind from its place, and the pools are separate: a tag is looked up
among the schemas' element names, an attribute among attribute names, an enumeration value among enumeration
values (:class:`Pools`). The reader reads any file in the ``r4.0`` namespace, a later release's too, but it maps
what it reads onto a model the writer writes at 4.2.2 or 4.3.0, so the schemas of the releases ``ArxmlVersion``
names are the ones that count; a name in one of them passes.

What this does not reach:

- a real name in the wrong place passes: the check is existence in the pool, never the parent or content model;
- a name whose place says nothing (a table, a set, an argument) is checked against element names, attribute names
  and enumeration values at once; the ``DEST`` enumerations list the abstract classes, so one such class passes there;
- a single upper-case word only in a comparison or a literal collection, ``__all__`` aside; elsewhere it cannot be
  told from SWCraft's own words, and the reader's report codes (``F13``) are skipped by their shape;
- a name held only by a variable, a parameter, a function's body in another module, a comment or a docstring;
  of a name composed at run time, only the constant parts;
- a ``CATEGORY`` value: the schemas type ``CATEGORY`` as a free string, so such a name passes only when
  :data:`NOT_IN_A_SCHEMA` lists it, and the test cannot tell a right one from a wrong one;
- a name only a later release has fails, and goes on the list with its reason.
"""

from __future__ import annotations

import ast
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import swcraft_tools
import xsd_support
from swcraft_tools.arxml_version import ArxmlVersion

SOURCE_ROOT = Path(swcraft_tools.__file__).resolve().parent
IMPORT_TREES = ("arxml_reader", "arxml_import", "component_exchange")

ELEMENT = "element"
ATTRIBUTE = "attribute"
ENUMERATION = "enumeration"
CATEGORY = "category"
PREFIX = "prefix"
SUFFIX = "suffix"
INFIX = "infix"
ANY = "any"

_NAME = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*")
_CATEGORY_NAME = re.compile(r"[A-Z][A-Z0-9]*(?:[-_][A-Z0-9]+)*")
_TOKEN = re.compile(r"(?<![\[A-Za-z0-9_-])[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+(?![A-Za-z0-9_-])")
_FRAGMENT = re.compile(r"-?[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-?")
_XS = "{http://www.w3.org/2001/XMLSchema}"
_COLLECTIONS = (ast.Tuple, ast.List, ast.Set, ast.Dict)
#: The reader's own report codes (``F13``), the values of its reporting tables; AUTOSAR has no name of that shape.
_REPORT_CODE = re.compile(r"F[0-9]+")

_CATEGORY_VALUE = "a CATEGORY value of the TPS; the schemas type CATEGORY as a free string"
_SIGNATURE_ROW = "a row label of the merge verdict's element signature, compared only with another signature's"
_REPORT_WORDS = "an import report's own words, never read from a file"
_OWN_MARKER = "a SWCraft capability marker: an SD value in SWCraft's own SDG, which no schema names"
_NUMBER_TEXT = "a number's spelling the reader compares case-folded (not a number, infinity), not a name"
_TYPE_NAME = "the XSD type a closed reporting table is keyed by; type names are in no pool, so a tag cannot pass as one"

#: Names that are rightly in no schema, each with the kind its sites have and why. An entry no site of that kind
#: needs fails as stale; the same name at a site of another kind is checked as any other.
NOT_IN_A_SCHEMA: dict[tuple[str, str], str] = {
    **{
        (name, CATEGORY): _CATEGORY_VALUE
        for name in ("ARRAY", "DATA_REFERENCE", "LINEAR", "STRUCTURE", "TEXTTABLE", "TYPE_REFERENCE", "UNION", "VALUE")
    },
    ("STRUCTURE", ANY): _CATEGORY_VALUE,
    ("TEXTTABLE", ANY): _CATEGORY_VALUE,
    **{
        (name, ANY): _SIGNATURE_ROW
        for name in (
            "ASSEMBLY-SW-CONNECTORS",
            "DELEGATION-SW-CONNECTORS",
            "INTER-RUNNABLE-VARIABLES",
            "SCALE-COUNT",
            "SI-RELATION",
            "RULES",
        )
    },
    ("ACCESS-POINTS", ANY): _OWN_MARKER,
    ("DATA-TYPES", ANY): _OWN_MARKER,
    ("NAN", ENUMERATION): _NUMBER_TEXT,
    ("INF", ANY): _NUMBER_TEXT,
    ("R-MODE-IN-ATOMIC-SWC-INSTANCE-REF", ANY): _TYPE_NAME,
    ("R-VARIABLE-IN-ATOMIC-SWC-INSTANCE-REF", ANY): _TYPE_NAME,
    **{(name, ANY): _REPORT_WORDS for name in ("DATA-TYPE", "CALL-RETURNED", "DATA-RECEIVED", "CREATED", "REUSED")},
}

#: Below these the collection is broken, not the code clean: about half of what it finds today.
COLLECTION_FLOORS = {ELEMENT: 90, ATTRIBUTE: 4, ENUMERATION: 6, ANY: 150}
#: The fewest modules outside the import trees whose constants the collection must reach (six today).
SHARED_MODULE_FLOOR = 3


@dataclass(frozen=True)
class Site:
    """One name the code states: where, the name, and the kind its place gives it."""

    module: str
    line: int
    name: str
    kind: str


@dataclass(frozen=True)
class Pools:
    """The names a set of schemas declares, one pool per kind: element names, attribute names, enumeration values."""

    elements: frozenset[str]
    attributes: frozenset[str]
    enumerations: frozenset[str]

    def holds(self, site: Site) -> bool:
        """Whether the pool of *site*'s kind holds its name."""
        named = self.elements | self.enumerations
        if site.kind == ELEMENT:
            return site.name in self.elements
        if site.kind == ATTRIBUTE:
            return site.name in self.attributes
        if site.kind == ENUMERATION:
            return site.name in self.enumerations
        if site.kind == PREFIX:
            return any(name.startswith(site.name) for name in named)
        if site.kind == SUFFIX:
            return any(name.endswith(site.name) for name in named)
        if site.kind == INFIX:
            return any(site.name in name for name in named)
        if site.kind == ANY:
            return site.name in named or site.name in self.attributes
        return False  # CATEGORY: no schema enumerates it


def read_pools(paths: list[str]) -> Pools:
    """Return the union of the pools of the schemas at *paths*."""
    elements: set[str] = set()
    attributes: set[str] = set()
    enumerations: set[str] = set()
    for path in paths:
        for node in ET.parse(path).getroot().iter():
            local = node.tag.removeprefix(_XS)
            if local == "enumeration":
                enumerations.add(node.get("value", ""))
            elif local == "element" and node.get("name"):
                elements.add(node.get("name", ""))
            elif local == "attribute" and node.get("name"):
                attributes.add(node.get("name", ""))
    return Pools(frozenset(elements), frozenset(attributes), frozenset(enumerations))


# -- the collection ----------------------------------------------------------------------------------------------


def _identifier(node: ast.AST | None) -> str:
    """The name a compared expression ends in: ``tag`` for ``shape.tag``, ``local_tag`` for ``local_tag(x)``."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _identifier(node.value)
    if isinstance(node, ast.BoolOp):
        return _identifier(node.values[0])
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id in ("set", "frozenset", "str") and node.args:
            return _identifier(node.args[0])
        if isinstance(func, ast.Name) and func.id == "declared_text" and len(node.args) > 1:
            return "category" if _identifier(node.args[1]) == "CATEGORY" else "text"
        if isinstance(func, ast.Attribute) and func.attr in ("strip", "upper", "lower", "casefold"):
            return _identifier(func.value)
        return _identifier(func)
    return ""


def _kind_of_partner(partner: ast.AST) -> str:
    """The kind a name compared with *partner* has."""
    ident = _identifier(partner)
    if ident in ("local_tag", "tag", "kind", "form") or ident.endswith("_tag"):
        return ELEMENT
    if ident == "attrib":
        return ATTRIBUTE
    if ident.endswith("category"):
        return CATEGORY
    if ident in ("text", "literal") or ident.endswith(("interval", "dest", "semantics", "policy", "direction")):
        return ENUMERATION
    return ANY


class _Collector(ast.NodeVisitor):
    """The sites of one module, or of one assignment of it."""

    def __init__(self, module: str, tree: ast.AST) -> None:
        self.module = module
        self.parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        self.sites: list[Site] = []

    def add(self, node: ast.AST, name: str, kind: str) -> None:
        self.sites.append(Site(self.module, getattr(node, "lineno", 0), name, kind))

    def visit_Constant(self, node: ast.Constant) -> None:
        parent = self.parents.get(node)
        if not isinstance(node.value, str) or isinstance(parent, ast.Expr):
            return
        if isinstance(parent, ast.JoinedStr) or isinstance(parent, ast.BinOp):
            self._fragment(node, node.value)
            return
        self._whole(node, node.value)

    def _whole(self, node: ast.Constant, value: str) -> None:
        if value.startswith("@") and _NAME.fullmatch(value[1:]):
            self.add(node, value[1:], ATTRIBUTE)
            return
        kind, holder, place = self._kind(node)
        if kind == CATEGORY and _CATEGORY_NAME.fullmatch(value):
            self.add(node, value, CATEGORY)
        elif kind in (PREFIX, SUFFIX) and _FRAGMENT.fullmatch(value):
            self.add(node, value, kind)
        elif _NAME.fullmatch(value):
            if kind == ANY and "-" not in value and not self._a_word_in_a_name_place(holder, place):
                return
            if _REPORT_CODE.fullmatch(value):
                return
            self.add(node, value, kind)
        else:
            for token in _TOKEN.findall(value):
                self.add(node, token, ANY)

    def _fragment(self, node: ast.Constant, value: str) -> None:
        if value.startswith("@") and _NAME.fullmatch(value[1:]):
            self.add(node, value[1:], ATTRIBUTE)
        elif _FRAGMENT.fullmatch(value) and value.startswith("-") != value.endswith("-"):
            self.add(node, value, SUFFIX if value.startswith("-") else PREFIX)
        else:
            for token in _TOKEN.findall(value):
                self.add(node, token, ANY)

    def _kind(self, node: ast.AST) -> tuple[str, ast.AST, ast.AST | None]:
        """The kind *node*'s place gives it, the literal collection holding it (or *node*), and that one's parent."""
        holder: ast.AST = node
        parent = self.parents.get(node)
        while isinstance(parent, _COLLECTIONS):
            holder, parent = parent, self.parents.get(parent)
        if isinstance(parent, ast.Call):
            return self._kind_in_call(parent, holder), holder, parent
        if isinstance(parent, ast.Compare):
            return self._kind_in_compare(parent, holder), holder, parent
        if isinstance(parent, ast.comprehension) and self._iterated_into_ar_tag(parent):
            return ELEMENT, holder, parent
        return ANY, holder, parent

    def _kind_in_call(self, call: ast.Call, holder: ast.AST) -> str:
        func = call.func
        if isinstance(func, ast.Name) and func.id == "ar_tag":
            return ELEMENT
        if isinstance(func, ast.Attribute) and func.attr == "get" and len(call.args) == 1 and call.args[0] is holder:
            return ATTRIBUTE
        if isinstance(func, ast.Attribute) and func.attr in ("startswith", "removeprefix"):
            return PREFIX
        if isinstance(func, ast.Attribute) and func.attr in ("endswith", "removesuffix"):
            return SUFFIX
        return ANY

    def _kind_in_compare(self, compare: ast.Compare, holder: ast.AST) -> str:
        operands = [compare.left, *compare.comparators]
        partners = [operand for operand in operands if operand is not holder]
        if not partners:
            return ANY
        if holder is compare.left and isinstance(compare.ops[0], (ast.In, ast.NotIn)):
            kind = _kind_of_partner(partners[0])
            return INFIX if kind == ELEMENT and not isinstance(holder, _COLLECTIONS) else kind
        return _kind_of_partner(partners[0])

    def _iterated_into_ar_tag(self, generator: ast.comprehension) -> bool:
        comprehension = self.parents.get(generator)
        target = generator.target
        return isinstance(target, ast.Name) and any(
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "ar_tag"
            and any(isinstance(arg, ast.Name) and arg.id == target.id for arg in call.args)
            for call in ast.walk(comprehension)
            if comprehension is not None
        )

    @staticmethod
    def _a_word_in_a_name_place(holder: ast.AST, place: ast.AST | None) -> bool:
        """Whether a word sits in a comparison or a literal collection, ``__all__`` aside."""
        if isinstance(place, ast.Compare):
            return True
        exported = isinstance(place, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__all__" for target in place.targets
        )
        return isinstance(holder, _COLLECTIONS) and not exported


def collect_source(source: str, module: str) -> list[Site]:
    """Return the sites of a module's *source*; *module* only labels them."""
    tree = ast.parse(source)
    collector = _Collector(module, tree)
    collector.visit(tree)
    return collector.sites


def _module_file(module: str) -> Path | None:
    path = SOURCE_ROOT.parent.joinpath(*module.split("."))
    for candidate in (path / "__init__.py", path.with_suffix(".py")):
        if candidate.is_file():
            return candidate
    return None


def _module_name(path: Path) -> str:
    parts = path.relative_to(SOURCE_ROOT.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _absolute(module: str, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    base = module.split(".")
    if not _module_name_is_package(module):
        base = base[:-1]
    base = base[: len(base) - node.level + 1]
    return ".".join([*base, *([node.module] if node.module else [])])


def _module_name_is_package(module: str) -> bool:
    file = _module_file(module)
    return file is not None and file.name == "__init__.py"


def _shared_constant(module: str, name: str, depth: int = 0) -> tuple[str, ast.AST] | None:
    """The module-level assignment binding *name* in *module*, re-exports followed; ``None`` for anything else."""
    file = _module_file(module)
    if file is None or depth > 5:
        return None
    for statement in ast.parse(file.read_text(encoding="utf-8")).body:
        if isinstance(statement, ast.ImportFrom):
            for alias in statement.names:
                if (alias.asname or alias.name) == name:
                    return _shared_constant(_absolute(module, statement), alias.name, depth + 1)
        targets = statement.targets if isinstance(statement, ast.Assign) else []
        if isinstance(statement, ast.AnnAssign) and statement.value is not None:
            targets = [statement.target]
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            return module, statement
    return None


def _module_constants(module: str) -> dict[tuple[str, str], ast.AST]:
    """The module-level assignments of a module imported whole, by module and bound name."""
    file = _module_file(module)
    assert file is not None
    found: dict[tuple[str, str], ast.AST] = {}
    for statement in ast.parse(file.read_text(encoding="utf-8")).body:
        targets = statement.targets if isinstance(statement, ast.Assign) else []
        if isinstance(statement, ast.AnnAssign) and statement.value is not None:
            targets = [statement.target]
        for target in targets:
            if isinstance(target, ast.Name):
                found[module, target.id] = statement
    return found


def _import_modules() -> Iterator[Path]:
    for tree in IMPORT_TREES:
        yield from sorted((SOURCE_ROOT / tree).rglob("*.py"), key=lambda path: path.as_posix())


def collect() -> list[Site]:
    """Return every site of the import trees and of the shared constants they import."""
    sites: list[Site] = []
    shared: dict[tuple[str, str], ast.AST] = {}
    for path in _import_modules():
        module = _module_name(path)
        source = path.read_text(encoding="utf-8")
        sites.extend(collect_source(source, module))
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.ImportFrom):
                continue
            imported = _absolute(module, node)
            if not imported.startswith("swcraft_tools.") or imported.split(".")[1] in IMPORT_TREES:
                continue
            for alias in node.names:
                whole = f"{imported}.{alias.name}"
                if _module_file(whole) is not None and whole.split(".")[1] not in IMPORT_TREES:
                    shared |= _module_constants(whole)
                    continue
                found = _shared_constant(imported, alias.name)
                if found is not None:
                    shared[found[0], alias.name] = found[1]
    for (module, _name), statement in sorted(shared.items(), key=lambda item: item[0]):
        collector = _Collector(module, statement)
        collector.visit(statement)
        sites.extend(collector.sites)
    return sites


# -- the verdicts ------------------------------------------------------------------------------------------------


def missing_names(sites: list[Site], pools: Pools, allowed: dict[tuple[str, str], str]) -> list[Site]:
    """Return the sites whose name is neither in its kind's pool nor on *allowed* for that kind."""
    return [site for site in sites if (site.name, site.kind) not in allowed and not pools.holds(site)]


def stale_entries(sites: list[Site], pools: Pools, allowed: dict[tuple[str, str], str]) -> list[tuple[str, str]]:
    """Return the entries of *allowed* no site needs: of that kind nowhere, or in its kind's pool at every site."""
    needed = {(site.name, site.kind) for site in sites if not pools.holds(site)}
    return sorted(entry for entry in allowed if entry not in needed)


def thin_kinds(sites: list[Site], floors: dict[str, int]) -> dict[str, int]:
    """Return each kind of *floors* whose count of distinct names is below its floor, with the count."""
    counts = {kind: len({site.name for site in sites if site.kind == kind}) for kind in floors}
    return {kind: count for kind, count in counts.items() if count < floors[kind]}


@pytest.fixture(scope="module")
def pools() -> Pools:
    """The pools of every release ``ArxmlVersion`` names, or a skip (a failure under ``--require-autosar-xsd``)."""
    return read_pools([xsd_support.require_licensed_schema(version) for version in ArxmlVersion])


@pytest.fixture(scope="module")
def sites() -> list[Site]:
    return collect()


def _describe(sites: list[Site]) -> str:
    return "\n".join(f"  {site.module}:{site.line} {site.kind} {site.name!r}" for site in sites)


# -- the gate ----------------------------------------------------------------------------------------------------


def test_every_name_the_import_states_is_in_a_schema(sites: list[Site], pools: Pools) -> None:
    missing = missing_names(sites, pools, NOT_IN_A_SCHEMA)
    assert not missing, "names in no licensed schema of their kind:\n" + _describe(missing)


def test_no_entry_of_the_list_is_stale(sites: list[Site], pools: Pools) -> None:
    assert stale_entries(sites, pools, NOT_IN_A_SCHEMA) == []


def _shared_modules(sites: list[Site]) -> set[str]:
    return {site.module for site in sites if site.module.split(".")[1] not in IMPORT_TREES}


def test_the_collection_finds_what_the_code_states(sites: list[Site]) -> None:
    assert thin_kinds(sites, COLLECTION_FLOORS) == {}
    assert len(_shared_modules(sites)) >= SHARED_MODULE_FLOOR, sorted(_shared_modules(sites))


# -- the gate can fail -------------------------------------------------------------------------------------------

_PLANTED = """
from swcraft_tools.arxml_reader.model import ar_tag, local_tag

_PERIOD = ar_tag("PERIODE")


def read(el, interval):
    if el.get("DESTINATION") is None and interval == "CLOSD" and local_tag(el.tag) == "SHORT-NAME":
        return el.find(ar_tag("SHORT-NAME"))
    return None
"""


def test_a_wrong_tag_attribute_and_enumeration_value_each_fail(pools: Pools) -> None:
    missing = {(site.name, site.kind) for site in missing_names(collect_source(_PLANTED, "planted"), pools, {})}
    assert missing == {("PERIODE", ELEMENT), ("DESTINATION", ATTRIBUTE), ("CLOSD", ENUMERATION)}


def test_a_real_name_of_another_kind_fails(pools: Pools) -> None:
    """A tag compared as an interval value is not an enumeration value, though the schema holds it as a tag."""
    sites = collect_source('def f(interval):\n    return interval == "SHORT-NAME"\n', "planted")
    assert [(site.name, site.kind) for site in missing_names(sites, pools, {})] == [("SHORT-NAME", ENUMERATION)]


def test_a_composed_name_fails_by_its_fragment(pools: Pools) -> None:
    source = 'def f(base, tag):\n    return ar_tag(f"{base}-REFX") if tag.startswith("XYZ-") else None\n'
    missing = {(site.name, site.kind) for site in missing_names(collect_source(source, "planted"), pools, {})}
    assert missing == {("-REFX", SUFFIX), ("XYZ-", PREFIX)}


def test_a_word_in_a_table_fails() -> None:
    """A misspelt single word is caught in a set, a dict value, and a comparison whose partner says nothing."""
    source = '_WCET = {"GROS": 1, "NET": 2}\n_TAG = {"UNIT": "UNITT"}\n\ndef f(name):\n    return name != "DESTT"\n'
    names = {(site.name, site.kind) for site in collect_source(source, "planted")}
    assert {("GROS", ANY), ("UNITT", ANY), ("DESTT", ANY)} <= names


def test_a_listed_name_at_another_kind_fails(pools: Pools) -> None:
    """The list excuses a name at the kind it names; the same name read as a tag is checked."""
    sites = collect_source('def f(el):\n    return el.find(ar_tag("SCALE-COUNT"))\n', "planted")
    assert [(site.name, site.kind) for site in missing_names(sites, pools, NOT_IN_A_SCHEMA)] == [
        ("SCALE-COUNT", ELEMENT)
    ]


def test_a_type_name_is_no_tag(pools: Pools) -> None:
    """An XSD type name that is neither an element nor an enumeration value does not pass as a name in a table."""
    sites = collect_source('_TABLE = {"R-MODE-IN-ATOMIC-SWC-INSTANCE-REF": "read"}\n', "planted")
    assert [(site.name, site.kind) for site in missing_names(sites, pools, {})] == [
        ("R-MODE-IN-ATOMIC-SWC-INSTANCE-REF", ANY)
    ]


def test_a_stale_entry_fails(sites: list[Site], pools: Pools) -> None:
    planted = {("SHORT-NAME", ELEMENT): "in the schema", ("NO-SUCH-NAME-ANYWHERE", ANY): "collected nowhere"}
    planted[("SCALE-COUNT", ELEMENT)] = "needed, but at another kind"
    assert stale_entries(sites, pools, {**NOT_IN_A_SCHEMA, **planted}) == sorted(planted)


def test_an_empty_or_thin_collection_fails() -> None:
    assert thin_kinds([], COLLECTION_FLOORS) == dict.fromkeys(COLLECTION_FLOORS, 0)
    planted = collect_source(_PLANTED, "planted")
    assert set(thin_kinds(planted, COLLECTION_FLOORS)) == set(COLLECTION_FLOORS)
