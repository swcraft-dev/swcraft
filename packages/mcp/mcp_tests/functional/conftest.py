"""The functional tree's fixtures: projects copied from the specimens, and the two surfaces.

- ``functional_project(name)`` -- the session's copy of the specimen *name*, taken from the cache
  and held to its pin; copied so no step touches the cache in place. For scenarios that only read.
- ``fresh_project(name)`` -- the test's own copy, for a scenario whose steps write into the project.
- ``large_bench_project`` -- the ``large-bench`` specimen, copied once per session and refused unless
  its ``model/`` digest is the pin's; asked for only by a large-bench case.
- ``pytest_runtest_makereport`` -- a ``real_models`` test's uncaught exception is reported by its
  class alone, since its text may hold a name of a private export.
- ``mcp(project)`` -- points the server at *project*; a ``cli`` step runs ``swcraft`` in its directory.
- ``guide(state)`` -- ``installed`` installs the real guide's corpus, ``absent`` none.

A project's passport is the specimen's committed source passport. No fixture here generates a model.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path

import pytest
import swcraft_mcp.server as _server
from guide_support import install_no_site, install_site, real_corpus, write_site

from mcp_tests.functional import functional_helpers, real_models
from mcp_tests.functional.functional_helpers import large_bench_project_at, specimen_project
from mcp_tests.functional.harness import FunctionalProject


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> None:
    """A ``real_models`` test's uncaught exception is reported by its class alone (the real tier)."""
    real_models.withhold_exception_text(item, call)


@pytest.fixture(scope="session")
def functional_project(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], FunctionalProject]:
    cache: dict[str, FunctionalProject] = {}

    def make(name: str) -> FunctionalProject:
        if name not in cache:
            cache[name] = specimen_project(tmp_path_factory.mktemp("functional") / name, name)
        return cache[name]

    return make


@pytest.fixture(scope="session")
def large_bench_project(tmp_path_factory: pytest.TempPathFactory) -> FunctionalProject:
    return large_bench_project_at(tmp_path_factory.mktemp("large-bench") / functional_helpers.LARGE_BENCH_SPECIMEN)


@pytest.fixture
def fresh_project(tmp_path: Path) -> Callable[[str], FunctionalProject]:
    made = itertools.count(1)

    def make(name: str) -> FunctionalProject:
        # <basetemp>/<test dir>/<specimen name>/, never deeper: the path budget's slack.
        index = next(made)
        return specimen_project(tmp_path / (name if index == 1 else f"{name}-{index}"), name)

    return make


@pytest.fixture
def mcp(monkeypatch: pytest.MonkeyPatch) -> Callable[[FunctionalProject], None]:
    def point_at(project: FunctionalProject) -> None:
        monkeypatch.setenv("SWCRAFT_MANIFEST", str(project.manifest))
        _server._PROJECT = None

    return point_at


@pytest.fixture(scope="session")
def installed_guide_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The real guide's corpus in a site of its own, written once per session (``guide_support``)."""
    return write_site(tmp_path_factory.mktemp("installed-guide"), real_corpus())


@pytest.fixture
def guide(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Callable[[str], None]:
    """``guide(state)``: the scenario's ``guide`` -- ``installed`` installs the real guide, ``absent`` none."""

    def install(state: str) -> None:
        if state == "installed":
            install_site(monkeypatch, request.getfixturevalue("installed_guide_site"))
        else:
            install_no_site(monkeypatch, request.getfixturevalue("tmp_path"))

    return install
