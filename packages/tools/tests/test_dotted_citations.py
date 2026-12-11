"""The dotted citation reader, each refusal shown firing, each pass and each prose shape silent.

The gates read the product packages; these tests read planted packages under
``tmp_path`` so every refusal can be shown without a shipped file carrying a
broken citation.
"""

from __future__ import annotations

import shutil
import textwrap
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import dotted_citations
import pytest
from dotted_citations import (
    code_spans,
    dotted_failure,
    dotted_failures,
    dotted_tokens,
    is_dotted_citation,
    without_fences,
)

ALPHA = {
    "__init__.py": "from .core import Engine\nfrom os import path as ospath\n",
    "core.py": """\
        class Engine:
            def start(self) -> None:
                self.running = True

        class Outer:
            class Inner:
                def deep(self) -> None:
                    pass

        TWICE = 1
        TWICE = 2
        """,
    "facade/__init__.py": "from .impl import PUBLIC\n",
    "facade/impl.py": "PUBLIC = 1\n_HIDDEN = 2\n",
    "writer/__init__.py": "",
    "writer/mutations.py": "MUTATION = 1\n",
    "writer/sub/__init__.py": "",
    "writer/sub/leaf.py": "LEAF = 1\n",
    "imports.py": "import alpha.core\nimport alpha.core as core_alias\n",
    "cycle_a.py": "from .cycle_b import LOOP\n",
    "cycle_b.py": "from .cycle_a import LOOP\n",
    "reexport.py": """\
        from alpha import writer as nested
        from alpha.core import Engine
        from json import JSONDecoder
        """,
    # Modules named like the first segment of the prose shapes, so no prose case passes for want of a module.
    "tasks.py": "",
    "requirements.py": "",
    "document.py": "",
    "types.py": "UnionType = 1\nPRODUCT_ONLY = 2\n",
    "derived.py": "",
    "validator.py": "",
    "guide.py": "",
    # Named like a standard-library module; the test that reads it makes that module unimportable.
    "winreg.py": "PRODUCT_ONLY = 1\n",
    "mixed/__init__.py": "",
    "mixed/part.py": "PART = 1\n",
    "py.typed": "",
    # A directory under a package that is no package.
    "writer/assets/style.css": "",
}
BETA = {
    "__init__.py": "",
    "core.py": "ONLY_IN_BETA = 1\nTWO_OWNERS = 1\n",
    "other.py": "TWO_OWNERS = 2\n",
    # With alpha's `mixed/`, a prefix that is both a package and a module.
    "mixed.py": "MIXED = 1\n",
}


def _plant(root: Path, files: dict[str, str]) -> Path:
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8", newline="\n")
    return root


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, ...]:
    return (_plant(tmp_path / "alpha", ALPHA), _plant(tmp_path / "beta", BETA))


def test_code_spans_reads_single_and_double_backticks_with_offsets() -> None:
    text = "a `one.two` and ``three.four`` end"
    assert list(code_spans(text)) == [(2, "one.two"), (16, "three.four")]


@pytest.mark.parametrize(
    ("text", "spans"),
    [
        pytest.param("``a `x` b`` and `c.D`", ["a `x` b", "c.D"], id="single-run-inside-a-double-span"),
        pytest.param("`x``c.D``y`", ["x``c.D``y"], id="double-run-inside-a-single-span"),
        pytest.param("```c.D``` ``e.F``", ["c.D", "e.F"], id="triple-run"),
        pytest.param("`` unclosed `c.D`", ["c.D"], id="unclosed-run-is-text"),
        pytest.param("a \\` b and `c.D`", ["c.D"], id="escaped-backtick-opens-nothing"),
        pytest.param("a \\\\`c.D`", ["c.D"], id="escaped-backslash-leaves-the-run-whole"),
        pytest.param("\\``c.D` x", ["c.D"], id="escaped-backtick-leaves-the-rest-of-its-run"),
        pytest.param("`a\\` and `c.D`", ["a\\", "c.D"], id="backslash-is-literal-inside-a-span"),
    ],
)
def test_a_span_closes_on_the_next_run_of_its_own_length(text: str, spans: list[str]) -> None:
    assert [span for _, span in code_spans(text)] == spans


def test_a_span_holding_single_backticks_hides_no_later_citation(roots: tuple[Path, ...]) -> None:
    found = dotted_failures("``literal `x` example`` and `alpha.core.MISSING`", roots=roots)
    assert len(found) == 1 and "alpha.core.MISSING" in found[0]
    assert dotted_failures("`x``alpha.core.MISSING``y`", roots=roots) == []


def test_an_escaped_backtick_hides_no_later_citation(roots: tuple[Path, ...]) -> None:
    found = dotted_failures("Escaped \\` character and `alpha.core.MISSING`.", roots=roots)
    assert len(found) == 1 and "alpha.core.MISSING" in found[0]
    assert dotted_failures("Unescaped ` character and `alpha.core.MISSING`.", roots=roots) == []


def test_dotted_tokens_strips_a_role_a_tilde_and_a_call() -> None:
    text = "`:func:~alpha.core.Engine` `alpha.core.Engine.start()` `:func::alpha.core.Engine` `x = y.z`"
    assert [token for _, token in dotted_tokens(text)] == ["alpha.core.Engine", "alpha.core.Engine.start"]


@pytest.mark.parametrize(
    ("token", "names"),
    [
        pytest.param("alpha.core.MISSING", ["alpha.core"], id="absent-leaf"),
        pytest.param("alpha.core.Engine.stop", ["alpha.core"], id="absent-method"),
        pytest.param("reexport.Engine.stop", ["alpha.reexport"], id="absent-after-an-import-followed"),
        pytest.param("alpha.core.missing_lower", ["alpha.core"], id="package-qualified-lowercase"),
        pytest.param("writer/mutations.missing_lower", ["alpha.writer.mutations"], id="path-form-lowercase"),
        pytest.param("alpha/writer/mutations.MISSING", ["alpha.writer.mutations"], id="path-form-with-the-root"),
        pytest.param("src/alpha/core.MISSING", ["alpha.core"], id="path-form-under-src"),
        pytest.param("packages/tools/src/alpha/core.MISSING", ["alpha.core"], id="path-form-under-a-package-src"),
        pytest.param("types.MISSING", ["alpha.types"], id="product-module-named-like-the-standard-library"),
        pytest.param("alpha.imports.alpha.core.Engine.stop", ["alpha.imports"], id="absent-after-a-plain-import"),
        pytest.param("alpha.imports.core_alias.Engine.stop", ["alpha.imports"], id="absent-after-an-import-as"),
        pytest.param("alpha.cycle_a.LOOP", ["alpha.cycle_a"], id="import-cycle"),
        pytest.param("core.MISSING_CONST", ["alpha.core", "beta.core"], id="ambiguous-prefix-none-resolves"),
        pytest.param("writer/mutations.MISSING", ["alpha.writer.mutations"], id="path-form"),
        pytest.param("alpha.core.Engine.running", ["alpha.core"], id="instance-attribute"),
    ],
)
def test_a_dangling_marked_name_is_refused(roots: tuple[Path, ...], token: str, names: list[str]) -> None:
    assert is_dotted_citation(token, roots=roots)
    failure = dotted_failure(token, roots=roots)
    assert token in failure
    for name in names:
        assert name in failure


def test_a_package_prefix_that_does_not_bind_a_name_is_refused_with_its_one_owner(roots: tuple[Path, ...]) -> None:
    tried, hint = dotted_failure("facade._HIDDEN", roots=roots).split(";")
    assert "alpha.facade" in tried and "alpha.facade.impl" not in tried
    assert "alpha.facade.impl" in hint


def test_a_name_with_several_owners_is_refused_with_no_hint(roots: tuple[Path, ...]) -> None:
    failure = dotted_failure("facade.TWO_OWNERS", roots=roots)
    assert failure and ";" not in failure


@pytest.mark.parametrize(
    ("deleted", "token"),
    [
        pytest.param("writer/mutations.py", "writer/mutations.MUTATION", id="path-form"),
        pytest.param("writer/sub/leaf.py", "sub/leaf.LEAF", id="path-form-trailing-part"),
        pytest.param("writer/sub/leaf.py", "writer.sub.leaf.LEAF", id="package-relative"),
        pytest.param("writer/sub/leaf.py", "sub.leaf.LEAF", id="package-relative-trailing-part"),
        pytest.param("mixed/part.py", "mixed.part.PART", id="package-relative-under-a-package-and-a-module"),
    ],
)
def test_a_name_of_a_deleted_module_is_refused(roots: tuple[Path, ...], deleted: str, token: str) -> None:
    """Deleting the module turns its citation into a refusal, never into prose."""
    assert is_dotted_citation(token, roots=roots)
    assert dotted_failure(token, roots=roots) == ""
    (roots[0] / deleted).unlink()
    assert is_dotted_citation(token, roots=roots)
    assert dotted_failure(token, roots=roots)


def test_a_deleted_module_s_path_form_refusal_names_no_module_tried(roots: tuple[Path, ...]) -> None:
    """The refusal is the deleted module's, not the absent name's of a module still there."""
    assert "alpha.writer.mutations" in dotted_failure("writer/mutations.MISSING", roots=roots)
    (roots[0] / "writer" / "mutations.py").unlink()
    refusal = dotted_failure("writer/mutations.MISSING", roots=roots)
    assert refusal and "alpha.writer.mutations" not in refusal


def test_dotted_failures_skips_the_listed_tokens_alone(roots: tuple[Path, ...]) -> None:
    text = "`alpha.core.MISSING` `alpha.core.GONE` `alpha.core.Engine`"
    found = dotted_failures(text, skip={"alpha.core.GONE"}, roots=roots)
    assert len(found) == 1 and "alpha.core.MISSING" in found[0]


def test_without_fences_keeps_offsets_and_line_breaks() -> None:
    text = "a\n```\n`x.Y`\n```\n  ~~~\n  `z.W`\n  ~~~\nafter `b.C`\n```\nunclosed `d.E`\n"
    blanked = without_fences(text)
    assert len(blanked) == len(text)
    assert [index for index, char in enumerate(blanked) if char == "\n"] == [
        index for index, char in enumerate(text) if char == "\n"
    ]
    assert [span for _, span in code_spans(blanked)] == ["b.C", "d.E"]
    assert [offset for offset, _ in dotted_tokens(without_fences(text))] == [text.index("`b.C`"), text.index("`d.E`")]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("```\n```python\n```\nprose `alpha.core.MISSING`\n```\nx\n```\n", id="info-string"),
        pytest.param("````\n```\n`alpha.core.HIDDEN`\n````\nprose `alpha.core.MISSING`\n", id="shorter-run"),
        pytest.param("```\n~~~\n`alpha.core.HIDDEN`\n```\nprose `alpha.core.MISSING`\n", id="other-character"),
        pytest.param("```\n    ```\n`alpha.core.HIDDEN`\n```\nprose `alpha.core.MISSING`\n", id="indented-run"),
        pytest.param("``` a`b\n`alpha.core.MISSING`\n", id="backtick-in-info-no-fence"),
        pytest.param(
            "- ```sh\n  `alpha.core.HIDDEN`\n  ```\nprose `alpha.core.MISSING`\n```\nx\n```\n", id="list-item"
        ),
        pytest.param(
            "1. ~~~\n   `alpha.core.HIDDEN`\n   ~~~\nprose `alpha.core.MISSING`\n~~~\nx\n~~~\n", id="ordered-item"
        ),
        pytest.param("- - ```\n    `alpha.core.HIDDEN`\n    ```\nprose `alpha.core.MISSING`\n", id="nested-items"),
        pytest.param(
            "- ```\n  `alpha.core.HIDDEN`\n\n      deeper\n  ```\nprose `alpha.core.MISSING`\n",
            id="item-blank-and-deeper",
        ),
        pytest.param(
            "```\n\t```\n`alpha.core.HIDDEN`\n```\nprose `alpha.core.MISSING`\n```\nx\n```\n", id="tab-indented-run"
        ),
        pytest.param(
            "- item\n\t```\n\t`alpha.core.HIDDEN`\n    ```\nprose `alpha.core.MISSING`\n", id="tab-item-column"
        ),
    ],
)
def test_a_fence_closes_on_a_bare_run_of_its_character_as_long(text: str) -> None:
    """A line that is no closer stays in the block, and the prose after the real closer is read."""
    assert [token for _, token in dotted_tokens(without_fences(text))] == ["alpha.core.MISSING"]


@pytest.mark.parametrize("opener", ["- ```sh", "  ```sh", "1. ~~~"])
def test_a_list_items_fence_ends_with_its_item(opener: str) -> None:
    """An unclosed fence in a list item reads as text up to the item's end and blanks no prose after it."""
    run = opener[-5:-2] if opener.endswith("sh") else opener[-3:]
    prose = "Prose `alpha.core.MISSING` and `alpha/core.py::Gone`.\n"
    text = f"- item\n{opener}\n   code\n\n{prose}\n{run}\nx\n{run}\n"
    blanked = without_fences(text)
    assert prose in blanked
    assert [token for _, token in dotted_tokens(blanked)] == ["alpha.core.MISSING"]


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("alpha.core.Outer.Inner.deep", id="construct-at-depth"),
        pytest.param("alpha.core.TWICE", id="bound-twice"),
        pytest.param("facade.PUBLIC", id="import-followed-to-its-source"),
        pytest.param("alpha.imports.alpha.core.Engine.start", id="plain-import-followed"),
        pytest.param("alpha.imports.core_alias.Engine.start", id="import-as-followed"),
        pytest.param("types.PRODUCT_ONLY", id="product-module-named-like-the-standard-library"),
        pytest.param("src/alpha/core.Engine", id="path-form-under-src"),
        pytest.param("alpha.Engine.start", id="facade-import-followed"),
        pytest.param("reexport.JSONDecoder.decode", id="import-from-outside-ends-the-check"),
        pytest.param("reexport.nested.mutations.MUTATION", id="submodule-chain"),
        pytest.param("alpha.writer.mutations", id="whole-module"),
        pytest.param("core.ONLY_IN_BETA", id="ambiguous-prefix-one-resolves"),
        pytest.param("alpha.facade.impl._HIDDEN", id="package-qualified"),
        pytest.param("writer/mutations.MUTATION", id="path-form"),
    ],
)
def test_a_resolving_name_passes(roots: tuple[Path, ...], token: str) -> None:
    assert is_dotted_citation(token, roots=roots)
    assert dotted_failure(token, roots=roots) == ""


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("`tasks.task.wcet.positive`", id="unmarked-contract-field-path"),
        pytest.param("`requirements.links`", id="unmarked-rule-id"),
        pytest.param("`document.strip()`", id="unmarked-method-on-a-variable"),
        pytest.param("`types.UnionType`", id="not-a-name-stdlib-first-segment"),
        pytest.param("`alpha.__file__`", id="not-a-name-dunder"),
        pytest.param("`derived.NAME.PATH`", id="not-a-name-metavariable"),
        pytest.param("`validator.X`", id="not-a-name-one-character"),
        pytest.param("`alpha.core.py`", id="not-a-name-file-suffix"),
        pytest.param("`writer/report.pdf`", id="not-a-name-document-suffix"),
        pytest.param("`os.path.join`", id="no-module-no-product-module"),
        pytest.param("`self._cache`", id="no-module-attribute-of-self"),
        pytest.param("`swcraft.yaml`", id="no-module-file-name"),
        pytest.param("`data_types/base`", id="no-module-directory-path"),
        pytest.param("`hardware/CPU.description`", id="no-module-model-path"),
        pytest.param("`writer/diagrams`", id="no-module-module-path-without-a-dot"),
        pytest.param("`alpha.core.MISSING is gone`", id="not-one-token-span-with-a-space"),
        pytest.param("alpha.core.MISSING unticked", id="not-one-token-unticked"),
        pytest.param("```\n`alpha.core.MISSING`\n```\n", id="not-one-token-backtick-fence"),
        pytest.param("~~~text\n`alpha.core.MISSING`\n~~~\n", id="not-one-token-tilde-fence"),
    ],
)
def test_prose_is_never_a_citation(roots: tuple[Path, ...], text: str) -> None:
    """Each case id names the rule that keeps the shape prose: unmarked, not a name, no module, not one token."""
    tokens = [token for _, token in dotted_tokens(without_fences(text))]
    read = [token for token in tokens if is_dotted_citation(token, roots=roots)]
    failures = [dotted_failure(token, roots=roots) for token in tokens]
    assert read == []
    assert not any(failures)


def test_the_prose_shapes_would_be_refused_if_read(roots: tuple[Path, ...]) -> None:
    """The name the not-one-token cases hide is refused in a span of its own, so they are not vacuous."""
    assert dotted_failure("alpha.core.MISSING", roots=roots)
    assert dotted_failure("writer/report.MISSING", roots=roots)


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("writer/sub/leaf.LEAF", id="path-form"),
        pytest.param("alpha/writer/sub/leaf.LEAF", id="path-form-with-the-root"),
        pytest.param("writer.sub.leaf.LEAF", id="package-relative"),
    ],
)
def test_a_name_in_a_deleted_package_is_refused(roots: tuple[Path, ...], token: str) -> None:
    """Deleting the whole package directory turns its citation into a refusal when a package above it is named."""
    assert dotted_failure(token, roots=roots) == ""
    shutil.rmtree(roots[0] / "writer" / "sub")
    assert is_dotted_citation(token, roots=roots)
    assert dotted_failure(token, roots=roots)


@pytest.mark.parametrize("token", ["sub/leaf.LEAF", "sub.leaf.LEAF"])
def test_a_name_that_begins_at_a_deleted_package_is_prose(roots: tuple[Path, ...], token: str) -> None:
    """The reach statements' gap, shown: no part of the spelling names a package any more, as for a bare stem."""
    assert is_dotted_citation(token, roots=roots)
    shutil.rmtree(roots[0] / "writer" / "sub")
    assert not is_dotted_citation(token, roots=roots)
    assert dotted_failure(token, roots=roots) == ""


@pytest.mark.parametrize("token", ["alpha/py.typed", "src/alpha/py.typed", "packages/tools/src/alpha/py.typed"])
def test_the_path_of_a_file_under_a_package_is_prose(roots: tuple[Path, ...], token: str) -> None:
    """A token spelling a file that exists is a path, whatever its suffix; once the file is gone it is refused."""
    assert not is_dotted_citation(token, roots=roots)
    assert dotted_failure(token, roots=roots) == ""
    (roots[0] / "py.typed").unlink()
    assert dotted_failure(token, roots=roots)


@pytest.fixture
def unimportable_stdlib(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make every standard-library import of the reader fail, as a platform-only module's does elsewhere."""

    def refuse(name: str) -> None:
        raise ImportError(name)

    dotted_citations._stdlib_binds.cache_clear()
    monkeypatch.setattr(dotted_citations, "importlib", SimpleNamespace(import_module=refuse))
    yield
    dotted_citations._stdlib_binds.cache_clear()


@pytest.mark.usefixtures("unimportable_stdlib")
def test_a_product_module_named_like_a_standard_library_one_this_interpreter_cannot_import_is_read(
    roots: tuple[Path, ...],
) -> None:
    """An unimportable standard-library module binds nothing, so the product module's name is read, never raised on."""
    assert dotted_failure("winreg.PRODUCT_ONLY", roots=roots) == ""
    assert "alpha.winreg" in dotted_failure("winreg.MISSING", roots=roots)


def test_a_path_below_a_directory_that_is_no_package_is_prose(roots: tuple[Path, ...]) -> None:
    """A directory that exists names no missing package; once it is gone, its package above refuses the token."""
    token = "writer/assets/style.Missing"
    assert not is_dotted_citation(token, roots=roots)
    assert dotted_failure(token, roots=roots) == ""
    shutil.rmtree(roots[0] / "writer" / "assets")
    assert "assets" in dotted_failure(token, roots=roots)


def test_a_leading_src_is_dropped_only_before_a_root_s_name(roots: tuple[Path, ...]) -> None:
    """``src/`` before a module that is no root is another tree's path, so it is prose and not the module's name."""
    assert dotted_failure("src/alpha/core.MISSING", roots=roots)
    assert dotted_failure("core.MISSING", roots=roots)
    assert not is_dotted_citation("src/core.MISSING", roots=roots)
