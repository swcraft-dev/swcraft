"""The foreign-names gate: no Sphinx-Needs module names a name of the declared table outside it.

The names are every string the loader's table declares (``SPHINX_NEEDS``) but its release and the groups'
names and sources. A string literal equal to one of them is a finding in a scanned module when it is used as a
key (a subscript, the first argument of a ``.get`` call, a key of a dictionary literal) or bound to a name at
module or class level, alone or in a tuple, list or set literal. A site that must name one is listed in
:data:`ALLOW_LIST` with its reason, and a listed site that no longer holds its value fails.

What it does not reach: a name built from parts at run time; a foreign name the table does not hold; the
envelope keys held as Pydantic attribute names, and the ``field_validator`` arguments that repeat them; a key
read any other way (``in``, ``pop``, ``setdefault``); a bare literal elsewhere, a call argument or an f-string
part included; a docstring or a comment, which may name the format; the JSON schema files; the modules outside
the requirements interchange; the loader, which is not scanned; a module that takes a name through a scanned
module's re-export, which the reader check below does not see as a reader; and a test or fixture.
"""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from repo_paths import REPO_ROOT
from swcraft_tools.sphinx_needs_format import SPHINX_NEEDS

PACKAGE_ROOT = REPO_ROOT / "packages" / "tools" / "src" / "swcraft_tools"

#: The modules of the Sphinx-Needs interchange, package-relative.
SCANNED_MODULES = (
    "requirements_import.py",
    "requirements_interchange.py",
    "requirements_answers.py",
    "requirements_survey.py",
    "requirements_sources.py",
    "writer/needs_export.py",
    "trace.py",
)

#: The one module that may spell the table's names: it reads them.
LOADER = "sphinx_needs_format.py"
_LOADER_NAME = Path(LOADER).stem
_LOADER_MODULE = f"swcraft_tools.{_LOADER_NAME}"

#: The shortest reason an exemption may carry: a sentence saying why the site names the value, never a label.
_SHORTEST_REASON = 40

#: The table's fields that hold prose about a name, never a name.
_PROSE_FIELDS = frozenset({"release", "group", "source"})

_CONTAINERS = (ast.Tuple, ast.List, ast.Set)


def _strings(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {name for key, item in value.items() if key not in _PROSE_FIELDS for name in _strings(item)}
    if isinstance(value, list):
        return {name for item in value for name in _strings(item)}
    return {value} if isinstance(value, str) else set()


#: Every name the table declares.
TABLE_NAMES = frozenset(_strings(SPHINX_NEEDS.model_dump(mode="json")))


@dataclass(frozen=True)
class Finding:
    """One literal of the table in a judged place; *qualname* is the enclosing definitions, ``""`` at top level."""

    module: str
    qualname: str
    value: str
    place: str

    def __str__(self) -> str:
        return f"{self.module}::{self.qualname or '<module>'} names {self.value!r} as {self.place}"


@dataclass(frozen=True)
class Exemption:
    """A site allowed to name *value* exactly *count* times, keyed by its enclosing definition, never a line."""

    module: str
    qualname: str
    value: str
    reason: str
    count: int = 1


_OWN_FIELD = (
    "a key of the dictionary that builds SWCraft's own model, so the word is SWCraft's field name; "
    "the need's key it was read from is the answers' or the table's"
)
_ANSWER_NAME = (
    "a key of the requirements_import block in swcraft.yaml, SWCraft's own name for an answer; "
    "the need key that answer names is the team's, never this word"
)
_PYDANTIC_ERROR = "a key of Pydantic's error details (ErrorDetails), whose 'type' is Pydantic's, not a need's"

ALLOW_LIST: tuple[Exemption, ...] = (
    Exemption("requirements_import.py", "_requirement_from_need", "id", _OWN_FIELD),
    Exemption("requirements_import.py", "_requirement_from_need", "title", _OWN_FIELD),
    Exemption("requirements_import.py", "_stub_requirement", "id", _OWN_FIELD),
    Exemption("requirements_import.py", "_stub_requirement", "title", _OWN_FIELD),
    Exemption(
        "requirements_import.py",
        "_compared",
        "title",
        "a key of the requirement's compared fields, by SWCraft's field names; no need is read there",
    ),
    Exemption(
        "requirements_interchange.py",
        "",
        "title",
        "KEY_FATES names what becomes of a key in the report's key table; its fate 'title' is SWCraft's word",
    ),
    Exemption("requirements_interchange.py", "_sentence", "type", _PYDANTIC_ERROR, count=2),
    Exemption("requirements_answers.py", "", "status", _ANSWER_NAME, count=2),
    Exemption("requirements_answers.py", "", "project", _ANSWER_NAME),
    Exemption("requirements_answers.py", "_source_document", "project", _ANSWER_NAME),
    Exemption(
        "requirements_import.py",
        "",
        "status",
        "a key of the questions report's tables of what an answer offers, by SWCraft's own name of the answer: "
        "written in both tables and read once from the choices table",
        count=3,
    ),
    Exemption(
        "requirements_sources.py",
        "",
        "project",
        "the survey's and the summary's key for a file's project, SWCraft's own name in a JSON object it writes",
    ),
)


class _Scan(ast.NodeVisitor):
    def __init__(self, module: str) -> None:
        self.module = module
        self.scope: list[str] = []
        self.findings: list[Finding] = []

    def _note(self, node: ast.AST | None, place: str) -> None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in TABLE_NAMES:
            self.findings.append(Finding(self.module, ".".join(self.scope), node.value, place))

    def _scoped(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = _scoped

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        for statement in node.body:
            self._binding(statement, f"a binding of class {node.name}")
        self.generic_visit(node)
        self.scope.pop()

    def visit_Module(self, node: ast.Module) -> None:
        for statement in node.body:
            self._binding(statement, "a module-level binding")
        self.generic_visit(node)

    def _binding(self, statement: ast.stmt, place: str) -> None:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)) or statement.value is None:
            return
        bound = statement.value
        if isinstance(bound, ast.Call) and isinstance(bound.func, ast.Name) and len(bound.args) == 1:
            bound = bound.args[0]
        for node in bound.elts if isinstance(bound, _CONTAINERS) else [bound]:
            self._note(node, place)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        self._note(node.slice, "a subscript")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
            self._note(node.args[0], "a .get key")
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        for key in node.keys:
            self._note(key, "a dictionary key")
        self.generic_visit(node)


def scan(module: str, path: Path) -> list[Finding]:
    """Return the findings in the module at *path*, reported under the package-relative name *module*."""
    visitor = _Scan(module)
    visitor.visit(ast.parse(path.read_text(encoding="utf-8")))
    return visitor.findings


def beyond_the_allow_list(findings: list[Finding], allow_list: tuple[Exemption, ...] = ALLOW_LIST) -> list[str]:
    """Return the findings no entry covers, each as its sentence."""
    allowance = Counter({(entry.module, entry.qualname, entry.value): entry.count for entry in allow_list})
    reported = []
    for finding in findings:
        key = (finding.module, finding.qualname, finding.value)
        if allowance[key] > 0:
            allowance[key] -= 1
        else:
            reported.append(str(finding))
    return reported


def stale_entries(findings: list[Finding], allow_list: tuple[Exemption, ...] = ALLOW_LIST) -> list[str]:
    """Return the entries whose site holds their value another number of times than they cover."""
    held = Counter((finding.module, finding.qualname, finding.value) for finding in findings)
    return [
        f"{entry.module}::{entry.qualname} holds {entry.value!r} {held[key]} time(s), the entry covers {entry.count}"
        for entry in allow_list
        if held[key := (entry.module, entry.qualname, entry.value)] != entry.count
    ]


def _tree_findings() -> list[Finding]:
    return [finding for module in SCANNED_MODULES for finding in scan(module, PACKAGE_ROOT / module)]


def _planted(tmp_path: Path, module: str, code: str) -> list[str]:
    """Return what the gate reports on a copy of *module* with *code* appended."""
    copy = tmp_path / Path(module).name
    original = (PACKAGE_ROOT / module).read_text(encoding="utf-8")
    copy.write_text(f"{original}\n\n{code}\n", encoding="utf-8", newline="\n")
    return beyond_the_allow_list(scan(module, copy))


def _imports_the_loader(tree: ast.Module) -> bool:
    """Whether *tree* imports the loader anywhere, in any of the three spellings of an import."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == _LOADER_MODULE:
            return True
        if isinstance(node, ast.ImportFrom) and node.module == "swcraft_tools":
            if any(alias.name == _LOADER_NAME for alias in node.names):
                return True
        if isinstance(node, ast.Import) and any(alias.name == _LOADER_MODULE for alias in node.names):
            return True
    return False


class TestTheTree:
    def test_no_scanned_module_names_a_table_name_beyond_the_allow_list(self) -> None:
        assert beyond_the_allow_list(_tree_findings()) == []

    def test_every_allow_list_entry_holds_its_value_as_often_as_it_covers(self) -> None:
        assert stale_entries(_tree_findings()) == []

    def test_every_allow_list_entry_carries_a_reason(self) -> None:
        assert all(len(entry.reason) >= _SHORTEST_REASON for entry in ALLOW_LIST)

    def test_every_module_that_reads_the_table_is_scanned(self) -> None:
        readers = set()
        for path in PACKAGE_ROOT.rglob("*.py"):
            if _imports_the_loader(ast.parse(path.read_text(encoding="utf-8"))):
                readers.add(path.relative_to(PACKAGE_ROOT).as_posix())
        assert readers
        assert readers - set(SCANNED_MODULES) == set()
        assert LOADER not in SCANNED_MODULES

    @pytest.mark.parametrize(
        "spelling",
        [
            "from swcraft_tools.sphinx_needs_format import SPHINX_NEEDS",
            "from swcraft_tools import sphinx_needs_format",
            "import swcraft_tools.sphinx_needs_format",
            "import swcraft_tools.sphinx_needs_format as table",
        ],
    )
    def test_each_spelling_of_importing_the_loader_is_seen(self, spelling: str) -> None:
        assert _imports_the_loader(ast.parse(spelling))
        assert not _imports_the_loader(ast.parse("from swcraft_tools import requirements_interchange"))

    def test_the_table_names_hold_the_names_and_no_prose(self) -> None:
        assert {SPHINX_NEEDS.body_key, SPHINX_NEEDS.identity_keys.id, SPHINX_NEEDS.backlink_suffix} <= TABLE_NAMES
        assert SPHINX_NEEDS.release not in TABLE_NAMES
        assert not {group.source for group in SPHINX_NEEDS.bookkeeping} & TABLE_NAMES


class TestTheGateBites:
    @pytest.mark.parametrize(
        ("code", "place"),
        [
            ("def _planted(need):\n    return need['content']", "a subscript"),
            ("def _planted(need):\n    return need.get('content')", "a .get key"),
            ("def _planted(text):\n    return {'content': text}", "a dictionary key"),
            ("_BODY = 'content'", "a module-level binding"),
            ("_BODIES: tuple[str, ...] = ('content', 'links')", "a module-level binding"),
            ("class _Planted:\n    BODY = 'content'", "a binding of class _Planted"),
        ],
    )
    def test_a_planted_name_fails_it(self, tmp_path: Path, code: str, place: str) -> None:
        reported = _planted(tmp_path, "writer/needs_export.py", code)
        assert reported
        assert all(place in sentence for sentence in reported)

    def test_a_docstring_a_comment_and_a_bare_message_pass_it(self, tmp_path: Path) -> None:
        code = (
            "def _planted(need):\n"
            '    """Read the need\'s content."""\n'
            "    # content is the directive's body\n"
            "    print('content')\n"
            "    return f\"the need carries {'content'}\""
        )
        assert _planted(tmp_path, "requirements_interchange.py", code) == []

    def test_a_planted_name_inside_an_allowed_site_beyond_its_count_fails_it(self, tmp_path: Path) -> None:
        code = "def _sentence(error):\n    return error['type']"
        assert _planted(tmp_path, "requirements_interchange.py", code) != []

    def test_an_entry_whose_site_no_longer_holds_the_value_is_stale(self) -> None:
        gone = Exemption("trace.py", "unpublishable_link_id", "content", "a site that never named the body key")
        assert len(stale_entries(_tree_findings(), (*ALLOW_LIST, gone))) == 1

    @pytest.mark.parametrize("entry", ALLOW_LIST, ids=lambda entry: f"{entry.qualname}-{entry.value}")
    def test_dropping_an_entry_reports_its_site(self, entry: Exemption) -> None:
        reduced = tuple(item for item in ALLOW_LIST if item is not entry)
        assert len(beyond_the_allow_list(_tree_findings(), reduced)) == entry.count
