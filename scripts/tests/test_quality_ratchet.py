"""``scripts/quality_ratchet.py``: the ratchets ``lint`` runs, over planted trees.

Each metric is shown failing on growth, passing on a decrease, lowered by ``update`` and never
raised by it; the zero check and the test-rule scanner are shown firing and staying silent where
the script's docstring says they do, its documented blind spots included; the mypy reader is shown
counting, filtering to the package's own files and refusing a run that did not finish.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import node_support
import pytest
import test_no_conftest_import as conftest_scan
import test_platform_io as platform_io
from repo_paths import REPO_ROOT
from repo_scripts import dev_module, quality_ratchet_module

_Q = quality_ratchet_module()


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8", newline="\n")
    return path


def _measurement(**overrides):
    """A measurement; a metric of ``LIMITS`` given by name goes into ``limited``."""
    limited = {metric: overrides.pop(metric, {}) for metric in _Q.LIMITS}
    values = {
        "mypy": {"swcraft_tools": 10, "swcraft_mcp": 2, "swcraft_agent": 2},
        "line_citations": [],
        "test_rule": {},
        "private_crossings": {},
        "extension_source_reads": [],
    }
    values.update(overrides)
    return _Q.Measurement(limited=limited, **values)


def _baseline(**overrides):
    baseline = _Q.initial_baseline(_measurement())
    for key, value in overrides.items():
        if key == "errors":
            baseline["mypy"]["errors"] = value
        elif key == "allowlist":
            baseline["test_rule"]["allowlist"] = value
        else:
            baseline[key] = value
    return baseline


# ---------------------------------------------------------------------------
# Size and complexity, measured
# ---------------------------------------------------------------------------


def _long_function(name: str, lines: int) -> str:
    body = "".join(f"    x{index} = {index}\n" for index in range(lines - 2))
    return f"def {name}():\n{body}    return 0\n"


def _complex_function(name: str, branches: int) -> str:
    body = "".join(f"    if value == {index}:\n        return {index}\n" for index in range(branches))
    return f"def {name}(value):\n{body}    return -1\n"


class TestTheSourcesAreMeasured:
    def test_a_package_module_is_keyed_by_import_name_and_a_script_by_path(self, tmp_path):
        _write(tmp_path / "packages/tools/src/swcraft_tools/sub/__init__.py", _long_function("f", 5))
        _write(
            tmp_path / "packages/tools/src/swcraft_tools/sub/mod.py", "class C:\n    def m(self):\n        return 1\n"
        )
        _write(tmp_path / "scripts/tool.py", _long_function("main", 3))
        _write(tmp_path / "scripts/tests/test_ignored.py", _long_function("test_x", 400))
        measured = _Q.measure_sources(tmp_path)
        assert measured["function_length"] == {
            "scripts/tool.py::main": 3,
            "swcraft_tools.sub::f": 5,
            "swcraft_tools.sub.mod::C.m": 2,
        }
        assert measured["module_lines"] == {"scripts/tool.py": 3, "swcraft_tools.sub": 5, "swcraft_tools.sub.mod": 3}

    def test_a_line_ends_only_where_the_parser_ends_one(self, tmp_path):
        planted = 'BREAKS = "\x0b\x0c\x1c\x1d\x1e\x85  "  #   \nX = 1\n'
        _write(tmp_path / "scripts/tool.py", planted)
        _write(tmp_path / "scripts/tests/test_tool.py", planted)
        _write(tmp_path / "vscode_extension/src/core.ts", "const a = ' ';\nconst b = 1;\n")
        assert _Q.measure_sources(tmp_path)["module_lines"] == {"scripts/tool.py": 2}
        assert _Q.measure_test_files(tmp_path) == {"scripts/tests/test_tool.py": 2}
        assert _Q.measure_extension_modules(tmp_path) == {"vscode_extension/src/core.ts": 2}
        assert [_Q.physical_lines(text) for text in ("", "a", "a\n", "a\nb", "a\r\nb\rc\n")] == [0, 1, 1, 2, 3]

    def test_a_function_spans_its_closures_and_a_closure_is_an_entry_of_its_own(self, tmp_path):
        inner = textwrap.indent(_long_function("inner", 10), "    ")
        _write(tmp_path / "packages/tools/src/swcraft_tools/mod.py", f"def outer():\n{inner}    return inner\n")
        measured = _Q.measure_sources(tmp_path)
        assert measured["function_length"] == {
            "swcraft_tools.mod::outer": 12,
            "swcraft_tools.mod::outer.<locals>.inner": 10,
        }

    def test_a_trailing_closure_is_measured(self, tmp_path):
        # radon ends a function at its last statement that is not a nested definition, and never
        # adds a closure's complexity to its enclosing function's
        handler = textwrap.indent("@app.route\n" + _complex_function("handler", 31), "    ")
        method = textwrap.indent(f"def m(self, app):\n{handler}", "    ")
        _write(
            tmp_path / "packages/tools/src/swcraft_tools/mod.py", f"def register(app):\n{handler}\nclass C:\n{method}"
        )
        measured = _Q.measure_sources(tmp_path)
        assert measured["function_length"] == {
            "swcraft_tools.mod::register": 66,
            "swcraft_tools.mod::register.<locals>.handler": 64,
            "swcraft_tools.mod::C.m": 66,
            "swcraft_tools.mod::C.m.<locals>.handler": 64,
        }
        assert measured["complexity"] == {
            "swcraft_tools.mod::register": 1,
            "swcraft_tools.mod::register.<locals>.handler": 32,
            "swcraft_tools.mod::C.m": 1,
            "swcraft_tools.mod::C.m.<locals>.handler": 32,
        }

    def test_a_method_of_a_local_class_is_measured_and_the_function_spans_it(self, tmp_path):
        # radon drops a class defined inside a function: neither its methods nor its lines reach
        # the enclosing function
        method = textwrap.indent(_complex_function("m", 31).replace("(value)", "(self, value)"), "        ")
        _write(tmp_path / "packages/tools/src/swcraft_tools/mod.py", f"def make():\n    class Local:\n{method}")
        measured = _Q.measure_sources(tmp_path)
        assert measured["function_length"] == {
            "swcraft_tools.mod::make": 66,
            "swcraft_tools.mod::make.<locals>.Local.m": 64,
        }
        assert measured["complexity"] == {
            "swcraft_tools.mod::make": 1,
            "swcraft_tools.mod::make.<locals>.Local.m": 32,
        }

    def test_a_method_of_a_nested_class_is_measured_under_its_qualname(self, tmp_path):
        inner = textwrap.indent(_complex_function("deep", 31).replace("(value)", "(self, value)"), "            ")
        source = f"class Outer:\n    class Inner:\n        class Innermost:\n{inner}"
        _write(tmp_path / "packages/tools/src/swcraft_tools/mod.py", source)
        measured = _Q.measure_sources(tmp_path)
        assert measured["complexity"] == {"swcraft_tools.mod::Outer.Inner.Innermost.deep": 32}
        assert measured["function_length"] == {"swcraft_tools.mod::Outer.Inner.Innermost.deep": 64}

    def test_complexity_is_radons(self, tmp_path):
        _write(tmp_path / "packages/agent/src/swcraft_agent/mod.py", _complex_function("branchy", 31))
        assert _Q.measure_sources(tmp_path)["complexity"] == {"swcraft_agent.mod::branchy": 32}


# ---------------------------------------------------------------------------
# The ratchet rule, per metric
# ---------------------------------------------------------------------------


_LIMITED = [
    ("function_length", "swcraft_tools.mod::f", 250),
    ("complexity", "swcraft_tools.mod::f", 40),
    ("module_lines", "swcraft_tools.mod", 3500),
    ("test_file_lines", "packages/tools/tests/test_big.py", 3500),
    ("docstring_lines", "swcraft_tools.mod::f", 40),
    ("parameters", "swcraft_tools.mod::f", 9),
]


@pytest.mark.parametrize(("metric", "key", "value"), _LIMITED)
class TestEachLimitedMetric:
    def test_growth_fails_and_names_the_key_the_baseline_and_the_new_value(self, metric, key, value):
        verdict = _Q.compare(_baseline(**{metric: {key: value}}), _measurement(**{metric: {key: value + 1}}))
        assert verdict.growth == [f"{metric} {key}: grew from the baseline's {value} to {value + 1}"]

    def test_a_decrease_passes_and_update_lowers_it(self, metric, key, value):
        baseline = _baseline(**{metric: {key: value}})
        measurement = _measurement(**{metric: {key: value - 1}})
        verdict = _Q.compare(baseline, measurement)
        assert (verdict.growth, verdict.stale) == ([], [])
        assert _Q.lowered_baseline(baseline, measurement)[metric] == {key: value - 1}

    def test_update_never_raises_a_value(self, metric, key, value):
        baseline = _baseline(**{metric: {key: value}})
        assert _Q.lowered_baseline(baseline, _measurement(**{metric: {key: value + 5}}))[metric] == {key: value}

    def test_an_unlisted_entry_may_not_cross_the_limit(self, metric, key, value):
        limit = _Q.LIMITS[metric]
        assert _Q.compare(_baseline(), _measurement(**{metric: {key: limit}})).growth == []
        growth = _Q.compare(_baseline(), _measurement(**{metric: {key: limit + 1}})).growth
        assert growth == [f"{metric} {key}: new entry, baseline none, now {limit + 1} over the limit {limit}"]

    def test_a_stale_entry_fails_check_and_update_drops_it(self, metric, key, value):
        limit = _Q.LIMITS[metric]
        baseline = _baseline(**{metric: {key: value}})
        for measured in ({}, {key: limit}):
            measurement = _measurement(**{metric: measured})
            verdict = _Q.compare(baseline, measurement)
            assert len(verdict.stale) == 1 and key in verdict.stale[0] and str(value) in verdict.stale[0]
            assert _Q.lowered_baseline(baseline, measurement)[metric] == {}


def _lines(count: int) -> str:
    return "".join(f"x{index} = {index}\n" for index in range(count))


def _docstring(lines: int, indent: str = "    ") -> str:
    """A docstring of *lines* physical lines, indented for a body at *indent*."""
    inner = "".join(f"{indent}line {index}\n" for index in range(lines - 2))
    return f'{indent}"""Summary.\n{inner}{indent}"""\n'


class TestTheDocstrings:
    """The docstring ratchet: what it measures, how it keys an entry, which trees it reads."""

    def test_a_module_a_class_and_a_function_docstring_are_measured_and_an_attribute_string_is_not(
        self, tmp_path: Path
    ) -> None:
        source = (
            '"""Module."""\n'
            "class C:\n" + _docstring(3) + "    x = 1\n" + '    """An attribute string."""\n'
            "    def m(self):\n" + _docstring(4, " " * 8) + "        return 1\n"
            "def f():\n" + _docstring(5) + "    return 0\n"
            "def g():\n    return 0\n"
        )
        _write(tmp_path / "packages/tools/src/swcraft_tools/mod.py", source)
        assert _Q.measure_docstrings(tmp_path) == {
            "swcraft_tools.mod::": 1,
            "swcraft_tools.mod::C": 3,
            "swcraft_tools.mod::C.m": 4,
            "swcraft_tools.mod::f": 5,
        }

    def test_a_test_tree_is_keyed_by_its_path_and_the_closed_tree_is_not_measured(self, tmp_path: Path) -> None:
        body = "def test_x():\n" + _docstring(3) + "    assert True\n"
        _write(tmp_path / "packages/tools/tests/test_a.py", body)
        _write(tmp_path / "scripts/tests/test_b.py", body)
        for tree in _Q.CLOSED_TEST_TREES:
            _write(tmp_path / tree / "test_c.py", body)
        _write(tmp_path / "packages/specimens/tests/scenarios/runner.py", body)
        _write(tmp_path / "vscode_extension/src/core.test.ts", "a;\n")
        assert _Q.measure_docstrings(tmp_path) == {
            "packages/specimens/tests/scenarios/runner.py::test_x": 3,
            "packages/tools/tests/test_a.py::test_x": 3,
            "scripts/tests/test_b.py::test_x": 3,
        }

    def test_the_docstring_key_and_the_function_length_key_are_built_alike(self, tmp_path: Path) -> None:
        source = """
            def outer():
                '''Outer.'''
                def inner():
                    '''Inner.'''
                    return 1
                class Local:
                    '''Local.'''
                    def method(self):
                        '''Method.'''
                        return 2
                return inner, Local
            class Top:
                '''Top.'''
                class Nested:
                    '''Nested.'''
                    async def deep(self):
                        '''Deep.'''
                        return 3
            if True:
                def conditional():
                    '''Conditional.'''
                    return 4
            """
        _write(tmp_path / "scripts/tool.py", source)
        functions = set(_Q.measure_sources(tmp_path)["function_length"])
        docstrings = set(_Q.measure_docstrings(tmp_path))
        classes = {"scripts/tool.py::outer.<locals>.Local", "scripts/tool.py::Top", "scripts/tool.py::Top.Nested"}
        assert docstrings - classes == functions
        assert classes <= docstrings

    def test_two_definitions_of_one_qualname_keep_the_larger(self, tmp_path: Path) -> None:
        source = "def f():\n" + _docstring(3) + "    return 1\n" + "def f():\n" + _docstring(6) + "    return 2\n"
        _write(tmp_path / "scripts/tool.py", source)
        assert _Q.measure_docstrings(tmp_path) == {"scripts/tool.py::f": 6}

    def test_a_planted_long_docstring_fails_check_and_a_cut_one_is_lowered_by_update(self, tmp_path: Path) -> None:
        module = tmp_path / "packages/tools/src/swcraft_tools/mod.py"
        _write(module, "def f():\n" + _docstring(35) + "    return 0\n")
        (tmp_path / "scripts").mkdir()

        def run(command: list[str]) -> int:
            return _Q.run(
                [*command, "--repo-root", str(tmp_path)],
                measure_tree=lambda root: _measurement(docstring_lines=_Q.measure_docstrings(root)),
            )

        def listed() -> dict[str, int]:
            return _Q.read_baseline(tmp_path / _Q.BASELINE)["docstring_lines"]

        assert run(["update", "--initial"]) == 0
        assert listed() == {"swcraft_tools.mod::f": 35}
        _write(module, "def f():\n" + _docstring(36) + "    return 0\n")
        assert run(["check"]) == 1
        _write(module, "def f():\n" + _docstring(32) + "    return 0\n")
        assert run(["check"]) == 0
        assert run(["update"]) == 0
        assert listed() == {"swcraft_tools.mod::f": 32}
        _write(tmp_path / "scripts/tool.py", "def g():\n" + _docstring(31) + "    return 0\n")
        assert run(["check"]) == 1


def _parameters(tmp_path: Path, source: str) -> dict[str, int]:
    _write(tmp_path / "scripts/tool.py", source)
    return _Q.measure_parameters(tmp_path)


class TestTheParameters:
    """The parameter ratchet counts as pylint's ``too-many-arguments`` does and keys as the docstring ratchet."""

    def test_a_plain_function_counts_every_named_parameter(self, tmp_path: Path) -> None:
        assert _parameters(tmp_path, "def f(a, b, c=1):\n    return a\n") == {"scripts/tool.py::f": 3}

    def test_a_methods_self_and_a_classmethods_cls_are_not_counted(self, tmp_path: Path) -> None:
        source = """
            class C:
                def m(self, a, b):
                    return a
                @classmethod
                def k(cls, a):
                    return a
                if True:
                    def n(self, a):
                        return a
            """
        assert _parameters(tmp_path, source) == {
            "scripts/tool.py::C.m": 2,
            "scripts/tool.py::C.k": 1,
            "scripts/tool.py::C.n": 1,
        }

    def test_a_staticmethods_first_parameter_is_counted(self, tmp_path: Path) -> None:
        source = "class C:\n    @staticmethod\n    def s(a, b):\n        return a\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::C.s": 2}

    def test_a_qualified_staticmethod_is_static(self, tmp_path: Path) -> None:
        source = "import builtins\nclass C:\n    @builtins.staticmethod\n    def s(a, b):\n        return a\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::C.s": 2}

    def test_an_aliased_staticmethod_counts_as_bound_as_pylint_counts_it(self, tmp_path: Path) -> None:
        source = (
            "import builtins as b\nfrom builtins import staticmethod as sm\nclass C:\n"
            "    @b.staticmethod\n    def s(a, b):\n        return a\n"
            "    @sm\n    def t(a, b):\n        return a\n"
        )
        assert _parameters(tmp_path, source) == {"scripts/tool.py::C.s": 1, "scripts/tool.py::C.t": 1}

    def test_a_descriptor_assigned_in_the_class_body_decides_as_pylint_reads_it(self, tmp_path: Path) -> None:
        # Each count is pylint 4.1.5's on this source (too-many-arguments, --max-args=0).
        source = """
            import builtins
            class C:
                def s(a, b):
                    return a
                s = staticmethod(s)
                def k(cls, a, b):
                    return a
                k = classmethod(k)
                def q(a, b):
                    return a
                q = builtins.staticmethod(q)
                def n(a, b):
                    return a
                if True:
                    n = staticmethod(len)
                def m(a, b):
                    return a
                def helper(self):
                    m = staticmethod(m)
                    return m
                p = staticmethod(len)
                def p(a, b):
                    return a
                @staticmethod
                def f(a, b):
                    return a
                f = classmethod(f)
                @staticmethod
                def __new__(a, b):
                    return a
            """
        assert _parameters(tmp_path, source) == {
            "scripts/tool.py::C.s": 2,
            "scripts/tool.py::C.k": 2,
            "scripts/tool.py::C.q": 1,
            "scripts/tool.py::C.n": 2,
            "scripts/tool.py::C.m": 1,
            "scripts/tool.py::C.helper": 0,
            "scripts/tool.py::C.p": 1,
            "scripts/tool.py::C.f": 1,
            "scripts/tool.py::C.__new__": 1,
        }

    def test_a_method_without_a_positional_parameter_counts_every_keyword_only_one(self, tmp_path: Path) -> None:
        source = "class C:\n    def m(*, a, b):\n        return a\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::C.m": 2}

    def test_a_function_nested_in_a_method_has_no_bound_parameter(self, tmp_path: Path) -> None:
        source = "class C:\n    def m(self):\n        def inner(a, b):\n            return a\n        return inner\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::C.m": 0, "scripts/tool.py::C.m.<locals>.inner": 2}

    def test_keyword_only_and_positional_only_parameters_are_counted(self, tmp_path: Path) -> None:
        source = "def f(a, /, b, *, c, d=1):\n    return a\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::f": 4}

    def test_a_methods_positional_only_self_is_not_counted(self, tmp_path: Path) -> None:
        source = "class C:\n    def m(self, /, a, *, b):\n        return a\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::C.m": 2}

    def test_star_args_and_star_star_kwargs_are_not_counted(self, tmp_path: Path) -> None:
        source = "def f(a, *args, b, **kwargs):\n    return a\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::f": 2}

    def test_an_ignored_argument_name_is_not_counted(self, tmp_path: Path) -> None:
        source = "def f(a, _b, ignored_c, unused_d, used_e, *, _f):\n    return a\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::f": 2}

    def test_a_nested_function_a_local_class_and_an_async_function_are_keyed_as_the_docstrings(
        self, tmp_path: Path
    ) -> None:
        source = """
            def outer(a):
                '''Outer.'''
                def inner(b, c):
                    '''Inner.'''
                    return b
                class Local:
                    '''Local.'''
                    def method(self, d):
                        '''Method.'''
                        return d
                return inner, Local
            async def waiting(a, b):
                '''Waiting.'''
                return a
            """
        assert _parameters(tmp_path, source) == {
            "scripts/tool.py::outer": 1,
            "scripts/tool.py::outer.<locals>.inner": 2,
            "scripts/tool.py::outer.<locals>.Local.method": 1,
            "scripts/tool.py::waiting": 2,
        }
        docstrings = set(_Q.measure_docstrings(tmp_path))
        assert set(_Q.measure_parameters(tmp_path)) == docstrings - {"scripts/tool.py::outer.<locals>.Local"}

    def test_a_lambda_is_not_measured(self, tmp_path: Path) -> None:
        assert _parameters(tmp_path, "F = lambda a, b, c, d, e, f: a\n") == {}

    def test_two_definitions_of_one_qualname_keep_the_larger(self, tmp_path: Path) -> None:
        source = "def f(a):\n    return a\ndef f(a, b, c):\n    return a\n"
        assert _parameters(tmp_path, source) == {"scripts/tool.py::f": 3}

    def test_a_package_module_is_keyed_by_import_name_and_a_test_tree_is_not_measured(self, tmp_path: Path) -> None:
        _write(tmp_path / "packages/tools/src/swcraft_tools/mod.py", "def f(a, b):\n    return a\n")
        _write(tmp_path / "packages/tools/tests/test_x.py", "def test_x(a, b, c, d, e, f):\n    assert a\n")
        assert _Q.measure_parameters(tmp_path) == {"swcraft_tools.mod::f": 2}

    def test_measure_fills_the_parameters_metric(self, tmp_path: Path) -> None:
        _write(tmp_path / "scripts/tool.py", "def f(a, b, c, d, e, f):\n    return a\n")
        measurement = _Q.measure(
            tmp_path,
            mypy_runner=lambda root, package: (0, "Success: no issues found in 1 source file\n"),
            citation_files=lambda root: ([], set()),
        )
        assert measurement.limited["parameters"] == {"scripts/tool.py::f": 6}

    def test_a_planted_wide_function_fails_check_and_a_narrowed_one_is_dropped_by_update(self, tmp_path: Path) -> None:
        module = tmp_path / "packages/tools/src/swcraft_tools/mod.py"
        _write(module, "def f(a, b, c, d, e, f, g):\n    return a\n")
        (tmp_path / "scripts").mkdir()

        def run(command: list[str]) -> int:
            return _Q.run(
                [*command, "--repo-root", str(tmp_path)],
                measure_tree=lambda root: _measurement(parameters=_Q.measure_parameters(root)),
            )

        def listed() -> dict[str, int]:
            return _Q.read_baseline(tmp_path / _Q.BASELINE)["parameters"]

        assert run(["update", "--initial"]) == 0
        assert listed() == {"swcraft_tools.mod::f": 7}
        _write(module, "def f(a, b, c, d, e, f, g, h):\n    return a\n")
        assert run(["check"]) == 1
        _write(module, "def f(a, b, c, d, e, f):\n    return a\n")
        assert run(["check"]) == 0
        assert run(["update"]) == 0
        assert listed() == {"swcraft_tools.mod::f": 6}
        _write(module, "def f(a, b, c, d, e):\n    return a\n")
        assert run(["check"]) == 1
        assert run(["update"]) == 0
        assert listed() == {}
        _write(tmp_path / "scripts/tool.py", "def g(a, b, c, d, e, f):\n    return a\n")
        assert run(["check"]) == 1


class TestTheTestFiles:
    """The test-file ratchet, measured over planted trees and run through the command line."""

    def test_every_test_tree_is_measured_and_keyed_by_its_path(self, tmp_path):
        _write(tmp_path / "packages/tools/tests/test_a.py", _lines(4))
        _write(tmp_path / "packages/tools/tests/support/helper.py", _lines(2))
        _write(tmp_path / "packages/mcp/mcp_tests/conftest.py", _lines(1))
        _write(tmp_path / "scripts/tests/test_b.py", _lines(3))
        _write(tmp_path / "internal/tests/test_c.py", _lines(5))
        _write(tmp_path / "vscode_extension/src/core.test.ts", "a;\nb;\n")
        _write(tmp_path / "vscode_extension/src/core.ts", _lines(9))
        _write(tmp_path / "packages/tools/tests/__pycache__/test_a.py", _lines(9))
        _write(tmp_path / "packages/specimens/tests/scenarios/runner.py", _lines(9))
        assert _Q.measure_test_files(tmp_path) == {
            "internal/tests/test_c.py": 5,
            "packages/mcp/mcp_tests/conftest.py": 1,
            "packages/tools/tests/support/helper.py": 2,
            "packages/tools/tests/test_a.py": 4,
            "scripts/tests/test_b.py": 3,
            "vscode_extension/src/core.test.ts": 2,
        }
        assert _Q.measure_sources(tmp_path)["module_lines"] == {"packages/specimens/tests/scenarios/runner.py": 9}

    @staticmethod
    def _run(tmp_path, command):
        (tmp_path / "scripts").mkdir(exist_ok=True)
        return _Q.run(
            [*command, "--repo-root", str(tmp_path)],
            measure_tree=lambda root: _measurement(test_file_lines=_Q.measure_test_files(root)),
        )

    @staticmethod
    def _listed(tmp_path):
        return json.loads((tmp_path / _Q.BASELINE).read_text(encoding="utf-8"))["test_file_lines"]

    def test_a_planted_growth_fails_check_a_shrink_passes_and_update_lowers(self, tmp_path):
        listed = _write(tmp_path / "packages/tools/tests/test_big.py", _lines(3005))
        assert self._run(tmp_path, ["update", "--initial"]) == 0
        assert self._listed(tmp_path) == {"packages/tools/tests/test_big.py": 3005}
        _write(listed, _lines(3006))
        assert self._run(tmp_path, ["check"]) == 1
        assert self._run(tmp_path, ["update"]) == 1
        assert self._listed(tmp_path) == {"packages/tools/tests/test_big.py": 3005}
        _write(listed, _lines(3002))
        assert self._run(tmp_path, ["check"]) == 0
        assert self._run(tmp_path, ["update"]) == 0
        assert self._listed(tmp_path) == {"packages/tools/tests/test_big.py": 3002}
        _write(listed, _lines(3000))
        assert self._run(tmp_path, ["check"]) == 1
        assert self._run(tmp_path, ["update"]) == 0
        assert self._listed(tmp_path) == {}

    def test_a_planted_new_file_over_the_limit_fails_check_and_update_refuses_it(self, tmp_path):
        assert self._run(tmp_path, ["update", "--initial"]) == 0
        _write(tmp_path / "vscode_extension/src/fresh.test.ts", _lines(3000))
        assert self._run(tmp_path, ["check"]) == 0
        _write(tmp_path / "vscode_extension/src/fresh.test.ts", _lines(3001))
        assert self._run(tmp_path, ["check"]) == 1
        assert self._run(tmp_path, ["update"]) == 1
        assert self._listed(tmp_path) == {}

    def test_an_entry_of_an_absent_closed_tree_is_kept_unmeasured(self):
        key = "internal/tests/test_closed.py"
        baseline = _baseline(test_file_lines={key: 3200, "scripts/tests/test_gone.py": 3100})
        measurement = _measurement(absent_trees=("internal/tests",))
        verdict = _Q.compare(baseline, measurement)
        assert verdict.growth == [] and len(verdict.stale) == 1 and "test_gone" in verdict.stale[0]
        assert _Q.lowered_baseline(baseline, measurement)["test_file_lines"] == {key: 3200}
        assert len(_Q.compare(baseline, _measurement()).stale) == 2

    @pytest.mark.parametrize("held", [True, False])
    def test_measure_names_a_closed_tree_absent_exactly_where_the_checkout_lacks_it(self, tmp_path, held):
        if held:
            _write(tmp_path / "internal/tests/test_closed.py", _lines(1))
        measurement = _Q.measure(
            tmp_path,
            mypy_runner=lambda root, package: (0, "Success: no issues found in 1 source file\n"),
            citation_files=lambda root: ([], set()),
        )
        assert measurement.absent_trees == (() if held else ("internal/tests",))


def test_a_rename_over_the_limit_fails_as_a_new_entry_and_names_the_vanished_key():
    baseline = _baseline(function_length={"swcraft_tools.mod::old_name": 300})
    verdict = _Q.compare(baseline, _measurement(function_length={"swcraft_tools.mod::new_name": 300}))
    assert len(verdict.growth) == 1
    assert "swcraft_tools.mod::new_name: new entry" in verdict.growth[0]
    assert "swcraft_tools.mod::old_name vanished" in verdict.growth[0]
    assert any("swcraft_tools.mod::old_name" in item for item in verdict.stale)


class TestTheMypyCount:
    def test_growth_fails_a_decrease_passes_and_update_lowers_but_never_raises(self):
        baseline = _baseline(errors={"swcraft_tools": 10, "swcraft_mcp": 2, "swcraft_agent": 2})
        grown = _measurement(mypy={"swcraft_tools": 11, "swcraft_mcp": 2, "swcraft_agent": 2})
        assert _Q.compare(baseline, grown).growth == ["mypy swcraft_tools: grew from the baseline's 10 errors to 11"]
        assert _Q.lowered_baseline(baseline, grown)["mypy"]["errors"]["swcraft_tools"] == 10
        fewer = _measurement(mypy={"swcraft_tools": 9, "swcraft_mcp": 2, "swcraft_agent": 1})
        assert _Q.compare(baseline, fewer).growth == []
        assert _Q.lowered_baseline(baseline, fewer)["mypy"]["errors"] == {
            "swcraft_tools": 9,
            "swcraft_mcp": 2,
            "swcraft_agent": 1,
        }

    def test_a_baseline_taken_with_other_arguments_is_refused(self):
        baseline = _baseline()
        baseline["mypy"]["arguments"] = ["--strict"]
        with pytest.raises(_Q.RatchetError, match="not comparable"):
            _Q.compare(baseline, _measurement())

    def test_the_run_pins_the_package_resolution_to_the_source_directories(self, tmp_path, monkeypatch):
        assert _Q.MYPY_PATH == (
            "packages/tools/src",
            "packages/mcp/src",
            "packages/agent/src",
            "packages/specimens/src",
        )
        assert _Q.MYPY_ARGUMENTS[0] == "--config-file="
        seen = {}

        def fake_run(argv, **options):
            cache = Path(argv[argv.index("--cache-dir") + 1])
            seen.update(argv=tuple(argv), cache=cache, **options)
            return subprocess.CompletedProcess(argv, 0, stdout="out\n", stderr="err\n")

        monkeypatch.setattr(_Q.subprocess, "run", fake_run)
        assert _Q.run_mypy(tmp_path, "swcraft_mcp") == (0, "out\nerr\n")
        cache = seen["cache"]
        assert seen["argv"] == (
            sys.executable,
            "-m",
            "mypy",
            *_Q.MYPY_ARGUMENTS,
            "--cache-dir",
            str(cache),
            "-p",
            "swcraft_mcp",
        )
        assert seen["cwd"] == tmp_path
        assert seen["env"]["MYPYPATH"] == os.pathsep.join((tmp_path / entry).as_posix() for entry in _Q.MYPY_PATH)

    def test_the_run_is_never_coloured(self, tmp_path, monkeypatch):
        """A host's FORCE_COLOR would put escape codes into the lines the reader parses: colour is off."""
        monkeypatch.setenv("FORCE_COLOR", "1")
        monkeypatch.setenv("MYPY_FORCE_COLOR", "1")
        seen = {}

        def fake_run(argv, **options):
            seen.update(argv=tuple(argv), env=options["env"])
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(_Q.subprocess, "run", fake_run)
        _Q.run_mypy(tmp_path, "swcraft_tools")
        assert seen["env"]["MYPY_FORCE_COLOR"] == "0"
        assert seen["argv"][3 : 3 + len(_Q.MYPY_ARGUMENTS)] == tuple(_Q.MYPY_ARGUMENTS)

    def test_the_run_reuses_no_cache(self, tmp_path, monkeypatch):
        """No incremental read, and a fresh cache directory outside the tree, removed after the run."""
        assert "--no-incremental" in _Q.MYPY_ARGUMENTS
        assert "--cache-dir" not in _Q.MYPY_ARGUMENTS
        seen = {}

        def fake_run(argv, **options):
            cache = Path(argv[argv.index("--cache-dir") + 1])
            seen.update(cache=cache, empty=cache.is_dir() and not any(cache.iterdir()))
            (cache / "stale.json").write_text("{}", encoding="utf-8", newline="\n")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(_Q.subprocess, "run", fake_run)
        _Q.run_mypy(tmp_path, "swcraft_tools")
        first = seen["cache"]
        assert seen["empty"]
        assert tmp_path not in first.parents
        assert not first.exists()
        _Q.run_mypy(tmp_path, "swcraft_tools")
        assert seen["empty"]

    def test_a_baseline_counting_other_packages_is_refused(self):
        baseline = _baseline(errors={"swcraft_tools": 10, "swcraft_mcp": 2, "swcraft_agent": 2, "gone": 1})
        with pytest.raises(_Q.RatchetError, match="reviewed baseline edit"):
            _Q.compare(baseline, _measurement())
        with pytest.raises(_Q.RatchetError, match="reviewed baseline edit"):
            _Q.compare(_baseline(errors={"swcraft_tools": 10}), _measurement())


def test_a_baseline_with_other_limits_is_refused():
    baseline = _baseline(limits={**_Q.LIMITS, "complexity": 40})
    with pytest.raises(_Q.RatchetError, match="limits"):
        _Q.compare(baseline, _measurement())


class TestTheMypyReader:
    def test_it_reads_success_as_zero(self):
        assert _Q.parse_mypy("swcraft_mcp", "packages/mcp/src", 0, "Success: no issues found in 4 source files\n") == 0

    def test_it_reads_found_n_errors(self):
        output = (
            "packages/tools/src/swcraft_tools/a.py:3: error: Bad  [arg-type]\n"
            "packages/tools/src/swcraft_tools/a.py:3: note: See here\n"
            "packages/tools/src/swcraft_tools/b.py:9:5: error: Worse  [union-attr]\n"
            "Found 2 errors in 2 files (checked 149 source files)\n"
        )
        assert _Q.parse_mypy("swcraft_tools", "packages/tools/src", 1, output) == 2

    def test_it_counts_only_the_packages_own_files(self):
        output = (
            "packages/mcp/src/swcraft_mcp/server.py:1: error: Own  [arg-type]\n"
            "packages/tools/src/swcraft_tools/a.py:3: error: Followed import  [arg-type]\n"
            "packages\\mcp\\src\\swcraft_mcp\\tool.py:2: error: Own, Windows spelling  [arg-type]\n"
            "Found 3 errors in 3 files (checked 4 source files)\n"
        )
        assert _Q.parse_mypy("swcraft_mcp", "packages/mcp/src", 1, output) == 2

    def test_it_counts_an_own_file_printed_as_an_absolute_path(self):
        output = (
            "/work/repo/packages/mcp/src/swcraft_mcp/server.py:1: error: Own, POSIX  [arg-type]\n"
            "C:\\Work\\Repo\\Packages\\MCP\\src\\swcraft_mcp\\tool.py:2:3: error: Own, drive  [arg-type]\n"
            "C:\\Work\\Repo\\packages\\tools\\src\\swcraft_tools\\a.py:3: error: Followed import  [arg-type]\n"
            "Found 3 errors in 3 files (checked 4 source files)\n"
        )
        assert _Q.parse_mypy("swcraft_mcp", "packages/mcp/src", 1, output) == 2

    @pytest.mark.parametrize(
        "output",
        [
            "packages/tools/src/swcraft_tools/schema.py:1055: error: Invalid syntax  [syntax]\n"
            "Found 1 error in 1 file (errors prevented further checking)\n",
            "Package 'swcraft_tools' cannot be type checked due to missing py.typed marker. See https://x\n",
        ],
        ids=["errors-prevented-further-checking", "missing-py-typed-marker"],
    )
    def test_it_refuses_a_run_that_did_not_finish(self, output):
        for status in (1, 2):
            with pytest.raises(_Q.RatchetError, match="did not finish"):
                _Q.parse_mypy("swcraft_tools", "packages/tools/src", status, output)

    def test_it_refuses_a_crash_without_a_summary(self):
        with pytest.raises(_Q.RatchetError, match="without a summary line"):
            _Q.parse_mypy("swcraft_tools", "packages/tools/src", 2, "Traceback (most recent call last):\n")

    def test_measure_runs_each_package_once(self, tmp_path):
        calls = []

        def runner(root, package):
            calls.append((root, package))
            return 0, "Success: no issues found in 1 source file\n"

        assert _Q.measure_mypy(tmp_path, runner) == {"swcraft_tools": 0, "swcraft_mcp": 0, "swcraft_agent": 0}
        assert calls == [(tmp_path, "swcraft_tools"), (tmp_path, "swcraft_mcp"), (tmp_path, "swcraft_agent")]


# ---------------------------------------------------------------------------
# The line-citation zero check
# ---------------------------------------------------------------------------

#: The retired grammar, assembled at run time so this module carries no line citation.
_CITED = "validator" + ".py" + ":" + "12"


class TestTheLineCitationZeroCheck:
    _MODULES = {"packages/tools/src/swcraft_tools/validator.py"}

    def test_a_line_citation_in_an_open_tree_fails(self, tmp_path):
        planted = _write(tmp_path / "packages/tools/src/swcraft_tools/mod.py", f'"""See {_CITED}."""\n')
        assert _Q.measure_line_citations(tmp_path, [planted], self._MODULES) == [
            f"packages/tools/src/swcraft_tools/mod.py: {_CITED}"
        ]

    def test_a_scanner_diagnostic_does_not(self):
        assert _Q.line_citations(f"x.py:2: error\n{_CITED}: refused\n", self._MODULES | {"x.py"}) == []

    def test_an_orphan_beside_a_module_on_the_same_or_previous_line_fails(self):
        orphan = "`" + ":" + "40" + "`"
        assert _Q.line_citations(f"see `validator.py` and {orphan}", self._MODULES) == [orphan]
        assert _Q.line_citations(f"see `validator.py`\nand {orphan}", self._MODULES) == [orphan]

    def test_an_orphan_into_a_standard_document_does_not(self):
        orphan = "`" + ":" + "25318" + "`"
        assert _Q.line_citations(f"SWCT R4.2.2 {orphan}", self._MODULES) == []
        assert _Q.line_citations(f"`validator.py`\n\n\nSWCT {orphan}", self._MODULES) == []

    def test_a_module_that_names_no_tracked_file_does_not(self):
        assert _Q.line_citations("no" + "_such" + ".py" + ":" + "3", self._MODULES) == []

    def test_a_range_citation_fails(self):
        cited_range = _CITED + "-" + "40"
        assert _Q.line_citations(f"see {cited_range}", self._MODULES) == [cited_range]

    def test_the_files_read_are_the_tracked_files_of_the_citation_trees(self, tmp_path):
        _write(tmp_path / "packages/tools/src/swcraft_tools/validator.py", "x = 1\n")
        _write(tmp_path / "docs/guide/page.md", "page\n")
        _write(tmp_path / "docs/concepts/closed.md", "closed\n")
        _write(tmp_path / "packages/tools/untracked.md", "untracked\n")
        git = ("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid")
        subprocess.run((*git, "init", "-q"), cwd=tmp_path, check=True)
        subprocess.run(
            (*git, "add", "packages/tools/src", "docs/guide/page.md", "docs/concepts/closed.md"),
            cwd=tmp_path,
            check=True,
        )
        files, modules = _Q.tracked_citation_files(tmp_path)
        assert [path.relative_to(tmp_path).as_posix() for path in files] == [
            "docs/guide/page.md",
            "packages/tools/src/swcraft_tools/validator.py",
        ]
        assert modules == {"packages/tools/src/swcraft_tools/validator.py"}

    def test_a_failed_git_listing_is_refused(self, tmp_path):
        with pytest.raises(_Q.RatchetError, match="git ls-files failed"):
            _Q.tracked_citation_files(tmp_path)

    def test_a_binary_file_is_skipped(self, tmp_path):
        planted = tmp_path / "examples/blob.bin"
        planted.parent.mkdir(parents=True)
        planted.write_bytes(b"\0" + _CITED.encode("utf-8"))
        assert _Q.measure_line_citations(tmp_path, [planted], self._MODULES) == []


# ---------------------------------------------------------------------------
# The test-rule scanner
# ---------------------------------------------------------------------------

_PREAMBLE = """\
import ast
import inspect
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CONCEPT = REPO / "docs" / "concepts" / "x.md"
"""


def _scan(tmp_path: Path, body: str, *, extra: dict[str, str] | None = None) -> dict[str, str]:
    _write(tmp_path / "packages/tools/tests/test_planted.py", _PREAMBLE + textwrap.dedent(body))
    for relative, text in (extra or {}).items():
        _write(tmp_path / relative, text)
    return _Q.measure_test_rule(tmp_path)


_KEY = "packages/tools/tests/test_planted.py::test_it"

#: A script loader and the script it loads, whose constant names the concept document.
_LOADED_SCRIPT = {
    "packages/tools/tests/support/repo_scripts.py": (
        "def recipes_module():\n    return load_repo_script('swcraft_recipes', 'scripts/recipes.py')\n"
    ),
    "scripts/recipes.py": (
        "from pathlib import Path\n\nPROFILE = Path(__file__).resolve().parents[1] / 'docs' / 'concepts' / 'x.md'\n"
    ),
}

#: A test that reads that constant through a name bound by *binding*.
_READS_THE_SCRIPT_CONSTANT = """\
parser = {binding}()

def test_it():
    assert "the rule" in parser.PROFILE.read_text(encoding="utf-8")
"""


class TestTheScannerFires:
    def test_on_a_phrase_of_documentation_prose(self, tmp_path):
        found = _scan(tmp_path, 'def test_it():\n    assert "the rule" in CONCEPT.read_text(encoding="utf-8")\n')
        assert list(found) == [_KEY] and found[_KEY].startswith("docs,")

    def test_on_a_phrase_of_a_source_read_as_text(self, tmp_path):
        found = _scan(
            tmp_path,
            """\
            def test_it():
                text = (REPO / "packages" / "tools" / "src" / "swcraft_tools" / "cli.py").read_text(encoding="utf-8")
                assert text.count("noqa") == 3
            """,
        )
        assert found[_KEY].startswith("source,")

    def test_on_a_phrase_of_a_docstring(self, tmp_path):
        found = _scan(tmp_path, 'def test_it():\n    assert (Path.__doc__ or "").startswith("Path")\n')
        assert found[_KEY].startswith("docstring,")

    def test_on_a_phrase_of_inspected_source(self, tmp_path):
        found = _scan(tmp_path, 'def test_it():\n    assert re.search(r"def \\w+", inspect.getsource(Path))\n')
        assert found[_KEY].startswith("inspect,")

    def test_on_a_failure_guarded_by_the_negated_requirement(self, tmp_path):
        body = 'def test_it():\n    if "rule" not in CONCEPT.read_text(encoding="utf-8"):\n        pytest.fail("x")\n'
        assert list(_scan(tmp_path, body)) == [_KEY]

    def test_through_a_helper_the_test_imports_by_name(self, tmp_path):
        found = _scan(
            tmp_path,
            """\
            from prose_helpers import concept_text

            def test_it():
                assert "the rule" in concept_text("x.md")
            """,
            extra={
                "packages/tools/tests/prose_helpers.py": (
                    "from pathlib import Path\n\nDOCS = Path(__file__).resolve().parents[3] / 'docs' / 'concepts'\n\n"
                    "def concept_text(name):\n    return (DOCS / name).read_text(encoding='utf-8')\n"
                )
            },
        )
        assert list(found) == [_KEY]

    @pytest.mark.parametrize(
        "body",
        [
            'def test_it():\n    unittest.TestCase().assertIn("rule", CONCEPT.read_text(encoding="utf-8"))\n',
            'def test_it():\n    if "rule" not in CONCEPT.read_text(encoding="utf-8"):\n        raise AssertionError\n',
            'def test_it():\n    assert CONCEPT.read_text(encoding="utf-8").endswith("the end\\n")\n',
            'def test_it():\n    assert CONCEPT.read_text(encoding="utf-8") == "the whole page"\n',
            '@pytest.mark.parametrize("phrase", ["the rule", "the other rule"])\n'
            "def test_it(phrase):\n"
            '    assert phrase in CONCEPT.read_text(encoding="utf-8")\n',
            "def test_it():\n"
            '    for phrase in ("the rule", "the other rule"):\n'
            '        assert phrase in CONCEPT.read_text(encoding="utf-8")\n',
            "def test_it():\n"
            '    with open(REPO / "docs" / "concepts" / "x.md", encoding="utf-8") as handle:\n'
            '        assert "the rule" in handle.read()\n',
            'def test_it():\n    assert "Path" in inspect.getdoc(Path)\n',
            "def test_it():\n"
            '    text = CONCEPT.read_text(encoding="utf-8")\n'
            '    assert all(phrase in text for phrase in ("the rule", "the other rule"))\n',
            'def test_it():\n    assert "SWCraft" in (REPO / "README.md").read_text(encoding="utf-8")\n',
            "def test_it():\n"
            '    text = CONCEPT.read_text(encoding="utf-8")\n'
            "    while text:\n"
            '        assert "the rule" in text\n'
            "        text = text[1:]\n",
            "def test_it():\n"
            '    text = CONCEPT.read_text(encoding="utf-8")\n'
            "    match text:\n"
            "        case _:\n"
            '            assert "the rule" in text\n',
            "def test_it(flag):\n"
            "    if flag:\n"
            '        text = CONCEPT.read_text(encoding="utf-8")\n'
            "    else:\n"
            '        text = "a literal"\n'
            '    assert text == "the whole page"\n',
            "def test_it():\n"
            '    if CONCEPT.read_text(encoding="utf-8") != "the whole page":\n'
            "        raise AssertionError\n",
            "def test_it():\n"
            '    if CONCEPT.read_text(encoding="utf-8").count("rule") == 0:\n'
            '        pytest.fail("x")\n',
            'def test_it():\n    assert CONCEPT.read_text(encoding="utf-8").count("rule") != 0\n',
            "def test_it():\n"
            '    assert "def main" in Path("packages/tools/src/swcraft_tools/cli.py").read_text(encoding="utf-8")\n',
            'def test_it():\n    assert CONCEPT.read_text(encoding="utf-8").count("rule")\n',
            'def test_it():\n    assert len(re.findall("rule", CONCEPT.read_text(encoding="utf-8")))\n',
            "def test_it(tmp_path, flag):\n"
            "    if flag:\n"
            '        path = tmp_path / "x.md"\n'
            "    else:\n"
            "        path = CONCEPT\n"
            '    assert "the rule" in path.read_text(encoding="utf-8")\n',
            '@pytest.mark.parametrize("name", ["docs/guide/page.md", "docs/concepts/x.md"])\n'
            "def test_it(name):\n"
            '    assert "the rule" in (REPO / name).read_text(encoding="utf-8")\n',
            '@pytest.mark.parametrize(("name", "phrase"), '
            '[("docs/guide/page.md", "a"), ("packages/tools/src/m.py", "b")])\n'
            "def test_it(name, phrase):\n"
            '    assert phrase in (REPO / name).read_text(encoding="utf-8")\n',
            "def test_it(tmp_path, flag):\n"
            "    if flag:\n"
            "        base = tmp_path\n"
            "    else:\n"
            "        base = REPO\n"
            '    assert "the rule" in (base / "docs/concepts/x.md").read_text(encoding="utf-8")\n',
            '@pytest.mark.parametrize("base", ["docs/guide", "docs/concepts"])\n'
            '@pytest.mark.parametrize("name", ["x.json", "x.md"])\n'
            "def test_it(base, name):\n"
            '    assert "the rule" in (REPO / base / name).read_text(encoding="utf-8")\n',
            "def test_it():\n"
            '    for name in ("docs/concepts/x.md",):\n'
            '        assert "the rule" in (REPO / name).read_text(encoding="utf-8")\n',
            "def test_it():\n"
            '    for name in ("docs/guide/page.md", "docs/concepts/x.md"):\n'
            '        assert "the rule" in (REPO / name).read_text(encoding="utf-8")\n',
        ],
        ids=[
            "assertIn",
            "raise-under-negated-guard",
            "endswith",
            "literal-equality",
            "parametrized-phrase",
            "for-over-a-literal-tuple",
            "with-open",
            "inspect-getdoc",
            "all-over-a-generator",
            "readme-outside-docs",
            "inside-a-while-loop",
            "inside-a-match-case",
            "a-source-read-in-one-branch-a-literal-in-the-other",
            "inequality-under-a-failure-guard",
            "zero-count-under-a-failure-guard",
            "nonzero-count",
            "a-repository-relative-source-path",
            "a-truthy-count",
            "a-truthy-findall-length",
            "a-source-path-chosen-in-the-second-branch",
            "a-source-path-in-a-later-parametrize-row",
            "a-source-path-in-a-later-row-of-a-table",
            "a-repository-directory-chosen-in-the-second-branch",
            "stacked-parametrize-tables-in-their-later-rows",
            "a-path-bound-by-a-loop-over-a-literal-tuple",
            "a-source-path-in-a-later-loop-value",
        ],
    )
    def test_on_each_requirement_form(self, tmp_path, body):
        assert list(_scan(tmp_path, body)) == [_KEY]

    def test_on_a_repository_relative_readme(self, tmp_path):
        body = 'def test_it():\n    assert "SWCraft" in Path("README.md").read_text(encoding="utf-8")\n'
        assert list(_scan(tmp_path, body, extra={"README.md": "SWCraft\n"})) == [_KEY]

    def test_in_a_nested_test_class(self, tmp_path):
        body = (
            "class TestOuter:\n"
            "    class TestInner:\n"
            "        def test_it(self):\n"
            '            assert "rule" in CONCEPT.read_text(encoding="utf-8")\n'
        )
        assert list(_scan(tmp_path, body)) == ["packages/tools/tests/test_planted.py::TestOuter::TestInner::test_it"]

    def test_under_a_class_level_parametrize(self, tmp_path):
        body = (
            '@pytest.mark.parametrize("name", ["docs/concepts/x.md"])\n'
            "class TestX:\n"
            "    def test_it(self, name):\n"
            '        assert "rule" in (REPO / name).read_text(encoding="utf-8")\n'
        )
        assert list(_scan(tmp_path, body)) == ["packages/tools/tests/test_planted.py::TestX::test_it"]

    def test_a_method_of_a_test_class_is_keyed_with_its_class(self, tmp_path):
        body = 'class TestX:\n    def test_it(self):\n        assert "rule" in CONCEPT.read_text(encoding="utf-8")\n'
        assert list(_scan(tmp_path, body)) == ["packages/tools/tests/test_planted.py::TestX::test_it"]

    def test_on_a_constant_of_a_script_its_loader_returns(self, tmp_path):
        body = _READS_THE_SCRIPT_CONSTANT.format(binding="recipes_module")
        found = _scan(tmp_path, body, extra=_LOADED_SCRIPT)
        assert list(found) == [_KEY] and found[_KEY].startswith("docs,")


class TestTheScannerStaysSilent:
    @pytest.mark.parametrize(
        "body",
        [
            'def test_it():\n    assert "FIXME" not in CONCEPT.read_text(encoding="utf-8")\n',
            'def test_it():\n    assert re.findall(r"FIXME \\d", CONCEPT.read_text(encoding="utf-8")) == []\n',
            "def test_it():\n"
            '    tree = ast.parse((REPO / "packages/tools/src/swcraft_tools/cli.py").read_text(encoding="utf-8"))\n'
            '    assert "main" in [node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]\n',
            "def test_it():\n"
            '    data = json.loads((REPO / "docs/concepts/x.md").read_text(encoding="utf-8"))\n'
            '    assert "key" in data\n',
            "def test_it():\n"
            '    committed = (REPO / "packages/tools/src/swcraft_tools/gen.py").read_text(encoding="utf-8")\n'
            "    assert committed == generate()\n",
            "def test_it(tmp_path):\n"
            '    out = (tmp_path / "README.md").read_text(encoding="utf-8")\n'
            '    assert "SWCraft" in out\n',
            'def test_it():\n    assert "rule" in (REPO / "docs/guide/page.md").read_text(encoding="utf-8")\n',
            'def test_it():\n    assert "x" in (REPO / "docs/contracts/data.json").read_text(encoding="utf-8")\n',
            "def test_it():\n"
            '    assert "x" in (REPO / "packages/tools/tests/fixtures/a.md").read_text(encoding="utf-8")\n',
            'def test_it():\n    assert CONCEPT.read_text(encoding="utf-8").count("obsolete") == 0\n',
            'def test_it():\n    assert len(re.findall("old", CONCEPT.read_text(encoding="utf-8"))) == 0\n',
            'def test_it():\n    assert 1 > CONCEPT.read_text(encoding="utf-8").count("obsolete")\n',
            "def test_it():\n"
            '    if CONCEPT.read_text(encoding="utf-8").count("obsolete") > 0:\n'
            '        pytest.fail("x")\n',
            'def test_it():\n    assert "SWCraft" in Path("out.md").read_text(encoding="utf-8")\n',
            'def test_it():\n    assert not CONCEPT.read_text(encoding="utf-8").count("obsolete")\n',
            '@pytest.mark.parametrize("name", ["docs/guide/page.md", "docs/guide/other.md"])\n'
            "def test_it(name):\n"
            '    assert "the rule" in (REPO / name).read_text(encoding="utf-8")\n',
        ],
        ids=[
            "token-ban",
            "empty-findall",
            "ast-parse",
            "json-loads",
            "generated-equals-committed",
            "tmp-path-output",
            "user-guide",
            "json-data",
            "a-fixture-file",
            "a-zero-count",
            "a-zero-findall-length",
            "a-count-below-one",
            "a-positive-count-under-a-failure-guard",
            "a-relative-path-the-repository-does-not-hold",
            "a-negated-truthy-count",
            "every-parametrize-row-in-the-user-guide",
        ],
    )
    def test_on_what_the_rule_allows(self, tmp_path, body):
        assert _scan(tmp_path, body) == {}

    def test_on_a_constant_of_a_module_no_script_loader_returns(self, tmp_path):
        body = _READS_THE_SCRIPT_CONSTANT.format(binding="other_module")
        assert _scan(tmp_path, body, extra=_LOADED_SCRIPT) == {}


class TestTheDocumentedBlindSpots:
    """Each blind spot the script's docstring names, shown not reached."""

    @pytest.mark.parametrize(
        "body",
        [
            # a text that arrives through a pytest fixture
            "@pytest.fixture\n"
            "def concept():\n"
            '    return CONCEPT.read_text(encoding="utf-8")\n\n'
            "def test_it(concept):\n"
            '    assert "the rule" in concept\n',
            # an assertion made inside a helper
            "def _require(phrase):\n"
            '    assert phrase in CONCEPT.read_text(encoding="utf-8")\n\n'
            "def test_it():\n"
            '    _require("the rule")\n',
            # a phrase built at run time
            'def test_it():\n    phrase = "the" + " rule"\n    assert phrase in CONCEPT.read_text(encoding="utf-8")\n',
            # a disguised positive written as a negative
            'def test_it():\n    assert "the old rule" not in CONCEPT.read_text(encoding="utf-8")\n',
            # a line number pinned as an integer
            "def test_it():\n    assert inspect.getsourcelines(Path)[1] == 42\n",
            # a parametrize given through pytestmark
            "class TestX:\n"
            '    pytestmark = pytest.mark.parametrize("name", ["docs/concepts/x.md"])\n\n'
            "    def test_it(self, name):\n"
            '        assert "rule" in (REPO / name).read_text(encoding="utf-8")\n',
        ],
        ids=[
            "fixture",
            "assertion-in-helper",
            "phrase-built-at-run-time",
            "disguised-negative",
            "integer-line-pin",
            "pytestmark-parametrize",
        ],
    )
    def test_is_not_reached(self, tmp_path, body):
        assert _scan(tmp_path, body) == {}

    def test_a_relative_path_is_judged_by_the_repository_not_by_the_working_directory(self, tmp_path):
        body = (
            "def test_it(tmp_path, monkeypatch):\n"
            "    monkeypatch.chdir(tmp_path)\n"
            '    assert "SWCraft" in Path("README.md").read_text(encoding="utf-8")\n'
        )
        assert list(_scan(tmp_path, body, extra={"README.md": "SWCraft\n"})) == [_KEY]

    def test_a_helper_called_through_its_module_is_not_followed(self, tmp_path):
        found = _scan(
            tmp_path,
            """\
            import prose_helpers

            def test_it():
                assert "the rule" in prose_helpers.concept_text("x.md")
            """,
            extra={
                "packages/tools/tests/prose_helpers.py": (
                    "from pathlib import Path\n\nDOCS = Path(__file__).resolve().parents[3] / 'docs' / 'concepts'\n\n"
                    "def concept_text(name):\n    return (DOCS / name).read_text(encoding='utf-8')\n"
                )
            },
        )
        assert found == {}


class TestTheTestRuleRatchet:
    def test_a_new_violator_fails_a_listed_one_passes(self):
        baseline = _baseline(allowlist=["a.py::test_old"])
        measurement = _measurement(test_rule={"a.py::test_old": "docs", "a.py::test_new": "docs"})
        assert [item.split(":", 1)[0] for item in _Q.compare(baseline, measurement).growth] == ["test_rule a.py"]
        assert "a.py::test_new" in _Q.compare(baseline, measurement).growth[0]

    def test_the_allowlist_only_shrinks(self):
        baseline = _baseline(allowlist=["a.py::test_fixed", "a.py::test_old"])
        measurement = _measurement(test_rule={"a.py::test_old": "docs"})
        assert ["a.py::test_fixed" in item for item in _Q.compare(baseline, measurement).stale] == [True]
        assert _Q.lowered_baseline(baseline, measurement)["test_rule"]["allowlist"] == ["a.py::test_old"]

    def test_a_listed_exception_passes_and_is_kept(self):
        baseline = _baseline()
        baseline["test_rule"]["exceptions"] = {"a.py::test_kept": "his word"}
        measurement = _measurement(test_rule={"a.py::test_kept": "docs"})
        assert _Q.compare(baseline, measurement).growth == []
        assert _Q.lowered_baseline(baseline, measurement)["test_rule"]["exceptions"] == {"a.py::test_kept": "his word"}


# ---------------------------------------------------------------------------
# The private crossings
# ---------------------------------------------------------------------------

_SRC = "packages/tools/src/pkg"

_BASE_TREE = {
    f"{_SRC}/__init__.py": "",
    f"{_SRC}/a.py": "_x = 1\n_y = 2\n_z = 3\npublic = 4\n",
    f"{_SRC}/_sub.py": "",
    f"{_SRC}/_version.py": "__version__ = '1'\n",
    f"{_SRC}/sub/__init__.py": "",
}


def _crossings(tmp_path: Path, relative: str, text: str) -> dict[str, str]:
    for path, body in {**_BASE_TREE, relative: text}.items():
        _write(tmp_path / path, body)
    return _Q.measure_private_crossings(tmp_path)


class TestThePrivateCrossingsScanner:
    @pytest.mark.parametrize(
        ("relative", "text", "name", "module"),
        [
            pytest.param(f"{_SRC}/b.py", "from pkg.a import _x\n", "_x", "pkg.a", id="absolute"),
            pytest.param(f"{_SRC}/b.py", "from .a import _y\n", "_y", "pkg.a", id="relative-one-dot"),
            pytest.param(f"{_SRC}/sub/c.py", "from ..a import _z\n", "_z", "pkg.a", id="relative-two-dots"),
            pytest.param(f"{_SRC}/b.py", "from pkg import _x\n", "_x", "pkg", id="through-a-package-init"),
            pytest.param(f"{_SRC}/b.py", "def f():\n    from pkg.a import _x\n", "_x", "pkg.a", id="inside-a-function"),
            pytest.param(f"{_SRC}/__init__.py", "from . import _sub\n", "_sub", "pkg", id="init-own-submodule"),
            pytest.param(f"{_SRC}/__init__.py", "from .a import _x as _x\n", "_x", "pkg.a", id="init-re-export"),
            pytest.param(
                f"{_SRC}/__init__.py", "from pkg.a import public as _public\n", "_public", "pkg.a", id="init-alias"
            ),
            pytest.param(f"{_SRC}/__init__.py", "import pkg.a as _a\n", "_a", "pkg.a", id="init-module-alias"),
            pytest.param(f"{_SRC}/b.py", "from . import _sub\n", "_sub", "pkg", id="private-submodule-via-package"),
            pytest.param(f"{_SRC}/sub/__init__.py", "from .. import _x\n", "_x", "pkg", id="sub-package-init-two-dots"),
        ],
    )
    def test_a_crossing_is_counted_under_its_importer_and_name(self, tmp_path, relative, text, name, module):
        assert _crossings(tmp_path, relative, text) == {f"{relative}::{name}": module}

    @pytest.mark.parametrize(
        ("relative", "text"),
        [
            pytest.param(f"{_SRC}/b.py", "from pkg._version import __version__\n", id="dunder"),
            pytest.param(f"{_SRC}/__init__.py", "from pkg._version import __version__\n", id="init-dunder"),
            pytest.param(f"{_SRC}/__init__.py", "from . import _nothing\n", id="init-own-name-not-a-submodule"),
            pytest.param(f"{_SRC}/b.py", "from pkg.a import public as _public\n", id="non-init-private-alias"),
            pytest.param(f"{_SRC}/b.py", "from pkg import a\n\nVALUE = a._x\n", id="attribute-read-not-reached"),
            pytest.param(f"{_SRC}/b.py", "from os import _exit\n", id="not-a-product-module"),
            pytest.param("packages/tools/tests/test_b.py", "from pkg.a import _x\n", id="product-test-importer"),
            pytest.param("scripts/b.py", "from pkg.a import _x\n", id="script-importer"),
            pytest.param(f"{_SRC}/a.py", "from pkg.a import _x\n", id="own-name-imported-absolutely"),
            pytest.param(f"{_SRC}/__init__.py", "import pkg.a as a\n", id="init-public-module-alias"),
            pytest.param(f"{_SRC}/__init__.py", "import os as _os\n", id="init-alias-of-a-foreign-module"),
            pytest.param(f"{_SRC}/__init__.py", "import pkg._sub\n", id="private-submodule-import-not-reached"),
            pytest.param(f"{_SRC}/__init__.py", "from pkg.a import *\n", id="star-import-not-reached"),
            pytest.param(f"{_SRC}/__init__.py", "_own = 1\n__all__ = ['_own']\n", id="own-definition-not-reached"),
        ],
    )
    def test_no_crossing_is_counted(self, tmp_path, relative, text):
        assert _crossings(tmp_path, relative, text) == {}

    def test_two_imports_of_one_name_keep_one_entry_naming_the_last_module(self, tmp_path):
        text = "from pkg.a import _x\nfrom pkg import _x\n"
        assert _crossings(tmp_path, f"{_SRC}/b.py", text) == {f"{_SRC}/b.py::_x": "pkg"}


class TestThePrivateCrossingsRatchet:
    _OLD = {"p/b.py::_x": "pkg.a", "p/c.py::_y": "pkg.a"}

    def test_a_new_crossing_fails_and_is_named(self):
        baseline = _baseline(private_crossings=dict(self._OLD))
        measurement = _measurement(private_crossings={**self._OLD, "p/d.py::_z": "pkg.a"})
        growth = _Q.compare(baseline, measurement).growth
        assert len(growth) == 1 and "p/d.py::_z" in growth[0]

    def test_an_unchanged_list_passes(self):
        verdict = _Q.compare(_baseline(private_crossings=dict(self._OLD)), _measurement(private_crossings=self._OLD))
        assert (verdict.growth, verdict.stale) == ([], [])

    def test_the_list_only_shrinks(self):
        baseline = _baseline(private_crossings=dict(self._OLD))
        measurement = _measurement(private_crossings={"p/b.py::_x": "pkg.a"})
        verdict = _Q.compare(baseline, measurement)
        assert verdict.growth == []
        assert len(verdict.stale) == 1 and "p/c.py::_y" in verdict.stale[0]
        assert _Q.lowered_baseline(baseline, measurement)["private_crossings"] == {"p/b.py::_x": "pkg.a"}

    def test_the_first_baseline_records_every_crossing(self):
        assert _Q.initial_baseline(_measurement(private_crossings=self._OLD))["private_crossings"] == self._OLD

    def test_the_command_line_refuses_a_new_crossing_and_counts_the_list(self, tmp_path, capsys):
        (tmp_path / "scripts").mkdir()

        def run(command, measurement):
            return _Q.run([*command, "--repo-root", str(tmp_path)], measure_tree=lambda root: measurement)

        run(["update", "--initial"], _measurement())
        grown = _measurement(private_crossings={"p/d.py::_z": "pkg.a"})
        assert run(["check"], grown) == 1
        assert run(["update"], grown) == 1
        assert _Q.read_baseline(tmp_path / _Q.BASELINE)["private_crossings"] == {}
        capsys.readouterr()
        assert run(["check"], _measurement()) == 0
        assert "0 private crossings" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# The extension's source reads and modules
# ---------------------------------------------------------------------------


def _source_reads(tmp_path: Path, text: str) -> list[str]:
    _write(tmp_path / "vscode_extension/src/a.test.ts", text)
    return _Q.measure_extension_source_reads(tmp_path)


class TestTheExtensionSourceReadsScanner:
    @pytest.mark.parametrize(
        "body",
        [
            pytest.param('readSource("src/commands.ts");', id="adapter-literal"),
            pytest.param("readSource('src/extension.ts');", id="activation-literal"),
            pytest.param('fs.readFileSync(path.join(SRC_DIR, "commands.ts"), "utf8");', id="src-dir-join"),
            pytest.param('read(path.join(PROJECT_ROOT, "src", "extension.ts"));', id="project-root-join"),
            pytest.param("for (const file of adapterModules()) { read(file); }", id="adapter-modules-call"),
            pytest.param(
                "productionModules().filter(isAdapterModule).map((m) => readSource(m));", id="adapter-filter-read"
            ),
            pytest.param('readSource("src/reportViewsAdapter.ts");', id="adapter-module-literal"),
            pytest.param("adapterModules().map(readSource);", id="adapter-modules-point-free-reader"),
            pytest.param(
                "productionModules().filter(isAdapterModule).map(readSource);", id="adapter-filter-point-free-reader"
            ),
            pytest.param("adapterModules().map(fs.readFileSync);", id="adapter-modules-qualified-reader"),
            pytest.param(
                "const a = productionModules().filter((m) => isAdapterModule(m));\n  a.map((m) => readSource(m));",
                id="adapter-arrow-filter-read",
            ),
            pytest.param(
                "productionModules().filter((m: string) => { return isAdapterModule(m); }).map(readSource);",
                id="adapter-block-arrow-filter-read",
            ),
            pytest.param(
                "productionModules().filter(function (m) { return isAdapterModule(m); }).map(readSource);",
                id="adapter-function-filter-read",
            ),
            pytest.param(
                "const fixture = `\nconst x = 1;\nfunction f() {}\n`;\n"
                "  for (const m of adapterModules()) { readSource(`src/${m}`); }",
                id="read-after-a-column-0-definition-in-a-template-literal",
            ),
        ],
    )
    def test_a_test_case_that_reads_an_adapter_is_listed(self, tmp_path, body):
        text = f'test("reads", () => {{\n  {body}\n}});\ntest("reads nothing", () => {{\n  run();\n}});\n'
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::reads"]

    def test_a_read_through_a_module_level_helper_is_followed_transitively(self, tmp_path):
        text = (
            'const ADAPTER_FILES = ["src/commands.ts"];\n'
            "function adapterText() {\n  return ADAPTER_FILES.map(readSource);\n}\n"
            "const ALL = () => adapterText();\n"
            'test("through the helper", () => {\n  ALL();\n});\n'
            'it("beside it", () => {\n  run();\n});\n'
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::through the helper"]

    def test_a_helper_defined_between_or_after_the_test_cases_is_followed(self, tmp_path):
        text = (
            'test("first", () => {\n  run();\n});\n'
            "function between() {\n  return adapterModules().map((m) => readSource(m));\n}\n"
            'test("uses the one between", () => {\n  between();\n});\n'
            'test("uses the one after", () => {\n  after();\n});\n'
            "const after = () => adapterModules().map(readSource);\n"
        )
        assert _source_reads(tmp_path, text) == [
            "vscode_extension/src/a.test.ts::uses the one after",
            "vscode_extension/src/a.test.ts::uses the one between",
        ]

    def test_a_column_0_definition_in_a_template_literal_ends_no_helper(self, tmp_path):
        text = (
            "function fixtureThenRead() {\n  const source = `\nconst y = 1;\nlet z = 2;\n`;\n"
            "  return adapterModules().map(readSource);\n}\n"
            'test("through the helper", () => {\n  fixtureThenRead();\n});\n'
            'test("after a fixture", () => {\n  const t = `\nexport const w = 3;\n`;\n  run(t);\n});\n'
            'test("quiet", () => {\n  run();\n});\n'
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::through the helper"]

    def test_the_adapter_list_and_the_read_may_sit_in_different_helpers(self, tmp_path):
        text = (
            "const adapters = () => adapterModules();\n"
            'function load(name) {\n  return fs.readFileSync(name, "utf8");\n}\n'
            'test("split", () => {\n  adapters().map(load);\n});\n'
            'test("names", () => {\n  adapters();\n});\n'
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::split"]

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param('fs.writeFileSync(path.join(root, "src", "extension.ts"), "//");', id="temporary-tree-write"),
            pytest.param('// readSource("src/commands.ts")', id="line-comment"),
            pytest.param('/* readSource("src/commands.ts") */', id="block-comment"),
            pytest.param("for (const m of productionModules()) { read(m); }", id="all-module-sweep"),
            pytest.param('assert.ok(adapterModules().includes("extension.ts"));', id="adapter-names-only"),
            pytest.param("const adapters = productionModules().filter(isAdapterModule);", id="adapter-filter-names"),
            pytest.param(
                "const adapters = productionModules().filter((m) => isAdapterModule(m));", id="arrow-filter-names"
            ),
            pytest.param(
                "for (const m of productionModules()) { assert.ok(isAdapterModule(m) || read(m)); }",
                id="adapter-test-outside-a-filter",
            ),
        ],
    )
    def test_a_test_case_that_reads_no_adapter_is_not_listed(self, tmp_path, body):
        assert _source_reads(tmp_path, f'test("quiet", () => {{\n  {body}\n}});\n') == []

    @pytest.mark.parametrize(
        "text",
        [
            pytest.param(
                'test("adapterModules label", () => {\n  readSource("src/activityTree.ts");\n});\n',
                id="the-reviewer-s-test-title",
            ),
            pytest.param(
                'test("fixture", () => {\n  const f = "adapterModules()";\n  readSource("src/activityTree.ts");\n});\n',
                id="a-fixture-string",
            ),
            pytest.param(
                'test("fixture", () => {\n  const f = `x ${y} adapterModules()`;\n  readSource(f);\n});\n',
                id="a-template-literal",
            ),
            pytest.param(
                'test("regex", () => {\n  assert.match(readSource("src/a.ts"), /adapterModules\\(/);\n});\n',
                id="a-regular-expression",
            ),
            pytest.param(
                'test("reads", () => {\n  const s = "a";\n  readSource(s);\n});\n'
                'test("adapterModules label", () => {\n  run();\n});\n',
                id="a-title-beside-a-read",
            ),
        ],
    )
    def test_an_adapter_list_named_only_in_a_literal_lists_nothing(self, tmp_path, text):
        assert _source_reads(tmp_path, text) == []

    def test_an_adapter_list_in_a_template_substitution_is_code(self, tmp_path):
        text = 'test("in a substitution", () => {\n  run(`${adapterModules().map(readSource)}`);\n});\n'
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::in a substitution"]

    def test_a_regex_taken_back_as_a_division_is_code_again(self, tmp_path):
        text = 'test("divides", () => {\n  const a = {} / 2; adapterModules().map(readSource);\n});\n'
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::divides"]

    def test_a_nested_test_file_is_read_and_a_production_module_is_not(self, tmp_path):
        _write(
            tmp_path / "vscode_extension/src/test/integration/smoke.test.ts", 'test("t", () => "src/commands.ts");\n'
        )
        _write(tmp_path / "vscode_extension/src/core.ts", 'test("t", () => "src/commands.ts");\n')
        assert _Q.measure_extension_source_reads(tmp_path) == ["vscode_extension/src/test/integration/smoke.test.ts::t"]


#: The backtick shapes before a helper: each once flipped the parity count that told a template literal's line from
#: a definition, the first three in the tree's own test files.
_BACKTICK_SHAPES = [
    pytest.param('const FENCE = "```";', id="fence-in-a-double-quoted-string"),
    pytest.param("const OPEN = '\\n```js\\n';", id="fence-in-a-single-quoted-string"),
    pytest.param('const SHELL = ["&&", "`"];', id="one-backtick-in-an-array"),
    pytest.param("const TICK = /`/;", id="backtick-in-a-regex"),
    pytest.param("const TICKS = /[`]+/g.test(x);", id="backtick-in-a-regex-class"),
    pytest.param("// a `quoted` name, then `one more", id="backtick-in-a-line-comment"),
    pytest.param("/* a ` in a block */ const x = 1;", id="backtick-in-a-block-comment-after-code-start"),
    pytest.param("const ESCAPED = `a \\` b`;", id="escaped-backtick-in-a-template"),
    pytest.param("const NESTED = `a ${`b ${'`'} c`} d`;", id="nested-template-holding-a-quoted-backtick"),
    pytest.param("const OBJECT = `${{ a: { b: '`' } }.a.b}`;", id="braces-inside-a-substitution"),
    pytest.param("const NOTE = `a ${b // a ` here\n} c`;", id="backtick-in-a-comment-inside-a-substitution"),
    pytest.param("const SLASH = /[/`]/;", id="slash-and-backtick-in-a-regex-class"),
    pytest.param("const RATIO = total / 2; const TICK = '`';", id="division-then-a-quoted-backtick"),
]


#: The ``/`` and line-break shapes before a helper: each once misled the lexer, or would have; every one a division
#: or a regex whose misreading skips or counts a bracket.
_SLASH_SHAPES = [
    pytest.param("const half = (n++ / 2) / (4);", id="divisions-after-a-postfix-increment"),
    pytest.param("const half = (n-- / 2) / (4);", id="divisions-after-a-postfix-decrement"),
    pytest.param("const r = {} / (2 +\n  1);", id="division-after-a-brace-read-again-as-code"),
    pytest.param("const r = [1][0] / (2) + (n) / [3][0];", id="divisions-after-brackets"),
    pytest.param('const s = "a\\\n(";', id="string-continued-onto-the-next-line"),
    pytest.param("const r = x.in / 2 + f(n / 3);", id="division-after-a-keyword-property"),
    pytest.param("const r = x?.of / 2 + f(n / 3);", id="division-after-an-optional-keyword-property"),
    pytest.param("if (f(x)) /\\(/.test(s);", id="regex-after-an-if-head"),
    pytest.param("while (n) /\\(/.test(s);", id="regex-after-a-while-head"),
    pytest.param("const r = g(x) / (2) + (n) / f(3);", id="divisions-after-a-call"),
    pytest.param("const r = x! / 2 + f(n / 3);", id="division-after-a-non-null-assertion"),
    pytest.param("const r = (x)! / 2 + f(n / 3);", id="division-after-a-parenthesised-non-null-assertion"),
    pytest.param("const r = of / 2 + f(n / 3);", id="division-after-of-outside-a-for-head"),
]

#: Reserved and contextual words, each read after ``.`` as a property name in :data:`_SLASH_CONTEXTS`.
_WORDS = (
    "break case catch class const continue debugger default delete do else enum export extends false finally for "
    "function if import in instanceof new null return super switch this throw true try typeof var void while with "
    "yield let static implements interface package private protected public await async as of get set type "
    "satisfies keyof readonly declare abstract namespace module infer is unique never any unknown from asserts"
).split()

#: What may precede a ``/``: each context's ``@`` stands for `` / 2 /g.length``, a regex where a regex may start and
#: two divisions where it may not, so the TypeScript compiler, the oracle, decides which.
_SLASH_CONTEXTS = {
    **{
        f"after {p}": f"x = a {p}@;"
        for p in "= += -= *= /= %= &= |= ^= **= <<= >>= >>>= &&= ||= ??= && || ?? + - * %".split()
    },
    **{f"after {p}": f"x = a {p}@;" for p in "** & | ^ < > <= >= == === != !== << >> >>> / in instanceof".split()},
    "after (": "f(@);",
    "after ,": "f(a,@);",
    "after [": "x = [@];",
    "after {": "{@}",
    "after ;": "f();@;",
    "after a ternary's ?": "x = a ?@ : b;",
    "after a ternary's :": "x = a ? b :@;",
    "after =>": "f(() =>@);",
    "after ...": "f(...@);",
    "after a prefix !": "x = !@;",
    "after ~": "x = ~@;",
    "after a substitution's ${": "x = `a${@}`;",
    "after a postfix ++": "x = n++@;",
    "after a postfix --": "x = n--@;",
    "after a call's )": "x = f(a)@;",
    "after ]": "x = a[0]@;",
    "after a block's }": "{ f() }\n@;",
    "after a double-quoted string": 'x = "s"@;',
    "after a single-quoted string": "x = 's'@;",
    "after a template literal": "x = `t`@;",
    "after a template's end": "x = `a${b}c`@;",
    "after a number": "x = 1@;",
    "after a decimal": "x = 1.5@;",
    "after a regex": "x = /r/@;",
    "after true": "x = true@;",
    "after null": "x = null@;",
    "after this": "x = this@;",
    "after an identifier": "x = y@;",
    "after a line comment": "x = y // c\n@;",
    "after a block comment": "x = y /* c */@;",
    **{f"after .{word}": f"x = y.{word}@;" for word in _WORDS},
    "after ?.in": "x = y?.in@;",
    "after a private #in": "class C { #in = 1; m() { return this.#in@; } }",
    "after x!": "x = y!@;",
    "after (x)!": "x = (y)!@;",
    "after a[0]!": "x = a[0]!@;",
    "after x.length!": "x = y.length!@;",
    "after x! !=": "x = y! !=@;",
    "after x as T": "x = y as T@;",
    "after x as const": "x = y as const@;",
    "after x as T[]": "x = y as T[]@;",
    "after x satisfies T": "x = y satisfies T@;",
    "after <T>x": "x = <T>y@;",
    "after f<T>(x)": "x = f<T>(y)@;",
    "after typeof x": "x = typeof y@;",
    "after an arrow's returned value": "f(() => y@);",
    "after of as a variable": "x = of@;",
    "after async as a variable": "x = async@;",
    "after typeof": "x = typeof@;",
    "after void": "void@;",
    "after delete": "delete@;",
    "after new": "new@;",
    "after throw": "throw@;",
    "after return": "function g() { return@; }",
    "after case": "switch (x) { case@: break; }",
    "after do": "do@; while (x);",
    "after else": "if (x) f(); else@;",
    "after export default": "export default@;",
    "after extends": "class C extends@ {}",
    "after of in a for head": "for (const a of@);",
    "after await": "async function g() { x = await@; }",
    "after await x": "async function g() { x = await y@; }",
    "after yield": "function* g() { yield@; }",
    "after yield x": "function* g() { yield y@; }",
    "after an if head": "if (f(x))@;",
    "after a while head": "while (x)@;",
    "after a for head": "for (;;)@;",
    "after a for of head": "for (const a of b)@;",
    "after a for await head": "async function g() { for await (const a of b)@; }",
    "after a with head": "with (x)@;",
    "after a do while head": "do f(); while (x)@;",
    "after break": "for (;;) { break\n@; }",
    "after continue": "for (;;) { continue\n@; }",
    "after debugger": "debugger\n@;",
}

#: The contexts the lexer misreads, each asserted to disagree with the compiler: a division after an expression's
#: ``}`` or a type argument list's ``>`` read as a regex, and a regex starting the line after a statement the line
#: break alone ended read as a division. Their keys are the list the ratchet's documented limits name, held equal by
#: a closed test.
_LEXER_BLIND_SPOTS = {
    "x = {} / 2": "x = {}@;",
    "x = function () {} / 2": "x = function () {}@;",
    "x = class {} / 2": "x = class {}@;",
    "x = y as A<T> / 2": "x = y as A<T>@;",
    "let x": "let x\n@;",
    'import x from "y"': 'import x from "y"\n@;',
    "break a": "a: for (;;) { break a\n@; }",
}


class TestTheExtensionSourceReadsLexer:
    """The lexer that tells code from strings, templates, comments and regexes; each case once cut a body wrong."""

    def test_the_reviewers_plant_a_column_0_const_in_a_template_literal_then_a_read_is_listed(self, tmp_path):
        text = (
            'test("earlier", () => {\n  assert.equal(fence(), "```");\n});\n'
            'test("planted", () => {\n  const markup = `\nconst zzPlantedMarkup = "<p>";\n`;\n'
            '  fs.readFileSync("src/commands.ts", "utf8");\n  run(markup);\n});\n'
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::planted"]

    @pytest.mark.parametrize("shape", _BACKTICK_SHAPES)
    def test_a_backtick_shape_before_a_helper_that_reads_names_the_test_using_it(self, tmp_path, shape):
        text = (
            f"{shape}\n"
            'test("before", () => {\n  run();\n});\n'
            'function reader() {\n  return readSource("src/commands.ts");\n}\n'
            'test("uses the reader", () => {\n  reader();\n});\n'
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::uses the reader"]

    @pytest.mark.parametrize("shape", _BACKTICK_SHAPES)
    def test_a_backtick_shape_keeps_a_template_literals_column_0_lines_out(self, tmp_path, shape):
        text = (
            f"{shape}\n"
            'test("reads", () => {\n  const fixture = `\nfunction f() {}\ntest("inner", () => {});\n`;\n'
            '  readSource("src/commands.ts");\n  run(fixture);\n});\n'
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::reads"]

    def test_a_definition_inside_a_block_is_no_top_level_name(self, tmp_path):
        text = 'test("reads", () => {\n  {\nconst inner = 1;\n  }\n  readSource("src/commands.ts");\n});\n'
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::reads"]

    def test_a_comment_after_code_is_blanked(self, tmp_path):
        assert (
            _source_reads(tmp_path, 'test("quiet", () => {\n  run(); /* readSource("src/commands.ts") */\n});\n') == []
        )

    @pytest.mark.parametrize(
        "comment",
        [
            pytest.param("// adapterModules().map(readSource);", id="line-comment"),
            pytest.param("/* adapterModules().map(readSource); */", id="block-comment"),
            pytest.param("run(); // adapterModules().map(readSource);", id="line-comment-after-code"),
        ],
    )
    def test_a_commented_out_adapter_list_read_is_no_read(self, tmp_path, comment):
        assert _source_reads(tmp_path, f'test("quiet", () => {{\n  {comment}\n}});\n') == []

    def test_an_adapter_list_read_in_code_is_listed(self, tmp_path):
        text = 'test("reads", () => {\n  adapterModules().map(readSource);\n});\n'
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::reads"]

    @pytest.mark.parametrize("division", ["x.in / 2", "x! / 2", "(x)! / 2"])
    def test_the_reviewers_division_after_a_property_or_a_non_null_assertion_hides_no_adapter_read(
        self, tmp_path, division
    ):
        text = (
            'test("reads", () => {\n'
            f'  {division}; adapterModules().map(m => readSource(path.posix.join("src", m))); 4 / 2\n'
            "});\n"
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::reads"]

    @pytest.mark.parametrize("line", _SLASH_SHAPES)
    def test_a_division_or_a_continued_string_before_a_helper_that_reads_names_the_test_using_it(self, tmp_path, line):
        text = (
            f"{line}\n"
            'test("before", () => {\n  run();\n});\n'
            'function reader() {\n  return readSource("src/commands.ts");\n}\n'
            'test("uses the reader", () => {\n  reader();\n});\n'
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::uses the reader"]

    def test_a_division_after_an_object_literal_blames_a_later_helpers_read_on_the_test_before_it(self, tmp_path):
        """A named blind spot: the division is read as a regex, which skips a ``(``, and the helper is dropped."""
        text = (
            "const r = {} / 2 + f(n / 3);\n"
            'test("before", () => {\n  run();\n});\n'
            'function reader() {\n  return readSource("src/commands.ts");\n}\n'
            'test("uses the reader", () => {\n  reader();\n});\n'
        )
        assert _source_reads(tmp_path, text) == ["vscode_extension/src/a.test.ts::before"]

    def test_the_tree_reads_no_adapter(self):
        assert _Q.measure_extension_source_reads(REPO_ROOT) == []


#: Read every test file through the TypeScript compiler: its top-level function and ``let``/``const`` names and its
#: ``test``/``it`` statements with a string-literal name, each with its line (``\n`` alone breaks a line), and the
#: offset (in code points) where each string, template literal and regular expression starts.
_TS_ORACLE = r"""
const ts = require(process.argv[2]);
const fs = require("fs");
const result = {};
for (const file of process.argv.slice(3)) {
  const text = fs.readFileSync(file, "utf8");
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  const line = (node) => text.slice(0, node.getStart(sf)).split("\n").length;
  const definitions = [];
  for (const s of sf.statements) {
    if (ts.isFunctionDeclaration(s) && s.name) definitions.push([line(s), s.name.text]);
    if (ts.isVariableStatement(s) && s.declarationList.flags & (ts.NodeFlags.Let | ts.NodeFlags.Const)) {
      for (const d of s.declarationList.declarations) {
        if (ts.isIdentifier(d.name)) definitions.push([line(s), d.name.text]);
      }
    }
  }
  const cases = [];
  const visit = (node) => {
    if (ts.isExpressionStatement(node) && ts.isCallExpression(node.expression)) {
      const callee = node.expression.expression;
      const base = ts.isPropertyAccessExpression(callee) ? callee.expression : callee;
      const first = node.expression.arguments[0];
      const literal = first && (ts.isStringLiteral(first) || ts.isNoSubstitutionTemplateLiteral(first)
        || ts.isTemplateExpression(first));
      if (ts.isIdentifier(base) && (base.text === "test" || base.text === "it") && literal) {
        cases.push([line(node), first.getText(sf).slice(1, -1)]);
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  const points = [];
  for (let unit = 0, point = 0; unit <= text.length; point++) {
    points[unit] = point;
    unit += unit < text.length && text.codePointAt(unit) > 0xffff ? 2 : 1;
  }
  const literals = { string: [], template: [], regex: [] };
  const kinds = new Map([
    [ts.SyntaxKind.StringLiteral, "string"],
    [ts.SyntaxKind.NoSubstitutionTemplateLiteral, "template"],
    [ts.SyntaxKind.TemplateExpression, "template"],
    [ts.SyntaxKind.RegularExpressionLiteral, "regex"],
  ]);
  const collect = (node) => {
    const kind = kinds.get(node.kind);
    if (kind) literals[kind].push(points[node.getStart(sf)]);
    ts.forEachChild(node, collect);
  };
  collect(sf);
  result[file] = { definitions, cases, literals };
}
process.stdout.write(JSON.stringify(result));
"""


#: The lexer's literal states by the oracle's names.
_LITERAL_KINDS = {_Q._TsState.STRING: "string", _Q._TsState.TEMPLATE: "template", _Q._TsState.REGEX: "regex"}


class TestTheLexerAgreesWithTheTypeScriptCompiler:
    """An independent oracle: the TypeScript compiler's reading of every extension test file.

    For each file the lexer's top-level definitions and test cases equal the compiler's (the extension's own
    ``typescript``), line for line, and so does where each of its strings, template literals and regular
    expressions starts, offset for offset: a ``/`` the lexer misreads moves or adds a regular expression.
    """

    @staticmethod
    def _compiler(tmp_path, files):
        node = node_support.requires_node()
        typescript = REPO_ROOT / "vscode_extension/node_modules/typescript"
        if not typescript.is_dir():
            if node_support.SKIP_NODE:
                pytest.skip("--skip-node was passed and vscode_extension/node_modules holds no typescript")
            pytest.fail("vscode_extension/node_modules/typescript is absent: run `python scripts/dev.py install`")
        script = tmp_path / "oracle.js"
        script.write_text(_TS_ORACLE, encoding="utf-8", newline="\n")
        run = subprocess.run(
            [node, str(script), str(typescript), *map(str, files)], capture_output=True, encoding="utf-8", check=True
        )
        return json.loads(run.stdout)

    @staticmethod
    def _literals(text):
        lexer = _Q._TsLexer(text)
        lexer.run()
        return {
            kind: [offset for offset, state in lexer.literals if state is literal]
            for literal, kind in _LITERAL_KINDS.items()
        }

    def test_the_lexers_shapes(self, tmp_path):
        """Every slash and backtick shape the lexer tests name, its literals where the compiler finds them."""
        files = []
        for index, shape in enumerate([*_SLASH_SHAPES, *_BACKTICK_SHAPES]):
            files.append(tmp_path / f"shape{index}.ts")
            files[-1].write_text(f"{shape.values[0]}\nconst after = '(';\n", encoding="utf-8", newline="\n")
        compiler = self._compiler(tmp_path, files)
        for path in files:
            literals = compiler[str(path)]["literals"]
            assert self._literals(path.read_text(encoding="utf-8")) == {
                kind: sorted(literals[kind]) for kind in _LITERAL_KINDS.values()
            }, path.read_text(encoding="utf-8")

    def test_every_slash_context(self, tmp_path):
        """Each context's literals where the compiler finds them, but each blind spot's, which differ."""
        contexts = {**_SLASH_CONTEXTS, **_LEXER_BLIND_SPOTS}
        files = {}
        for index, (name, context) in enumerate(contexts.items()):
            files[name] = tmp_path / f"context{index}.ts"
            files[name].write_text(
                f"{context.replace('@', ' / 2 /g.length')}\nconst after = '(';\n", encoding="utf-8", newline="\n"
            )
        compiler = self._compiler(tmp_path, list(files.values()))
        agree = {}
        for name, path in files.items():
            literals = compiler[str(path)]["literals"]
            expected = {kind: sorted(literals[kind]) for kind in _LITERAL_KINDS.values()}
            agree[name] = self._literals(path.read_text(encoding="utf-8")) == expected
        assert sorted(name for name, same in agree.items() if not same) == sorted(_LEXER_BLIND_SPOTS)

    def test_every_test_file_of_the_tree(self, tmp_path):
        files = sorted((REPO_ROOT / _Q.EXTENSION_TEST_ROOT).rglob("*.test.ts"), key=Path.as_posix)
        assert len(files) > 50
        compiler = self._compiler(tmp_path, files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            segments = _Q._ts_segments(text)

            def found(kind, segments=segments, text=text):
                return {
                    (
                        text.count("\n", 0, match.start()) + 1,
                        match.group(1) or match.group(2) if kind is _Q._TS_DEFINITION else match.group(2),
                    )
                    for match, _ in segments
                    if match.re is kind
                }

            expected = compiler[str(path)]
            assert found(_Q._TS_DEFINITION) == {tuple(item) for item in expected["definitions"]}, path.name
            assert found(_Q._TS_TEST_CASE) == {tuple(item) for item in expected["cases"]}, path.name
            literals = {kind: sorted(expected["literals"][kind]) for kind in _LITERAL_KINDS.values()}
            assert self._literals(text) == literals, path.name


class TestTheExtensionSourceReadsZeroCheck:
    @staticmethod
    def _run(tmp_path, command, reads):
        measurement = _measurement(extension_source_reads=reads)
        return _Q.run([*command, "--repo-root", str(tmp_path)], measure_tree=lambda root: measurement)

    @staticmethod
    def _baseline_at(tmp_path, baseline):
        (tmp_path / "scripts").mkdir(exist_ok=True)
        _Q.write_baseline(tmp_path / _Q.BASELINE, baseline)

    def test_the_key_is_retired_and_the_first_baseline_lacks_it(self):
        assert "extension_source_reads" in _Q.RETIRED_KEYS
        assert "extension_source_reads" not in _Q.MEASURED_KEYS
        assert "extension_source_reads" not in _baseline()

    def test_a_planted_read_of_the_adapter_fails_check_and_update_naming_the_test_case(self, tmp_path, capsys):
        reads = _source_reads(tmp_path, 'test("reads the adapter", () => {\n  readSource("src/commands.ts");\n});\n')
        self._baseline_at(tmp_path, _baseline())
        assert self._run(tmp_path, ["check"], reads) == 1
        assert "vscode_extension/src/a.test.ts::reads the adapter" in capsys.readouterr().out
        assert self._run(tmp_path, ["update"], reads) == 1
        assert self._run(tmp_path, ["update", "--initial"], reads) == 1

    def test_an_empty_measurement_passes(self, tmp_path):
        self._baseline_at(tmp_path, _baseline())
        assert self._run(tmp_path, ["check"], []) == 0

    def test_a_baseline_holding_the_retired_key_fails_check_and_update_drops_it(self, tmp_path, capsys):
        self._baseline_at(tmp_path, {**_baseline(), "extension_source_reads": []})
        assert self._run(tmp_path, ["check"], []) == 1
        assert "extension_source_reads" in capsys.readouterr().err
        assert self._run(tmp_path, ["update"], []) == 0
        assert "extension_source_reads" in capsys.readouterr().out
        assert "extension_source_reads" not in _Q.read_baseline(tmp_path / _Q.BASELINE)
        assert self._run(tmp_path, ["check"], []) == 0

    def test_init_refuses_the_retired_key(self, tmp_path, capsys):
        self._baseline_at(tmp_path, _baseline())
        assert self._run(tmp_path, ["init", "extension_source_reads"], []) == 1
        assert _Q.RETIRED_KEYS["extension_source_reads"] in capsys.readouterr().err
        assert "extension_source_reads" not in _Q.read_baseline(tmp_path / _Q.BASELINE)


def test_the_extensions_production_modules_are_sized_and_its_tests_are_not(tmp_path):
    _write(tmp_path / "vscode_extension/src/commands.ts", _lines(3001))
    _write(tmp_path / "vscode_extension/src/core.ts", _lines(4))
    _write(tmp_path / "vscode_extension/src/core.test.ts", _lines(3100))
    _write(tmp_path / "vscode_extension/src/test/integration/runTests.ts", _lines(3100))
    measurement = _Q.measure(
        tmp_path,
        mypy_runner=lambda root, package: (0, "Success: no issues found in 1 source file\n"),
        citation_files=lambda root: ([], set()),
    )
    assert {key: value for key, value in measurement.limited["module_lines"].items() if key.endswith(".ts")} == {
        "vscode_extension/src/commands.ts": 3001,
        "vscode_extension/src/core.ts": 4,
    }
    baseline = _baseline()
    assert any(
        "vscode_extension/src/commands.ts: new entry" in item for item in _Q.compare(baseline, measurement).growth
    )


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


class TestTheCommandLine:
    @staticmethod
    def _run(tmp_path, command, measurement):
        return _Q.run([*command, "--repo-root", str(tmp_path)], measure_tree=lambda root: measurement)

    def _read(self, tmp_path):
        return json.loads((tmp_path / _Q.BASELINE).read_text(encoding="utf-8"))

    def test_initial_writes_the_first_baseline_and_only_the_first(self, tmp_path):
        (tmp_path / "scripts").mkdir()
        measurement = _measurement(function_length={"m::f": 300, "m::g": 10})
        assert self._run(tmp_path, ["update", "--initial"], measurement) == 0
        assert self._read(tmp_path)["function_length"] == {"m::f": 300}
        assert self._run(tmp_path, ["update", "--initial"], measurement) == 1

    def test_check_fails_on_growth_and_update_refuses_it(self, tmp_path):
        (tmp_path / "scripts").mkdir()
        self._run(tmp_path, ["update", "--initial"], _measurement(function_length={"m::f": 300}))
        grown = _measurement(function_length={"m::f": 301})
        assert self._run(tmp_path, ["check"], grown) == 1
        assert self._run(tmp_path, ["update"], grown) == 1
        assert self._read(tmp_path)["function_length"] == {"m::f": 300}

    def test_update_lowers_and_then_check_passes(self, tmp_path):
        (tmp_path / "scripts").mkdir()
        self._run(tmp_path, ["update", "--initial"], _measurement(function_length={"m::f": 300}))
        lower = _measurement(function_length={"m::f": 250})
        assert self._run(tmp_path, ["update"], lower) == 0
        assert self._read(tmp_path)["function_length"] == {"m::f": 250}
        assert self._run(tmp_path, ["check"], lower) == 0

    def test_a_line_citation_fails_check(self, tmp_path, capsys):
        (tmp_path / "scripts").mkdir()
        self._run(tmp_path, ["update", "--initial"], _measurement())
        assert self._run(tmp_path, ["check"], _measurement(line_citations=[f"x.md: {_CITED}"])) == 1
        assert _CITED in capsys.readouterr().out

    def test_check_without_a_baseline_fails(self, tmp_path):
        assert self._run(tmp_path, ["check"], _measurement()) == 1

    def test_check_names_a_lowered_value_and_passes(self, tmp_path, capsys):
        (tmp_path / "scripts").mkdir()
        self._run(tmp_path, ["update", "--initial"], _measurement(function_length={"m::f": 300}))
        capsys.readouterr()
        assert self._run(tmp_path, ["check"], _measurement(function_length={"m::f": 250})) == 0
        assert "m::f: 300 -> 250" in capsys.readouterr().out
        assert self._read(tmp_path)["function_length"] == {"m::f": 300}

    def test_initial_goes_with_update_alone(self, tmp_path):
        with pytest.raises(SystemExit) as raised:
            self._run(tmp_path, ["check", "--initial"], _measurement())
        assert raised.value.code == 2

    def test_initial_refuses_while_a_line_citation_exists(self, tmp_path):
        (tmp_path / "scripts").mkdir()
        assert self._run(tmp_path, ["update", "--initial"], _measurement(line_citations=[f"x.md: {_CITED}"])) == 1
        assert not (tmp_path / _Q.BASELINE).exists()

    def test_update_refuses_a_grown_mypy_count(self, tmp_path):
        (tmp_path / "scripts").mkdir()
        self._run(tmp_path, ["update", "--initial"], _measurement())
        grown = _measurement(mypy={"swcraft_tools": 11, "swcraft_mcp": 2, "swcraft_agent": 2})
        assert self._run(tmp_path, ["update"], grown) == 1
        assert self._read(tmp_path)["mypy"]["errors"]["swcraft_tools"] == 10

    def test_an_incomparable_baseline_exits_one(self, tmp_path, capsys):
        (tmp_path / "scripts").mkdir()
        self._run(tmp_path, ["update", "--initial"], _measurement())
        baseline = self._read(tmp_path)
        baseline["limits"]["complexity"] = 40
        _Q.write_baseline(tmp_path / _Q.BASELINE, baseline)
        assert self._run(tmp_path, ["check"], _measurement()) == 1
        assert "limits" in capsys.readouterr().err


class TestInit:
    """``init <key>`` creates an absent measured key and never re-records a present one."""

    @staticmethod
    def _run(tmp_path, command, measurement):
        return _Q.run([*command, "--repo-root", str(tmp_path)], measure_tree=lambda root: measurement)

    @staticmethod
    def _without(tmp_path, key):
        """A first baseline at *tmp_path* with *key* removed."""
        (tmp_path / "scripts").mkdir()
        baseline = _Q.initial_baseline(_measurement(function_length={"m::f": 300}, test_file_lines={"t.py": 3100}))
        del baseline[key]
        _Q.write_baseline(tmp_path / _Q.BASELINE, baseline)
        return baseline

    def test_it_writes_exactly_the_absent_key_from_the_tree(self, tmp_path):
        before = self._without(tmp_path, "test_file_lines")
        tree = _measurement(function_length={"m::f": 301}, test_file_lines={"t.py": 3200, "u.py": 10})
        assert self._run(tmp_path, ["init", "test_file_lines"], tree) == 0
        after = json.loads((tmp_path / _Q.BASELINE).read_text(encoding="utf-8"))
        assert after["test_file_lines"] == {"t.py": 3200}
        assert {key: value for key, value in after.items() if key != "test_file_lines"} == before
        assert list(after) == list(_Q.initial_baseline(tree))
        assert self._run(tmp_path, ["check"], tree) == 1  # the grown m::f is still held at 300

    @pytest.mark.parametrize(
        "key", ["function_length", "docstring_lines", "parameters", "mypy", "test_rule", "private_crossings"]
    )
    def test_every_measured_kind_of_key_is_written_from_the_tree(self, tmp_path, key):
        before = self._without(tmp_path, key)
        if key in _Q.LIMITS:
            del before["limits"][key]
            _Q.write_baseline(tmp_path / _Q.BASELINE, before)
        tree = _measurement(
            function_length={"m::f": 301, "m::g": 5},
            test_file_lines={"t.py": 3100},
            parameters={"m::f": 7, "m::g": 5},
            mypy={"swcraft_tools": 7, "swcraft_mcp": 0, "swcraft_agent": 1},
            test_rule={"tests/test_x.py::test_y": "a phrase"},
            private_crossings={"p/b.py::_x": "pkg.a"},
        )
        assert self._run(tmp_path, ["init", key], tree) == 0
        after = _Q.read_baseline(tmp_path / _Q.BASELINE)
        assert after[key] == _Q.initial_baseline(tree)[key]
        assert after["limits"] == _Q.LIMITS
        assert list(after) == list(_Q.initial_baseline(tree))

    def test_a_baseline_without_a_limits_table_is_refused_with_exit_1(self, tmp_path, capsys):
        baseline = self._without(tmp_path, "test_file_lines")
        del baseline["limits"]
        _Q.write_baseline(tmp_path / _Q.BASELINE, baseline)
        written = (tmp_path / _Q.BASELINE).read_bytes()
        assert self._run(tmp_path, ["init", "test_file_lines"], _measurement()) == 1
        assert "no limits table" in capsys.readouterr().err
        assert (tmp_path / _Q.BASELINE).read_bytes() == written

    def test_init_without_a_baseline_is_refused_with_exit_1(self, tmp_path, capsys):
        (tmp_path / "scripts").mkdir()
        assert self._run(tmp_path, ["init", "test_file_lines"], _measurement()) == 1
        assert "no baseline" in capsys.readouterr().err
        assert not (tmp_path / _Q.BASELINE).exists()

    @pytest.mark.parametrize(
        "key", ["test_file_lines", "function_length", "docstring_lines", "mypy", "test_rule", "private_crossings"]
    )
    def test_a_present_key_is_refused_and_nothing_changes(self, tmp_path, capsys, key):
        (tmp_path / "scripts").mkdir()
        self._run(tmp_path, ["update", "--initial"], _measurement(test_file_lines={"t.py": 3100}))
        written = (tmp_path / _Q.BASELINE).read_bytes()
        grown = _measurement(
            test_file_lines={"t.py": 3900}, mypy={"swcraft_tools": 99, "swcraft_mcp": 2, "swcraft_agent": 2}
        )
        assert self._run(tmp_path, ["init", key], grown) == 1
        assert key in capsys.readouterr().err
        assert (tmp_path / _Q.BASELINE).read_bytes() == written

    @pytest.mark.parametrize("key", ["limits", "line_citations", "no_such_key"])
    def test_an_unknown_key_is_refused(self, tmp_path, capsys, key):
        self._without(tmp_path, "test_file_lines")
        written = (tmp_path / _Q.BASELINE).read_bytes()
        assert self._run(tmp_path, ["init", key], _measurement()) == 1
        assert ", ".join(_Q.MEASURED_KEYS) in capsys.readouterr().err
        assert (tmp_path / _Q.BASELINE).read_bytes() == written

    @pytest.mark.parametrize("command", [["check"], ["update"]])
    def test_check_and_update_refuse_an_absent_key_and_name_init(self, tmp_path, capsys, command):
        self._without(tmp_path, "test_file_lines")
        written = (tmp_path / _Q.BASELINE).read_bytes()
        assert self._run(tmp_path, command, _measurement(function_length={"m::f": 300})) == 1
        error = capsys.readouterr().err
        assert "test_file_lines" in error and "init <key>" in error
        assert (tmp_path / _Q.BASELINE).read_bytes() == written

    def test_a_limit_the_baseline_lacks_is_added_with_the_key(self, tmp_path):
        self._without(tmp_path, "test_file_lines")
        baseline = _Q.read_baseline(tmp_path / _Q.BASELINE)
        del baseline["limits"]["test_file_lines"]
        _Q.write_baseline(tmp_path / _Q.BASELINE, baseline)
        assert self._run(tmp_path, ["init", "test_file_lines"], _measurement()) == 0
        assert _Q.read_baseline(tmp_path / _Q.BASELINE)["limits"] == _Q.LIMITS

    @pytest.mark.parametrize("command", [["init"], ["check", "mypy"], ["update", "mypy"]])
    def test_a_key_goes_with_init_alone(self, tmp_path, command):
        with pytest.raises(SystemExit) as raised:
            self._run(tmp_path, command, _measurement())
        assert raised.value.code == 2


def test_the_committed_baseline_was_written_by_this_script():
    """The baseline's limits and mypy arguments are the script's: a count is compared like with like."""
    baseline = _Q.read_baseline(REPO_ROOT / _Q.BASELINE)
    assert baseline["limits"] == _Q.LIMITS
    assert baseline["mypy"]["arguments"] == list(_Q.MYPY_ARGUMENTS)
    assert baseline["mypy"]["mypypath"] == list(_Q.MYPY_PATH)
    assert set(baseline["mypy"]["errors"]) == set(_Q.MYPY_PACKAGES)


def test_every_measured_root_is_a_directory_of_this_checkout_holding_python() -> None:
    """A missing root is skipped by the measurement, so a wrong one would shrink it and still pass."""
    roots = {*_Q.SOURCE_ROOTS, *_Q.PACKAGE_ROOTS, *_Q.MYPY_PACKAGES.values(), *_Q.MYPY_PATH}
    roots |= {*_Q.CITATION_TREES, *_Q.TEST_TREES, *_Q._PROJECTS}
    for root in sorted(roots):
        assert (REPO_ROOT / root).is_dir(), root
    for root in sorted({*_Q.SOURCE_ROOTS, *_Q.TEST_TREES}):
        assert next((REPO_ROOT / root).rglob("*.py"), None) is not None, root
    open_test_trees = [tree for tree in _Q.TEST_FILE_TREES if tree not in _Q.CLOSED_TEST_TREES]
    for tree in open_test_trees:
        assert (REPO_ROOT / tree).is_dir(), tree
    assert next((REPO_ROOT / _Q.EXTENSION_TEST_ROOT).rglob("*.test.ts"), None) is not None


def test_each_test_file_tree_holds_modules() -> None:
    """Each scan of the test trees reads every project's test directory, and each holds tests.

    Set equality, not non-emptiness: a pattern that still matched some projects would drop a tree silently.
    Not reached: a project named neither in ``dev.py``'s ``TEST_PROJECTS`` nor here, and a scan with a list of
    test trees of its own that this test does not name.
    """
    dev = dev_module()
    assert set(dev.TEST_DIRECTORIES) == set(dev.TEST_PROJECTS)
    project_trees = {
        (dev.project_test_dir(REPO_ROOT, project) / dev.TEST_DIRECTORIES[project]).relative_to(REPO_ROOT).as_posix()
        for project in dev.TEST_PROJECTS
    }
    assert set(_Q.TEST_TREES) == project_trees
    assert set(platform_io.TEST_TREES) == project_trees
    assert {tree.relative_to(REPO_ROOT).as_posix() for tree in conftest_scan.TEST_TREES} == project_trees
    assert set(_Q.TEST_FILE_TREES) == project_trees | set(_Q.CLOSED_TEST_TREES)
    for tree in sorted(_Q.TEST_FILE_TREES):
        if tree in _Q.CLOSED_TEST_TREES and not (REPO_ROOT / tree).is_dir():
            continue
        assert next((REPO_ROOT / tree).rglob("test_*.py"), None) is not None, tree
