"""The growth measurement keeps the garbage collector out of the timed runs and leaves its state as it found it."""

from __future__ import annotations

import gc
from collections.abc import Iterator

import pytest
from growth import growth


@pytest.fixture
def collector_enabled() -> Iterator[None]:
    was_enabled = gc.isenabled()
    gc.enable()
    yield
    if not was_enabled:
        gc.disable()


def test_no_timed_run_can_start_a_collection(collector_enabled: None) -> None:
    """A collection walks the whole process heap, a cost of the test session and not of the input."""
    seen: list[bool] = []
    growth(lambda _scale: seen.append(gc.isenabled()))
    assert seen
    assert not any(seen)
    assert gc.isenabled()


def test_a_disabled_collector_stays_disabled(collector_enabled: None) -> None:
    gc.disable()
    growth(lambda _scale: None)
    assert not gc.isenabled()


def test_the_collector_is_restored_when_a_run_raises(collector_enabled: None) -> None:
    def failing(_scale: int) -> None:
        raise RuntimeError

    with pytest.raises(RuntimeError):
        growth(failing)
    assert gc.isenabled()
