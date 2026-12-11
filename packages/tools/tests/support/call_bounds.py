"""Bounds on a block's calls and on CPython's integer-string limit."""

from __future__ import annotations

import contextlib
import sys
from typing import Any

import pytest

#: The smallest limit ``sys.set_int_max_str_digits()`` accepts besides 0, read from the interpreter
#: rather than written as 640. Cases PIN the limit at it rather than read it live: a case deriving both
#: its input and its expected message from one live call would pass under every configuration.
DIGIT_LIMIT_FLOOR = sys.int_info.str_digits_check_threshold


@contextlib.contextmanager
def at_most_steps(limit: int = 1_000_000):
    """Fail a block that makes more than *limit* Python and C calls: a bound on a walk, with no clock.

    A clock is a flake on a loaded runner. ``pytest.fail`` is a ``BaseException``, so the ``except
    Exception`` of ``edited_text`` cannot take it for a refusal. What this does not reach: a spin
    inside a C function makes no call to count, so it stays the per-test timeout's to end.
    """
    steps = 0
    previous = sys.getprofile()

    def count(_frame: Any, _event: str, _arg: Any) -> None:
        nonlocal steps
        steps += 1
        if steps > limit:
            sys.setprofile(previous)
            pytest.fail(f"the walk made more than {limit} calls")

    sys.setprofile(count)
    try:
        yield
    finally:
        sys.setprofile(previous)


@contextlib.contextmanager
def int_max_str_digits(limit: int):
    """Run the block with CPython's integer-string limit set to *limit*.

    Process-global state, so the previous value is restored on the way out, failure included.
    """
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(limit)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(previous)
